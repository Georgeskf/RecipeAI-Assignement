"""GET /pages/{id}/raw (viewer): the raw HTML of a page as it was downloaded, and its fetch details."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from ...db.models import Fetch, Page, RawContent
from ...db.session import session_scope
from .. import schemas
from ..deps import DB, viewer

router = APIRouter(prefix="/pages", tags=["pages"], dependencies=[Depends(viewer)])


def _fetch(f: Fetch) -> schemas.Fetch:
    return schemas.Fetch(id=f.id, crawl_id=f.crawl_id, status_code=f.status_code, fetched_at=f.fetched_at,
                         elapsed_ms=f.elapsed_ms, renderer=f.renderer, final_url=f.final_url, etag=f.etag,
                         last_modified=f.last_modified, outcome=f.outcome, raw_sha256=f.raw_sha256)


@router.get("/{page_id}/raw", response_model=schemas.PageRaw)
def get_raw(page_id: int, engine: DB,
            fetch_id: int | None = Query(None, description="a specific fetch of this page (default: latest)"),
            include_html: bool = Query(True, description="false: only the fetch details")) -> schemas.PageRaw:
    """Raw HTML and fetch details (HTTP status, time, duration, renderer, validators) of a page."""
    with session_scope(engine) as s:
        page = s.get(Page, page_id)
        if page is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no page {page_id}")
        fetches = s.scalars(select(Fetch).where(Fetch.page_id == page_id)
                            .order_by(Fetch.fetched_at.desc(), Fetch.id.desc()).limit(50)).all()
        shown = fetches[0] if fetches else None
        if fetch_id is not None:
            shown = s.scalar(select(Fetch).where(Fetch.id == fetch_id, Fetch.page_id == page_id))
            if shown is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, f"page {page_id} has no fetch {fetch_id}")
        source = shown
        if source is not None and source.raw_sha256 is None:     # a 304 has no body: show the last one
            source = s.scalar(select(Fetch).where(Fetch.page_id == page_id, Fetch.raw_sha256.is_not(None),
                                                  Fetch.fetched_at <= shown.fetched_at)
                              .order_by(Fetch.fetched_at.desc()).limit(1))
        raw = s.get(RawContent, source.raw_sha256) if source is not None and source.raw_sha256 else None
        return schemas.PageRaw(
            page_id=page.id, site=page.site_id, url=page.url, status=page.status,
            first_seen_at=page.first_seen_at, last_fetched_at=page.last_fetched_at,
            removed_at=page.removed_at,
            current_version=page.current_version, current_document_id=page.current_document_id,
            fetch=_fetch(shown) if shown else None,
            html=raw.html if raw is not None and include_html else None,
            html_size=raw.size if raw is not None else None,
            html_from_fetch_id=source.id if raw is not None else None,
            fetches=[_fetch(f) for f in fetches],
        )
