"""PostgreSQL storage: raw pages, versions, removed pages, tables, links, rejected documents.

Crawls the fake site from test_crawler with the real PostgresStore.
"""

import httpx
import pytest
from sqlalchemy import func, select

from scraper.change import ChangeKind
from scraper.crawler import Crawler
from scraper.db.models import Document, DocumentTable, Fetch, Link, Page, RawContent, RejectedDocument
from scraper.db.session import session_scope
from scraper.fetcher import HttpFetcher
from scraper.frontier import Frontier
from scraper.jobs import CrawlStore
from scraper.ratelimit import RateLimiter
from scraper.robots import RobotsCache
from scraper.sites import load_sites
from scraper.storage import PostgresStore
from tests.test_crawler import SITE_YAML, UA, FakeSite, recipe

pytestmark = pytest.mark.integration

FIELDS = """
    fields:
      steps: {selector: 'main p', many: true}
"""


@pytest.fixture
def site(tmp_path):
    path = tmp_path / "sites.yaml"
    path.write_text(SITE_YAML.replace("    max_pages: 50\n", "    max_pages: 50\n" + FIELDS))
    return load_sites(path)["fake"]


@pytest.fixture
def fake():
    return FakeSite()


def crawl(site, fake, db_engine, redis_client, mode="full"):
    crawl_id = CrawlStore(db_engine).create_crawl(site.id, mode, 50)
    http = HttpFetcher(UA, transport=httpx.MockTransport(fake.handler))
    store = PostgresStore(site, db_engine)
    crawler = Crawler(site, Frontier(redis_client, crawl_id, site), RobotsCache(redis_client, http.fetch_text, UA),
                      RateLimiter(redis_client), store, http)
    queue, results = crawler.frontier.seed_jobs(mode), {}
    if mode == "incremental":                     # as scraper.control.start_crawl does
        queue += crawler.frontier.known_jobs(store.known_urls(), mode)
    while queue:
        out = crawler.process(queue.pop(0))
        store.record(out, crawl_id)
        results[out.job.url.replace("https://recipes.test", "")] = out
        queue += out.enqueued
    return crawl_id, results


def count(db_engine, model, *where):
    with session_scope(db_engine) as s:
        return s.scalar(select(func.count()).select_from(model).where(*where))


def docs_for(db_engine, path):
    with session_scope(db_engine) as s:
        return list(s.scalars(select(Document).where(Document.url == "https://recipes.test" + path)
                              .order_by(Document.version)))


def test_first_crawl_stores_everything(site, fake, db_engine, redis_client):
    fake.pages["/recipe/falafel"] = (200, recipe("Falafel") .replace("</main>",
        "<table><tr><th>Calories</th><th>Protein</th></tr><tr><td>330</td><td>13 g</td></tr></table></main>"), {})
    crawl_id, _ = crawl(site, fake, db_engine, redis_client)

    assert count(db_engine, Page) == 5                         # robots-blocked page never stored
    assert count(db_engine, Fetch, Fetch.crawl_id == crawl_id) == 5
    with session_scope(db_engine) as s:
        f = s.scalar(select(Fetch).join(Page).where(Page.url.like("%/hummus")))
        assert (f.status_code, f.renderer, f.etag) == (200, "http", '"h1"') and f.fetched_at is not None
        raw = s.get(RawContent, f.raw_sha256)
        assert "<h1>Hummus</h1>" in raw.html                     # raw HTML kept as fetched

    hummus = docs_for(db_engine, "/recipe/hummus")
    assert [d.version for d in hummus] == [1]
    assert hummus[0].title == "Hummus" and hummus[0].blocks[0] == {"type": "heading", "level": 1, "text": "Hummus"}
    assert hummus[0].fields == {"steps": ["Mix and bake."]}      # site-specific field
    assert count(db_engine, Document) == 3                      # 3 recipes; listing pages are not documents

    (table,) = _tables(db_engine, "/recipe/falafel")
    assert table.header == ["Calories", "Protein"] and table.rows == [["330", "13 g"]]
    assert (table.n_rows, table.n_cols) == (1, 2)

    with session_scope(db_engine) as s:
        links = {link.target_url: link for link in s.scalars(
            select(Link).join(Page, Link.source_page_id == Page.id).where(Page.url.like("%page=1")))}
    assert links["https://recipes.test/recipe/hummus"].text == "Hummus"
    assert links["https://other.test/x"].internal is False      # external links are stored too


