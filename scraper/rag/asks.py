"""Questions and their answers in PostgreSQL (table `asks`), and the work of the answer job (Phase 2, Task 5).

    API     AskStore.create()  -> row "queued", then the job recipeai.ai.answer(id) is queued
    worker  run_ask()          -> "running": hybrid search (re-ranked by the cross-encoder when the ask says
                                  so, Task 12), LLM answer with checked citations -> "done"
                                  (mode "graph", Task 10: facts of the knowledge graph + the best passages)
            on a model error   -> retried with backoff; after the last retry "failed" + dead-letter queue

A job that arrives twice for a question already answered does nothing, so redelivery is safe.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.engine import Engine

from ..ai import ChatModel, EmbeddingModel, Reranker
from ..ai.cache import ModelCache
from ..db.models import AskRow
from ..db.session import get_engine, session_scope
from .answer import Answer, answer_question
from .query import normalize
from .rerank import search_for_answer


def _now() -> datetime:
    return datetime.now(UTC)


class AskStore:
    def __init__(self, engine: Engine | None = None):
        self.engine = engine or get_engine()

    def create(self, question: str, *, mode: str = "rag", site: str | None = None, scheme: str = "sections",
               k: int = 6, rerank: bool = False, username: str | None = None) -> str:
        ask_id = uuid.uuid4().hex
        with session_scope(self.engine) as s:
            s.add(AskRow(id=ask_id, question=question.strip(), mode=mode, site_id=site, scheme=scheme, k=k,
                         rerank=rerank, status="queued", username=username, created_at=_now()))
        return ask_id

    def get(self, ask_id: str) -> AskRow | None:
        with session_scope(self.engine) as s:
            return s.get(AskRow, ask_id)

    def start(self, ask_id: str) -> AskRow | None:
        """Mark running and return the ask; None if unknown or already answered (duplicate delivery)."""
        with session_scope(self.engine) as s:
            ask = s.get(AskRow, ask_id, with_for_update=True)
            if ask is None or ask.status == "done":
                return None
            ask.status, ask.error = "running", None
            return ask

    def finish(self, ask_id: str, answer: Answer) -> None:
        data = answer.to_dict()
        with session_scope(self.engine) as s:
            ask = s.get(AskRow, ask_id)
            for key in ("answer", "refused", "citations", "sources", "dropped_citations", "model",
                        "prompt_version", "input_tokens", "output_tokens", "seconds", "cached"):
                setattr(ask, key, data[key])
            ask.status, ask.finished_at = "done", _now()

    def failed(self, ask_id: str, error: str) -> None:
        with session_scope(self.engine) as s:
            ask = s.get(AskRow, ask_id)
            if ask is not None:
                ask.status, ask.error, ask.finished_at = "failed", error[:2000], _now()


def run_ask(ask_id: str, *, store: AskStore, cache: ModelCache, chat: ChatModel, embedder: EmbeddingModel,
            reranker: Reranker | None = None, candidates: int = 30) -> Answer | None:
    """Answer one stored question. On the worker the question is embedded directly (through the cache):
    this already is the queued job, so it does not queue another one and wait for it. `reranker` is used
    only when the ask was stored with rerank=True."""
    ask = store.start(ask_id)
    if ask is None:
        return None
    reranker = reranker if ask.rerank else None
    if ask.mode == "graph":                       # GraphRAG (Task 10): graph facts + the best passages
        from ..graph.answer import ask_graph
        answer, _ = ask_graph(ask.question, engine=store.engine, cache=cache, chat=chat, embedder=embedder,
                              site=ask.site_id, scheme=ask.scheme, k=ask.k, reranker=reranker,
                              candidates=candidates)
        store.finish(ask_id, answer)
        return answer
    hits = search_for_answer(ask.question, k=ask.k, reranker=reranker, candidates=candidates,
                             scheme=ask.scheme, sites=[ask.site_id] if ask.site_id else None,
                             engine=store.engine, model=embedder.name,
                             vector_of=lambda q: cache.embed(embedder, [normalize(q)], kind="query")[0])
    answer = answer_question(ask.question, hits, chat=chat, cache=cache)
    store.finish(ask_id, answer)
    return answer
