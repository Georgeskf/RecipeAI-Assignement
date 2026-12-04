"""The scraping pipeline on a small fake recipe site (fake network + in-memory Redis).

The fake site has two listing pages (pagination), three recipes, a page disallowed by robots.txt
and a link to another domain.
"""

import httpx
import pytest

from scraper.change import ChangeKind
from scraper.crawler import Crawler, RateLimited, run_with_retries
from scraper.fetcher import FetchError, HttpFetcher
from scraper.frontier import Frontier
from scraper.ratelimit import RateLimiter
from scraper.robots import RobotsCache
from scraper.sites import load_sites
from scraper.state import PageStateStore

UA = "RecipeAIBot/0.1 (+https://github.com/Georgeskf/RecipeAI-Assignement; contact: test@example.com)"

SITE_YAML = r"""
sites:
  fake:
    name: Fake recipes
    kind: paginated
    seeds: ['https://recipes.test/list?page=1']
    allowed_domains: [recipes.test]
    follow_patterns: ['^https://recipes\.test/(list\?page=\d+|recipe/[a-z-]+|private/.*)$']
    document_patterns: ['^https://recipes\.test/recipe/']
    depth_neutral_patterns: ['/list\?page=\d+$']
    rate_limit_rps: 1000
    max_depth: 1
    max_pages: 50
"""


def recipe(title, body="Mix and bake."):
    return f"<html><body><nav>menu</nav><main><h1>{title}</h1><p>{body}</p></main></body></html>"


