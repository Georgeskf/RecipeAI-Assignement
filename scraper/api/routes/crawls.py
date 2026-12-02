"""Crawls: start one (admin), list them and see one crawl's progress and errors (viewer)."""

from __future__ import annotations

import logging
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select

from ... import control
from ...db.models import Crawl, CrawlUrl, DeadLetter, Document, RejectedDocument
from ...db.session import session_scope
from ...jobs import CrawlStore
from ...sites import get_sites
from .. import schemas
from ..deps import DB, admin, viewer

log = logging.getLogger(__name__)
router = APIRouter(prefix="/crawls", tags=["crawls"])


def _progress(s, crawl_ids: list[str]) -> dict[str, dict[str, int]]:
    rows = s.execute(select(CrawlUrl.crawl_id, CrawlUrl.status, func.count())
                     .where(CrawlUrl.crawl_id.in_(crawl_ids))
                     .group_by(CrawlUrl.crawl_id, CrawlUrl.status)).all()
    out: dict[str, dict[str, int]] = {cid: {"total": 0} for cid in crawl_ids}
    for cid, st, n in rows:
        out[cid][st] = n
        out[cid]["total"] += n
    return out


def _crawl(c: Crawl, progress: dict[str, int]) -> dict:
    end = c.finished_at.timestamp() if c.finished_at else time.time()
    return {"id": c.id, "site": c.site_id, "mode": c.mode, "status": c.status, "max_pages": c.max_pages,
            "created_at": c.created_at, "finished_at": c.finished_at,
            "seconds": round(end - c.created_at.timestamp(), 1), "progress": progress}


def crawl_detail(engine, crawl_id: str) -> schemas.CrawlDetail:
    with session_scope(engine) as s:
        c = s.get(Crawl, crawl_id)
        if c is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no crawl {crawl_id}")
        outcomes = dict(s.execute(select(CrawlUrl.outcome, func.count())
                                  .where(CrawlUrl.crawl_id == crawl_id, CrawlUrl.outcome.is_not(None))
                                  .group_by(CrawlUrl.outcome)).all())
        errors = s.scalars(select(CrawlUrl).where(CrawlUrl.crawl_id == crawl_id,
                                                  CrawlUrl.last_error.is_not(None))
                           .order_by(CrawlUrl.updated_at.desc()).limit(50)).all()
        rejected = s.scalars(select(RejectedDocument).where(RejectedDocument.crawl_id == crawl_id)
                             .order_by(RejectedDocument.rejected_at.desc()).limit(50)).all()
        return schemas.CrawlDetail(
            **_crawl(c, _progress(s, [crawl_id])[crawl_id]),
            outcomes=outcomes,
            documents_saved=s.scalar(select(func.count()).select_from(Document)
                                     .where(Document.crawl_id == crawl_id)),
            dead_letters=s.scalar(select(func.count()).select_from(DeadLetter)
                                  .where(DeadLetter.crawl_id == crawl_id, DeadLetter.status == "failed")),
            errors=[schemas.CrawlError(url=e.url, status=e.status, attempts=e.attempts,
                                       http_status=e.http_status, last_error=e.last_error,
                                       updated_at=e.updated_at) for e in errors],
            rejected=[schemas.Rejected(url=r.url, reason=r.reason, rejected_at=r.rejected_at)
                      for r in rejected],
        )


@router.post("", response_model=schemas.CrawlDetail, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(admin)])
def start_crawl(body: schemas.CrawlCreate, engine: DB) -> schemas.CrawlDetail:
    """**Admin.** Start a crawl of one site. `full` starts from the seeds; `incremental` also re-checks every
    page already stored (conditional requests), so only pages whose content changed get a new version."""
    if body.site not in get_sites():
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown site {body.site!r}; see GET /sites")
    try:
        crawl_id = control.start_crawl(body.site, body.mode, body.max_pages, CrawlStore(engine))
    except Exception as exc:   # queue or cache down: the crawl cannot be started now
        log.exception("could not start a crawl of %s", body.site)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"could not queue the crawl: {exc}") from exc
    return crawl_detail(engine, crawl_id)


@router.get("", response_model=schemas.CrawlList, dependencies=[Depends(viewer)])
def list_crawls(engine: DB, site: str | None = None,
                status_: Literal["running", "finished", "cancelled"] | None = Query(None, alias="status"),
                limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)) -> schemas.CrawlList:
    """Crawls, newest first, with their progress."""
    q = select(Crawl)
    if site:
        q = q.where(Crawl.site_id == site)
    if status_:
        q = q.where(Crawl.status == status_)
    with session_scope(engine) as s:
        total = s.scalar(select(func.count()).select_from(q.subquery()))
        crawls = s.scalars(q.order_by(Crawl.created_at.desc()).limit(limit).offset(offset)).all()
        progress = _progress(s, [c.id for c in crawls]) if crawls else {}
        items = [schemas.Crawl(**_crawl(c, progress[c.id])) for c in crawls]
    return schemas.CrawlList(total=total, items=items)


@router.get("/{crawl_id}", response_model=schemas.CrawlDetail, dependencies=[Depends(viewer)])
def get_crawl(crawl_id: str, engine: DB) -> schemas.CrawlDetail:
    """One crawl: URLs per status, outcomes, documents saved, and its errors."""
    return crawl_detail(engine, crawl_id)
