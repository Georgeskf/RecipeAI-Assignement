"""The model interface: the only way the rest of the code talks to an LLM or an embedding model."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal, Protocol

EmbedKind = Literal["document", "query"]     # some models embed questions and passages differently


class ModelError(Exception):
    """A model call failed. `retryable` (timeout, connection error, 5xx, 429) works like Phase 1's
    FetchError: the job is retried with backoff, and goes to the dead-letter queue after max retries."""

    def __init__(self, message: str, *, retryable: bool, status: int | None = None):
        super().__init__(message)
        self.retryable, self.status = retryable, status


@dataclass
class Completion:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    cached: bool = False

    def json(self) -> dict | list:
        """The answer parsed as JSON; a ModelError (not retryable) if it is not valid JSON."""
        try:
            return json.loads(self.text)
        except json.JSONDecodeError as exc:
            raise ModelError(f"model answer is not valid JSON: {exc}", retryable=False) from None


@dataclass
class Embeddings:
    vectors: list[list[float]]
    model: str
    tokens: int = 0
    seconds: float = 0.0


class ChatModel(Protocol):
    name: str

    def generate(self, prompt: str, *, system: str | None = None, json: bool = False,
                 temperature: float = 0.0) -> Completion:
        """One answer to `prompt`. json=True asks the model for a JSON object only."""
        ...


class EmbeddingModel(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str], *, kind: EmbedKind = "document") -> Embeddings:
        """One vector of length `dim` per text, in the same order."""
        ...


class Reranker(Protocol):
    """A cross-encoder: reads the question and a passage together and scores how well the passage answers
    it (higher is better). Slower than comparing two vectors, so it only re-orders a short list."""
    name: str

    def scores(self, query: str, passages: list[str]) -> list[float]:
        """One score per passage, in the same order."""
        ...
