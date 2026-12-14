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
    assert out.nodes[0].id == "r" and out.nodes[1].aliases == ["self-raising flour"]


def test_the_recipe_node_is_added_by_the_code_and_misplaced_details_are_moved():
    """The model may leave the recipe out, give it another id, or put properties next to the fields."""
    nodes = [{"id": "rec", "type": "Recipe", "name": "canjeero (somali pancake)"},
             {"id": "n1", "type": "Ingredient", "name": "self-rising flour", "quantity": "1", "unit": "cup"},
             {"id": "n2", "type": "Ingredient", "name": "yeast", "description": "active dry yeast, to activate"}]
    edges = [{"source": "rec", "target": "n1", "type": "USES", "quantity": "1", "unit": "cup",
              "quote": "1 cup self-rising flour"},
             {"source": "r", "target": "n2", "type": "USES", "quote": "1 teaspoon active dry yeast"}]
    out = validate_extraction(reply(nodes, edges), CHUNK, recipe="Canjeero (Somali Pancake)")
    assert [n.id for n in out.nodes] == ["r", "n1", "n2"]
    assert [(e.source, e.properties) for e in out.edges] == [("r", {"quantity": "1", "unit": "cup"}), ("r", {})]
    assert [r["reason"] for r in out.rejected] == ["node has no field 'quantity'", "node has no field 'unit'",
                                                   "property not found in the chunk"]


def test_edges_outside_the_ontology_are_dropped_with_a_reason():
    edges = [
        {"source": "n1", "target": "n2", "type": "USES", "quote": "1 cup self-rising flour"},     # wrong ends
        {"source": "r", "target": "n1", "type": "CONTAINS", "quote": "1 cup self-rising flour"},  # unknown type
        {"source": "r", "target": "n9", "type": "USES", "quote": "2 cups flour"},                 # no such node
        {"source": "r", "target": "n1", "type": "USES", "quote": "3 cups of magic flour"},        # invented
        {"source": "r", "target": "n2", "type": "LINKS_TO", "quote": "Griddle"},                  # not by the LLM
        {"source": "r", "target": "n1", "type": "USES", "quote": "1 cup self-rising flour"},      # kept
        {"source": "r", "target": "n1", "type": "USES", "quote": "self-rising flour"},            # duplicate
        {"source": "r", "type": "USES"},                                                          # malformed
    ]
    out = validate_extraction(reply([R, FLOUR, GRIDDLE], edges), CHUNK, recipe="Canjeero (Somali Pancake)")
    assert len(out.edges) == 1
    assert [r["reason"] for r in out.rejected[:6]] == [
        "USES cannot go from Ingredient to Equipment", "unknown edge type 'CONTAINS'", "unknown node id 'n9'",
        "quote not found in the chunk", "unknown edge type 'LINKS_TO'", "duplicate edge"]
    assert out.rejected[6]["reason"].startswith("bad edge")


def test_an_ingredient_line_must_name_its_ingredient():
    """The model sometimes pairs each ingredient with the next line (yeast with the flour's amount): the
    quote is in the chunk but does not name the ingredient. The edge takes the line that does, without
    the wrong amount; with no such line it is dropped."""
    yeast = {"id": "n4", "type": "Ingredient", "name": "yeast"}
    raising = {"id": "n5", "type": "Ingredient", "name": "raising agent", "aliases": ["active dry yeast"]}
    sugar = {"id": "n6", "type": "Ingredient", "name": "sugar"}
    edges = [
        {"source": "r", "target": "n4", "type": "USES", "quote": "1 cup self-rising flour",
         "properties": {"quantity": "1", "unit": "cup"}},                                      # shifted
        {"source": "r", "target": "n1", "type": "USES", "quote": "2 cups flour"},              # 'flour': kept
        {"source": "r", "target": "n5", "type": "USES", "quote": "1 teaspoon active dry yeast"},   # by alias
        {"source": "r", "target": "n3", "type": "FROM_REGION", "quote": "Cuisine | Somali"},   # not a line
        {"source": "r", "target": "n6", "type": "USES", "quote": "2 cups flour"},              # not in it
    ]
    out = validate_extraction(reply([R, FLOUR, SOMALIA, yeast, raising, sugar], edges), CHUNK,
                              recipe="Canjeero (Somali Pancake)")
    assert [e.target for e in out.edges] == ["n4", "n1", "n5", "n3"]
    assert (out.edges[0].quote, out.edges[0].properties) == ("1 teaspoon active dry yeast", {})
    assert [r["reason"] for r in out.rejected] == ["amount from another line",
                                                   "the quote does not name the ingredient"]


