"""Chunks in PostgreSQL: the chunking job, which documents need it, statistics."""

import pytest
from sqlalchemy import func, select

from scraper.db.models import ChunkRow, Document, Page
from scraper.db.session import session_scope
from scraper.rag.chunking import SCHEMES
from scraper.rag.store import ChunkStore
from scraper.worker import ai_tasks

pytestmark = pytest.mark.integration

BLOCKS = [
    {"type": "heading", "level": 2, "text": "Ingredients"},
    {"type": "list", "items": ["1 can chickpeas", "2 tbsp tahini"]},
    {"type": "heading", "level": 2, "text": "Method"},
    {"type": "paragraph", "text": "Blend the chickpeas with the tahini until smooth. " * 8},
]


def add_page(engine, site="wikibooks", url="https://en.wikibooks.org/wiki/Cookbook:Hummus", versions=1,
             status="active"):
    """A page with `versions` document versions; the last one is current. Returns the document ids."""
    with session_scope(engine) as s:
        page = Page(site_id=site, url_hash=url[-40:], url=url, status=status)
        s.add(page)
        s.flush()
        ids = []
        for v in range(1, versions + 1):
            doc = Document(page_id=page.id, site_id=site, url=url, version=v, title=f"Cookbook:Hummus v{v}",
                           blocks=BLOCKS, fields={"servings": v}, text="", content_hash=f"{url}{v}"[:64],
                           crawled_at=func.now())
            s.add(doc)
            s.flush()
            ids.append(doc.id)
        page.current_version, page.current_document_id = versions, ids[-1]
    return ids


def chunk_count(engine, **where):
    with session_scope(engine) as s:
        query = select(func.count()).select_from(ChunkRow)
        for key, value in where.items():
            query = query.where(getattr(ChunkRow, key) == value)
        return s.scalar(query)


def test_a_document_gets_both_schemes_once(db_engine):
    doc_id, = add_page(db_engine)
    store = ChunkStore(db_engine)
    created = store.chunk(doc_id)
    assert set(created) == set(SCHEMES) and all(n > 0 for n in created.values())
    assert store.chunk(doc_id) == {}                                   # second run: nothing new
    assert chunk_count(db_engine) == sum(created.values())


def test_chunks_carry_document_version_url_and_heading_path(db_engine):
    doc_id, = add_page(db_engine)
    ChunkStore(db_engine).chunk(doc_id)
    rows = ChunkStore(db_engine).for_document(doc_id, "sections")
    assert [r.position for r in rows] == list(range(len(rows)))
    assert rows[0].heading_path == ["Hummus v1", "Recipe facts"] and rows[0].text == "Servings: 1"
    assert all(r.version == 1 and r.url.endswith("Cookbook:Hummus") and r.site_id == "wikibooks" for r in rows)
    assert ["Hummus v1", "Method"] in [r.heading_path for r in rows]
    assert all(len(r.content_hash) == 64 for r in rows)


def test_only_current_versions_of_indexed_active_sites_are_queued(db_engine):
    old, current = add_page(db_engine, versions=2)
    add_page(db_engine, site="sim", url="http://testserver:8080/sim/recipe/1")           # test site
    add_page(db_engine, url="https://en.wikibooks.org/wiki/Cookbook:Gone", status="removed")
    eatfresh, = add_page(db_engine, site="eatfresh", url="https://eatfresh.org/recipe/x/")
    store = ChunkStore(db_engine)
    assert store.to_chunk(["wikibooks", "eatfresh"]) == [current, eatfresh]
    assert old not in store.to_chunk(["wikibooks"])
    store.chunk(current)
    assert store.to_chunk(["wikibooks", "eatfresh"]) == [eatfresh]


def test_stats_count_current_versions_only(db_engine):
    old, current = add_page(db_engine, versions=2)
    store = ChunkStore(db_engine)
    store.chunk(old)
    store.chunk(current)
    stats = {r.scheme: r for r in store.stats()}
    assert set(stats) == set(SCHEMES)
    assert stats["sections"].documents == 1
    assert stats["sections"].chunks == chunk_count(db_engine, document_id=current, scheme="sections")


def test_the_job_is_idempotent(db_engine, monkeypatch):
    doc_id, = add_page(db_engine)
    monkeypatch.setattr(ai_tasks, "ChunkStore", lambda: ChunkStore(db_engine))
    first = ai_tasks.chunk_document.run(doc_id)
    assert ai_tasks.chunk_document.run(doc_id) == {}                  # redelivered: nothing changes
    assert chunk_count(db_engine) == sum(first.values())
    assert ai_tasks.chunk_document.run(999_999) == {}                 # unknown document: nothing
