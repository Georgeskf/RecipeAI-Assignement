"""Celery application shared by every worker container.

Workers are stateless: each container connects to the same RabbitMQ queue, Redis and
PostgreSQL, so `docker compose up --scale worker=4` simply adds more consumers.
The crawl task itself is added in Tasks 2-3; for now a `ping` task proves the wiring.
"""

from __future__ import annotations

import socket

from celery import Celery

from ..settings import get_settings

settings = get_settings()

app = Celery("recipeai", broker=settings.broker_url, backend=None)
app.conf.update(
    task_default_queue=settings.queue_name,
    # Acknowledge a job only after it finishes: if the worker is killed mid-job, RabbitMQ redelivers it.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,     # take one job at a time; the others stay in the queue for other workers
    broker_connection_retry_on_startup=True,
)


@app.task(name="recipeai.ping")
def ping() -> str:
    """Return the worker's container name (hostname) - useful to see which worker ran a job."""
    return socket.gethostname()