class FakeSite:
    """Serves pages from a dict; records every request."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.pages = {
            "/robots.txt": (200, "User-agent: *\nDisallow: /private/\n", {}),
            "/list?page=1": (200, '<a href="/recipe/hummus">Hummus</a> <a href="/recipe/falafel">Falafel</a>'
                                  '<a href="/list?page=2">next</a> <a href="/private/admin">admin</a>'
                                  '<a href="https://other.test/x">elsewhere</a>', {}),
            "/list?page=2": (200, '<a href="/recipe/hummus#top">Hummus again</a> <a href="/recipe/tabbouleh">T</a>'
                                  '<a href="/list?page=1">prev</a>', {}),
            "/recipe/hummus": (200, recipe("Hummus"), {"ETag": '"h1"'}),
            "/recipe/falafel": (200, recipe("Falafel"), {}),
            "/recipe/tabbouleh": (200, recipe("Tabbouleh"), {}),
            "/private/admin": (200, "secret", {}),
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = request.url.raw_path.decode()
        status, body, headers = self.pages.get(key, (404, "not found", {}))
        if status == 200 and "etag" in {k.lower() for k in headers} and \
                request.headers.get("if-none-match") == headers.get("ETag"):
            return httpx.Response(304, headers=headers)
        ctype = "text/plain" if key.endswith(".txt") else "text/html"
        return httpx.Response(status, headers={"content-type": ctype, **headers}, text=body)

    def paths(self):
        return [r.url.raw_path.decode() for r in self.requests]


@pytest.fixture
def site(tmp_path):
    path = tmp_path / "sites.yaml"
    path.write_text(SITE_YAML)
    return load_sites(path)["fake"]


@pytest.fixture
def fake():
    return FakeSite()


def make_crawler(site, fake, redis_client, crawl_id="c1", max_pages=None):
    http = HttpFetcher(UA, transport=httpx.MockTransport(fake.handler))
    frontier = Frontier(redis_client, crawl_id, site, max_pages)
    return Crawler(site, frontier, RobotsCache(redis_client, http.fetch_text, UA), RateLimiter(redis_client),
                   PageStateStore(redis_client, site.id), http), frontier


def crawl_all(crawler, frontier, mode="full"):
    queue, outcomes = list(frontier.seed_jobs(mode)), []
    while queue:
        out = crawler.process(queue.pop(0))
        crawler.state.record(out)
        outcomes.append(out)
        queue.extend(out.enqueued)
    return {o.job.url.replace("https://recipes.test", ""): o for o in outcomes}


def test_full_crawl(site, fake, redis_client):
    crawler, frontier = make_crawler(site, fake, redis_client)
    results = crawl_all(crawler, frontier)

    assert set(results) == {"/list?page=1", "/list?page=2", "/recipe/hummus", "/recipe/falafel",
                            "/recipe/tabbouleh", "/private/admin"}
    # robots.txt: downloaded once, the disallowed page is never fetched
    assert fake.paths().count("/robots.txt") == 1
    assert results["/private/admin"].skipped == "robots"
    assert "/private/admin" not in fake.paths()
    # every page fetched exactly once although hummus is linked twice (once with #top)
    fetched = [p for p in fake.paths() if p != "/robots.txt"]
    assert len(fetched) == len(set(fetched)) == 5
    # other domains are not followed
    assert all(r.url.host == "recipes.test" for r in fake.requests)
    # listing pages only give links; recipes become documents (version 1)
    assert results["/list?page=1"].document is None
    hummus = results["/recipe/hummus"]
    assert hummus.change is ChangeKind.NEW and hummus.version == 1
    assert hummus.document.title == "Hummus"
    assert "menu" not in hummus.document.text()            # navigation cleaned away


def test_pagination_does_not_count_as_depth(site, fake, redis_client):
    crawler, frontier = make_crawler(site, fake, redis_client)
    results = crawl_all(crawler, frontier)
    assert results["/list?page=2"].job.depth == 0             # depth-neutral
    assert results["/recipe/tabbouleh"].job.depth == 1        # max_depth is 1: still reached


def test_page_budget(site, fake, redis_client):
    crawler, frontier = make_crawler(site, fake, redis_client, max_pages=3)
    results = crawl_all(crawler, frontier)
    assert len(results) == 3
    assert frontier.budget_used() == 3


def test_two_workers_share_the_seen_set(site, fake, redis_client):
    """Two crawler objects (two workers) in the same crawl: a link found by both is queued once."""
    w1, f1 = make_crawler(site, fake, redis_client)
    w2, _ = make_crawler(site, fake, redis_client)
    jobs = f1.seed_jobs()
    out1 = w1.process(jobs[0])                                  # worker 1: page 1 -> hummus, falafel, page 2
    out2 = w2.process(next(j for j in out1.enqueued if "page=2" in j.url))   # worker 2: page 2
    queued = [j.url for j in out1.enqueued + out2.enqueued]
    assert queued.count("https://recipes.test/recipe/hummus") == 1
    assert "https://recipes.test/recipe/tabbouleh" in queued


def test_incremental_recrawl(site, fake, redis_client):
    crawler, frontier = make_crawler(site, fake, redis_client, crawl_id="first")
    crawl_all(crawler, frontier)

    # between the crawls: falafel edited, tabbouleh deleted, hummus untouched (server supports ETag)
    fake.pages["/recipe/falafel"] = (200, recipe("Falafel", "Fry until golden."), {})
    del fake.pages["/recipe/tabbouleh"]
    fake.requests.clear()

    crawler2, frontier2 = make_crawler(site, fake, redis_client, crawl_id="second")
    results = crawl_all(crawler2, frontier2, mode="incremental")

    hummus_request = next(r for r in fake.requests if r.url.path == "/recipe/hummus")
    assert hummus_request.headers["if-none-match"] == '"h1"'           # validator sent back
    assert results["/recipe/hummus"].change is ChangeKind.NOT_MODIFIED   # 304: nothing downloaded
    assert results["/recipe/falafel"].change is ChangeKind.CHANGED
    assert results["/recipe/falafel"].version == 2                      # new version, v1 kept
    assert results["/recipe/tabbouleh"].change is ChangeKind.REMOVED
    assert PageStateStore(redis_client, "fake").get("https://recipes.test/recipe/tabbouleh").removed


def test_unchanged_page_without_validators(site, fake, redis_client):
    crawler, frontier = make_crawler(site, fake, redis_client, crawl_id="a")
    crawl_all(crawler, frontier)
    crawler2, frontier2 = make_crawler(site, fake, redis_client, crawl_id="b")
    results = crawl_all(crawler2, frontier2, mode="incremental")
    assert results["/recipe/falafel"].change is ChangeKind.UNCHANGED   # no ETag: same content hash
    assert results["/recipe/falafel"].version == 1


def test_same_content_under_another_url_is_skipped(site, fake, redis_client):
    fake.pages["/recipe/tabbouleh"] = (200, recipe("Hummus"), {})     # copy of the hummus page
    crawler, frontier = make_crawler(site, fake, redis_client)
    results = crawl_all(crawler, frontier)
    first, second = sorted([results["/recipe/hummus"], results["/recipe/tabbouleh"]],
                           key=lambda o: o.skipped or "")
    assert first.change is ChangeKind.NEW
    assert second.skipped == "duplicate" and second.duplicate_of == first.job.url


# --------------------------------------------------------------------------- retries

def test_retry_after_429_then_success(site, fake, redis_client):
    calls = {"n": 0}
    original = fake.handler

    def flaky(request):
        if request.url.path == "/recipe/hummus":
            calls["n"] += 1
            if calls["n"] <= 2:
                return httpx.Response(429, headers={"Retry-After": "4"})
        return original(request)

    fake.handler = flaky
    crawler, frontier = make_crawler(site, fake, redis_client)
    job = frontier.offer("https://recipes.test/recipe/hummus", 1)
    slept = []
    out = run_with_retries(crawler.process, job, max_retries=4, sleep=slept.append)
    assert out.change is ChangeKind.NEW
    assert len(slept) == 2 and all(s >= 4 for s in slept)          # Retry-After honored
    assert job.attempt == 2


def test_always_failing_url_gives_up(site, fake, redis_client):
    fake.pages["/recipe/hummus"] = (503, "down", {})
    crawler, frontier = make_crawler(site, fake, redis_client)
    job = frontier.offer("https://recipes.test/recipe/hummus", 1)
    slept = []
    with pytest.raises(FetchError) as err:
        run_with_retries(crawler.process, job, max_retries=3, base=2, sleep=slept.append)
    assert err.value.status == 503
    assert job.attempt == 4                                       # 1 try + 3 retries
    assert len(slept) == 3 and slept[0] < slept[1] < slept[2] * 2   # growing waits


def test_permanent_error_is_not_retried(site, fake, redis_client):
    fake.pages["/recipe/hummus"] = (403, "forbidden", {})
    crawler, frontier = make_crawler(site, fake, redis_client)
    job = frontier.offer("https://recipes.test/recipe/hummus", 1)
    slept = []
    with pytest.raises(FetchError):
        run_with_retries(crawler.process, job, max_retries=3, sleep=slept.append)
    assert slept == [] and job.attempt == 1


def test_budget_goes_to_content_pages_first(site, fake, redis_client):
    """Listing page 1 links to page 2 *before* the recipes in the HTML; with a budget of 3 pages
    the two recipes are still queued, not the second listing page."""
    fake.pages["/list?page=1"] = (200, '<a href="/list?page=2">next</a> <a href="/recipe/hummus">H</a>'
                                       '<a href="/recipe/falafel">F</a>', {})
    crawler, frontier = make_crawler(site, fake, redis_client, max_pages=3)
    results = crawl_all(crawler, frontier)
    assert set(results) == {"/list?page=1", "/recipe/hummus", "/recipe/falafel"}


def test_busy_rate_limit_raises_instead_of_sleeping(site, fake, redis_client):
    """In a worker (defer_after_s set) a long rate-limit wait gives the job back instead of sleeping."""
    crawler, frontier = make_crawler(site, fake, redis_client)
    crawler.defer_after_s = 0.5
    job = frontier.seed_jobs()[0]
    now_ms = int(redis_client.time()[0]) * 1000
    redis_client.set("ratelimit:recipes.test", now_ms + 5000)      # the next free slot is 5 s away
    with pytest.raises(RateLimited) as limited:
        crawler.process(job)
    assert 4 <= limited.value.retry_in_s <= 5
    assert "/list?page=1" not in fake.paths()                       # nothing was fetched
    redis_client.delete("ratelimit:recipes.test")
    assert crawler.process(job).status == 200                      # free again: processed normally
