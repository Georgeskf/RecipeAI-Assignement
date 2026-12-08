"""Chunks in PostgreSQL: build them for a document version, store their vectors, list what still needs
chunking or embedding, statistics.

Only the current version of active pages of the indexed sites (RAG_SITES) is chunked; the test sites
(sim, faults) are left out. Chunking a version twice changes nothing (both schemes are skipped when
already there, and UNIQUE(document_id, scheme, position) protects against two workers at once).
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from ..db.models import ChunkRow, Document, Page
from ..db.session import get_engine, session_scope
from ..settings import get_settings
from .chunking import SCHEMES, chunk_document, embedding_text


@dataclass
class ChunkStats:
    site_id: str
    scheme: str
    documents: int
    chunks: int
    avg_tokens: float
    max_tokens: int
    embedded: int = 0           # chunks that have a vector


def _needs_vector(model: str):
    """No vector yet, or one made by another embedding model (after a model change: re-embed)."""
    return or_(ChunkRow.embedding.is_(None), ChunkRow.embed_model != model)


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
        with session_scope(self.engine) as s:
            return list(s.scalars(self._to_chunk_query(sites).order_by(Page.current_document_id)))

    @staticmethod
    def _to_chunk_query(sites: list[str] | None):
        done = (select(ChunkRow.document_id).group_by(ChunkRow.document_id)
                .having(func.count(func.distinct(ChunkRow.scheme)) >= len(SCHEMES)))
        return select(Page.current_document_id).where(
            Page.status == "active", Page.current_document_id.is_not(None),
            Page.site_id.in_(sites or indexed_sites()), Page.current_document_id.not_in(done))

    def to_index(self, model: str, sites: list[str] | None = None) -> list[int]:
        """Current versions of active pages of the indexed sites that miss chunks or chunk vectors."""
        missing = select(ChunkRow.document_id).where(_needs_vector(model))
        query = (select(Page.current_document_id).where(
                     Page.status == "active", Page.current_document_id.is_not(None),
                     Page.site_id.in_(sites or indexed_sites()))
                 .where(Page.current_document_id.in_(missing)
                        | Page.current_document_id.in_(self._to_chunk_query(sites)))
                 .order_by(Page.current_document_id))
        with session_scope(self.engine) as s:
            return list(s.scalars(query))

    def missing_vectors(self, document_id: int, model: str) -> list[tuple[int, str]]:
        """(chunk id, text to embed) of the chunks of one version that still need a vector."""
        with session_scope(self.engine) as s:
            rows = s.execute(select(ChunkRow.id, ChunkRow.heading_path, ChunkRow.text)
                             .where(ChunkRow.document_id == document_id, _needs_vector(model))
                             .order_by(ChunkRow.scheme, ChunkRow.position))
            return [(i, embedding_text(path, text)) for i, path, text in rows]

    def save_vectors(self, model: str, vectors: list[tuple[int, list[float]]]) -> None:
        if vectors:
            with session_scope(self.engine) as s:
                s.execute(update(ChunkRow),         # one UPDATE per chunk, by primary key
                          [{"id": i, "embedding": v, "embed_model": model} for i, v in vectors])

    def for_document(self, document_id: int, scheme: str) -> list[ChunkRow]:
        with session_scope(self.engine) as s:
            return list(s.scalars(select(ChunkRow).where(ChunkRow.document_id == document_id,
                                                         ChunkRow.scheme == scheme)
                                  .order_by(ChunkRow.position)))

    def stats(self) -> list[ChunkStats]:
        """Chunks of the current versions only (what search will use), per site and scheme."""
        c = ChunkRow
        query = (select(c.site_id, c.scheme, func.count(func.distinct(c.document_id)), func.count(),
                        func.avg(c.n_tokens), func.max(c.n_tokens), func.count(c.embedding))
                 .join(Page, Page.current_document_id == c.document_id)
                 .where(Page.status == "active")
                 .group_by(c.site_id, c.scheme).order_by(c.site_id, c.scheme))
        with session_scope(self.engine) as s:
            return [ChunkStats(site, scheme, docs, n, round(float(avg), 1), mx, embedded)
                    for site, scheme, docs, n, avg, mx, embedded in s.execute(query)]
