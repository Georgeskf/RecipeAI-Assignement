"""The ontology (Phase 2, Task 7): types, identity keys and the check of what the LLM extracts."""

import re
from pathlib import Path

import pytest

from scraper.graph.ontology import (
    EDGE_TYPES,
    EXTRACTED_EDGES,
    NODE_TYPES,
    normalize_name,
    quote_in,
    validate_extraction,
)

DOC = (Path(__file__).parent.parent / "graph" / "ontology.md").read_text(encoding="utf-8")

CHUNK = """Ingredients:
- 2 cups flour
- 1 cup self-rising flour
- 1 teaspoon active dry yeast
Equipment:
- Griddle or non-stick frying pan
Cuisine | Somali"""


def test_the_sizes_required_by_the_brief_and_the_doc_agree():
    assert 4 <= len(NODE_TYPES) <= 8 and 5 <= len(EDGE_TYPES) <= 10
    doc_nodes = re.findall(r"^\| \*\*(\w+)\*\* \| [a-z]", DOC, re.M)
    doc_edges = re.findall(r"^\| \*\*([A-Z_]+)\*\* \| ", DOC, re.M)
    assert set(doc_nodes) == set(NODE_TYPES) and set(doc_edges) == set(EDGE_TYPES)
    assert "LINKS_TO" not in EXTRACTED_EDGES                    # built from the links table, not the LLM


@pytest.mark.parametrize("name, key", [
    ("Chickpeas", "chickpea"), (" Self-Rising  Flour ", "self-rising flour"), ("Tomatoes", "tomato"),
    ("berries", "berry"), ("Peaches", "peach"), ("hummus", "hummus"), ("Molasses", "molasses"),
    ("Brussels sprouts", "brussels sprout"), ("glass", "glass"), ("Garbanzo Beans.", "garbanzo bean"),
    ("Swiss", "swiss"), ("pea", "pea"),
])
def test_identity_keys(name, key):
    assert normalize_name(name) == key


def test_quotes_are_compared_on_letters_and_digits():
    assert quote_in("1 cup Self-rising flour", CHUNK)
    assert quote_in("Cuisine Somali", CHUNK)                    # the table bar is ignored
    assert not quote_in("2 cups self-rising flour", CHUNK)
    assert not quote_in("", CHUNK)


def reply(nodes, edges):
    return {"nodes": nodes, "edges": edges}


R = {"id": "r", "type": "Recipe", "name": "Canjeero (Somali Pancake)"}
FLOUR = {"id": "n1", "type": "Ingredient", "name": "self-rising flour", "aliases": ["self-raising flour"]}
GRIDDLE = {"id": "n2", "type": "Equipment", "name": "griddle"}
SOMALIA = {"id": "n3", "type": "Region", "name": "Somalia"}


def test_a_good_extraction_is_kept_whole():
    out = validate_extraction(reply(
        [R, FLOUR, GRIDDLE, SOMALIA],
        [{"source": "r", "target": "n1", "type": "USES", "properties": {"quantity": "1", "unit": "cup"},
          "quote": "1 cup self-rising flour"},
         {"source": "r", "target": "n2", "type": "NEEDS_EQUIPMENT", "quote": "Griddle or non-stick frying pan"},
         {"source": "r", "target": "n3", "type": "FROM_REGION", "quote": "Cuisine | Somali"}]),
        CHUNK, recipe="Canjeero (Somali Pancake)")
    assert out.rejected == [] and len(out.nodes) == 4 and len(out.edges) == 3
    assert out.nodes[1].aliases == ["self-raising flour"]


