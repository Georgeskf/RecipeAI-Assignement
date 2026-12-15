"""Deterministic offline models for the tests and CI: no Ollama, same answer for the same input."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Callable

from .base import Completion, Embeddings, EmbedKind


class FakeChat:
    def __init__(self, answer: str | Callable[[str], str] = '{"ok": true}', name: str = "fake-chat"):
        self.answer, self.name = answer, name
        self.calls: list[str] = []

    def generate(self, prompt: str, *, system: str | None = None, json: bool = False,
                 temperature: float = 0.0) -> Completion:
        self.calls.append(prompt)
        text = self.answer(prompt) if callable(self.answer) else self.answer
        return Completion(text=text, model=self.name, input_tokens=len(prompt.split()),
                          output_tokens=len(text.split()))


class FakeEmbeddings:
    """A unit vector derived from the text's hash: equal texts get equal vectors, different texts differ."""

    def __init__(self, dim: int = 8, name: str = "fake-embed"):
        self.dim, self.name = dim, name
        self.calls: list[list[str]] = []

    def vector(self, text: str) -> list[float]:
        digest = hashlib.sha256(text.encode()).digest() * (self.dim // 32 + 1)
        values = [b - 127.5 for b in digest[:self.dim]]
        norm = math.sqrt(sum(v * v for v in values)) or 1.0
        return [v / norm for v in values]

    def embed(self, texts: list[str], *, kind: EmbedKind = "document") -> Embeddings:
        self.calls.append(list(texts))
        return Embeddings(vectors=[self.vector(t) for t in texts], model=self.name,
                          tokens=sum(len(t.split()) for t in texts))


class FakeReranker:
    """Scores a passage by the question words it contains (lower-cased words of 3+ letters)."""

    def __init__(self, name: str = "fake-rerank"):
        self.name = name
        self.calls: list[tuple[str, list[str]]] = []

    def scores(self, query: str, passages: list[str]) -> list[float]:
        self.calls.append((query, list(passages)))
        words = {w for w in re.findall(r"[a-z]+", query.lower()) if len(w) >= 3}
        return [float(sum(w in p.lower() for w in words)) for p in passages]
