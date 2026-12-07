"""Index one document version for vector search (Phase 2, Task 3): chunk it, then embed its chunks.

    1. chunk the version with every scheme (skipped when already done, scraper/rag/store.py)
    2. take the chunks that still have no vector (or a vector from another embedding model)
    3. embed them in batches through the model cache, and store each vector on its chunk

Every step can run twice without changing anything, so a redelivered or retried job is safe, and a retry
after a failure in the middle continues with the batches that are still missing. Through the cache, a text
that was embedded before (the same section in the next version of the page, or on another page) is never
sent to the model again: re-indexing a changed page only costs the parts that really changed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..ai import EmbeddingModel, ModelError
from ..ai.cache import ModelCache
from ..db.models import EMBED_DIM
from .store import ChunkStore

BATCH = 32          # texts per request to the embedding model


@dataclass
class IndexResult:
    document_id: int
    chunked: dict[str, int] = field(default_factory=dict)     # new chunks per scheme
    embedded: int = 0                                         # chunks that got a vector now
    sent_to_model: int = 0                                    # of those, texts the model really embedded
    from_cache: int = 0                                       # and texts whose vector was already cached


def index_document(document_id: int, *, store: ChunkStore, cache: ModelCache, embedder: EmbeddingModel,
                   batch: int = BATCH) -> IndexResult:
    result = IndexResult(document_id, chunked=store.chunk(document_id))
    todo = store.missing_vectors(document_id, embedder.name)
    hits, misses = cache.embed_hits, cache.embed_misses
    for start in range(0, len(todo), batch):
        part = todo[start:start + batch]
        vectors = cache.embed(embedder, [text for _, text in part], kind="document")
        if vectors and len(vectors[0]) != EMBED_DIM:
            raise ModelError(f"{embedder.name} gives {len(vectors[0])} numbers per vector, the chunks table "
                             f"stores {EMBED_DIM}", retryable=False)
        ids = [chunk_id for chunk_id, _ in part]
        store.save_vectors(embedder.name, list(zip(ids, vectors, strict=True)))
        result.embedded += len(part)
    result.sent_to_model, result.from_cache = cache.embed_misses - misses, cache.embed_hits - hits
    return result
