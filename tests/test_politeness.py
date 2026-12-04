"""Politeness shared by all workers: per-domain rate limit and robots.txt cache, both in Redis."""

import threading
import time

from scraper.ratelimit import RateLimiter
from scraper.robots import CACHE_TTL_OK, CACHE_TTL_UNREACHABLE, RobotsCache

# --------------------------------------------------------------------------- rate limit

def test_eight_workers_share_one_request_per_second(redis_client):
    """8 workers ask at the same moment: they get slots 0, 1, 2, ... 7 seconds later, not 8 at once."""
    limiters = [RateLimiter(redis_client) for _ in range(8)]   # one limiter object per "worker"
    waits = sorted(lim.reserve("eatfresh.org", rps=1.0) for lim in limiters)
    assert [round(w) for w in waits] == [0, 1, 2, 3, 4, 5, 6, 7]


def test_hosts_are_limited_separately(redis_client):
    lim = RateLimiter(redis_client)
    assert lim.reserve("eatfresh.org", rps=1.0) == 0
    assert lim.reserve("en.wikibooks.org", rps=1.0) == 0          # another site is not slowed down
    assert round(lim.reserve("eatfresh.org", rps=1.0)) == 1


def test_burst_allows_a_few_at_once(redis_client):
    lim = RateLimiter(redis_client)
    waits = [lim.reserve("testserver", rps=2.0, burst=3) for _ in range(5)]
    assert waits[:3] == [0, 0, 0]
    assert [round(w, 1) for w in waits[3:]] == [0.5, 1.0]


def test_crawl_delay_from_robots_slows_down(redis_client):
    lim = RateLimiter(redis_client)
    assert lim.interval_ms(rps=1.0) == 1000
    assert lim.interval_ms(rps=1.0, crawl_delay_s=5) == 5000          # Crawl-delay: 5 wins
    assert lim.interval_ms(rps=1.0, crawl_delay_s=0.2) == 1000        # but never faster than configured
    lim.reserve("slow.org", rps=1.0, crawl_delay_s=5)
    assert round(lim.reserve("slow.org", rps=1.0, crawl_delay_s=5)) == 5


def test_try_reserve_books_a_near_slot(redis_client):
    lim = RateLimiter(redis_client)
    assert lim.try_reserve("eatfresh.org", rps=1.0, max_wait_s=1.0) == (True, 0)
    booked, wait = lim.try_reserve("eatfresh.org", rps=1.0, max_wait_s=1.0)   # next slot in 1 s: still OK
    assert booked and round(wait) == 1


def test_try_reserve_refuses_a_far_slot_without_booking_it(redis_client):
    """A worker that gives its job back must not take a slot: the next worker still gets the same one."""
    lim = RateLimiter(redis_client)
    for _ in range(3):
        lim.reserve("reciperadar.com", rps=0.5)                  # slots at 0, 2 and 4 s are taken
    booked, wait = lim.try_reserve("reciperadar.com", rps=0.5, max_wait_s=1.0)
    assert not booked and round(wait) == 6
    booked, wait = lim.try_reserve("reciperadar.com", rps=0.5, max_wait_s=1.0)
    assert not booked and round(wait) == 6                       # unchanged: nothing was booked
    assert round(lim.reserve("reciperadar.com", rps=0.5)) == 6
    assert lim.try_reserve("en.wikibooks.org", rps=1.0, max_wait_s=1.0) == (True, 0)   # other site: free


def test_real_threads_respect_the_total_rate(redis_client):
    """8 threads send as fast as the limiter lets them for ~1 s at 10 req/s -> about 10 requests, not 80."""
    sent: list[float] = []
    lock = threading.Lock()
    deadline = time.monotonic() + 1.0

    def worker():
        lim = RateLimiter(redis_client)
        while True:
            lim.wait("testserver", rps=10.0)
            now = time.monotonic()
            if now > deadline:
                return
            with lock:
                sent.append(now)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert 8 <= len(sent) <= 12
    gaps = [b - a for a, b in zip(sorted(sent), sorted(sent)[1:], strict=False)]
    assert min(gaps) > 0.07                                            # requests are ~100 ms apart


# --------------------------------------------------------------------------- robots.txt cache

class CountingFetch:
    def __init__(self, status, body):
        self.calls = []
        self.status, self.body = status, body

    def __call__(self, url):
        self.calls.append(url)
        return self.status, self.body


def test_robots_downloaded_once_for_all_workers(redis_client, fixture_text, user_agent):
    fetch = CountingFetch(200, fixture_text("robots_wikibooks.txt"))
    worker_1 = RobotsCache(redis_client, fetch, user_agent)
    worker_2 = RobotsCache(redis_client, fetch, user_agent)          # another worker, same Redis
    assert worker_1.allowed("https://en.wikibooks.org/wiki/Cookbook:Hummus")
    assert not worker_2.allowed("https://en.wikibooks.org/wiki/Special:Random")
    assert worker_2.allowed("https://en.wikibooks.org/wiki/Cookbook:Falafel")
    assert fetch.calls == ["https://en.wikibooks.org/robots.txt"]    # one download in total
    assert 0 < redis_client.ttl("robots:https://en.wikibooks.org/robots.txt") <= CACHE_TTL_OK


def test_unreachable_robots_blocks_and_is_rechecked_soon(redis_client, user_agent):
    cache = RobotsCache(redis_client, CountingFetch(None, None), user_agent)
    assert not cache.allowed("https://down.example/recipes/1")
    assert 0 < redis_client.ttl("robots:https://down.example/robots.txt") <= CACHE_TTL_UNREACHABLE


def test_crawl_delay_read_through_cache(redis_client, user_agent):
    cache = RobotsCache(redis_client, CountingFetch(200, "User-agent: *\nCrawl-delay: 3\n"), user_agent)
    assert cache.crawl_delay("https://slow.example/a") == 3.0
