"""Entity resolution (Phase 2, Task 9): the rules, the merge of two nodes, the model's decision on close
names."""

import json

import pytest
from sqlalchemy import func, select

from scraper.ai.cache import ModelCache
from scraper.ai.fake import FakeChat, FakeEmbeddings
from scraper.db.models import EMBED_DIM, KgAlias, KgEdge, KgEvidence, KgMerge, KgNode
from scraper.db.session import session_scope
from scraper.graph.resolve import Resolver, generic_base, loose_key, preparation_base
from scraper.graph.store import GraphStore, NodeInfo
from tests.test_graph_store import add_chunk, rows, save

# ---------------------------------------------------------------- the rules


@pytest.mark.parametrize("a, b", [("Tomato Purée", "tomato puree"), ("corn starch", "Cornstarch"),
                                  ("Low Sodium", "low-sodium"), ("Green Chilies", "green chily")])
def test_spellings_of_one_name_have_one_loose_key(a, b):
    assert loose_key(a) == loose_key(b)


def test_different_names_keep_different_loose_keys():
    assert loose_key("sesame oil") != loose_key("sesame seeds")
    assert loose_key("brown sugar") != loose_key("sugar")


@pytest.mark.parametrize("name, base", [
    ("Grated Cheddar Cheese", ("cheddar cheese", "grated")),
    ("onion, diced", ("onion", "diced")),
    ("finely chopped parsley", ("parsley", "finely chopped")),
    ("ground beef", None),                       # ground beef is another product than beef
    ("toasted sesame oil", None),
    ("onion, sweet", None),                      # "sweet" is a kind of onion, not a preparation
    ("chopped", None),
])
def test_preparation_words(name, base):
    assert preparation_base(name) == base


@pytest.mark.parametrize("type_, name, base", [
    ("Region", "Mexican cuisine", ("Mexico", True)),
    ("Region", "USA", ("United States", True)),
    ("Region", "The United States", ("united states", False)),
    ("Region", "Mexico", None),
    ("Diet", "vegan cuisine", ("vegan", False)),
    ("Diet", "Atkins Diet", ("atkins", False)),
    ("Ingredient", "corn starch", None),         # no generic words for ingredients
])
def test_generic_words_and_places(type_, name, base):
    assert generic_base(NodeInfo(1, type_, name, "")) == base


# ---------------------------------------------------------------- merging, in the database

TEXT = ("Mexican Rice\n- 1 cup corn starch\n- 2 tbsp cornstarch\n- 1 cup grated cheddar cheese\n"
        "- cheddar cheese to top\nCuisine | Mexican cuisine, Mexico\n- 1 tsp fermented garlic")


def reply(nodes, edges):
    return {"nodes": [{"id": f"n{i}", "type": t, "name": n} for i, (t, n) in enumerate(nodes, 1)],
            "edges": [{"source": "r", "target": f"n{i}", "type": kind, "quote": q} for i, kind, q in edges]}


SAMPLE = reply(
    [("Ingredient", "corn starch"), ("Ingredient", "cornstarch"), ("Ingredient", "Grated Cheddar Cheese"),
     ("Ingredient", "cheddar cheese"), ("Region", "Mexican cuisine"), ("Region", "Mexico")],
    [(1, "USES", "1 cup corn starch"), (2, "USES", "2 tbsp cornstarch"),
     (3, "USES", "1 cup grated cheddar cheese"), (5, "FROM_REGION", "Mexican cuisine")])


@pytest.fixture
def store(db_engine):
    return GraphStore(db_engine)


def resolver(db_engine, store, answer='{"same": false, "reason": "different"}', **kw):
    return Resolver(store, cache=ModelCache(db_engine), chat=FakeChat(answer),
                    embedder=FakeEmbeddings(dim=EMBED_DIM), **kw)


def node(engine, name):
    found = rows(engine, KgNode, KgNode.name == name)
    return found[0] if found else None


