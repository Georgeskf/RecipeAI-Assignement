"""Saving what was extracted from a chunk (Phase 2, Task 8): identity, aliases, merged properties,
evidence, and a second save that changes nothing."""

import pytest
from sqlalchemy import func, select

from scraper.db.models import ChunkRow, Document, KgAlias, KgEdge, KgEvidence, KgExtraction, KgNode
from scraper.db.session import session_scope
from scraper.graph.ontology import validate_extraction
from scraper.graph.store import GraphStore, RecipeRef
from tests.test_chunk_store import add_page

pytestmark = pytest.mark.integration

URL = "https://en.wikibooks.org/wiki/Cookbook:African_Salad_II"
TEXT = "African Salad II\n- 1 cup utazi leaves, sliced\n- 2 tbsp palm oil\nUtazi (arokeke) is bitter."
REPLY = {
    "nodes": [{"id": "n1", "type": "Ingredient", "name": "Utazi", "aliases": ["arokeke"],
               "properties": {"description": "Utazi (arokeke) is bitter."}},
              {"id": "n2", "type": "Ingredient", "name": "palm oil"}],
    "edges": [{"source": "r", "target": "n1", "type": "USES", "quote": "1 cup utazi leaves",
               "properties": {"quantity": "1", "unit": "cup", "preparation": "sliced"}},
              {"source": "r", "target": "n2", "type": "USES", "quote": "2 tbsp palm oil",
               "properties": {"quantity": "2", "unit": "tbsp"}},
              {"source": "n2", "target": "n1", "type": "INVENTED", "quote": "palm oil"}],
}


def add_chunk(engine, text=TEXT, url=URL, position=0):
    doc_id, = add_page(engine, url=url)
    with session_scope(engine) as s:
        doc = s.get(Document, doc_id)
        chunk = ChunkRow(document_id=doc_id, page_id=doc.page_id, site_id="wikibooks", url=url, version=1,
                         scheme="sections", position=position, heading_path=["African Salad II"],
                         n_tokens=30, content_hash=f"{url}{position}", text=text)
        s.add(chunk)
        s.flush()
        return chunk.id, doc.page_id


@pytest.fixture
def store(db_engine):
    return GraphStore(db_engine)


def rows(engine, model, *where):
    with session_scope(engine) as s:
        return list(s.scalars(select(model).where(*where)))


def save(store, reply=REPLY, recipe_name="African Salad II", url=URL):
    chunk = next(c for c in store.chunks() if c.url == url)
    recipe = RecipeRef(recipe_name, url, chunk.page_id, "wikibooks") if recipe_name else None
    found = validate_extraction(reply, chunk.text, recipe=recipe_name)
    return chunk, store.save(chunk, recipe, found, model="qwen", prompt_version="extract@1",
                             seconds=12.3, input_tokens=900, output_tokens=150)


def test_nodes_edges_aliases_and_evidence_are_stored(db_engine, store):
    add_chunk(db_engine)
    chunk, saved = save(store)
    assert (saved.nodes, saved.edges, saved.aliases) == (3, 2, 1)
    recipe, = rows(db_engine, KgNode, KgNode.type == "Recipe")
    assert (recipe.name, recipe.key, recipe.page_id) == ("African Salad II", URL, chunk.page_id)
    utazi, = rows(db_engine, KgNode, KgNode.key == "utazi")
    assert utazi.name == "Utazi" and utazi.properties == {"description": "Utazi (arokeke) is bitter."}
    alias, = rows(db_engine, KgAlias)
    assert (alias.node_id, alias.key) == (utazi.id, "arokeke")
    uses, = rows(db_engine, KgEdge, KgEdge.target_id == utazi.id)
    assert uses.source_id == recipe.id and uses.properties == {"quantity": "1", "unit": "cup",
                                                                "preparation": "sliced"}
    evidence = rows(db_engine, KgEvidence)
    assert len(evidence) == 5 and {e.url for e in evidence} == {URL}
    assert {e.quote for e in evidence if e.edge_id} == {"1 cup utazi leaves", "2 tbsp palm oil"}
    done, = rows(db_engine, KgExtraction)
    assert (done.status, done.n_nodes, done.n_edges, done.n_rejected) == ("ok", 3, 2, 1)
    assert done.rejected[0]["reason"].startswith("unknown edge type")
    assert (done.input_tokens, done.output_tokens, done.seconds) == (900, 150, 12.3)


