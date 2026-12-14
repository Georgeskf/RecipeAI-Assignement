"""Embedding the chunks of a document version (Phase 2, Task 3), with the fake embedding model."""

import pytest
from sqlalchemy import func, select

from scraper.ai import ModelError
from scraper.ai.cache import ModelCache
from scraper.ai.fake import FakeEmbeddings
from scraper.db.models import EMBED_DIM, ChunkRow, Document, Page
from scraper.db.session import session_scope
from scraper.rag.indexing import index_document
from scraper.rag.store import ChunkStore
from scraper.worker import ai_tasks

pytestmark = pytest.mark.integration

URL = "https://en.wikibooks.org/wiki/Cookbook:Hummus"


def blocks(method="Blend the chickpeas with the tahini until smooth."):
    return [{"type": "heading", "level": 2, "text": "Ingredients"},
            {"type": "list", "items": ["1 can chickpeas", "2 tbsp tahini"]},
            {"type": "heading", "level": 2, "text": "Method"},
            {"type": "paragraph", "text": method * 6}]


def new_version(engine, blocks, site="wikibooks", url=URL) -> int:
    """Store the next version of a page and make it current. Returns the document id."""
    with session_scope(engine) as s:
        page = s.scalar(select(Page).where(Page.url == url))
        if page is None:
            page = Page(site_id=site, url_hash=url[-40:], url=url, status="active", current_version=0)
            s.add(page)
            s.flush()
        version = page.current_version + 1
        doc = Document(page_id=page.id, site_id=site, url=url, version=version, title="Cookbook:Hummus",
                       blocks=blocks, fields={}, text="", content_hash=f"hash{version}", crawled_at=func.now())
        s.add(doc)
        s.flush()
        page.current_version, page.current_document_id = version, doc.id
        return doc.id


def vectors(engine, document_id):
    with session_scope(engine) as s:
        return s.execute(select(ChunkRow.scheme, ChunkRow.embedding, ChunkRow.embed_model)
                         .where(ChunkRow.document_id == document_id)).all()


@pytest.fixture
def embedder():
    return FakeEmbeddings(dim=EMBED_DIM)


def run(engine, document_id, embedder, cache=None):
    return index_document(document_id, store=ChunkStore(engine), cache=cache or ModelCache(engine),
                          embedder=embedder, batch=2)


def test_every_chunk_of_both_schemes_gets_a_vector(db_engine, embedder):
    doc = new_version(db_engine, blocks())
    result = run(db_engine, doc, embedder)
    rows = vectors(db_engine, doc)
    assert {scheme for scheme, _, _ in rows} == {"sections", "windows"}
    assert result.embedded == len(rows) and all(len(v) == EMBED_DIM for _, v, _ in rows)
    assert {model for _, _, model in rows} == {"fake-embed"}
    assert all(len(call) <= 2 for call in embedder.calls)                    # batches


def test_running_twice_changes_nothing(db_engine, embedder):
    doc = new_version(db_engine, blocks())
    run(db_engine, doc, embedder)
    calls = len(embedder.calls)
    again = run(db_engine, doc, embedder)
    assert (again.chunked, again.embedded) == ({}, 0) and len(embedder.calls) == calls


def test_a_new_version_only_sends_the_changed_text_to_the_model(db_engine, embedder):
    first = new_version(db_engine, blocks())
    run(db_engine, first, embedder)
    second = new_version(db_engine, blocks(method="Blend everything with ice water for a lighter dip."))
    result = run(db_engine, second, embedder)
    assert result.embedded == len(vectors(db_engine, second))
    assert result.from_cache > 0                      # the ingredients part did not change
    assert 0 < result.sent_to_model < result.embedded
    assert result.sent_to_model + result.from_cache == result.embedded


