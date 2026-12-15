"""The knowledge graph for the API and the graph view of the UI (Phase 2, Task 11).

    search_nodes   nodes by name or alias (or a recipe by its page), most connected first
    node_detail    one node: properties, aliases, page, where it was found
    neighbors      the nodes up to `depth` edges away (WITH RECURSIVE, both ways) and the edges between them,
                   each edge with the quote and page it was extracted from

Hubs: salt is used by about 800 recipes. As in graph retrieval (retrieve.py), edges many recipes share
(USES, NEEDS_EQUIPMENT, ...) are only followed backwards on the first step, unless `all_edges` is set:
from Apple Pie I to its apples, to Apple Pie II and Apple Pie II's apples, not to every recipe with salt.
At most `limit` nodes are returned, closest first; `truncated` says when more were reached.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from ..db.session import session_scope
from .ontology import normalize_name
from .retrieve import FAN_IN

SEARCH = text("""
SELECT n.id, n.type, n.name, n.page_id, n.site_id,
       (SELECT count(*) FROM kg_edge e WHERE e.source_id = n.id OR e.target_id = n.id) AS degree,
       (n.key = :key OR lower(n.name) = lower(:q)
        OR EXISTS (SELECT 1 FROM kg_alias a WHERE a.node_id = n.id AND a.key = :key)) AS exact
FROM kg_node n
WHERE (CAST(:q AS text) IS NULL OR n.name ILIKE :like OR n.key = :key
       OR n.id IN (SELECT a.node_id FROM kg_alias a WHERE a.key = :key OR a.alias ILIKE :like))
  AND (CAST(:type AS text) IS NULL OR n.type = :type)
  AND (CAST(:page_id AS bigint) IS NULL OR n.page_id = :page_id)
ORDER BY exact DESC, degree DESC, n.name
LIMIT :limit
""")

# Nodes reached, with their smallest distance. UNION (not UNION ALL) keeps one row per (node, depth), so a
# hub reached by many paths is still one row.
NEIGHBORS = text("""
WITH RECURSIVE
steps AS (
    SELECT source_id AS here, target_id AS there, type, true AS forward FROM kg_edge
    UNION ALL
    SELECT target_id, source_id, type, false FROM kg_edge
),
reach(node_id, depth) AS (
    SELECT CAST(:id AS bigint), 0
    UNION
    SELECT s.there, r.depth + 1
    FROM reach r JOIN steps s ON s.here = r.node_id
    WHERE r.depth < :depth AND (:all_edges OR s.forward OR r.depth = 0 OR NOT s.type = ANY(:fan_in))
)
SELECT n.id, n.type, n.name, n.page_id, n.site_id, min(r.depth) AS depth
FROM reach r JOIN kg_node n ON n.id = r.node_id
GROUP BY n.id
ORDER BY min(r.depth), n.type, n.name
""")

EDGES = text("""
SELECT e.id, e.source_id, e.target_id, e.type, e.properties,
       (SELECT count(*) FROM kg_evidence v WHERE v.edge_id = e.id) AS n_evidence,
       ev.quote, ev.url, ev.version, ev.document_id, ev.chunk_id
FROM kg_edge e
LEFT JOIN LATERAL (SELECT * FROM kg_evidence v WHERE v.edge_id = e.id ORDER BY v.id DESC LIMIT 1) ev ON true
WHERE e.source_id = ANY(:ids) AND e.target_id = ANY(:ids)
ORDER BY e.id
""")


def _node(row) -> dict[str, Any]:
    return {"id": row.id, "type": row.type, "name": row.name, "page_id": row.page_id, "site": row.site_id}


def search_nodes(engine: Engine, q: str | None = None, *, type_: str | None = None,
                 page_id: int | None = None, limit: int = 20) -> list[dict[str, Any]]:
    q = q.strip() if q else None
    with session_scope(engine) as s:
        rows = s.execute(SEARCH, {"q": q or None, "key": normalize_name(q) if q else None,
                                  "like": f"%{q}%" if q else None, "type": type_, "page_id": page_id,
                                  "limit": limit}).all()
    return [{**_node(r), "degree": r.degree} for r in rows]


def node_detail(engine: Engine, node_id: int, *, evidence: int = 10) -> dict[str, Any] | None:
    with session_scope(engine) as s:
        n = s.execute(text("SELECT id, type, name, key, properties, page_id, site_id FROM kg_node "
                           "WHERE id = :id"), {"id": node_id}).first()
        if n is None:
            return None
        aliases = list(s.scalars(text("SELECT alias FROM kg_alias WHERE node_id = :id ORDER BY alias"),
                                 {"id": node_id}))
        degree = dict(s.execute(text("""
            SELECT 'out', count(*) FROM kg_edge WHERE source_id = :id
            UNION ALL SELECT 'in', count(*) FROM kg_edge WHERE target_id = :id"""), {"id": node_id}).all())
        found = s.execute(text("""
            SELECT DISTINCT ON (v.document_id) v.quote, v.url, v.version, v.document_id, v.chunk_id
            FROM kg_evidence v WHERE v.node_id = :id ORDER BY v.document_id, v.id DESC LIMIT :n"""),
            {"id": node_id, "n": evidence}).all()
        document = s.scalar(text("SELECT current_document_id FROM pages WHERE id = :p"),
                            {"p": n.page_id}) if n.page_id else None
    return {**_node(n), "key": n.key, "properties": n.properties or {}, "aliases": aliases,
            "edges_out": degree.get("out", 0), "edges_in": degree.get("in", 0), "document_id": document,
            "evidence": [dict(r._mapping) for r in found]}


def neighbors(engine: Engine, node_id: int, *, depth: int = 1, limit: int = 150, all_edges: bool = False
              ) -> dict[str, Any] | None:
    with session_scope(engine) as s:
        reached = s.execute(NEIGHBORS, {"id": node_id, "depth": depth, "all_edges": all_edges,
                                        "fan_in": FAN_IN}).all()
        if not reached:
            return None
        kept = reached[:limit]
        depth_of = {r.id: r.depth for r in kept}
        edges = s.execute(EDGES, {"ids": list(depth_of)}).all()
    # only the edges the walk could take: not between two nodes at the last distance (two recipes that both
    # use salt, at depth 2, are not joined by an edge here anyway; two of their ingredients could be)
    edges = [e for e in edges if min(depth_of[e.source_id], depth_of[e.target_id]) < depth]
    return {"center": node_id, "depth": depth, "reached": len(reached), "truncated": len(reached) > limit,
            "nodes": [{**_node(r), "depth": r.depth} for r in kept],
            "edges": [{"id": e.id, "source": e.source_id, "target": e.target_id, "type": e.type,
                       "properties": e.properties or {}, "n_evidence": e.n_evidence,
                       "evidence": None if e.quote is None else
                       {"quote": e.quote, "url": e.url, "version": e.version, "document_id": e.document_id,
                        "chunk_id": e.chunk_id}}
                      for e in edges]}


def stats(engine: Engine) -> dict[str, Any]:
    with session_scope(engine) as s:
        per_type = "SELECT type, count(*) FROM {} GROUP BY type ORDER BY 2 DESC"
        nodes = dict(s.execute(text(per_type.format("kg_node"))).all())
        edges = dict(s.execute(text(per_type.format("kg_edge"))).all())
        counts = s.execute(text("""SELECT (SELECT count(*) FROM kg_alias), (SELECT count(*) FROM kg_evidence),
                                          (SELECT count(*) FROM kg_merge)""")).one()
    return {"nodes": nodes, "edges": edges, "aliases": counts[0], "evidence": counts[1], "merges": counts[2]}
