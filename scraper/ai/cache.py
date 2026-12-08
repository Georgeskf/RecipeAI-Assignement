"""Cache of model calls in PostgreSQL (table model_cache), keyed by a hash of the input.

    key = sha256("chat" | model | prompt version | json? | system | prompt)
    key = sha256("embed" | model | kind | text)

Unchanged content gives the same key, so it is never embedded or sent to the LLM twice: a re-crawl that
finds the same text, a job that runs twice, or two pages with the same paragraph all reuse the first result.
Every row is one call that was really made, with its tokens and time: summing them gives the cost of
indexing (usage()).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from ..db.models import ModelCacheEntry
from ..db.session import get_engine, session_scope
from ..settings import Settings, get_settings
from .base import ChatModel, Completion, EmbeddingModel, EmbedKind


def _key(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


@dataclass
class UsageRow:
    kind: str
    model: str
    calls: int
    input_tokens: int
    output_tokens: int
    seconds: float
    cost_usd: float


class ModelCache:
    def __init__(self, engine: Engine | None = None):
        self.engine = engine or get_engine()
        self.embed_hits = 0          # texts answered from the cache by this instance
        self.embed_misses = 0        # texts sent to the model

    # ------------------------------------------------------------------ LLM answers

    def generate(self, model: ChatModel, prompt: str, *, prompt_version: str, system: str | None = None,
                 json: bool = False) -> Completion:
        key = _key("chat", model.name, prompt_version, str(json), system or "", prompt)
        with session_scope(self.engine) as s:
            hit = s.get(ModelCacheEntry, key)
            if hit is not None:
                return Completion(text=hit.text or "", model=hit.model, input_tokens=hit.input_tokens,
                                  output_tokens=hit.output_tokens, seconds=hit.seconds, cached=True)
        answer = model.generate(prompt, system=system, json=json)
        self._save(key=key, kind="chat", model=model.name, prompt_version=prompt_version, text=answer.text,
                   input_tokens=answer.input_tokens, output_tokens=answer.output_tokens,
                   seconds=answer.seconds)
        return answer

    # ------------------------------------------------------------------ embeddings

    def embed(self, model: EmbeddingModel, texts: list[str], *,
              kind: EmbedKind = "document") -> list[list[float]]:
        """Vectors for `texts`, in order. Only the texts never embedded before are sent to the model,
        all in one request."""
        keys = [_key("embed", model.name, kind, t) for t in texts]
        with session_scope(self.engine) as s:
            found = dict(s.execute(select(ModelCacheEntry.key, ModelCacheEntry.vector)
                                   .where(ModelCacheEntry.key.in_(set(keys)))).all())
        missing = list(dict.fromkeys(k for k in keys if k not in found))      # once each, in order
        self.embed_hits += len(keys) - len(missing)
        self.embed_misses += len(missing)
        if missing:
            text_of = dict(zip(keys, texts, strict=True))
            result = model.embed([text_of[k] for k in missing], kind=kind)
            share = 1 / len(missing)          # the request's tokens and time, split over its texts
            for k, vector in zip(missing, result.vectors, strict=True):
                found[k] = vector
                self._save(key=k, kind="embed", model=model.name, vector=vector,
                           input_tokens=round(result.tokens * share), seconds=result.seconds * share)
        return [list(found[k]) for k in keys]

    def cached_vector(self, model_name: str, text: str, *, kind: EmbedKind = "query") -> list[float] | None:
        """The stored vector of a text, or None. Only reads the database: never calls a model."""
        with session_scope(self.engine) as s:
            hit = s.get(ModelCacheEntry, _key("embed", model_name, kind, text))
            return list(hit.vector) if hit is not None and hit.vector is not None else None

    # ------------------------------------------------------------------ cost report

    def usage(self, settings: Settings | None = None) -> list[UsageRow]:
        s = settings or get_settings()
        e = ModelCacheEntry
        with session_scope(self.engine) as session:
            rows = session.execute(
                select(e.kind, e.model, func.count(), func.coalesce(func.sum(e.input_tokens), 0),
                       func.coalesce(func.sum(e.output_tokens), 0), func.coalesce(func.sum(e.seconds), 0.0))
                .group_by(e.kind, e.model).order_by(e.kind, e.model)).all()
        out = []
        for kind, model, calls, tin, tout, secs in rows:
            price_in = s.llm_price_in_per_mtok if kind == "chat" else s.embed_price_per_mtok
            price_out = s.llm_price_out_per_mtok if kind == "chat" else 0.0
            cost = tin / 1e6 * price_in + tout / 1e6 * price_out
            out.append(UsageRow(kind, model, calls, int(tin), int(tout), float(secs), round(cost, 4)))
        return out

    # ------------------------------------------------------------------

    def _save(self, **values) -> None:
        # ON CONFLICT DO NOTHING: two workers computing the same thing at once store it once.
        with session_scope(self.engine) as s:
            s.execute(insert(ModelCacheEntry).values(**values).on_conflict_do_nothing(index_elements=["key"]))
