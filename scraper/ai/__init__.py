"""Model calls for Phase 2 (RAG and GraphRAG), all behind one small interface.

    base.py     ChatModel / EmbeddingModel: what the rest of the code may call, and ModelError
    ollama.py   the implementation used here: local models served by Ollama
    fake.py     deterministic offline models for the tests and CI (no Ollama needed)
    factory.py  picks the implementation and the model names from the settings (LLM_PROVIDER, ...)
    cache.py    every call goes through a cache keyed by a hash of the input: unchanged content is
                never embedded or sent to the LLM twice; tokens and time are recorded for the cost report
    prompts.py  prompt templates, stored as files in scraper/ai/prompts/

Swapping the model is a settings change (LLM_MODEL, EMBED_MODEL); swapping the provider means adding one
class with the same two methods.
"""

from .base import ChatModel, Completion, EmbeddingModel, Embeddings, ModelError
from .factory import get_chat_model, get_embedding_model

__all__ = ["ChatModel", "Completion", "EmbeddingModel", "Embeddings", "ModelError",
           "get_chat_model", "get_embedding_model"]
