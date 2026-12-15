"""Evaluation of retrieval and answers (Phase 2, Task 6) on the 30 questions of eval/questions.json.

    python -m scraper.evaluation run [--scheme sections] [-k 6]    retrieval for every setting + answers
    python -m scraper.evaluation retrieval                          retrieval only (fast, no LLM)
    python -m scraper.evaluation compare                            Task 12: RAG vs GraphRAG, each with and
                                                                    without re-ranking, same questions + judge

Retrieval: Recall@5 for every search mode (keyword, vector, hybrid) and chunking scheme (sections, windows).
For a question, Recall@5 = the share of its source pages that appear among the 5 best chunks; unanswerable
questions have no source pages and are left out.

Answers: every question goes through the real system (POST /ask's path: a stored ask, the answer job on an
ai-worker). Each answer is then graded:

    unanswerable question     correct only if the system refused (a rule, no LLM)
    answerable, but refused   incorrect (a false refusal)
    otherwise                 LLM judge (scraper/ai/prompts/judge.txt, a job on an ai-worker): the answer
                              against the reference answer -> correct (1) / partial (0.5) / incorrect (0)

Also recorded: whether at least one citation points to one of the question's source pages, citations
dropped, LLM time and tokens. Results go to eval/results/: the full run as JSON, summary.md with the tables,
and hand_check.md, 10 answers to grade by hand to check the judge.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

CATEGORIES = ("single_fact", "multi_source", "multi_hop", "listing", "unanswerable")
EXPECTED = {"single_fact": 10, "multi_source": 6, "multi_hop": 8, "listing": 2, "unanswerable": 4}
MODES = ("keyword", "vector", "hybrid")
SCHEMES = ("sections", "windows")
RECALL_K = 5
SCORES = {"correct": 1.0, "partial": 0.5, "incorrect": 0.0}
EVAL_DIR = Path("eval")


@dataclass
class Question:
    id: str
    category: str
    question: str
    answer: str
    sources: list[str]


@dataclass
class Graded:
    id: str
    category: str
    question: str
    reference: str
    answer: str | None
    refused: bool | None
    verdict: str                            # correct | partial | incorrect
    reason: str
    judged_by: str                          # rule | llm
    citations: list[str] = field(default_factory=list)     # cited URLs
    cites_a_source: bool = False            # at least one citation is one of the question's source pages
    source_recall: float | None = None      # share of the source pages among all sources given to the LLM
    dropped_citations: int = 0
    seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    ask_id: str | None = None


# --------------------------------------------------------------------------- questions


def load_questions(path: Path | None = None) -> list[Question]:
    data = json.loads((path or EVAL_DIR / "questions.json").read_text(encoding="utf-8"))
    return [Question(q["id"], q["category"], q["question"], q["answer"], q["sources"])
            for q in data["questions"]]


# --------------------------------------------------------------------------- retrieval


def recall_at(urls: list[str], sources: list[str], k: int = RECALL_K) -> float:
    """Share of the source pages found among the first k chunks (a page counts once)."""
    found = set(urls[:k]) & set(sources)
    return len(found) / len(sources)


def evaluate_retrieval(questions: list[Question], search: Callable[..., list],
                       rerank: Callable[[str, list], list] | None = None, candidates: int = 30) -> dict:
    """{"hybrid/sections": {"per_question": {id: recall}, "by_category": {...}, "overall": x}, ...}
    With `rerank(question, hits)` also "hybrid+rerank/<scheme>": hybrid's best `candidates` chunks
    re-ordered by the cross-encoder (Task 12)."""
    out = {}
    answerable = [q for q in questions if q.sources]
    for scheme in SCHEMES:
        for mode in (*MODES, "hybrid+rerank") if rerank else MODES:
            per_question = {}
            for q in answerable:
                if mode == "hybrid+rerank":
                    hits = rerank(q.question, search(q.question, mode="hybrid", scheme=scheme, k=candidates))
                else:
                    hits = search(q.question, mode=mode, scheme=scheme, k=RECALL_K)
                per_question[q.id] = round(recall_at([h.url for h in hits], q.sources), 3)
            out[f"{mode}/{scheme}"] = {"per_question": per_question,
                                       "by_category": _mean_by_category(answerable, per_question),
                                       "overall": round(statistics.mean(per_question.values()), 3)}
    return out


def _mean_by_category(questions: list[Question], values: dict[str, float]) -> dict[str, float]:
    by = {}
    for cat in CATEGORIES:
        vals = [values[q.id] for q in questions if q.category == cat and q.id in values]
        if vals:
            by[cat] = round(statistics.mean(vals), 3)
    return by


# --------------------------------------------------------------------------- grading


def parse_verdict(text: str) -> tuple[str, str]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = {}
    verdict = str(data.get("verdict", "")).strip().lower() if isinstance(data, dict) else ""
    if verdict not in SCORES:
        return "incorrect", f"the judge's reply could not be read: {text[:120]!r}"
    return verdict, str(data.get("reason", ""))


def _found_share(urls: list[str], sources: list[str]) -> float | None:
    return round(len(set(urls) & set(sources)) / len(sources), 3) if sources else None


def grade(q: Question, ask: dict, judge: Callable[[str, str, str], tuple[str, str]]) -> Graded:
    """`ask` is a finished ask (the GET /ask/{id} fields); `judge(question, reference, answer)`."""
    cited = [c["url"] for c in ask.get("citations") or []]
    base = dict(id=q.id, category=q.category, question=q.question, reference=q.answer,
                answer=ask.get("answer"),
                refused=ask.get("refused"), citations=cited, cites_a_source=bool(set(cited) & set(q.sources)),
                source_recall=_found_share(ask.get("source_urls") or [], q.sources),
                dropped_citations=ask.get("dropped_citations") or 0, seconds=ask.get("seconds") or 0.0,
                input_tokens=ask.get("input_tokens") or 0, output_tokens=ask.get("output_tokens") or 0,
                ask_id=ask.get("id"))
    if ask.get("status") != "done":
        reason = f"no answer ({ask.get('status')}: {ask.get('error')})"
        return Graded(**base, verdict="incorrect", reason=reason, judged_by="rule")
    if q.category == "unanswerable":
        ok = bool(ask.get("refused"))
        return Graded(**base, verdict="correct" if ok else "incorrect", judged_by="rule",
                      reason="refused, as it should" if ok else "answered although the sources do not say")
    if ask.get("refused"):
        return Graded(**base, verdict="incorrect", reason="refused although the sources contain the answer",
                      judged_by="rule")
    verdict, reason = judge(q.question, q.answer, ask.get("answer") or "")
    return Graded(**base, verdict=verdict, reason=reason, judged_by="llm")


def summarize_answers(graded: list[Graded]) -> dict:
    rows = {}
    for cat in (*CATEGORIES, "all"):
        group = [g for g in graded if cat == "all" or g.category == cat]
        if not group:
            continue
        answerable = [g for g in group if g.category != "unanswerable"]
        rows[cat] = {
            "questions": len(group),
            "correct": sum(g.verdict == "correct" for g in group),
            "partial": sum(g.verdict == "partial" for g in group),
            "incorrect": sum(g.verdict == "incorrect" for g in group),
            "score": round(statistics.mean(SCORES[g.verdict] for g in group), 3),
            "refused": sum(bool(g.refused) for g in group),
            "false_refusals": sum(bool(g.refused) for g in answerable),
            "cites_a_source": sum(g.cites_a_source for g in answerable),
            "answerable": len(answerable),
        }
    return rows


# --------------------------------------------------------------------------- the real system (jobs)


def ask_all(questions: list[Question], *, scheme: str, k: int, mode: str = "rag", rerank: bool = False,
            timeout_s: float = 1800) -> dict[str, dict]:
    """Ask every question through the answer job and wait until all are done (or the timeout)."""
    from .api.routes.ask import publish
    from .rag.asks import AskStore

    store = AskStore()
    ids = {q.id: store.create(q.question, mode=mode, scheme=scheme, k=k, rerank=rerank, username="eval")
           for q in questions}
    for ask_id in ids.values():
        publish(ask_id)
    deadline = time.monotonic() + timeout_s
    while True:
        rows = {qid: store.get(ask_id) for qid, ask_id in ids.items()}
        pending = [qid for qid, r in rows.items() if r.status not in ("done", "failed")]
        print(f"  answers: {len(rows) - len(pending)}/{len(rows)} done", end="\r", flush=True)
        if not pending or time.monotonic() > deadline:
            print()
            return {qid: _ask_dict(r) for qid, r in rows.items()}
        time.sleep(2)


def _ask_dict(r) -> dict:
    return {"id": r.id, "status": r.status, "answer": r.answer, "refused": r.refused,
            "citations": r.citations or [], "dropped_citations": r.dropped_citations, "seconds": r.seconds,
            "input_tokens": r.input_tokens, "output_tokens": r.output_tokens, "error": r.error,
            "source_urls": [s["url"] for s in r.sources or []]}


def judge_on_worker(question: str, reference: str, answer: str, timeout_s: float = 300) -> tuple[str, str]:
    import redis

    from .settings import get_settings
    from .worker.ai_tasks import JUDGE_RESULT_KEY, judge

    request_id = uuid.uuid4().hex
    judge.apply_async(args=[request_id, question, reference, answer])
    reply = redis.Redis.from_url(get_settings().redis_url).blpop([JUDGE_RESULT_KEY.format(request_id)],
                                                                 timeout=timeout_s)
    if reply is None:
        return "incorrect", "the judge did not answer in time"
    result = json.loads(reply[1])
    if "error" in result:
        return "incorrect", f"judge error: {result['error']}"
    return parse_verdict(result["text"])


# --------------------------------------------------------------------------- reports


def _pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def summary_markdown(run: dict) -> str:
    lines = [f"# Evaluation results ({run['started_at'][:16].replace('T', ' ')} UTC)", "",
             f"{run['questions']} questions; answers with `{run['answer_config']}`; "
             f"LLM `{run.get('llm_model')}`, "
             f"embeddings `{run.get('embed_model')}`.", "",
             f"## Retrieval: Recall@{RECALL_K} (share of the source pages in the 5 best chunks)", "",
             "| Search / chunking | " + " | ".join(c for c in CATEGORIES if c != "unanswerable") + " | all |",
             "|---" * (len(CATEGORIES) + 1) + "|"]
    for config, r in run["retrieval"].items():
        cells = [_pct(r["by_category"][c]) if c in r["by_category"] else "-" for c in CATEGORIES
                 if c != "unanswerable"]
        lines.append(f"| {config} | " + " | ".join(cells) + f" | **{_pct(r['overall'])}** |")
    if run.get("answers"):
        lines += ["", "## Answers", "",
                  "| Category | Questions | Correct | Partial | Incorrect | Score | Refused | False refusals "
                  "| Cites a source page |", "|---" * 9 + "|"]
        for cat, s in run["answers"]["summary"].items():
            cites = f"{s['cites_a_source']}/{s['answerable']}" if s["answerable"] else "-"
            lines.append(f"| {'**all**' if cat == 'all' else cat} | {s['questions']} | {s['correct']} | "
                         f"{s['partial']} | {s['incorrect']} | {_pct(s['score'])} | {s['refused']} | "
                         f"{s['false_refusals']} | {cites} |")
        t = run["answers"]["totals"]
        lines += ["", f"Score: correct = 1, partial = 0.5. LLM time {t['seconds']:.0f} s in total "
                      f"({t['seconds_per_answer']:.1f} s per answer), {t['input_tokens']} tokens in, "
                      f"{t['output_tokens']} out, {t['dropped_citations']} citation(s) dropped, cost $0 "
                      "(local models).", "", "## Every answer", "",
                  "| Id | Category | Verdict | Judged by | Answer | Reason |", "|---|---|---|---|---|---|"]
        for g in run["answers"]["graded"]:
            answer = (g["answer"] or "").replace("|", "/").replace("\n", " ")
            lines.append(f"| {g['id']} | {g['category']} | {g['verdict']} | {g['judged_by']} | {answer} | "
                         f"{g['reason'].replace('|', '/')} |")
    return "\n".join(lines) + "\n"


def hand_check_markdown(run: dict, n: int = 10) -> str:
    """10 answers graded by the LLM judge, spread over the categories, to grade again by hand."""
    judged = [g for g in run["answers"]["graded"] if g["judged_by"] == "llm"]
    picked, seen = [], set()
    for g in judged:                       # one per category first, then the rest in order
        if g["category"] not in seen:
            picked.append(g)
            seen.add(g["category"])
    picked += [g for g in judged if g not in picked]
    lines = ["# Hand check of the LLM judge", "",
             "10 answers that the LLM judge graded, read again by a person. Fill in the last column "
             "(correct / partial / incorrect); the agreement rate goes into the report.", "",
             "| Id | Question | Reference | Answer | Judge | By hand |", "|---|---|---|---|---|---|"]
    for g in picked[:n]:
        answer = (g["answer"] or "").replace("\n", " ")
        cells = [g["id"], g["question"], g["reference"], answer, g["verdict"], ""]
        lines.append("| " + " | ".join(c.replace("|", "/") for c in cells) + " |")
    return "\n".join(lines) + "\n"


def run(*, answers: bool = True, scheme: str = "sections", k: int | None = None) -> dict:
    from .rag.hybrid import hybrid_search
    from .settings import get_settings

    s = get_settings()
    questions = load_questions()
    started = datetime.now(UTC)
    answerable = sum(bool(q.sources) for q in questions)
    print(f"retrieval: {len(MODES) * len(SCHEMES)} settings x {answerable} questions")
    result = {"started_at": started.isoformat(), "questions": len(questions), "llm_model": s.llm_model,
              "embed_model": s.embed_model, "answer_config": f"hybrid/{scheme}, k={k or s.ask_k}",
              "retrieval": evaluate_retrieval(questions, hybrid_search)}
    if answers:
        print(f"answers: {len(questions)} questions through the answer job")
        asks = ask_all(questions, scheme=scheme, k=k or s.ask_k)
        print("grading (LLM judge on an ai-worker)")
        graded = [grade(q, asks[q.id], judge_on_worker) for q in questions]
        secs = sum(g.seconds for g in graded)
        result["answers"] = {
            "graded": [asdict(g) for g in graded], "summary": summarize_answers(graded),
            "totals": {"seconds": round(secs, 1), "seconds_per_answer": round(secs / len(graded), 2),
                       "input_tokens": sum(g.input_tokens for g in graded),
                       "output_tokens": sum(g.output_tokens for g in graded),
                       "dropped_citations": sum(g.dropped_citations for g in graded)}}
    result["finished_at"] = datetime.now(UTC).isoformat()
    write_reports(result)
    return result


def write_reports(result: dict, out_dir: Path | None = None) -> Path:
    out = out_dir or EVAL_DIR / "results"
    out.mkdir(parents=True, exist_ok=True)
    stamp = result["started_at"][:16].replace(":", "").replace("-", "")
    path = out / f"run-{stamp}.json"
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "summary.md").write_text(summary_markdown(result), encoding="utf-8")
    if result.get("answers"):
        (out / "hand_check.md").write_text(hand_check_markdown(result), encoding="utf-8")
    print(f"written: {path}, {out / 'summary.md'}")
    return path


# --------------------------------------------------------------------------- Task 12: RAG vs GraphRAG

SYSTEMS = (("RAG", "rag", False), ("RAG + rerank", "rag", True),
           ("GraphRAG", "graph", False), ("GraphRAG + rerank", "graph", True))


def _system_summary(graded: list[Graded]) -> dict:
    answerable = [g for g in graded if g.category != "unanswerable"]
    return {"by_category": summarize_answers(graded),
            "source_recall": round(statistics.mean(g.source_recall for g in answerable), 3),
            "seconds_per_answer": round(statistics.mean(g.seconds for g in graded), 2),
            "input_tokens_per_answer": round(statistics.mean(g.input_tokens for g in graded)),
            "output_tokens_per_answer": round(statistics.mean(g.output_tokens for g in graded)),
            "dropped_citations": sum(g.dropped_citations for g in graded)}


def compare(*, scheme: str = "sections", k: int | None = None, systems=SYSTEMS) -> dict:
    """Every question through each system (the real answer jobs), graded by the same judge."""
    from .ai import get_reranker
    from .rag.hybrid import hybrid_search
    from .rag.rerank import rerank
    from .settings import get_settings

    s = get_settings()
    questions, started = load_questions(), datetime.now(UTC)
    reranker = get_reranker(s)
    print("retrieval: Recall@5 with and without re-ranking")
    result = {"started_at": started.isoformat(), "questions": len(questions), "llm_model": s.llm_model,
              "embed_model": s.embed_model, "rerank_model": s.rerank_model,
              "rerank_candidates": s.rerank_candidates, "answer_config": f"{scheme}, k={k or s.ask_k}",
              "retrieval": evaluate_retrieval(
                  questions, hybrid_search, candidates=s.rerank_candidates,
                  rerank=(lambda q, hits: rerank(q, hits, reranker, RECALL_K)) if reranker else None),
              "systems": {}}
    for name, mode, rerank_on in systems:
        print(f"{name}: {len(questions)} questions through the answer job")
        asks = ask_all(questions, scheme=scheme, k=k or s.ask_k, mode=mode, rerank=rerank_on)
        print("  grading (LLM judge on an ai-worker)")
        graded = [grade(q, asks[q.id], judge_on_worker) for q in questions]
        result["systems"][name] = {"mode": mode, "rerank": rerank_on, "graded": [asdict(g) for g in graded],
                                   **_system_summary(graded)}
    result["finished_at"] = datetime.now(UTC).isoformat()
    out = EVAL_DIR / "results"
    out.mkdir(parents=True, exist_ok=True)
    stamp = result["started_at"][:16].replace(":", "").replace("-", "")
    (out / f"compare-{stamp}.json").write_text(json.dumps(result, indent=2, ensure_ascii=False),
                                               encoding="utf-8")
    (out / "comparison.md").write_text(comparison_markdown(result), encoding="utf-8")
    print(f"written: {out / f'compare-{stamp}.json'}, {out / 'comparison.md'}")
    return result


def comparison_markdown(run: dict) -> str:
    systems = run["systems"]
    names = list(systems)
    lines = [f"# RAG vs GraphRAG ({run['started_at'][:16].replace('T', ' ')} UTC)", "",
             f"{run['questions']} questions (eval/questions.json), each answered by every system through the "
             f"answer job and graded by the same LLM judge. LLM `{run['llm_model']}`, embeddings "
             f"`{run['embed_model']}`, re-ranker `{run['rerank_model']}` (best {run['rerank_candidates']} "
             f"hybrid chunks re-ordered), chunks `{run['answer_config']}`.", "",
             "## Answers: score per category (correct = 1, partial = 0.5)", "",
             "| Category | Questions | " + " | ".join(names) + " |", "|---" * (len(names) + 2) + "|"]
    for cat in (*CATEGORIES, "all"):
        rows = [systems[n]["by_category"].get(cat) for n in names]
        if not rows[0]:
            continue
        cells = [f"{_pct(r['score'])} ({r['correct']}+{r['partial']}½)" for r in rows]
        label = "**all**" if cat == "all" else cat
        lines.append(f"| {label} | {rows[0]['questions']} | " + " | ".join(cells) + " |")
    lines += ["", "## Behaviour and cost", "",
              "| | " + " | ".join(names) + " |", "|---" * (len(names) + 1) + "|"]
    alls = [systems[n]["by_category"]["all"] for n in names]
    for label, cells in (
            ("Source pages given to the LLM (recall)", [_pct(systems[n]["source_recall"]) for n in names]),
            ("Answers citing a source page", [f"{a['cites_a_source']}/{a['answerable']}" for a in alls]),
            ("Refused (of 30)", [str(a["refused"]) for a in alls]),
            ("False refusals (of 26 answerable)", [str(a["false_refusals"]) for a in alls]),
            ("Unanswerable refused (of 4)", [str(systems[n]["by_category"]["unanswerable"]["correct"])
                                             for n in names]),
            ("LLM time per answer", [f"{systems[n]['seconds_per_answer']:.1f} s" for n in names]),
            ("Tokens in / out per answer", [f"{systems[n]['input_tokens_per_answer']} / "
                                            f"{systems[n]['output_tokens_per_answer']}" for n in names]),
            ("Citations removed by the check", [str(systems[n]["dropped_citations"]) for n in names])):
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    answerable_categories = [c for c in CATEGORIES if c != "unanswerable"]
    lines += ["", f"## Retrieval: Recall@{RECALL_K}", "",
              "| Search / chunking | " + " | ".join(answerable_categories) + " | all |",
              "|---" * (len(CATEGORIES) + 1) + "|"]
    for config, r in run["retrieval"].items():
        cells = [_pct(r["by_category"][c]) if c in r["by_category"] else "-" for c in CATEGORIES
                 if c != "unanswerable"]
        lines.append(f"| {config} | " + " | ".join(cells) + f" | **{_pct(r['overall'])}** |")
    marks = {"correct": "✓", "partial": "½", "incorrect": "✗"}
    by_id = {n: {g["id"]: g for g in systems[n]["graded"]} for n in names}
    lines += ["", "## Every question", "", "✓ correct, ½ partial, ✗ incorrect; R = refused.", "",
              "| Id | Category | " + " | ".join(names) + " |", "|---" * (len(names) + 2) + "|"]
    for g in systems[names[0]]["graded"]:
        cells = [marks[by_id[n][g["id"]]["verdict"]] + (" R" if by_id[n][g["id"]]["refused"] else "")
                 for n in names]
        lines.append(f"| {g['id']} | {g['category']} | " + " | ".join(cells) + " |")
    lines += ["", "## Where the systems disagree", ""]
    for g in systems[names[0]]["graded"]:
        verdicts = {by_id[n][g["id"]]["verdict"] for n in names}
        if len(verdicts) == 1:
            continue
        lines += [f"**{g['id']}** {g['question']}  ", f"*Reference:* {g['reference']}", ""]
        for n in names:
            a = by_id[n][g["id"]]
            text = "(refused)" if a["refused"] else (a["answer"] or "").replace("\n", " ")
            lines.append(f"- {n} — {marks[a['verdict']]} {text}")
        lines.append("")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scraper.evaluation")
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="retrieval for every setting, then answers + LLM judge")
    r.add_argument("--scheme", default="sections", choices=SCHEMES)
    r.add_argument("-k", type=int)
    sub.add_parser("retrieval", help="retrieval only (no LLM)")
    c = sub.add_parser("compare", help="Task 12: RAG vs GraphRAG, with and without re-ranking")
    c.add_argument("--scheme", default="sections", choices=SCHEMES)
    c.add_argument("-k", type=int)
    args = parser.parse_args(argv)
    if args.cmd == "compare":
        result = compare(scheme=args.scheme, k=args.k)
        print(comparison_markdown(result).split("## Every question")[0])
        return 0
    result = run(answers=args.cmd == "run", scheme=getattr(args, "scheme", "sections"),
                 k=getattr(args, "k", None))
    print(summary_markdown(result).split("## Every answer")[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
