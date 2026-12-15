"""Re-ranking (Phase 2, Task 12 bonus): the cross-encoder re-orders hybrid search's candidates; a question
stored with rerank=True is answered from the re-ranked chunks. The cross-encoder is FakeReranker."""

import pytest

from scraper.ai.cache import ModelCache
from scraper.ai.factory import get_reranker
from scraper.ai.fake import FakeReranker
from scraper.rag.asks import AskStore, run_ask
from scraper.rag.rerank import passage, rerank
from scraper.settings import Settings
from tests.test_answer import hit
from tests.test_asks import models  # noqa: F401  (fixture)
from tests.test_hybrid import FALAFEL

WB = "https://en.wikibooks.org/wiki/Cookbook:"


def test_the_cross_encoder_reorders_and_keeps_the_best_k():
    hits = [hit(1, WB + "Falafel", ["Falafel"], "Fry the chickpea balls."),
            hit(2, WB + "Hummus", ["Hummus", "Ingredients"], "175 g tahini, chickpeas, lemon"),
            hit(3, WB + "Tahini", ["Tahini"], "Tahini is a paste of sesame seeds.")]
    reranker = FakeReranker()
    best = rerank("How much tahini goes in hummus?", hits, reranker, k=2)
    assert [h.chunk_id for h in best] == [2, 3]                    # hummus + tahini (2 words), tahini (1)
    assert best[0].rerank_score == 2.0 and best[0].keyword_rank == 2   # the RRF ranks are kept
    assert reranker.calls[0][1][1] == "Hummus > Ingredients\n175 g tahini, chickpeas, lemon"
    assert passage(hits[0]) == "Falafel\nFry the chickpea balls."


def test_ties_keep_the_hybrid_order():
    hits = [hit(n, WB + f"P{n}", [f"P{n}"], "nothing") for n in (1, 2, 3)]
    assert [h.chunk_id for h in rerank("tahini", hits, FakeReranker(), k=3)] == [1, 2, 3]


def test_no_model_name_means_no_reranking():
    assert get_reranker(Settings(rerank_model="")) is None
    assert isinstance(get_reranker(Settings(rerank_model="x", llm_provider="fake")), FakeReranker)


@pytest.mark.integration
def test_a_question_stored_with_rerank_is_answered_from_reranked_chunks(db_engine, models):  # noqa: F811
    store, reranker = AskStore(db_engine), FakeReranker()
    ask_id = store.create("How much tahini goes in hummus?", k=1, rerank=True)
    run_ask(ask_id, store=store, cache=ModelCache(db_engine), reranker=reranker, candidates=5, **models)
    ask = store.get(ask_id)
    assert ask.rerank and ask.status == "done" and len(ask.sources) == 1
    assert ask.sources[0]["rerank_score"] is not None and len(reranker.calls[0][1]) == 2   # both pages


@pytest.mark.integration
def test_a_question_stored_without_rerank_does_not_use_the_model(db_engine, models):  # noqa: F811
    store, reranker = AskStore(db_engine), FakeReranker()
    ask_id = store.create("How do I fry falafel?", k=2)                      # rerank=False
    run_ask(ask_id, store=store, cache=ModelCache(db_engine), reranker=reranker, **models)
    sources = store.get(ask_id).sources
    assert reranker.calls == [] and all(s["rerank_score"] is None for s in sources)
    assert FALAFEL in {s["url"] for s in sources}
