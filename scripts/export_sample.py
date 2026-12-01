"""Sample data export (deliverable): the latest version of N documents per site, as JSON Lines.

    docker compose exec api python scripts/export_sample.py --per-site 100 --out /tmp/sample-data
    docker compose cp api:/tmp/sample-data ./sample-data

The export in this repository (sample-data/) comes from real crawls on 2026-12-02.

Writes one <site>.jsonl per site (one document per line: url, title, version, crawl time, content hash,
blocks, site fields, tables as rows/columns, outgoing links, and the full version history) and a
summary.json with counts. Documents with several versions are exported first, so the
"one document with several versions" is easy to find.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from sqlalchemy import func, select

from scraper.db.models import Document, DocumentTable, Link, Page
from scraper.db.session import session_scope


def export_site(s, site_id: str, limit: int) -> list[dict]:
    pages = s.scalars(select(Page).where(Page.site_id == site_id, Page.current_version > 0)
                      .order_by(Page.current_version.desc(), Page.id).limit(limit)).all()
    out = []
    for page in pages:
        versions = s.scalars(select(Document).where(Document.page_id == page.id)
                             .order_by(Document.version)).all()
        latest = versions[-1]
        tables = s.scalars(select(DocumentTable).where(DocumentTable.document_id == latest.id)
                           .order_by(DocumentTable.position)).all()
        links = s.scalars(select(Link).where(Link.source_page_id == page.id).order_by(Link.id)).all()
        out.append({
            "id": latest.id, "url": page.url, "site": site_id, "status": page.status,
            "title": latest.title, "version": latest.version, "crawled_at": latest.crawled_at.isoformat(),
            "content_hash": latest.content_hash, "blocks": latest.blocks, "fields": latest.fields,
            "tables": [{"caption": t.caption, "header": t.header, "rows": t.rows} for t in tables],
            "links": [{"url": link.target_url, "text": link.text, "internal": link.internal}
                      for link in links],
            "versions": [{"version": v.version, "crawled_at": v.crawled_at.isoformat(), "title": v.title,
                          "content_hash": v.content_hash, "blocks": v.blocks} for v in versions],
        })
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--per-site", type=int, default=100)
    parser.add_argument("--out", default="sample-data")
    args = parser.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = {}
    with session_scope() as s:
        sites = s.scalars(select(Page.site_id).where(Page.current_version > 0).distinct()).all()
        for site_id in sorted(sites):
            docs = export_site(s, site_id, args.per_site)
            with open(out_dir / f"{site_id}.jsonl", "w", encoding="utf-8") as f:
                for doc in docs:
                    f.write(json.dumps(doc, ensure_ascii=False) + "\n")
            summary[site_id] = {
                "exported": len(docs),
                "documents_in_database": s.scalar(select(func.count()).select_from(Document)
                                                  .where(Document.site_id == site_id)),
                "pages_in_database": s.scalar(select(func.count()).select_from(Page)
                                              .where(Page.site_id == site_id)),
                "with_several_versions": sum(1 for d in docs if len(d["versions"]) > 1),
                "with_tables": sum(1 for d in docs if d["tables"]),
                "with_fields": sum(1 for d in docs if d["fields"]),
            }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
