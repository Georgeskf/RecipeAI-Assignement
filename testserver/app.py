"""Local test server (container `testserver`, port 8080).

/sim/...    benchmark site: 55 listing pages (?page=1..55) x 12 recipes = 660 recipes, 715 pages,
            each answer delayed by TESTSERVER_LATENCY_MS to look like a real server.
            Recipes support ETag / If-None-Match (304).
/fault/...  failures on demand (Task 3.2):
              slow             answers after 8 s          -> kill the worker fetching it (docker kill)
              timeout-then-ok  hangs twice, then answers   -> timeouts, backoff, success
              throttled        429 + Retry-After: 4 twice  -> backoff honoring Retry-After, success
              always-500       always 500                  -> dead-letter queue after N attempts
              ok               answers normally
            Opening /fault/index resets the counters, so every demo crawl starts the same way.
/editable/  versioning demo: the HTML files in testserver/editable/ (mounted from the host). Edit or
            delete one between two crawls -> new version / removed. Answers carry ETag and
            Last-Modified and honor If-None-Match / If-Modified-Since (304).
/private/   disallowed by robots.txt (the crawler must never fetch it)
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from collections import Counter
from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response

LATENCY_S = int(os.environ.get("TESTSERVER_LATENCY_MS", "200")) / 1000
RECIPES = int(os.environ.get("TESTSERVER_RECIPES", "660"))
PER_PAGE = 12
LISTING_PAGES = (RECIPES + PER_PAGE - 1) // PER_PAGE
SLOW_S = float(os.environ.get("TESTSERVER_SLOW_S", "8"))
HANG_S = 30                 # longer than the faults site's 10 s timeout
FAIL_TIMES = 2              # timeout-then-ok and throttled fail this many times, then succeed
EDITABLE_DIR = Path(os.environ.get("EDITABLE_DIR", Path(__file__).parent / "editable"))

app = FastAPI(title="RecipeAI local test server")
hits: Counter[str] = Counter()

INGREDIENTS = ["chickpeas", "lentils", "tomatoes", "onion", "garlic", "olive oil", "cumin", "rice", "spinach",
               "lemon", "parsley", "carrots", "yogurt", "bulgur", "eggplant", "mint", "paprika", "beans"]
DISHES = ["soup", "salad", "stew", "pilaf", "wrap", "bake", "dip", "curry", "skillet", "bowl"]


def page(title: str, body: str) -> str:
    return (f"<!doctype html><html><head><title>{title}</title></head><body>"
            f"<nav><a href='/sim/recipes?page=1'>All recipes</a></nav><main>{body}</main>"
            f"<footer>Local test server</footer></body></html>")


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots() -> str:
    return "User-agent: *\nDisallow: /private/\n"


# --------------------------------------------------------------------------- benchmark site

@app.get("/sim/recipes", response_class=HTMLResponse)
async def listing(request: Request) -> str:
    page_no = int(request.query_params.get("page", "1"))
    await asyncio.sleep(LATENCY_S)
    first = (page_no - 1) * PER_PAGE + 1
    items = "".join(f"<li><a href='/sim/recipe/{i}'>Recipe {i}</a></li>"
                    for i in range(first, min(first + PER_PAGE, RECIPES + 1)))
    nav = " ".join(f"<a href='/sim/recipes?page={p}'>{p}</a>"
                   for p in sorted({1, page_no - 1, page_no + 1, LISTING_PAGES}) if 1 <= p <= LISTING_PAGES)
    return page(f"Recipes page {page_no}", f"<h1>Recipes, page {page_no}</h1><ul>{items}</ul><p>{nav}</p>")


def recipe_html(n: int) -> str:
    dish = DISHES[n % len(DISHES)]
    parts = [INGREDIENTS[(n * k) % len(INGREDIENTS)] for k in (1, 3, 5, 7)]
    title = f"{parts[0].title()} and {parts[1]} {dish} #{n}"
    ingredients = "".join(f"<li>{(n % 3) + 1} cups {p}</li>" for p in parts)
    return page(title,
                f"<h1>{title}</h1><p>A test recipe number {n}.</p>"
                f"<h2>Ingredients</h2><ul>{ingredients}</ul>"
                f"<h2>Steps</h2><ol><li>Prepare the {parts[0]}.</li>"
                f"<li>Cook for {10 + n % 30} minutes.</li></ol>"
                f"<table><tr><th>Calories</th><th>Protein</th></tr>"
                f"<tr><td>{200 + n % 300}</td><td>{5 + n % 20} g</td></tr></table>")


@app.get("/sim/recipe/{n}")
async def recipe(n: int, request: Request) -> Response:
    await asyncio.sleep(LATENCY_S)
    if not 1 <= n <= RECIPES:
        return HTMLResponse(page("Not found", "<h1>Not found</h1>"), status_code=404)
    html = recipe_html(n)
    etag = '"' + hashlib.sha1(html.encode()).hexdigest()[:16] + '"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return HTMLResponse(html, headers={"ETag": etag})


# --------------------------------------------------------------------------- failures on demand

FAULT_PAGES = ["slow", "timeout-then-ok", "throttled", "always-500", "ok"]


@app.get("/fault/index", response_class=HTMLResponse)
def fault_index() -> str:
    hits.clear()   # every demo crawl starts with fresh counters
    links = "".join(f"<li><a href='/fault/{name}'>{name}</a></li>" for name in FAULT_PAGES)
    return page("Fault injection", f"<h1>Fault injection</h1><ul>{links}</ul>"
                                   f"<p><a href='/private/secret'>private (robots.txt says no)</a></p>")


def fault_page(name: str) -> HTMLResponse:
    # same content on every request, so a page fetched twice (e.g. after a killed worker) is "unchanged"
    return HTMLResponse(page(name, f"<h1>Fault page: {name}</h1><p>This page answered normally.</p>"))


@app.get("/fault/{name}")
async def fault(name: str) -> Response:
    hits[name] += 1
    n = hits[name]
    if name == "slow":
        await asyncio.sleep(SLOW_S)
    elif name == "timeout-then-ok" and n <= FAIL_TIMES:
        await asyncio.sleep(HANG_S)
    elif name == "throttled" and n <= FAIL_TIMES:
        return PlainTextResponse("Too many requests", status_code=429, headers={"Retry-After": "4"})
    elif name == "always-500":
        return PlainTextResponse("Internal server error", status_code=500)
    elif name not in FAULT_PAGES:
        return PlainTextResponse("Not found", status_code=404)
    return fault_page(name)


@app.get("/fault-stats")
def fault_stats() -> dict:
    """How many times each fault page was requested (for the demo / tests)."""
    return dict(hits)


@app.get("/private/{path:path}", response_class=HTMLResponse)
def private(path: str) -> str:
    return page("Private", "<h1>You should not be here: robots.txt disallows /private/</h1>")


# --------------------------------------------------------------------------- versioning demo

@app.get("/editable/", response_class=HTMLResponse)
def editable_index() -> str:
    files = sorted(p.name for p in EDITABLE_DIR.glob("*.html"))
    items = "".join(f"<li><a href='/editable/{name}'>{name.removesuffix('.html')}</a></li>" for name in files)
    return page("Editable recipes", f"<h1>Editable recipes</h1><ul>{items}</ul>")


@app.get("/editable/{name}")
def editable_page(name: str, request: Request) -> Response:
    path = EDITABLE_DIR / name
    if "/" in name or not name.endswith(".html") or not path.is_file():
        return HTMLResponse(page("Not found", "<h1>Not found</h1>"), status_code=404)
    body = path.read_bytes()
    etag = '"' + hashlib.sha1(body).hexdigest()[:16] + '"'
    mtime = int(path.stat().st_mtime)
    headers = {"ETag": etag, "Last-Modified": formatdate(mtime, usegmt=True)}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    since = request.headers.get("if-modified-since")
    if since and "if-none-match" not in request.headers:
        try:
            if mtime <= parsedate_to_datetime(since).timestamp():
                return Response(status_code=304, headers=headers)
        except (TypeError, ValueError):
            pass
    return Response(body, media_type="text/html; charset=utf-8", headers=headers)
