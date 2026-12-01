"""Crawl frontier: which URLs a crawl still has to visit, shared by all workers through Redis.

* "seen" set: every URL queued in this crawl (by hash). A URL found by several workers, or written
  differently (normalization makes it identical), is queued only once.
* page budget: a crawl stops queuing new URLs after `max_pages`.
* depth: a URL more than `max_depth` clicks from a seed is not queued (pagination links do not count).

Adding to the seen set and counting the budget happen in one Lua script, so two workers that find
the same link at the same moment cannot both queue it, and the budget is never exceeded.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .sites import SiteConfig
from .urls import url_hash

# KEYS[1] = seen set, KEYS[2] = counter   ARGV[1] = url hash, ARGV[2] = max pages, ARGV[3] = ttl seconds
# Returns 1 = queue it, 0 = already seen, -1 = budget exhausted
_OFFER_LUA = """
if redis.call('SISMEMBER', KEYS[1], ARGV[1]) == 1 then return 0 end
local count = tonumber(redis.call('GET', KEYS[2]) or '0')
if count >= tonumber(ARGV[2]) then return -1 end
redis.call('SADD', KEYS[1], ARGV[1])
redis.call('INCR', KEYS[2])
redis.call('EXPIRE', KEYS[1], ARGV[3])
redis.call('EXPIRE', KEYS[2], ARGV[3])
return 1
"""

QUEUED, ALREADY_SEEN, BUDGET_EXHAUSTED = 1, 0, -1
KEY_TTL_S = 7 * 24 * 3600   # crawl bookkeeping disappears a week after the last activity


@dataclass
class CrawlJob:
    """One URL to visit. Small and JSON-friendly: it is what goes through the queue."""

    crawl_id: str
    site_id: str
    url: str
    depth: int = 0
    attempt: int = 0
    mode: str = "full"          # full | incremental (re-crawl: send ETag / Last-Modified)

    def to_dict(self) -> dict:
        return asdict(self)


class Frontier:
    def __init__(self, redis_client, crawl_id: str, site: SiteConfig, max_pages: int | None = None):
        self.redis = redis_client
        self.crawl_id = crawl_id
        self.site = site
        self.max_pages = max_pages or site.max_pages
        self.seen_key = f"crawl:{crawl_id}:seen"
        self.count_key = f"crawl:{crawl_id}:count"
        self._offer = redis_client.register_script(_OFFER_LUA)

    def _try_add(self, url: str) -> int:
        return int(self._offer(keys=[self.seen_key, self.count_key],
                               args=[url_hash(url), self.max_pages, KEY_TTL_S]))

    def seed_jobs(self, mode: str = "full") -> list[CrawlJob]:
        """Jobs for the site's seeds (depth 0). Seeds are not checked against follow_patterns."""
        return [CrawlJob(self.crawl_id, self.site.id, url, 0, 0, mode)
                for url in self.site.all_seeds() if self._try_add(url) == QUEUED]

    def known_jobs(self, urls: list[str], mode: str) -> list[CrawlJob]:
        """Incremental re-crawl: pages stored earlier are checked again even if nothing links to them
        any more (that is how a deleted page is found and marked removed). Queued at max depth, so
        they are re-checked without widening the crawl."""
        return [CrawlJob(self.crawl_id, self.site.id, url, self.site.max_depth, 0, mode)
                for url in urls if self._try_add(url) == QUEUED]

    def offer(self, url: str, depth: int, mode: str = "full") -> CrawlJob | None:
        """A link found on a page: returns a job if it should be crawled, None otherwise."""
        if depth > self.site.max_depth or not self.site.in_scope(url):
            return None
        if self._try_add(url) != QUEUED:
            return None
        return CrawlJob(self.crawl_id, self.site.id, url, depth, 0, mode)

    def seen_count(self) -> int:
        return int(self.redis.scard(self.seen_key))

    def budget_used(self) -> int:
        return int(self.redis.get(self.count_key) or 0)
