"""HTTP API (FastAPI), documented with OpenAPI: interactive docs at /docs, the schema at /openapi.json.

Every endpoint except /health needs a token (POST /auth/login). Two roles:

    viewer   read-only: crawls, sites, stats, pages (raw HTML), documents, versions, search
    admin    everything a viewer can do + start crawls (POST /crawls) + the dead-letter queue (/dlq)

The API only reads the database and publishes jobs; the crawling itself is done by the workers.

Two addresses, same API: directly on port 8000 (`/documents`, `/docs`), and through the web UI's nginx
under `/api` (`http://localhost:3000/api/documents`, `/api/docs`). Requests under `/api` get
root_path `/api` (ASGI), so the docs page loads `/api/openapi.json` and its "Try it out" calls `/api/...`.
"""

from __future__ import annotations

from fastapi import FastAPI
from starlette.types import ASGIApp, Receive, Scope, Send

from ..logging_setup import setup_logging
from .routes import ask, auth, crawls, dlq, documents, graph, pages, search, system

setup_logging()

TAGS = [
    {"name": "auth", "description": "Log in and get a bearer token."},
    {"name": "crawls", "description": "Start crawls (admin) and follow their progress (viewer)."},
    {"name": "documents", "description": "Cleaned documents and their version history (viewer)."},
    {"name": "search", "description": "Keyword search with a full-text index; hybrid search for questions "
                                      "(viewer)."},
    {"name": "questions", "description": "Phase 2: answers with cited sources, made by the ai-workers "
                                         "(viewer)."},
    {"name": "graph", "description": "Phase 2: the knowledge graph: nodes, neighbors with the quotes they "
                                     "come from (viewer)."},
    {"name": "pages", "description": "Raw HTML and fetch details (viewer)."},
    {"name": "dead-letter queue", "description": "Failed jobs and retrying them (admin)."},
    {"name": "system", "description": "Health (public), sites and dashboard numbers (viewer)."},
]

PREFIX = "/api"


class PrefixMiddleware:
    """A request for /api/... is the same request as /..., served under the root path /api.
    (Starlette routes on the path without the root path; the docs build their URLs with it.)"""

    def __init__(self, app: ASGIApp, prefix: str = PREFIX):
        self.app, self.prefix = app, prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] == "http" and (path == self.prefix or path.startswith(self.prefix + "/")):
            scope = {**scope, "root_path": scope.get("root_path", "") + self.prefix}
        await self.app(scope, receive, send)


app = FastAPI(
    title="RecipeAI Scraper API",
    version="1.0.0",
    description=__doc__,
    openapi_tags=TAGS,
    servers=[{"url": PREFIX, "description": "through the web UI (also served directly on port 8000)"}],
)
app.add_middleware(PrefixMiddleware)

for module in (auth, crawls, documents, search, ask, graph, pages, dlq, system):
    app.include_router(module.router)
