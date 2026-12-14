"""Graph extraction (Phase 2, Task 8): which chunks are sent to the model and about which recipe, and the
extraction of a document with the fake chat model (saved, resumed, bad JSON recorded)."""

import json

import pytest
from sqlalchemy import func, select

from scraper.ai.cache import ModelCache
from scraper.ai.fake import FakeChat
from scraper.db.models import ChunkRow, Document, KgEdge, KgEvidence, KgExtraction, KgNode
from scraper.db.session import session_scope
from scraper.graph.extract import extract_document, page_kind, recheck_document, target, to_extract
from scraper.graph.store import ChunkInfo, GraphStore
from tests.test_chunk_store import add_page

WB = "https://en.wikibooks.org/wiki/Cookbook:"


def chunk(site="wikibooks", title="Cookbook:Canjeero", path=("Canjeero", "Ingredients"), fields=None,
          n_tokens=40, source_url=None, url=WB + "Canjeero"):
    return ChunkInfo(id=1, document_id=1, page_id=7, site_id=site, url=url, version=1,
                     heading_path=list(path), text="1 cup self-rising flour", n_tokens=n_tokens,
                     source_url=source_url, title=title,
                     fields={"ingredients": ["1 cup flour"]} if fields is None else fields)


# ---------------------------------------------------------------- which chunks, which recipe

def test_wikibooks_page_kinds():
    assert page_kind("wikibooks", "Cookbook:Canjeero", {"ingredients": ["flour"]}) == "recipe"
    assert page_kind("wikibooks", "Cookbook:Bread", {"categories": ["Easy recipes"]}) == "recipe"
    assert page_kind("wikibooks", "Cookbook:Utazi", {"categories": ["Ingredients", "Vegetables"]}) \
        == "ingredient"
    assert page_kind("wikibooks", "Cookbook:Griddle", {"categories": ["Cookbook equipment"]}) is None
    assert page_kind("wikibooks", "Category:Recipes for cake", {"categories": ["Recipes"]}) is None
    assert page_kind("eatfresh", "Slow Cooker Lentil Soup", {}) == "recipe"


def test_a_wikibooks_recipe_chunk_is_about_its_page():
    goal = target(chunk())
    assert goal.recipe.name == "Canjeero" and goal.recipe.key == WB + "Canjeero"
    assert goal.recipe.page_id == 7 and goal.recipe.site_id == "wikibooks"


def test_an_ingredient_page_has_no_recipe():
    goal = target(chunk(title="Cookbook:Utazi", path=("Utazi", "Characteristics"),
                        fields={"categories": ["Ingredients"]}))
    assert goal is not None and goal.recipe is None


def test_a_reciperadar_chunk_is_about_its_listed_recipe():
    page = "https://www.reciperadar.com/#search?ingredients=chickpea&page=13"
    goal = target(chunk(site="reciperadar", title="RecipeRadar: recipes with chickpea, page 13",
                        path=("RecipeRadar: recipes with chickpea, page 13", "Roasted Red Pepper Hummus"),
                        source_url="https://tastykitchen.com/roasted-red-pepper-hummus/", url=page))
    assert goal.recipe.name == "Roasted Red Pepper Hummus"
    assert goal.recipe.key == "https://tastykitchen.com/roasted-red-pepper-hummus/"
    intro = chunk(site="reciperadar", title="RecipeRadar", path=("RecipeRadar: recipes with chickpea",),
                  url=page)
    assert target(intro) is None


@pytest.mark.parametrize("heading", ["References", "See also", "Notes, tips, and variations",
                                     "Notes, tips and variations", "Chef's Tips", "Recipes", "Gallery",
                                     "Procedure", "Directions", "Slow Cooker Directions 6 hours"])
def test_sections_with_nothing_for_the_graph_are_skipped(heading):
    assert target(chunk(path=("Canjeero", heading))) is None


def test_tiny_chunks_and_unused_pages_are_skipped():
    assert target(chunk(n_tokens=3)) is None
    assert target(chunk(title="Cookbook:Griddle", fields={"categories": ["Cookbook equipment"]})) is None


@pytest.mark.parametrize("heading", ["Ingredients", "Recipe facts", "What you'll need", "Equipment",
                                     "Characteristics", "Varieties"])
def test_recipe_sections_are_kept(heading):
    assert target(chunk(path=("Canjeero", heading))) is not None
    assert target(chunk(path=("Canjeero",))) is not None                 # the intro


# ---------------------------------------------------------------- extraction with the fake model

