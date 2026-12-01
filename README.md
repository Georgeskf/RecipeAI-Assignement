# RecipeAI: Distributed Recipe Scraper (Phase 1)

A distributed, fault-tolerant crawler that collects recipes from three websites, cleans each page
into structured blocks (headings, paragraphs, lists, tables), keeps every version, and serves the
data through an authenticated API and a web UI.

**Theme:** cooking recipes.

| Task | Status |
|---|---|
| 1. Environment setup (language, Git, CI, containers, tests) | ✅ done |
| 2. Scraping module (fetchers, politeness, re-crawls) | ✅ done |
| 3. Distributed workers and fault tolerance (+ bonus autoscaling) | ✅ done |
| 4. Data processing and storage | planned |
| 5. API | planned |
| 6. Web UI | planned |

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
docker compose up --build     # postgres, redis, rabbitmq, migrate, api, worker, scheduler, testserver
```

| URL | What |
|---|---|
| http://localhost:8000/health | Health check: database, Redis and queue reachable |
| http://localhost:8000/docs | OpenAPI / Swagger documentation |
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
The API (Task 5) and the dashboard (Task 6) will offer the same actions. For debugging, a crawl can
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

## Scaling benchmark

The same 715 pages of the local `sim` site (55 listing pages + 660 recipes, 200 ms server latency,
shared limit of 10 requests/second) crawled with 1, 2 and 4 workers: `python3 scripts/benchmark.py`
(writes [`docs/benchmark.csv`](docs/benchmark.csv) and the chart below).

| Workers | Time | Pages/min | Speed-up |
|---|---|---|---|
| 1 | 154.9 s | 277 | x1.00 |
| 2 | 77.2 s | 556 | x2.01 |
| 4 | 71.7 s | 598 | x2.16 |

![Scaling benchmark](docs/benchmark.svg)

**Where the speed-up stops, and why.** One worker spends about 215 ms per page (200 ms waiting for the
server + parsing and bookkeeping), so it manages about 4.6 pages/s. Two workers double that to 9.3 pages/s:
the work is spread evenly and the speed-up is linear (x2.01). Four workers *could* do about 18 pages/s,
but the per-site rate limit shared by all workers allows only **10 requests/second = 600 pages/minute**,
and 4 workers reach 598. From that point extra workers only wait for the rate limit: the bottleneck
is politeness towards the site, not CPU or the number of workers. That is the intended behaviour
(the assignment's "8 workers, 1 request/second" rule). More workers still pay off when a crawl covers
several sites, because each site has its own limit.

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

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs on every push:
**lint** (ruff) and **test** (pytest, with a PostgreSQL service) in parallel, then **build**
(`docker compose build`, all images) when both pass.

## Project layout

```
docker-compose.yml        all containers; `--scale worker=N`
docker/Dockerfile         images: app (API, scheduler, test server), worker (headless Chromium), autoscaler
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
scraper/state.py          per-page validators, content hash and version (Redis until Task 4)
scraper/crawler.py        the pipeline for one URL, and retries
scraper/crawl.py          single-process crawl command (debugging)
scraper/db/               PostgreSQL tables and setup (crawls, crawl_urls, dead_letters)
scraper/jobs.py           idempotent crawl bookkeeping and the dead-letter queue
scraper/control.py        start a crawl, retry a dead letter, queue length, active workers
scraper/admin.py          admin command line
scraper/autoscaler.py     bonus: scale workers on queue length
testserver/               local test site: benchmark pages and failures on demand
scripts/                  kill-worker demo, scaling benchmark
scraper/api/main.py       FastAPI app (/health with queue length and active workers for now)
scraper/worker/           Celery app, crawl task, per-worker context and heartbeats
tests/                    unit tests and saved HTML / robots.txt fixtures
.github/workflows/ci.yml  CI pipeline
```
