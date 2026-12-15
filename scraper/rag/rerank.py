"""Re-ranking (Phase 2, Task 12 bonus): the chunks for an answer, chosen in two steps.

    1. hybrid search (keyword + vector, RRF) gives its best RERANK_CANDIDATES chunks (30): cheap, but each
       list only compares the question with the chunk from afar (shared words, or two separate vectors);
    2. a cross-encoder reads the question and each chunk together and scores them; the best k (6) go to
       the LLM.

Used by both answer modes (RAG: the chunks; GraphRAG: the passages next to the graph facts, and the pages
that choose between recipes of one name). The RRF ranks stay on every hit, so a source shows both orders.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from sqlalchemy.engine import Engine

from ..ai import Reranker
from .hybrid import HybridHit, hybrid_search


def passage(hit: HybridHit) -> str:
    """What the cross-encoder reads: the heading path (the recipe's name) and the chunk."""
    return " > ".join(hit.heading_path) + "\n" + hit.text


def rerank(question: str, hits: list[HybridHit], reranker: Reranker, k: int) -> list[HybridHit]:
    scores = reranker.scores(question, [passage(h) for h in hits])
    ranked = sorted(zip(scores, range(len(hits)), hits, strict=True), key=lambda t: (-t[0], t[1]))
    return [replace(h, rerank_score=round(score, 4)) for score, _, h in ranked[:k]]


def search_for_answer(question: str, *, k: int, reranker: Reranker | None, candidates: int,
                      scheme: str = "sections", sites: list[str] | None = None, engine: Engine | None = None,
                      model: str | None = None, vector_of: Callable[[str], list[float]]) -> list[HybridHit]:
    """The k chunks an answer is built from: hybrid search, then the cross-encoder when there is one."""
    hits = hybrid_search(question, scheme=scheme, sites=sites, k=max(k, candidates) if reranker else k,
                         engine=engine, model=model, vector_of=vector_of)
    return rerank(question, hits, reranker, k) if reranker else hits
