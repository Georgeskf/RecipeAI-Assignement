"""The answer job (Phase 2, Task 5): stored questions answered on an ai-worker, retries, dead-letter queue."""

import json

import pytest

from scraper.ai import ModelError
from scraper.ai.cache import ModelCache
from scraper.ai.fake import FakeChat, FakeEmbeddings
from scraper.db.models import EMBED_DIM
from scraper.jobs import CrawlStore
from scraper.rag.asks import AskStore, run_ask
from scraper.rag.indexing import index_document
from scraper.rag.store import ChunkStore
from scraper.worker import ai_tasks
from tests.test_hybrid import FALAFEL, page
from tests.test_indexing import URL, new_version

pytestmark = pytest.mark.integration


def cited(prompt: str) -> str:
    """A model that answers from source [1] when it is about tahini, and refuses otherwise."""
    if "tahini" in prompt.split("Question:")[-1].lower():
        return json.dumps({"answer": "Blend the chickpeas with 175 g of tahini [1].", "refused": False})
    return json.dumps({"answer": "", "refused": True})


@pytest.fixture
def models(db_engine):
    embedder = FakeEmbeddings(dim=EMBED_DIM)
    for blocks, url in ((page("Hummus", "Blend chickpeas with 175 g of tahini."), URL),
                        (page("Falafel", "Fry the chickpea balls."), FALAFEL)):
        doc = new_version(db_engine, blocks, url=url)
        index_document(doc, store=ChunkStore(db_engine), cache=ModelCache(db_engine), embedder=embedder)
    return {"chat": FakeChat(cited), "embedder": embedder}


def run(db_engine, ask_id, models):
    return run_ask(ask_id, store=AskStore(db_engine), cache=ModelCache(db_engine), **models)


def test_a_stored_question_is_answered_and_saved(db_engine, models):
    store = AskStore(db_engine)
    ask_id = store.create("How much tahini goes in hummus?", k=3, username="viewer")
    assert store.get(ask_id).status == "queued"
    run(db_engine, ask_id, models)
    ask = store.get(ask_id)
    assert ask.status == "done" and not ask.refused and ask.finished_at is not None
    assert ask.answer.endswith("[1].") and ask.citations[0]["url"] == URL
    assert ask.citations[0]["heading_path"][0] == "Hummus" and len(ask.sources) >= 2
    assert ask.prompt_version.startswith("answer@") and ask.model == "fake-chat"


def test_an_unanswerable_question_is_refused(db_engine, models):
    store = AskStore(db_engine)
    ask_id = store.create("What wine goes with falafel?")
    run(db_engine, ask_id, models)
    ask = store.get(ask_id)
    assert ask.status == "done" and ask.refused and ask.citations == []


def test_the_site_filter_is_used(db_engine, models):
    store = AskStore(db_engine)
    ask_id = store.create("How much tahini?", site="eatfresh")         # no eatfresh pages here
    run(db_engine, ask_id, models)
    assert store.get(ask_id).refused and models["chat"].calls == []   # nothing retrieved: no LLM call


def test_an_answered_question_is_not_answered_twice(db_engine, models):
    store = AskStore(db_engine)
    ask_id = store.create("How much tahini goes in hummus?")
    run(db_engine, ask_id, models)
    assert run(db_engine, ask_id, models) is None                       # redelivered job
    assert run(db_engine, "no-such-ask", models) is None
    assert len(models["chat"].calls) == 1


# --------------------------------------------------------------------------- the Celery job


class RetryRequested(Exception):
    pass


@pytest.fixture
def job(db_engine, redis_client, models, monkeypatch):
    monkeypatch.setattr(ai_tasks, "AskStore", lambda: AskStore(db_engine))
    monkeypatch.setattr(ai_tasks, "ModelCache", lambda: ModelCache(db_engine))
    monkeypatch.setattr(ai_tasks, "CrawlStore", lambda: CrawlStore(db_engine))
    monkeypatch.setattr(ai_tasks, "get_embedding_model", lambda settings: models["embedder"])
    monkeypatch.setattr(ai_tasks, "get_chat_model", lambda settings: models["chat"])
    monkeypatch.setattr(ai_tasks, "_redis", lambda: redis_client)
    countdowns = []

    def fake_retry(countdown=None, exc=None, max_retries=None):
        countdowns.append(countdown)
        return RetryRequested()
    monkeypatch.setattr(ai_tasks.answer, "retry", fake_retry)

    def run_job(ask_id, retries=0):
        ai_tasks.answer.push_request(retries=retries)
        try:
            return ai_tasks.answer.run(ask_id)
        finally:
            ai_tasks.answer.pop_request()
    run_job.countdowns = countdowns
    return run_job


def test_the_job_answers_and_wakes_up_the_waiting_request(db_engine, redis_client, job):
    ask_id = AskStore(db_engine).create("How much tahini goes in hummus?")
    assert job(ask_id) == {"ask_id": ask_id, "refused": False, "citations": 1}
    assert redis_client.blpop([ai_tasks.ASK_DONE_KEY.format(ask_id)], timeout=1)[1] == b"done"


def test_model_errors_are_retried_then_dead_lettered_and_can_be_sent_back(db_engine, job, models, monkeypatch):
    from scraper import control

    def down(prompt, **kw):
        raise ModelError("Ollama is not running", retryable=True)
    monkeypatch.setattr(models["chat"], "generate", down)
    store = AskStore(db_engine)
    ask_id = store.create("How much tahini goes in hummus?")
    with pytest.raises(RetryRequested):
        job(ask_id)
    assert job.countdowns and store.get(ask_id).status == "running"
    assert job(ask_id, retries=ai_tasks.MAX_RETRIES)["dead_letter"] == "Ollama is not running"
    assert store.get(ask_id).status == "failed" and "not running" in store.get(ask_id).error
    letter, = CrawlStore(db_engine).dead_letters()
    assert (letter.job, letter.ask_id, letter.document_id) == ("answer", ask_id, None)
    assert letter.url.startswith("question: How much tahini") and letter.attempts == ai_tasks.MAX_RETRIES + 1

    queued = []
    monkeypatch.setattr(ai_tasks, "publish_answer_jobs", queued.extend)
    assert control.retry_dead_letter(letter.id, CrawlStore(db_engine))
    assert queued == [ask_id] and store.get(ask_id).status == "queued"


def test_a_graph_question_is_answered_from_the_passages_when_the_graph_is_empty(db_engine, models):
    store = AskStore(db_engine)
    ask_id = store.create("How much tahini goes in hummus?", mode="graph", k=3)
    run(db_engine, ask_id, models)
    ask = store.get(ask_id)
    assert ask.status == "done" and not ask.refused and ask.citations[0]["url"] == URL
    assert ask.prompt_version.startswith("graph_answer@")
    assert {s["kind"] for s in ask.sources} == {"passage"}
