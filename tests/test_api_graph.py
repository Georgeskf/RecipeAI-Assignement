"""The knowledge graph API (Phase 2, Task 11): node search, one node, neighbors with evidence, stats."""

import pytest

from tests.test_api import api  # noqa: F401  (fixture)
from tests.test_graph_retrieve import CANJEERO, SORGHUM, graph  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration


def find(api, **params):  # noqa: F811
    r = api.get("/graph/nodes", params=params, headers=api.viewer)
    assert r.status_code == 200, r.text
    return r.json()


def node_id(api, name):  # noqa: F811
    return next(n["id"] for n in find(api, q=name) if n["name"] == name)


def test_nodes_are_found_by_name_exact_names_first(api, graph):  # noqa: F811
    hits = find(api, q="sorghum")
    assert hits[0]["name"] == "sorghum" and {"sorghum flour", "Sorghum Porridge"} <= {h["name"] for h in hits}
    assert [h["name"] for h in find(api, q="sorghum", type="Recipe")] == ["Sorghum Porridge"]
    assert api.get("/graph/nodes?type=Planet", headers=api.viewer).status_code == 422
    assert api.get("/graph/nodes?q=x").status_code == 401


def test_a_recipe_node_is_found_by_its_page(api, graph):  # noqa: F811
    page = find(api, q="Canjeero (Somali Pancake)")[0]["page_id"]
    assert [h["name"] for h in find(api, page_id=page)] == ["Canjeero (Somali Pancake)"]


def test_one_node_with_its_properties_and_pages(api, graph):  # noqa: F811
    r = api.get(f"/graph/nodes/{node_id(api, 'sorghum')}", headers=api.viewer).json()
    assert r["properties"] == {"scientific_name": "Sorghum bicolor"}
    assert (r["edges_out"], r["edges_in"]) == (1, 1)
    assert [e["url"] for e in r["evidence"]] == [SORGHUM]
    recipe = api.get(f"/graph/nodes/{node_id(api, 'Canjeero (Somali Pancake)')}", headers=api.viewer).json()
    assert recipe["key"] == CANJEERO and recipe["document_id"] is not None
    assert api.get("/graph/nodes/999999", headers=api.viewer).status_code == 404


def test_neighbors_two_edges_away_with_the_quote_of_each_edge(api, graph):  # noqa: F811
    center = node_id(api, "Canjeero (Somali Pancake)")
    r = api.get(f"/graph/nodes/{center}/neighbors?depth=2", headers=api.viewer).json()
    depths = {n["name"]: n["depth"] for n in r["nodes"]}
    assert depths == {"Canjeero (Somali Pancake)": 0, "sorghum flour": 1, "Somalia": 1, "sorghum": 2}
    assert not r["truncated"] and r["reached"] == 4
    uses = next(e for e in r["edges"] if e["type"] == "USES")
    assert uses["source"] == center and uses["properties"] == {"quantity": "2", "unit": "cups"}
    assert uses["evidence"]["quote"] == "2 cups sorghum flour" and uses["evidence"]["url"] == CANJEERO
    assert {e["type"] for e in r["edges"]} == {"USES", "FROM_REGION", "MADE_FROM"}


def test_shared_edges_are_walked_backwards_only_when_asked(api, graph):  # noqa: F811
    center = node_id(api, "Canjeero (Somali Pancake)")
    url = f"/graph/nodes/{center}/neighbors?depth=2"
    assert "Sorghum Porridge" not in {n["name"] for n in api.get(url, headers=api.viewer).json()["nodes"]}
    everything = api.get(url + "&all_edges=true", headers=api.viewer).json()
    assert "Sorghum Porridge" in {n["name"] for n in everything["nodes"]}


def test_neighbors_are_limited_closest_first(api, graph):  # noqa: F811
    center = node_id(api, "Canjeero (Somali Pancake)")
    r = api.get(f"/graph/nodes/{center}/neighbors?depth=2&limit=2", headers=api.viewer).json()
    assert r["truncated"] and r["reached"] == 4 and [n["depth"] for n in r["nodes"]] == [0, 1]
    assert all({e["source"], e["target"]} <= {n["id"] for n in r["nodes"]} for e in r["edges"])
    assert api.get("/graph/nodes/999999/neighbors", headers=api.viewer).status_code == 404
    assert api.get(f"/graph/nodes/{center}/neighbors?depth=4", headers=api.viewer).status_code == 422


def test_graph_stats(api, graph):  # noqa: F811
    r = api.get("/graph/stats", headers=api.viewer).json()
    assert r["nodes"]["Recipe"] == 3 and r["edges"]["USES"] == 3 and r["evidence"] > 0
