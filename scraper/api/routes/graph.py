"""The knowledge graph (viewer), Phase 2, Task 11.

    GET /graph/stats                         nodes and edges per type
    GET /graph/nodes?q=                      find nodes by name or alias (or a recipe by its page)
    GET /graph/nodes/{id}                    one node: properties, aliases, the pages it was found on
    GET /graph/nodes/{id}/neighbors?depth=   the nodes up to `depth` edges away and the edges between them,
                                             each edge with the quote and page it was extracted from

Database reads only (no model call), so they run inside the request.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status

from ...graph import view
from ...graph.ontology import NODE_TYPES
from .. import schemas
from ..deps import DB, viewer

router = APIRouter(prefix="/graph", tags=["graph"], dependencies=[Depends(viewer)])


@router.get("/stats", response_model=schemas.GraphStats)
def graph_stats(engine: DB) -> schemas.GraphStats:
    """**Viewer.** How big the graph is: nodes and edges per type, aliases, evidence rows, merges."""
    return schemas.GraphStats(**view.stats(engine))


@router.get("/nodes", response_model=list[schemas.GraphNodeHit])
def find_nodes(engine: DB,
               q: str | None = Query(None, max_length=200, description="part of a name or an alias",
                                     examples=["utazi"]),
               type: str | None = Query(None, description=f"one of {', '.join(NODE_TYPES)}"),
               page_id: int | None = Query(None, description="the Recipe node of this page"),
               limit: int = Query(20, ge=1, le=100)) -> list[schemas.GraphNodeHit]:
    """**Viewer.** Exact names and aliases first, then the most connected nodes."""
    if type is not None and type not in NODE_TYPES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"unknown node type {type!r}")
    return [schemas.GraphNodeHit(**n) for n in view.search_nodes(engine, q, type_=type, page_id=page_id,
                                                                  limit=limit)]


@router.get("/nodes/{node_id}", response_model=schemas.GraphNodeDetail)
def get_node(node_id: int, engine: DB) -> schemas.GraphNodeDetail:
    """**Viewer.** One node, its aliases, and the pages it was extracted from."""
    node = view.node_detail(engine, node_id)
    if node is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no node {node_id}")
    return schemas.GraphNodeDetail(**node)


@router.get("/nodes/{node_id}/neighbors", response_model=schemas.GraphNeighbors)
def get_neighbors(node_id: int, engine: DB,
                  depth: int = Query(1, ge=1, le=3, description="edges away from the node"),
                  limit: int = Query(150, ge=1, le=500, description="nodes returned at most, closest first"),
                  all_edges: bool = Query(False, description="also walk backwards along shared edges after "
                                                             "the first step (salt -> all recipes with salt)")
                  ) -> schemas.GraphNeighbors:
    """**Viewer.** A `WITH RECURSIVE` walk both ways from the node. Edges that many recipes share (`USES`,
    `NEEDS_EQUIPMENT`, ...) are followed backwards only on the first step, as in graph answers."""
    found = view.neighbors(engine, node_id, depth=depth, limit=limit, all_edges=all_edges)
    if found is None or not any(n["id"] == node_id for n in found["nodes"]):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no node {node_id}")
    return schemas.GraphNeighbors(**found)
