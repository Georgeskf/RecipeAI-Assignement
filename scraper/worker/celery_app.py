"""Celery application shared by every worker container (and by the API/scheduler to send jobs).

Workers are stateless: each container connects to the same RabbitMQ queues, Redis and PostgreSQL,
so `docker compose up --scale worker=4` simply adds consumers.

Queues:
  crawl        one message per URL to visit
  maintenance  small periodic jobs from the scheduler (kept apart so they never wait behind a big crawl)
  ai           Phase 2 model jobs (embeddings, LLM calls), consumed by the ai-worker containers only,
               so a slow LLM never holds up crawling and each kind of worker scales on its own
"""

from __future__ import annotations

import socket

from celery import Celery
from kombu import Queue

from ..settings import get_settings

settings = get_settings()

app = Celery("recipeai", broker=settings.broker_url, backend=None,
             include=["scraper.worker.tasks", "scraper.worker.ai_tasks"])
app.conf.update(
    task_queues=[Queue(settings.queue_name, durable=True), Queue("maintenance", durable=True),
                 Queue(settings.ai_queue, durable=True)],
    task_default_queue=settings.queue_name,
    task_routes={"recipeai.requeue_stale": {"queue": "maintenance"},
                 "recipeai.finish_crawls": {"queue": "maintenance"},
                 "recipeai.ai.*": {"queue": settings.ai_queue}},
    # Acknowledge a job only after it finishes: if the worker is killed mid-job, RabbitMQ redelivers it.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,     # take one job at a time; the others stay in the queue for other workers
    task_ignore_result=True,
    broker_connection_retry_on_startup=True,
    worker_hijack_root_logger=False,
    beat_schedule={
        "requeue-stale-jobs": {"task": "recipeai.requeue_stale", "schedule": 60.0},
        "finish-crawls": {"task": "recipeai.finish_crawls", "schedule": 30.0},
    },
)


@app.task(name="recipeai.ping")
def ping() -> str:
    """Return the worker's container name (hostname) - useful to see which worker ran a job."""
    return socket.gethostname()