def test_only_documents_missing_chunks_or_vectors_are_listed(db_engine, embedder):
    done = new_version(db_engine, blocks())
    run(db_engine, done, embedder)
    other = new_version(db_engine, blocks(), url="https://en.wikibooks.org/wiki/Cookbook:Falafel")
    ChunkStore(db_engine).chunk(other)                # chunked but not embedded
    third = new_version(db_engine, blocks(), url="https://en.wikibooks.org/wiki/Cookbook:Tabbouleh")
    store = ChunkStore(db_engine)
    assert store.to_index("fake-embed", ["wikibooks"]) == [other, third]
    assert store.to_index("another-model", ["wikibooks"]) == [done, other, third]   # model change: redo all


def test_a_model_with_the_wrong_vector_size_is_refused(db_engine):
    doc = new_version(db_engine, blocks())
    with pytest.raises(ModelError) as error:
        run(db_engine, doc, FakeEmbeddings(dim=8))
    assert not error.value.retryable
    assert all(v is None for _, v, _ in vectors(db_engine, doc))


def test_the_stats_count_embedded_chunks(db_engine, embedder):
    doc = new_version(db_engine, blocks())
    run(db_engine, doc, embedder)
    stats = ChunkStore(db_engine).stats()
    assert all(r.embedded == r.chunks > 0 for r in stats)


def test_the_job_indexes_and_is_idempotent(db_engine, embedder, monkeypatch):
    doc = new_version(db_engine, blocks())
    monkeypatch.setattr(ai_tasks, "ChunkStore", lambda: ChunkStore(db_engine))
    monkeypatch.setattr(ai_tasks, "ModelCache", lambda: ModelCache(db_engine))
    monkeypatch.setattr(ai_tasks, "get_embedding_model", lambda settings: embedder)
    queued = []
    monkeypatch.setattr(ai_tasks.extract_document, "apply_async", lambda args: queued.append(args))
    first = ai_tasks.index_document.run(doc)
    assert first["embedded"] == len(vectors(db_engine, doc)) and set(first["chunked"]) == {"sections", "windows"}
    assert ai_tasks.index_document.run(doc)["embedded"] == 0              # redelivered: nothing new
    assert ai_tasks.index_document.run(999_999)["embedded"] == 0          # unknown document
    assert queued == [[doc]]                                              # its graph extraction (Task 9)


# --------------------------------------------------------------------------- vector search


def search(engine, embedder, text, **kw):
    from scraper.rag.vector import vector_search
    return vector_search(embedder.vector(text), model="fake-embed", engine=engine, **kw)


def chunk_texts(engine, document_id, scheme="sections"):
    from scraper.rag.chunking import embedding_text
    return [embedding_text(r.heading_path, r.text) for r in ChunkStore(engine).for_document(document_id, scheme)]


def test_the_closest_chunk_comes_first(db_engine, embedder):
    doc = new_version(db_engine, blocks())
    run(db_engine, doc, embedder)
    target = chunk_texts(db_engine, doc)[-1]
    hits = search(db_engine, embedder, target, k=10)
    assert hits[0].score == pytest.approx(1.0, abs=1e-4) and hits[0].document_id == doc
    assert "\n".join([" > ".join(hits[0].heading_path), hits[0].text]) == target
    scores = [h.score for h in hits]
    assert len(hits) > 1 and scores == sorted(scores, reverse=True)
    assert {h.scheme for h in hits} == {"sections"}


def test_old_versions_and_removed_pages_are_never_returned(db_engine, embedder):
    old = new_version(db_engine, blocks())
    run(db_engine, old, embedder)
    unchanged = chunk_texts(db_engine, old)[0]                 # also in the new version
    new = new_version(db_engine, blocks(method="Blend everything with ice water."))
    run(db_engine, new, embedder)
    hits = search(db_engine, embedder, unchanged, k=50)
    assert hits and {h.document_id for h in hits} == {new}    # same text, but only the current version

    with session_scope(db_engine) as s:
        s.query(Page).update({Page.status: "removed"})
    assert search(db_engine, embedder, unchanged, k=50) == []


