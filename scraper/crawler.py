"""Processing one URL: the scraping pipeline.

This module only *decides*; it writes nothing about the page. The caller then passes the outcome to
the store's record() (PostgreSQL in the workers, Redis in the single-process debug command), which
saves the raw page, the new version, tables and links in one go.

    robots.txt allows it?  -> no: skip
    wait for the shared per-domain rate limit (workers: if the wait is long, give the job back instead)
    fetch (plain HTTP or headless browser, per site), conditional on a re-crawl
    304 / 404 / 410        -> not modified / removed
    extract links          -> queue the ones in scope (seen-set, depth and page budget in Redis)
    document page?         -> clean into blocks, content hash, compare with the stored hash
                              new / changed -> new version; unchanged or duplicate content -> skipped

Fetch errors are raised to the caller: a retryable one (429, 5xx, timeout) is retried later with
backoff (see run_with_retries here, and the queue's retries in Task 3).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .backoff import backoff_delay
from .change import ChangeKind, conditional_headers, detect_change
from .cleaning import CleanedPage, clean_html, content_hash
from .fetcher import BrowserFetcher, FetchError, FetchResult, HttpFetcher
from .frontier import CrawlJob, Frontier
from .links import Link, extract_links
from .ratelimit import RateLimiter
from .robots import RobotsCache
from .sites import SiteConfig
from .state import PageState, PageStateStore
from .urls import host_of

log = logging.getLogger(__name__)


class RateLimited(Exception):
    """The site has no free request slot soon: the job should be put back in the queue for `retry_in_s`."""

    def __init__(self, host: str, retry_in_s: float):
        super().__init__(f"rate limit of {host}: next slot in {retry_in_s:.1f}s")
        self.host, self.retry_in_s = host, retry_in_s


@dataclass
class PageOutcome:
    job: CrawlJob
    status: int | None = None
    change: ChangeKind | None = None
    skipped: str | None = None                   # robots | not_html | duplicate
    document: CleanedPage | None = None
    content_hash: str | None = None
    version: int | None = None
    document_id: int | None = None               # set by the storage when this fetch made a new version
    duplicate_of: str | None = None
    links: list[Link] = field(default_factory=list)
    candidates: list[CrawlJob] = field(default_factory=list)   # every in-scope child (new or already seen)
    enqueued: list[CrawlJob] = field(default_factory=list)     # children queued for the first time
    fetch: FetchResult | None = None
    previous: PageState | None = None            # what was stored about this page before this fetch
    waited_s: float = 0.0                        # time spent waiting for the rate limit

    def summary(self) -> str:
        what = self.skipped or (self.change.value if self.change else "links only")
        return (f"{self.status or '-'} {what:<12} depth={self.job.depth} +{len(self.enqueued)} queued "
                f"{self.job.url}")


class Crawler:
    def __init__(self, site: SiteConfig, frontier: Frontier, robots: RobotsCache, limiter: RateLimiter,
                 state: PageStateStore, http: HttpFetcher, browser: BrowserFetcher | None = None,
                 defer_after_s: float | None = None):
        """defer_after_s: if the rate limit would make us wait longer than this, raise RateLimited instead
        of sleeping (workers use it so a slow site does not hold them). None: always wait."""
        self.site = site
        self.defer_after_s = defer_after_s
        self.frontier = frontier
        self.robots = robots
        self.limiter = limiter
        self.state = state
        self.http = http
        self.browser = browser
        if site.renderer == "browser" and browser is None:
            raise ValueError(f"site {site.id} needs a browser fetcher")

    # ------------------------------------------------------------------ one URL

    def process(self, job: CrawlJob) -> PageOutcome:
        out = PageOutcome(job)
        url = job.url
        if not self.robots.allowed(url):
            out.skipped = "robots"
            log.info("blocked by robots.txt: %s", url)
            return out

        out.waited_s = self._wait_for_slot(url)
        previous = self.state.get(url)
        out.previous = previous
        result = self._fetch(url, previous, job.mode)        # FetchError goes up to the caller
        out.fetch, out.status = result, result.status

        if result.status == 304 or result.status in (404, 410):
            out.change = detect_change(result.status, None, previous.content_hash if previous else None)
            out.version = previous.version if previous else None
            return out
        if result.html is None:
            out.skipped = "not_html"
            return out

        out.links = extract_links(result.html, result.final_url, self.site.normalize)
        # Content pages first, so the page budget is spent on documents before navigation pages.
        for link in sorted(out.links, key=lambda link: not self.site.is_document(link.url)):
            depth = self.site.child_depth(job.depth, link.url)
            if depth > self.site.max_depth or not self.site.in_scope(link.url):
                continue
            out.candidates.append(CrawlJob(job.crawl_id, job.site_id, link.url, depth, 0, job.mode))
            child = self.frontier.offer(link.url, depth, job.mode)
            if child:
                out.enqueued.append(child)

        if self.site.is_document(url):
            self._handle_document(out, result, previous)
        return out

    def _wait_for_slot(self, url: str) -> float:
        host, crawl_delay = host_of(url), self.robots.crawl_delay(url)
        if self.defer_after_s is None:
            return self.limiter.wait(host, self.site.rate_limit_rps, self.site.burst, crawl_delay)
        booked, wait = self.limiter.try_reserve(host, self.site.rate_limit_rps, self.site.burst, crawl_delay,
                                                max_wait_s=self.defer_after_s)
        if not booked:
            raise RateLimited(host, wait)
        if wait > 0:
            time.sleep(wait)
        return wait

    def _fetch(self, url: str, previous: PageState | None, mode: str) -> FetchResult:
        if self.site.renderer == "browser":
            return self.browser.fetch(url, wait_for_selector=self.site.wait_for_selector)
        headers = {}
        if mode == "incremental" and previous and not previous.removed:
            headers = conditional_headers(previous.etag, previous.last_modified)
        return self.http.fetch(url, headers)

    def _handle_document(self, out: PageOutcome, result: FetchResult, previous: PageState | None) -> None:
        page = clean_html(result.html, self.site.content_selector, self.site.title_selector,
                          self.site.remove_selectors)
        page.title = self.site.title_for(out.job.url, page.title)
        digest = content_hash(page)
        out.document, out.content_hash = page, digest
        previous_hash = None if previous is None or previous.removed else previous.content_hash
        out.change = detect_change(result.status, digest, previous_hash)

        if out.change is ChangeKind.NEW:
            owner = self.state.owner_of_content(digest)
            if owner and owner != out.job.url:            # same content already stored under another URL
                out.skipped, out.duplicate_of = "duplicate", owner
                return
        if out.change in (ChangeKind.NEW, ChangeKind.CHANGED):
            out.version = (previous.version if previous else 0) + 1
        elif previous:
            out.version = previous.version


def run_with_retries(process: Callable[[CrawlJob], PageOutcome], job: CrawlJob, max_retries: int,
                     base: float = 2.0, cap: float = 120.0,
                     sleep: Callable[[float], None] = time.sleep) -> PageOutcome:
    """Run `process(job)`; on a retryable FetchError wait (backoff + jitter, Retry-After) and try again.

    After `max_retries` retries, or on a permanent error, the FetchError is raised with
    `job.attempt` telling how many attempts were made (Task 3 sends it to the dead-letter queue).
    """
    while True:
        try:
            return process(job)
        except FetchError as exc:
            if not exc.retryable or job.attempt >= max_retries:
                job.attempt += 1
                raise
            delay = backoff_delay(job.attempt, base, cap, exc.retry_after)
            log.warning("%s (attempt %d) -> retry in %.1fs%s", exc, job.attempt + 1, delay,
                        f" (Retry-After {exc.retry_after:.0f}s)" if exc.retry_after is not None else "")
            job.attempt += 1
            sleep(delay)
