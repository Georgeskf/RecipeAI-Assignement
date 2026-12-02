# One Dockerfile, two images (build targets):
#   app    - API, migrations, scheduler, test server: small Python image, no browser
#   worker - the crawl worker: Microsoft's Playwright image (Ubuntu 24.04 + Python 3.12), which ships
#            headless Chromium and its system libraries for the Playwright version in requirements.txt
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

# Do not run as root inside the container.
RUN useradd --create-home --uid 1000 app && chown -R app /app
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

# The image's non-root user
RUN chown -R pwuser /app
USER pwuser

CMD ["sh", "-c", "exec celery -A scraper.worker.celery_app worker -Q crawl,maintenance --concurrency=${WORKER_CONCURRENCY:-1} -n worker@%h --loglevel=${LOG_LEVEL:-INFO}"]

# ------------------------------------------------------------------ autoscaler (bonus)
# The official Docker CLI image (with the compose plugin) + Python for the small scaling loop.
FROM docker:27-cli AS autoscaler
RUN apk add --no-cache python3
WORKDIR /app
COPY scraper/__init__.py scraper/autoscaler.py ./scraper/
CMD ["python3", "-m", "scraper.autoscaler"]
