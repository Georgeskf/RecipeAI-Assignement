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
             output_tokens: int = 0, cached: bool = False) -> Saved:
        saved = Saved()
        with session_scope(self.engine) as s:
            s.execute(delete(KgEvidence).where(KgEvidence.chunk_id == chunk.id))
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
            again = {k: stmt.excluded[k] for k in values if k != "chunk_id"}
            s.execute(stmt.on_conflict_do_update(index_elements=["chunk_id"], set_=again))
        return saved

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
