# RecipeAI: Distributed Recipe Scraper (Phase 1)

A distributed, fault-tolerant crawler that collects recipes from three websites, cleans each page
into structured blocks (headings, paragraphs, lists, tables), keeps every version, and serves the
data through an authenticated API and a web UI.

**Theme:** cooking recipes.

| Task | Status |
|---|---|
| 1. Environment setup (language, Git, CI, containers, tests) | ✅ done |
| 2. Scraping module (fetchers, politeness, re-crawls) | ✅ done |
| 3. Distributed workers and fault tolerance | planned |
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
docker compose up --build     # starts postgres, redis, rabbitmq, api and one worker
```

| URL | What |
|---|---|
| http://localhost:8000/health | Health check: database, Redis and queue reachable |
| http://localhost:8000/docs | OpenAPI / Swagger documentation |
| http://localhost:15672 | RabbitMQ management UI (user/password from `.env`, default `scraper`/`scraper`) |
| `localhost:5433` | PostgreSQL for psql or DBeaver |

## Running a crawl (Task 2)

Until the job queue arrives in Task 3, a crawl runs in a single worker container:

```bash
docker compose up -d redis
docker compose run --rm worker python -m scraper.crawl --site eatfresh --max-pages 30
docker compose run --rm worker python -m scraper.crawl --site reciperadar --max-pages 5     # headless browser
docker compose run --rm worker python -m scraper.crawl --site wikibooks --max-pages 10
docker compose run --rm worker python -m scraper.crawl --site wikibooks --max-pages 10 --incremental
```

Each line of output is one page: status, what happened (`new`, `changed`, `unchanged`,
`not_modified`, `removed`, `links only`, `robots`, `duplicate`), depth, how many links were queued.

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
pytest -v                               # unit tests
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

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs on every push:
**lint** (ruff) and **test** (pytest) in parallel, then **build** (`docker compose build`) when both pass.

## Project layout

```
docker-compose.yml        all containers; `--scale worker=N`
docker/Dockerfile         two images: app (API) and worker (with headless Chromium)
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
scraper/crawl.py          single-process crawl command
scraper/api/main.py       FastAPI app (/health for now)
scraper/worker/           Celery app shared by all worker containers
tests/                    unit tests and saved HTML / robots.txt fixtures
.github/workflows/ci.yml  CI pipeline
```
