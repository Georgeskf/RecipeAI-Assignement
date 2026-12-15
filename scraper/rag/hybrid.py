"""Hybrid search (Phase 2, Task 4): keyword search and vector search, fused with Reciprocal Rank Fusion.

The two searches are good at different things:

    keyword (scraper/rag/keyword.py)   exact words, names, numbers: "tahini", "bulgur", "350 F"
    vector  (scraper/rag/vector.py)    meaning, other words: "sesame paste dip" finds hummus

Each one returns its best CANDIDATES chunks. Their scores are not comparable (a text rank against a cosine
similarity), so RRF uses only the *positions*: every chunk gets

    score = sum over the lists it is in of 1 / (RRF_K + rank)          (rank 1 = best)

A chunk near the top of both lists beats a chunk at the top of only one. RRF_K = 60 is the value of the
original paper (Cormack et al., 2009): it keeps the first few ranks from dominating. Both ranks are kept on
every result so the order can be explained.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.engine import Engine

from ..ai import get_embedding_model
from ..settings import get_settings
from .keyword import keyword_search
from .query import query_vector
from .vector import Hit, vector_search

Mode = Literal["hybrid", "keyword", "vector"]
MODES: tuple[Mode, ...] = ("hybrid", "keyword", "vector")
RRF_K = 60
CANDIDATES = 50          # taken from each list before fusing


@dataclass
class HybridHit:
    chunk_id: int
    document_id: int
    site_id: str
    url: str
    version: int
    scheme: str
    heading_path: list[str]
    text: str
    source_url: str | None
    score: float                         # RRF score
    keyword_rank: int | None = None      # position in the keyword list (None: not in it)
    keyword_score: float | None = None   # ts_rank_cd
    vector_rank: int | None = None
    vector_score: float | None = None    # cosine similarity
    rerank_score: float | None = None    # cross-encoder score, when re-ranked (Task 12)


def rrf(keyword: list[Hit], vector: list[Hit], k: int = RRF_K) -> list[HybridHit]:
    fused: dict[int, HybridHit] = {}
    for name, hits in (("keyword", keyword), ("vector", vector)):
        for rank, h in enumerate(hits, 1):
            out = fused.get(h.chunk_id)
            if out is None:
                out = fused[h.chunk_id] = HybridHit(h.chunk_id, h.document_id, h.site_id, h.url, h.version,
                                                    h.scheme, h.heading_path, h.text, h.source_url, 0.0)
            out.score += 1 / (k + rank)
            setattr(out, f"{name}_rank", rank)
            setattr(out, f"{name}_score", h.score)
    for out in fused.values():
        out.score = round(out.score, 6)
    def order(h: HybridHit):   # ties (same score): the better single rank first, then the lower id (stable)
        return -h.score, min(h.keyword_rank or CANDIDATES + 1, h.vector_rank or CANDIDATES + 1), h.chunk_id
    return sorted(fused.values(), key=order)


def hybrid_search(q: str, *, mode: Mode = "hybrid", scheme: str = "sections", sites: list[str] | None = None,
                  k: int = 10, engine: Engine | None = None,
                  vector_of: Callable[[str], list[float]] = query_vector,
                  model: str | None = None) -> list[HybridHit]:
    """`mode` keyword or vector uses one list only (for comparisons); the result has the same shape."""
    keyword = (keyword_search(q, scheme=scheme, sites=sites, k=CANDIDATES, engine=engine)
               if mode != "vector" else [])
    vector = []
    if mode != "keyword":
        model = model or get_embedding_model(get_settings()).name
        vector = vector_search(vector_of(q), model=model, scheme=scheme, sites=sites, k=CANDIDATES,
                               engine=engine)
    return rrf(keyword, vector)[:k]