def test_site_filter_and_other_models_vectors(db_engine, embedder):
    wiki = new_version(db_engine, blocks())
    fresh = new_version(db_engine, blocks(), site="eatfresh", url="https://eatfresh.org/recipe/hummus/")
    run(db_engine, wiki, embedder)
    run(db_engine, fresh, embedder)
    text = chunk_texts(db_engine, fresh)[0]
    assert {h.site_id for h in search(db_engine, embedder, text, k=50, sites=["eatfresh"])} == {"eatfresh"}
    from scraper.rag.vector import vector_search
    assert vector_search(embedder.vector(text), model="other", engine=db_engine) == []


# --------------------------------------------------------------------------- failures: retries, dead-letter queue


class Down:
    """An embedding model that always fails, like Ollama stopped or overloaded."""
    name = "fake-embed"

    def __init__(self, retryable=True):
        self.retryable = retryable

    def embed(self, texts, *, kind="document"):
        raise ModelError("connection refused", retryable=self.retryable)


class RetryRequested(Exception):
    pass


@pytest.fixture
def job(db_engine, monkeypatch):
    """Run the index job with a given model and number of earlier tries; retries are recorded, not sent."""
    from scraper.jobs import CrawlStore
    monkeypatch.setattr(ai_tasks, "ChunkStore", lambda: ChunkStore(db_engine))
    monkeypatch.setattr(ai_tasks, "ModelCache", lambda: ModelCache(db_engine))
    monkeypatch.setattr(ai_tasks, "CrawlStore", lambda: CrawlStore(db_engine))
    countdowns = []

    def fake_retry(countdown=None, exc=None, max_retries=None):
        countdowns.append(countdown)
        return RetryRequested()
    monkeypatch.setattr(ai_tasks.index_document, "retry", fake_retry)

    def run_job(document_id, model, retries=0):
        monkeypatch.setattr(ai_tasks, "get_embedding_model", lambda settings: model)
        ai_tasks.index_document.push_request(retries=retries)
        try:
            return ai_tasks.index_document.run(document_id)
        finally:
            ai_tasks.index_document.pop_request()
    run_job.countdowns = countdowns
    return run_job


def test_a_model_error_is_retried_with_backoff(db_engine, job):
    doc = new_version(db_engine, blocks())
    for attempt in range(ai_tasks.MAX_RETRIES):
        with pytest.raises(RetryRequested):
            job(doc, Down(), retries=attempt)
    assert len(job.countdowns) == ai_tasks.MAX_RETRIES and job.countdowns[0] < job.countdowns[-1]


def test_after_the_last_retry_the_job_goes_to_the_dead_letter_queue(db_engine, job, embedder, monkeypatch):
    from scraper import control
    from scraper.jobs import CrawlStore
    doc = new_version(db_engine, blocks())
    result = job(doc, Down(), retries=ai_tasks.MAX_RETRIES)
    assert result["dead_letter"] == "connection refused"
    job(doc, Down(), retries=ai_tasks.MAX_RETRIES)                       # fails again: still one entry
    letter, = CrawlStore(db_engine).dead_letters()
    assert (letter.job, letter.document_id, letter.crawl_id) == ("index", doc, None)
    assert letter.attempts == ai_tasks.MAX_RETRIES + 1 and letter.error_kind == "model"
    assert letter.url == URL and letter.site_id == "wikibooks"

    queued = []
    monkeypatch.setattr(ai_tasks, "publish_index_jobs", queued.extend)
    assert control.retry_dead_letter(letter.id, CrawlStore(db_engine))    # admin: send it back
    assert queued == [doc]
    assert CrawlStore(db_engine).retry_dead_letter(letter.id) is None     # only once
    assert job(doc, embedder)["embedded"] > 0                             # Ollama is back: indexed


def test_an_error_a_retry_cannot_fix_goes_to_the_dead_letter_queue_at_once(db_engine, job):
    from scraper.jobs import CrawlStore
    doc = new_version(db_engine, blocks())
    assert "dead_letter" in job(doc, Down(retryable=False))
    assert job.countdowns == [] and CrawlStore(db_engine).dead_letters()[0].attempts == 1
