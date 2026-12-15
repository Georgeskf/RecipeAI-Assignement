# One Dockerfile, several images (build targets):
#   app    - API, migrations, scheduler, test server: small Python image, no browser
#   worker - the crawl worker: Microsoft's Playwright image (Ubuntu 24.04 + Python 3.12), which ships
#            headless Chromium and its system libraries for the Playwright version in requirements.txt
#   autoscaler - bonus: Docker CLI + Python
#   postgres - PostgreSQL 16 (same Alpine image as before, so existing data stays valid) + pgvector
#   ui     - the web UI: built with Node, served by nginx (which also forwards /api to the API)
# Each component still runs in its own container; docker-compose.yml picks the target per service.

# ------------------------------------------------------------------ app
FROM python:3.12-slim-bookworm AS app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first, so editing the code does not reinstall them (Docker layer cache).
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY config ./config
COPY scraper ./scraper
COPY testserver ./testserver
COPY scripts ./scripts

# Do not run as root inside the container. /models: the re-ranker's files, a volume shared with the
# ai-worker (another user), so writable by both.
RUN useradd --create-home --uid 1000 app && mkdir -p /models && chmod 1777 /models && chown -R app /app
USER app

EXPOSE 8000
CMD ["uvicorn", "scraper.api.main:app", "--host", "0.0.0.0", "--port", "8000"]

# ------------------------------------------------------------------ worker
FROM mcr.microsoft.com/playwright/python:v1.48.0-noble AS worker

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_BREAK_SYSTEM_PACKAGES=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY config ./config
COPY scraper ./scraper

# The image's non-root user (/models: the re-ranker's files, a volume shared with the api)
RUN mkdir -p /models && chmod 1777 /models && chown -R pwuser /app
USER pwuser

CMD ["sh", "-c", "exec celery -A scraper.worker.celery_app worker -Q crawl,maintenance --concurrency=${WORKER_CONCURRENCY:-1} -n worker@%h --loglevel=${LOG_LEVEL:-INFO}"]

# ------------------------------------------------------------------ autoscaler (bonus)
# The official Docker CLI image (with the compose plugin) + Python for the small scaling loop.
FROM docker:27-cli AS autoscaler
RUN apk add --no-cache python3
WORKDIR /app
COPY scraper/__init__.py scraper/autoscaler.py ./scraper/
CMD ["python3", "-m", "scraper.autoscaler"]

# ------------------------------------------------------------------ web UI (Task 6)
FROM node:22-alpine AS ui-build
WORKDIR /ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY ui/ ./
RUN npm run build

FROM nginx:1.27-alpine AS ui
COPY ui/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=ui-build /ui/dist /usr/share/nginx/html

# ------------------------------------------------------------------ postgres + pgvector (Phase 2)
# The official postgres:16-alpine image with the pgvector extension compiled in. Keeping the same base
# image as Phase 1 means the existing data volume works unchanged (a Debian-based image could change
# how text is sorted in the existing indexes).
FROM postgres:16-alpine AS postgres
ARG PGVECTOR_VERSION=v0.8.0
RUN apk add --no-cache --virtual .build-deps git build-base \
 && git clone --branch ${PGVECTOR_VERSION} --depth 1 https://github.com/pgvector/pgvector.git /tmp/pgvector \
 && make -C /tmp/pgvector with_llvm=no OPTFLAGS="" \
 && make -C /tmp/pgvector with_llvm=no install \
 && rm -rf /tmp/pgvector && apk del .build-deps
