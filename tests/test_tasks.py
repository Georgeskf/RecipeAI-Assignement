"""The Celery crawl task with a real PostgreSQL, in-memory Redis and the fake site from test_crawler.

The broker is not needed: published jobs are captured in a list and run by the test, and
`retry` is replaced to record the countdown instead of sending a message.
"""

import httpx
import pytest

from scraper.fetcher import HttpFetcher
from scraper.frontier import CrawlJob, Frontier
from scraper.jobs import CrawlStore
from scraper.ratelimit import RateLimiter
from scraper.settings import get_settings
from scraper.sites import load_sites
from scraper.worker import context as context_mod
from scraper.worker import tasks
from scraper.worker.context import Heartbeat, WorkerContext
from tests.test_crawler import SITE_YAML, UA, FakeSite

pytestmark = pytest.mark.integration


class RetryRequested(Exception):
    def __init__(self, countdown):
        super().__init__(f"retry in {countdown}s")
        self.countdown = countdown


@pytest.fixture
def site(tmp_path):
    path = tmp_path / "sites.yaml"
    path.write_text(SITE_YAML.replace("max_pages: 50", "max_pages: 50\n    max_retries: 3"))
    return load_sites(path)["fake"]


@pytest.fixture
def env(site, db_engine, redis_client, monkeypatch):
    fake = FakeSite()
    ctx = WorkerContext()
    ctx.redis, ctx.store = redis_client, CrawlStore(db_engine)
    ctx.limiter, ctx.heartbeat = RateLimiter(redis_client), Heartbeat(redis_client, "test-worker")
    ctx.hostname = "test-worker"
    fetcher = HttpFetcher(UA, transport=httpx.MockTransport(lambda r: fake.handler(r)))
    ctx._http = {site.timeout_s: fetcher, get_settings().fetch_timeout_s: fetcher}
    monkeypatch.setattr(ctx, "site", lambda site_id: site)
    monkeypatch.setattr(context_mod, "_context", ctx)

    published, indexed = [], []
    monkeypatch.setattr(tasks, "publish", lambda jobs: published.extend(jobs))
    monkeypatch.setattr(tasks, "publish_index_jobs", lambda ids: indexed.extend(ids))

    def fake_retry(countdown=None, exc=None, max_retries=None):
        return RetryRequested(countdown)
    monkeypatch.setattr(tasks.crawl_page, "retry", fake_retry)

    crawl_id = ctx.store.create_crawl(site.id, "full", 50)
    seeds = Frontier(redis_client, crawl_id, site).seed_jobs()
    ctx.store.add_pending(seeds)
    return {"ctx": ctx, "fake": fake, "crawl_id": crawl_id, "seeds": seeds, "published": published,
            "indexed": indexed, "site": site, "engine": db_engine}


def run(job):
    return tasks.crawl_page.run(job.to_dict())


def drain(env):
    queue, results = list(env["seeds"]), {}
    while queue:
        job = queue.pop(0)
        results[job.url] = run(job)
        queue += env["published"]
        env["published"].clear()
    return results


def test_whole_crawl_through_the_task(env):
    results = drain(env)
    store, crawl_id = env["ctx"].store, env["crawl_id"]
    assert results["https://recipes.test/recipe/hummus"] == "new"
    assert results["https://recipes.test/private/admin"] == "robots"
    assert store.progress(crawl_id) == {"done": 6, "total": 6}
    assert store.get_crawl(crawl_id).status == "finished"


def test_same_job_delivered_twice_is_skipped(env):
    seed = env["seeds"][0]
    run(seed)
    first_children = list(env["published"])
    env["published"].clear()
    assert run(seed) == "skipped: already done"
    assert env["published"] == [] and len(first_children) == 4
    assert env["ctx"].store.attempts(seed) == 1


def test_job_of_a_killed_worker_is_repaired(env):
    """Worker 1 processed the page (links marked seen in Redis) but was killed before publishing them."""
    ctx, seed = env["ctx"], env["seeds"][0]
    ctx.store.start(seed, "worker-1")
    ctx.crawler(ctx.site("fake"), ctx.crawl(seed.crawl_id)).process(seed)   # children now "seen"...
    assert env["published"] == []                                           # ...but never published
    assert run(seed) == "links_only"                                        # redelivered to this worker
    assert {j.url for j in env["published"]} == {
        "https://recipes.test/recipe/hummus", "https://recipes.test/recipe/falafel",
        "https://recipes.test/list?page=2", "https://recipes.test/private/admin"}
    assert ctx.store.attempts(seed) == 2


