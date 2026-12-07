"""Which models to use, from the settings: LLM_PROVIDER (ollama | fake), LLM_MODEL, EMBED_MODEL, EMBED_DIM."""

from __future__ import annotations

from functools import lru_cache

from ..settings import Settings, get_settings
from .base import ChatModel, EmbeddingModel
from .fake import FakeChat, FakeEmbeddings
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