def test_saving_the_same_chunk_twice_changes_nothing(db_engine, store):
    add_chunk(db_engine)
    save(store)
    save(store)
    with session_scope(db_engine) as s:
        counts = [s.scalar(select(func.count()).select_from(t))
                  for t in (KgNode, KgEdge, KgAlias, KgEvidence, KgExtraction)]
    assert counts == [3, 2, 1, 5, 1]


def test_a_name_known_as_alias_finds_its_node_and_stored_properties_win(db_engine, store):
    add_chunk(db_engine)
    save(store)
    other = "https://en.wikibooks.org/wiki/Cookbook:Utazi"
    add_chunk(db_engine, text="Arokeke (Gongronema latifolium) is a plant. It is very bitter indeed.",
              url=other)
    reply = {"nodes": [{"id": "n1", "type": "Ingredient", "name": "arokeke",
                        "properties": {"description": "It is very bitter indeed.",
                                       "scientific_name": "Gongronema latifolium"}}],
             "edges": []}
    save(store, reply, recipe_name=None, url=other)
    utazi, = rows(db_engine, KgNode, KgNode.type == "Ingredient", KgNode.key.in_(["utazi", "arokeke"]))
    assert utazi.key == "utazi"                                          # no second node
    assert utazi.properties == {"description": "Utazi (arokeke) is bitter.",    # the stored one wins
                                "scientific_name": "Gongronema latifolium"}     # a new one is added
    assert len(rows(db_engine, KgEvidence, KgEvidence.node_id == utazi.id)) == 2


def test_an_alias_that_is_another_nodes_name_is_not_added(db_engine, store):
    add_chunk(db_engine)
    reply = {"nodes": [{"id": "n1", "type": "Ingredient", "name": "palm oil"},
                       {"id": "n2", "type": "Ingredient", "name": "utazi", "aliases": ["palm oil"]}],
             "edges": []}
    _, saved = save(store, reply)
    assert saved.aliases == 0 and rows(db_engine, KgAlias) == []


def test_a_recipe_is_one_node_per_url_even_with_the_same_name(db_engine, store):
    add_chunk(db_engine)
    other = "https://en.wikibooks.org/wiki/Cookbook:African_Salad_III"
    add_chunk(db_engine, url=other)
    save(store)
    save(store, url=other)
    recipes = rows(db_engine, KgNode, KgNode.type == "Recipe")
    assert sorted(r.key for r in recipes) == [URL, other]
    assert len(rows(db_engine, KgNode, KgNode.key == "utazi")) == 1     # the ingredient is shared


def test_deleting_the_chunk_removes_its_evidence_and_extraction_row(db_engine, store):
    chunk_id, _ = add_chunk(db_engine)
    save(store)
    with session_scope(db_engine) as s:
        s.delete(s.get(ChunkRow, chunk_id))
    assert rows(db_engine, KgEvidence) == [] and rows(db_engine, KgExtraction) == []
    assert len(rows(db_engine, KgNode)) == 3          # nodes and edges stay: cleaning them up is Task 9


def test_saving_again_removes_what_no_chunk_proves_any_more(db_engine, store):
    add_chunk(db_engine)
    save(store)
    chunk = store.chunks()[0]
    found = validate_extraction({"nodes": [REPLY["nodes"][0]], "edges": [REPLY["edges"][0]]}, chunk.text,
                                recipe="African Salad II")
    store.save(chunk, RecipeRef("African Salad II", URL, chunk.page_id, "wikibooks"), found, model="qwen",
               prompt_version="extract@1", seconds=1.0, recheck=True)
    assert sorted(n.key for n in rows(db_engine, KgNode)) == [URL, "utazi"]       # palm oil is gone
    assert len(rows(db_engine, KgEdge)) == 1
    done, = rows(db_engine, KgExtraction)
    assert (done.n_edges, done.seconds, done.input_tokens) == (1, 12.3, 900)      # the first run's numbers


def test_done_lists_chunks_of_the_current_prompt_only(db_engine, store):
    chunk_id, _ = add_chunk(db_engine)
    assert store.done([chunk_id], "extract@1") == set()
    save(store)
    assert store.done([chunk_id], "extract@1") == {chunk_id}
    assert store.done([chunk_id], "extract@2") == set()