def _tables(db_engine, path):
    with session_scope(db_engine) as s:
        return list(s.scalars(select(DocumentTable).join(Document).where(Document.url.like("%" + path))))


def test_recrawl_versions_and_removed_pages(site, fake, db_engine, redis_client):
    crawl(site, fake, db_engine, redis_client)
    fake.pages["/recipe/falafel"] = (200, recipe("Falafel", "Fry until golden."), {})
    del fake.pages["/recipe/tabbouleh"]
    _, results = crawl(site, fake, db_engine, redis_client, mode="incremental")

    assert results["/recipe/hummus"].change is ChangeKind.NOT_MODIFIED
    falafel = docs_for(db_engine, "/recipe/falafel")
    assert [d.version for d in falafel] == [1, 2]                    # old version kept
    assert falafel[1].fields == {"steps": ["Fry until golden."]}
    assert [d.version for d in docs_for(db_engine, "/recipe/hummus")] == [1]   # unchanged: no new version
    with session_scope(db_engine) as s:
        tab = s.scalar(select(Page).where(Page.url.like("%/tabbouleh")))
        assert tab.status == "removed" and tab.removed_at is not None
    assert len(docs_for(db_engine, "/recipe/tabbouleh")) == 1         # its history is still there

    # the page comes back: active again, with a new version
    fake.pages["/recipe/tabbouleh"] = (200, recipe("Tabbouleh", "Now with mint."), {})
    crawl(site, fake, db_engine, redis_client, mode="incremental")
    assert [d.version for d in docs_for(db_engine, "/recipe/tabbouleh")] == [1, 2]
    with session_scope(db_engine) as s:
        assert s.scalar(select(Page.status).where(Page.url.like("%/tabbouleh"))) == "active"


def test_unchanged_raw_html_is_stored_once(site, fake, db_engine, redis_client):
    crawl(site, fake, db_engine, redis_client)
    raw_before = count(db_engine, RawContent)
    crawl(site, fake, db_engine, redis_client)                         # full crawl again, same pages
    assert count(db_engine, Fetch) == 10                               # every fetch recorded...
    assert count(db_engine, RawContent) == raw_before                  # ...but the HTML only once


def test_recording_twice_is_idempotent(site, fake, db_engine, redis_client):
    """A job that runs twice (e.g. redelivered) must not create a second version or fetch."""
    crawl_id, results = crawl(site, fake, db_engine, redis_client)
    store = PostgresStore(site, db_engine)
    for out in results.values():
        store.record(out, crawl_id)
    assert count(db_engine, Document) == 3
    assert count(db_engine, Fetch) == 5
    assert [d.version for d in docs_for(db_engine, "/recipe/hummus")] == [1]


def test_invalid_document_is_rejected_with_reason(site, fake, db_engine, redis_client):
    fake.pages["/recipe/falafel"] = (200, "<html><body><main></main></body></html>", {})   # nothing left
    crawl_id, _ = crawl(site, fake, db_engine, redis_client)
    assert docs_for(db_engine, "/recipe/falafel") == []
    with session_scope(db_engine) as s:
        rejected = s.scalar(select(RejectedDocument).where(RejectedDocument.crawl_id == crawl_id))
    assert rejected.url.endswith("/falafel")
    assert "title" in rejected.reason and "blocks" in rejected.reason


def test_deleted_page_that_nothing_links_to_is_still_marked_removed(site, fake, db_engine, redis_client):
    crawl(site, fake, db_engine, redis_client)
    del fake.pages["/recipe/tabbouleh"]
    fake.pages["/list?page=2"] = (200, '<a href="/list?page=1">prev</a>', {})   # link gone too
    _, results = crawl(site, fake, db_engine, redis_client, mode="incremental")
    assert results["/recipe/tabbouleh"].change is ChangeKind.REMOVED
    with session_scope(db_engine) as s:
        assert s.scalar(select(Page.status).where(Page.url.like("%/tabbouleh"))) == "removed"
