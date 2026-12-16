# RecipeAI: Distributed Recipe Scraper (Phase 1) and RAG / GraphRAG (Phase 2)

A distributed, fault-tolerant crawler that collects recipes from three websites, cleans each page
into structured blocks (headings, paragraphs, lists, tables), keeps every version, and serves the
data through an authenticated API and a web UI.

**Theme:** cooking recipes.

**Report (Phase 1 and Phase 2):** [docs/report.pdf](docs/report.pdf). **Demo video:**
[docs/video/recipeai-demo.mp4](docs/video/recipeai-demo.mp4) (4 minutes, captions, Phase 1 and Phase 2).

| Task | Status |
|---|---|
| 1. Environment setup (language, Git, CI, containers, tests) | ✅ done |
| 2. Scraping module (fetchers, politeness, re-crawls) | ✅ done |
| 3. Distributed workers and fault tolerance (+ bonus autoscaling) | ✅ done |
| 4. Data processing and storage | ✅ done |
| 5. API (roles, OpenAPI, full-text search) | ✅ done |
| 6. Web UI (login, dashboard, search, document page) | ✅ done |

The Phase 1 submission is kept unchanged under the Git tag [`phase-1`](../../tree/phase-1).

### Phase 2: question answering with citations

**Track: Track 1, GraphRAG.** Entities and relationships are extracted with an LLM, stored as a graph in
PostgreSQL, and graph traversal is combined with vector search to answer multi-hop questions.

