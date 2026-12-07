"""Cleaned documents (viewer): list with filters and pages, one document, its version history, its chunks."""

from __future__ import annotations

import json
from collections import Counter
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select

from ...db.models import ChunkRow, Document, DocumentTable, Link, Page
from ...db.session import session_scope
from .. import schemas
from ..deps import DB, viewer

router = APIRouter(prefix="/documents", tags=["documents"], dependencies=[Depends(viewer)])

SORTS = {"crawled_at": Document.crawled_at, "title": Document.title, "version": Document.version,
         "id": Document.id}


def _summary(d: Document, page_status: str) -> schemas.DocumentSummary:
    return schemas.DocumentSummary(id=d.id, page_id=d.page_id, site=d.site_id, url=d.url, title=d.title,
                                   version=d.version, status=page_status, crawled_at=d.crawled_at,
                                   content_hash=d.content_hash)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("", response_model=schemas.DocumentList)
def list_documents(
    engine: DB,
    site: str | None = None,
    status_: Literal["active", "removed"] | None = Query(None, alias="status"),
    title: str | None = Query(None, description="part of the title (case-insensitive); for keyword search "
                                                "in the content use /search"),
    min_version: int | None = Query(None, ge=1, description="e.g. 2: only pages that changed at least once"),
    has_field: str | None = Query(None, description="only documents with this site field, e.g. ingredients"),
    sort: Literal["crawled_at", "title", "version", "id"] = "crawled_at",
    order: Literal["asc", "desc"] = "desc",
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> schemas.DocumentList:
    """The current version of every page, filterable and paginated."""
    q = select(Document, Page.status).join(Page, Page.current_document_id == Document.id)
    if site:
        q = q.where(Document.site_id == site)
    if status_:
        q = q.where(Page.status == status_)
    if title:
        q = q.where(Document.title.ilike(f"%{_escape_like(title)}%", escape="\\"))
    if min_version:
        q = q.where(Document.version >= min_version)
    if has_field:
        q = q.where(Document.fields.has_key(has_field))
    column = SORTS[sort]
    q = q.order_by(column.asc() if order == "asc" else column.desc(), Document.id)
    with session_scope(engine) as s:
        total = s.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
        rows = s.execute(q.limit(page_size).offset((page - 1) * page_size)).all()
        items = [_summary(d, st) for d, st in rows]
    return schemas.DocumentList(total=total, page=page, page_size=page_size, items=items)


@router.get("/{document_id}", response_model=schemas.DocumentDetail)
def get_document(document_id: int, engine: DB) -> schemas.DocumentDetail:
    """One version of a document: cleaned blocks, site fields, tables, the links on the page and the
    crawled pages that link to it. Older versions have their own id (see /versions)."""
    with session_scope(engine) as s:
        d = s.get(Document, document_id)
        if d is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no document {document_id}")
        page = s.get(Page, d.page_id)
        tables = s.scalars(select(DocumentTable).where(DocumentTable.document_id == d.id)
                           .order_by(DocumentTable.position)).all()
        links = s.scalars(select(Link).where(Link.source_page_id == page.id)
                          .order_by(Link.id).limit(1000)).all()
        incoming = s.execute(select(Page.id, Page.url, Link.text).join(Link, Link.source_page_id == Page.id)
                             .where(Link.target_url_hash == page.url_hash, Page.id != page.id)
                             .order_by(Page.id).limit(200)).all()
        return schemas.DocumentDetail(
            **_summary(d, page.status).model_dump(),
            latest_version=page.current_version, is_latest=page.current_document_id == d.id,
            crawl_id=d.crawl_id, blocks=d.blocks, fields=d.fields or {},
            tables=[schemas.Table(position=t.position, caption=t.caption, header=t.header, rows=t.rows,
                                  n_rows=t.n_rows, n_cols=t.n_cols) for t in tables],
            links=[schemas.LinkOut(url=link.target_url, text=link.text, internal=link.internal)
                   for link in links],
            linked_from=[schemas.LinkIn(page_id=pid, url=url, text=text) for pid, url, text in incoming],
        )


def _block_keys(blocks: list[dict]) -> Counter:
    return Counter(json.dumps(b, sort_keys=True, ensure_ascii=False) for b in blocks)


@router.get("/{document_id}/versions", response_model=schemas.VersionHistory)
def get_versions(document_id: int, engine: DB) -> schemas.VersionHistory:
    """Every stored version of this document's page, oldest first, with how many blocks each version
    added and removed compared with the one before. Works with the id of any version."""
    with session_scope(engine) as s:
        d = s.get(Document, document_id)
        if d is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no document {document_id}")
        page = s.get(Page, d.page_id)
        docs = s.scalars(select(Document).where(Document.page_id == page.id).order_by(Document.version)).all()
        versions, previous = [], Counter()
        for v in docs:
            keys = _block_keys(v.blocks)
            versions.append(schemas.Version(
                id=v.id, version=v.version, title=v.title, crawled_at=v.crawled_at,
                content_hash=v.content_hash, crawl_id=v.crawl_id, blocks=len(v.blocks),
                blocks_added=sum((keys - previous).values()), blocks_removed=sum((previous - keys).values())))
            previous = keys
        return schemas.VersionHistory(page_id=page.id, site=page.site_id, url=page.url, status=page.status,
                                      removed_at=page.removed_at, current_version=page.current_version,
                                      versions=versions)


@router.get("/{document_id}/chunks", response_model=schemas.ChunkList)
def get_chunks(document_id: int, engine: DB,
               scheme: Literal["sections", "windows"] = "sections") -> schemas.ChunkList:
    """How this version is cut for retrieval (Phase 2): each chunk with its heading path. Scheme
    `sections` follows the headings; `windows` slides over whole sentences with some overlap."""
    with session_scope(engine) as s:
        d = s.get(Document, document_id)
        if d is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no document {document_id}")
        rows = s.scalars(select(ChunkRow).where(ChunkRow.document_id == d.id, ChunkRow.scheme == scheme)
                         .order_by(ChunkRow.position)).all()
        return schemas.ChunkList(
            document_id=d.id, version=d.version, url=d.url, scheme=scheme,
            chunks=[schemas.ChunkOut(position=r.position, heading_path=r.heading_path, text=r.text,
                                     n_tokens=r.n_tokens, source_url=r.source_url) for r in rows])