@pytest.mark.integration
def test_the_rules_merge_spellings_preparations_and_places(db_engine, store):
    add_chunk(db_engine, text=TEXT)
    save(store, SAMPLE, recipe_name="Mexican Rice")
    r = resolver(db_engine, store)
    r.by_spelling(None)
    r.by_generic_words(None)
    r.by_preparation(None)
    assert dict(r.result.merged) == {"spelling": 1, "region": 1, "preparation": 1}

    # corn starch / cornstarch: one node, the recipe's two USES edges are one with both quotes
    assert node(db_engine, "corn starch") is None
    starch = node(db_engine, "cornstarch")
    uses, = rows(db_engine, KgEdge, KgEdge.target_id == starch.id)
    quotes = {e.quote for e in rows(db_engine, KgEvidence, KgEvidence.edge_id == uses.id)}
    assert quotes == {"1 cup corn starch", "2 tbsp cornstarch"}
    # grated cheddar cheese -> cheddar cheese, "grated" kept on the recipe's edge
    cheese = node(db_engine, "cheddar cheese")
    assert node(db_engine, "Grated Cheddar Cheese") is None
    edge, = rows(db_engine, KgEdge, KgEdge.target_id == cheese.id)
    assert edge.properties == {"preparation": "grated"}
    # Mexican cuisine -> Mexico, with its FROM_REGION edge
    mexico = node(db_engine, "Mexico")
    assert node(db_engine, "Mexican cuisine") is None
    assert len(rows(db_engine, KgEdge, KgEdge.target_id == mexico.id, KgEdge.type == "FROM_REGION")) == 1

    aliases = {a.alias: a.source for a in rows(db_engine, KgAlias)}
    assert aliases == {"corn starch": "resolved", "Grated Cheddar Cheese": "resolved",
                       "Mexican cuisine": "resolved"}
    assert {m.method for m in rows(db_engine, KgMerge)} == {"spelling", "preparation", "region"}


@pytest.mark.integration
def test_a_later_extraction_of_a_merged_name_lands_on_the_kept_node(db_engine, store):
    add_chunk(db_engine, text=TEXT)
    save(store, SAMPLE, recipe_name="Mexican Rice")
    resolver(db_engine, store).by_spelling(None)
    other = "https://en.wikibooks.org/wiki/Cookbook:Custard"
    add_chunk(db_engine, text="Custard\n- 1 tbsp corn starch", url=other)
    save(store, reply([("Ingredient", "Corn Starch")], [(1, "USES", "1 tbsp corn starch")]),
         recipe_name="Custard", url=other)
    starch = node(db_engine, "cornstarch")
    assert rows(db_engine, KgNode, KgNode.type == "Ingredient", KgNode.key == "corn starch") == []
    assert len(rows(db_engine, KgEdge, KgEdge.target_id == starch.id)) == 2      # Mexican Rice and Custard


@pytest.mark.integration
def test_an_edge_between_the_two_names_goes_and_properties_are_kept(db_engine, store):
    add_chunk(db_engine, text="Fermentation, also called fermenting, turns sugar into acid over days.")
    found = {"nodes": [{"id": "n1", "type": "Ingredient", "name": "yoghurt",
                        "properties": {"description": "Fermentation, also called fermenting, turns sugar"}},
                       {"id": "n2", "type": "Ingredient", "name": "yogurt"}],
             "edges": [{"source": "n1", "target": "n2", "type": "VARIANT_OF", "quote": "also called fermenting"}]}
    save(store, found, recipe_name=None)
    keep, gone = node(db_engine, "yogurt"), node(db_engine, "yoghurt")
    assert store.merge(keep.id, gone.id, method="model", score=0.97, reason="spelling") == 1
    assert rows(db_engine, KgEdge) == []                                       # it would point to itself
    kept = node(db_engine, "yogurt")
    assert kept.properties == {"description": "Fermentation, also called fermenting, turns sugar"}
    assert store.merge(keep.id, gone.id, method="model") is None               # already merged
    merge, = store.merges()
    assert (merge["kept_name"], merge["merged_name"], merge["method"], merge["score"]) == \
        ("yogurt", "yoghurt", "model", 0.97)


