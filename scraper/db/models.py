"""Database tables (SQLAlchemy 2.0).

Running crawls on many workers (Task 3):

  crawls        one row per crawl (site, mode, status)
  crawl_urls    one row per URL of a crawl: pending -> running -> done / failed (+ attempts, errors).
                UNIQUE (crawl_id, url_hash): a URL can only be in a crawl once, whatever the number of
                workers or how often a job runs.
  dead_letters  URLs that failed after all retries, with the last error and the attempt count;
                admins can send them back to the queue. UNIQUE (crawl_id, url_hash) as well.

Data (Task 4):

  pages               one row per URL of a site: active/removed, latest validators and content hash,
                      current version. A page that disappears is marked removed, never deleted.
  fetches             every download: HTTP status, fetch time, duration, renderer, raw HTML (by hash).
                      UNIQUE (crawl_id, page_id): a job that runs twice records one fetch per crawl.
  raw_contents        raw HTML, stored once per distinct content (SHA-256): re-crawls of an unchanged
                      page do not store the same HTML again.
  documents           one row per *version* of a page: title, blocks (JSON), site fields, plain text.
                      UNIQUE (page_id, version); old versions are kept.
  document_tables     every table of a document version as rows and columns.
  links               links found on a page: source page, target URL, link text.
  rejected_documents  cleaned pages that failed the schema, with the reason.

API (Task 5):

  users               API accounts: username, password hash (scrypt), role admin | viewer.
  documents.search_vector
                      full-text index: a tsvector computed by PostgreSQL from the title (weight A) and
                      the text (weight B), with a GIN index, so /search never scans with LIKE '%term%'.

Phase 2, Task 1:

  model_cache         one row per model call actually made (LLM answer or embedding), keyed by a hash of
                      model + prompt version + input. The same input is never sent to a model twice, and
                      the tokens and seconds of every call are kept for the cost report.

Phase 2, Task 2:

  chunks              pieces of one document *version* for retrieval (scraper/rag/chunking.py), one set per
                      chunking scheme (sections | windows): position, heading path, text, token estimate,
                      source URL and the hash of the text the embedding model sees. Because a chunk belongs
                      to a version, search uses only the chunks of each page's current version: when a page
                      changes, the chunks of its old version stop being retrieved.

Phase 2, Task 3:

  dead_letters        also holds the model jobs that failed after all their retries: job = 'index' with the
                      document version, or job = 'answer' with the question (Task 5); no crawl (crawl jobs
                      keep job = 'crawl'). One entry per job and version / question (partial unique indexes).
  chunks.search_vector
                      full-text index of a chunk (Task 4): heading path (weight A) + text (weight B), GIN
                      index, computed by PostgreSQL. The keyword half of hybrid search.
  asks                one row per question asked (Task 5): the answer, whether it was refused, its citations,
                      the retrieved sources with their ranks, citations dropped because they pointed to no
                      retrieved source, model, prompt version, tokens and time. Answered by an ai-worker job;
                      the history feeds the UI and the evaluation.
  chunks.embedding    the chunk's vector (pgvector, EMBED_DIM dimensions) and the model that made it, with an
                      HNSW index for cosine distance. NULL until the ai-worker has embedded the chunk.

Phase 2, Task 7: the knowledge graph (rules in graph/ontology.md, checks in scraper/graph/ontology.py)

  kg_node             one row per node: type (Recipe, Ingredient, Region, ...), name, identity key (the page
                      URL of a Recipe, the normalized name otherwise; unique per type), properties.
  kg_alias            other names of a node (utazi / arokeke), unique per type, so a name finds one node.
  kg_edge             relationships (USES, MADE_FROM, ...): one row per (source, target, type), with
                      properties (quantity, unit); indexed on both ends for WITH RECURSIVE traversal.
  kg_evidence         where each node or edge was found: chunk, document version, URL, the quote, model and
                      prompt version. Deleting a chunk or a document version deletes its evidence.

Phase 2, Task 8: graph extraction (scraper/graph/extract.py, scraper/graph/store.py)

  kg_extraction       one row per chunk the LLM extracted from: prompt version, model, status (ok or
                      bad_json), how many nodes and edges were kept, what the validator dropped and why,
                      seconds and tokens. A chunk with a row for the current prompt is not sent again, so a
                      stopped run resumes where it was.

Phase 2, Task 9: entity resolution (scraper/graph/resolve.py)

  kg_node.embedding   the vector of the node's name (bge-m3), to find candidate names of the same thing.
  kg_merge            one row per node merged into another: the kept node, the merged name, how it was
                      decided (a rule, or the model on an embedding candidate), the score and the reason.
                      The merged name also becomes an alias of the kept node (kg_alias.source "resolved"),
                      so a later extraction of that name lands on the kept node.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    REAL,
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import text as sql
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# The full-text index of a document: title words weigh more (A) than body words (B). 'english' reduces
# words to their stem, so "chickpeas" finds "chickpea" and "baking" finds "bake".
SEARCH_VECTOR_SQL = ("setweight(to_tsvector('english', coalesce(title, '')), 'A') || "
                     "setweight(to_tsvector('english', coalesce(text, '')), 'B')")


# Size of the chunk vectors: bge-m3 gives 1024 numbers (EMBED_DIM in the settings must match). A model with
# another size needs a new column and a full re-index.
EMBED_DIM = 1024


# Chunks (Phase 2, Task 4): the heading path ("Hummus > Ingredients") weighs more than the text.
CHUNK_SEARCH_SQL = ("setweight(to_tsvector('english', heading_path::text), 'A') || "
                    "setweight(to_tsvector('english', text), 'B')")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Crawl(Base):
    __tablename__ = "crawls"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    site_id: Mapped[str] = mapped_column(String(64), index=True)
    mode: Mapped[str] = mapped_column(String(16), default="full")          # full | incremental
    status: Mapped[str] = mapped_column(String(16), default="running")     # running | finished | cancelled
    max_pages: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CrawlUrl(Base):
    __tablename__ = "crawl_urls"
    __table_args__ = (
        UniqueConstraint("crawl_id", "url_hash", name="uq_crawl_url"),
        Index("ix_crawl_urls_crawl_status", "crawl_id", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    crawl_id: Mapped[str] = mapped_column(ForeignKey("crawls.id", ondelete="CASCADE"))
    url_hash: Mapped[str] = mapped_column(String(40))
    url: Mapped[str] = mapped_column(Text)
    depth: Mapped[int] = mapped_column(Integer, default=0)
    # pending | running | retrying | done | failed
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    outcome: Mapped[str | None] = mapped_column(String(32))                # new|changed|unchanged|robots|...
    http_status: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    worker: Mapped[str | None] = mapped_column(String(128))                # container that ran it last
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class DeadLetter(Base):
    __tablename__ = "dead_letters"
    __table_args__ = (
        UniqueConstraint("crawl_id", "url_hash", name="uq_dead_letter"),
        Index("uq_dead_letter_job", "job", "document_id", unique=True,
              postgresql_where=sql("document_id IS NOT NULL")),
        Index("uq_dead_letter_ask", "job", "ask_id", unique=True, postgresql_where=sql("ask_id IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job: Mapped[str] = mapped_column(String(16), default="crawl", server_default="crawl")  # or index, answer
    crawl_id: Mapped[str | None] = mapped_column(ForeignKey("crawls.id", ondelete="CASCADE"))   # crawl jobs
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))  # index
    ask_id: Mapped[str | None] = mapped_column(ForeignKey("asks.id", ondelete="CASCADE"))  # answer
    site_id: Mapped[str] = mapped_column(String(64), index=True)
    url_hash: Mapped[str] = mapped_column(String(40))
    url: Mapped[str] = mapped_column(Text)
    depth: Mapped[int] = mapped_column(Integer, default=0)
    mode: Mapped[str] = mapped_column(String(16), default="full")
    last_error: Mapped[str] = mapped_column(Text)
    error_kind: Mapped[str | None] = mapped_column(String(32))             # timeout|connection|http|...
    http_status: Mapped[int | None] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="failed")      # failed | retried
    failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    retried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Page(Base):
    __tablename__ = "pages"
    __table_args__ = (UniqueConstraint("site_id", "url_hash", name="uq_page"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    site_id: Mapped[str] = mapped_column(String(64), index=True)
    url_hash: Mapped[str] = mapped_column(String(40))
    url: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="active")      # active | removed
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[int | None] = mapped_column(Integer)
    etag: Mapped[str | None] = mapped_column(Text)
    last_modified: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    current_version: Mapped[int] = mapped_column(Integer, default=0)
    current_document_id: Mapped[int | None] = mapped_column(BigInteger)


class RawContent(Base):
    __tablename__ = "raw_contents"

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    html: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Fetch(Base):
    __tablename__ = "fetches"
    __table_args__ = (UniqueConstraint("crawl_id", "page_id", name="uq_fetch_per_crawl"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    crawl_id: Mapped[str | None] = mapped_column(ForeignKey("crawls.id", ondelete="SET NULL"))
    status_code: Mapped[int] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer)
    renderer: Mapped[str] = mapped_column(String(16))
    final_url: Mapped[str | None] = mapped_column(Text)
    etag: Mapped[str | None] = mapped_column(Text)
    last_modified: Mapped[str | None] = mapped_column(Text)
    raw_sha256: Mapped[str | None] = mapped_column(ForeignKey("raw_contents.sha256"))
    outcome: Mapped[str | None] = mapped_column(String(32))


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("page_id", "version", name="uq_document_version"),
        Index("ix_documents_search", "search_vector", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    site_id: Mapped[str] = mapped_column(String(64), index=True)
    url: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text)
    blocks: Mapped[list] = mapped_column(JSONB)
    fields: Mapped[dict] = mapped_column(JSONB, default=dict)
    text: Mapped[str] = mapped_column(Text)                 # plain text of the blocks (for search)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    crawled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    crawl_id: Mapped[str | None] = mapped_column(ForeignKey("crawls.id", ondelete="SET NULL"))
    fetch_id: Mapped[int | None] = mapped_column(ForeignKey("fetches.id", ondelete="SET NULL"))
    # computed and kept up to date by PostgreSQL itself (GENERATED ALWAYS ... STORED)
    search_vector = mapped_column(TSVECTOR, Computed(SEARCH_VECTOR_SQL, persisted=True), deferred=True)


class DocumentTable(Base):
    __tablename__ = "document_tables"
    __table_args__ = (UniqueConstraint("document_id", "position", name="uq_document_table"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)          # n-th table of the document
    caption: Mapped[str | None] = mapped_column(Text)
    header: Mapped[list | None] = mapped_column(JSONB)
    rows: Mapped[list] = mapped_column(JSONB)
    n_rows: Mapped[int] = mapped_column(Integer)
    n_cols: Mapped[int] = mapped_column(Integer)


class Link(Base):
    __tablename__ = "links"
    __table_args__ = (UniqueConstraint("source_page_id", "target_url_hash", name="uq_link"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    target_url: Mapped[str] = mapped_column(Text)
    target_url_hash: Mapped[str] = mapped_column(String(40), index=True)
    text: Mapped[str] = mapped_column(Text, default="")
    internal: Mapped[bool] = mapped_column(Boolean)         # target on one of the site's domains
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(16))                        # admin | viewer
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RejectedDocument(Base):
    __tablename__ = "rejected_documents"
    __table_args__ = (UniqueConstraint("crawl_id", "url_hash", name="uq_rejected"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    crawl_id: Mapped[str | None] = mapped_column(ForeignKey("crawls.id", ondelete="SET NULL"))
    site_id: Mapped[str] = mapped_column(String(64), index=True)
    url_hash: Mapped[str] = mapped_column(String(40))
    url: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    rejected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ModelCacheEntry(Base):
    __tablename__ = "model_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)          # sha256 of the call's input
    kind: Mapped[str] = mapped_column(String(16), index=True)               # chat | embed
    model: Mapped[str] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(80))         # chat only, e.g. ai_check@3f2a...
    text: Mapped[str | None] = mapped_column(Text)                          # chat: the answer
    vector: Mapped[list[float] | None] = mapped_column(ARRAY(REAL))         # embed: the vector
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    seconds: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ChunkRow(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "scheme", "position", name="uq_chunk"),
        Index("ix_chunks_scheme_site", "scheme", "site_id"),
        Index("ix_chunks_embedding", "embedding", postgresql_using="hnsw",
              postgresql_ops={"embedding": "vector_cosine_ops"}),
        Index("ix_chunks_search", "search_vector", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    site_id: Mapped[str] = mapped_column(String(64))
    url: Mapped[str] = mapped_column(Text)                      # the page the chunk comes from (citations)
    version: Mapped[int] = mapped_column(Integer)
    scheme: Mapped[str] = mapped_column(String(32))             # sections | windows
    position: Mapped[int] = mapped_column(Integer)              # order inside the document
    heading_path: Mapped[list] = mapped_column(JSONB)           # ["Hummus", "Ingredients"]
    text: Mapped[str] = mapped_column(Text)
    n_tokens: Mapped[int] = mapped_column(Integer)
    source_url: Mapped[str | None] = mapped_column(Text)        # RecipeRadar: the recipe's own site
    content_hash: Mapped[str] = mapped_column(String(64), index=True)   # sha256 of heading path + text
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBED_DIM))   # NULL until embedded
    embed_model: Mapped[str | None] = mapped_column(String(128))
    search_vector = mapped_column(TSVECTOR, Computed(CHUNK_SEARCH_SQL, persisted=True), deferred=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AskRow(Base):
    __tablename__ = "asks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)            # uuid hex
    question: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(String(16), default="rag")              # rag | graph (Task 10)
    site_id: Mapped[str | None] = mapped_column(String(64))
    scheme: Mapped[str] = mapped_column(String(32), default="sections")
    k: Mapped[int] = mapped_column(Integer, default=6)
    rerank: Mapped[bool] = mapped_column(Boolean, default=False)              # cross-encoder (Task 12)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)  # queued..failed
    answer: Mapped[str | None] = mapped_column(Text)
    refused: Mapped[bool | None] = mapped_column(Boolean)
    citations: Mapped[list | None] = mapped_column(JSONB)       # cited sources: URL, version, heading path
    sources: Mapped[list | None] = mapped_column(JSONB)         # every retrieved chunk, with its ranks
    dropped_citations: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(80))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    seconds: Mapped[float] = mapped_column(Float, default=0.0)
    cached: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)
    username: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class KgNode(Base):
    __tablename__ = "kg_node"
    __table_args__ = (UniqueConstraint("type", "key", name="uq_kg_node"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String(32))               # Recipe | Ingredient | Region | ...
    name: Mapped[str] = mapped_column(Text)                     # as first written: "Self-rising flour"
    key: Mapped[str] = mapped_column(Text)                      # identity: URL (Recipe) or normalized name
    properties: Mapped[dict] = mapped_column(JSONB, default=dict)
    page_id: Mapped[int | None] = mapped_column(ForeignKey("pages.id", ondelete="SET NULL"))  # Recipe nodes
    site_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Task 9: the name's vector, to find names of the same thing (and, later, the nodes a question is about)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBED_DIM), nullable=True)
    embed_model: Mapped[str | None] = mapped_column(String(128))


class KgAlias(Base):
    __tablename__ = "kg_alias"
    __table_args__ = (UniqueConstraint("type", "key", name="uq_kg_alias"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("kg_node.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(32))               # the node's type
    alias: Mapped[str] = mapped_column(Text)                    # as written: "arokeke"
    key: Mapped[str] = mapped_column(Text)                      # normalized
    source: Mapped[str] = mapped_column(String(16), default="extracted")   # extracted | resolved (Task 9)


class KgEdge(Base):
    __tablename__ = "kg_edge"
    __table_args__ = (
        UniqueConstraint("source_id", "target_id", "type", name="uq_kg_edge"),
        Index("ix_kg_edge_source", "source_id", "type"),
        Index("ix_kg_edge_target", "target_id", "type"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("kg_node.id", ondelete="CASCADE"))
    target_id: Mapped[int] = mapped_column(ForeignKey("kg_node.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(32))               # USES | MADE_FROM | ...
    properties: Mapped[dict] = mapped_column(JSONB, default=dict)   # USES: quantity, unit, preparation
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class KgEvidence(Base):
    __tablename__ = "kg_evidence"
    __table_args__ = (
        CheckConstraint("(node_id IS NULL) <> (edge_id IS NULL)", name="ck_kg_evidence_one_target"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    node_id: Mapped[int | None] = mapped_column(ForeignKey("kg_node.id", ondelete="CASCADE"), index=True)
    edge_id: Mapped[int | None] = mapped_column(ForeignKey("kg_edge.id", ondelete="CASCADE"), index=True)
    chunk_id: Mapped[int] = mapped_column(ForeignKey("chunks.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class KgExtraction(Base):
    __tablename__ = "kg_extraction"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    chunk_id: Mapped[int] = mapped_column(ForeignKey("chunks.id", ondelete="CASCADE"), unique=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    site_id: Mapped[str] = mapped_column(String(64), index=True)
    prompt_version: Mapped[str] = mapped_column(String(80))
    model: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16))             # ok | bad_json
    n_nodes: Mapped[int] = mapped_column(Integer, default=0)
    n_edges: Mapped[int] = mapped_column(Integer, default=0)
    n_rejected: Mapped[int] = mapped_column(Integer, default=0)
    rejected: Mapped[list] = mapped_column(JSONB, default=list)    # [{"item": ..., "reason": ...}]
    seconds: Mapped[float] = mapped_column(Float, default=0.0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class KgMerge(Base):
    __tablename__ = "kg_merge"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String(32))
    kept_id: Mapped[int] = mapped_column(BigInteger, index=True)     # no FK: the record outlives the node
    kept_name: Mapped[str] = mapped_column(Text)
    merged_name: Mapped[str] = mapped_column(Text)
    merged_key: Mapped[str] = mapped_column(Text)
    method: Mapped[str] = mapped_column(String(32))              # spelling | preparation | region | model
    score: Mapped[float | None] = mapped_column(Float)           # cosine of the two names (model method)
    reason: Mapped[str] = mapped_column(Text, default="")
    edges_moved: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
