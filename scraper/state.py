"""What we know about each page from earlier crawls: validators, content hash, version.

Needed for re-crawls: send ETag / Last-Modified back, compare content hashes, and "skip content
you already have", also when the same content appears under another URL.

Two implementations with the same methods (get, owner_of_content, record):
  * PageStateStore here: Redis, used by the single-process debug command (scraper.crawl);
  * scraper.storage.PostgresStore: used by the workers; it also stores documents, versions,
    raw HTML, tables and links.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass

from .urls import url_hash


@dataclass
class PageState:
    url: str
    content_hash: str | None = None
    etag: str | None = None
    last_modified: str | None = None
    version: int = 0
    removed: bool = False


class PageStateStore:
    def __init__(self, redis_client, site_id: str):
        self.redis = redis_client
        self.site_id = site_id
        self.pages_key = f"pages:{site_id}"            # hash: url hash -> PageState JSON
        self.content_key = f"content:{site_id}"        # hash: content hash -> URL that has it

    def get(self, url: str) -> PageState | None:
        raw = self.redis.hget(self.pages_key, url_hash(url))
        return PageState(**json.loads(raw)) if raw else None

    def save(self, state: PageState) -> None:
        self.redis.hset(self.pages_key, url_hash(state.url), json.dumps(asdict(state)))
        if state.content_hash and not state.removed:
            self.redis.hsetnx(self.content_key, state.content_hash, state.url)

    def owner_of_content(self, content_hash: str) -> str | None:
        """URL that already has exactly this content, if any."""
        raw = self.redis.hget(self.content_key, content_hash)
        return raw.decode() if isinstance(raw, bytes) else raw

    def count(self) -> int:
        return int(self.redis.hlen(self.pages_key))

    def record(self, out, crawl_id: str | None = None) -> None:
        """Save what a processed page changed (out is a crawler.PageOutcome)."""
        from .change import ChangeKind

        previous, fetch = out.previous, out.fetch
        if out.change is ChangeKind.REMOVED and previous:
            previous.removed = True                       # marked removed, history kept
            self.save(previous)
        elif out.skipped:
            return
        elif out.change in (ChangeKind.NEW, ChangeKind.CHANGED):
            self.save(PageState(out.job.url, out.content_hash, fetch.etag, fetch.last_modified, out.version))
        elif out.change is ChangeKind.UNCHANGED and previous:   # refresh validators only
            previous.etag, previous.last_modified = fetch.etag, fetch.last_modified
            self.save(previous)
