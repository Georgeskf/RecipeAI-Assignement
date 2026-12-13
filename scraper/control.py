"""Actions on the system, shared by the command line (scraper.admin) and, in Task 5, the API.

    start_crawl          create a crawl, register its seeds, publish them to the queue
    retry_dead_letter    send a failed URL back to the queue
    queue_length         jobs waiting in RabbitMQ
    active_workers       workers whose heartbeat is fresh in Redis
"""

from __future__ import annotations

import json

import redis

from .frontier import Frontier
from .jobs import CrawlStore, ModelJob
from .settings import get_settings
from .sites import get_site
from .storage import PostgresStore
from .worker.context import HEARTBEAT_PREFIX


def _redis() -> redis.Redis:
    return redis.Redis.from_url(get_settings().redis_url)


def start_crawl(site_id: str, mode: str = "full", max_pages: int | None = None,
                store: CrawlStore | None = None) -> str:
    from .worker.tasks import publish  # the Celery app is only loaded when a crawl is really started

    if mode not in ("full", "incremental"):
        raise ValueError("mode must be 'full' or 'incremental'")
    site = get_site(site_id)
    store = store or CrawlStore()
    crawl_id = store.create_crawl(site.id, mode, max_pages or site.max_pages)
    frontier = Frontier(_redis(), crawl_id, site, max_pages or site.max_pages)
    jobs = frontier.seed_jobs(mode)
    if mode == "incremental":   # also re-check every page we already have
        jobs += frontier.known_jobs(PostgresStore(site, store.engine).known_urls(), mode)
    store.add_pending(jobs)
    publish(jobs)
    return crawl_id


def retry_dead_letter(dead_letter_id: int, store: CrawlStore | None = None) -> bool:
    from .worker.ai_tasks import publish_answer_jobs, publish_extract_jobs, publish_index_jobs
    from .worker.tasks import publish

    job = (store or CrawlStore()).retry_dead_letter(dead_letter_id)
    if job is None:
        return False
    if isinstance(job, ModelJob):          # Phase 2: a failed model job goes back to the ai-workers
        if job.job == "answer":
            publish_answer_jobs([job.ask_id])
        elif job.job == "extract":
            publish_extract_jobs([job.document_id])
        else:
            publish_index_jobs([job.document_id])
    else:
        publish([job])
    return True


def queue_length(queue: str | None = None) -> int:
    """Messages ready in the queue (jobs that no worker has taken yet)."""
    from .worker.celery_app import app

    with app.connection_for_read() as conn:
        declared = conn.default_channel.queue_declare(queue or get_settings().queue_name, passive=True)
        return declared.message_count


def active_workers(client: redis.Redis | None = None) -> list[dict]:
    client = client or _redis()
    workers = []
    for key in client.scan_iter(HEARTBEAT_PREFIX + "*"):
        raw = client.get(key)
        if raw:
            workers.append(json.loads(raw))
    return sorted(workers, key=lambda w: w["hostname"])
