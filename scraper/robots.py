"""robots.txt checks (RFC 9309).

The rules are parsed with Protego, a parser that implements RFC 9309 (wildcards `*` and `$`,
longest-match precedence between Allow and Disallow, merged groups for the same agent).

This module only decides; it does not download. Fetching robots.txt and caching it in Redis
so all workers share one copy per host is added with the fetcher (Task 2).
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from protego import Protego

ALLOW_ALL = ""                              # an empty robots.txt allows everything
DISALLOW_ALL = "User-agent: *\nDisallow: /\n"

# How long a robots.txt result may be reused before it is downloaded again.
CACHE_TTL_OK = 3600          # normal answer: 1 hour
CACHE_TTL_UNREACHABLE = 300  # server error / network error: retry sooner


def robots_url_for(url: str) -> str:
    """robots.txt lives at the root of each scheme + host + port."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}/robots.txt"


def rules_from_response(status: int | None, body: str | None) -> tuple[str, int]:
    """Turn the outcome of downloading robots.txt into (rules_text, cache_ttl_seconds).

    RFC 9309, section 2.3.1:
      * 2xx          -> use the file
      * 4xx          -> "unavailable": no rules, everything is allowed
      * 5xx / no answer (status None = network error, timeout) -> "unreachable":
                        assume everything is disallowed, and check again soon
    """
    if status is None or status >= 500:
        return DISALLOW_ALL, CACHE_TTL_UNREACHABLE
    if 400 <= status < 500:
        return ALLOW_ALL, CACHE_TTL_OK
    if 200 <= status < 300:
        return body or ALLOW_ALL, CACHE_TTL_OK
    return ALLOW_ALL, CACHE_TTL_OK  # 3xx are followed by the HTTP client before we get here


@dataclass
class RobotsPolicy:
    """Parsed robots.txt for one host, checked against our User-Agent."""

    text: str
    user_agent: str

    def __post_init__(self) -> None:
        self._parser = Protego.parse(self.text or ALLOW_ALL)

    @classmethod
    def from_response(cls, status: int | None, body: str | None, user_agent: str) -> RobotsPolicy:
        text, _ttl = rules_from_response(status, body)
        return cls(text, user_agent)

    def allowed(self, url: str) -> bool:
        return self._parser.can_fetch(url, self.user_agent)

    def crawl_delay(self) -> float | None:
        """Seconds between requests asked for by the site, if any (used to tighten the rate limit)."""
        delay = self._parser.crawl_delay(self.user_agent)
        return float(delay) if delay else None
