"""Storing what the crawler found, in PostgreSQL: raw pages, document versions, tables, links.

PostgresStore offers the same three methods as the Redis PageStateStore, so the crawler does not care
where it stores: get(url), owner_of_content(hash) and record(outcome, crawl_id).

record() writes everything about one processed page in ONE transaction, with the page row locked:

    page        upserted; removed pages are marked, never deleted; a page that comes back is active again
    fetch       one row per (crawl, page): status, time, duration, renderer, raw HTML by hash
    raw HTML    stored once per distinct content (SHA-256 primary key)
    document    a new version only if the content hash differs from the page's current one
                (so a job that runs twice cannot create two versions); validated against the schema
                first; invalid documents go to rejected_documents with the reason
    tables      every table of the new version as rows and columns
    links       (source page, target URL) upserted with the link text and last time seen
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from .change import ChangeKind
from .cleaning import block_text
from .db.models import Document, DocumentTable, Fetch, Link, Page, RawContent, RejectedDocument
from .db.session import session_scope
from .extract import extract_from_html
from .schema import validate_document
from .sites import SiteConfig
from .state import PageState
from .urls import is_allowed_domain, url_hash

log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


class PostgresStore:
    def __init__(self, site: SiteConfig, engine: Engine | None = None):
        self.site = site
        self.engine = engine

    # ------------------------------------------------------------------ what the crawler reads

    def get(self, url: str) -> PageState | None:
        with session_scope(self.engine) as s:
            page = s.scalar(select(Page).where(Page.site_id == self.site.id, Page.url_hash == url_hash(url)))
            if page is None or (page.current_version == 0 and page.status != "removed"):
                return None
            return PageState(url, page.content_hash, page.etag, page.last_modified, page.current_version,
                             page.status == "removed")

    def owner_of_content(self, content_hash: str) -> str | None:
        with session_scope(self.engine) as s:
            return s.scalar(select(Page.url).where(Page.site_id == self.site.id, Page.status == "active",
                                                   Page.content_hash == content_hash).limit(1))

    def known_urls(self) -> list[str]:
        """Active pages with at least one stored version (re-checked by incremental crawls)."""
        with session_scope(self.engine) as s:
            query = select(Page.url).where(Page.site_id == self.site.id, Page.status == "active",
                                           Page.current_version > 0).order_by(Page.id)
            return list(s.scalars(query))

    # ------------------------------------------------------------------ writing a processed page

    def record(self, out, crawl_id: str | None = None) -> None:
        """Store a crawler.PageOutcome. Safe to call twice with the same outcome."""
        if out.skipped == "robots":          # nothing was fetched
            return
        url, now = out.job.url, _now()
        with session_scope(self.engine) as s:
            page = self._lock_page(s, url)
            fetch_id = self._record_fetch(s, page, out, crawl_id, now) if out.fetch else None
            if out.fetch:
                page.last_fetched_at, page.last_status = now, out.fetch.status

            if out.change is ChangeKind.REMOVED:
                if page.status != "removed":
                    page.status, page.removed_at = "removed", now
                    log.info("removed (kept with its history): %s", url)
            elif out.document is not None and out.skipped is None and out.change in (
                    ChangeKind.NEW, ChangeKind.CHANGED, ChangeKind.UNCHANGED):
                self._record_document(s, page, out, crawl_id, fetch_id, now)
            if out.fetch and 200 <= out.fetch.status < 300:     # validators for the next re-crawl
                page.etag, page.last_modified = out.fetch.etag, out.fetch.last_modified
            elif out.fetch and out.fetch.status == 304 and out.fetch.etag:
                page.etag = out.fetch.etag                         # a 304 may carry a refreshed ETag
            if out.links:
                self._record_links(s, page, out.links, now)

    def _lock_page(self, s, url: str) -> Page:
        s.execute(insert(Page).values(site_id=self.site.id, url_hash=url_hash(url), url=url, status="active",
                                      first_seen_at=_now(), current_version=0)
                  .on_conflict_do_nothing(constraint="uq_page"))
        return s.execute(select(Page).where(Page.site_id == self.site.id, Page.url_hash == url_hash(url))
                         .with_for_update()).scalar_one()

    def _record_fetch(self, s, page: Page, out, crawl_id: str | None, now: datetime) -> int:
        fetch = out.fetch
        raw_sha = None
        if fetch.html is not None:
            raw_sha = hashlib.sha256(fetch.html.encode("utf-8")).hexdigest()
            s.execute(insert(RawContent).values(sha256=raw_sha, html=fetch.html, size=len(fetch.html),
                                                created_at=now).on_conflict_do_nothing())
        outcome = out.skipped or (out.change.value if out.change else "links_only")
        values = {"page_id": page.id, "crawl_id": crawl_id, "status_code": fetch.status, "fetched_at": now,
                  "elapsed_ms": round(fetch.elapsed_s * 1000), "renderer": fetch.renderer,
                  "final_url": fetch.final_url, "etag": fetch.etag, "last_modified": fetch.last_modified,
                  "raw_sha256": raw_sha, "outcome": outcome}
        stmt = insert(Fetch).values(values)
        if crawl_id is not None:
            stmt = stmt.on_conflict_do_update(constraint="uq_fetch_per_crawl",
                                              set_={k: stmt.excluded[k] for k in values if k != "page_id"})
        return s.execute(stmt.returning(Fetch.id)).scalar_one()

    def _record_document(self, s, page: Page, out, crawl_id, fetch_id, now: datetime) -> None:
        if page.content_hash == out.content_hash and page.status == "active" and page.current_version > 0:
            return                                    # this content is already the current version
        version = page.current_version + 1
        fields = extract_from_html(out.fetch.html, self.site.fields) if out.fetch and out.fetch.html else {}
        doc, reason = validate_document(url=out.job.url, site_id=self.site.id, title=out.document.title,
                                        blocks=out.document.blocks, content_hash=out.content_hash,
                                        crawled_at=now, version=version, fields=fields)
        if doc is None:
            log.warning("rejected document %s: %s", out.job.url, reason)
            stmt = insert(RejectedDocument).values(crawl_id=crawl_id, site_id=self.site.id,
                                                   url_hash=url_hash(out.job.url), url=out.job.url,
                                                   reason=reason, rejected_at=now)
            s.execute(stmt.on_conflict_do_update(constraint="uq_rejected",
                                                 set_={"reason": stmt.excluded.reason,
                                                       "rejected_at": stmt.excluded.rejected_at}))
            return
        row = Document(page_id=page.id, site_id=self.site.id, url=out.job.url, version=version,
                       title=doc.title, blocks=out.document.blocks, fields=fields,
                       text="\n".join(block_text(b) for b in out.document.blocks),
                       content_hash=out.content_hash, crawled_at=now, crawl_id=crawl_id, fetch_id=fetch_id)
        s.add(row)
        s.flush()
        tables = [b for b in out.document.blocks if b["type"] == "table"]
        for position, t in enumerate(tables):
            n_cols = max([len(r) for r in t["rows"]] + [len(t.get("header") or [])])
            s.add(DocumentTable(document_id=row.id, position=position, caption=t.get("caption"),
                                header=t.get("header"), rows=t["rows"], n_rows=len(t["rows"]), n_cols=n_cols))
        page.content_hash, page.current_version, page.current_document_id = out.content_hash, version, row.id
        page.status, page.removed_at = "active", None
        out.version, out.document_id = version, row.id

    def _record_links(self, s, page: Page, links, now: datetime) -> None:
        rows = {url_hash(link.url): {"source_page_id": page.id, "target_url": link.url,
                                     "target_url_hash": url_hash(link.url), "text": link.text,
                                     "internal": is_allowed_domain(link.url, list(self.site.allowed_domains)),
                                     "first_seen_at": now, "last_seen_at": now} for link in links}
        stmt = insert(Link).values(list(rows.values()))
        s.execute(stmt.on_conflict_do_update(constraint="uq_link",
                                             set_={"text": stmt.excluded.text,
                                                   "last_seen_at": stmt.excluded.last_seen_at}))
