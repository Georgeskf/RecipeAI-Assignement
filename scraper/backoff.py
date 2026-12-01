"""Retry timing: exponential backoff with jitter, honoring the server's Retry-After.

On 429 (too many requests), 503 (unavailable) or a network error, a request is retried later:

    attempt 0 -> wait 1-2 s, attempt 1 -> 2-4 s, attempt 2 -> 4-8 s, ... (never more than `cap`)

* Exponential: each failure doubles the wait, so a struggling site gets breathing room.
* Jitter: a random part of the wait, so workers that failed at the same moment do not all
  come back at the same moment ("thundering herd").
* Retry-After: if the server says how long to wait, we never come back earlier than that.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

# Statuses worth retrying: the request may succeed later.
RETRYABLE_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})

MAX_RETRY_AFTER_S = 3600.0   # ignore absurd Retry-After values (more than an hour)


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """Retry-After is either a number of seconds ("4") or an HTTP date. Returns seconds, or None."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        seconds = float(value)
    else:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - (now or datetime.now(UTC))).total_seconds()
    return max(0.0, min(seconds, MAX_RETRY_AFTER_S))


def backoff_delay(
    attempt: int,
    base: float = 2.0,
    cap: float = 120.0,
    retry_after: float | None = None,
    rng: Callable[[], float] = random.random,
) -> float:
    """Seconds to wait before retry number `attempt + 1` (attempt starts at 0).

    "Equal jitter": half of the exponential wait is fixed, the other half random, so the wait
    still grows with every attempt but two workers rarely pick the same moment.
    """
    exponential = min(cap, base * 2 ** attempt)
    delay = exponential / 2 + rng() * exponential / 2
    if retry_after is not None:
        # The server's instruction wins; a little jitter on top spreads the workers out.
        delay = max(delay, retry_after + rng() * base)
    return delay
