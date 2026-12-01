"""Crawl bookkeeping in PostgreSQL: every write is idempotent (a job may run twice)."""

import pytest

from scraper.fetcher import FetchError
from scraper.frontier import CrawlJob
from scraper.jobs import CrawlStore

pytestmark = pytest.mark.integration


@pytest.fixture
def store(db_engine):
    return CrawlStore(db_engine)


@pytest.fixture
def crawl_id(store):
    return store.create_crawl("eatfresh", "full", 100)


def job(crawl_id, path="/a", depth=0):
    return CrawlJob(crawl_id, "eatfresh", f"https://eatfresh.org{path}", depth)


def test_registering_a_url_twice_keeps_one_row(store, crawl_id):
    assert store.add_pending([job(crawl_id, "/a"), job(crawl_id, "/b")]) == 2
    assert store.add_pending([job(crawl_id, "/a"), job(crawl_id, "/c")]) == 1     # /a ignored
    assert store.progress(crawl_id) == {"pending": 3, "total": 3}


def test_job_lifecycle_and_duplicate_delivery(store, crawl_id):
    j = job(crawl_id)
    store.add_pending([j])
    assert store.start(j, "worker-1") == "pending"
    store.done(j, "new", 200)
    assert store.start(j, "worker-2") == "done"          # delivered again: the worker skips it
    assert store.attempts(j) == 1                       # ...and it does not count as an attempt
    assert store.progress(crawl_id) == {"done": 1, "total": 1}


def test_redelivery_after_a_killed_worker_is_detected(store, crawl_id):
    j = job(crawl_id)
    store.add_pending([j])
    store.start(j, "worker-1")                           # worker-1 is killed here
    assert store.start(j, "worker-2") == "running"      # worker-2 sees it was interrupted
    assert store.attempts(j) == 2
    store.done(j, "new", 200)
    assert store.progress(crawl_id) == {"done": 1, "total": 1}


def test_dead_letter_is_one_entry_per_url(store, crawl_id):
    j = job(crawl_id)
    store.add_pending([j])
    for _ in range(4):
        store.start(j, "w")
    err = FetchError("HTTP 500 for x", kind="http", status=500, retryable=True)
    store.failed(j, "eatfresh", err)
    store.failed(j, "eatfresh", err)                     # the same final failure processed twice
    letters = store.dead_letters()
    assert len(letters) == 1
    assert (letters[0].attempts, letters[0].http_status, letters[0].error_kind) == (4, 500, "http")
    assert store.progress(crawl_id) == {"failed": 1, "total": 1}


def test_crawl_finishes_when_nothing_is_active(store, crawl_id):
    a, b = job(crawl_id, "/a"), job(crawl_id, "/b")
    store.add_pending([a, b])
    store.start(a, "w")
    store.done(a, "new", 200)
    assert not store.maybe_finish(crawl_id)              # /b still pending
    store.start(b, "w")
    store.failed(b, "eatfresh", FetchError("boom", kind="http", status=500, retryable=False))
    assert store.maybe_finish(crawl_id)
    assert not store.maybe_finish(crawl_id)              # second call changes nothing
    assert store.get_crawl(crawl_id).status == "finished"


def test_retry_from_dead_letter_queue(store, crawl_id):
    j = job(crawl_id)
    store.add_pending([j])
    store.start(j, "w")
    store.failed(j, "eatfresh", FetchError("boom", kind="timeout", retryable=True))
    store.maybe_finish(crawl_id)
    dl = store.dead_letters()[0]
    again = store.retry_dead_letter(dl.id)
    assert again.url == j.url and again.crawl_id == crawl_id
    assert store.progress(crawl_id) == {"pending": 1, "total": 1}
    assert store.attempts(j) == 0                                  # a full set of retries again
    assert store.get_crawl(crawl_id).status == "running"          # crawl reopened
    assert store.retry_dead_letter(dl.id) is None                  # cannot be retried twice
    assert store.dead_letters() == []                              # no longer listed as failed


def test_missing_rows_found_for_repair(store, crawl_id):
    store.add_pending([job(crawl_id, "/a")])
    urls = ["https://eatfresh.org/a", "https://eatfresh.org/b"]
    assert store.missing(crawl_id, urls) == ["https://eatfresh.org/b"]


def test_stale_pending_jobs_are_found(store, crawl_id):
    store.add_pending([job(crawl_id, "/a")])
    assert store.stale(older_than_s=3600) == []
    stale = store.stale(older_than_s=0)
    assert [j.url for j in stale] == ["https://eatfresh.org/a"]
    assert store.stale(older_than_s=60) == []                       # queued_at refreshed
