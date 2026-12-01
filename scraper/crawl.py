"""Run a crawl of one site in a single process (Task 2 demo and manual testing).

    docker compose run --rm worker python -m scraper.crawl --site eatfresh --max-pages 30
    docker compose run --rm worker python -m scraper.crawl --site wikibooks --max-pages 20 --incremental

The URLs to visit are kept in a local list here. Task 3 replaces that list with the RabbitMQ queue
and many worker containers; everything else (robots.txt, the shared rate limit, the seen-set,
change detection) is already shared through Redis and works the same with many workers.
"""

from __future__ import annotations

import argparse
import logging
import time
import uuid
from collections import Counter, deque

import redis

from .crawler import Crawler, run_with_retries
from .fetcher import BrowserFetcher, FetchError, HttpFetcher
from .frontier import Frontier
from .logging_setup import setup_logging
from .ratelimit import RateLimiter
from .robots import RobotsCache
from .settings import get_settings
from .sites import get_site
from .state import PageStateStore

log = logging.getLogger("scraper.crawl")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--site", required=True, help="site id from config/sites.yaml")
    parser.add_argument("--max-pages", type=int, help="override the site's max_pages")
    parser.add_argument("--incremental", action="store_true", help="re-crawl: send ETag / Last-Modified")
    args = parser.parse_args(argv)

    setup_logging()
    settings = get_settings()
    site = get_site(args.site)
    r = redis.Redis.from_url(settings.redis_url)
    crawl_id = uuid.uuid4().hex[:12]
    mode = "incremental" if args.incremental else "full"

    http = HttpFetcher(settings.user_agent, timeout_s=site.timeout_s)
    browser = BrowserFetcher(settings.user_agent, timeout_s=max(30.0, site.timeout_s)) \
        if site.renderer == "browser" else None
    frontier = Frontier(r, crawl_id, site, args.max_pages)
    crawler = Crawler(site, frontier, RobotsCache(r, http.fetch_text, settings.user_agent),
                      RateLimiter(r), PageStateStore(r, site.id), http, browser)

    queue = deque(frontier.seed_jobs(mode))
    log.info("crawl %s of %s (%s, renderer=%s, %.1f req/s): %d seeds",
             crawl_id, site.id, mode, site.renderer, site.rate_limit_rps, len(queue))
    stats: Counter[str] = Counter()
    start = time.monotonic()
    try:
        while queue:
            job = queue.popleft()
            try:
                out = run_with_retries(crawler.process, job, site.max_retries)
            except FetchError as exc:
                stats["failed"] += 1
                log.error("FAILED after %d attempts: %s (%s)", job.attempt, job.url, exc)
                continue
            crawler.state.record(out)
            queue.extend(out.enqueued)
            stats[out.skipped or (out.change.value if out.change else "links_only")] += 1
            log.info("%s", out.summary())
    finally:
        http.close()
        if browser:
            browser.close()

    elapsed = time.monotonic() - start
    done = sum(stats.values())
    per_minute = done / elapsed * 60 if elapsed else 0
    log.info("done: %d pages in %.0fs (%.1f pages/min) %s", done, elapsed, per_minute, dict(stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
