// Browse documents (the current version of every page) with filters; filters live in the URL.

import { Link, useSearchParams } from "react-router-dom";
import { withQuery, type DocumentSummary } from "../api";
import { useAuth } from "../auth";
import Pager from "../components/Pager";
import SiteSelect from "../components/SiteSelect";
import { formatDate } from "../format";
import { usePoll } from "../usePoll";

const PAGE_SIZE = 25;

export default function Documents() {
  const { get } = useAuth();
  const [params, setParams] = useSearchParams();
  const filters = {
    site: params.get("site") ?? "",
    status: params.get("status") ?? "",
    title: params.get("title") ?? "",
    min_version: params.get("min_version") ?? "",
  };
  const page = Number(params.get("page") ?? 1);
  const list = usePoll(
    () => get<{ total: number; items: DocumentSummary[] }>(
      withQuery("/documents", { ...filters, page, page_size: PAGE_SIZE, sort: "crawled_at", order: "desc" })),
    null,
    [params.toString()],
  );

  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (key !== "page") next.delete("page");
    setParams(next);
  };

  return (
    <div className="stack">
      <h1>Documents</h1>
      <div className="row">
        <SiteSelect value={filters.site} onChange={(v) => set("site", v)} />
        <select value={filters.status} onChange={(e) => set("status", e.target.value)} aria-label="Status">
          <option value="">Active and removed</option>
          <option value="active">Active</option>
          <option value="removed">Removed</option>
        </select>
        <select value={filters.min_version} onChange={(e) => set("min_version", e.target.value)} aria-label="Versions">
          <option value="">Any number of versions</option>
          <option value="2">Changed at least once (2+ versions)</option>
        </select>
        <input placeholder="Title contains..." defaultValue={filters.title}
          onKeyDown={(e) => { if (e.key === "Enter") set("title", e.currentTarget.value.trim()); }} />
      </div>
      {list.error && <p className="error">{list.error}</p>}
      {list.data && (
        <>
          <p className="muted">{list.data.total} documents</p>
          <table>
            <thead><tr><th>Title</th><th>Site</th><th>Version</th><th>Status</th><th>Crawled</th></tr></thead>
            <tbody>
              {list.data.items.map((d) => (
                <tr key={d.id}>
                  <td><Link to={`/documents/${d.id}`}>{d.title}</Link></td>
                  <td>{d.site}</td>
                  <td>v{d.version}</td>
                  <td><span className={`badge status-${d.status}`}>{d.status}</span></td>
                  <td className="small">{formatDate(d.crawled_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <Pager page={page} pageSize={PAGE_SIZE} total={list.data.total} onPage={(p) => set("page", String(p))} />
        </>
      )}
    </div>
  );
}
