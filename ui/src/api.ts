// Talking to the API: every request carries the login token; a 401 logs the user out.
// The types mirror scraper/api/schemas.py (see http://localhost:8000/docs).

export type Role = "admin" | "viewer";

export interface Session {
  token: string;
  username: string;
  role: Role;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

const BASE = "/api";
let onUnauthorized: () => void = () => {};

/** Called when the token is refused (expired, account removed): the app goes back to the login page. */
export function setUnauthorizedHandler(handler: () => void): void {
  onUnauthorized = handler;
}

export async function errorMessage(res: Response): Promise<string> {
  try {
    const body = await res.json();
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) return body.detail.map((d: { msg: string }) => d.msg).join("; ");
  } catch {
    // not JSON
  }
  return `${res.status} ${res.statusText}`;
}

export async function request<T>(session: Session, path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${session.token}`);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const res = await fetch(BASE + path, { ...init, headers });
  if (res.status === 401) {
    onUnauthorized();
    throw new ApiError(401, "Your session has expired, please log in again.");
  }
  if (!res.ok) throw new ApiError(res.status, await errorMessage(res));
  return (await res.json()) as T;
}

export async function login(username: string, password: string): Promise<Session> {
  const res = await fetch(BASE + "/auth/login", {
    method: "POST",
    body: new URLSearchParams({ username, password }),
  });
  if (!res.ok) throw new ApiError(res.status, await errorMessage(res));
  const t = await res.json();
  return { token: t.access_token, username: t.username, role: t.role };
}

/** "/search" + {q: "x", site: undefined, page: 2} -> "/search?q=x&page=2" (empty values left out). */
export function withQuery(path: string, params: Record<string, string | number | boolean | undefined | null>) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `${path}?${s}` : path;
}

// ------------------------------------------------------------------ response types

export interface Site {
  id: string;
  name: string;
  kind: string;
  renderer: string;
  description: string;
  pages: number;
  documents: number;
  removed: number;
}

export interface Worker {
  hostname: string;
  jobs_done: number | null;
  current_url: string | null;
}

export interface Stats {
  queue_length: number | null;
  active_workers: number | null;
  workers: Worker[];
  running_crawls: number;
  dead_letters: number;
  sites: { site: string; pages: number; documents: number; removed: number }[];
}

export interface Crawl {
  id: string;
  site: string;
  mode: string;
  status: "running" | "finished" | "cancelled";
  max_pages: number;
  created_at: string;
  finished_at: string | null;
  seconds: number;
  progress: Record<string, number>;
}

export interface CrawlDetail extends Crawl {
  outcomes: Record<string, number>;
  documents_saved: number;
  dead_letters: number;
  errors: { url: string; status: string; attempts: number; http_status: number | null; last_error: string | null; updated_at: string }[];
  rejected: { url: string; reason: string; rejected_at: string }[];
}

export interface DeadLetter {
  id: number;
  job: "crawl" | "index" | "answer" | "extract"; // Phase 2 model jobs: index or extract a document version, answer a question
  crawl_id: string | null;
  document_id: number | null;
  ask_id: string | null;
  site: string;
  url: string;
  last_error: string;
  error_kind: string | null;
  http_status: number | null;
  attempts: number;
  status: "failed" | "retried";
  failed_at: string;
}

export interface Paged<T> {
  total: number;
  items: T[];
}

export interface DocumentSummary {
  id: number;
  page_id: number;
  site: string;
  url: string;
  title: string;
  version: number;
  status: "active" | "removed";
  crawled_at: string;
  content_hash: string;
}

export type Block =
  | { type: "heading"; level: number; text: string }
  | { type: "paragraph"; text: string }
  | { type: "list"; ordered?: boolean; items: string[] }
  | { type: "table"; caption?: string | null; header?: string[] | null; rows: string[][] }
  | { type: "code"; text: string };

export interface DocumentDetail extends DocumentSummary {
  latest_version: number;
  is_latest: boolean;
  crawl_id: string | null;
  blocks: Block[];
  fields: Record<string, unknown>;
  tables: { position: number; caption: string | null; n_rows: number; n_cols: number }[];
  links: { url: string; text: string; internal: boolean }[];
  linked_from: { page_id: number; url: string; text: string }[];
}

export interface Version {
  id: number;
  version: number;
  title: string;
  crawled_at: string;
  content_hash: string;
  crawl_id: string | null;
  blocks: number;
  blocks_added: number;
  blocks_removed: number;
}

export interface VersionHistory {
  page_id: number;
  url: string;
  status: "active" | "removed";
  removed_at: string | null;
  current_version: number;
  versions: Version[];
}

export interface Fetch {
  id: number;
  status_code: number;
  fetched_at: string;
  elapsed_ms: number | null;
  renderer: string;
  outcome: string | null;
  etag: string | null;
  last_modified: string | null;
}

export interface PageRaw {
  page_id: number;
  url: string;
  fetch: Fetch | null;
  html: string | null;
  html_size: number | null;
  fetches: Fetch[];
}

export interface SearchHit {
  document_id: number;
  site: string;
  url: string;
  title: string;
  title_highlight: string;
  snippet: string;
  version: number;
  status: string;
  crawled_at: string;
  rank: number;
}

export interface SearchResults {
  query: string;
  total: number;
  page: number;
  page_size: number;
  items: SearchHit[];
}

// ------------------------------------------------------------------ Phase 2: questions and the graph

export type AskMode = "rag" | "graph";

export interface Citation {
  n: number;
  chunk_id: number;
  document_id: number;
  url: string;
  version: number;
  heading_path: string[];
  source_url: string | null;
  excerpt: string;
}

/** A source given to the LLM: a chunk of hybrid search, or (mode=graph) a fact of the knowledge graph. */
export interface AskSource {
  n: number;
  kind: "passage" | "fact";
  chunk_id: number;
  document_id: number;
  url: string;
  version: number;
  heading_path: string[];
  score: number;
  keyword_rank: number | null;
  vector_rank: number | null;
  rerank_score: number | null;
  text: string | null;
  quote: string | null;
  hops: number | null;
  edge_id: number | null;
  node_id: number | null;
}

export interface Ask {
  id: string;
  status: "queued" | "running" | "done" | "failed";
  question: string;
  mode: AskMode;
  site: string | null;
  rerank: boolean;
  answer: string | null;
  refused: boolean | null;
  citations: Citation[];
  sources: AskSource[];
  dropped_citations: number;
  model: string | null;
  prompt_version: string | null;
  input_tokens: number;
  output_tokens: number;
  seconds: number;
  cached: boolean;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface GraphNode {
  id: number;
  type: string;
  name: string;
  page_id: number | null;
  site: string | null;
}

export interface GraphNodeHit extends GraphNode {
  degree: number;
}

export interface GraphEvidence {
  quote: string;
  url: string;
  version: number;
  document_id: number;
  chunk_id: number;
}

export interface GraphNodeDetail extends GraphNode {
  key: string;
  properties: Record<string, string>;
  aliases: string[];
  edges_out: number;
  edges_in: number;
  document_id: number | null;
  evidence: GraphEvidence[];
}

export interface GraphEdge {
  id: number;
  source: number;
  target: number;
  type: string;
  properties: Record<string, string>;
  n_evidence: number;
  evidence: GraphEvidence | null;
}

export interface GraphNeighbors {
  center: number;
  depth: number;
  reached: number;
  truncated: boolean;
  nodes: (GraphNode & { depth: number })[];
  edges: GraphEdge[];
}

export interface GraphStats {
  nodes: Record<string, number>;
  edges: Record<string, number>;
  aliases: number;
  evidence: number;
  merges: number;
}
