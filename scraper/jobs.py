"""Crawl bookkeeping in PostgreSQL, written so that every operation is idempotent.

A job (one URL) can run more than once: RabbitMQ redelivers it when a worker dies before
acknowledging it, and the scheduler re-publishes jobs that look lost. Running a job twice must give
the same result as running it once, so:

  * rows are created with INSERT ... ON CONFLICT DO NOTHING (UNIQUE (crawl_id, url_hash));
  * a job that is already `done` or `failed` is skipped when it arrives again;
  * the dead-letter entry is an upsert on (crawl_id, url_hash): one entry per URL, never two
    (Phase 2 model jobs: on (job, document_id), one entry per job and document version);
  * crawl progress is counted from the rows (COUNT ... GROUP BY status), never kept as counters
    that a repeated job would increase twice.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from .db.models import AskRow, Crawl, CrawlUrl, DeadLetter, Document
from .db.session import session_scope
from .fetcher import FetchError
from .frontier import CrawlJob
from .urls import url_hash

ACTIVE = ("pending", "running", "retrying")
MODEL_JOBS = ("index", "answer", "extract")   # Phase 2 ai-worker jobs that can end in the dead-letter queue
FINAL = ("done", "failed")


@dataclass(frozen=True)
class ModelJob:
    """A failed model job sent back from the dead-letter queue: what to queue again."""
    job: str                         # index | answer | extract
    document_id: int | None = None   # index, extract: the document version
    ask_id: str | None = None        # answer: the question


def _now() -> datetime:
    return datetime.now(UTC)


class CrawlStore:
    def __init__(self, engine: Engine | None = None):
        self.engine = engine

    def _session(self):
        return session_scope(self.engine)

    # ------------------------------------------------------------------ crawls

    def create_crawl(self, site_id: str, mode: str, max_pages: int) -> str:
        crawl_id = uuid.uuid4().hex[:12]
        with self._session() as s:
            s.add(Crawl(id=crawl_id, site_id=site_id, mode=mode, max_pages=max_pages, status="running"))
        return crawl_id

    def get_crawl(self, crawl_id: str) -> Crawl | None:
        with self._session() as s:
            return s.get(Crawl, crawl_id)

    def running_crawls(self) -> list[str]:
        with self._session() as s:
            return list(s.scalars(select(Crawl.id).where(Crawl.status == "running")))

    def progress(self, crawl_id: str) -> dict[str, int]:
        with self._session() as s:
            rows = s.execute(select(CrawlUrl.status, func.count()).where(CrawlUrl.crawl_id == crawl_id)
                             .group_by(CrawlUrl.status)).all()
        counts = {status: n for status, n in rows}
        counts["total"] = sum(counts.values())
        return counts

    def maybe_finish(self, crawl_id: str) -> bool:
        """Mark the crawl finished when no URL is pending, running or retrying any more."""
        with self._session() as s:
            active = s.scalar(select(func.count()).select_from(CrawlUrl)
                              .where(CrawlUrl.crawl_id == crawl_id, CrawlUrl.status.in_(ACTIVE)))
            if active:
                return False
            result = s.execute(update(Crawl).where(Crawl.id == crawl_id, Crawl.status == "running")
                               .values(status="finished", finished_at=_now()))
            return result.rowcount == 1

    # ------------------------------------------------------------------ URLs of a crawl

    def add_pending(self, jobs: list[CrawlJob]) -> int:
        """Register queued URLs. Already registered URLs are left untouched. Returns rows inserted."""
        if not jobs:
            return 0
        rows = [{"crawl_id": j.crawl_id, "url_hash": url_hash(j.url), "url": j.url, "depth": j.depth,
                 "status": "pending", "queued_at": _now(), "updated_at": _now()} for j in jobs]
        with self._session() as s:
            result = s.execute(insert(CrawlUrl).values(rows)
                               .on_conflict_do_nothing(constraint="uq_crawl_url").returning(CrawlUrl.id))
            return len(result.all())

    def missing(self, crawl_id: str, urls: list[str]) -> list[str]:
        """URLs of this crawl that have no row (used to repair a job that died half-way)."""
        if not urls:
            return []
        hashes = {url_hash(u): u for u in urls}
        with self._session() as s:
            present = set(s.scalars(select(CrawlUrl.url_hash).where(
                CrawlUrl.crawl_id == crawl_id, CrawlUrl.url_hash.in_(list(hashes)))))
        return [u for h, u in hashes.items() if h not in present]

    def start(self, job: CrawlJob, worker: str) -> str | None:
        """A worker begins the job. Returns the status the row had before:
        'pending' / 'retrying' (normal), 'running' (redelivered: the previous worker died),
        'done' / 'failed' (already finished: the caller must skip it), None (unknown row: created now).
        """
        with self._session() as s:
            row = s.execute(select(CrawlUrl).where(CrawlUrl.crawl_id == job.crawl_id,
                                                   CrawlUrl.url_hash == url_hash(job.url))
                            .with_for_update()).scalar_one_or_none()
            if row is None:
                s.add(CrawlUrl(crawl_id=job.crawl_id, url_hash=url_hash(job.url), url=job.url,
                               depth=job.depth, status="running", attempts=1, worker=worker,
                               started_at=_now()))
                return None
            previous = row.status
            if previous in FINAL:
                return previous
            row.status, row.worker, row.started_at = "running", worker, _now()
            row.attempts += 1
            return previous

    def attempts(self, job: CrawlJob) -> int:
        with self._session() as s:
            return s.scalar(select(CrawlUrl.attempts).where(CrawlUrl.crawl_id == job.crawl_id,
                                                            CrawlUrl.url_hash == url_hash(job.url))) or 0

    def _set(self, job: CrawlJob, **values) -> None:
        with self._session() as s:
            s.execute(update(CrawlUrl).where(CrawlUrl.crawl_id == job.crawl_id,
                                             CrawlUrl.url_hash == url_hash(job.url),
                                             CrawlUrl.status.not_in(FINAL))
                      .values(updated_at=_now(), **values))

    def retrying(self, job: CrawlJob, error: str, http_status: int | None) -> None:
        self._set(job, status="retrying", last_error=error[:2000], http_status=http_status)

    def deferred(self, job: CrawlJob) -> None:
        """The site's rate limit had no free slot soon: the job goes back to the queue (delayed).
        Not a failed try, so the attempt counted by start() is given back."""
        self._set(job, status="pending", attempts=CrawlUrl.attempts - 1, worker=None, queued_at=_now())

    def done(self, job: CrawlJob, outcome: str, http_status: int | None) -> None:
        self._set(job, status="done", outcome=outcome, http_status=http_status, finished_at=_now())

    def failed(self, job: CrawlJob, site_id: str, exc: FetchError) -> None:
        """Retries used up: the URL goes to the dead-letter queue (one entry per URL, upserted)."""
        attempts = self.attempts(job)
        values = {"crawl_id": job.crawl_id, "site_id": site_id, "url_hash": url_hash(job.url), "url": job.url,
                  "depth": job.depth, "mode": job.mode, "last_error": str(exc)[:2000], "error_kind": exc.kind,
                  "http_status": exc.status, "attempts": attempts, "status": "failed", "failed_at": _now()}
        with self._session() as s:
            stmt = insert(DeadLetter).values(values)
            s.execute(stmt.on_conflict_do_update(
                constraint="uq_dead_letter",
                set_={k: stmt.excluded[k] for k in ("last_error", "error_kind", "http_status", "attempts",
                                                    "status", "failed_at")}))
        self._set(job, status="failed", last_error=str(exc)[:2000], http_status=exc.status,
                  finished_at=_now())

    def stale(self, older_than_s: float) -> list[CrawlJob]:
        """Pending URLs of running crawls queued long ago: their message may have been lost."""
        cutoff = _now() - timedelta(seconds=older_than_s)
        with self._session() as s:
            rows = s.execute(select(CrawlUrl, Crawl.site_id, Crawl.mode).join(Crawl)
                             .where(Crawl.status == "running", CrawlUrl.status == "pending",
                                    CrawlUrl.queued_at < cutoff).limit(500)).all()
            for row, _site, _mode in rows:
                row.queued_at = _now()
            return [CrawlJob(row.crawl_id, site, row.url, row.depth, 0, mode) for row, site, mode in rows]

    # ------------------------------------------------------------------ dead-letter queue

    def dead_letters(self, status: str | None = "failed", limit: int = 100) -> list[DeadLetter]:
        with self._session() as s:
            q = select(DeadLetter).order_by(DeadLetter.failed_at.desc()).limit(limit)
            if status:
                q = q.where(DeadLetter.status == status)
            return list(s.scalars(q))

    def model_job_failed(self, job: str, document_id: int, error: str, *, attempts: int,
                         http_status: int | None = None) -> bool:
        """A model job (Phase 2) used up its retries: dead-letter entry for that job and document version,
        upserted. False if the document no longer exists."""
        with self._session() as s:
            doc = s.get(Document, document_id)
            if doc is None:
                return False
            values = {"job": job, "crawl_id": None, "document_id": document_id, "site_id": doc.site_id,
                      "url_hash": url_hash(doc.url), "url": doc.url, "depth": 0, "mode": job,
                      "last_error": error[:2000], "error_kind": "model", "http_status": http_status,
                      "attempts": attempts, "status": "failed", "failed_at": _now(), "retried_at": None}
            stmt = insert(DeadLetter).values(values)
            s.execute(stmt.on_conflict_do_update(
                index_elements=["job", "document_id"], index_where=DeadLetter.document_id.is_not(None),
                set_={k: stmt.excluded[k] for k in ("last_error", "http_status", "attempts", "status",
                                                    "failed_at", "retried_at")}))
        return True

    def answer_job_failed(self, ask_id: str, error: str, *, attempts: int,
                          http_status: int | None = None) -> bool:
        """An answer job (Phase 2) used up its retries: dead-letter entry for that question, upserted."""
        with self._session() as s:
            ask = s.get(AskRow, ask_id)
            if ask is None:
                return False
            values = {"job": "answer", "crawl_id": None, "ask_id": ask_id, "site_id": ask.site_id or "all",
                      "url_hash": ask_id, "url": f"question: {ask.question[:500]}", "depth": 0,
                      "mode": "answer",
                      "last_error": error[:2000], "error_kind": "model", "http_status": http_status,
                      "attempts": attempts, "status": "failed", "failed_at": _now(), "retried_at": None}
            stmt = insert(DeadLetter).values(values)
            s.execute(stmt.on_conflict_do_update(
                index_elements=["job", "ask_id"], index_where=DeadLetter.ask_id.is_not(None),
                set_={k: stmt.excluded[k] for k in ("last_error", "http_status", "attempts", "status",
                                                    "failed_at", "retried_at")}))
        return True

    def retry_dead_letter(self, dead_letter_id: int) -> CrawlJob | ModelJob | None:
        """Admin action: put a failed job back in the queue. A crawl job's URL gets a fresh set of attempts
        and its crawl is reopened if it had finished; a model job is queued again (an answer job's
        question goes back to "queued").
        Returns the job to publish, or None if the entry does not exist / was already retried."""
        with self._session() as s:
            dl = s.get(DeadLetter, dead_letter_id, with_for_update=True)
            if dl is None or dl.status != "failed":
                return None
            dl.status, dl.retried_at = "retried", _now()
            if dl.job == "answer":            # the question is asked again: back to "queued"
                s.execute(update(AskRow).where(AskRow.id == dl.ask_id)
                          .values(status="queued", error=None, finished_at=None))
            if dl.job in MODEL_JOBS:
                return ModelJob(dl.job, dl.document_id, dl.ask_id)
            s.execute(update(CrawlUrl)
                      .where(CrawlUrl.crawl_id == dl.crawl_id, CrawlUrl.url_hash == dl.url_hash)
                      # attempts back to 0: the URL gets a full set of retries again (the site may be fixed)
                      .values(status="pending", attempts=0, queued_at=_now(), updated_at=_now(),
                              finished_at=None))
            s.execute(update(Crawl).where(Crawl.id == dl.crawl_id).values(status="running", finished_at=None))
            return CrawlJob(dl.crawl_id, dl.site_id, dl.url, dl.depth, 0, dl.mode)
