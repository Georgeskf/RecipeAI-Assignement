"""Hybrid search (Phase 2, Task 4): keyword search on chunks, query vectors, RRF fusion."""

import pytest

from scraper.rag.chunking import embedding_text
from scraper.rag.keyword import keyword_search
from scraper.rag.store import ChunkStore
from tests.test_indexing import blocks, new_version

pytestmark = pytest.mark.integration

FALAFEL = "https://en.wikibooks.org/wiki/Cookbook:Falafel"


def page(heading, text):
    return [{"type": "heading", "level": 2, "text": heading}, {"type": "paragraph", "text": text}]


def chunked(engine, document_id):
    ChunkStore(engine).chunk(document_id)
    return document_id


# --------------------------------------------------------------------------- keyword search on chunks


def test_words_match_by_their_stem(db_engine):
    doc = chunked(db_engine, new_version(db_engine, blocks()))
    hits = keyword_search("chickpea", engine=db_engine)          # the text says "chickpeas"
    assert hits and {h.document_id for h in hits} == {doc} and all(h.scheme == "sections" for h in hits)
    assert keyword_search("saffron", engine=db_engine) == []


def test_a_heading_match_counts_more_than_a_text_match(db_engine):
    text_only = chunked(db_engine, new_version(db_engine, page("Method", "Stir in the tahini slowly.")))
    in_heading = chunked(db_engine, new_version(db_engine, page("Tahini sauce", "Stir slowly."), url=FALAFEL))
    hits = keyword_search("tahini", engine=db_engine)
    assert [h.document_id for h in hits] == [in_heading, text_only]
    assert hits[0].score > hits[1].score > 0


def test_only_current_versions_and_the_chosen_site(db_engine):
    chunked(db_engine, new_version(db_engine, page("Method", "Top with pine nuts.")))
    current = chunked(db_engine, new_version(db_engine, page("Method", "Top with parsley.")))
    assert keyword_search('"pine nuts"', engine=db_engine) == []            # only in the old version
    assert {h.document_id for h in keyword_search("parsley", engine=db_engine)} == {current}
    fresh = chunked(db_engine, new_version(db_engine, page("Method", "Top with parsley."), site="eatfresh",
                                           url="https://eatfresh.org/recipe/x/"))
    assert {h.document_id for h in keyword_search("parsley", sites=["eatfresh"], engine=db_engine)} == {fresh}
    assert {h.scheme for h in keyword_search("parsley", scheme="windows", engine=db_engine)} == {"windows"}


def test_hits_carry_what_citations_need(db_engine):
    doc = chunked(db_engine, new_version(db_engine, blocks()))
    hit = keyword_search("tahini", engine=db_engine)[0]
    assert hit.url.endswith("Cookbook:Hummus") and hit.version == 1 and hit.heading_path[0] == "Hummus"
    texts = [embedding_text(r.heading_path, r.text) for r in ChunkStore(db_engine).for_document(doc, "sections")]
    assert embedding_text(hit.heading_path, hit.text) in texts


# --------------------------------------------------------------------------- the question's vector (a job)


@pytest.fixture
def worker(db_engine, redis_client, monkeypatch):
    """Run the embed_query job in place of a real ai-worker; `worker.up = False` simulates none running."""
    from scraper.ai.cache import ModelCache
    from scraper.ai.fake import FakeEmbeddings
    from scraper.db.models import EMBED_DIM
    from scraper.rag import query
    from scraper.worker import ai_tasks

    embedder = FakeEmbeddings(dim=EMBED_DIM)
    for module in (query, ai_tasks):
        monkeypatch.setattr(module, "get_embedding_model", lambda settings: embedder)
    monkeypatch.setattr(ai_tasks, "ModelCache", lambda: ModelCache(db_engine))
    monkeypatch.setattr(ai_tasks, "_redis", lambda: redis_client)

    class Worker:
        up, jobs = True, []

        def publish(self, request_id, text, timeout_s):
            self.jobs.append(text)
            if self.up:
                ai_tasks.embed_query.run(request_id, text)

        def vector(self, question, **kw):
            return query.query_vector(question, cache=ModelCache(db_engine), redis_client=redis_client,
                                      publish=self.publish, **kw)
    w = Worker()
    w.embedder = embedder
    return w


def test_a_new_question_is_embedded_by_a_job(worker):
    vector = worker.vector("  how much   tahini? ")
    assert vector == pytest.approx(worker.embedder.vector("how much tahini?"))
    assert worker.jobs == ["how much tahini?"]                           # spaces normalized


def test_a_question_asked_before_comes_from_the_cache_without_a_job(worker):
    first = worker.vector("vegan breakfast")
    worker.up = False                                                    # even with no ai-worker running
    assert worker.vector("vegan  breakfast") == pytest.approx(first)
    assert worker.jobs == ["vegan breakfast"]


def test_no_worker_means_a_clear_error_after_the_timeout(worker):
    from scraper.rag.query import QueryEmbeddingError
    worker.up = False
    with pytest.raises(QueryEmbeddingError, match="within 1 s"):
        worker.vector("anything new", timeout_s=1)


def test_a_model_error_is_reported_at_once(worker, monkeypatch):
    from scraper.ai import ModelError
    from scraper.rag.query import QueryEmbeddingError

    def down(texts, kind="document"):
        raise ModelError("connection refused", retryable=True)
    monkeypatch.setattr(worker.embedder, "embed", down)
    with pytest.raises(QueryEmbeddingError, match="connection refused"):
        worker.vector("anything new")
