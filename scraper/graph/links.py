"""LINKS_TO edges (Phase 2, Task 9): built from the Phase 1 links table, not by the model.

A recipe page that links to another page we have becomes `Recipe -LINKS_TO-> Recipe` (Apple Pie I ->
Apple Pie II) or `Recipe -LINKS_TO-> Ingredient` when the target is a Wikibooks ingredient page whose
ingredient is in the graph (a recipe -> Cookbook:Utazi). Only pages with one recipe are sources: a
RecipeRadar result page lists ten, so its links say nothing about one of them.

Like every edge, a LINKS_TO edge has evidence: the current `sections` chunk of the source page that holds
the link text (else its first chunk), with the link text as quote and "links" as prompt version. Building
the links of a page again replaces its LINKS_TO evidence, and an edge left without any is deleted.

`finish_version()` keeps the graph up to date when a page changes: it runs after the new version is
extracted (see the extract job), so the old facts stay until the new ones are saved.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..db.models import ChunkRow, Document, KgAlias, KgEvidence, KgNode, Link, Page
from ..db.session import session_scope
from .extract import page_kind, recipe_name
from .ontology import normalize_name
from .store import SCHEME, GraphStore

LINKS = "links"             # prompt_version of the evidence of LINKS_TO edges


@dataclass
class LinksResult:
    pages: int = 0          # source pages looked at
    edges: int = 0          # LINKS_TO evidence rows written (one per link found)
    to_recipe: int = 0
    to_ingredient: int = 0


def _one_recipe_pages(s: Session) -> dict[int, int]:
    """page id -> its Recipe node, for the pages with exactly one recipe."""
    return dict(s.execute(select(KgNode.page_id, func.min(KgNode.id))
                          .where(KgNode.type == "Recipe", KgNode.page_id.is_not(None))
                          .group_by(KgNode.page_id).having(func.count() == 1)).all())


def _ingredient_nodes(s: Session, page_ids: set[int]) -> dict[int, int]:
    """page id -> Ingredient node, for the Wikibooks ingredient pages among `page_ids`."""
    rows = s.execute(select(Page.id, Page.site_id, Document.title, Document.fields)
                     .join(Document, Document.id == Page.current_document_id)
                     .where(Page.id.in_(page_ids))).all()
    keys = {}
    for page_id, site_id, title, fields in rows:
        if page_kind(site_id, title or "", fields or {}) == "ingredient":
            keys[page_id] = normalize_name(recipe_name(title))
    if not keys:
        return {}
    nodes = dict(s.execute(select(KgNode.key, KgNode.id).where(KgNode.type == "Ingredient",
                                                               KgNode.key.in_(keys.values()))).all())
    nodes.update({k: n for k, n in s.execute(select(KgAlias.key, KgAlias.node_id).where(
        KgAlias.type == "Ingredient", KgAlias.key.in_(keys.values()))).all() if k not in nodes})
    return {page_id: nodes[key] for page_id, key in keys.items() if key in nodes}


def build_links(store: GraphStore, page_ids: list[int] | None = None) -> LinksResult:
    """(Re)build the LINKS_TO edges of these source pages (all of them when None)."""
    result = LinksResult()
    with session_scope(store.engine) as s:
        all_recipes = _one_recipe_pages(s)
        recipes = all_recipes if page_ids is None else \
            {p: n for p, n in all_recipes.items() if p in set(page_ids)}
        if not recipes:
            return result
        sources = list(recipes)
        target = Page.__table__.alias("target")
        links = s.execute(
            select(Link.source_page_id, Link.text, target.c.id)
            .join(target, target.c.url_hash == Link.target_url_hash)
            .where(Link.source_page_id.in_(sources), target.c.status == "active",
                   target.c.id != Link.source_page_id)).all()
        ingredients = _ingredient_nodes(s, {t for _, _, t in links if t not in all_recipes})
        ingredient_ids = set(ingredients.values())
        chunks: dict[int, list] = {}
        for row in s.execute(select(ChunkRow.page_id, ChunkRow.id, ChunkRow.document_id, ChunkRow.url,
                                    ChunkRow.version, ChunkRow.text)
                             .join(Page, Page.current_document_id == ChunkRow.document_id)
                             .where(ChunkRow.page_id.in_(sources), ChunkRow.scheme == SCHEME)
                             .order_by(ChunkRow.page_id, ChunkRow.position)):
            chunks.setdefault(row.page_id, []).append(row)

        old_docs = select(Document.id).where(Document.page_id.in_(sources))
        before = s.execute(delete(KgEvidence).where(KgEvidence.prompt_version == LINKS,
                                                    KgEvidence.document_id.in_(old_docs))
                           .returning(KgEvidence.edge_id)).scalars().all()
        result.pages = len(sources)
        seen: set[tuple[int, int]] = set()
        for source_page, text, target_page in links:
            source = recipes[source_page]
            to = all_recipes.get(target_page) or ingredients.get(target_page)
            page_chunks = chunks.get(source_page)
            if to is None or to == source or not page_chunks or (source, to) in seen:
                continue
            seen.add((source, to))
            quote = (text or "").strip()
            holding = [c for c in page_chunks if quote and quote.lower() in c.text.lower()]
            chunk = (holding or page_chunks)[0]
            edge_id = store._edge(s, source, to, "LINKS_TO", {})
            s.add(KgEvidence(edge_id=edge_id, chunk_id=chunk.id, document_id=chunk.document_id, url=chunk.url,
                             version=chunk.version, quote=quote, model=None, prompt_version=LINKS))
            result.edges += 1
            if to in ingredient_ids:
                result.to_ingredient += 1
            else:
                result.to_recipe += 1
        s.flush()
        store._drop_unproven(s, {e for e in before if e}, set())
    return result


def finish_version(store: GraphStore, document_id: int) -> LinksResult | None:
    """After every chunk of a page version is extracted: the older versions' facts go (their evidence,
    and what only they said) and the page's LINKS_TO edges are built again from its current links.
    Nothing happens for a version that is no longer the current one."""
    page_id = store.retire_old_versions(document_id)
    return None if page_id is None else build_links(store, [page_id])