def test_a_bad_detail_is_dropped_but_the_fact_is_kept():
    out = validate_extraction(reply(
        [R, {"id": "n1", "type": "Ingredient", "name": "Garlic"},
         {"id": "n2", "type": "Ingredient", "name": "Celery"},
         {"id": "n3", "type": "Ingredient", "name": "sweet potato"},
         {"id": "n4", "type": "Ingredient", "name": "tahini"}],
        [{"source": "r", "target": "n1", "type": "USES", "quote": "1 clove Garlic minced",
          "properties": {"quantity": 1, "unit": "clove Garlic", "preparation": "minced", "brand": "x"}},
         {"source": "r", "target": "n2", "type": "USES", "quote": "1 Celery diced",
          "properties": {"quantity": "1", "unit": "Celery", "preparation": "diced"}},
         {"source": "r", "target": "n3", "type": "USES", "quote": "1 Sweet Potato Small, diced",
          "properties": {"quantity": "1", "unit": "Small, diced"}},
         {"source": "r", "target": "n4", "type": "USES", "quote": "5 1⁄2 Tablespoons Tahini",
          "properties": {"quantity": "5 1⁄2", "unit": "Tablespoons"}}]),
        "1 clove Garlic minced 1 Celery diced 1 Sweet Potato Small, diced 5 1⁄2 Tablespoons Tahini",
        recipe="Canjeero (Somali Pancake)")
    assert [e.properties for e in out.edges] == [{"quantity": "1", "unit": "clove", "preparation": "minced"},
                                                 {"quantity": "1", "preparation": "diced"},
                                                 {"quantity": "1", "preparation": "Small, diced"},
                                                 {"quantity": "5 1⁄2", "unit": "Tablespoons"}]
    assert [r["reason"] for r in out.rejected] == ["USES has no property 'brand'"]


def test_nodes_outside_the_ontology_are_dropped():
    nodes = [
        {"id": "a", "type": "Dish", "name": "pancake"},                                  # unknown type
        {"id": "b", "type": "Recipe", "name": "Injera"},                                 # another recipe
        {"id": "e", "type": "Ingredient", "name": "flour"},
        {"id": "e", "type": "Ingredient", "name": "sugar"},                              # id used twice
        {"id": "f", "type": "Ingredient", "name": " . "},                                # empty name
    ]
    out = validate_extraction(reply(nodes, []), CHUNK, recipe="Canjeero (Somali Pancake)")
    assert [n.id for n in out.nodes] == ["r", "e"]
    assert [r["reason"] for r in out.rejected] == [
        "unknown node type 'Dish'", "other recipe 'Injera' (only 'Canjeero (Somali Pancake)' may be created)",
        "node id 'e' used twice", "empty name"]


def test_properties_must_be_allowed_and_written_in_the_chunk():
    chunk = "Utazi or arokeke is a plant cultivated in Nigeria. Its scientific name is Gongronema latifolium."
    nodes = [{"id": "u", "type": "Ingredient", "name": "utazi",                     # the value is in the chunk
              "properties": {"scientific_name": "Gongronema latifolium", "colour": "green"}},
             {"id": "v", "type": "Ingredient", "name": "bitter leaf",               # invented, no quote
              "properties": {"scientific_name": "Vernonia amygdalina", "description": None}},
             {"id": "w", "type": "Ingredient", "name": "arokeke leaf", "quote": "a plant cultivated in Nigeria",
              "properties": {"description": "A plant grown in Nigeria"}},          # paraphrase with a quote
             {"id": "x", "type": "Ingredient", "name": "plant", "properties": {"description": "cultivated"}}]
    out = validate_extraction(reply(nodes, []), chunk)
    assert [n.properties for n in out.nodes] == [{"scientific_name": "Gongronema latifolium"}, {},
                                                 {"description": "A plant grown in Nigeria"}, {}]
    assert [r["reason"] for r in out.rejected] == ["Ingredient has no property 'colour'",
                                                   "property not found in the chunk", "description too short"]


def test_aliases_must_be_other_names_of_the_same_thing():
    node = {"id": "n", "type": "Ingredient", "name": "Chickpeas",
            "aliases": ["garbanzo beans", "chickpea", "1 can (15 Oz. Size) Chickpeas", "dried chickpeas",
                        "garbanzo beans", ""]}
    flour = {"id": "f", "type": "Ingredient", "name": "flour", "aliases": ["self-rising flour"]}
    out = validate_extraction(reply([node, flour], []), CHUNK)
    assert [n.aliases for n in out.nodes] == [["garbanzo beans"], []]
    assert [r["reason"] for r in out.rejected] == ["alias looks like an ingredient line",
                                                   "alias is a more or less specific name",
                                                   "alias is a more or less specific name"]


def test_ingredient_pages_have_no_recipe():
    chunk = "Utazi or arokeke is a plant cultivated in Nigeria."
    out = validate_extraction(reply([{"id": "u", "type": "Ingredient", "name": "utazi", "aliases": ["arokeke"]},
                                     {"id": "ng", "type": "Region", "name": "Nigeria"}, R],
                                    [{"source": "u", "target": "ng", "type": "ORIGINATES_IN",
                                      "quote": "a plant cultivated in Nigeria"}]), chunk, recipe=None)
    assert [n.name for n in out.nodes] == ["utazi", "Nigeria"] and len(out.edges) == 1
    assert out.nodes[0].aliases == ["arokeke"]
    assert [r["reason"] for r in out.rejected] == ["this chunk is not about a recipe"]


def test_a_reply_that_is_not_an_object_is_rejected():
    assert validate_extraction(["nodes"], CHUNK).rejected[0]["reason"] == "the reply is not a JSON object"
    assert validate_extraction({}, CHUNK).nodes == []
