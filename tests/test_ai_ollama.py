"""The Ollama client, against a fake Ollama server (httpx MockTransport): no network, no real model."""

import json

import httpx
import pytest

from scraper.ai import ModelError
from scraper.ai.factory import get_chat_model, get_embedding_model
from scraper.ai.fake import FakeChat, FakeEmbeddings
from scraper.ai.ollama import OllamaChat, OllamaClient, OllamaEmbeddings
from scraper.ai.prompts import Prompt, load_prompt
from scraper.settings import Settings


def client(handler):
    return OllamaClient("http://ollama.test", transport=httpx.MockTransport(handler))


def test_chat_sends_json_mode_and_reads_tokens():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"message": {"role": "assistant", "content": '{"dish": "hummus"}'},
                                         "prompt_eval_count": 42, "eval_count": 7})

    chat = OllamaChat(client(handler), "qwen2.5:7b-instruct", num_ctx=4096)
    answer = chat.generate("Which dish?", system="Answer in JSON.", json=True)
    assert answer.json() == {"dish": "hummus"}
    assert (answer.input_tokens, answer.output_tokens, answer.model) == (42, 7, "qwen2.5:7b-instruct")
    assert seen["format"] == "json" and seen["stream"] is False
    assert seen["options"] == {"temperature": 0.0, "num_ctx": 4096}
    assert seen["messages"] == [{"role": "system", "content": "Answer in JSON."},
                                {"role": "user", "content": "Which dish?"}]


def test_plain_chat_has_no_format():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "Hello"}})

    assert OllamaChat(client(handler), "m").generate("hi").text == "Hello"
    assert "format" not in seen and len(seen["messages"]) == 1


def test_embeddings_in_one_batch():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]],
                                         "prompt_eval_count": 9})

    result = OllamaEmbeddings(client(handler), "bge-m3", dim=3).embed(["chickpeas", "tahini"])
    assert seen["input"] == ["chickpeas", "tahini"]                # bge-m3: no prefix
    assert result.vectors == [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]] and result.tokens == 9


def test_nomic_gets_its_task_prefixes():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["input"])
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0]]})

    model = OllamaEmbeddings(client(handler), "nomic-embed-text:latest", dim=2)
    model.embed(["hummus"])
    model.embed(["what is hummus?"], kind="query")
    assert seen == [["search_document: hummus"], ["search_query: what is hummus?"]]


def test_wrong_vector_size_is_refused():
    handler = lambda request: httpx.Response(200, json={"embeddings": [[1.0, 0.0]]})   # noqa: E731
    with pytest.raises(ModelError) as err:
        OllamaEmbeddings(client(handler), "bge-m3", dim=1024).embed(["x"])
    assert not err.value.retryable and "1024" in str(err.value)


@pytest.mark.parametrize(("status", "retryable"), [(500, True), (503, True), (429, True), (404, False), (400, False)])
def test_http_errors(status, retryable):
    handler = lambda request: httpx.Response(status, json={"error": "model 'x' not found"})   # noqa: E731
    with pytest.raises(ModelError) as err:
        OllamaChat(client(handler), "x").generate("hi")
    assert err.value.retryable is retryable and err.value.status == status


def test_ollama_not_running_is_retryable():
    def handler(request):
        raise httpx.ConnectError("connection refused")

    with pytest.raises(ModelError) as err:
        OllamaEmbeddings(client(handler), "bge-m3", dim=3).embed(["x"])
    assert err.value.retryable


def test_timeout_is_retryable():
    def handler(request):
        raise httpx.ReadTimeout("too slow")

    with pytest.raises(ModelError) as err:
        OllamaChat(client(handler), "m").generate("hi")
    assert err.value.retryable


def test_invalid_json_answer_is_a_model_error():
    handler = lambda request: httpx.Response(200, json={"message": {"content": "not json"}})   # noqa: E731
    with pytest.raises(ModelError) as err:
        OllamaChat(client(handler), "m").generate("hi", json=True).json()
    assert not err.value.retryable


def test_models_list():
    handler = lambda request: httpx.Response(200, json={"models": [{"name": "bge-m3:latest"}]})   # noqa: E731
    assert client(handler).models() == ["bge-m3:latest"]


def test_factory_follows_the_settings():
    ollama = Settings(llm_provider="ollama", llm_model="qwen2.5:7b-instruct", embed_model="bge-m3", embed_dim=1024)
    assert isinstance(get_chat_model(ollama), OllamaChat) and get_chat_model(ollama).name == "qwen2.5:7b-instruct"
    assert get_embedding_model(ollama).dim == 1024
    fake = Settings(llm_provider="fake", embed_dim=16)
    assert isinstance(get_chat_model(fake), FakeChat)
    assert isinstance(get_embedding_model(fake), FakeEmbeddings) and get_embedding_model(fake).dim == 16
    with pytest.raises(ValueError):
        get_chat_model(Settings(llm_provider="nope"))


def test_fake_embeddings_are_deterministic_unit_vectors():
    model = FakeEmbeddings(dim=64)
    a, b, a2 = model.embed(["hummus", "falafel", "hummus"]).vectors
    assert a == a2 and a != b
    assert abs(sum(v * v for v in a) - 1) < 1e-9


def test_prompt_version_changes_with_its_text():
    assert Prompt("p", "Say {x}").version != Prompt("p", "Say {x}!").version
    prompt = load_prompt("ai_check")
    assert prompt.version.startswith("ai_check@") and "hummus" in prompt.render(text="hummus")
