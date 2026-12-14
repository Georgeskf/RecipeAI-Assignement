"""The knowledge graph in PostgreSQL (Phase 2, Task 8): save what was extracted from one chunk, list the
chunks still to do, statistics.

Saving one chunk is one transaction and can run twice without changing anything:

    1. the chunk's old evidence is deleted (a re-run replaces it, never doubles it)
    2. every node is found or created by its identity (type, key): the URL for the chunk's recipe, the
       normalized name otherwise. A name that is a known alias finds the node it belongs to. Properties
       are merged: a value already stored is kept, a new one is added.
    3. aliases are added unless the name already belongs to another node (merging two nodes is Task 9)
    4. every edge is found or created by (source, target, type), properties merged the same way
    5. one evidence row per node and edge: chunk, document version, URL, quote, model, prompt version
    6. one kg_extraction row for the chunk (status, counts, what the validator dropped, time, tokens)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from ..db.models import ChunkRow, Document, KgAlias, KgEdge, KgEvidence, KgExtraction, KgNode, Page
from ..db.session import get_engine, session_scope
from .ontology import RECIPE_ID, Validated, normalize_name

SCHEME = "sections"          # the chunks the graph is extracted from
_FIRST_RUN = {"seconds", "input_tokens", "output_tokens", "cached", "created_at"}   # kept by a recheck


@dataclass
class RecipeRef:
    """The recipe a chunk is about: its name and identity (the page URL, or the source URL on
    RecipeRadar, where one page lists ten recipes)."""
    name: str
    key: str
    page_id: int | None = None
    site_id: str | None = None


@dataclass
class ChunkInfo:
    id: int
    document_id: int
    page_id: int
    site_id: str
    url: str
    version: int
    heading_path: list[str]
    text: str
    n_tokens: int
    source_url: str | None
    title: str                       # of the document
    fields: dict[str, Any]           # Phase 1 fields of the document (ingredients, categories, ...)


@dataclass
class Saved:
    nodes: int = 0
    edges: int = 0
    aliases: int = 0


def _merged(new: dict, column):
    """JSON properties: what is stored wins, new keys are added."""
    return literal(new, type_=JSONB).op("||")(column)


class GraphStore:
    def __init__(self, engine: Engine | None = None):
        self.engine = engine or get_engine()

    # ------------------------------------------------------------------ reading

    def chunks(self, *, document_ids: list[int] | None = None, sites: list[str] | None = None
               ) -> list[ChunkInfo]:
        """`sections` chunks of current versions of active pages, in page order."""
        c, d = ChunkRow, Document
        query = (select(c.id, c.document_id, c.page_id, c.site_id, c.url, c.version, c.heading_path, c.text,
                        c.n_tokens, c.source_url, d.title, d.fields)
                 .join(d, d.id == c.document_id)
                 .join(Page, Page.current_document_id == c.document_id)
                 .where(c.scheme == SCHEME, Page.status == "active")
                 .order_by(c.document_id, c.position))
        if document_ids is not None:
            query = query.where(c.document_id.in_(document_ids))
        if sites:
            query = query.where(c.site_id.in_(sites))
        with session_scope(self.engine) as s:
            return [ChunkInfo(*row) for row in s.execute(query)]

    def done(self, chunk_ids: list[int], prompt_version: str) -> set[int]:
        """The chunks already extracted with this prompt version."""
        if not chunk_ids:
            return set()
        with session_scope(self.engine) as s:
            return set(s.scalars(select(KgExtraction.chunk_id).where(
                KgExtraction.chunk_id.in_(chunk_ids), KgExtraction.prompt_version == prompt_version)))

    # ------------------------------------------------------------------ writing

    def save(self, chunk: ChunkInfo, recipe: RecipeRef | None, found: Validated, *, model: str,
             prompt_version: str, status: str = "ok", seconds: float = 0.0, input_tokens: int = 0,
             output_tokens: int = 0, cached: bool = False, recheck: bool = False) -> Saved:
        """Replace what this chunk said in the graph. `recheck`: the same model reply validated again
        (graph recheck), so the first run's time and tokens are kept."""
        saved = Saved()
        with session_scope(self.engine) as s:
            before = s.execute(delete(KgEvidence).where(KgEvidence.chunk_id == chunk.id)
                               .returning(KgEvidence.node_id, KgEvidence.edge_id)).all()
            evidence = {"chunk_id": chunk.id, "document_id": chunk.document_id, "url": chunk.url,
                        "version": chunk.version, "model": model, "prompt_version": prompt_version}
            ids: dict[str, int] = {}
            for node in found.nodes:
                if node.id == RECIPE_ID:
                    if recipe is None:
                        continue
                    ids[node.id] = self._node(s, "Recipe", recipe.name, recipe.key, {},
                                              page_id=recipe.page_id, site_id=recipe.site_id)
                else:
                    ids[node.id] = self._node(s, node.type, node.name, normalize_name(node.name),
                                              node.properties)
                    saved.aliases += self._aliases(s, ids[node.id], node.type, node.aliases)
                s.add(KgEvidence(node_id=ids[node.id], quote=node.quote or "", **evidence))
                saved.nodes += 1
            for edge in found.edges:
                if edge.source not in ids or edge.target not in ids or ids[edge.source] == ids[edge.target]:
                    continue                # two names of one node (an alias): no edge to itself
                edge_id = self._edge(s, ids[edge.source], ids[edge.target], edge.type, edge.properties)
                s.add(KgEvidence(edge_id=edge_id, quote=edge.quote, **evidence))
                saved.edges += 1
            values = {"chunk_id": chunk.id, "document_id": chunk.document_id, "site_id": chunk.site_id,
                      "prompt_version": prompt_version, "model": model, "status": status,
                      "n_nodes": saved.nodes, "n_edges": saved.edges, "n_rejected": len(found.rejected),
                      "rejected": found.rejected, "seconds": round(seconds, 2), "input_tokens": input_tokens,
                      "output_tokens": output_tokens, "cached": cached, "created_at": func.now()}
            stmt = insert(KgExtraction).values(values)
            kept = {"chunk_id"} | (_FIRST_RUN if recheck else set())
            again = {k: stmt.excluded[k] for k in values if k not in kept}
            s.execute(stmt.on_conflict_do_update(index_elements=["chunk_id"], set_=again))
            self._drop_unproven(s, {e for _, e in before if e}, {n for n, _ in before if n})
        return saved

    @staticmethod
    def _drop_unproven(s: Session, edge_ids: set[int], node_ids: set[int]) -> None:
        """Edges and nodes this chunk had said and no chunk says any more (a re-extraction that drops
        them) are deleted: everything in the graph has evidence."""
        proven_edges = select(KgEvidence.id).where(KgEvidence.edge_id == KgEdge.id).exists()
        if edge_ids:
            s.execute(delete(KgEdge).where(KgEdge.id.in_(edge_ids), ~proven_edges))
        proven_nodes = select(KgEvidence.id).where(KgEvidence.node_id == KgNode.id).exists()
        if node_ids:
            s.execute(delete(KgNode).where(KgNode.id.in_(node_ids), ~proven_nodes))

    @staticmethod
    def _node(s: Session, type_: str, name: str, key: str, properties: dict[str, str], *,
              page_id: int | None = None, site_id: str | None = None) -> int:
        alias_of = s.scalar(select(KgAlias.node_id).where(KgAlias.type == type_, KgAlias.key == key))
        if alias_of is not None:
            if properties:
                s.execute(update(KgNode).where(KgNode.id == alias_of)
                          .values(properties=_merged(properties, KgNode.properties)))
            return alias_of
        stmt = insert(KgNode).values(type=type_, name=name, key=key, properties=properties, page_id=page_id,
                                     site_id=site_id, created_at=func.now())
        stmt = stmt.on_conflict_do_update(constraint="uq_kg_node",
                                          set_={"properties": _merged(properties, KgNode.properties)})
        return s.scalar(stmt.returning(KgNode.id))

    @staticmethod
    def _aliases(s: Session, node_id: int, type_: str, aliases: list[str]) -> int:
        added = 0
        for alias in aliases:
            key = normalize_name(alias)
            if not key or s.scalar(select(KgNode.id).where(KgNode.type == type_, KgNode.key == key)):
                continue                    # empty, the node's own name, or another node: a merge (Task 9)
            new = s.scalar(insert(KgAlias).values(node_id=node_id, type=type_, alias=alias, key=key)
                           .on_conflict_do_nothing(constraint="uq_kg_alias").returning(KgAlias.id))
            added += new is not None
        return added

    @staticmethod
    def _edge(s: Session, source_id: int, target_id: int, type_: str, properties: dict[str, str]) -> int:
        stmt = insert(KgEdge).values(source_id=source_id, target_id=target_id, type=type_,
                                     properties=properties, created_at=func.now())
        stmt = stmt.on_conflict_do_update(constraint="uq_kg_edge",
                                          set_={"properties": _merged(properties, KgEdge.properties)})
        return s.scalar(stmt.returning(KgEdge.id))

    # ------------------------------------------------------------------ statistics and lookup

    def stats(self) -> dict[str, Any]:
        """Extraction progress per site, nodes and edges per type, the most common reasons for a drop."""
        e = KgExtraction
        with session_scope(self.engine) as s:
            per_site = s.execute(
                select(e.site_id, func.count(), func.count().filter(e.status == "bad_json"),
                       func.sum(e.n_nodes), func.sum(e.n_edges), func.sum(e.n_rejected), func.sum(e.seconds),
                       func.sum(e.input_tokens), func.sum(e.output_tokens), func.count().filter(e.cached))
                .group_by(e.site_id).order_by(e.site_id)).all()
            nodes = s.execute(select(KgNode.type, func.count()).group_by(KgNode.type)
                              .order_by(func.count().desc())).all()
            edges = s.execute(select(KgEdge.type, func.count()).group_by(KgEdge.type)
                              .order_by(func.count().desc())).all()
            reason = func.jsonb_array_elements(e.rejected).table_valued("value").alias("r")
            reasons = s.execute(
                select(reason.c.value.op("->>")("reason").label("why"), func.count())
                .select_from(e).join(reason, literal(True)).group_by("why")
                .order_by(func.count().desc()).limit(12)).all()
            aliases = s.scalar(select(func.count()).select_from(KgAlias))
            evidence = s.scalar(select(func.count()).select_from(KgEvidence))
        return {"sites": [dict(zip(("site", "chunks", "bad_json", "nodes", "edges", "rejected", "seconds",
                                    "input_tokens", "output_tokens", "cached"), row, strict=True))
                          for row in per_site],
                "nodes": dict(nodes), "edges": dict(edges), "aliases": aliases, "evidence": evidence,
                "reasons": [(why, n) for why, n in reasons]}

    def find(self, name: str, limit: int = 5) -> list[dict[str, Any]]:
        """Nodes with this name (or alias), each with its edges both ways and where they were found."""
        key = normalize_name(name)
        with session_scope(self.engine) as s:
            ids = list(s.scalars(select(KgNode.id).where(
                (KgNode.key == key) | KgNode.name.ilike(name)
                | KgNode.id.in_(select(KgAlias.node_id).where(KgAlias.key == key))).limit(limit)))
            out = []
            for node in s.scalars(select(KgNode).where(KgNode.id.in_(ids)).order_by(KgNode.type)):
                aliases = list(s.scalars(select(KgAlias.alias).where(KgAlias.node_id == node.id)))
                links = []
                for edge, other, outgoing in self._edges_of(s, node.id):
                    urls = list(s.scalars(select(KgEvidence.url).distinct()
                                          .where(KgEvidence.edge_id == edge.id)))
                    links.append({"type": edge.type, "out": outgoing, "other": f"{other.type}:{other.name}",
                                  "properties": edge.properties, "urls": urls})
                out.append({"id": node.id, "type": node.type, "name": node.name, "key": node.key,
                            "properties": node.properties, "aliases": aliases, "edges": links})
            return out

    @staticmethod
    def _edges_of(s: Session, node_id: int, limit: int = 40):
        other = KgNode.__table__.alias("other")
        for outgoing, mine, theirs in ((True, KgEdge.source_id, KgEdge.target_id),
                                       (False, KgEdge.target_id, KgEdge.source_id)):
            rows = s.execute(select(KgEdge, other.c.type, other.c.name)
                             .join(other, other.c.id == theirs).where(mine == node_id)
                             .order_by(KgEdge.type, other.c.name).limit(limit))
            for edge, type_, name in rows:
                yield edge, _Named(type_, name), outgoing


@dataclass
class _Named:
    type: str
    name: str
