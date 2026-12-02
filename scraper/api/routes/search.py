"""GET /search?q= (viewer): keyword search with a PostgreSQL full-text index and highlighted snippets."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ... import search as fts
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