def test_edges_outside_the_ontology_are_dropped_with_a_reason():
    edges = [
        {"source": "n1", "target": "n2", "type": "USES", "quote": "1 cup self-rising flour"},     # wrong ends
        {"source": "r", "target": "n1", "type": "CONTAINS", "quote": "1 cup self-rising flour"},  # unknown type
        {"source": "r", "target": "n9", "type": "USES", "quote": "2 cups flour"},                 # no such node
        {"source": "r", "target": "n1", "type": "USES", "quote": "3 cups of magic flour"},        # invented
        {"source": "r", "target": "n1", "type": "USES", "properties": {"brand": "x"},
         "quote": "1 cup self-rising flour"},                                                    # bad property
        {"source": "r", "target": "n2", "type": "LINKS_TO", "quote": "Griddle"},                  # not by the LLM
        {"source": "r", "target": "n1", "type": "USES", "quote": "1 cup self-rising flour"},      # kept
        {"source": "r", "target": "n1", "type": "USES", "quote": "self-rising flour"},            # duplicate
        {"source": "r", "type": "USES"},                                                          # malformed
    ]
    out = validate_extraction(reply([R, FLOUR, GRIDDLE], edges), CHUNK, recipe="Canjeero (Somali Pancake)")
    assert len(out.edges) == 1
    reasons = [r["reason"] for r in out.rejected]
    assert reasons[0] == "USES cannot go from Ingredient to Equipment"
    assert reasons[1] == "unknown edge type 'CONTAINS'"
    assert reasons[2] == "unknown node id 'n9'"
    assert reasons[3] == "quote not found in the chunk"
    assert reasons[4] == "USES has no property 'brand'"
    assert reasons[5] == "unknown edge type 'LINKS_TO'"
    assert reasons[6] == "duplicate edge" and reasons[7].startswith("bad edge")


def test_nodes_outside_the_ontology_are_dropped():
    nodes = [
        {"id": "a", "type": "Dish", "name": "pancake"},                                  # unknown type
        {"id": "b", "type": "Recipe", "name": "Injera"},                                 # another recipe
        {"id": "c", "type": "Ingredient", "name": "yeast", "properties": {"colour": "beige"}},
        {"id": "d", "type": "Ingredient", "name": "yeast", "properties": {"description": "a fungus"}},
        {"id": "e", "type": "Ingredient", "name": "flour"},
        {"id": "e", "type": "Ingredient", "name": "sugar"},                              # id used twice
        {"id": "f", "type": "Ingredient", "name": " . "},                                # empty name
    ]
    out = validate_extraction(reply(nodes, []), CHUNK, recipe="Canjeero (Somali Pancake)")
    assert [n.id for n in out.nodes] == ["e"]
    assert [r["reason"] for r in out.rejected] == [
        "unknown node type 'Dish'", "other recipe 'Injera' (only 'Canjeero (Somali Pancake)' may be created)",
        "Ingredient has no property 'colour'", "properties without a quote from the chunk",
        "node id 'e' used twice", "empty name"]


def test_ingredient_pages_have_no_recipe_and_properties_need_a_quote():
    chunk = "Utazi or arokeke is a plant cultivated in Nigeria. Its scientific name is Gongronema latifolium."
    utazi = {"id": "u", "type": "Ingredient", "name": "utazi", "aliases": ["arokeke", "Utazi"],
             "properties": {"scientific_name": "Gongronema latifolium"},
             "quote": "Its scientific name is Gongronema latifolium"}
    out = validate_extraction(reply([utazi, {"id": "ng", "type": "Region", "name": "Nigeria"}, R],
                                    [{"source": "u", "target": "ng", "type": "ORIGINATES_IN",
                                      "quote": "a plant cultivated in Nigeria"}]), chunk, recipe=None)
    assert [n.name for n in out.nodes] == ["utazi", "Nigeria"] and len(out.edges) == 1
    assert out.nodes[0].aliases == ["arokeke"]                  # the node's own name is not an alias
    assert out.rejected[0]["reason"] == "this chunk is not about a recipe"


def test_a_reply_that_is_not_an_object_is_rejected():
    assert validate_extraction(["nodes"], CHUNK).rejected[0]["reason"] == "the reply is not a JSON object"
    assert validate_extraction({}, CHUNK).nodes == []
