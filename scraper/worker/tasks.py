"""Celery tasks: one crawl job = one URL.

    crawl_page        fetch + clean + queue links for one URL (queue "crawl")
    requeue_stale     scheduler: re-publish URLs whose message looks lost (queue "maintenance")
    finish_crawls     scheduler: mark crawls finished when nothing is left (queue "maintenance")

Fault tolerance:
  * acks_late + reject_on_worker_lost: a job is acknowledged only after it finished. If the worker is
    killed (docker kill), RabbitMQ gives the job to another worker; nothing is lost.
  * Every write is idempotent (see scraper/jobs.py), so a job that runs twice changes nothing.
  * A retryable error (429, 5xx, timeout) is retried with exponential backoff + jitter, never sooner
    than Retry-After (the countdown of a new message). After max_retries the URL goes to the
    dead-letter queue with its last error and attempt count.

Rate limits without blocking: if a site's shared limit has no free slot within RATE_DEFER_AFTER_S, the
job is put back in the queue with a delay (not counted as an attempt) and the worker takes the next
job, which may belong to another site. So one slow site cannot keep every worker waiting.

Re-indexing (Phase 2): when a page of a site in RAG_SITES gets a new version, an index job for that version
is queued for the ai-workers. If a worker dies between saving the version and queuing that job,
`python -m scraper.admin rag index` finds the version without vectors and queues it again.
"""

from __future__ import annotations

import logging
import os
import random

from celery.signals import worker_process_init, worker_process_shutdown

from ..backoff import backoff_delay
from ..crawler import RateLimited
from ..fetcher import FetchError
from ..frontier import CrawlJob
from ..logging_setup import quiet_libraries
from ..rag.store import indexed_sites
from ..settings import get_settings
from .ai_tasks import publish_index_jobs
from .celery_app import app
from .context import close_context, get_context

log = logging.getLogger(__name__)


@worker_process_init.connect
def _start_worker_process(**_):
    quiet_libraries()
    if os.environ.get("WORKER_KIND") != "ai":     # ai-workers do not crawl: not counted as crawl workers
        get_context().heartbeat.start()


@worker_process_shutdown.connect
def _stop_worker_process(**_):
    close_context()


DEFER_MIN_S = 1.0         # a deferred job comes back after at least 1 s...
DEFER_JITTER_S = 1.0      # ...plus up to 1 s at random


def publish(jobs: list[CrawlJob]) -> None:
    for job in jobs:
        crawl_page.apply_async(args=[job.to_dict()])


@app.task(bind=True, name="recipeai.crawl_page", acks_late=True, reject_on_worker_lost=True, max_retries=None)
def crawl_page(self, job_data: dict) -> str:
    ctx = get_context()
    job = CrawlJob(**job_data)
    crawl = ctx.crawl(job.crawl_id)
    if crawl is None or crawl.status == "cancelled":
        return "skipped: crawl unknown or cancelled"
    site = ctx.site(job.site_id)

    previous = ctx.store.start(job, ctx.hostname)
    if previous in ("done", "failed"):
        log.info("already %s, skipping duplicate delivery: %s", previous, job.url)
        return f"skipped: already {previous}"
    redelivered = previous == "running" or bool((self.request.delivery_info or {}).get("redelivered"))
    if redelivered:
        log.warning("redelivered (previous worker stopped mid-job): %s", job.url)

    ctx.heartbeat.current_url = job.url
    try:
        crawler = ctx.crawler(site, crawl)
        out = crawler.process(job)
        crawler.state.record(out, job.crawl_id)   # raw page, new version, tables, links: one transaction
    except RateLimited as exc:
        # Do not hold this worker while the site's limit is busy: put the job back with a delay and take
        # the next one (often from another site). Jitter spreads the deferred jobs of one site out.
        ctx.store.deferred(job)
        delay = max(DEFER_MIN_S, exc.retry_in_s) + random.uniform(0, DEFER_JITTER_S)
        log.debug("%s -> deferred %.1fs: %s", exc, delay, job.url)
        raise self.retry(countdown=delay, max_retries=None) from None
    except FetchError as exc:
        return _handle_fetch_error(self, ctx, site, job, exc)
    except Exception as exc:   # a bug or a database problem: do not leave the URL "running" forever
        log.exception("unexpected error on %s", job.url)
        return _handle_fetch_error(self, ctx, site, job,
                                   FetchError(f"internal error: {exc!r}", kind="internal", retryable=False))
    finally:
        ctx.heartbeat.current_url = None

    children = list(out.enqueued)
    if redelivered:
        # The previous run may have marked links as seen in Redis but died before queuing them.
        missing = set(ctx.store.missing(job.crawl_id, [c.url for c in out.candidates]))
        queued = {c.url for c in children}
        children += [c for c in out.candidates if c.url in missing and c.url not in queued]
    ctx.store.add_pending(children)       # rows first, then messages: a lost message is found again
    publish(children)
    if out.document_id is not None and site.id in indexed_sites():
        # Re-indexing (Phase 2): a new or changed page gets its new version chunked and embedded on the
        # ai-workers. Only this page; its old version's chunks are no longer used by search.
        publish_index_jobs([out.document_id])

    outcome = out.skipped or (out.change.value if out.change else "links_only")
    ctx.store.done(job, outcome, out.status)
    ctx.heartbeat.jobs_done += 1
    ctx.store.maybe_finish(job.crawl_id)
    log.info("%s", out.summary())
    return outcome


def _handle_fetch_error(task, ctx, site, job: CrawlJob, exc: FetchError) -> str:
    attempts = ctx.store.attempts(job)                 # tries made so far, this one included
    if exc.retryable and attempts <= site.max_retries:
        settings = get_settings()
        delay = backoff_delay(attempts - 1, settings.backoff_base_s, settings.backoff_cap_s, exc.retry_after)
        ctx.store.retrying(job, str(exc), exc.status)
        after = f" (Retry-After {exc.retry_after:.0f}s)" if exc.retry_after is not None else ""
        log.warning("%s -> attempt %d/%d failed, retry in %.1fs%s", exc, attempts, site.max_retries + 1,
                    delay, after)
        raise task.retry(countdown=delay, exc=exc, max_retries=None)
    ctx.store.failed(job, site.id, exc)
    ctx.store.maybe_finish(job.crawl_id)
    log.error("DEAD-LETTER after %d attempts: %s (%s)", attempts, job.url, exc)
    return "dead_letter"


@app.task(name="recipeai.requeue_stale")
def requeue_stale() -> int:
    """Safety net: a URL registered as pending but whose message never arrived is published again."""
    ctx = get_context()
    jobs = ctx.store.stale(get_settings().stale_task_seconds)
    publish(jobs)
    if jobs:
        log.warning("re-published %d stale jobs", len(jobs))
    return len(jobs)


@app.task(name="recipeai.finish_crawls")
def finish_crawls() -> int:
    ctx = get_context()
    finished = [c for c in ctx.store.running_crawls() if ctx.store.maybe_finish(c)]
    return len(finished)
