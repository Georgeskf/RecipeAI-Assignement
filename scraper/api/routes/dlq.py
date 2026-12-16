"""Dead-letter queue (admin): jobs that failed after all their retries, and sending them back.

Crawl jobs (a URL of a crawl) and, since Phase 2, model jobs (indexing one document version, answering one
question) share it."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select

from ... import control
from ...db.models import DeadLetter
from ...db.session import session_scope
from ...jobs import CrawlStore
from .. import schemas
from ..deps import DB, admin

router = APIRouter(prefix="/dlq", tags=["dead-letter queue"], dependencies=[Depends(admin)])


def _out(d: DeadLetter) -> schemas.DeadLetter:
    return schemas.DeadLetter(id=d.id, job=d.job, crawl_id=d.crawl_id, document_id=d.document_id,
                              ask_id=d.ask_id,
                              site=d.site_id, url=d.url, depth=d.depth,
                              mode=d.mode, last_error=d.last_error, error_kind=d.error_kind,
                              http_status=d.http_status, attempts=d.attempts, status=d.status,
                              failed_at=d.failed_at, retried_at=d.retried_at)


@router.get("", response_model=schemas.DeadLetterList)
def list_dead_letters(
    engine: DB,
    status_: Literal["failed", "retried", "all"] = Query("failed", alias="status"),
    site: str | None = None,
    crawl_id: str | None = None,
    job: Literal["crawl", "index", "answer", "extract"] | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> schemas.DeadLetterList:
    """**Admin.** Failed jobs with their URL, last error and number of attempts, newest first."""
    q = select(DeadLetter)
    if status_ != "all":
        q = q.where(DeadLetter.status == status_)
    if site:
        q = q.where(DeadLetter.site_id == site)
    if crawl_id:
        q = q.where(DeadLetter.crawl_id == crawl_id)
    if job:
        q = q.where(DeadLetter.job == job)
    with session_scope(engine) as s:
        total = s.scalar(select(func.count()).select_from(q.subquery()))
        rows = s.scalars(q.order_by(DeadLetter.failed_at.desc(), DeadLetter.id.desc())
                         .limit(limit).offset(offset)).all()
        return schemas.DeadLetterList(total=total, items=[_out(d) for d in rows])


@router.post("/{dead_letter_id}/retry", response_model=schemas.Retried)
def retry(dead_letter_id: int, engine: DB) -> schemas.Retried:
    """**Admin.** Put the job back in the queue: a crawl URL with a fresh set of attempts (its crawl is
    reopened), an index job back to the ai-workers."""
    with session_scope(engine) as s:
        d = s.get(DeadLetter, dead_letter_id)
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no dead letter {dead_letter_id}")
    if d.status != "failed" or not control.retry_dead_letter(dead_letter_id, CrawlStore(engine)):
        raise HTTPException(status.HTTP_409_CONFLICT, f"dead letter {dead_letter_id} was already retried")
    return schemas.Retried(id=d.id, status="retried", job=d.job, crawl_id=d.crawl_id, url=d.url)
