"""Change detection for re-crawls.

Two layers, cheapest first:
1. HTTP validators. If we stored the page's ETag / Last-Modified, the next request sends
   If-None-Match / If-Modified-Since. A server that supports them answers
   304 Not Modified with no body: nothing to download, parse or store.
2. Content hash. If the server does not support validators (or answers 200 anyway), the page is
   cleaned and its content hash (see cleaning.content_hash) is compared with the stored one.
   Only a different hash creates a new version.
"""

from __future__ import annotations

from enum import StrEnum


class ChangeKind(StrEnum):
    NEW = "new"                    # first time we store this page
    CHANGED = "changed"            # content hash differs -> new version
    UNCHANGED = "unchanged"        # fetched again, same content hash -> nothing stored
    NOT_MODIFIED = "not_modified"  # server answered 304 to our conditional request
    REMOVED = "removed"            # page we had now answers 404/410 -> mark removed, keep history
    NOT_FOUND = "not_found"        # 404/410 for a page we never had


GONE_STATUSES = {404, 410}


def conditional_headers(etag: str | None, last_modified: str | None) -> dict[str, str]:
    """Headers for a conditional re-fetch, built from the validators stored at the last fetch."""
    headers: dict[str, str] = {}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    return headers


def detect_change(status: int, new_hash: str | None, previous_hash: str | None) -> ChangeKind:
    """Classify the result of a (re-)fetch.

    status:        final HTTP status of the fetch
    new_hash:      content hash of the cleaned page (None when there is no body, e.g. 304/404)
    previous_hash: content hash of the latest stored version (None if we never stored the page)

    Errors such as 429 or 5xx are not changes; they are retried before this is called.
    """
    if status == 304:
        if previous_hash is None:
            raise ValueError("304 Not Modified without a stored version")
        return ChangeKind.NOT_MODIFIED
    if status in GONE_STATUSES:
        return ChangeKind.REMOVED if previous_hash else ChangeKind.NOT_FOUND
    if not 200 <= status < 300:
        raise ValueError(f"status {status} is an error, not a content change")
    if new_hash is None:
        raise ValueError("a 2xx response needs a content hash")
    if previous_hash is None:
        return ChangeKind.NEW
    return ChangeKind.UNCHANGED if new_hash == previous_hash else ChangeKind.CHANGED
