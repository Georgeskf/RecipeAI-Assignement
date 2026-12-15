// The knowledge graph (Phase 2): find a node, see its neighbours up to 3 edges away, and for every edge
// the sentence of the page it was extracted from. The node, depth and "all edges" choice live in the URL
// (?node=12&depth=2&all=1), so a view can be bookmarked; the Ask page links its facts here.

import { useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { withQuery, type GraphEdge, type GraphNeighbors, type GraphNodeDetail, type GraphNodeHit,
  type GraphStats } from "../api";
import { useAuth } from "../auth";
import GraphView from "../components/GraphView";
import { edgeText, TYPE_COLORS, typeColor } from "../graph";
import { usePoll } from "../usePoll";

type Selected = { node: number } | { edge: number } | null;

function TypeBadge({ type }: { type: string }) {
  return <span className="badge" style={{ background: typeColor(type), color: "#fff" }}>{type}</span>;
}

function NodePanel({ id, onCenter, isCenter }: { id: number; onCenter: (id: number) => void; isCenter: boolean }) {
  const { get } = useAuth();
  const node = usePoll(() => get<GraphNodeDetail>(`/graph/nodes/${id}`), null, [id]);
  const n = node.data;
  if (node.error) return <p className="error">{node.error}</p>;
  if (!n || n.id !== id) return <p className="muted">Loading...</p>;
  return (
    <div className="stack">
      <div>
        <TypeBadge type={n.type} /> <b>{n.name}</b>
        {n.site && <> <span className="badge">{n.site}</span></>}
      </div>
      {!isCenter && <button onClick={() => onCenter(n.id)}>Show its neighbours</button>}
      {n.document_id && <Link to={`/documents/${n.document_id}`}>Open the recipe page</Link>}
      <p className="small muted">{n.edges_out} edges out, {n.edges_in} in · key <span className="mono">{n.key}</span></p>
      {Object.keys(n.properties).length > 0 && (
        <dl className="fields small">
          {Object.entries(n.properties).map(([k, v]) => (
            <div key={k}><dt>{k.replace(/_/g, " ")}</dt><dd>{v}</dd></div>
          ))}
        </dl>
      )}
      {n.aliases.length > 0 && <p className="small">Also called: {n.aliases.join(", ")}</p>}
      {n.evidence.length > 0 && (
        <div className="small">
          <b>Found on</b>
          <ul className="tight">
            {n.evidence.map((e) => (
              <li key={e.chunk_id}>
                {e.quote && <>"{e.quote}" · </>}<Link to={`/documents/${e.document_id}`}>{e.url.split("/").pop()} (v{e.version})</Link>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function EdgePanel({ edge, names }: { edge: GraphEdge; names: Map<number, string> }) {
  return (
    <div className="stack">
      <div>
        <b>{names.get(edge.source)}</b> <span className="badge">{edgeText(edge)}</span> <b>{names.get(edge.target)}</b>
      </div>
      {edge.evidence ? (
        <div className="small">
          <div className="muted">The page says:</div>
          <blockquote>"{edge.evidence.quote}"</blockquote>
          <Link to={`/documents/${edge.evidence.document_id}`}>Open the page (v{edge.evidence.version})</Link>{" "}
          <a href={edge.evidence.url} target="_blank" rel="noopener noreferrer" className="url muted">{edge.evidence.url}</a>
          {edge.n_evidence > 1 && <p className="muted">Found in {edge.n_evidence} chunks; the latest is shown.</p>}
        </div>
      ) : <p className="muted small">No evidence row.</p>}
    </div>
  );
}

export default function Graph() {
  const { get } = useAuth();
  const [params, setParams] = useSearchParams();
  const node = Number(params.get("node")) || null;
  const depth = Number(params.get("depth") ?? 1);
  const all = params.get("all") === "1";
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<Selected>(null);

  const stats = usePoll(() => get<GraphStats>("/graph/stats"), null, []);
  const hits = usePoll(
    () => (query ? get<GraphNodeHit[]>(withQuery("/graph/nodes", { q: query, limit: 25 })) : Promise.resolve([])),
    null, [query],
  );
  const graph = usePoll(
    () => (node ? get<GraphNeighbors>(withQuery(`/graph/nodes/${node}/neighbors`, { depth, all_edges: all || undefined }))
      : Promise.resolve(undefined)),
    null, [node, depth, all],
  );

  const go = (next: { node?: number | null; depth?: number; all?: boolean }) => {
    const m = { node, depth, all, ...next };
    const p: Record<string, string> = {};
    if (m.node) p.node = String(m.node);
    if (m.depth !== 1) p.depth = String(m.depth);
    if (m.all) p.all = "1";
    setParams(p);
    setSelected(m.node ? { node: m.node } : null);
  };

  function search(e: FormEvent) {
    e.preventDefault();
    setQuery(q.trim());
  }

  const g = graph.data && graph.data.center === node ? graph.data : undefined;
  const names = new Map(g?.nodes.map((n) => [n.id, n.name]) ?? []);
  const edge = selected && "edge" in selected ? g?.edges.find((e) => e.id === selected.edge) : undefined;
  const selectedNode = selected && "node" in selected ? selected.node : node;
  const s = stats.data;

  return (
    <div className="stack">
      <h1>Knowledge graph</h1>
      {s && (
        <p className="small muted">
          {Object.entries(s.nodes).map(([t, n]) => `${n.toLocaleString()} ${t}`).join(" · ")} nodes ·{" "}
          {Object.values(s.edges).reduce((a, b) => a + b, 0).toLocaleString()} edges ·{" "}
          {s.evidence.toLocaleString()} evidence rows · {s.merges} merges
        </p>
      )}
      <form className="row search" onSubmit={search}>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a node, e.g. utazi, Apple Pie I, Nigeria" />
        <button type="submit">Find</button>
      </form>
      {hits.error && <p className="error">{hits.error}</p>}
      {query && hits.data && (
        <div className="card">
          {hits.data.length === 0 ? <p className="muted">No node matches "{query}".</p> : (
            <ul className="hits">
              {hits.data.map((h) => (
                <li key={h.id}>
                  <button className="link" onClick={() => { go({ node: h.id }); setQuery(""); }}>{h.name}</button>{" "}
                  <TypeBadge type={h.type} /> <span className="small muted">{h.degree} edges{h.site && ` · ${h.site}`}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {node && (
        <>
          <div className="row">
            <label>
              Edges away
              <select value={depth} onChange={(e) => go({ depth: Number(e.target.value) })}>
                {[1, 2, 3].map((d) => <option key={d} value={d}>{d}</option>)}
              </select>
            </label>
            <label className="inline">
              <input type="checkbox" checked={all} onChange={(e) => go({ all: e.target.checked })} />
              also walk backwards along shared edges (salt → every recipe with salt)
            </label>
            <span className="legend small">
              {Object.keys(TYPE_COLORS).map((t) => <TypeBadge key={t} type={t} />)}
            </span>
          </div>
          {graph.error && <p className="error">{graph.error}</p>}
          {!g && !graph.error && <p className="muted">Loading...</p>}
          {g && (
            <>
              <p className="small muted">
                {g.nodes.length} nodes, {g.edges.length} edges
                {g.truncated && <> · showing the {g.nodes.length} closest of {g.reached.toLocaleString()} nodes reached</>}
                {" "}· click a node or an edge for details, double-click a node to center on it
              </p>
              <div className="graph-layout">
                <div className="card graph-box">
                  <GraphView data={g} onNode={(id) => setSelected({ node: id })} onEdge={(id) => setSelected({ edge: id })}
                             onCenter={(id) => go({ node: id })} />
                </div>
                <aside className="card">
                  {edge ? <EdgePanel edge={edge} names={names} />
                    : selectedNode ? <NodePanel id={selectedNode} isCenter={selectedNode === node} onCenter={(id) => go({ node: id })} />
                    : null}
                </aside>
              </div>
            </>
          )}
        </>
      )}
      {!node && !query && <p className="muted">Find a node to see its neighbours, or follow a "graph" link from an answer on the Ask page.</p>}
    </div>
  );
}
