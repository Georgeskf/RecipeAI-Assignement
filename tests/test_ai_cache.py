"""The model cache (real PostgreSQL) and the ai-worker smoke-test job, with the offline fake models."""

import pytest

from scraper.ai.cache import ModelCache
from scraper.ai.fake import FakeChat, FakeEmbeddings
from scraper.settings import Settings
from scraper.worker import ai_tasks

pytestmark = pytest.mark.integration


def test_same_prompt_calls_the_model_once(db_engine):
    cache, chat = ModelCache(db_engine), FakeChat('{"dish": "hummus"}')
    first = cache.generate(chat, "Which dish?", prompt_version="p@1", json=True)
    second = cache.generate(chat, "Which dish?", prompt_version="p@1", json=True)
    assert len(chat.calls) == 1
    assert not first.cached and second.cached and second.json() == {"dish": "hummus"}
    assert second.input_tokens == first.input_tokens


def test_new_prompt_version_or_new_input_is_a_miss(db_engine):
    cache, chat = ModelCache(db_engine), FakeChat()
    cache.generate(chat, "Which dish?", prompt_version="p@1")
    cache.generate(chat, "Which dish?", prompt_version="p@2")         # the prompt template was edited
    cache.generate(chat, "Which drink?", prompt_version="p@2")
    cache.generate(chat, "Which drink?", prompt_version="p@2", system="Be brief.")
    assert len(chat.calls) == 4


def test_only_new_texts_are_embedded(db_engine):
    cache, model = ModelCache(db_engine), FakeEmbeddings(dim=16)
    first = cache.embed(model, ["chickpeas", "tahini"])
    again = cache.embed(model, ["tahini", "lemon", "chickpeas", "lemon"])
    assert model.calls == [["chickpeas", "tahini"], ["lemon"]]     # one request each, only unseen texts
    assert again[0] == pytest.approx(first[1]) and again[2] == pytest.approx(first[0])
    assert again[1] == pytest.approx(again[3]) and len(again[1]) == 16


def test_documents_and_questions_are_cached_separately(db_engine):
    cache, model = ModelCache(db_engine), FakeEmbeddings()
    cache.embed(model, ["hummus"], kind="document")
    cache.embed(model, ["hummus"], kind="query")
    assert len(model.calls) == 2


def test_usage_and_cost(db_engine):
    cache = ModelCache(db_engine)
    cache.generate(FakeChat("one two three"), "a b c d", prompt_version="p@1")    # 4 tokens in, 3 out
    cache.generate(FakeChat("one two three"), "a b c d", prompt_version="p@1")    # cache hit: not counted
    cache.embed(FakeEmbeddings(), ["x y", "z"])
    priced = Settings(llm_price_in_per_mtok=1_000_000, llm_price_out_per_mtok=2_000_000, embed_price_per_mtok=0)
    rows = {u.kind: u for u in cache.usage(priced)}
    assert (rows["chat"].calls, rows["chat"].input_tokens, rows["chat"].output_tokens) == (1, 4, 3)
    assert rows["chat"].cost_usd == 4 * 1 + 3 * 2
    assert rows["embed"].calls == 2 and rows["embed"].cost_usd == 0


def test_ai_check_job_runs_the_whole_chain(db_engine, monkeypatch):
    fake = Settings(llm_provider="fake", embed_dim=8)
    monkeypatch.setattr(ai_tasks, "get_settings", lambda: fake)
    first = ai_tasks.run_check(ModelCache(db_engine))
    second = ai_tasks.run_check(ModelCache(db_engine))
    assert first["dim"] == 8 and first["answer"] == {"ok": True} and not first["cached"]
    assert second["cached"]
