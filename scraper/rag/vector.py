"""Vector search over the chunks (Phase 2, Task 3): the k chunks closest in meaning to a question.

Only chunks of the *current* version of *active* pages are searched (join on pages.current_document_id):
after a re-crawl the old version's chunks stay in the table as history but are never returned, and the
chunks of a removed page disappear from the results the same way. Task 4 combines this with keyword search.

Distance is cosine distance (pgvector `<=>`, HNSW index ix_chunks_embedding); the score shown is the
cosine similarity, 1 - distance (1 = same direction, 0 = unrelated).
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.engine import Engine

from ..db.models import ChunkRow, Page
from ..db.session import get_engine, session_scope

HNSW_EF_SEARCH = 100     # candidates the index looks at per query (pgvector default 40): better recall


@dataclass
class Hit:
    chunk_id: int
    document_id: int
    site_id: str
    url: str
    version: int
    scheme: str
    heading_path: list[str]
    text: str
    source_url: str | None
    score: float


def current_chunks(score, scheme: str, sites: list[str] | None):
    """SELECT of chunks + `score`, limited to the current version of active pages (shared by the vector and
    keyword searches)."""
    c = ChunkRow
    query = (select(c.id, c.document_id, c.site_id, c.url, c.version, c.scheme, c.heading_path, c.text,
                    c.source_url, score)
             .join(Page, Page.current_document_id == c.document_id)
             .where(Page.status == "active", c.scheme == scheme))
    return query.where(c.site_id.in_(sites)) if sites else query


def vector_search(query_vector: list[float], *, model: str, scheme: str = "sections",
                  sites: list[str] | None = None, k: int = 10, engine: Engine | None = None) -> list[Hit]:
    c = ChunkRow
    distance = c.embedding.cosine_distance(query_vector)
    query = (current_chunks(distance, scheme, sites)
             .where(c.embed_model == model, c.embedding.is_not(None))
             .order_by(distance).limit(k))
    with session_scope(engine or get_engine()) as s:
        # The filters above are applied after the index scan; iterative scans keep reading the index
        # until k rows pass them (pgvector >= 0.8), so a filter never leaves the result short.
        s.execute(text(f"SET LOCAL hnsw.ef_search = {HNSW_EF_SEARCH}"))
        s.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
        rows = s.execute(query).all()
    return [Hit(*row[:-1], score=round(1 - float(row[-1]), 4)) for row in rows]