TEXT = "- 1 cup self-rising flour\n- 2 eggs"
REPLY = json.dumps({
    "nodes": [{"id": "n1", "type": "Ingredient", "name": "self-rising flour"},
              {"id": "n2", "type": "Ingredient", "name": "egg"}],
    "edges": [{"source": "r", "target": "n1", "type": "USES", "quote": "1 cup self-rising flour",
               "properties": {"quantity": "1", "unit": "cup"}},
              {"source": "r", "target": "n2", "type": "USES", "quote": "2 eggs",
               "properties": {"quantity": "2"}}]})


def add_document(engine, texts):
    """A Wikibooks recipe page whose current version has one `sections` chunk per text."""
    doc_id, = add_page(engine, url=WB + "Canjeero")
    with session_scope(engine) as s:
        doc = s.get(Document, doc_id)
        doc.title, doc.fields = "Cookbook:Canjeero", {"ingredients": ["1 cup self-rising flour"]}
        for i, (heading, text) in enumerate(texts):
            s.add(ChunkRow(document_id=doc_id, page_id=doc.page_id, site_id="wikibooks", url=doc.url,
                           version=1, scheme="sections", position=i, heading_path=["Canjeero", heading],
                           text=text, n_tokens=40, content_hash=f"c{i}"))
    return doc_id


def counts(engine):
    with session_scope(engine) as s:
        return [s.scalar(select(func.count()).select_from(t)) for t in (KgNode, KgEdge, KgExtraction)]


@pytest.mark.integration
def test_a_document_is_extracted_then_skipped_on_the_second_run(db_engine):
    doc = add_document(db_engine, [("Ingredients", TEXT), ("References", "Some book, 1999, page 12.")])
    chat, store, cache = FakeChat(REPLY), GraphStore(db_engine), ModelCache(db_engine)
    result = extract_document(doc, store=store, cache=cache, chat=chat)
    assert (result.chunks, result.skipped, result.nodes, result.edges) == (1, 1, 3, 2)
    assert len(chat.calls) == 1 and "Canjeero" in chat.calls[0] and TEXT in chat.calls[0]
    assert counts(db_engine) == [3, 2, 1]

    again = extract_document(doc, store=store, cache=cache, chat=chat)
    assert (again.chunks, again.already) == (0, 1) and len(chat.calls) == 1
    assert to_extract(store) == {}


@pytest.mark.integration
def test_a_reply_that_is_not_json_is_recorded_and_not_sent_again(db_engine):
    doc = add_document(db_engine, [("Ingredients", TEXT)])
    store = GraphStore(db_engine)
    assert to_extract(store) == {doc: 1}
    result = extract_document(doc, store=store, cache=ModelCache(db_engine), chat=FakeChat("Sorry, I can't"))
    assert result.bad_json == 1
    with session_scope(db_engine) as s:
        row = s.scalar(select(KgExtraction))
    assert row.status == "bad_json" and row.rejected[0]["reason"] == "the reply is not JSON"
    assert to_extract(store) == {}


@pytest.mark.integration
def test_a_model_error_keeps_the_chunks_already_done(db_engine):
    from scraper.ai import ModelError
    doc = add_document(db_engine, [("Ingredients", TEXT), ("Equipment", "Fry the batter in a wok.")])

    def answer(prompt):
        if "in a wok" in prompt:
            raise ModelError("connection refused", retryable=True)
        return REPLY
    store = GraphStore(db_engine)
    with pytest.raises(ModelError):
        extract_document(doc, store=store, cache=ModelCache(db_engine), chat=FakeChat(answer))
    assert to_extract(store) == {doc: 1}                         # the first chunk is saved, one to go


@pytest.mark.integration
def test_a_recheck_drops_edges_a_new_rule_rejects_without_calling_the_model(db_engine, monkeypatch):
    from scraper.graph import ontology
    shifted = json.dumps({"nodes": [*json.loads(REPLY)["nodes"], {"id": "n3", "type": "Ingredient",
                                                                    "name": "milk"}], "edges": [
        {"source": "r", "target": "n1", "type": "USES", "quote": "2 eggs"},      # flour with the eggs' line
        {"source": "r", "target": "n2", "type": "USES", "quote": "2 eggs"},
        {"source": "r", "target": "n3", "type": "USES", "quote": "2 eggs"}]})    # milk is not in the chunk
    doc = add_document(db_engine, [("Ingredients", TEXT)])
    store, cache = GraphStore(db_engine), ModelCache(db_engine)
    with monkeypatch.context() as before_the_rule:
        before_the_rule.setattr(ontology, "NAMED_IN_QUOTE", set())
        extract_document(doc, store=store, cache=cache, chat=FakeChat(shifted))
    assert counts(db_engine) == [4, 3, 1]

    chat = FakeChat(down)
    result = recheck_document(doc, store=store, cache=cache, chat=chat)
    assert (result.chunks, result.edges, result.rejected) == (1, 2, 1) and chat.calls == []
    assert counts(db_engine) == [4, 2, 1]                        # milk's edge is gone, the node stays
    with session_scope(db_engine) as s:
        quotes = set(s.scalars(select(KgEvidence.quote).where(KgEvidence.edge_id.is_not(None))))
    assert quotes == {"1 cup self-rising flour", "2 eggs"}       # flour got its own line


