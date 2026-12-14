"""LINKS_TO edges from the links table, and the graph following a page's new version (Phase 2, Task 9)."""

import pytest
from sqlalchemy import delete, func, select

from scraper.db.models import ChunkRow, Document, KgEdge, KgEvidence, KgExtraction, KgNode, Link, Page
from scraper.db.session import session_scope
from scraper.graph.links import LINKS, build_links, finish_version
from scraper.graph.ontology import validate_extraction
from scraper.graph.store import GraphStore, RecipeRef
from tests.test_graph_store import add_chunk, rows, save

pytestmark = pytest.mark.integration

WB = "https://en.wikibooks.org/wiki/Cookbook:"
PIE_I, PIE_II, UTAZI = WB + "Apple_Pie_I", WB + "Apple_Pie_II", WB + "Utazi"


@pytest.fixture
def store(db_engine):
    return GraphStore(db_engine)


def link(engine, source_page, target_url, text):
    with session_scope(engine) as s:
        s.add(Link(source_page_id=source_page, target_url=target_url, target_url_hash=target_url[-40:], text=text,
                   internal=True))


def pages(engine, store):
    """Apple Pie I links to Apple Pie II, to the Utazi ingredient page, to a page we do not have and to
    itself."""
    _, pie_i = add_chunk(engine, text="Apple Pie I\nA classic pie. See also Apple Pie II, or try utazi.",
                         url=PIE_I)
    add_chunk(engine, text="Apple Pie II\n- 4 McIntosh apples", url=PIE_II)
    add_chunk(engine, text="Utazi is a bitter leaf used in Nigerian soups and salads.", url=UTAZI)
    with session_scope(engine) as s:
        utazi = s.scalar(select(Document).where(Document.url == UTAZI))
        utazi.title, utazi.fields = "Cookbook:Utazi", {"categories": ["Ingredients"]}
    save(store, {"nodes": [], "edges": []}, recipe_name="Apple Pie I", url=PIE_I)
    save(store, {"nodes": [], "edges": []}, recipe_name="Apple Pie II", url=PIE_II)
    save(store, {"nodes": [{"id": "n1", "type": "Ingredient", "name": "utazi"}], "edges": []},
         recipe_name=None, url=UTAZI)
    for target, text in ((PIE_II, "Apple Pie II"), (UTAZI, "utazi"), (WB + "Unknown", "unknown"),
                         (PIE_I, "Apple Pie I")):
        link(engine, pie_i, target, text)
    return pie_i


def links_to(engine):
    with session_scope(engine) as s:
        return sorted(s.execute(
            select(KgNode.name, KgEvidence.quote).select_from(KgEdge)
            .join(KgNode, KgNode.id == KgEdge.target_id).join(KgEvidence, KgEvidence.edge_id == KgEdge.id)
            .where(KgEdge.type == "LINKS_TO")).all())


def test_links_to_recipes_and_ingredient_pages_with_evidence(db_engine, store):
    pages(db_engine, store)
    result = build_links(store)
    assert (result.edges, result.to_recipe, result.to_ingredient) == (2, 1, 1)
    assert links_to(db_engine) == [("Apple Pie II", "Apple Pie II"), ("utazi", "utazi")]
    evidence, = rows(db_engine, KgEvidence, KgEvidence.quote == "Apple Pie II")
    assert evidence.url == PIE_I and evidence.prompt_version == LINKS and evidence.model is None

    build_links(store)                                                   # again: nothing doubles
    assert links_to(db_engine) == [("Apple Pie II", "Apple Pie II"), ("utazi", "utazi")]


def test_a_link_that_is_gone_takes_its_edge_with_it(db_engine, store):
    pie_i = pages(db_engine, store)
    build_links(store)
    with session_scope(db_engine) as s:
        s.execute(delete(Link).where(Link.target_url == UTAZI))
    build_links(store, [pie_i])
    assert links_to(db_engine) == [("Apple Pie II", "Apple Pie II")]
    assert len(rows(db_engine, KgNode, KgNode.name == "utazi")) == 1     # the node has its own evidence


