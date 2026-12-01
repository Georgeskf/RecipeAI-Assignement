"""Exponential backoff with jitter, honoring Retry-After."""

from datetime import UTC, datetime

import pytest

from scraper.backoff import RETRYABLE_STATUSES, backoff_delay, parse_retry_after


@pytest.mark.parametrize(("attempt", "low", "high"), [(0, 1, 2), (1, 2, 4), (2, 4, 8), (3, 8, 16)])
def test_delay_doubles_with_each_attempt(attempt, low, high):
    assert backoff_delay(attempt, base=2, rng=lambda: 0.0) == low     # smallest possible wait
    assert backoff_delay(attempt, base=2, rng=lambda: 1.0) == high    # largest possible wait


def test_delay_is_capped():
    assert backoff_delay(20, base=2, cap=120, rng=lambda: 1.0) == 120


def test_jitter_spreads_workers_out():
    delays = {round(backoff_delay(3, base=2), 3) for _ in range(50)}
    assert len(delays) > 40                       # 50 workers do not retry at the same moment
    assert all(8 <= d <= 16 for d in delays)


def test_retry_after_is_never_undercut():
    # the server asked for 30 s; exponential backoff alone would say 1-2 s
    for _ in range(20):
        assert backoff_delay(0, base=2, retry_after=30) >= 30
    # a short Retry-After does not shorten a longer backoff
    assert backoff_delay(4, base=2, retry_after=1, rng=lambda: 0.0) == 16


def test_parse_retry_after():
    assert parse_retry_after("4") == 4.0
    assert parse_retry_after(" 120 ") == 120.0
    now = datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC)
    assert parse_retry_after("Tue, 01 Dec 2026 10:00:30 GMT", now=now) == 30.0
    assert parse_retry_after("Tue, 01 Dec 2026 09:00:00 GMT", now=now) == 0.0   # date in the past
    assert parse_retry_after("999999") == 3600.0                                # absurd values capped
    assert parse_retry_after(None) is None
    assert parse_retry_after("soon") is None


def test_which_statuses_are_retried():
    assert {429, 503, 502, 504, 500} <= RETRYABLE_STATUSES
    assert not {400, 401, 403, 404, 410} & RETRYABLE_STATUSES
