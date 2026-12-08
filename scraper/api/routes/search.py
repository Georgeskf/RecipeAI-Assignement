"""Search (viewer).

    GET /search?q=          keyword search over whole documents, highlighted snippets (Phase 1, Task 5)
    GET /search/hybrid?q=   chunks for questions: keyword + vector search fused with RRF (Phase 2, Task 4)
"""

from __future__ import annotations

import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status

from ... import search as fts
from ...ai.cache import ModelCache
from ...rag.hybrid import hybrid_search
from ...rag.query import QueryEmbeddingError, query_vector
from .. import schemas
from ..deps import DB, viewer

router = APIRouter(tags=["search"], dependencies=[Depends(viewer)])


@router.get("/search", response_model=schemas.SearchResults)
def search(engine: DB,
           q: str = Query(..., min_length=1, max_length=200,
                          description='words to find; "quoted phrase", -word to exclude, `or`',
                          examples=["chickpea lemon"]),
           site: str | None = Query(None, description="only this site"),
           include_removed: bool = False,
           page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)) -> schemas.SearchResults:
    """Best matches first. Searches the title and the text of the current version of every page.
    Words are matched by their stem ("chickpeas" finds "chickpea")."""
    result = fts.search(engine, q, site=site, limit=page_size, offset=(page - 1) * page_size,
                        include_removed=include_removed)
    return schemas.SearchResults(page=page, page_size=page_size, **result)


@router.get("/search/hybrid", response_model=schemas.HybridResults,
            responses={503: {"description": "no ai-worker could embed the question in time"}})
def search_hybrid(engine: DB,
                  q: str = Query(..., min_length=1, max_length=500, description="a question or keywords",
                                 examples=["how much tahini goes in hummus"]),
                  site: str | None = Query(None, description="only this site"),
                  scheme: Literal["sections", "windows"] = Query("sections", description="chunking scheme"),
                  mode: Literal["hybrid", "keyword", "vector"] = Query(
                      "hybrid", description="hybrid (both, fused), or one list only to compare"),
                  k: int = Query(10, ge=1, le=50, description="number of chunks")) -> schemas.HybridResults:
    """The chunks that best match a question, from the current version of every page: keyword search
    (any of the words, stems) and vector search (meaning), fused with Reciprocal Rank Fusion. Each chunk
    has its URL, version and heading path for citations, and its rank in both lists.

    The question's vector is made by an ai-worker (queued job), never inside this request; a question asked
    before comes from the cache. 503 if no ai-worker answers within QUERY_EMBED_TIMEOUT_S."""
    started = time.perf_counter()
    try:
        hits = hybrid_search(q, mode=mode, scheme=scheme, sites=[site] if site else None, k=k, engine=engine,
                             vector_of=lambda text: query_vector(text, cache=ModelCache(engine)))
    except QueryEmbeddingError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    items = [schemas.HybridHit(site=h.site_id, **{k_: v for k_, v in vars(h).items() if k_ != "site_id"})
             for h in hits]
    return schemas.HybridResults(query=q, mode=mode, scheme=scheme, site=site,
                                 seconds=round(time.perf_counter() - started, 3), items=items)
