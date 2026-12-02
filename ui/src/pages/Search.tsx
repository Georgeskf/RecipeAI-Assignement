// Keyword search. The query, site and page live in the URL (?q=...&site=...&page=...), so a search can
// be bookmarked or shared and the back button works.
//
// Titles and snippets come from the API already HTML-escaped, with only <mark> tags added around the
// matched words (scraper/search.py), which is why they can be inserted as HTML here.

import { useEffect, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { withQuery, type SearchResults } from "../api";
import { useAuth } from "../auth";
import Pager from "../components/Pager";
import SiteSelect from "../components/SiteSelect";
import { formatDate } from "../format";
import { usePoll } from "../usePoll";

const PAGE_SIZE = 10;

export default function Search() {
  const { get } = useAuth();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const site = params.get("site") ?? "";
  const page = Number(params.get("page") ?? 1);
  const [text, setText] = useState(q);
  useEffect(() => setText(q), [q]);

  const results = usePoll(
    () => (q ? get<SearchResults>(withQuery("/search", { q, site, page, page_size: PAGE_SIZE })) : Promise.resolve(undefined)),
    null,
    [q, site, page],
  );

  const go = (next: { q?: string; site?: string; page?: number }) => {
    const merged = { q, site, page: 1, ...next };
    setParams(Object.fromEntries(Object.entries(merged).filter(([, v]) => v !== "" && v !== 1).map(([k, v]) => [k, String(v)])));
  };

  function submit(e: FormEvent) {
    e.preventDefault();
    go({ q: text.trim() });
  }

  const r = results.data;
  return (
    <div className="stack">
      <h1>Search</h1>
      <form className="row search" onSubmit={submit}>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder='e.g. chickpea lemon, "olive oil", soup -tomato' autoFocus />
        <SiteSelect value={site} onChange={(s) => go({ site: s })} />
        <button type="submit">Search</button>
      </form>
      <p className="muted small">
        Words are matched by their stem ("chickpeas" finds "chickpea"). Use "quotes" for a phrase, -word to
        exclude a word, or to accept either word.
      </p>

      {results.error && <p className="error">{results.error}</p>}
      {q && results.loading && <p className="muted">Searching...</p>}
      {r && (
        <>
          <p className="muted">
            {r.total} result{r.total === 1 ? "" : "s"} for <b>{r.query}</b>{site && <> on <b>{site}</b></>}
          </p>
          <ol className="results" start={(page - 1) * PAGE_SIZE + 1}>
            {r.items.map((hit) => (
              <li key={hit.document_id} className="card">
                <Link to={`/documents/${hit.document_id}`} className="title" dangerouslySetInnerHTML={{ __html: hit.title_highlight }} />
                <div className="small muted">
                  <span className="badge">{hit.site}</span> v{hit.version} · {formatDate(hit.crawled_at)} ·{" "}
                  <span className="url">{hit.url}</span>
                </div>
                <p className="snippet" dangerouslySetInnerHTML={{ __html: hit.snippet }} />
              </li>
            ))}
          </ol>
          <Pager page={page} pageSize={PAGE_SIZE} total={r.total} onPage={(p) => go({ page: p })} />
        </>
      )}
    </div>
  );
}