@pytest.mark.integration
def test_a_place_without_a_node_is_renamed(db_engine, store):
    add_chunk(db_engine, text="Bibimbap\nCuisine | Korean Cuisine")
    save(store, reply([("Region", "Korean Cuisine")], [(1, "FROM_REGION", "Korean Cuisine")]),
         recipe_name="Bibimbap")
    r = resolver(db_engine, store)
    r.by_generic_words(None)
    assert r.result.renamed == 1
    korea = node(db_engine, "Korea")
    assert korea.key == "korea" and len(rows(db_engine, KgEdge, KgEdge.target_id == korea.id)) == 1
    assert {a.alias for a in rows(db_engine, KgAlias)} == {"Korean Cuisine"}


# ---------------------------------------------------------------- close names, decided by the model

TECHNIQUES = ("Pickles\nFermentation, fermenting and pickling are old ways to keep green bell pepper and "
              "yellow bell pepper.")


def same_if_ferment(prompt):
    names = {line[3:] for line in prompt.splitlines() if line.startswith(("A: ", "B: "))}
    same = names == {"fermentation", "fermenting"}
    return json.dumps({"same": same, "reason": "same technique" if same else "different things"})


@pytest.mark.integration
def test_the_model_decides_close_names_and_a_second_run_asks_the_cache(db_engine, store):
    add_chunk(db_engine, text=TECHNIQUES)
    save(store, reply([("Technique", "fermentation"), ("Technique", "fermenting"), ("Technique", "pickling"),
                       ("Ingredient", "green bell pepper"), ("Ingredient", "yellow bell pepper")], []),
         recipe_name="Pickles")
    r = resolver(db_engine, store, same_if_ferment, threshold=-1.0)    # fake vectors: every pair is close
    r.by_model(None)
    assert r.result.embedded == 5
    assert r.result.merged == {"model": 1}
    assert node(db_engine, "fermentation") is None and node(db_engine, "fermenting") is not None  # shorter
    asked = {frozenset((d.a, d.b)): d.same for d in r.result.decisions}
    assert asked[frozenset(("fermentation", "fermenting"))] is True
    assert asked[frozenset(("green bell pepper", "yellow bell pepper"))] is False
    assert r.result.asked == 4                      # 3 technique pairs, 1 ingredient pair

    again = resolver(db_engine, store, same_if_ferment, threshold=-1.0)
    again.by_model(None)
    assert again.result.embedded == 0 and again.result.merged == {}
    assert again.result.from_cache == again.result.asked                       # nothing sent to the model


@pytest.mark.integration
def test_a_more_specific_name_is_never_asked_and_dry_run_changes_nothing(db_engine, store):
    add_chunk(db_engine, text="Salsa\n- 1 onion\n- 1 red onion\n- corn starch, cornstarch")
    save(store, reply([("Ingredient", "onion"), ("Ingredient", "red onion"), ("Ingredient", "corn starch"),
                       ("Ingredient", "cornstarch")], []), recipe_name="Salsa")
    chat_said = []
    r = resolver(db_engine, store, lambda p: chat_said.append(p) or '{"same": true, "reason": "x"}',
                 threshold=-1.0, dry_run=True)
    result = r.run()
    assert result.merged["spelling"] == 1 and result.renamed == 0
    assert chat_said and not any("A: onion\nB: red onion" in p for p in chat_said)
    with session_scope(db_engine) as s:
        assert s.scalar(select(func.count()).select_from(KgNode)) == 5          # recipe + 4: nothing merged
        assert s.scalar(select(func.count()).select_from(KgMerge)) == 0



@pytest.mark.parametrize("a, b, same", [
    ("Boneless Chicken", "Chicken Boneless", True), ("broiled", "broiling", True),
    ("shredded monterey jack cheese", "shredded Monterrey Jack cheese", True),
    ("powdered milk", "milk powder", True), ("Plain Non-fat Yogurt", "Plain Yogurt Nonfat", True),
    ("canned chicken", "canned beef", False), ("celery salt", "celery seed", False),
    ("cold water", "cool water", False), ("bleached flour", "unbleached flour", False),
    ("medium pot with lid", "large pot with lid", False), ("White Or Yellow Onion", "Red Or White Onion", False),
])
def test_the_word_check_next_to_the_model(a, b, same):
    """The model alone says "same" for most close names (canned chicken / canned beef): a merge also needs
    the same words, up to spelling, order and word form."""
    from scraper.graph.resolve import same_words
    assert same_words(a, b) is same
