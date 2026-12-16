"""Request and response shapes. FastAPI uses them to validate input and to write the OpenAPI document
(/docs and /openapi.json)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="seconds until the token expires")
    username: str
    role: Literal["admin", "viewer"]


class Me(BaseModel):
    username: str
    role: Literal["admin", "viewer"]


class Site(BaseModel):
    id: str
    name: str
    kind: str
    renderer: str
    description: str
    terms_url: str
    allowed_domains: list[str]
    rate_limit_rps: float
    max_depth: int
    max_pages: int
    pages: int = Field(description="pages known (active + removed)")
    documents: int = Field(description="pages with at least one stored version")
    removed: int


# ------------------------------------------------------------------ crawls

class CrawlCreate(BaseModel):
    site: str = Field(examples=["eatfresh"])
    mode: Literal["full", "incremental"] = Field(
        "full",
        description="incremental: also re-check every known page; only changed pages get a new version",
    )
    max_pages: int | None = Field(None, ge=1, le=100_000, description="default: the site's max_pages")


class Crawl(BaseModel):
    id: str
    site: str
    mode: str
    status: Literal["running", "finished", "cancelled"]
    max_pages: int
    created_at: datetime
    finished_at: datetime | None
    seconds: float
    progress: dict[str, int] = Field(description="URLs per status (pending, running, retrying, done, failed)"
                                                 " and total")


class CrawlError(BaseModel):
    url: str
    status: str
    attempts: int
    http_status: int | None
    last_error: str | None
    updated_at: datetime


class Rejected(BaseModel):
    url: str
    reason: str
    rejected_at: datetime


class CrawlDetail(Crawl):
    outcomes: dict[str, int] = Field(description="finished URLs per outcome: new, changed, unchanged, "
                                                 "not_modified, removed, robots, ...")
    documents_saved: int = Field(description="document versions created by this crawl")
    dead_letters: int
    errors: list[CrawlError] = Field(description="the latest URLs with an error (failed or retrying)")
    rejected: list[Rejected] = Field(description="pages that failed the document schema")


class CrawlList(BaseModel):
    total: int
    items: list[Crawl]


# ------------------------------------------------------------------ pages and documents

class Fetch(BaseModel):
    id: int
    crawl_id: str | None
    status_code: int
    fetched_at: datetime
    elapsed_ms: int | None
    renderer: str
    final_url: str | None
    etag: str | None
    last_modified: str | None
    outcome: str | None
    raw_sha256: str | None


class PageRaw(BaseModel):
    page_id: int
    site: str
    url: str
    status: Literal["active", "removed"]
    first_seen_at: datetime
    last_fetched_at: datetime | None
    removed_at: datetime | None
    current_version: int
    current_document_id: int | None
    fetch: Fetch | None = Field(description="the fetch shown (the latest one unless fetch_id is given)")
    html: str | None = Field(description="raw HTML as received; a 304 has no body, so this is then the HTML "
                                         "of the latest earlier fetch that had one")
    html_size: int | None
    html_from_fetch_id: int | None
    fetches: list[Fetch] = Field(description="the page's latest fetches, newest first")


class DocumentSummary(BaseModel):
    id: int = Field(description="id of this version")
    page_id: int
    site: str
    url: str
    title: str
    version: int
    status: Literal["active", "removed"]
    crawled_at: datetime
    content_hash: str


class DocumentList(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[DocumentSummary]


class Table(BaseModel):
    position: int
    caption: str | None
    header: list[str] | None
    rows: list[list[str]]
    n_rows: int
    n_cols: int


class LinkOut(BaseModel):
    url: str
    text: str
    internal: bool


class LinkIn(BaseModel):
    page_id: int
    url: str
    text: str


class DocumentDetail(DocumentSummary):
    latest_version: int
    is_latest: bool
    crawl_id: str | None
    blocks: list[dict[str, Any]] = Field(
        description="headings, paragraphs, lists, tables, code, in page order")
    fields: dict[str, Any] = Field(description="site-specific fields (ingredients, servings, ...)")
    tables: list[Table]
    links: list[LinkOut] = Field(description="links on this page")
    linked_from: list[LinkIn] = Field(description="crawled pages that link to this page")


class Version(BaseModel):
    id: int
    version: int
    title: str
    crawled_at: datetime
    content_hash: str
    crawl_id: str | None
    blocks: int
    blocks_added: int = Field(description="blocks not in the previous version")
    blocks_removed: int = Field(description="blocks of the previous version that are gone")


class VersionHistory(BaseModel):
    page_id: int
    site: str
    url: str
    status: Literal["active", "removed"]
    removed_at: datetime | None
    current_version: int
    versions: list[Version]


class ChunkOut(BaseModel):
    position: int
    heading_path: list[str] = Field(description='e.g. ["Hummus", "Ingredients"]')
    text: str
    n_tokens: int = Field(description="estimated tokens (words x 1.3)")
    source_url: str | None = Field(None, description="RecipeRadar: the recipe's own website")


class ChunkList(BaseModel):
    document_id: int
    version: int
    url: str
    scheme: Literal["sections", "windows"]
    chunks: list[ChunkOut] = Field(description="empty until the chunking job has run for this version")


# ------------------------------------------------------------------ search

class SearchHit(BaseModel):
    document_id: int
    page_id: int
    site: str
    url: str
    title: str
    title_highlight: str = Field(description="HTML-escaped title, matches in <mark>")
    snippet: str = Field(description="HTML-escaped passages around the matches, matches in <mark>")
    version: int
    status: str
    crawled_at: datetime
    rank: float


class SearchResults(BaseModel):
    query: str
    total: int
    page: int
    page_size: int
    items: list[SearchHit]


class HybridHit(BaseModel):
    chunk_id: int
    document_id: int
    site: str
    url: str = Field(description="the page the chunk comes from (for citations)")
    version: int
    scheme: str
    heading_path: list[str] = Field(examples=[["Hummus", "Ingredients"]])
    text: str
    source_url: str | None = Field(description="RecipeRadar: the recipe's own site")
    score: float = Field(description="Reciprocal Rank Fusion score: sum of 1 / (60 + rank)")
    keyword_rank: int | None = Field(description="position in the keyword list, null if not in it")
    keyword_score: float | None
    vector_rank: int | None = Field(description="position in the vector list, null if not in it")
    vector_score: float | None = Field(description="cosine similarity with the question")


class HybridResults(BaseModel):
    query: str
    mode: Literal["hybrid", "keyword", "vector"]
    scheme: Literal["sections", "windows"]
    site: str | None
    seconds: float
    items: list[HybridHit]


# ------------------------------------------------------------------ questions (Phase 2)

class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=500, examples=["How much tahini goes in hummus?"])
    mode: Literal["rag", "graph"] = Field(
        "rag", description="rag: chunks from hybrid search; graph: knowledge graph facts + the best passages")
    site: str | None = Field(None, description="only sources from this site")
    rerank: bool | None = Field(None, description="re-order hybrid search's best 30 chunks with the "
                                                  "cross-encoder (default: ASK_RERANK)")
    scheme: Literal["sections", "windows"] = "sections"
    k: int | None = Field(None, ge=1, le=20, description="chunks given to the LLM (default ASK_K)")


class Citation(BaseModel):
    n: int = Field(description="the number used in the answer text, e.g. [1]")
    chunk_id: int
    document_id: int
    url: str
    version: int
    heading_path: list[str]
    source_url: str | None
    excerpt: str


class Source(BaseModel):
    n: int
    kind: Literal["passage", "fact"] = Field("passage", description="a chunk of hybrid search, or a graph "
                                                                  "fact (mode=graph)")
    chunk_id: int = Field(description="the chunk the passage is, or the fact was extracted from")
    document_id: int
    url: str
    version: int
    heading_path: list[str] = []
    score: float
    keyword_rank: int | None = None
    vector_rank: int | None = None
    rerank_score: float | None = Field(None, description="cross-encoder score, when re-ranked")
    text: str | None = Field(None, description="fact: the sentence ('Apple Pie II uses 4 McIntosh apples')")
    quote: str | None = Field(None, description="fact: what the page says")
    hops: int | None = Field(None, description="fact: edges from the recipe the question names")
    edge_id: int | None = None
    node_id: int | None = None


class AskOut(BaseModel):
    id: str
    status: Literal["queued", "running", "done", "failed"]
    question: str
    mode: str
    site: str | None
    scheme: str
    k: int
    rerank: bool = Field(False, description="hybrid search re-ranked by the cross-encoder")
    answer: str | None = Field(None, description="with [n] markers pointing to the citations")
    refused: bool | None = Field(None, description="true when the sources do not contain the answer")
    citations: list[Citation] = []
    sources: list[Source] = Field([], description="every source given to the LLM: chunks with their search "
                                                  "ranks, and in mode=graph the graph facts first")
    dropped_citations: int = Field(0, description="[n] markers removed: they pointed to no retrieved source")
    model: str | None = None
    prompt_version: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = Field(0.0, description="LLM time")
    cached: bool = False
    error: str | None = None
    created_at: datetime
    finished_at: datetime | None = None


# ------------------------------------------------------------------ knowledge graph (Phase 2, Task 11)


class GraphNode(BaseModel):
    id: int
    type: str = Field(examples=["Ingredient"])
    name: str = Field(examples=["utazi"])
    page_id: int | None = Field(None, description="Recipe nodes: the page the recipe is on")
    site: str | None = None


class GraphNodeHit(GraphNode):
    degree: int = Field(description="edges, both ways")


class GraphEvidence(BaseModel):
    quote: str = Field(description="what the page says")
    url: str
    version: int
    document_id: int = Field(description="open it with GET /documents/{id}")
    chunk_id: int


class GraphNodeDetail(GraphNode):
    key: str = Field(description="identity: the page URL (Recipe) or the normalized name")
    properties: dict[str, Any] = {}
    aliases: list[str] = []
    edges_out: int
    edges_in: int
    document_id: int | None = Field(None, description="Recipe nodes: the current version of the page")
    evidence: list[GraphEvidence] = Field([], description="pages the node was found on (one row per page)")


class GraphNeighborNode(GraphNode):
    depth: int = Field(description="edges from the center node")


class GraphEdge(BaseModel):
    id: int
    source: int
    target: int
    type: str = Field(examples=["USES"])
    properties: dict[str, Any] = {}
    n_evidence: int = Field(description="chunks the edge was extracted from")
    evidence: GraphEvidence | None = Field(None, description="the latest of them")


class GraphNeighbors(BaseModel):
    center: int
    depth: int
    reached: int = Field(description="nodes within `depth` edges")
    truncated: bool = Field(description="more nodes were reached than `limit`; the closest are returned")
    nodes: list[GraphNeighborNode]
    edges: list[GraphEdge]


class GraphStats(BaseModel):
    nodes: dict[str, int]
    edges: dict[str, int]
    aliases: int
    evidence: int
    merges: int


# ------------------------------------------------------------------ dead-letter queue and system

class DeadLetter(BaseModel):
    id: int
    job: Literal["crawl", "index", "answer", "extract"] = "crawl"   # Phase 2: index, answer, extract
    crawl_id: str | None                          # crawl jobs
    document_id: int | None = None                # index and extract jobs: the document version
    ask_id: str | None = None                     # answer jobs: the question
    site: str
    url: str
    depth: int
    mode: str
    last_error: str
    error_kind: str | None
    http_status: int | None
    attempts: int
    status: Literal["failed", "retried"]
    failed_at: datetime
    retried_at: datetime | None


class DeadLetterList(BaseModel):
    total: int
    items: list[DeadLetter]


class Retried(BaseModel):
    id: int
    status: Literal["retried"]
    job: Literal["crawl", "index", "answer", "extract"] = "crawl"
    crawl_id: str | None
    url: str


class Worker(BaseModel):
    hostname: str
    jobs_done: int | None = None
    current_url: str | None = None


class SiteCount(BaseModel):
    site: str
    pages: int
    documents: int
    removed: int


class Stats(BaseModel):
    queue_length: int | None = Field(description="jobs waiting; null if the queue cannot be reached")
    active_workers: int | None
    workers: list[Worker]
    running_crawls: int
    dead_letters: int = Field(description="failed jobs waiting for an admin")
    sites: list[SiteCount]
