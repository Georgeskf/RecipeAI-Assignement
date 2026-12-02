"""System: GET /health (public), GET /sites and GET /stats (viewer, used by the dashboard)."""

from __future__ import annotations

import psycopg
import redis
from fastapi import APIRouter, Depends
from kombu import Connection
from sqlalchemy import case, func, select

from ... import control
from ...db.models import Crawl, DeadLetter, Page
from ...db.session import session_scope
from ...settings import get_settings
from ...sites import get_sites
from .. import schemas
from ..deps import DB, viewer

router = APIRouter(tags=["system"])


def _check(fn) -> bool:
    try:
        fn()
        return True
    except Exception:
        return False


def _safe(fn):
    try:
        return fn()
    except Exception:
        return None


def _ping_queue(url: str) -> None:
    with Connection(url, connect_timeout=2) as conn:
        conn.ensure_connection(max_retries=1)


@router.get("/health")
def health() -> dict:
    """**Public.** Database, cache and queue reachable; jobs waiting in the queue; workers alive."""
    s = get_settings()
    checks = {
        "database": _check(lambda: psycopg.connect(s.database_url, connect_timeout=2).close()),
        "redis": _check(lambda: redis.Redis.from_url(s.redis_url, socket_timeout=2).ping()),
        "queue": _check(lambda: _ping_queue(s.broker_url)),
    }
    result = {"status": "ok" if all(checks.values()) else "degraded", **checks}
    result["queue_length"] = _safe(control.queue_length)
    workers = _safe(control.active_workers)
    result["active_workers"] = len(workers) if workers is not None else None
    return result


def _site_counts(s) -> dict[str, dict[str, int]]:
    rows = s.execute(select(Page.site_id, func.count(),
                            func.count().filter(Page.current_version > 0),
                            func.sum(case((Page.status == "removed", 1), else_=0)))
                     .group_by(Page.site_id)).all()
    return {site: {"pages": n, "documents": docs, "removed": int(removed or 0)}
            for site, n, docs, removed in rows}


@router.get("/sites", response_model=list[schemas.Site], dependencies=[Depends(viewer)])
def sites(engine: DB) -> list[schemas.Site]:
    """The configured sites (from config/sites.yaml) with how many pages and documents each has."""
    with session_scope(engine) as s:
        counts = _site_counts(s)
    empty = {"pages": 0, "documents": 0, "removed": 0}
    return [schemas.Site(**site.public(), **counts.get(site_id, empty))
            for site_id, site in get_sites().items()]


@router.get("/stats", response_model=schemas.Stats, dependencies=[Depends(viewer)])
def stats(engine: DB) -> schemas.Stats:
    """Everything the dashboard shows, in one call: queue length, active workers, running crawls, failed jobs
    waiting in the dead-letter queue and documents per site."""
    with session_scope(engine) as s:
        counts = _site_counts(s)
        running = s.scalar(select(func.count()).select_from(Crawl).where(Crawl.status == "running"))
        dead = s.scalar(select(func.count()).select_from(DeadLetter).where(DeadLetter.status == "failed"))
    workers = _safe(control.active_workers)
    return schemas.Stats(
        queue_length=_safe(control.queue_length),
        active_workers=len(workers) if workers is not None else None,
        workers=[schemas.Worker(hostname=w["hostname"], jobs_done=w.get("jobs_done"),
                                current_url=w.get("current_url")) for w in workers or []],
        running_crawls=running, dead_letters=dead,
        sites=[schemas.SiteCount(site=site, **c) for site, c in sorted(counts.items())],
    )
