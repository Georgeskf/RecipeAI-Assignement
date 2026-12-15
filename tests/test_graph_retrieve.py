"""Graph retrieval and GraphRAG answers (Phase 2, Task 10): seeds, the WITH RECURSIVE walk, facts with
their page, and answers that cite the chunk a fact was extracted from. The LLM is FakeChat."""

import json

import pytest

from scraper.ai.cache import ModelCache
from scraper.ai.fake import FakeChat
from scraper.graph.answer import graph_answer
from scraper.graph.ontology import validate_extraction
from scraper.graph.retrieve import Retrieved, edge_sentence, find_seeds, retrieve
from scraper.graph.store import GraphStore, RecipeRef
from scraper.rag.answer import REFUSAL
from tests.test_answer import hit
from tests.test_graph_store import add_chunk

pytestmark = pytest.mark.integration

WB = "https://en.wikibooks.org/wiki/Cookbook:"
CANJEERO, PORRIDGE, SORGHUM = WB + "Canjeero", WB + "Sorghum_Porridge", WB + "Sorghum"
EATFRESH = "https://eatfresh.org/recipe/canjeero"


def save(store, url, reply, recipe=None, site="wikibooks"):
    chunk = next(c for c in store.chunks() if c.url == url)
    ref = RecipeRef(recipe, url, chunk.page_id, site) if recipe else None
    store.save(chunk, ref, validate_extraction(reply, chunk.text, recipe=recipe), model="qwen",
               prompt_version="extract@1", seconds=1.0, input_tokens=1, output_tokens=1)
    return chunk


@pytest.fixture
def graph(db_engine):
    """Canjeero uses sorghum flour (1 edge), which is made from sorghum (2 edges), which comes from Africa
    (3 edges). Sorghum Porridge uses the same flour: another recipe, not a fact about Canjeero."""
    store = GraphStore(db_engine)
    add_chunk(db_engine, url=CANJEERO,
              text="Canjeero (Somali Pancake)\nA flat pancake from Somalia.\n- 2 cups sorghum flour\n- water")
    add_chunk(db_engine, url=PORRIDGE, text="Sorghum Porridge\n- 1 cup sorghum flour")
    add_chunk(db_engine, url=SORGHUM,
              text="Sorghum\nSorghum (Sorghum bicolor) is a grain from Africa.\nSorghum flour is ground sorghum.")
    add_chunk(db_engine, url=EATFRESH, text="Canjeero\n- 1 cup teff flour")
    save(store, CANJEERO, {"nodes": [{"id": "f", "type": "Ingredient", "name": "sorghum flour"},
                                     {"id": "s", "type": "Region", "name": "Somalia"}],
                           "edges": [{"source": "r", "target": "f", "type": "USES", "quote": "2 cups sorghum flour",
                                      "properties": {"quantity": "2", "unit": "cups"}},
                                     {"source": "r", "target": "s", "type": "FROM_REGION",
                                      "quote": "A flat pancake from Somalia"}]},
         recipe="Canjeero (Somali Pancake)")
    save(store, PORRIDGE, {"nodes": [{"id": "f", "type": "Ingredient", "name": "sorghum flour"}],
                           "edges": [{"source": "r", "target": "f", "type": "USES",
                                      "quote": "1 cup sorghum flour"}]}, recipe="Sorghum Porridge")
    save(store, SORGHUM, {"nodes": [{"id": "g", "type": "Ingredient", "name": "sorghum",
                                     "properties": {"scientific_name": "Sorghum bicolor"}},
                                    {"id": "f", "type": "Ingredient", "name": "sorghum flour"},
                                    {"id": "a", "type": "Region", "name": "Africa"}],
                          "edges": [{"source": "f", "target": "g", "type": "MADE_FROM",
                                     "quote": "Sorghum flour is ground sorghum"},
                                    {"source": "g", "target": "a", "type": "ORIGINATES_IN",
                                     "quote": "a grain from Africa"}]})
    save(store, EATFRESH, {"nodes": [{"id": "t", "type": "Ingredient", "name": "teff flour"}],
                           "edges": [{"source": "r", "target": "t", "type": "USES", "quote": "1 cup teff flour"}]},
         recipe="Canjeero", site="eatfresh")
    return store


def names(seeds):
    return [s.name for s in seeds]


def texts(found):
    return [f.text for f in found.facts]


def test_recipes_are_found_by_name_also_without_the_part_in_brackets(db_engine, graph):
    recipes, mentioned = find_seeds("What goes in canjeero from Somalia?", engine=db_engine)
    assert sorted(names(recipes)) == ["Canjeero", "Canjeero (Somali Pancake)"]
    assert names(mentioned) == ["Somalia"]
    recipes, _ = find_seeds("How do I cook Canjeero (Somali Pancake)?", engine=db_engine)
    assert names(recipes) == ["Canjeero (Somali Pancake)"]                  # the longest name wins


def test_a_site_or_the_hybrid_hits_choose_between_recipes_of_one_name(db_engine, graph):
    recipes, _ = find_seeds("What flour does the EatFresh canjeero use?", engine=db_engine)
    assert names(recipes) == ["Canjeero"]
    eatfresh_doc = next(c.document_id for c in graph.chunks() if c.url == EATFRESH)
    recipes, _ = find_seeds("canjeero flour", engine=db_engine, hit_documents=[eatfresh_doc])
    assert names(recipes) == ["Canjeero", "Canjeero (Somali Pancake)"]     # ranked by the hits


