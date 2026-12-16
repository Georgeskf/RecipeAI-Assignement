// Dashboard. Everyone: queue length, active workers, crawls with live progress, the selected crawl's
// errors, documents per site. Admins also: start a crawl, and the failed jobs (dead-letter queue) with a
// retry button. Refreshed every 3 seconds.

import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { withQuery, type Crawl, type CrawlDetail, type DeadLetter, type Paged, type Site, type Stats } from "../api";
import { useAuth } from "../auth";
import Progress from "../components/Progress";
import { formatDate, formatSeconds } from "../format";
import { usePoll } from "../usePoll";

const REFRESH_MS = 3000;
const CRAWLS_SHOWN = 100;   // the API returns at most 100 per request

export default function Dashboard() {
  const { get, isAdmin } = useAuth();
  const stats = usePoll(() => get<Stats>("/stats"), REFRESH_MS, []);
  const crawls = usePoll(() => get<Paged<Crawl>>(`/crawls?limit=${CRAWLS_SHOWN}`), REFRESH_MS, []);
  const [selected, setSelected] = useState<string>();
  const latest = crawls.data?.items[0]?.id;
  const shown = selected ?? latest;

  const s = stats.data;
  return (
    <div className="stack">
      <div className="row between">
        <h1>Dashboard</h1>
        <span className="muted small">
          {stats.error ? <span className="error-text">API unreachable: {stats.error}</span> : <>live · updated {stats.updatedAt?.toLocaleTimeString() ?? "..."}</>}
        </span>
      </div>

      <div className="cards">
        <Card label="Jobs in queue" value={s?.queue_length} />
        <Card label="Active workers" value={s?.active_workers} />
        <Card label="Running crawls" value={s?.running_crawls} />
        <Card label="Failed jobs (dead-letter queue)" value={s?.dead_letters} alert={!!s?.dead_letters} />
      </div>

      {isAdmin && <StartCrawl onStarted={(id) => { setSelected(id); crawls.refresh(); stats.refresh(); }} />}

      <section className="card">
        <h2>Crawls {crawls.data && <span className="muted">({crawls.data.total})</span>}</h2>
        {crawls.data && crawls.data.total > crawls.data.items.length && (
          <p className="muted small">Showing the newest {crawls.data.items.length} of {crawls.data.total}.</p>
        )}
        {crawls.error && <p className="error">{crawls.error}</p>}
        {crawls.data && crawls.data.items.length === 0 && <p className="muted">No crawls yet.</p>}
        {crawls.data && crawls.data.items.length > 0 && (
          <div className="scroll">
          <table className="clickable">
            <thead>
              <tr><th>Crawl</th><th>Site</th><th>Mode</th><th>Status</th><th>Progress</th><th>Time</th><th>Started</th></tr>
            </thead>
            <tbody>
              {crawls.data.items.map((c) => (
                <tr key={c.id} onClick={() => setSelected(c.id)} className={c.id === shown ? "selected" : ""}>
                  <td className="mono">{c.id}</td>
                  <td>{c.site}</td>
                  <td>{c.mode}</td>
                  <td><span className={`badge status-${c.status}`}>{c.status}</span></td>
                  <td><Progress progress={c.progress} /></td>
                  <td>{formatSeconds(c.seconds)}</td>
                  <td className="small">{formatDate(c.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        )}
      </section>

      {shown && <CrawlPanel id={shown} tick={crawls.updatedAt} />}

      {isAdmin && <DeadLetters onRetried={() => { stats.refresh(); crawls.refresh(); }} />}

      <div className="columns">
        <section className="card">
          <h2>Workers</h2>
          {s && s.workers.length === 0 && <p className="muted">No worker is alive.</p>}
          {s && s.workers.length > 0 && (
            <table>
              <thead><tr><th>Container</th><th>Jobs done</th><th>Now</th></tr></thead>
              <tbody>
                {s.workers.map((w) => (
                  <tr key={w.hostname}>
                    <td className="mono">{w.hostname}</td>
                    <td>{w.jobs_done ?? "-"}</td>
                    <td className="small url">{w.current_url ?? <span className="muted">idle</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
        <section className="card">
          <h2>Documents per site</h2>
          {s && (
            <table>
              <thead><tr><th>Site</th><th>Pages</th><th>Documents</th><th>Removed</th></tr></thead>
              <tbody>
                {s.sites.map((x) => (
                  <tr key={x.site}>
                    <td><Link to={withQuery("/documents", { site: x.site })}>{x.site}</Link></td>
                    <td>{x.pages}</td><td>{x.documents}</td><td>{x.removed}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>
    </div>
  );
}

function Card({ label, value, alert }: { label: string; value: number | null | undefined; alert?: boolean }) {
  return (
    <div className={`card stat ${alert ? "alert" : ""}`}>
      <div className="value">{value ?? "-"}</div>
      <div className="muted small">{label}</div>
    </div>
  );
}

// Reloaded each time the crawl list reloads (`tick`), so the panel and the table always agree.
function CrawlPanel({ id, tick }: { id: string; tick: Date | undefined }) {
  const { get } = useAuth();
  const detail = usePoll(() => get<CrawlDetail>(`/crawls/${id}`), null, [id, tick?.getTime()]);
  const d = detail.data;
  if (detail.error) return <p className="error">{detail.error}</p>;
  if (!d || d.id !== id) return null;
  return (
    <section className="card">
      <h2>
        Crawl <span className="mono">{d.id}</span> · {d.site} · {d.mode}
      </h2>
      <Progress progress={d.progress} />
      <p className="small">
        <b>{d.documents_saved}</b> document versions saved · outcomes:{" "}
        {Object.entries(d.outcomes).map(([k, v]) => `${k} ${v}`).join(", ") || "none yet"}
        {d.dead_letters > 0 && <span className="error-text"> · {d.dead_letters} in the dead-letter queue</span>}
      </p>
      <h3>Errors {d.errors.length > 0 && <span className="badge status-failed">{d.errors.length}</span>}</h3>
      {d.errors.length === 0 ? (
        <p className="muted">No errors.</p>
      ) : (
        <table>
          <thead><tr><th>URL</th><th>Status</th><th>Attempts</th><th>HTTP</th><th>Last error</th></tr></thead>
          <tbody>
            {d.errors.map((e) => (
              <tr key={e.url}>
                <td className="small url"><a href={e.url} target="_blank" rel="noopener noreferrer">{e.url}</a></td>
                <td><span className={`badge status-${e.status}`}>{e.status}</span></td>
                <td>{e.attempts}</td>
                <td>{e.http_status ?? "-"}</td>
                <td className="small">{e.last_error}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {d.rejected.length > 0 && (
        <>
          <h3>Rejected by the schema</h3>
          <ul className="small">
            {d.rejected.map((r) => <li key={r.url}>{r.url}: {r.reason}</li>)}
          </ul>
        </>
      )}
    </section>
  );
}

function StartCrawl({ onStarted }: { onStarted: (id: string) => void }) {
  const { get, post } = useAuth();
  const [sites, setSites] = useState<Site[]>([]);
  const [site, setSite] = useState("");
  const [mode, setMode] = useState("full");
  const [maxPages, setMaxPages] = useState("");
  const [message, setMessage] = useState<{ ok: boolean; text: string }>();
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    get<Site[]>("/sites").then((list) => {
      setSites(list);
      setSite((current) => current || list[0]?.id || "");
    }).catch((e) => setMessage({ ok: false, text: String(e.message ?? e) }));
  }, [get]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      const body = { site, mode, max_pages: maxPages ? Number(maxPages) : null };
      const crawl = await post<Crawl>("/crawls", body);
      setMessage({ ok: true, text: `Started crawl ${crawl.id} (${crawl.site}, ${crawl.mode}).` });
      onStarted(crawl.id);
    } catch (err) {
      setMessage({ ok: false, text: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card admin">
      <h2>Start a crawl <span className="badge role-admin">admin</span></h2>
      <form className="row" onSubmit={submit}>
        <label>
          Site
          <select value={site} onChange={(e) => setSite(e.target.value)}>
            {sites.map((x) => <option key={x.id} value={x.id}>{x.name} ({x.id})</option>)}
          </select>
        </label>
        <label>
          Mode
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="full">full</option>
            <option value="incremental">incremental (re-check known pages)</option>
          </select>
        </label>
        <label>
          Max pages
          <input type="number" min={1} placeholder="site default" value={maxPages} onChange={(e) => setMaxPages(e.target.value)} />
        </label>
        <button type="submit" disabled={busy || !site}>{busy ? "Starting..." : "Start crawl"}</button>
      </form>
      {message && <p className={message.ok ? "ok" : "error"}>{message.text}</p>}
    </section>
  );
}

function DeadLetters({ onRetried }: { onRetried: () => void }) {
  const { get, post } = useAuth();
  const dlq = usePoll(() => get<Paged<DeadLetter>>("/dlq?limit=50"), REFRESH_MS, []);
  const [message, setMessage] = useState<{ ok: boolean; text: string }>();

  async function retry(d: DeadLetter) {
    try {
      await post(`/dlq/${d.id}/retry`);
      setMessage({ ok: true, text: `Sent back to the queue: ${d.url}` });
      dlq.refresh();
      onRetried();
    } catch (err) {
      setMessage({ ok: false, text: err instanceof Error ? err.message : String(err) });
    }
  }

  return (
    <section className="card admin">
      <h2>Failed jobs (dead-letter queue) <span className="badge role-admin">admin</span></h2>
      {message && <p className={message.ok ? "ok" : "error"}>{message.text}</p>}
      {dlq.error && <p className="error">{dlq.error}</p>}
      {dlq.data && dlq.data.items.length === 0 && <p className="muted">No failed jobs.</p>}
      {dlq.data && dlq.data.items.length > 0 && (
        <div className="scroll">
        <table>
          <thead><tr><th>Job</th><th>URL</th><th>Site</th><th>Attempts</th><th>Error</th><th>Failed at</th><th /></tr></thead>
          <tbody>
            {dlq.data.items.map((d) => (
              <tr key={d.id}>
                <td>{d.job === "index" || d.job === "extract" ? `${d.job} (doc ${d.document_id})` : d.job}</td>
                <td className="small url">{d.url}</td>
                <td>{d.site}</td>
                <td>{d.attempts}</td>
                <td className="small">{d.error_kind}{d.http_status ? ` ${d.http_status}` : ""}: {d.last_error}</td>
                <td className="small">{formatDate(d.failed_at)}</td>
                <td><button onClick={() => retry(d)}>Retry</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      )}
    </section>
  );
}
