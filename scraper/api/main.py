"""HTTP API (FastAPI). Task 1 only exposes /health; the crawl, document and search
endpoints with authentication are added in Task 5.

OpenAPI docs are generated automatically at /docs.
"""

from __future__ import annotations

import psycopg
import redis
from fastapi import FastAPI
from kombu import Connection

from ..logging_setup import setup_logging
from ..settings import get_settings

setup_logging()
app = FastAPI(title="RecipeAI Scraper API", version="0.1.0")


def _check(fn) -> bool:
    try:
        fn()
        return True
    except Exception:
        return False


def _ping_queue(url: str) -> None:
    with Connection(url, connect_timeout=2) as conn:
        conn.ensure_connection(max_retries=1)


@app.get("/health", tags=["system"])
def health() -> dict:
    """Public health check: can the API reach the database, the cache and the queue?"""
    s = get_settings()
    checks = {
        "database": _check(lambda: psycopg.connect(s.database_url, connect_timeout=2).close()),
        "redis": _check(lambda: redis.Redis.from_url(s.redis_url, socket_timeout=2).ping()),
        "queue": _check(lambda: _ping_queue(s.broker_url)),
    }
    return {"status": "ok" if all(checks.values()) else "degraded", **checks}
