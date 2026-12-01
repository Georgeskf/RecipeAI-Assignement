"""URL normalization and crawl-scope checks.

Two URLs that point to the same page must normalize to the same string, because the
normalized URL (or its hash) is what goes into the "seen" set shared by all workers.
Without this, `HTTPS://Example.com:443/a?b=1&utm_source=x#top` and
`https://example.com/a?b=1` would be crawled twice.
"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

DEFAULT_PORTS = {"http": 80, "https": 443}

# Query parameters that never change the page content (analytics, tracking, sessions).
TRACKING_PARAMS = {
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "yclid", "_ga", "_gl",
    "igshid", "ref_src", "sessionid", "phpsessid", "jsessionid", "sid",
}
TRACKING_PREFIXES = ("utm_",)

# RFC 3986 "unreserved" characters: a percent-encoded one is decoded (%7E -> ~),
# every other escape is kept but upper-cased (%2f -> %2F).
_UNRESERVED = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
_PERCENT = re.compile(r"%([0-9A-Fa-f]{2})")
_NOT_CRAWLABLE = ("mailto:", "javascript:", "tel:", "data:", "ftp:")


def _normalize_percent(path: str) -> str:
    def repl(m: re.Match[str]) -> str:
        ch = chr(int(m.group(1), 16))
        return ch if ch in _UNRESERVED else "%" + m.group(1).upper()

    path = _PERCENT.sub(repl, path)
    # Encode raw characters that are not allowed in a URL (spaces, non-ASCII); keep existing escapes.
    return quote(path, safe="/:@!$&'()*+,;=-._~%")


def _remove_dot_segments(path: str) -> str:
    """Resolve `.` and `..` segments: /a/b/../c/./d -> /a/c/d"""
    out: list[str] = []
    for segment in path.split("/"):
        if segment == "..":
            if len(out) > 1:
                out.pop()
        elif segment != ".":
            out.append(segment)
    result = "/".join(out)
    if path.endswith(("/.", "/..")):
        result += "/"
    return result if result.startswith("/") else "/" + result


def normalize_url(
    url: str | None,
    base: str | None = None,
    *,
    keep_fragment: bool = False,
    drop_params: tuple[str, ...] | list[str] = (),
) -> str | None:
    """Return the canonical absolute form of `url`, or None if it is not a crawlable http(s) URL.

    Steps: resolve against `base`, lower-case scheme and host, drop the default port,
    resolve dot segments, normalize percent-encoding, drop tracking parameters,
    sort the remaining query parameters and drop the #fragment.

    Per-site options (from config/sites.yaml):
      keep_fragment: keep "#..." for single-page apps that route with it (otherwise it only
                     points inside a page and is dropped)
      drop_params:   extra query parameters that do not change the content (e.g. "tab")
    """
    if url is None:
        return None
    url = url.strip()
    if not url or url.lower().startswith(_NOT_CRAWLABLE):
        return None
    if url.startswith("#") and not (keep_fragment and base):
        return None
    if base:
        url = urljoin(base, url)
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:  # e.g. a port that is not a number
        return None

    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS:
        return None
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        return None
    try:
        host = host.encode("idna").decode("ascii")  # internationalized domain names -> punycode
    except UnicodeError:
        return None
    netloc = host if port in (None, DEFAULT_PORTS[scheme]) else f"{host}:{port}"

    path = _normalize_percent(_remove_dot_segments(parts.path or "/"))

    dropped = {p.lower() for p in drop_params}
    query_pairs = sorted(
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in TRACKING_PARAMS
        and not k.lower().startswith(TRACKING_PREFIXES)
        and k.lower() not in dropped
    )
    query = urlencode(query_pairs, quote_via=quote, safe="-._~")
    fragment = parts.fragment if keep_fragment else ""  # normally removed: it only points inside the page

    return urlunsplit((scheme, netloc, path, query, fragment))


def url_hash(url: str) -> str:
    """Short fixed-size key for a normalized URL (used in the shared seen-set)."""
    return hashlib.sha1(url.encode("utf-8")).hexdigest()


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def is_allowed_domain(url: str, allowed_domains: list[str]) -> bool:
    """True if the URL's host is one of `allowed_domains` or a subdomain of one."""
    host = host_of(url)
    if not host:
        return False
    for domain in allowed_domains:
        domain = domain.lower().split(":")[0]
        if host == domain or host.endswith("." + domain):
            return True
    return False