def test_429_is_retried_after_retry_after(env):
    env["fake"].pages["/recipe/hummus"] = (429, "slow down", {"Retry-After": "4"})
    drain_job = next(j for j in env["seeds"])
    run(drain_job)
    hummus = next(j for j in env["published"] if j.url.endswith("/hummus"))
    with pytest.raises(RetryRequested) as retry:
        run(hummus)
    assert retry.value.countdown >= 4
    assert env["ctx"].store.progress(env["crawl_id"])["retrying"] == 1


def test_always_failing_url_goes_to_dead_letter_queue(env):
    env["fake"].pages["/recipe/hummus"] = (500, "broken", {})
    run(env["seeds"][0])
    hummus = next(j for j in env["published"] if j.url.endswith("/hummus"))
    countdowns = []
    for _ in range(3):                                   # attempts 1-3: retried with growing waits
        with pytest.raises(RetryRequested) as retry:
            run(hummus)
        countdowns.append(retry.value.countdown)
    assert run(hummus) == "dead_letter"                  # attempt 4: given up
    assert countdowns[0] < countdowns[2]
    (letter,) = env["ctx"].store.dead_letters()
    assert letter.attempts == 4 and letter.http_status == 500 and letter.url.endswith("/hummus")


def test_rate_limited_job_is_deferred_not_counted(env):
    """The site has no free slot soon: the job goes back to the queue with a delay, the worker is free."""
    ctx, seed, redis_client = env["ctx"], env["seeds"][0], env["ctx"].redis
    now_ms = int(redis_client.time()[0]) * 1000
    redis_client.set("ratelimit:recipes.test", now_ms + 10_000)     # next slot in 10 s
    with pytest.raises(RetryRequested) as retry:
        run(seed)
    assert 9 <= retry.value.countdown <= 11 + tasks.DEFER_JITTER_S
    assert ctx.store.attempts(seed) == 0                            # a deferral is not a failed try
    assert ctx.store.progress(env["crawl_id"]) == {"pending": 1, "total": 1}
    assert env["published"] == [] and ctx.store.dead_letters() == []

    redis_client.delete("ratelimit:recipes.test")                   # later: the slot is free
    assert run(seed) == "links_only"
    assert ctx.store.attempts(seed) == 1
    assert ctx.store.progress(env["crawl_id"])["done"] == 1


def current_documents(engine):
    from sqlalchemy import select

    from scraper.db.models import Page
    from scraper.db.session import session_scope
    with session_scope(engine) as s:
        return dict(s.execute(select(Page.url, Page.current_document_id)
                              .where(Page.current_document_id.is_not(None))).all())


def test_new_and_changed_pages_of_indexed_sites_are_queued_for_indexing(env, monkeypatch):
    monkeypatch.setattr(tasks, "indexed_sites", lambda: ["fake"])
    drain(env)
    first = current_documents(env["engine"])
    assert sorted(env["indexed"]) == sorted(first.values()) and len(first) == 3        # the 3 recipes
    env["indexed"].clear()

    # Re-crawl: only hummus changed. Its new version is queued; the unchanged pages are not.
    hummus_url = "https://recipes.test/recipe/hummus"
    env["fake"].pages["/recipe/hummus"] = (200, env["fake"].pages["/recipe/falafel"][1]
                                           .replace("Falafel", "Hummus with pine nuts"), {})
    crawl_id = env["ctx"].store.create_crawl("fake", "incremental", 50)
    jobs = [CrawlJob(crawl_id, "fake", url, 1, 0, "incremental") for url in first]
    env["ctx"].store.add_pending(jobs)
    assert {run(job) for job in jobs} == {"changed", "unchanged"}
    now = current_documents(env["engine"])
    assert env["indexed"] == [now[hummus_url]] and now[hummus_url] != first[hummus_url]


def test_sites_outside_rag_sites_are_not_indexed(env, monkeypatch):
    monkeypatch.setattr(tasks, "indexed_sites", lambda: ["wikibooks"])
    drain(env)
    assert env["indexed"] == []
