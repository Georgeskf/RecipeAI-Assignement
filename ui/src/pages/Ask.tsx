// Ask a question (Phase 2): answered from the recipes with citations, by RAG (chunks of hybrid search),
// GraphRAG (facts of the knowledge graph + the best passages), or both side by side.
//
// The answers are made by the ai-workers, never inside the request: the page posts the question with
// wait=0, puts the question ids in the URL (?ask=id1,id2, so an answer can be reloaded or shared), and
// polls GET /ask/{id} until every answer is done.

import { useEffect, useRef, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import type { Ask as AskRow, AskMode } from "../api";
import { useAuth } from "../auth";
import AnswerView from "../components/AnswerView";
import SiteSelect from "../components/SiteSelect";
import { usePoll } from "../usePoll";

type Choice = AskMode | "both";

const EXAMPLES = [
  "How much tahini goes into the Greek hummus recipe?",
  "Atama soup is made with a palm fruit. What is the scientific name of the palm that this fruit comes from?",
  "The Apple Pie I page links to another apple pie recipe. How many apples, and of which variety, does that other recipe use?",
];

export default function Ask() {
  const { get, post } = useAuth();
  const [params, setParams] = useSearchParams();
  const ids = (params.get("ask") ?? "").split(",").filter(Boolean);
  const [question, setQuestion] = useState("");
  const [choice, setChoice] = useState<Choice>("both");
  const [site, setSite] = useState("");
  const [rerank, setRerank] = useState(true);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string>();
  const [finished, setFinished] = useState(false);
  const filled = useRef(false); // the form was filled from a loaded answer once

  const asks = usePoll(
    () => Promise.all(ids.map((id) => get<AskRow>(`/ask/${id}`))),
    finished ? null : 1500,
    [ids.join(","), finished],
  );
  const rows = asks.data?.filter((a) => ids.includes(a.id));

  useEffect(() => setFinished(false), [ids.join(",")]);
  useEffect(() => {
    if (rows?.length && rows.every((a) => a.status === "done" || a.status === "failed")) setFinished(true);
  }, [rows]);
  useEffect(() => {
    // a reloaded or shared answer: show its question in the form, once only,
    // so the box can be emptied to type a new question
    if (!rows?.length || filled.current) return;
    filled.current = true;
    if (!question) {
      setQuestion(rows[0].question);
      setChoice(rows.length > 1 ? "both" : rows[0].mode);
      setSite(rows[0].site ?? "");
      setRerank(rows[0].rerank);
    }
  }, [rows]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const q = question.trim();
    if (q.length < 3) return;
    setSending(true);
    setError(undefined);
    try {
      const modes: AskMode[] = choice === "both" ? ["rag", "graph"] : [choice];
      const made = await Promise.all(
        modes.map((mode) => post<AskRow>("/ask?wait=0", { question: q, mode, site: site || null, rerank })),
      );
      setParams({ ask: made.map((a) => a.id).join(",") });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="stack">
      <h1>Ask</h1>
      <form className="card stack" onSubmit={submit}>
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          rows={3}
          maxLength={500}
          placeholder="Ask about the crawled recipes, e.g. How much tahini goes into the Greek hummus recipe?"
          autoFocus
        />
        <div className="row">
          <div className="toggle" role="radiogroup" aria-label="Answer with">
            {(["rag", "graph", "both"] as Choice[]).map((c) => (
              <label key={c} className={choice === c ? "on" : undefined}>
                <input type="radio" name="mode" value={c} checked={choice === c} onChange={() => setChoice(c)} />
                {c === "rag" ? "RAG" : c === "graph" ? "GraphRAG" : "Both, side by side"}
              </label>
            ))}
          </div>
          <SiteSelect value={site} onChange={setSite} />
          <label className="inline" title="hybrid search's best 30 chunks re-ordered by a cross-encoder">
            <input type="checkbox" checked={rerank} onChange={(e) => setRerank(e.target.checked)} />
            re-rank
          </label>
          <button type="submit" disabled={sending || question.trim().length < 3}>
            {sending ? "Sending..." : "Ask"}
          </button>
        </div>
        <p className="small muted">
          RAG answers from the passages hybrid search finds. GraphRAG starts from the recipes the question
          names and follows the knowledge graph up to two edges (recipe → ingredient → its page), then answers
          from those facts and the three best passages. Every fact is cited with its page. Re-rank: a
          cross-encoder re-orders hybrid search's best 30 chunks before the best go to the model.
        </p>
        <div className="small">
          Try:{" "}
          {EXAMPLES.map((ex) => (
            <button key={ex} type="button" className="link" onClick={() => setQuestion(ex)}>
              {ex.length > 60 ? ex.slice(0, 57) + "..." : ex}
            </button>
          ))}
        </div>
      </form>

      {error && <p className="error">{error}</p>}
      {asks.error && <p className="error">{asks.error}</p>}
      {rows && rows.length > 0 && (
        <>
          <p className="muted">Question: <b>{rows[0].question}</b>{rows[0].site && <> (only {rows[0].site})</>}</p>
          <div className={rows.length > 1 ? "columns" : undefined}>
            {rows.map((a) => <AnswerView key={a.id} ask={a} />)}
          </div>
        </>
      )}
    </div>
  );
}