The report [docs/report.pdf](docs/report.pdf) covers both phases. All deliverables: [below](#phase-2-deliverables).

| Task | Status |
|---|---|
| 1. Setup: pgvector, one interface for all model calls, model job queue, cache, cost tracking | ✅ done |
| 2. Chunking (two schemes, chunk job, `GET /documents/{id}/chunks`) | ✅ done |
| 3. Embeddings, vector store and re-indexing (`rag index`, `rag search`) | ✅ done |
| 4. Hybrid search: keyword + vector with RRF (`GET /search/hybrid`) | ✅ done |
| 5. Cited answers, refusals (`POST /ask`, `GET /ask/{id}`) | ✅ done |
| 6. Evaluation: 30 questions, Recall@5, LLM judge + hand check | ✅ done |
| 7. Ontology: node / edge types, identity rules, graph tables, extraction check | ✅ done |
| 8. Graph extraction: queued per page, validated, saved with evidence, resumable | ✅ done |
| 9. Entity resolution, LINKS_TO edges, graph updates on new versions | ✅ done |
| 10. Graph retrieval and GraphRAG answers (`POST /ask` with `mode: graph`) | ✅ done |
| 11. UI: Ask page (RAG / GraphRAG / both), graph view (Cytoscape.js), `GET /graph/nodes/{id}/neighbors` | ✅ done |
| 12. RAG vs GraphRAG comparison, bonuses: re-ranking (cross-encoder), link-table edges | ✅ done |
| 13. Report and deliverables | ✅ done |

## The three sites

All three are recipe sites, so Phase 2 can combine answers across them (ingredients, dishes, nutrition).
Each was checked with plain HTTP **and** a headless browser before it was chosen.

| | Site | Requirement | Evidence | robots.txt | Re-crawl detection |
|---|---|---|---|---|---|
| **A** | [Wikibooks Cookbook](https://en.wikibooks.org/wiki/Category:Recipes) | mostly static HTML | MediaWiki, server-rendered; 3,835 pages in Category:Recipes | allows `/wiki/`; disallows `/w/` (so its category "next page" links, which use `/w/index.php`, are not followed) | `Last-Modified` → **304 Not Modified** |
| **B** | [RecipeRadar](https://www.reciperadar.com/) | content rendered by JavaScript | the server sends an empty app shell: plain HTTP finds **0 recipes**, the browser finds 10 per page | `User-agent: *` with no rules (everything allowed) | content hash (recipes arrive through the app's API) |
| **C** | [EatFresh.org](https://eatfresh.org/find-a-recipe/) | pagination, 500+ pages | `/find-a-recipe/page/1…48/`, 12 recipes per page: about 566 recipes + 48 listing pages | `Allow: /` | content hash (no ETag / Last-Modified) |

Sites that were checked and **rejected**: TheMealDB and Food Hero (no longer rendered by JavaScript),
OSU Extension (its listing now shows news), nutrition.gov and Cooking Matters (under 150 recipes),
Spend Smart Eat Smart (Cloudflare bot check), the Mealie demo (login required), Tasty (blocks headless browsers).

All crawl rules (seeds, link patterns, renderer, selectors, rate limits) are in
[`config/sites.yaml`](config/sites.yaml): changing a site needs no code change.

## Language: Python 3.12

Python was chosen over **Node.js (TypeScript)**:

- **Scraping libraries.** Python has mature, well-tested parts for each step of the pipeline:
  BeautifulSoup + lxml for HTML parsing, Protego for RFC 9309 robots.txt, and Playwright
  for JavaScript pages. Node has Cheerio and Playwright too, but its robots.txt
  and HTML-cleaning libraries are smaller.
- **Distributed jobs.** Celery runs on RabbitMQ and already handles late acknowledgement,
  retries and routing, which are the features fault tolerance needs. BullMQ in Node is comparable, but it requires Redis as the broker.
- **Phase 2.** Working with the collected data (text processing, search, ML/LLM tooling) is
  easiest in Python.
- **The cost:** Node's single-threaded event loop is lighter for very high numbers of concurrent HTTP
  requests. That doesn't matter here, because each site's rate limit (about 1 request per second)
  sets the speed, not the CPU.

## Quick start

Requirements: Docker with Docker Compose.

```bash
cp .env.example .env          # optional: every value has a development default
docker compose up --build     # postgres, redis, rabbitmq, migrate, api, worker, scheduler, testserver, ui
```

Then open **http://localhost:3000** and log in as `admin` / `admin` or `viewer` / `viewer`
(development defaults; set `ADMIN_PASSWORD` and `VIEWER_PASSWORD` in `.env`).

| URL | What |
|---|---|
| http://localhost:3000 | **Web UI**: dashboard, search, documents |
| http://localhost:8000/health | Health check: database, Redis and queue reachable |
| http://localhost:3000/api/docs (or :8000/docs) | API with OpenAPI / Swagger documentation (also the **API docs** link in the UI); **Authorize** with `admin`/`admin` or `viewer`/`viewer` (change them in `.env`) |
| http://localhost:15672 | RabbitMQ management UI (user/password from `.env`, default `scraper`/`scraper`) |
| http://localhost:8080 | Local test server (benchmark site and failure pages) |
| `localhost:5433` | PostgreSQL for psql or DBeaver |

## Running crawls

Crawls are distributed: every URL is one job in RabbitMQ, and any worker container can take it.

```bash
docker compose up -d --scale worker=3
docker compose exec api python -m scraper.admin crawl start --site eatfresh            # prints the crawl id
docker compose exec api python -m scraper.admin crawl start --site wikibooks --incremental --wait
docker compose exec api python -m scraper.admin crawl status <crawl-id>
docker compose exec api python -m scraper.admin workers      # queue length + live workers
docker compose exec api python -m scraper.admin dlq list     # dead-letter queue
docker compose exec api python -m scraper.admin dlq retry <id>
docker compose logs -f worker                                # one line per page
```

Sites: `wikibooks`, `reciperadar`, `eatfresh`, and the local `sim` (benchmark) and `faults` (failure demos).
The API (`POST /crawls`, `/dlq`, see below) offers the same actions. For debugging, a crawl can
also run in one process: `docker compose run --rm worker python -m scraper.crawl --site eatfresh --max-pages 30`.

## Distributed workers and fault tolerance (Task 3)

**Queue: RabbitMQ with Celery** (rejected alternative: **Redis lists / BullMQ-style queues**).
RabbitMQ is a real message broker: a job stays in the queue until a worker *acknowledges* it, and a
worker that disappears (its TCP connection closes) gets its unacknowledged jobs handed to another
worker immediately. Celery adds retries with countdowns and routing on top. A Redis list would need
all of this rebuilt by hand (visibility timeouts, re-queuing of lost jobs), and Redis is already busy as
the shared cache.

| Mechanism | Where |
|---|---|
| Workers are separate, stateless containers sharing only RabbitMQ, Redis and PostgreSQL | `docker-compose.yml`, `scraper/worker/` |
| `acks_late` + `reject_on_worker_lost` + prefetch 1: a job is acknowledged only after it finished | `scraper/worker/celery_app.py` |
| Idempotent writes: `UNIQUE (crawl_id, url_hash)`, `INSERT ... ON CONFLICT`, finished jobs skipped when delivered again, progress counted from rows | `scraper/jobs.py` |
| A redelivered job re-queues links the dead worker had marked as seen but not yet published | `scraper/worker/tasks.py` |
| Retries: exponential backoff + jitter, never sooner than `Retry-After`; after `max_retries` -> dead-letter queue | `scraper/worker/tasks.py`, `scraper/backoff.py` |
| Dead-letter queue: URL, last error, error kind, HTTP status, attempt count; retry re-queues with a full set of retries | `dead_letters` table, `scraper.admin dlq` |
| Scheduler: re-publishes pending URLs whose message was lost, marks finished crawls | `scheduler` service |
| Heartbeats: every worker writes `worker:alive:<host>` (10 s TTL) -> active workers in `/health` | `scraper/worker/context.py` |

### Failure scenarios (all reproducible on the local test server)

| Scenario | How | What you see |
|---|---|---|
| Worker killed mid-task | `./scripts/demo_kill_worker.sh` (with 3 workers) | the worker fetching the 8 s page is `docker kill`ed; another worker finishes it: one row, `done`, `attempts = 2` |
| Network timeout | crawl `faults`: `/fault/timeout-then-ok` hangs 30 s twice (timeout 10 s) | `timeout after 10.0s ... retry in 1.3s`, again, then `done` with 3 attempts |
| Throttling (429) | crawl `faults`: `/fault/throttled` answers 429 + `Retry-After: 4` twice | `retry in 5.1s (Retry-After 4s)`, then `done` |
| URL that always fails | crawl `faults`: `/fault/always-500` | 4 attempts with growing waits, then `DEAD-LETTER after 4 attempts`; `dlq retry` sends it back |

## Data processing and storage (Task 4)

Everything about one processed page is written to PostgreSQL in **one transaction** (`scraper/storage.py`),
safe to repeat (a job may run twice):

| Table | What it keeps |
|---|---|
| `pages` | one row per URL: `active` or **`removed`** (pages that disappear are marked, never deleted), latest ETag / Last-Modified, content hash, current version |
| `fetches` | every download: **HTTP status, fetch time**, duration, renderer, final URL, validators; one per page per crawl |
| `raw_contents` | the **raw HTML** (as fetched, or as rendered by the browser), stored once per distinct content (SHA-256) |
| `documents` | **one row per version**: title, content blocks (JSON), site fields, plain text, content hash, crawl time; old versions are kept |
| `document_tables` | every table of a version as **rows and columns** (the extra content type) |
| `links` | for every page: **source page, target URL, link text**, internal or external, first/last seen |
| `rejected_documents` | cleaned pages that failed the schema, with the **reason** (also logged) |

* **Cleaning** keeps the page structure as ordered blocks: headings (with level), paragraphs, lists,
  tables and preformatted text; scripts, styles, navigation, footers, ads and hidden elements are removed.
* **Schema** (`scraper/schema.py`, Pydantic): url, site, title (1-500 chars), at least one valid block,
  64-hex content hash that must match the title + blocks, crawl time, version >= 1, site fields.
  Blocks are a tagged union (a heading needs a level 1-6, a list at least one item, a table a row or header).
* **Site-specific fields** (`fields:` in `config/sites.yaml`, `scraper/extract.py`), extracted with selectors:

  | Site | Fields |
  |---|---|
  | Wikibooks | servings and time (infobox), ingredients and steps (lists under the headings), categories |
  | EatFresh | ready in, servings, ingredients, steps, calories, diet labels |
  | RecipeRadar | number of results, and per recipe (10 per page): title, source URL, author, ingredients, quantities, calories |

* **Versioning**: a re-crawl creates a new version only when the content hash changed. An **incremental**
  crawl also re-checks every page already stored, so a deleted page is found (404) and marked removed.
  Demo on the local `editable` site (files in `testserver/editable/`):

  ```bash
  docker compose exec api python -m scraper.admin crawl start --site editable --wait                 # v1 x3
  # edit testserver/editable/hummus.html, delete tabbouleh.html
  docker compose exec api python -m scraper.admin crawl start --site editable --incremental --wait   # hummus v2, tabbouleh removed, manakish 304
  ```

### Sample data export

[`sample-data/`](sample-data/) holds 100 cleaned documents per site from real crawls
(`wikibooks.jsonl`, `eatfresh.jsonl`, `reciperadar.jsonl`) and `editable.jsonl`, whose hummus page has
two versions. Each line is one document: URL, title, version, crawl time, content hash, blocks,
site fields, tables, links and the full version history. `summary.json` has the counts.

```bash
docker compose exec api python scripts/export_sample.py --per-site 100 --out /tmp/sample-data
docker compose cp api:/tmp/sample-data ./sample-data
```

## API (Task 5)

**FastAPI**, documented with OpenAPI: interactive docs at http://localhost:3000/api/docs (the UI's
**API docs** link) or directly at http://localhost:8000/docs, the schema at
`/openapi.json` (rejected alternative: **Flask**: no built-in request validation or OpenAPI document; both
come for free from FastAPI's type hints and Pydantic models, which the project already uses for the schema).

**Authentication.** `POST /auth/login` with a username and password returns a **JWT** (signed with
`JWT_SECRET`, expires after `TOKEN_TTL_MINUTES`); every other request sends it as
`Authorization: Bearer <token>`. The token is stateless, so any API container can check it; the role is
read from the `users` table on each request, so a changed role or a deleted account applies at once.
Passwords are stored as **scrypt** hashes with a random salt. The `migrate` container creates the
`admin` and `viewer` accounts from `ADMIN_*` / `VIEWER_*` in `.env` at every start; more accounts:
`docker compose exec api python -m scraper.admin user add --username alice --role viewer`.

No token -> **401**; a viewer calling an admin endpoint -> **403**. Admins can call every viewer endpoint.

The same API answers on two addresses: directly on port 8000 (`/documents`) and through the web UI's
nginx under `/api` (`http://localhost:3000/api/documents`). A small middleware gives `/api/...` requests
the ASGI root path `/api`, so the docs page, its **Authorize** login and its "Try it out" requests work on
both. The docs only describe the API; every request still needs a token and the right role.

| Endpoint | Role | Purpose |
|---|---|---|
| `POST /auth/login`, `GET /auth/me` | - / viewer | Log in (form fields `username`, `password`); who am I |
| `POST /crawls` | admin | Start a crawl: `{"site": "eatfresh", "mode": "full" \| "incremental", "max_pages": 100}` |
| `GET /crawls`, `GET /crawls/{id}` | viewer | Crawls with progress; one crawl's URLs per status, outcomes, documents saved, errors, rejected pages |
| `GET /pages/{id}/raw` | viewer | Raw HTML and fetch details (status, time, duration, renderer, ETag); `?fetch_id=` for an older fetch |
| `GET /documents` | viewer | Current version of every page; filters `site`, `status`, `title`, `min_version`, `has_field`; `sort`, `order`, `page`, `page_size` |
| `GET /documents/{id}` | viewer | Blocks, site fields, tables, links on the page, and crawled pages linking to it |
| `GET /documents/{id}/versions` | viewer | Every version, with blocks added and removed compared with the previous one |
| `GET /search?q=` | viewer | Full-text search with highlighted snippets; `site`, `page`, `page_size`, `include_removed` |
| `GET /search/hybrid?q=` | viewer | Phase 2: chunks for a question, keyword + vector fused with RRF; `site`, `scheme`, `mode`, `k` |
| `POST /ask`, `GET /ask/{id}` | viewer | Phase 2: an answer with cited sources, made by an ai-worker; 200 when ready within `wait` s, else 202 then GET |
| `GET /graph/nodes?q=`, `GET /graph/nodes/{id}` | viewer | Phase 2: find nodes by name, alias or `page_id`; one node with properties, aliases and the pages it was found on |
| `GET /graph/nodes/{id}/neighbors?depth=` | viewer | Phase 2: nodes up to 3 edges away (`WITH RECURSIVE`) and the edges between them, each with its quote and page; `limit`, `all_edges` |
| `GET /graph/stats` | viewer | Phase 2: nodes and edges per type, aliases, evidence rows, merges |
| `GET /dlq`, `POST /dlq/{id}/retry` | admin | Failed jobs (URL, last error, attempts); send one back to the queue |
| `GET /sites`, `GET /stats` | viewer | Sites with page counts; queue length, workers, running crawls, failed jobs (for the dashboard) |
| `GET /health` | public | Database, Redis and queue reachable; queue length; active workers |

```bash
TOKEN=$(curl -s -X POST localhost:8000/auth/login -d username=admin -d password=admin | jq -r .access_token)
curl -s -X POST localhost:8000/crawls -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
     -d '{"site": "editable", "mode": "incremental"}'
curl -s "localhost:8000/search?q=chickpea%20lemon&site=eatfresh" -H "Authorization: Bearer $TOKEN"
```

**Full-text search** uses PostgreSQL's own index, not `LIKE '%term%'`: each document has a `tsvector`
column computed by PostgreSQL from the title (weight A) and the text (weight B), with a **GIN index**
(`documents.search_vector`). The query goes through `websearch_to_tsquery`, so users can type
`chickpea lemon`, `"olive oil"`, `soup -tomato` or `rice or quinoa`; the English configuration matches
word stems ("chickpeas" finds "chickpea"). Results are ordered by `ts_rank_cd` (title matches first) and
`ts_headline` cuts the snippets. Snippets are HTML-safe: the page text is escaped and only `<mark>` tags
are added. Only the current version of each page is searched. (Rejected alternative: **Elasticsearch /
OpenSearch**: better relevance tuning, but one more service to run and keep in sync with PostgreSQL; the
built-in index is enough for a few thousand documents and is always consistent with the data.)

## Web UI (Task 6)

**React + TypeScript, built with Vite**, served by **nginx** in its own container (`ui`, port 3000).
nginx also forwards `/api/...` to the API container, so the browser talks to one address: no CORS
settings, and the API does not have to be exposed. (Rejected alternative: **server-rendered pages**
(Jinja templates in the API): no build step, but the live dashboard needs JavaScript anyway, and a
separate UI that only uses the public API proves the API is complete and keeps the two independent.)

| View | Who | What it shows |
|---|---|---|
| Login | everyone | Username and password; the role decides the view. Wrong password -> error; expired token -> back to login |
| Dashboard | viewer | Jobs in the queue, active workers, running crawls, failed jobs; the last 10 crawls with progress bars; the selected crawl's outcomes, errors (URL, status, attempts, HTTP status, last error) and rejected pages; workers and what they are fetching; documents per site. **Updated every 3 s** (polling) |
| | admin | Also: **start a crawl** (site, full / incremental, max pages) and the **dead-letter queue** with a **Retry** button per failed job |
| Search | viewer | Keyword search with highlighted snippets and a **site filter**; query, site and page are in the URL |
| Documents | viewer | Browse documents: site, active / removed, "changed at least once", title |
| Document page | viewer | **Cleaned content** (headings, paragraphs, lists, tables), **source URL**, recipe fields, **version history** (open any version; added / removed blocks), fetch details and raw HTML, links from and to the page |

Hiding the admin parts from viewers is only for convenience: the API checks the role on every request.
Search snippets are inserted as HTML only because the API escapes the page text and adds nothing but
`<mark>` tags; document content is shown as React text, never as HTML.

```bash
cd ui && npm install && npm run dev      # development: http://localhost:5173, /api goes to localhost:8000
npm test && npm run build                # what CI runs: unit tests, TypeScript check, production build
```

**Browser check** of every view, as a viewer and as an admin (headless Chromium from the worker image,
against the running system); it saves the screenshots in [`docs/images/`](docs/images/) (`ui-*.png`):

```bash
docker run --rm --network recipeai_default -v "$PWD/docs/images":/out -v "$PWD/scripts":/scripts:ro \
    recipeai-worker python /scripts/ui_smoke.py
```

![Dashboard (admin)](docs/images/ui-dashboard-admin.png)

## Scaling benchmark

The same 715 pages of the local `sim` site (55 listing pages + 660 recipes, 200 ms server latency,
shared limit of 10 requests/second) crawled with 1, 2 and 4 workers: `python3 scripts/benchmark.py`
(writes [`docs/images/benchmark.csv`](docs/images/benchmark.csv) and the chart below).

| Workers | Time | Pages/min | Speed-up |
|---|---|---|---|
| 1 | 154.9 s | 277 | x1.00 |
| 2 | 77.2 s | 556 | x2.01 |
| 4 | 71.7 s | 598 | x2.16 |

![Scaling benchmark](docs/images/benchmark.svg)

**Where the speed-up stops, and why.** One worker spends about 215 ms per page (200 ms waiting for the
server + parsing and bookkeeping), so it manages about 4.6 pages/s. Two workers double that to 9.3 pages/s:
the work is spread evenly and the speed-up is linear (x2.01). Four workers *could* do about 18 pages/s,
but the per-site rate limit shared by all workers allows only **10 requests/second = 600 pages/minute**,
and 4 workers reach 598. From that point extra workers only wait for the rate limit: the bottleneck
is politeness towards the site, not CPU or the number of workers. That is the intended behaviour
(the assignment's "8 workers, 1 request/second" rule). More workers still pay off when a crawl covers
several sites, because each site has its own limit.

**One shared queue, no blocking between sites.** All sites share the `crawl` queue. A worker does not sleep
while a site's rate limit is busy: if the next free slot for that site is more than `RATE_DEFER_AFTER_S`
(default 1 s) away, the job is put back in the queue with that delay (plus a little random jitter) and the
worker takes the next job, which may belong to another site. The deferred job books no slot and is not
counted as an attempt, so it never moves toward the dead-letter queue. Measured: during an incremental
Wikibooks crawl (1 request/s) an `editable` crawl finished in 1 s instead of waiting about 3.5 minutes,
while Wikibooks kept its full 1 request/s (104 pages in 103 s).

**Bonus, autoscaling:** `docker compose --profile autoscale up -d` starts a container that reads the
`crawl` queue (ready + unacknowledged jobs) from the RabbitMQ management API every 10 s and runs
`docker compose up --scale worker=N` with `N = ceil(load / 25)` between `AUTOSCALE_MIN` and `AUTOSCALE_MAX`.
It scales up at once and down only after 60 s of low load; scaling down is safe because Celery finishes
the current job and unfinished jobs are re-delivered (`scraper/autoscaler.py`).

### How a URL is processed

1. **robots.txt**: downloaded once per host and cached in Redis for every worker (1 h; 5 min if the
   site was unreachable, in which case nothing is fetched). Disallowed URLs are skipped.
2. **Rate limit per domain, shared by all workers**: a GCRA token bucket in Redis (one Lua script),
   so 8 workers at 1 request/second still send 1 request/second in total. A robots.txt `Crawl-delay`
   slows it down further.
3. **Fetch**: plain HTTP (httpx) or headless Chromium (Playwright), chosen per site; the browser is used
   only for RecipeRadar and does not download images, media or fonts.
4. **Errors**: 429, 5xx, timeouts and connection errors are retried with exponential backoff and jitter
   (1-2 s, 2-4 s, 4-8 s, ...), never sooner than the server's `Retry-After`. 403 and similar are not retried.
5. **Links**: every `<a href>` is normalized; links in scope (domain, follow patterns, depth) are added
   to the crawl's **seen-set in Redis**, so each URL is queued once across all workers, up to `max_pages`.
   Pagination links do not count as depth; content pages are queued before navigation pages.
6. **Documents**: cleaned into blocks; the content hash is compared with the stored one.
   Re-crawls send `If-None-Match` / `If-Modified-Since`; only new or changed content creates a version.
   The same content under another URL is skipped as a duplicate; a page that now answers 404/410 is
   marked removed.

## Scaling workers

Workers are separate, stateless containers. They share only the queue (RabbitMQ), the cache
(Redis) and the database (PostgreSQL), so adding workers just means starting more containers:

```bash
docker compose up -d --scale worker=4    # 4 worker containers
docker compose ps worker                 # recipeai-worker-1 ... recipeai-worker-4
docker compose up -d --scale worker=1    # back to one
```

## Phase 2: models (Task 1)

All model work runs on local models served by [Ollama](https://ollama.com), on the host computer (it uses
the Mac's GPU; containers reach it at `http://host.docker.internal:11434`).

| Role | Model | Why | Alternative considered |
|---|---|---|---|
| LLM (answers, graph extraction) | `qwen2.5:7b-instruct` | Free, private, runs on a laptop (4.7 GB); reliable JSON output, which validated extraction needs | `llama3.2:3b`: faster and smaller, weaker at structured output. A hosted model (e.g. Claude) answers better but costs money per token |
| Embeddings | `bge-m3` (1024 dims) | Strong retrieval quality, long inputs (8k tokens), no special prefixes | `nomic-embed-text` (768 dims): 4x smaller and faster, lower retrieval scores |

Setup, once, on the host:

```bash
ollama pull qwen2.5:7b-instruct
ollama pull bge-m3
docker compose up -d --build
docker compose exec api python -m scraper.admin models check    # every link of the chain, see below
docker compose exec api python -m scraper.admin models usage    # calls, tokens, time and cost so far
```

How it fits together:

- **One interface** (`scraper/ai/base.py`): `ChatModel.generate()` and `EmbeddingModel.embed()`. The rest of
  the code never calls Ollama directly, so changing a model is one setting (`LLM_MODEL`, `EMBED_MODEL`,
  `EMBED_DIM`), and another provider is one new class. `LLM_PROVIDER=fake` gives deterministic offline
  models for the tests and CI.
- **Model work runs as queued jobs** on separate `ai-worker` containers (queue `ai`), never inside an API
  request. Crawl workers and ai-workers scale separately (`--scale ai-worker=2`), and a slow LLM never holds
  up crawling. Retryable model errors (Ollama busy, timeouts, 5xx) use the Phase 1 backoff with jitter.
- **Cache by content hash** (table `model_cache`): the key is a hash of model + prompt version + input, so
  unchanged content is never embedded or sent to the LLM twice. A prompt's version is the hash of its
  template file (`scraper/ai/prompts/`), so editing a prompt invalidates only its own cached answers.
- **Cost:** every real call is stored with its tokens and time; `models usage` adds them up. Local models
  cost $0 in money; the report gives the compute time. Prices per million tokens can be set
  (`LLM_PRICE_*`) if a hosted model is used.
- **PostgreSQL + pgvector:** the `postgres` image is the same `postgres:16-alpine` as Phase 1 with pgvector
  0.8.0 compiled in, so the existing data volume keeps working.

`models check` output:

```
ok    Ollama reachable, 5 models installed
ok    both models installed
ok    bge-m3 returns 1024-dimensional vectors
...   job 05dd754be2db sent to queue 'ai', waiting for an ai-worker
ok    ran on c061bdf93e59 in 3.63 s (model called): {"dish": "Hummus", "ingredients": [...]}
```

Run again, the last line says `(from the cache)`: the same input is not sent to the model twice.

## Phase 2: chunking (Task 2)

Documents are cut along the structure Phase 1 already stored (headings, paragraphs, lists, tables), never
into fixed-length character pieces (`scraper/rag/chunking.py`). Two schemes are built for every document, so
the evaluation questions (Task 6) can compare them:

| Scheme | How | Limit |
|---|---|---|
| `sections` | structure-aware: one chunk per heading section (`Hummus > Ingredients`); a long section is cut between blocks; sections under 40 tokens are joined to the next small one | 400 tokens |
| `windows` | sentence-aware: sliding windows over whole sentences, list items and table rows inside a section, overlapping by about 30 tokens | 150 tokens |

Rules in both schemes:

- A table is cut only **between rows**, with its header repeated in every part; a list between items; a
  paragraph between sentences. A single row or sentence longer than the limit stays whole.
- **Selector fields are reused:** a `Recipe facts` chunk (servings, time, calories, diet, categories), and on
  RecipeRadar one chunk per recipe built from its fields (title, author, calories, quantity + ingredient),
  because its page blocks split every quantity from its ingredient.
- Every chunk stores its **document ID, version, source URL and heading path** (`chunks` table). The text
  given to the embedding model starts with the heading path, so "2 tablespoons" stays about hummus.
- Chunks belong to one document *version*: search will only use the chunks of each page's current version,
  so the old version's chunks stop being retrieved when a page changes.

Chunking runs as a job on the ai-workers, is idempotent, and covers the sites in `RAG_SITES` (not the test
sites). Since Task 3 it is part of the index job (`rag index`, next section); `rag chunk` only chunks:

```bash
docker compose exec api python -m scraper.admin rag index     # chunk + embed every current document
docker compose exec api python -m scraper.admin rag stats
```

| Site | Documents | `sections` chunks (avg / max tokens) | `windows` chunks (avg / max tokens) |
|---|---|---|---|
| Wikibooks | 525 | 3,010 (99 / 399) | 3,935 (79 / 217) |
| EatFresh | 557 | 2,748 (76 / 393) | 3,902 (55 / 150) |
| RecipeRadar | 120 | 1,200 (106 / 270) | 1,317 (98 / 150) |
| editable (demo) | 2 | 3 | 6 |

See a document's chunks: `GET /api/documents/{id}/chunks?scheme=sections` (or in Swagger, `/api/docs`).

**Phase 1 gaps:** none blocked Phase 2. Text is already stored as ordered blocks (headings, paragraphs,
lists, tables) per document version, which is what structure-aware chunking needs.

## Phase 2: embeddings and re-indexing (Task 3)

**Vector store: pgvector in the same PostgreSQL.** Every chunk row gets its vector (`chunks.embedding`,
`vector(1024)`, from `bge-m3`) and an HNSW index for cosine distance.

| | pgvector (chosen) | Qdrant (alternative) |
|---|---|---|
| Where the vectors live | next to the chunks, documents, versions and the full-text index | a second database, kept in sync by our code |
| Version filter ("current version of active pages only") | one SQL join, always exact | copy the version and page status into every point, update them on each re-crawl |
| Hybrid search (Task 4) | keyword and vector lists from the same tables, with the same version filter | keyword search stays in PostgreSQL, vectors in Qdrant: two stores to keep consistent |
| Consistency | chunk and vector written in one transaction | can drift if a write to one side fails |
| Speed | HNSW, ~3 ms per query in the database on 16k chunks | faster on many millions of vectors, quantization, sharding |
| Operations | nothing new (extension already in the image) | one more container, its own backups |

At this size (16k chunks, and far below a million at 10x) one store is simpler and exact; Qdrant would be the
choice for many millions of vectors.

**Index job** (`recipeai.ai.index_document`, on the ai-workers, `scraper/rag/indexing.py`): chunk the
version if needed, then embed the chunks that have no vector yet, 32 per request, through the model cache.
Each step is idempotent: a redelivered or retried job only finishes what is missing.

- **Cache by content hash:** the same text is never embedded twice: on a new version of a page, unchanged
  sections come from the cache and only the changed ones go to the model.
- **Retries and dead-letter queue (Phase 1, reused):** a retryable model error (Ollama stopped, busy,
  timeout) is retried with exponential backoff and jitter; after 4 retries, or an error a retry cannot fix,
  the job goes to the same dead-letter queue as failed crawl URLs, with the document version
  (`job = index`). The admin sends it back with `dlq retry ID`, `POST /dlq/{id}/retry` or the dashboard.
- **Model change:** a chunk whose vector comes from another embedding model counts as not embedded, so
  `rag index` re-embeds everything after `EMBED_MODEL` changes (same dimension; another size needs a new
  column).

**Re-indexing on change:** when a crawl stores a **new or changed version** of a page of a site in
`RAG_SITES`, the crawl job queues an index job for that version only. Nothing else is re-embedded. The old
version's chunks stay in the table (history, like the old document versions), but search joins on
`pages.current_document_id` and `status = 'active'`, so they are never retrieved; a removed page disappears
from the results the same way. If a worker dies between saving the version and queuing the job, `rag index`
finds the version without vectors and queues it.

```bash
docker compose exec api python -m scraper.admin rag index                       # what is missing
docker compose exec api python -m scraper.admin rag stats                       # "embedded" column
docker compose exec api python -m scraper.admin rag search "how much tahini in hummus" [--site S] [--scheme windows]
docker compose exec api python -m scraper.admin models usage                    # embedding calls, time, $0
```

**Results on the crawled data** (Mac M5, 24 GB, Ollama on the host, 1 ai-worker with 2 processes):

| | |
|---|---|
| Documents indexed | 1,204 (Wikibooks 525, EatFresh 557, RecipeRadar 120, editable 2) |
| Chunks with a vector | 16,121 of 16,121 (`sections` 6,961 + `windows` 9,160) |
| Full first indexing | about 4 minutes (66 chunks/s), no errors, no retries |
| Texts really sent to `bge-m3` | 12,054 (1.45 M tokens, 393 s of model time); the other ~4,000 chunks came from the cache (the same text in both schemes, or on several pages) |
| Cost | $0 (local model) |
| Vector search | ~3 ms per query in PostgreSQL (HNSW) |

**Re-indexing, live** (the editable demo site): `3 tablespoons tahini` changed to `5 tablespoons tahini
(extra creamy)` in `hummus.html`, then an incremental crawl of `editable`:

```
crawl:     hummus -> changed, version 5 stored, index job queued for that version only
ai-worker: document 1994 indexed: {'sections': 2, 'windows': 3} new chunks, 5 vectors (2 from the model, 3 from the cache)
rag search "how much tahini in hummus" --site editable
  1. 0.647  editable  Hummus  (v5)
     ... - 5 tablespoons tahini (extra creamy) - 1 lemon, juiced ...
```

Only the 2 chunks whose text changed were embedded; version 4's chunks are still stored but no longer
returned. Putting the file back made version 6: `5 vectors (0 from the model, 5 from the cache)`.

## Phase 2: hybrid search (Task 4)

Keyword search and vector search find different things, so both are run and their lists are fused
(`scraper/rag/hybrid.py`):

| | finds | misses |
|---|---|---|
| **Keyword** (`chunks.search_vector`, GIN index) | exact words, names, numbers: `tahini`, `bulgur`, `350 F`; stems (`chickpeas` = `chickpea`) | other words for the same thing |
| **Vector** (`chunks.embedding`, HNSW) | meaning: "vegan breakfast with oats" finds granola | rare exact words, names, numbers |

- **Keyword half:** PostgreSQL full-text search on each chunk; words in the heading path count more than
  words in the text. For questions it keeps chunks with *any* of the words (more matches rank higher),
  because a question like "how much tahini goes in hummus" rarely has all its words in one chunk.
- **Vector half:** the question's vector is made by an **ai-worker job** (`recipeai.ai.embed_query`), never
  inside the API request. The API first looks in the model cache (a question asked before costs one
  database read), otherwise queues the job and waits on a Redis list (BLPOP). If no ai-worker answers within
  `QUERY_EMBED_TIMEOUT_S` (20 s), the API answers **503** with the reason; the job message expires at the
  same time.
- **Fusion: Reciprocal Rank Fusion.** The two scores cannot be compared (text rank vs cosine similarity), so
  only positions are used: each chunk gets `score = Σ 1 / (60 + rank)` over the lists it is in (top 50 of
  each). A chunk high in both lists beats a chunk first in only one. k = 60 is the value from the original
  paper (Cormack et al., 2009). Every result keeps its keyword rank and vector rank, so the order can be
  explained.
- **Filters:** `site` (both lists), `scheme` (`sections` | `windows`), and `mode` (`keyword` or `vector`
  alone, for comparisons and the evaluation in Task 6). Only the current version of active pages is
  searched.

```bash
docker compose exec api python -m scraper.admin rag search "how much tahini goes in hummus" --site wikibooks
curl -s -G "localhost:8000/search/hybrid" -H "Authorization: Bearer $TOKEN" \
     --data-urlencode "q=how much tahini goes in hummus" -d site=wikibooks -d k=3
```

```
hybrid sections wikibooks 0.128 s
score   keyword  vector  chunk
0.0320  #3       #2      Hummus (Greek) > Recipe facts
0.0320  #2       #3      Hummus (Greek) > Notes, tips, and variations
0.0318  #1       #5      Hummus (Greek)
```

**Keyword vs vector vs hybrid on the crawled data** (top 3 chunks, `sections`, all sites):

| Question | Keyword | Vector | Hybrid |
|---|---|---|---|
| `tahini` | RecipeRadar recipes with tahini | EatFresh Goddess Dressing, Eggplant Salad, editable Hummus | RecipeRadar recipes with tahini |
| `sesame paste dip` | Wikibooks Artichoke Dip (the word "dip") | EatFresh Ranch Dip, Dunking Dip | EatFresh Green Beans with Sesame Sauce, Dunking Dip |
| `how long to bake banana bread` | Wikibooks Banana > Recipes, Baking Powder | Banana Oat Muffins, Banana Nut Muffins | 8 Desserts in 1 Pan > Banana bread, Banana Pancakes |
| `vegan breakfast with oats` | Oat Muffins, Breakfast Sludge, Vegan Cheese | Breakfast Scramble, Granola | Banana Oatmeal Breakfast Cookies, Oat Muffins |
| `what can I cook with chickpeas and spinach` | RecipeRadar chickpea pages | RecipeRadar chickpea pages | RecipeRadar chickpea pages (found by both) |

Hybrid usually puts first what both lists agree on ("banana bread" is a heading found by words *and*
meaning). Neither list connects "sesame paste" to *tahini* here: a limit of the embedding model on short
phrases, which the evaluation (Task 6) measures over 30 questions.

**Speed:** keyword 10–40 ms; vector 30–120 ms including the ai-worker round trip for a new question (about
0.4 s for the first question after the model is loaded); hybrid 40–70 ms; a cached question 0.09 s through
the API. **No ai-worker:** a new question gets 503 after 20 s, a question asked before still works.

## Phase 2: answers with citations (Task 5)

`POST /ask {"question": "...", "site": "wikibooks"}` answers from the crawled pages only, with a citation
after every fact (`scraper/rag/answer.py`, prompt in `scraper/ai/prompts/answer.txt`):

1. **Retrieve:** hybrid search (Task 4) gives the 6 best chunks (`ASK_K`) of the current versions. No chunk
   found: refusal, without calling the LLM.
2. **Prompt:** the chunks become numbered sources `[1]`..`[6]` with title, heading path and URL. The model
   (`qwen2.5:7b-instruct`, temperature 0, JSON output) must use only them, write `[n]` after every fact,
   list the numbers it used, combine several sources when the question needs it, and set `refused` when the
   sources do not contain the answer.
3. **Check the citations:** a `[n]` that points to no retrieved source is removed from the text and counted
   (`dropped_citations`). An answer with no valid citation left is not trusted: it becomes a refusal ("The
   sources do not contain the answer to this question."). A 7B model sometimes lists its sources but forgets
   the `[n]` in the text (seen live: `"¾ cup (175 g) tahini"` with no marker): the valid listed numbers are
   then added at the end.
4. **Reply:** the answer, `refused`, the **citations** (number, URL, version, heading path, excerpt), every
   retrieved **source** with its keyword and vector ranks, the model, prompt version, tokens and time.

**Where the work runs:** the API only stores the question (table `asks`) and queues the
`recipeai.ai.answer` job; an ai-worker retrieves, calls the LLM through the cache (same question + same
sources = stored answer, no model call), checks the citations, saves the result and pushes "done" to a Redis
list. The request waits on that list up to `ASK_WAIT_S` (60 s, or `?wait=`): **200** with the answer, or
**202** with the id, then `GET /ask/{id}`. Model errors are retried with the Phase 1 backoff; after the last
retry the question is `failed` and goes to the **dead-letter queue** (`job = answer`), from where an admin
can send it back. `mode=graph` answers 501 until the knowledge graph exists (Task 10).

```bash
docker compose exec api python -m scraper.admin rag ask "How much tahini goes in hummus?" --site wikibooks
```

```
Use ¾ cup (175 g) tahini [4].

[4] Hummus (Greek) > Ingredients (v1)
    https://en.wikibooks.org/wiki/Cookbook:Hummus_(Greek)

answered in 3.9 s by qwen2.5:7b-instruct, 1697+33 tokens
```

**Live questions** (qwen2.5:7b-instruct on the Mac, 6 sources each):

| Question | Result | Citations | LLM time |
|---|---|---|---|
| How much tahini goes in hummus? (wikibooks) | "Use ¾ cup (175 g) tahini [4]." | Hummus (Greek) > Ingredients | 3.9 s (again: from the cache) |
| How long should I soak bulgur for tabbouleh? | "Soak the bulgur for 15 minutes and drain [1]." | editable Tabbouleh | 4.3 s |
| What goes into falafel? | chickpeas, onions, garlic, parsley, cumin, salt | 3 RecipeRadar falafel recipes | 4.1 s |
| Compare the amount of tahini in the hummus recipes on different sites | 3 tablespoons [4] vs 120 ml [5] | editable Hummus, RecipeRadar Lemon Pepper Hummus | 4.0 s |
| How long do I bake banana oat muffins and at what temperature? | "15-18 minutes ..." (no temperature given) | EatFresh Banana Oat Muffins + a muffin page it did not need | 4.6 s |
| What wine should I serve with hummus? | **refused** | none | 2.5 s |

About 1,200–2,000 tokens in and 15–60 out per answer, 2.5–4.6 s of LLM time, $0. With no ai-worker
running, `POST /ask?wait=3` replied **202** (`queued`); once the worker was started again the question was
answered (`GET /ask/{id}` → `done`). Weak points seen: an extra citation that adds nothing (the muffin
answer), and a partial answer when a fact is missing from the sources (the temperature). The evaluation
(Task 6) measures correctness and refusals over 30 questions.

## Phase 2: evaluation (Task 6)

[`eval/questions.json`](eval/questions.json) holds **30 questions** with a reference answer and the source
pages that contain it, all checked by hand against the crawled pages:

| Kind | Count | Example |
|---|---|---|
| single fact | 10 | How much tahini goes into the Greek hummus recipe? |
| multi-source (two pages, often two sites) | 6 | Tahini in the Wikibooks Greek hummus vs Thick and Creamy Hummus on RecipeRadar? |
| multi-hop (recipe page → linked ingredient page) | 8 | African Salad II uses the leaves of a Nigerian plant: what is its scientific name? |
| listing | 2 | Which dipping sauces are suggested for pork gyoza? |
| unanswerable (must be refused) | 4 | What wine should I serve with hummus? |

```bash
docker compose exec api python -m scraper.evaluation run         # retrieval + answers + grading (~3 min)
docker compose exec api python -m scraper.evaluation retrieval   # retrieval only, no LLM
```

**How it is measured** (`scraper/evaluation.py`):

- **Retrieval, Recall@5:** for every answerable question, the share of its source pages found among the
  5 best chunks; for keyword, vector and hybrid search, each on both chunking schemes (Task 2).
- **Answers:** every question goes through the real answer job (`POST /ask` path, hybrid search, sections,
  6 sources). Grading: an unanswerable question is correct only if refused; a refused answerable question
  is wrong (a *false refusal*); the rest is graded against the reference by an **LLM judge**
  (`prompts/judge.txt`, also run as a job on the ai-workers): correct = 1, partial = 0.5, incorrect = 0.
- **Hand check:** 10 judged answers are read again by a person
  ([`eval/results/hand_check.md`](eval/results/hand_check.md)) to see how far the judge can be trusted.

**Results** (qwen2.5:7b-instruct + bge-m3, full report in [`eval/results/summary.md`](eval/results/summary.md)):

| Recall@5 | single fact | multi-source | multi-hop | listing | all |
|---|---|---|---|---|---|
| keyword / sections | 40% | 50% | 19% | 50% | 36% |
| vector / sections | 100% | 100% | 69% | 100% | 90% |
| hybrid / sections | 100% | 92% | 62% | 100% | 86% |
| keyword / windows | 70% | 50% | 31% | 50% | 52% |
| vector / windows | 100% | 100% | 75% | 100% | **92%** |
| hybrid / windows | 100% | 92% | 69% | 100% | 88% |

| Answers | Questions | Correct | Score | Refused | False refusals |
|---|---|---|---|---|---|
| single fact | 10 | 9 | 90% | 0 | 0 |
| multi-source | 6 | 3 | 50% | 1 | 1 |
| multi-hop | 8 | 3 | 38% | 4 | 4 |
| listing | 2 | 2 | 100% | 0 | 0 |
| unanswerable | 4 | 2 | 50% | 2 | – |
| **all** | 30 | 19 | **63%** | 7 | 5 |

7.7 s of LLM time per answer, about 1,600 tokens in and 45 out, 0 citations dropped, $0.

**What the numbers say:**

- **Keyword search alone is weak** (36%): the questions use other words than the pages ("how much rice"
  vs "risotto rice"), and long category lists push the right chunk down. Vector search finds almost every
  single-fact source; hybrid is slightly below vector here because the keyword list adds noise, but it
  helps for exact names (Task 4).
- **Windows beat sections a little** (88–92% vs 86–90%): a long section is one diluted vector, while
  overlapping windows give a small, focused chunk for each fact.
- **Multi-hop is the weak spot** (62–75% recall, 38% correct): the second page (e.g. the Utazi page for
  African Salad II) shares no words with the question, so it is rarely retrieved; the model then refuses
  (4 false refusals) or guesses (the mixed-spice answer listed coriander and cumin). This is what the
  knowledge graph (Tasks 7–10) should fix: follow the link from the recipe to the ingredient.
- **Refusals:** 2 of 4 unanswerable questions were refused. The saffron price question got an off-topic
  answer, and the gochujang shelf-life question got "Refrigerate any leftover portions", which is cited but
  does not answer the question.
- **Mixed sources:** for the risotto question the model took "355 ml Arborio rice" from a RecipeRadar page
  and gave it as the Wikibooks figure. Both pages were cited, so the citation check cannot catch this kind
  of error.
- **The judge agrees with the hand grade on 8 of 10 answers.** It was too strict once (Apple Pie I: the
  page itself says 2½ cups in the list and ½ cup in the method) and too lenient once (named the spice but not
  its two varieties). The judge's numbers are a good guide, not exact.

Two questions were corrected after the first run, and the change is kept in Git: s03 now says "the
Wikibooks basic risotto recipe" (several sites have one), and the m02 reference accepts both sugar
figures of the self-contradicting Apple Pie I page. The totals did not change.

## Phase 2: ontology (Task 7)

The knowledge graph is designed before it is filled: [`graph/ontology.md`](graph/ontology.md) fixes what it
may contain, and [`scraper/graph/ontology.py`](scraper/graph/ontology.py) checks every extraction against it.

- **6 node types:** Recipe, Ingredient, Region, Technique, Equipment, Diet.
- **10 edge types**, each with the node types it may connect: USES (with quantity, unit, preparation),
  PRODUCES, FROM_REGION, USES_TECHNIQUE, NEEDS_EQUIPMENT, SUITS_DIET, MADE_FROM, VARIANT_OF, ORIGINATES_IN,
  and LINKS_TO, built from the Phase 1 link table instead of the LLM.
- **Identity rules:** a Recipe is its page (URL; on RecipeRadar the recipe's own source URL); every other
  node is (type, normalized name): lowercase, last word singular (`Chickpeas` → `chickpea`). Other names
  are aliases (utazi / arokeke); variants and products stay separate nodes (Ceylon cinnamon VARIANT_OF
  cinnamon, tahini MADE_FROM sesame seed).
- **Provenance:** every node and edge keeps the chunk, document version, URL and a quote it was found in;
  a quote that is not in the chunk is rejected as invented.
- **Tables:** `kg_node` (unique per type and key), `kg_alias`, `kg_edge` (one per source, target and
  type; indexed on both ends for `WITH RECURSIVE` traversal), `kg_evidence` (deleted with its chunk).

Every multi-hop question of the evaluation is one or two hops in this ontology (table in the document),
e.g. `Baba Ganoush -USES-> paprika -ORIGINATES_IN-> Hungary`.

**Trial:** the extraction prompt ([`prompts/extract.txt`](scraper/ai/prompts/extract.txt)) was run with
qwen2.5:7b-instruct on 8 real chunks of the three sites: 51 nodes and 39 edges kept, including the multi-hop
facts (utazi's scientific name and alias, paprika → Hungary). The first versions lost whole nodes over one
misplaced detail, so the validator now drops a bad property or alias alone and keeps the node and its
edges. Every drop is listed with its reason (invented recipes, wrong edge directions, invented edge types,
quantities on the node). Extraction takes 3–60 s per chunk, which shapes Task 8 (only useful `sections`
chunks).

## Phase 2: graph extraction (Task 8)

The ai-workers fill the knowledge graph from the `sections` chunks of the current page versions
([`scraper/graph/extract.py`](scraper/graph/extract.py), [`scraper/graph/store.py`](scraper/graph/store.py)).
One job per document (`recipeai.ai.extract_document`) goes through its chunks one by one:

1. **Is the chunk worth a model call?** Skipped: references, links, galleries, recipe lists, tips,
   storage, warnings, chunks under 8 tokens, Wikibooks category pages and pages about equipment,
   techniques, units or cuisines, and the cooking steps (Procedure, Directions). A trial on 73 chunks
   showed the steps were the slowest chunks (about 40 s) and mostly repeated the ingredient list (79 of
   their 96 edges were USES, only 3 techniques). That leaves 4,715 of the 6,961 chunks.
2. **Which recipe is it about?** Wikibooks: the page if it is a recipe, none on an ingredient page;
   EatFresh: the page; RecipeRadar: the recipe under its heading, identified by its own source URL.
3. **Ask the model** with [`prompts/extract.txt`](scraper/ai/prompts/extract.txt) (JSON mode, through the
   model cache), and **validate** the reply against the ontology (Task 7).
4. **Save at once, in one transaction:** nodes found or created by identity (a known alias finds its
   node), aliases, edges (one per source, target and type; properties merged, stored values win), one
   evidence row per node and edge (chunk, version, URL, quote, model, prompt version), and a
   `kg_extraction` row with the counts, what was dropped and why, time and tokens.

The `kg_extraction` row makes the run **resumable**: a chunk already done with the current prompt is never
sent again, so a retried job, a restarted worker or a second `graph extract` continues where it stopped.
Saving a chunk again replaces its evidence instead of doubling it. A model error is retried with backoff;
after the last retry the document goes to the dead-letter queue (job `extract`), from where `dlq retry`
queues it again. A reply that is not JSON is recorded (`bad_json`) and not retried: the cache would give
the same answer.

```bash
docker compose exec api python -m scraper.admin graph extract [--site S] [--doc ID ...] [--limit N]
docker compose exec api python -m scraper.admin graph stats          # progress, nodes / edges per type, drops
docker compose exec api python -m scraper.admin graph node "utazi"   # a node, its aliases, edges and pages
```

**Speed.** qwen2.5:7b-instruct on the host writes about 1,550 tokens a minute; a chunk takes about 30 s and
two run at a time, so about 4 chunks a minute. Four jobs at a time were tried and gave the same throughput
(Ollama answers one request at a time), so `AI_CONCURRENCY` stays at 2.

**A check added after the run.** In long ingredient lists the model sometimes slips by one line: in a
RecipeRadar "Baked Chicken Breasts" it gave butter the salt's amount, salt the pepper's, and so on. Each
quote was really in the chunk, so the validator accepted it. Now the quote of a `USES` / `PRODUCES` edge
must name its ingredient (the last word of its name or of an alias). If it does not, the edge takes the
one line of the chunk that names the ingredient, without the amount (it came from the wrong line); with
no such line the edge is dropped. `graph recheck` applies a rule change to the chunks already done from
the model cache, with no model call (about 5 minutes for all of them), and saving a chunk again now
deletes the edges and nodes that no chunk proves any more.

```bash
docker compose exec api python -m scraper.admin graph recheck [--site S] [--doc ID ...]
```

### Results of the full run

4,698 chunks from 1,159 documents: 59 hours of model time, about 30 hours on the clock with two jobs at a
time (over two nights and a day), 4.3 M input and 2.7 M output tokens, cost 0 (local model). Only 1 reply
was not JSON.

| Site | Chunks | s / chunk | Nodes said | Edges kept | Dropped |
|---|---:|---:|---:|---:|---:|
| Wikibooks | 1,791 | 28 | 8,903 | 5,147 | 7,390 |
| EatFresh | 1,705 | 36 | 12,144 | 9,835 | 5,518 |
| RecipeRadar | 1,200 | 85 | 14,538 | 10,589 | 18,422 |
| test site | 2 | 56 | 12 | 10 | 0 |

The graph: **6,619 nodes** (Ingredient 3,609, Recipe 2,047, Equipment 415, Technique 305, Region 159,
Diet 84; 115 aliases) and **23,866 edges** (USES 17,810, NEEDS_EQUIPMENT 3,808, SUITS_DIET 1,824,
FROM_REGION 120, MADE_FROM 97, USES_TECHNIQUE 78, ORIGINATES_IN 60, VARIANT_OF 38, PRODUCES 31), with
61,178 evidence rows. "Nodes said" and "edges kept" count each chunk's own mentions; the graph has fewer
because the same tahini or oven is one node.

Most drops are details, not facts: a quantity or unit written on the ingredient node instead of the edge
(16,266, the amount is on the edge too), descriptions that are not descriptions (2,118). The new check
moved 2,540 edges to their own line and dropped 759.

**The multi-hop paths of the evaluation** (graph/ontology.md): h02 (African Salad II → utazi
{*Gongronema latifolium*}), h04 (Baba Ganoush → paprika → Hungary) and h06 (Atama Soup → mudu palm fruits
{*Elaeis guineensis*}) are complete. h01, h03 and h05 have the first hop only: the Self-rising Flour
recipe came back as `MADE_FROM` from the recipe (rejected), and no `VARIANT_OF` of cinnamon or
`MADE_FROM` of mixed spice was found. h07 has the second hop (Apple Pie II → McIntosh apples {4}); its
`LINKS_TO` edge comes from the links table (added in Task 9, below). h08's sour cream is in the "Notes, tips, and
variations" section, which is skipped.

**Known limits.**
- The model mixes up neighbouring facts outside ingredient lists too (`garlic -MADE_FROM-> tahini`), which
  the line check does not cover.
- A few ingredient-page descriptions are ingredient lines ("2 tablespoons Tahini or more, to taste").
- Two Wikibooks ingredient pages, Egg and Tea (17 chunks), are in the dead-letter queue: on one chunk of
  each the model never stops writing (still running after 15 minutes).
- Merging names of one thing (Somali / Somalia, palm fruits / mudu palm fruits) is Task 9, below.

## Phase 2: entity resolution and graph updates (Task 9)

**Entity resolution** ([`scraper/graph/resolve.py`](scraper/graph/resolve.py)) merges the nodes that name
one thing: "cornstarch" and "corn starch", "Grated Cheddar Cheese" and "cheddar cheese", "Mexican cuisine"
and "Mexico", "broiled" and "broiling". Recipes are never merged (their identity is their page).

| Step | What it merges | Example |
|---|---|---|
| spelling | the same name without accents, punctuation and spaces, every word singular | crème fraîche / creme fraiche |
| generic | a name plus a generic word; for regions, people and cuisine names to the place | vegan cuisine -> vegan, Nigerian -> Nigeria |
| preparation | an ingredient plus preparation words; the words go to the recipe's `USES` edge | Grated nutmeg -> nutmeg {preparation: grated} |
| model | close names (bge-m3 vectors of the names, cosine >= 0.85, stored in `kg_node.embedding`), when the model **and** a word check agree | Allspice ground / ground allspice |

The word check is there because the local 7B model alone says "the same" far too often: in a dry run it
accepted 478 of 605 close pairs, among them canned chicken / canned beef and celery salt / celery seed.
With both checks 163 passed. A pair where one name is the other plus words (onion / red onion) is never
merged: a more specific name is another thing.

A merge is one transaction: the edges move to the kept node (an edge both had keeps both evidence rows),
evidence and aliases move, the merged name becomes an alias (`source = resolved`, so a later extraction
of that name lands on the kept node), and a `kg_merge` row records the method, cosine and reason. The
model's answers go through the cache: a second run asks nothing again and merges nothing new.

**Result:** 363 merges and 4 regions renamed in 2 minutes (the model's 605 answers had been cached by the
dry run, about 10 minutes): non-recipe nodes 4,572 -> 4,209, aliases 115 -> 482. 20 random merges checked
by hand: **19 correct** ([`graph/merges.md`](graph/merges.md)); the wrong one is "South(east) Asia" ->
Southeast Asia, and the check also found vanillin -> vanilla.

**LINKS_TO edges** ([`scraper/graph/links.py`](scraper/graph/links.py)) come from the Phase 1 links table,
without the model: a recipe page linking to another recipe page or to a Wikibooks ingredient page. Their
evidence is the chunk holding the link text. 1,898 edges (38 to recipes, 1,860 to ingredient pages);
they complete h07: Apple Pie I -LINKS_TO-> Apple Pie II -USES-> McIntosh apples {4}.

**New page versions.** The graph follows the crawler:

1. a re-crawl saves a new version; its index job (Task 3) chunks and embeds it, then queues its
   extraction job;
2. the new version's chunks are extracted; on an edge both versions have, the new amount wins;
3. when every chunk is done, the older versions' evidence and `kg_extraction` rows are deleted, edges and
   nodes no version proves any more go, and the page's `LINKS_TO` edges are rebuilt. Until then the old
   facts stay, so a question never finds the recipe empty.

Live, on the editable demo site: "3 tablespoons tahini" changed to 5 and the garlic line replaced by
"1 teaspoon ground cumin", then an incremental crawl. One minute later the graph had
`Hummus -USES-> tahini {5 tablespoon}` and `-USES-> cumin`, no garlic edge, and all of the recipe's
evidence on the new version (the page was then restored the same way).

```bash
docker compose exec api python -m scraper.admin graph resolve --dry-run   # what would be merged, and why
docker compose exec api python -m scraper.admin graph resolve             # merge
docker compose exec api python -m scraper.admin graph merges --sample 20  # random merges, to check by hand
docker compose exec api python -m scraper.admin graph links               # LINKS_TO from the links table
```

New entities from later crawls are merged by running `graph resolve` again: it looks at every pair
again, but the pairs already decided come from the cache, so only new names are sent to the model.

## Phase 2: graph answers (Task 10)

A GraphRAG answer ([`scraper/graph/retrieve.py`](scraper/graph/retrieve.py),
[`scraper/graph/answer.py`](scraper/graph/answer.py)) is built from the facts of the graph around what the
question names, plus the three best passages of hybrid search:

1. **Seeds.** The recipes the question names, matched word for word, also without the part in brackets
   ("Canjeero" finds "Canjeero (Somali Pancake)"). When several recipes have the name (ten "Hummus"), a site
   the question names (Wikibooks, EatFresh, RecipeRadar) and then the pages hybrid search ranks first
   choose two. Other names in the question that are ingredients, regions or diets (tahini, Nigeria,
   vegan) are "mentioned"; they are the seeds when no recipe is named.
2. **Walk.** One SQL `WITH RECURSIVE` query goes up to 2 edges from the seeds, both ways. Edges that many
   recipes share (`USES`, `NEEDS_EQUIPMENT`, `LINKS_TO`, ...) are only followed backwards on the first
   step: from cinnamon to its varieties, not to the 300 other recipes that use cinnamon.
3. **Facts.** Every edge reached becomes a sentence with its evidence: "Apple Pie II uses 4 McIntosh
   apples", page, version and quote. Node properties too ("utazi: scientific name Gongronema
   latifolium"), cited from a chunk of the node that holds the value (the Utazi page, not a recipe that
   mentions utazi).
4. **Ranking.** Distance, the names and words of the question, and the cosine between the fact and the
   question (bge-m3) score each fact; the best 40 are kept, and up to a third of the places are kept for
   facts two edges away. Without that reserve, "8 Desserts in 1 Pan" and its 40 ingredients filled every
   place and the blend's own spices (two edges away) ranked 81st.
5. **Answer.** Facts and passages are numbered sources in one prompt
   ([`graph_answer.txt`](scraper/ai/prompts/graph_answer.txt)), with the same rules and the same
   citation check as the RAG answers (Task 5). A cited fact points to the chunk it was extracted from.
   Nothing found means a refusal without a model call.

Retrieval takes 0.3–3 s (embedding the fact sentences, cached), the answer 4–9 s of LLM time, about
3,300 tokens in.

**First results** (an informal check; the measured comparison with RAG is Task 12). The 8 multi-hop
questions of the evaluation, where RAG answered 3 correctly:

| | Graph answer | |
|---|---|---|
| h01 | refused | ✗ the self-rising flour recipe's ingredients were extracted as `MADE_FROM` and rejected (14 such edges in 6 chunks) |
| h02 | utazi, *Gongronema latifolium* | ✓ |
| h03 | Ceylon and cassia | ✓ |
| h04 | paprika, Hungary | ✓ |
| h05 | allspice, cinnamon, nutmeg | ✓ (8 Desserts in 1 Pan -LINKS_TO-> Homemade Mixed Spice -USES-> ...) |
| h06 | *Elaeis guineensis* | ✓ |
| h07 | 4 McIntosh apples | ✓ (Apple Pie I -LINKS_TO-> Apple Pie II -USES-> McIntosh apples) |
| h08 | lactic-acid bacteria | ✓ |

On other kinds of question: s01 (175 g tahini), l01 (the gyoza dipping sauces, from a passage) and u01
(wine with hummus: refused) are right. m01 is wrong: the extraction missed the tahini line of the Greek
hummus recipe, the passages did not hold it either, and the model wrote "3 tablespoons" with citations to
other facts. The citation check only checks that a cited source exists, not that it says the number.

```bash
docker compose exec api python -m scraper.admin graph ask "Where does the grain in Canjeero come from?"
curl -X POST localhost:8000/ask -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"question": "Which bacteria ferment the dairy product in Artichoke Dip with Parmesan?", "mode": "graph"}'
```

`graph ask` prints the recipes and names found, the facts with their distance and score, the answer and
its citations. Through the API the question is answered by an ai-worker job, like a RAG question.

## Phase 2: Ask page and graph view (Task 11)

**Ask** (`/ask`): a question is answered by **RAG**, **GraphRAG**, or **both side by side** (two questions
queued at once, one per mode). The page posts with `wait=0`, puts the question ids in the URL
(`/ask?ask=id1,id2`, so an answer can be reloaded or shared) and polls `GET /ask/{id}` every 1.5 s until both
are done; the answers are made by the ai-workers, never in the request.

- the answer, with every `[n]` a link to its citation (section, excerpt, link to the stored page version
  and to the source URL);
- model, LLM time, tokens, cache hit, citations removed by the check;
- every source the model was given: for GraphRAG the **graph facts** (sentence, edges away from the
  recipe, what the page says, a "graph" link to the fact's node) and the passages with their keyword and
  vector ranks; the cited ones are highlighted.

![Ask page: RAG and GraphRAG side by side](docs/images/p2-ask.png)

**Graph** (`/graph`): find a node (name, alias), then see its neighbours drawn with
[Cytoscape.js](https://js.cytoscape.org/): rings by distance, colours by node type, edge labels with the
amounts ("USES 1 kg") when there are few enough edges to read. 1–3 edges away; by default shared edges
(`USES`, ...) are followed backwards only on the first step, as in graph answers, so a recipe shows its
ingredients and their pages, not every other recipe with salt (a checkbox walks them all). At most 150
nodes, closest first; the page says how many were reached. Click a node: its properties, aliases, the
pages it was found on, a link to its recipe page; click an edge: the sentence of the page it was extracted
from, with a link to that page version; double-click a node to center on it. A recipe's document page links
to its node.

![Graph view: Atama Soup, one edge away](docs/images/p2-graph.png)

`GET /graph/nodes/{id}/neighbors` is one `WITH RECURSIVE` query (`UNION` keeps one row per node and
distance, so a hub reached by many paths stays one row); on the full graph it takes under 0.03 s even from
salt (about 3,000 nodes reached at 2 edges). Cytoscape.js is loaded only by the graph page (code splitting:
the rest of the UI stays at 200 kB).

Checked in a real browser (headless Chromium from the worker image): a question in both modes, a fact's
"graph" link, a node search, depth 2 around Apple Pie I (70 nodes, 103 edges), a recipe page's graph link;
no console errors.

## Phase 2: RAG vs GraphRAG, and the bonuses (Task 12)

`python -m scraper.evaluation compare` asks the 30 evaluation questions (Task 6) to four systems through
the real answer jobs, and grades every answer with the same LLM judge. Full report:
[`eval/results/comparison.md`](eval/results/comparison.md) (every question, every answer where the systems
disagree); the run as JSON next to it.

| System | How the sources are chosen |
|---|---|
| RAG | hybrid search (keyword + vector, RRF), best 6 chunks |
| RAG + rerank | hybrid search's best 30 chunks, re-ordered by a cross-encoder, best 6 |
| GraphRAG | graph facts up to 2 edges from the recipes the question names (Task 10) + hybrid's best 3 passages |
| GraphRAG + rerank | the same, the passages (and the pages that pick between recipes of one name) re-ranked |

**Answers** (score: correct = 1, partial = 0.5; the judge's grades corrected by hand where they were wrong,
[`comparison_hand_check.md`](eval/results/comparison_hand_check.md)):

| Category | Questions | RAG | RAG + rerank | GraphRAG | GraphRAG + rerank |
|---|---|---|---|---|---|
| single fact | 10 | 90% | 100% | 100% | 90% |
| multi-source | 6 | 42% | 92% | 50% | 92% |
| multi-hop | 8 | 31% | 50% | **88%** | **88%** |
| listing | 2 | 100% | 100% | 100% | 100% |
| unanswerable (refused) | 4 | 50% | 50% | 50% | 50% |
| **all** | 30 | **60%** | **78%** | **80%** | **85%** |

| | RAG | RAG + rerank | GraphRAG | GraphRAG + rerank |
|---|---|---|---|---|
| Source pages given to the LLM | 88% | 96% | 98% | 100% |
| False refusals (of 26 answerable) | 5 | 2 | 2 | 1 |
| LLM time per answer | 7.7 s | 6.5 s | 10.2 s | 8.5 s |
| Tokens in / out per answer | 1,574 / 46 | 1,238 / 48 | 3,244 / 53 | 2,993 / 49 |

The judge was too lenient on 4 of the 44 answers read again by hand (it never was too strict); with its
own grades the totals are 63%, 80%, 80% and 87%: the same order. RAG scores 63% by the judge, as in Task 6.

**What the comparison shows:**

- **GraphRAG answers the multi-hop questions** (31% → 88%). The second page (the utazi page for African
  Salad II, the Mixed spice recipe for 8 Desserts in 1 Pan, Apple Pie II for Apple Pie I) shares no words
  with the question, so search rarely finds it; the graph reaches it in two edges. Re-ranking helps RAG
  here only a little (50%): the right chunk must first be among search's 30 candidates.
- **Re-ranking fixes the multi-source questions** (42–50% → 92%) and most false refusals: with two recipes
  named, the right chunk of one of them is often below hybrid's 6th place (m01: RAG refused); the
  cross-encoder, reading the question with each chunk, brings it up.
- **GraphRAG costs about twice the input tokens** (40 facts + 3 passages) and 1–3 s more per answer, on
  top of building the graph once (Task 8).
- **Where GraphRAG loses:** a fact the extraction missed is a fact it does not have. m01 without
  re-ranking: the tahini line of the Greek hummus was not extracted and the passages did not hold it, so
  the model wrote "3 tablespoons". h01 is refused by all four: the self-rising flour recipe's ingredients
  were rejected by the validator (labelled `MADE_FROM`), and search does not find that page either.
- **Mixed sources stay a weak point:** s03 (Wikibooks risotto) is answered with RecipeRadar's "355 ml
  Arborio rice" by RAG and by GraphRAG + rerank: both pages are cited, so the citation check cannot catch it.
- **Unanswerable questions:** all systems refuse the same 2 of 4 (u01, u02) and answer the other two
  with something off-topic but cited: the refusal depends on the model, not on retrieval.

**Recommended setting:** GraphRAG + rerank (85%); re-ranking is now on by default for both modes. RAG +
rerank is the cheaper choice (78% with 1,238 tokens instead of 2,993).

### Bonus: re-ranking

A cross-encoder ([`scraper/ai/rerank.py`](scraper/ai/rerank.py), [`scraper/rag/rerank.py`](scraper/rag/rerank.py))
reads the question and a chunk together and scores how well the chunk answers it, which neither keyword
search (shared words) nor vector search (two separate vectors) does. It is too slow to read every chunk,
so it re-orders hybrid search's best 30 (`RERANK_CANDIDATES`). It sits behind the same model interface
(`Reranker` next to `ChatModel` and `EmbeddingModel`, with a fake for the tests) and runs on the ai-worker
inside the answer job. Ollama has no re-ranking API, so it runs on the CPU with ONNX
([fastembed](https://github.com/qdrant/fastembed)); the model files are downloaded once into the
`model-cache` volume. A question is re-ranked unless it says `"rerank": false` (`ASK_RERANK`); the Ask page
has a checkbox, and each source shows its re-rank score.

Three cross-encoders were measured on the 26 answerable questions (Recall@5 = share of the source pages in
the 5 best chunks):

| Re-ranker | sections | windows | multi-hop (sections) | time for 26 × 30 chunks |
|---|---|---|---|---|
| none (hybrid) | 86% | 88% | 62% | - |
| **ms-marco-MiniLM-L-6-v2** (90 MB, chosen) | **94%** | **96%** | 81% | 60 s |
| bge-reranker-base | 90% | 90% | 75% | 178 s |
| bge-reranker-v2-m3 (int8) | 92% | 92% | 88% | 276 s |

The smallest model is the best here and the fastest (about 0.1 s per question on the CPU); the
differences are one or two questions, so on another question set the order could change. Scores are not
cached: computing 30 of them is faster than looking 30 pairs up.

### Bonus: edges from the links table

`LINKS_TO` edges (Task 9, [`scraper/graph/links.py`](scraper/graph/links.py)) come from the Phase 1 links
table: 1,898 links from a recipe page to another recipe or to a Wikibooks ingredient page, each with the
chunk holding the link text as evidence, rebuilt when a page gets a new version. They are what answers
h05 and h07: 8 Desserts in 1 Pan -LINKS_TO-> Homemade Mixed Spice -USES-> allspice, cinnamon, nutmeg, and
Apple Pie I -LINKS_TO-> Apple Pie II -USES-> 4 McIntosh apples. Without them, neither page is reachable
from the question's recipe (both GraphRAG systems answer h07; RAG does not).

```bash
docker compose exec api python -m scraper.evaluation compare     # about 25 min: 4 x 30 answers + judge
```

## Phase 2 deliverables

| Deliverable | Where |
|---|---|
| Report (Phase 1 and Phase 2) | [`docs/report.pdf`](docs/report.pdf); the Phase 1 report as submitted is kept under the tag [`phase-1`](../../tree/phase-1) |
| Evaluation | [`eval/questions.json`](eval/questions.json) (30 questions), [`eval/results/`](eval/results/): `summary.md`, `hand_check.md`, `comparison.md`, `comparison_hand_check.md`, the raw runs as JSON |
| Ontology | [`graph/ontology.md`](graph/ontology.md); entity resolution checked by hand: [`graph/merges.md`](graph/merges.md) |
| Prompt templates | [`scraper/ai/prompts/`](scraper/ai/prompts/): `answer.txt`, `graph_answer.txt`, `extract.txt`, `resolve.txt`, `judge.txt`, `ai_check.txt` |
| Database dump | made by [`scripts/dump_db.sh`](scripts/dump_db.sh); submitted with the assignment (268 MB, not in Git) |
| Demo video | [`docs/video/recipeai-demo.mp4`](docs/video/recipeai-demo.mp4): Phase 1 and Phase 2, with captions, about 4 minutes |

**Database dump.** Every table (pages, versions, chunks with their vectors, the knowledge graph, questions,
model cache), in PostgreSQL's custom format; the login accounts are left out.

```bash
sh scripts/dump_db.sh                     # -> dumps/recipeai-phase2.dump
# restore into a fresh `docker compose up -d` (the postgres image has pgvector):
docker compose exec -T postgres pg_restore -U scraper -d scraper --clean --if-exists --no-owner \
    < dumps/recipeai-phase2.dump
```

**Demo video** ([`docs/video/recipeai-demo.mp4`](docs/video/recipeai-demo.mp4)). Phase 1: the dashboard, an
admin starting a crawl of the local test site, the dead-letter queue, search, a document and its versions, the
API docs. Phase 2: a single-fact and a multi-source question with citations, a multi-hop question answered by
RAG and GraphRAG side by side, the graph view, a refusal, a changed page updating the answer (local test page
edited, re-crawled, re-indexed, answered again), the evaluation results.

## Configuration

All settings come from environment variables (`scraper/settings.py`). `docker-compose.yml`
passes them to the containers from `.env`; see [`.env.example`](.env.example) for the full list.
No secrets are committed; `.env` is in `.gitignore`.

## Tests and CI

```bash
pip install -r requirements-dev.txt     # Python 3.12
ruff check .                            # linter
pytest -v                               # unit tests (PostgreSQL tests are skipped...)
TEST_DATABASE_URL=postgresql://scraper:scraper@localhost:5433/scraper_test pytest   # ...unless a database is given
```

Or without a local Python:

```bash
docker run --rm -v "$PWD":/app -w /app python:3.12-slim \
  sh -c "pip install -q -r requirements-dev.txt && ruff check . && pytest -q"
```

The unit tests read saved files in [`tests/fixtures/`](tests/fixtures/) and never use the network:

| Test file | What it covers | Saved files used |
|---|---|---|
| `test_urls.py` | URL normalization (case, ports, fragments, dot segments, percent-encoding, tracking parameters, relative links) and domain scope | none |
| `test_robots.py` | robots.txt rules, wildcards, Crawl-delay, RFC 9309 handling of 4xx/5xx/network errors | real robots.txt files |
| `test_cleaning.py` | removal of scripts, styles, navigation, footers, ads and hidden elements; headings, paragraphs, lists and tables kept in order | real recipe pages (Wikibooks, Food Hero, TheMealDB) and a page full of boilerplate |
| `test_change_detection.py` | content hash ignores boilerplate changes but catches content edits; new / changed / unchanged / 304 / removed | the Wikibooks page, edited in the test |
| `test_sites.py` | site rules: what is followed, what is a document, pagination depth, generated seeds, link extraction | Wikibooks category page, EatFresh listing page |
| `test_fetcher.py` | HTTP fetcher: statuses, redirects, conditional requests, retryable vs permanent errors, size limit | fake network |
| `test_backoff.py` | exponential backoff, jitter, cap, `Retry-After` (seconds and dates) | none |
| `test_politeness.py` | rate limit shared by 8 workers (and real threads), per-host limits, burst, Crawl-delay; robots.txt fetched once for all workers | Wikibooks robots.txt |
| `test_crawler.py` | the whole pipeline on a fake site: robots, seen-set shared by two workers, depth, budget, re-crawl (304 / changed / removed), duplicates, retries | fake site |
| `test_jobs.py` | PostgreSQL bookkeeping is idempotent: duplicate rows, duplicate deliveries, killed workers, one dead-letter entry per URL, crawl completion, retry from the dead-letter queue | real PostgreSQL |
| `test_tasks.py` | the Celery task: whole crawl, duplicate delivery skipped, killed worker's job repaired, 429 retried after `Retry-After`, dead-letter queue after 4 attempts | real PostgreSQL, fake site |
| `test_autoscaler.py` | worker count from queue length, cooldown before scaling down, RabbitMQ API call | none |
| `test_schema.py` | real cleaned pages are valid; missing title, no blocks, bad URL, bad version, wrong hash, unknown fields and bad blocks are rejected with a reason | real pages |
| `test_extract.py` | site fields on saved pages: EatFresh, Wikibooks recipe (infobox + sections), RecipeRadar (10 recipes per page) | real pages |
| `test_auth.py` | password hashes (salted, constant-time check), tokens (expired, other secret, forged role), roles | none (+ real PostgreSQL for accounts) |
| `test_api.py` | every endpoint: 401 without token, 403 for viewers on admin endpoints, crawls, raw pages, document filters and pages, versions, search (stems, ranking, phrases, exclusions, site filter, safe snippets, GIN index used), dead-letter retry, OpenAPI | real PostgreSQL |
| `test_db_init.py` | an older database gets the full-text column at startup; accounts come from the environment | real PostgreSQL |
| `test_storage.py` | PostgreSQL storage: raw HTML, fetches, versions, removed and returning pages, tables, links, raw HTML stored once, recording twice is idempotent, rejected documents, unlinked deleted pages found | real PostgreSQL, fake site |

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs on every push:
**lint** (ruff), **test** (pytest, with a PostgreSQL service) and **ui** (unit tests, TypeScript check,
production build) in parallel, then **build**
(`docker compose build`, all images) when all three pass.

## Project layout

```
docker-compose.yml        all containers; `--scale worker=N`
docker/Dockerfile         images: app (API, scheduler, test server), worker (headless Chromium), autoscaler,
                          postgres (+ pgvector), ui
.env.example              every setting, with safe placeholder values
config/sites.yaml         per-site crawl rules
scraper/settings.py       settings from environment variables
scraper/sites.py          loads and validates config/sites.yaml
scraper/urls.py           URL normalization and domain scope
scraper/robots.py         robots.txt policy (RFC 9309, Protego) + cache shared in Redis
scraper/ratelimit.py      per-domain rate limit shared by all workers (GCRA in Redis)
scraper/fetcher.py        plain HTTP and headless-browser fetchers, error classification
scraper/backoff.py        exponential backoff with jitter, Retry-After
scraper/links.py          link extraction (URL + link text)
scraper/frontier.py       shared seen-set, depth and page budget
scraper/cleaning.py       HTML -> ordered content blocks + content hash
scraper/change.py         change detection (content hash, ETag / Last-Modified)
scraper/state.py          per-page state in Redis (single-process debug command only)
scraper/crawler.py        the pipeline for one URL, and retries
scraper/crawl.py          single-process crawl command (debugging)
scraper/db/               PostgreSQL tables and setup
scraper/jobs.py           idempotent crawl bookkeeping and the dead-letter queue (crawl and model jobs)
scraper/storage.py        pages, fetches, raw HTML, document versions, tables, links (PostgreSQL)
scraper/schema.py         document schema (Pydantic)
scraper/extract.py        site-specific fields with selectors
scraper/control.py        start a crawl, retry a dead letter, queue length, active workers
scraper/admin.py          admin command line
scraper/autoscaler.py     bonus: scale workers on queue length
testserver/               local test site: benchmark pages and failures on demand
scripts/                  kill-worker demo, scaling benchmark, sample export, UI browser check; Phase 2:
                          database dump
sample-data/              exported documents (deliverable)
scraper/auth.py           API accounts: scrypt password hashes, JWT tokens, roles
scraper/search.py         full-text search (PostgreSQL tsvector + GIN index), safe snippets
scraper/api/              FastAPI app: main.py, deps.py (login + roles), schemas.py, routes/ (one file per area)
ui/                       web UI (React + TypeScript + Vite): src/pages (Login, Dashboard, Search, Documents,
                          DocumentPage, Ask, Graph), src/components/GraphView.tsx (Cytoscape.js), src/graph.ts,
                          src/api.ts (API client), nginx.conf (serves the UI, forwards /api)
scraper/worker/           Celery app, crawl task, per-worker context and heartbeats; ai_tasks.py: model jobs
scraper/rag/              Phase 2 retrieval: chunking.py (two chunking schemes), store.py (chunks and vectors in
                          PostgreSQL), indexing.py (chunk + embed one version), vector.py, keyword.py,
                          query.py (question vector via an ai-worker job), hybrid.py (RRF fusion), rerank.py
                          (cross-encoder re-ranking),
                          answer.py (prompt, citation check, refusal), asks.py (stored questions, answer job)
scraper/evaluation.py     Phase 2 evaluation: Recall@5, answers graded by rules + LLM judge, reports
scraper/graph/            Phase 2 knowledge graph: ontology.py (types, identity keys, extraction check),
                          extract.py (which chunks, extraction job), store.py (saving, merging, stats,
                          lookup), resolve.py (entity resolution), links.py (LINKS_TO, new versions),
                          retrieve.py (seeds, 2-hop walk, ranked facts), answer.py (GraphRAG answers),
                          view.py (node search, neighbors for the API and the graph view)
graph/ontology.md         the ontology: node and edge types, identity rules, provenance, trial on real chunks
graph/merges.md           entity resolution: 20 merges checked by hand
docs/                     report.pdf (Phase 1 and Phase 2), images, video/recipeai-demo.mp4
eval/                     questions.json (30 questions with references), results/ (summary, hand check, raw run)
scraper/ai/               Phase 2 model interface: base.py (interface), ollama.py, fake.py (tests), factory.py,
                          cache.py (content-hash cache + cost), prompts.py and prompts/ (prompt templates)
tests/                    unit tests and saved HTML / robots.txt fixtures
.github/workflows/ci.yml  CI pipeline
```
