// One answered question: the answer with clickable [n] markers, the citations (page, version, heading
// path, excerpt), and every source the model was given: graph facts (mode=graph) and passages.

import { Link } from "react-router-dom";
import type { Ask, AskSource } from "../api";
import { formatSeconds } from "../format";
import { answerParts } from "../graph";

const MODE_NAMES = { rag: "RAG", graph: "GraphRAG" } as const;

function PageLink({ s }: { s: { document_id: number; url: string; version: number } }) {
  return (
    <>
      <Link to={`/documents/${s.document_id}`}>open (v{s.version})</Link>{" "}
      <a href={s.url} target="_blank" rel="noopener noreferrer" className="url small muted">{s.url}</a>
    </>
  );
}

function Facts({ facts, cited }: { facts: AskSource[]; cited: Set<number> }) {
  return (
    <div className="scroll">
      <table className="small">
        <thead>
          <tr><th>#</th><th>Edges away</th><th>Fact</th><th>The page says</th><th>Page</th></tr>
        </thead>
        <tbody>
          {facts.map((f) => (
            <tr key={f.n} className={cited.has(f.n) ? "selected" : undefined}>
              <td>{f.n}</td>
              <td>{f.hops}</td>
              <td>
                {f.text}
                {f.node_id && <> · <Link to={`/graph?node=${f.node_id}`}>graph</Link></>}
              </td>
              <td className="muted">"{f.quote}"</td>
              <td><Link to={`/documents/${f.document_id}`}>v{f.version}</Link></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Passages({ passages, cited }: { passages: AskSource[]; cited: Set<number> }) {
  return (
    <div className="scroll">
      <table className="small">
        <thead>
          <tr><th>#</th><th>Section</th><th>Keyword rank</th><th>Vector rank</th><th>Re-rank score</th><th>Page</th></tr>
        </thead>
        <tbody>
          {passages.map((p) => (
            <tr key={p.n} className={cited.has(p.n) ? "selected" : undefined}>
              <td>{p.n}</td>
              <td>{p.heading_path.join(" › ")}</td>
              <td>{p.keyword_rank ?? "-"}</td>
              <td>{p.vector_rank ?? "-"}</td>
              <td>{p.rerank_score?.toFixed(2) ?? "-"}</td>
              <td><PageLink s={p} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function AnswerView({ ask }: { ask: Ask }) {
  const anchor = (n: number) => `cite-${ask.id}-${n}`;
  const cited = new Set(ask.citations.map((c) => c.n));
  const facts = ask.sources.filter((s) => s.kind === "fact");
  const passages = ask.sources.filter((s) => s.kind !== "fact");
  const pending = ask.status === "queued" || ask.status === "running";

  return (
    <section className="card stack answer">
      <div className="row between">
        <h2>{MODE_NAMES[ask.mode]}{ask.rerank && <span className="muted small"> + re-ranking</span>}</h2>
        <span className="small">
          <span className={`badge status-${ask.status}`}>{ask.status}</span>{" "}
          {ask.refused && <span className="badge status-failed">refused</span>}
        </span>
      </div>

      {pending && <p className="muted">An ai-worker is answering... (this page updates by itself)</p>}
      {ask.status === "failed" && <p className="error">{ask.error ?? "The answer failed."}</p>}
      {ask.answer && (
        <p className="answer-text">
          {answerParts(ask.answer).map((part, i) =>
            "cite" in part ? (
              <a key={i} href={`#${anchor(part.cite)}`} className="cite">[{part.cite}]</a>
            ) : (
              <span key={i}>{part.text}</span>
            ),
          )}
        </p>
      )}

      {ask.citations.length > 0 && (
        <div>
          <h3>Citations</h3>
          <ol className="citations">
            {ask.citations.map((c) => (
              <li key={c.n} id={anchor(c.n)} value={c.n}>
                <div className="small muted">{c.heading_path.join(" › ")}</div>
                <div>{c.excerpt}</div>
                <div className="small"><PageLink s={c} /></div>
              </li>
            ))}
          </ol>
        </div>
      )}

      {ask.status === "done" && (
        <p className="small muted">
          {ask.model} · {formatSeconds(ask.seconds)} of LLM time{ask.cached && " (from the cache)"} ·{" "}
          {ask.input_tokens}+{ask.output_tokens} tokens
          {ask.dropped_citations > 0 && <> · {ask.dropped_citations} citation(s) to unknown sources removed</>}
        </p>
      )}

      {facts.length > 0 && (
        <details>
          <summary>Graph facts given to the model ({facts.length}; cited ones highlighted)</summary>
          <Facts facts={facts} cited={cited} />
        </details>
      )}
      {passages.length > 0 && (
        <details>
          <summary>Passages given to the model ({passages.length})</summary>
          <Passages passages={passages} cited={cited} />
        </details>
      )}
    </section>
  );
}
