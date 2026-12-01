"""HTTP fetcher: status handling, conditional requests, errors. A fake transport replaces the network."""

import httpx
import pytest

from scraper.fetcher import FetchError, HttpFetcher

UA = "RecipeAIBot/0.1 (+https://github.com/Georgeskf/RecipeAI-Assignement; contact: test@example.com)"
HTML = {"content-type": "text/html; charset=utf-8"}


def fetcher_for(handler, **kw) -> HttpFetcher:
    return HttpFetcher(UA, transport=httpx.MockTransport(handler), **kw)


def test_ok_page_with_validators():
    seen = {}

    def handler(request):
        seen["ua"] = request.headers["user-agent"]
        return httpx.Response(200, headers={**HTML, "ETag": '"v1"', "Last-Modified": "Tue, 17 Nov 2026 20:02:07 GMT"},
                              text="<h1>Hummus</h1>")

    result = fetcher_for(handler).fetch("https://en.wikibooks.org/wiki/Cookbook:Hummus")
    assert result.ok and result.status == 200
    assert result.html == "<h1>Hummus</h1>"
    assert result.etag == '"v1"'
    assert result.last_modified == "Tue, 17 Nov 2026 20:02:07 GMT"
    assert seen["ua"] == UA                       # descriptive User-Agent with contact address


def test_conditional_request_and_304():
    def handler(request):
        if request.headers.get("if-modified-since") == "Tue, 17 Nov 2026 20:02:07 GMT":
            return httpx.Response(304)
        return httpx.Response(200, headers=HTML, text="<p>new</p>")

    result = fetcher_for(handler).fetch("https://x.org/a", {"If-Modified-Since": "Tue, 17 Nov 2026 20:02:07 GMT"})
    assert result.status == 304
    assert result.html is None and not result.ok


def test_redirect_is_followed():
    def handler(request):
        if request.url.path == "/old":
            return httpx.Response(301, headers={"Location": "https://x.org/new"})
        return httpx.Response(200, headers=HTML, text="<p>moved</p>")

    result = fetcher_for(handler).fetch("https://x.org/old")
    assert result.final_url == "https://x.org/new" and result.html == "<p>moved</p>"


@pytest.mark.parametrize("status", [404, 410])
def test_gone_is_a_result_not_an_error(status):
    result = fetcher_for(lambda r: httpx.Response(status, headers=HTML, text="Not found")).fetch("https://x.org/a")
    assert result.status == status and result.html is None


def test_429_is_retryable_with_retry_after():
    with pytest.raises(FetchError) as err:
        fetcher_for(lambda r: httpx.Response(429, headers={"Retry-After": "4"})).fetch("https://x.org/a")
    assert err.value.retryable and err.value.status == 429 and err.value.retry_after == 4.0


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_server_errors_are_retryable(status):
    with pytest.raises(FetchError) as err:
        fetcher_for(lambda r: httpx.Response(status)).fetch("https://x.org/a")
    assert err.value.retryable and err.value.status == status


@pytest.mark.parametrize("status", [400, 401, 403])
def test_client_errors_are_permanent(status):
    with pytest.raises(FetchError) as err:
        fetcher_for(lambda r: httpx.Response(status)).fetch("https://x.org/a")
    assert not err.value.retryable


@pytest.mark.parametrize(("exc", "kind"), [(httpx.ReadTimeout("slow"), "timeout"),
                                           (httpx.ConnectError("refused"), "connection")])
def test_network_errors_are_retryable(exc, kind):
    def handler(request):
        raise exc

    with pytest.raises(FetchError) as err:
        fetcher_for(handler).fetch("https://x.org/a")
    assert err.value.retryable and err.value.kind == kind


def test_non_html_body_is_not_returned():
    result = fetcher_for(lambda r: httpx.Response(200, headers={"content-type": "application/pdf"},
                                                  content=b"%PDF")).fetch("https://x.org/a.pdf")
    assert result.status == 200 and result.html is None


def test_oversized_page_is_rejected():
    big = httpx.Response(200, headers=HTML, content=b"x" * 2000)
    with pytest.raises(FetchError) as err:
        fetcher_for(lambda r: big, max_bytes=1000).fetch("https://x.org/a")
    assert err.value.kind == "too_large" and not err.value.retryable


def test_fetch_text_for_robots():
    def handler(request):
        if request.url.host == "down.org":
            raise httpx.ConnectError("no route")
        if request.url.host == "none.org":
            return httpx.Response(404, text="missing")
        return httpx.Response(200, text="User-agent: *\nDisallow: /x\n")

    f = fetcher_for(handler)
    assert f.fetch_text("https://ok.org/robots.txt") == (200, "User-agent: *\nDisallow: /x\n")
    assert f.fetch_text("https://none.org/robots.txt") == (404, None)
    assert f.fetch_text("https://down.org/robots.txt") == (None, None)
