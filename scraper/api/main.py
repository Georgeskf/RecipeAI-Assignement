"""HTTP API (FastAPI), documented with OpenAPI: interactive docs at /docs, the schema at /openapi.json.

Every endpoint except /health needs a token (POST /auth/login). Two roles:

    viewer   read-only: crawls, sites, stats, pages (raw HTML), documents, versions, search
    admin    everything a viewer can do + start crawls (POST /crawls) + the dead-letter queue (/dlq)

The API only reads the database and publishes jobs; the crawling itself is done by the workers.
"""

from __future__ import annotations

from fastapi import FastAPI

from ..logging_setup import setup_logging
from .routes import auth, crawls, dlq, documents, pages, search, system

setup_logging()

TAGS = [
    {"name": "auth", "description": "Log in and get a bearer token."},
    {"name": "crawls", "description": "Start crawls (admin) and follow their progress (viewer)."},
    {"name": "documents", "description": "Cleaned documents and their version history (viewer)."},
    {"name": "search", "description": "Keyword search with a full-text index (viewer)."},
    {"name": "pages", "description": "Raw HTML and fetch details (viewer)."},
    {"name": "dead-letter queue", "description": "Failed jobs and retrying them (admin)."},
    {"name": "system", "description": "Health (public), sites and dashboard numbers (viewer)."},
]

app = FastAPI(
    title="RecipeAI Scraper API",
    version="1.0.0",
    description=__doc__,
    openapi_tags=TAGS,
)

for module in (auth, crawls, documents, search, pages, dlq, system):
    app.include_router(module.router)
