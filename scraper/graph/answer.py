"""GraphRAG answers (Phase 2, Task 10): an answer from the facts of the graph, with citations.

    1. retrieve (scraper/graph/retrieve.py): the facts around the recipes the question names, up to two
       edges away, each with the page sentence it was extracted from
    2. add the PASSAGES best chunks of hybrid search: a question the graph cannot answer (a cooking time,
       a storage tip) can still be answered from the text, and an answer can combine both
    3. prompt (scraper/ai/prompts/graph_answer.txt): facts and passages as numbered sources; the same rules
       as the RAG answers (only the sources, [n] after every fact, "refused" when they do not answer)
    4. the same citation check as the RAG answers (scraper/rag/answer.py, checked_answer). A cited fact
       points to the chunk the fact was extracted from: page URL, version, heading path, and its quote.

No fact and no passage: refusal, without a model call.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from sqlalchemy.engine import Engine

from ..ai import ChatModel, EmbeddingModel, Reranker
from ..ai.cache import ModelCache
from ..ai.prompts import load_prompt
from ..rag.answer import REFUSAL, Answer, Citation, _excerpt, _source_row, checked_answer
from ..rag.hybrid import HybridHit
from ..rag.query import normalize
from ..rag.rerank import search_for_answer
from .retrieve import Fact, Retrieved, retrieve

PASSAGES = 3


def _one_line(text: str) -> str:
    return " ".join(text.split())


def format_sources(facts: Sequence[Fact], passages: Sequence[HybridHit]) -> str:
    lines = [f'[{n}] {f.text}. The page says: "{_one_line(f.quote)}" ({f.url})'
             for n, f in enumerate(facts, 1)]
    blocks = [f"[{n}] Passage: {' > '.join(h.heading_path)} ({h.url})\n{h.text.strip()}"
              for n, h in enumerate(passages, len(facts) + 1)]
    return "\n".join(lines) + ("\n\n" if lines and blocks else "") + "\n\n".join(blocks)


def _fact_row(n: int, f: Fact) -> dict:
    return {"n": n, "kind": "fact", "text": f.text, "quote": f.quote, "chunk_id": f.chunk_id,
            "document_id": f.document_id, "url": f.url, "version": f.version, "heading_path": f.heading_path,
            "hops": f.hops,
            "score": round(f.score, 3), "edge_id": f.edge_id, "node_id": f.node_id}


def graph_answer(question: str, retrieved: Retrieved, passages: Sequence[HybridHit], *, chat: ChatModel,
                 cache: ModelCache) -> Answer:
    facts = retrieved.facts
    sources = [_fact_row(n, f) for n, f in enumerate(facts, 1)] + \
              [{**_source_row(n, h), "kind": "passage"} for n, h in enumerate(passages, len(facts) + 1)]
    if not facts and not passages:
        return Answer(REFUSAL, refused=True, sources=sources)

    prompt = load_prompt("graph_answer")
    reply = cache.generate(chat, prompt.render(sources=format_sources(facts, passages),
                                               question=question.strip()),
                           prompt_version=prompt.version, json=True)

    def cite(n: int) -> Citation:
        if n <= len(facts):
            f = facts[n - 1]
            return Citation(n, f.chunk_id, f.document_id, f.url, f.version, f.heading_path, f.source_url,
                            _excerpt(f'{f.text}. The page says: "{_one_line(f.quote)}"'))
        h = passages[n - 1 - len(facts)]
        return Citation(n, h.chunk_id, h.document_id, h.url, h.version, h.heading_path, h.source_url,
                        _excerpt(h.text))
    return checked_answer(reply, prompt.version, sources, len(facts) + len(passages), cite)


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    norm = math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0.0


def ask_graph(question: str, *, engine: Engine, cache: ModelCache, chat: ChatModel, embedder: EmbeddingModel,
              site: str | None = None, scheme: str = "sections", k: int = 6, reranker: Reranker | None = None,
              candidates: int = 30) -> tuple[Answer, Retrieved]:
    """The whole GraphRAG answer for one question: hybrid search, re-ranked when a re-ranker is given (to
    choose between recipes of one name, and for the passages), the graph facts ranked with the question's
    vector, the cited answer."""
    vector = cache.embed(embedder, [normalize(question)], kind="query")[0]
    hits = search_for_answer(question, k=k, reranker=reranker, candidates=candidates, scheme=scheme,
                             sites=[site] if site else None, engine=engine, model=embedder.name,
                             vector_of=lambda q: vector)
    found = retrieve(question, engine=engine, hit_documents=[h.document_id for h in hits],
                     similarity=lambda sentences: [_cosine(vector, v) for v in
                                                   cache.embed(embedder, sentences, kind="document")])
    return graph_answer(question, found, hits[:PASSAGES], chat=chat, cache=cache), found