def test_the_walk_goes_two_edges_and_not_to_other_recipes_of_a_shared_ingredient(db_engine, graph):
    found = retrieve("Where does the grain in Canjeero (Somali Pancake) come from?", engine=db_engine)
    assert set(texts(found)) == {"Canjeero (Somali Pancake) uses 2 cups sorghum flour",
                                 "Canjeero (Somali Pancake) is a dish from Somalia",
                                 "sorghum flour is made from sorghum",
                                 "sorghum: scientific name Sorghum bicolor"}
    assert {f.hops for f in found.facts if "made from" in f.text} == {2}
    farther = retrieve("Where does the grain in Canjeero (Somali Pancake) come from?", engine=db_engine,
                       hops=3)
    assert "sorghum comes from Africa" in texts(farther)
    assert not any("Porridge" in t for t in texts(farther))                 # USES is not walked backwards


def test_every_fact_keeps_the_page_it_was_extracted_from(db_engine, graph):
    found = retrieve("Canjeero (Somali Pancake) sorghum", engine=db_engine)
    by_text = {f.text: f for f in found.facts}
    uses = by_text["Canjeero (Somali Pancake) uses 2 cups sorghum flour"]
    assert (uses.url, uses.quote, uses.version) == (CANJEERO, "2 cups sorghum flour", 1)
    latin = by_text["sorghum: scientific name Sorghum bicolor"]
    assert latin.url == SORGHUM and "Sorghum (Sorghum bicolor) is a grain" in latin.quote


def test_a_mentioned_ingredient_is_a_seed_when_no_recipe_is_named(db_engine, graph):
    found = retrieve("What is sorghum flour made from?", engine=db_engine)
    assert found.recipes == [] and "sorghum flour" in names(found.mentioned)
    assert "sorghum flour is made from sorghum" in texts(found)


def test_the_similarity_of_a_fact_to_the_question_ranks_it(db_engine, graph):
    question = "Canjeero (Somali Pancake)"
    plain = retrieve(question, engine=db_engine)
    ranked = retrieve(question, engine=db_engine,
                      similarity=lambda sentences: [1.0 if "Africa" in s or "bicolor" in s else 0.0
                                                    for s in sentences])
    assert ranked.facts[0].text == "sorghum: scientific name Sorghum bicolor"
    assert plain.facts[0].text != ranked.facts[0].text


def test_edge_sentences():
    assert edge_sentence("USES", "Hummus", "tahini", {"quantity": "3/4", "unit": "cup",
                                                      "preparation": "stirred"}) == \
        "Hummus uses 3/4 cup tahini (stirred)"
    assert edge_sentence("LINKS_TO", "Apple Pie I", "Apple Pie II", {}) == \
        "The Apple Pie I page links to the Apple Pie II page"


# --------------------------------------------------------------------------- answers


@pytest.fixture
def cache(db_engine):
    return ModelCache(db_engine)


def test_a_graph_answer_cites_the_chunk_of_the_fact(db_engine, graph, cache):
    found = retrieve("What is sorghum flour made from?", engine=db_engine)
    n = texts(found).index("sorghum flour is made from sorghum") + 1
    passage = hit(99, WB + "Bread", ["Bread"], "Bake it.")
    chat = FakeChat(json.dumps({"answer": f"It is ground sorghum [{n}].", "sources": [n], "refused": False}))
    answer = graph_answer("What is sorghum flour made from?", found, [passage], chat=chat, cache=cache)
    assert not answer.refused and answer.answer == f"It is ground sorghum [{n}]."
    cited, = answer.citations
    assert cited.url == SORGHUM and cited.chunk_id == found.facts[n - 1].chunk_id
    assert "Sorghum flour is ground sorghum" in cited.excerpt
    assert [s["kind"] for s in answer.sources] == ["fact"] * len(found.facts) + ["passage"]
    assert f'"Sorghum flour is ground sorghum" ({SORGHUM})' in chat.calls[0]
    assert answer.prompt_version.startswith("graph_answer@")


def test_a_passage_can_be_cited_after_the_facts(db_engine, graph, cache):
    found = retrieve("What is sorghum flour made from?", engine=db_engine)
    n = len(found.facts) + 1
    chat = FakeChat(json.dumps({"answer": f"Bake it [{n}].", "refused": False}))
    answer = graph_answer("How long?", found, [hit(7, WB + "Bread", ["Bread"], "Bake it.")], chat=chat,
                          cache=cache)
    assert answer.citations[0].chunk_id == 7


def test_nothing_found_is_a_refusal_without_a_model_call(cache):
    chat = FakeChat()
    answer = graph_answer("What wine goes with falafel?", Retrieved(), [], chat=chat, cache=cache)
    assert answer.refused and answer.answer == REFUSAL and chat.calls == []


def test_places_are_kept_for_facts_two_edges_away(db_engine, graph, monkeypatch):
    question = "Canjeero (Somali Pancake) Somalia"                 # the 1-edge facts score higher
    assert [f.hops for f in retrieve(question, engine=db_engine, max_facts=2).facts] == [1, 1]
    monkeypatch.setattr("scraper.graph.retrieve.FAR_SHARE", 2)    # one place of two for the second hop
    first, second = sorted(f.hops for f in retrieve(question, engine=db_engine, max_facts=2).facts)
    assert first == 1 and second > 1