@pytest.mark.integration
def test_a_recheck_never_calls_the_model(db_engine):
    from scraper.ai import ModelError
    from scraper.graph.extract import extract_chunk
    doc = add_document(db_engine, [("Ingredients", TEXT)])
    store = GraphStore(db_engine)
    chunk, = store.chunks(document_ids=[doc])
    chat = FakeChat(REPLY)
    with pytest.raises(ModelError, match="no cached reply"):
        extract_chunk(chunk, target(chunk), store=store, cache=ModelCache(db_engine), chat=chat, recheck=True)
    assert chat.calls == []


# ---------------------------------------------------------------- the ai-worker job

class RetryRequested(Exception):
    pass


@pytest.fixture
def job(db_engine, monkeypatch):
    """Run the extract job with a given chat model and number of earlier tries; retries are recorded."""
    from scraper.jobs import CrawlStore
    from scraper.worker import ai_tasks
    monkeypatch.setattr(ai_tasks, "GraphStore", lambda: GraphStore(db_engine))
    monkeypatch.setattr(ai_tasks, "ModelCache", lambda: ModelCache(db_engine))
    monkeypatch.setattr(ai_tasks, "CrawlStore", lambda: CrawlStore(db_engine))
    countdowns = []

    def fake_retry(countdown=None, exc=None, max_retries=None):
        countdowns.append(countdown)
        return RetryRequested()
    monkeypatch.setattr(ai_tasks.extract_document, "retry", fake_retry)

    def run_job(document_id, chat, retries=0):
        monkeypatch.setattr(ai_tasks, "get_chat_model", lambda settings: chat)
        ai_tasks.extract_document.push_request(retries=retries)
        try:
            return ai_tasks.extract_document.run(document_id)
        finally:
            ai_tasks.extract_document.pop_request()
    run_job.countdowns = countdowns
    return run_job


def down(prompt):
    from scraper.ai import ModelError
    raise ModelError("connection refused", retryable=True)


@pytest.mark.integration
def test_the_job_extracts_a_document(db_engine, job):
    doc = add_document(db_engine, [("Ingredients", TEXT)])
    assert job(doc, FakeChat(REPLY)) == {"document_id": doc, "chunks": 1, "nodes": 3, "edges": 2,
                                         "rejected": 0, "bad_json": 0}


@pytest.mark.integration
def test_the_job_retries_then_goes_to_the_dead_letter_queue_and_comes_back(db_engine, job, monkeypatch):
    from scraper import control
    from scraper.jobs import CrawlStore
    from scraper.worker import ai_tasks
    doc = add_document(db_engine, [("Ingredients", TEXT)])
    with pytest.raises(RetryRequested):
        job(doc, FakeChat(down))
    assert len(job.countdowns) == 1
    assert job(doc, FakeChat(down), retries=ai_tasks.MAX_RETRIES)["dead_letter"] == "connection refused"
    letter, = CrawlStore(db_engine).dead_letters()
    assert (letter.job, letter.document_id) == ("extract", doc)

    queued = []
    monkeypatch.setattr(ai_tasks, "publish_extract_jobs", queued.extend)
    assert control.retry_dead_letter(letter.id, CrawlStore(db_engine))
    assert queued == [doc]


@pytest.mark.integration
def test_stats_and_node_lookup(db_engine):
    doc = add_document(db_engine, [("Ingredients", TEXT)])
    store = GraphStore(db_engine)
    extract_document(doc, store=store, cache=ModelCache(db_engine), chat=FakeChat(REPLY))
    stats = store.stats()
    site, = stats["sites"]
    assert (site["site"], site["chunks"], site["nodes"], site["edges"]) == ("wikibooks", 1, 3, 2)
    assert stats["nodes"] == {"Ingredient": 2, "Recipe": 1} and stats["edges"] == {"USES": 2}
    assert stats["evidence"] == 5 and stats["reasons"] == []
    flour, = store.find("Self-rising flour")
    edge, = flour["edges"]
    assert (edge["type"], edge["out"], edge["other"]) == ("USES", False, "Recipe:Canjeero")
    assert edge["properties"] == {"quantity": "1", "unit": "cup"} and edge["urls"] == [WB + "Canjeero"]
    assert store.find("nothing like this") == []
