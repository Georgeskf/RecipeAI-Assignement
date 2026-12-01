"""Fetching pages: plain HTTP for static pages, a headless browser only for JavaScript pages.

The renderer is chosen per site in config/sites.yaml (`renderer: http | browser`), so the
expensive browser is never used for sites that do not need it.

Both fetchers return a FetchResult or raise FetchError. FetchError.retryable tells the caller
whether to try again later (429, 5xx, timeouts, connection errors) or give up (403, too large...).
404/410 and 304 are *results*, not errors: they mean "page removed" and "not modified".
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import httpx

from .backoff import RETRYABLE_STATUSES, parse_retry_after

log = logging.getLogger(__name__)

DEFAULT_MAX_BYTES = 5 * 1024 * 1024        # pages larger than 5 MB are not recipes
RESULT_STATUSES = {200, 203, 304, 404, 410}  # statuses returned to the caller as a result
HTML_TYPES = ("text/html", "application/xhtml+xml")


@dataclass
class FetchResult:
    url: str                       # URL that was requested
    final_url: str                 # URL after redirects
    status: int
    html: str | None               # body for 2xx HTML responses, otherwise None
    headers: dict[str, str] = field(default_factory=dict)   # lower-case names
    elapsed_s: float = 0.0
    renderer: str = "http"

    @property
    def etag(self) -> str | None:
        return self.headers.get("etag")

    @property
    def last_modified(self) -> str | None:
        return self.headers.get("last-modified")

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300 and self.html is not None


class FetchError(Exception):
    """A fetch that did not produce a usable result."""

    def __init__(self, message: str, *, kind: str, retryable: bool,
                 status: int | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.kind = kind                # timeout | connection | http | too_large | render
        self.retryable = retryable
        self.status = status
        self.retry_after = retry_after  # seconds, from the Retry-After header


def _http_error(url: str, status: int, headers: httpx.Headers) -> FetchError:
    return FetchError(
        f"HTTP {status} for {url}",
        kind="http",
        status=status,
        retryable=status in RETRYABLE_STATUSES,
        retry_after=parse_retry_after(headers.get("retry-after")),
    )


class HttpFetcher:
    """Plain HTTP with httpx: redirects followed, descriptive User-Agent, size limit."""

    def __init__(self, user_agent: str, timeout_s: float = 20.0, max_bytes: int = DEFAULT_MAX_BYTES,
                 transport: httpx.BaseTransport | None = None):
        self.max_bytes = max_bytes
        self.client = httpx.Client(
            headers={"User-Agent": user_agent, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"},
            timeout=httpx.Timeout(timeout_s),
            follow_redirects=True,
            transport=transport,
        )

    def fetch(self, url: str, headers: dict[str, str] | None = None) -> FetchResult:
        """GET a page. `headers` can carry If-None-Match / If-Modified-Since for re-crawls."""
        start = time.monotonic()
        try:
            with self.client.stream("GET", url, headers=headers or {}) as response:
                status = response.status_code
                if status not in RESULT_STATUSES and not 200 <= status < 300:
                    raise _http_error(url, status, response.headers)
                body = self._read_limited(response, url) if 200 <= status < 300 else b""
                content_type = response.headers.get("content-type", "")
                html = None
                if 200 <= status < 300 and any(t in content_type for t in HTML_TYPES):
                    html = body.decode(response.encoding or "utf-8", errors="replace")
                return FetchResult(
                    url=url, final_url=str(response.url), status=status, html=html,
                    headers={k.lower(): v for k, v in response.headers.items()},
                    elapsed_s=time.monotonic() - start, renderer="http",
                )
        except httpx.TimeoutException as exc:
            raise FetchError(f"timeout after {time.monotonic() - start:.1f}s: {url}",
                             kind="timeout", retryable=True) from exc
        except httpx.TransportError as exc:   # DNS, refused, reset, TLS...
            raise FetchError(f"connection error for {url}: {exc}", kind="connection", retryable=True) from exc

    def fetch_text(self, url: str) -> tuple[int | None, str | None]:
        """For robots.txt: (status, body) whatever the status; (None, None) on network errors."""
        try:
            response = self.client.get(url)
        except httpx.HTTPError:
            return None, None
        return response.status_code, response.text if response.status_code < 300 else None

    def _read_limited(self, response: httpx.Response, url: str) -> bytes:
        chunks, size = [], 0
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > self.max_bytes:
                raise FetchError(f"page larger than {self.max_bytes} bytes: {url}",
                                 kind="too_large", retryable=False)
            chunks.append(chunk)
        return b"".join(chunks)

    def close(self) -> None:
        self.client.close()


class BrowserFetcher:
    """Headless Chromium (Playwright) for pages whose content is rendered by JavaScript.

    One browser per worker process, started on first use; every fetch gets a fresh page in a
    shared context (so the site's scripts/styles are cached between pages). Images, media and
    fonts are not downloaded: they are not needed and would only add load on the site.
    """

    BLOCKED_RESOURCES = {"image", "media", "font"}

    def __init__(self, user_agent: str, timeout_s: float = 30.0):
        self.user_agent = user_agent
        self.timeout_ms = int(timeout_s * 1000)
        self._playwright = None
        self._browser = None
        self._context = None

    def _ensure_started(self) -> None:
        if self._context is not None:
            return
        # imported here: only browser workers need Playwright
        from playwright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(args=["--disable-dev-shm-usage"])
        self._context = self._browser.new_context(user_agent=self.user_agent)
        self._context.route("**/*", self._block_heavy_resources)
        log.info("headless Chromium started")

    def _block_heavy_resources(self, route) -> None:
        if route.request.resource_type in self.BLOCKED_RESOURCES:
            route.abort()
        else:
            route.continue_()

    def fetch(self, url: str, wait_for_selector: str | None = None,
              headers: dict[str, str] | None = None) -> FetchResult:
        """Load the page, run its JavaScript, wait for the content, return the rendered HTML.

        Conditional headers are not sent: the content arrives through the page's own API calls,
        so changes are detected with the content hash instead.
        """
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import TimeoutError as PlaywrightTimeout

        self._ensure_started()
        start = time.monotonic()
        page = self._context.new_page()
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            status = response.status if response else 200
            resp_headers = {k.lower(): v for k, v in (response.headers if response else {}).items()}
            if status not in RESULT_STATUSES and not 200 <= status < 300:
                raise FetchError(f"HTTP {status} for {url}", kind="http", status=status,
                                 retryable=status in RETRYABLE_STATUSES,
                                 retry_after=parse_retry_after(resp_headers.get("retry-after")))
            if 200 <= status < 300 and wait_for_selector:
                page.wait_for_selector(wait_for_selector, timeout=self.timeout_ms)
            page.wait_for_load_state("networkidle", timeout=self.timeout_ms)
            html = page.content() if 200 <= status < 300 else None
            return FetchResult(url=url, final_url=page.url, status=status, html=html, headers=resp_headers,
                               elapsed_s=time.monotonic() - start, renderer="browser")
        except PlaywrightTimeout as exc:
            raise FetchError(f"rendering timed out for {url} (waiting for {wait_for_selector!r})",
                             kind="timeout", retryable=True) from exc
        except PlaywrightError as exc:
            raise FetchError(f"browser error for {url}: {exc}", kind="connection", retryable=True) from exc
        finally:
            page.close()

    def close(self) -> None:
        for obj in (self._context, self._browser):
            if obj is not None:
                obj.close()
        if self._playwright is not None:
            self._playwright.stop()
        self._context = self._browser = self._playwright = None
