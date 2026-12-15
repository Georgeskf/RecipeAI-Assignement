"""Which models to use, from the settings: LLM_PROVIDER (ollama | fake), LLM_MODEL, EMBED_MODEL, EMBED_DIM,
RERANK_MODEL (empty: no re-ranking)."""

from __future__ import annotations

from functools import lru_cache

from ..settings import Settings, get_settings
from .base import ChatModel, EmbeddingModel, Reranker
from .fake import FakeChat, FakeEmbeddings, FakeReranker
from .ollama import OllamaChat, OllamaClient, OllamaEmbeddings


@lru_cache
def ollama_client(base_url: str, timeout_s: float) -> OllamaClient:
    return OllamaClient(base_url, timeout_s)


def get_chat_model(settings: Settings | None = None) -> ChatModel:
    s = settings or get_settings()
    if s.llm_provider == "fake":
        return FakeChat()
    if s.llm_provider == "ollama":
        return OllamaChat(ollama_client(s.ollama_url, s.llm_timeout_s), s.llm_model, num_ctx=s.llm_num_ctx)
    raise ValueError(f"unknown LLM_PROVIDER {s.llm_provider!r} (expected ollama or fake)")


def get_embedding_model(settings: Settings | None = None) -> EmbeddingModel:
    s = settings or get_settings()
    if s.llm_provider == "fake":
        return FakeEmbeddings(dim=s.embed_dim)
    if s.llm_provider == "ollama":
        return OllamaEmbeddings(ollama_client(s.ollama_url, s.llm_timeout_s), s.embed_model, s.embed_dim)
    raise ValueError(f"unknown LLM_PROVIDER {s.llm_provider!r} (expected ollama or fake)")


@lru_cache
def _cross_encoder(name: str, cache_dir: str | None):
    from .rerank import CrossEncoderReranker
    return CrossEncoderReranker(name, cache_dir)


def get_reranker(settings: Settings | None = None) -> Reranker | None:
    """One re-ranker per process (the model is loaded on first use); None when RERANK_MODEL is empty."""
    s = settings or get_settings()
    if not s.rerank_model:
        return None
    if s.llm_provider == "fake":
        return FakeReranker()
    return _cross_encoder(s.rerank_model, s.rerank_cache_dir or None)
