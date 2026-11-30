# RecipeAI: Distributed Recipe Scraper (Phase 1)

A distributed, fault-tolerant crawler that collects recipes from three websites, cleans each page
into structured blocks (headings, paragraphs, lists, tables), keeps every version, and serves the
data through an authenticated API and a web UI.

**Theme:** cooking recipes.

| Task | Status |
|---|---|
| 1. Environment setup (language, Git, CI, containers, tests) | ✅ done |
| 2. Scraping module | planned |
| 3. Distributed workers and fault tolerance | planned |
| 4. Data processing and storage | planned |
| 5. API | planned |
| 6. Web UI | planned |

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
| `test_robots.py` | robots.txt rules, wildcards, Crawl-delay, RFC 9309 handling of 4xx/5xx/network errors | real robots.txt of Wikibooks, Food Hero and TheMealDB |
| `test_cleaning.py` | removal of scripts, styles, navigation, footers, ads and hidden elements; headings, paragraphs, lists and tables kept in order | real pages from Wikibooks, Food Hero and TheMealDB, plus a page full of boilerplate |
| `test_change_detection.py` | content hash ignores boilerplate changes but catches content edits; new / changed / unchanged / 304 / removed | the Wikibooks page, edited in the test |

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs on every push:
**lint** (ruff) and **test** (pytest) in parallel, then **build** (`docker compose build`) when both pass.

## Project layout

```
docker-compose.yml        all containers; `--scale worker=N`
docker/Dockerfile         image for the Python components
.env.example              every setting, with safe placeholder values
scraper/settings.py       settings from environment variables
scraper/urls.py           URL normalization and domain scope
scraper/robots.py         robots.txt policy (RFC 9309, Protego)
scraper/cleaning.py       HTML -> ordered content blocks + content hash
scraper/change.py         change detection (content hash, ETag / Last-Modified)
scraper/api/main.py       FastAPI app (/health for now)
scraper/worker/           Celery app shared by all worker containers
tests/                    unit tests and saved HTML / robots.txt fixtures
.github/workflows/ci.yml  CI pipeline
```
