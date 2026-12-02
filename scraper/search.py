"""Keyword search over the documents, with a real full-text index (Task 5).

PostgreSQL keeps a tsvector per document (documents.search_vector, GIN index; see db/models.py):

    websearch_to_tsquery   turns what the user typed into a query: `chickpea lemon` (both words),
                           `"olive oil"` (phrase), `soup -tomato` (without), `rice or quinoa`
    @@                     uses the GIN index to find matching documents (no LIKE '%term%' scan)
    ts_rank_cd             orders them: title matches count more than body matches
    ts_headline            cuts the best passages around the matched words: the snippets

Only the current version of each page is searched; old versions stay reachable through
/documents/{id}/versions. Snippets are made safe for HTML: the page text is escaped and only our own
<mark> tags are added around the matched words.
"""

from __future__ import annotations

import html
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from .db.session import session_scope

_START, _STOP = "⟦", "⟧"           # ⟦ ⟧ mark the matches, replaced by <mark> after escaping
_SNIPPET = (f'StartSel="{_START}", StopSel="{_STOP}", MaxWords=30, MinWords=12, '
            'MaxFragments=2, FragmentDelimiter=" … "')
_TITLE = f'StartSel="{_START}", StopSel="{_STOP}", HighlightAll=true'

_FILTER = """
    FROM documents d
    JOIN pages p ON p.current_document_id = d.id
    CROSS JOIN query
    WHERE d.search_vector @@ query.tsq
      AND (CAST(:site AS text) IS NULL OR d.site_id = :site)
      AND (:include_removed OR p.status = 'active')
"""
_QUERY = "WITH query AS (SELECT websearch_to_tsquery('english', :q) AS tsq)"

SEARCH_SQL = f"""
{_QUERY},
hits AS (
    SELECT d.id, d.page_id, d.site_id, d.url, d.title, d.version, d.crawled_at, d.text, p.status,
           ts_rank_cd(d.search_vector, query.tsq, 32) AS rank
    {_FILTER}
    ORDER BY rank DESC, d.id
    LIMIT :limit OFFSET :offset
)
SELECT hits.id, hits.page_id, hits.site_id, hits.url, hits.title, hits.version, hits.crawled_at,
       hits.status, hits.rank,
       ts_headline('english', hits.title, query.tsq, :title_options) AS title_highlight,
       ts_headline('english', hits.text, query.tsq, :snippet_options) AS snippet
FROM hits CROSS JOIN query
ORDER BY hits.rank DESC, hits.id
"""

COUNT_SQL = f"{_QUERY} SELECT count(*) {_FILTER}"


def safe_highlight(fragment: str) -> str:
    """Escape the text (a page may contain '<script>'), then turn our markers into <mark> tags.
    Line breaks between blocks become " · " so a snippet reads as one line."""
    one_line = re.sub(r"\s*\n\s*", " · ", (fragment or "").strip())
    return html.escape(one_line).replace(_START, "<mark>").replace(_STOP, "</mark>")


def search(engine: Engine | None, q: str, site: str | None = None, limit: int = 20, offset: int = 0,
           include_removed: bool = False) -> dict[str, Any]:
    params = {"q": q, "site": site, "include_removed": include_removed}
    with session_scope(engine) as s:
        total = s.execute(text(COUNT_SQL), params).scalar_one()
        rows = s.execute(text(SEARCH_SQL), {**params, "limit": limit, "offset": offset,
                                            "snippet_options": _SNIPPET, "title_options": _TITLE}).all()
    items = [{
        "document_id": r.id, "page_id": r.page_id, "site": r.site_id, "url": r.url, "title": r.title,
        "title_highlight": safe_highlight(r.title_highlight), "snippet": safe_highlight(r.snippet),
        "version": r.version, "status": r.status, "crawled_at": r.crawled_at, "rank": round(r.rank, 4),
    } for r in rows]
    return {"query": q, "total": total, "items": items}
