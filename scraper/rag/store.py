"""Chunks in PostgreSQL: build them for a document version, list what still needs chunking, statistics.

Only the current version of active pages of the indexed sites (RAG_SITES) is chunked; the test sites
(sim, faults) are left out. Chunking a version twice changes nothing (both schemes are skipped when
already there, and UNIQUE(document_id, scheme, position) protects against two workers at once).
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from ..db.models import ChunkRow, Document, Page
from ..db.session import get_engine, session_scope
from ..settings import get_settings
from .chunking import SCHEMES, chunk_document


@dataclass
class ChunkStats:
    site_id: str
    scheme: str
    documents: int
    chunks: int
    avg_tokens: float
    max_tokens: int


def indexed_sites() -> list[str]:
    return [s.strip() for s in get_settings().rag_sites.split(",") if s.strip()]


class ChunkStore:
    def __init__(self, engine: Engine | None = None):
        self.engine = engine or get_engine()

    def chunk(self, document_id: int) -> dict[str, int]:
        """Chunk one document version with every scheme. Returns the number of new chunks per scheme."""
        created: dict[str, int] = {}
        with session_scope(self.engine) as s:
            doc = s.get(Document, document_id)
            if doc is None:
                return created
            done = set(s.scalars(select(ChunkRow.scheme).distinct()
                                 .where(ChunkRow.document_id == document_id)))
            for scheme in SCHEMES:
                if scheme in done:
                    continue
                chunks = chunk_document(doc.title, doc.blocks, doc.fields, scheme)
                if chunks:
                    s.execute(insert(ChunkRow).values([
                        {"document_id": doc.id, "page_id": doc.page_id, "site_id": doc.site_id,
                         "url": doc.url, "version": doc.version, "scheme": scheme, "position": c.position,
                         "heading_path": c.heading_path, "text": c.text, "n_tokens": c.n_tokens,
                         "source_url": c.source_url, "content_hash": c.content_hash}
                        for c in chunks]).on_conflict_do_nothing(constraint="uq_chunk"))
                created[scheme] = len(chunks)
        return created

    def to_chunk(self, sites: list[str] | None = None) -> list[int]:
        """Current versions of active pages of the indexed sites that miss at least one scheme."""
        done = (select(ChunkRow.document_id).group_by(ChunkRow.document_id)
                .having(func.count(func.distinct(ChunkRow.scheme)) >= len(SCHEMES)))
        query = (select(Page.current_document_id).where(
                     Page.status == "active", Page.current_document_id.is_not(None),
                     Page.site_id.in_(sites or indexed_sites()),
                     Page.current_document_id.not_in(done))
                 .order_by(Page.current_document_id))
        with session_scope(self.engine) as s:
            return list(s.scalars(query))

    def for_document(self, document_id: int, scheme: str) -> list[ChunkRow]:
        with session_scope(self.engine) as s:
            return list(s.scalars(select(ChunkRow).where(ChunkRow.document_id == document_id,
                                                         ChunkRow.scheme == scheme)
                                  .order_by(ChunkRow.position)))

    def stats(self) -> list[ChunkStats]:
        """Chunks of the current versions only (what search will use), per site and scheme."""
        c = ChunkRow
        query = (select(c.site_id, c.scheme, func.count(func.distinct(c.document_id)), func.count(),
                        func.avg(c.n_tokens), func.max(c.n_tokens))
                 .join(Page, Page.current_document_id == c.document_id)
                 .where(Page.status == "active")
                 .group_by(c.site_id, c.scheme).order_by(c.site_id, c.scheme))
        with session_scope(self.engine) as s:
            return [ChunkStats(site, scheme, docs, n, round(float(avg), 1), mx)
                    for site, scheme, docs, n, avg, mx in s.execute(query)]
