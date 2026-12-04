"""Everything a worker process keeps between jobs: connections, fetchers, the browser, heartbeats.

Created once per worker process (lazily) and reused, so a job does not open new connections or
start a new browser each time. The worker itself stays stateless: nothing here is needed to
resume a crawl; all crawl state lives in RabbitMQ, Redis and PostgreSQL.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time

import redis

from ..crawler import Crawler
from ..db.models import Crawl
from ..fetcher import BrowserFetcher, HttpFetcher
from ..frontier import Frontier
from ..jobs import CrawlStore
from ..ratelimit import RateLimiter
from ..robots import RobotsCache
from ..settings import get_settings
from ..sites import SiteConfig, get_site
from ..storage import PostgresStore

log = logging.getLogger(__name__)

HEARTBEAT_PREFIX = "worker:alive:"
HEARTBEAT_INTERVAL_S = 3
HEARTBEAT_TTL_S = 10     # a worker that stops sending heartbeats disappears from "active workers" after 10 s


class Heartbeat:
    """Every few seconds: SET worker:alive:<hostname> {...} EX 10 in Redis (shown as active workers)."""

    def __init__(self, redis_client, hostname: str):
        self.redis = redis_client
        self.hostname = hostname
        self.started = time.time()
        self.current_url: str | None = None
        self.jobs_done = 0
        self._stop = threading.Event()

    def beat(self) -> None:
        payload = {"hostname": self.hostname, "pid": os.getpid(), "since": self.started,
                   "current_url": self.current_url, "jobs_done": self.jobs_done, "at": time.time()}
        self.redis.set(HEARTBEAT_PREFIX + self.hostname, json.dumps(payload), ex=HEARTBEAT_TTL_S)

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                self.beat()
            except redis.RedisError as exc:
                log.warning("heartbeat failed: %s", exc)
            self._stop.wait(HEARTBEAT_INTERVAL_S)

    def start(self) -> None:
        threading.Thread(target=self.run, name="heartbeat", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self.redis.delete(HEARTBEAT_PREFIX + self.hostname)


class WorkerContext:
    def __init__(self):
        self.settings = get_settings()
        self.hostname = socket.gethostname()
        self.redis = redis.Redis.from_url(self.settings.redis_url)
        self.store = CrawlStore()
        self.limiter = RateLimiter(self.redis)
        self._http: dict[float, HttpFetcher] = {}
        self._browser: BrowserFetcher | None = None
        self._robots: RobotsCache | None = None
        self._crawls: dict[str, Crawl] = {}
        self.heartbeat = Heartbeat(self.redis, self.hostname)

    def site(self, site_id: str) -> SiteConfig:
        return get_site(site_id)

    def crawl(self, crawl_id: str) -> Crawl | None:
        if crawl_id not in self._crawls:
            crawl = self.store.get_crawl(crawl_id)
            if crawl is None:
                return None
            if len(self._crawls) > 100:
                self._crawls.clear()
            self._crawls[crawl_id] = crawl
        return self._crawls[crawl_id]

    def http(self, timeout_s: float) -> HttpFetcher:
        if timeout_s not in self._http:
            self._http[timeout_s] = HttpFetcher(self.settings.user_agent, timeout_s=timeout_s)
        return self._http[timeout_s]

    def browser(self) -> BrowserFetcher:
        if self._browser is None:
            self._browser = BrowserFetcher(self.settings.user_agent, timeout_s=30)
        return self._browser

    def robots(self) -> RobotsCache:
        if self._robots is None:
            self._robots = RobotsCache(self.redis, self.http(self.settings.fetch_timeout_s).fetch_text,
                                       self.settings.user_agent)
        return self._robots

    def crawler(self, site: SiteConfig, crawl: Crawl) -> Crawler:
        frontier = Frontier(self.redis, crawl.id, site, crawl.max_pages)
        browser = self.browser() if site.renderer == "browser" else None
        return Crawler(site, frontier, self.robots(), self.limiter, PostgresStore(site, self.store.engine),
                       self.http(site.timeout_s), browser, defer_after_s=self.settings.rate_defer_after_s)

    def close(self) -> None:
        self.heartbeat.stop()
        if self._browser:
            self._browser.close()
        for fetcher in self._http.values():
            fetcher.close()


_context: WorkerContext | None = None


def get_context() -> WorkerContext:
    global _context
    if _context is None:
        _context = WorkerContext()
    return _context


def close_context() -> None:
    global _context
    if _context is not None:
        _context.close()
        _context = None
