// One document: title, source URL, site fields, the cleaned content, the version history (with links to
// every version), the fetch details and raw HTML, and the links from and to the page.

import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { withQuery, type DocumentDetail, type GraphNodeHit, type PageRaw, type VersionHistory } from "../api";
import { useAuth } from "../auth";
import Blocks from "../components/Blocks";
import FieldValue from "../components/FieldValue";
import { formatDate, shortHash } from "../format";
import { usePoll } from "../usePoll";

export default function DocumentPage() {
  const { id } = useParams();
  const { get } = useAuth();
  const doc = usePoll(() => get<DocumentDetail>(`/documents/${id}`), null, [id]);
  const history = usePoll(() => get<VersionHistory>(`/documents/${id}/versions`), null, [id]);
  const pageId = doc.data?.page_id;
  // Phase 2: the recipe's node in the knowledge graph, if the page was extracted
  const recipe = usePoll(
    () => (pageId ? get<GraphNodeHit[]>(withQuery("/graph/nodes", { page_id: pageId, type: "Recipe" }))
      : Promise.resolve([])),
    null, [pageId],
  );

  if (doc.error) return <p className="error">{doc.error}</p>;
  const d = doc.data;
  if (!d || String(d.id) !== id) return <p className="muted">Loading...</p>;
  const h = history.data;
  const latestId = h?.versions[h.versions.length - 1]?.id;

  return (
    <div className="document">
      <article className="stack">
        <div>
          <h1>{d.title}</h1>
          <p className="small">
            <span className="badge">{d.site}</span>{" "}
            <span className={`badge status-${d.status}`}>{d.status}</span>{" "}
            version {d.version} of {d.latest_version} · crawled {formatDate(d.crawled_at)}
          </p>
          <p className="small">
            Source: <a href={d.url} target="_blank" rel="noopener noreferrer" className="url">{d.url}</a>
          </p>
          {!d.is_latest && latestId && (
            <p className="notice">
              This is an older version. <Link to={`/documents/${latestId}`}>See the current version (v{d.latest_version})</Link>.
            </p>
          )}
          {d.status === "removed" && <p className="notice">This page has disappeared from the site; its history is kept.</p>}
        </div>

        {Object.keys(d.fields).length > 0 && (
          <section className="card">
            <h2>Recipe fields</h2>
            <FieldValue value={d.fields} />
          </section>
        )}

        <section className="card">
          <h2>Content</h2>
          <Blocks blocks={d.blocks} />
        </section>
      </article>

      <aside className="stack">
        {recipe.data && recipe.data.length > 0 && (
          <section className="card small">
            In the knowledge graph:{" "}
            {recipe.data.map((n) => (
              <Link key={n.id} to={`/graph?node=${n.id}`}>{n.name} ({n.degree} edges)</Link>
            ))}
          </section>
        )}
        <section className="card">
          <h2>Version history</h2>
          {h && (
            <table>
              <thead><tr><th>Version</th><th>Crawled</th><th>Changes</th></tr></thead>
              <tbody>
                {[...h.versions].reverse().map((v) => (
                  <tr key={v.id} className={v.id === d.id ? "selected" : ""}>
                    <td>
                      {v.id === d.id ? <b>v{v.version}</b> : <Link to={`/documents/${v.id}`}>v{v.version}</Link>}
                      {v.version === h.current_version && <span className="muted small"> current</span>}
                    </td>
                    <td className="small">{formatDate(v.crawled_at)}</td>
                    <td className="small">
                      <span className="ok-text">+{v.blocks_added}</span> <span className="error-text">-{v.blocks_removed}</span> blocks
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {h?.removed_at && <p className="small error-text">Removed on {formatDate(h.removed_at)}</p>}
          <p className="small muted">Content hash {shortHash(d.content_hash)}</p>
        </section>

        <RawPanel pageId={d.page_id} />

        <section className="card">
          <h2>Links</h2>
          <details>
            <summary>{d.links.length} links on this page</summary>
            <ul className="small tight">
              {d.links.map((l) => (
                <li key={l.url}>
                  <a href={l.url} target="_blank" rel="noopener noreferrer">{l.text || l.url}</a>
                  {!l.internal && <span className="muted"> (external)</span>}
                </li>
              ))}
            </ul>
          </details>
          <details>
            <summary>{d.linked_from.length} crawled pages link here</summary>
            <ul className="small tight">
              {d.linked_from.map((l) => <li key={l.page_id}><span className="url">{l.url}</span> ({l.text || "no text"})</li>)}
            </ul>
          </details>
        </section>
      </aside>
    </div>
  );
}

function RawPanel({ pageId }: { pageId: number }) {
  const { get } = useAuth();
  const raw = usePoll(() => get<PageRaw>(`/pages/${pageId}/raw?include_html=false`), null, [pageId]);
  const [html, setHtml] = useState<string | null>();
  const f = raw.data?.fetch;

  async function showHtml() {
    const full = await get<PageRaw>(`/pages/${pageId}/raw`);
    setHtml(full.html ?? "(no HTML stored)");
  }

  return (
    <section className="card">
      <h2>Fetch details</h2>
      {f ? (
        <dl className="fields small">
          <div><dt>HTTP status</dt><dd>{f.status_code}</dd></div>
          <div><dt>Fetched</dt><dd>{formatDate(f.fetched_at)}</dd></div>
          <div><dt>Duration</dt><dd>{f.elapsed_ms ?? "-"} ms</dd></div>
          <div><dt>Renderer</dt><dd>{f.renderer}</dd></div>
          <div><dt>Outcome</dt><dd>{f.outcome}</dd></div>
          {f.etag && <div><dt>ETag</dt><dd className="mono">{f.etag}</dd></div>}
          <div><dt>Fetches</dt><dd>{raw.data?.fetches.length}</dd></div>
        </dl>
      ) : (
        <p className="muted small">No fetch recorded.</p>
      )}
      {html === undefined ? (
        <button onClick={showHtml}>Show raw HTML ({raw.data?.html_size ?? 0} characters)</button>
      ) : (
        <pre className="raw">{html}</pre>
      )}
    </section>
  );
}