# ---------------------------------------------------------------- a new version of a page

V1 = "Pancakes\n- 2 cups flour\n- 1 egg"
V2 = "Pancakes\n- 3 cups flour\n- 1 cup milk"


def extraction(text_amount, other):
    return {"nodes": [{"id": "n1", "type": "Ingredient", "name": "flour"},
                      {"id": "n2", "type": "Ingredient", "name": other}],
            "edges": [{"source": "r", "target": "n1", "type": "USES", "quote": f"{text_amount} cups flour",
                       "properties": {"quantity": text_amount, "unit": "cups"}},
                      {"source": "r", "target": "n2", "type": "USES",
                       "quote": "1 egg" if other == "egg" else "1 cup milk"}]}


def new_version(engine, page_id, text):
    """Version 2 of the page, with one chunk; it becomes the current version. Returns its document id."""
    with session_scope(engine) as s:
        page = s.get(Page, page_id)
        doc = Document(page_id=page_id, site_id=page.site_id, url=page.url, version=2, title="Cookbook:Pancakes",
                       blocks=[], fields={}, text="", content_hash="v2", crawled_at=func.now())
        s.add(doc)
        s.flush()
        s.add(ChunkRow(document_id=doc.id, page_id=page_id, site_id=page.site_id, url=page.url, version=2,
                       scheme="sections", position=0, heading_path=["Pancakes"], n_tokens=20,
                       content_hash="v2-0", text=text))
        page.current_version, page.current_document_id = 2, doc.id
        return doc.id


def save_current(store, page_id, found):
    chunk = next(c for c in store.chunks() if c.page_id == page_id)
    recipe = RecipeRef("Pancakes", chunk.url, page_id, "wikibooks")
    store.save(chunk, recipe, validate_extraction(found, chunk.text, recipe="Pancakes"), model="qwen",
               prompt_version="extract@1")
    return chunk.document_id


def test_a_new_version_replaces_the_facts_of_the_old_one(db_engine, store):
    _, page_id = add_chunk(db_engine, text=V1, url=WB + "Pancakes")
    v1 = save_current(store, page_id, extraction("2", "egg"))
    v2 = new_version(db_engine, page_id, V2)
    assert save_current(store, page_id, extraction("3", "milk")) == v2

    assert finish_version(store, v1) is None                            # an old version: nothing happens
    assert finish_version(store, v2) is not None
    flour, = rows(db_engine, KgEdge, KgEdge.target_id.in_(select(KgNode.id).where(KgNode.key == "flour")))
    assert flour.properties == {"quantity": "3", "unit": "cups"}         # the new amount
    assert rows(db_engine, KgNode, KgNode.key == "egg") == []           # only version 1 said it
    assert len(rows(db_engine, KgNode, KgNode.key == "milk")) == 1
    assert {e.document_id for e in rows(db_engine, KgEvidence)} == {v2}
    assert [x.document_id for x in rows(db_engine, KgExtraction)] == [v2]


def test_the_index_job_of_a_new_version_queues_its_extraction(db_engine, monkeypatch):
    from scraper.ai.cache import ModelCache
    from scraper.ai.fake import FakeEmbeddings
    from scraper.db.models import EMBED_DIM
    from scraper.rag.store import ChunkStore
    from scraper.worker import ai_tasks
    from tests.test_chunk_store import add_page

    doc, = add_page(db_engine)
    monkeypatch.setattr(ai_tasks, "ChunkStore", lambda: ChunkStore(db_engine))
    monkeypatch.setattr(ai_tasks, "ModelCache", lambda: ModelCache(db_engine))
    monkeypatch.setattr(ai_tasks, "get_embedding_model", lambda settings: FakeEmbeddings(dim=EMBED_DIM))
    queued = []
    monkeypatch.setattr(ai_tasks.extract_document, "apply_async", lambda args: queued.append(args))
    ai_tasks.index_document.run(doc)
    assert queued == [[doc]]
    ai_tasks.index_document.run(doc)                                     # already chunked: no new job
    assert queued == [[doc]]
