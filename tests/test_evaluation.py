"""The evaluation (Phase 2, Task 6): the question set, Recall@5, grading rules and the reports."""

import json
from dataclasses import dataclass
from pathlib import Path

from scraper import evaluation as ev

ROOT = Path(__file__).parent.parent


def test_the_question_set_has_the_required_mix():
    questions = ev.load_questions(ROOT / "eval" / "questions.json")
    counts = {c: sum(q.category == c for q in questions) for c in ev.CATEGORIES}
    assert counts == ev.EXPECTED and len(questions) == 30
    assert len({q.id for q in questions}) == 30
    for q in questions:
        assert q.question.endswith("?") and q.answer
        if q.category == "unanswerable":
            assert q.sources == []
        elif q.category in ("multi_source", "multi_hop"):
            assert len(set(q.sources)) >= 2, q.id               # needs two pages
        else:
            assert len(q.sources) == 1, q.id
        assert all(s.startswith("https://") for s in q.sources)


def test_recall_counts_source_pages_in_the_first_five_chunks():
    urls = ["a", "a", "b", "c", "d", "e"]                       # chunks: page a twice, e is 6th
    assert ev.recall_at(urls, ["a"]) == 1.0
    assert ev.recall_at(urls, ["a", "e"]) == 0.5
    assert ev.recall_at(urls, ["x", "y"]) == 0.0


@dataclass
class FakeHit:
    url: str


def test_retrieval_is_measured_for_every_mode_and_scheme():
    questions = [ev.Question("s1", "single_fact", "q1?", "a", ["u1"]),
                 ev.Question("h1", "multi_hop", "q2?", "a", ["u1", "u2"]),
                 ev.Question("u1", "unanswerable", "q3?", "-", [])]
    calls = []

    def search(q, mode, scheme, k):
        calls.append((q, mode, scheme, k))
        return [FakeHit("u1")] if mode == "keyword" else [FakeHit("u1"), FakeHit("u2")]

    result = ev.evaluate_retrieval(questions, search)
    assert set(result) == {f"{m}/{s}" for m in ev.MODES for s in ev.SCHEMES}
    assert result["keyword/sections"]["per_question"] == {"s1": 1.0, "h1": 0.5}
    assert result["keyword/sections"]["by_category"] == {"single_fact": 1.0, "multi_hop": 0.5}
    assert result["hybrid/windows"]["overall"] == 1.0
    assert len(calls) == 12 and all(k == 5 for *_, k in calls) and "q3?" not in [c[0] for c in calls]


def ask(answer="Use 175 g [1].", refused=False, status="done", urls=("u1",)):
    return {"id": "a1", "status": status, "answer": answer, "refused": refused,
            "citations": [{"url": u} for u in urls], "dropped_citations": 0, "seconds": 3.0,
            "input_tokens": 100, "output_tokens": 10, "error": None}


def no_judge(*args):
    raise AssertionError("the LLM judge must not be called")


def test_unanswerable_questions_are_graded_by_the_refusal():
    q = ev.Question("u1", "unanswerable", "Wine?", "refuse", [])
    assert ev.grade(q, ask(refused=True, answer="The sources do not...", urls=()), no_judge).verdict == "correct"
    wrong = ev.grade(q, ask(answer="A red wine [1]."), no_judge)
    assert wrong.verdict == "incorrect" and wrong.judged_by == "rule"


def test_a_refusal_of_an_answerable_question_is_wrong_and_the_judge_grades_the_rest():
    q = ev.Question("s1", "single_fact", "Tahini?", "175 g", ["u1"])
    assert ev.grade(q, ask(refused=True, urls=()), no_judge).reason.startswith("refused although")
    assert ev.grade(q, ask(status="failed"), no_judge).verdict == "incorrect"
    graded = ev.grade(q, ask(), lambda question, reference, answer: ("partial", "missing the grams"))
    assert (graded.verdict, graded.judged_by, graded.cites_a_source) == ("partial", "llm", True)
    assert ev.grade(q, ask(urls=("other",)), lambda *a: ("correct", "")).cites_a_source is False


def test_the_judge_reply_is_read_safely():
    assert ev.parse_verdict('{"verdict": "Correct", "reason": "same"}') == ("correct", "same")
    assert ev.parse_verdict("not json")[0] == "incorrect"
    assert ev.parse_verdict('{"verdict": "maybe"}')[0] == "incorrect"


def test_summary_and_reports(tmp_path):
    graded = [ev.Graded("s1", "single_fact", "q?", "r", "a [1]", False, "correct", "", "llm", ["u1"], True),
              ev.Graded("s2", "single_fact", "q?", "r", "a [1]", False, "partial", "", "llm", ["u1"], True),
              ev.Graded("u1", "unanswerable", "q?", "r", "no", True, "correct", "", "rule")]
    summary = ev.summarize_answers(graded)
    assert summary["single_fact"]["score"] == 0.75 and summary["all"]["refused"] == 1
    assert summary["all"]["false_refusals"] == 0 and summary["single_fact"]["cites_a_source"] == 2

    run = {"started_at": "2026-12-09T10:00:00+00:00", "questions": 3, "answer_config": "hybrid/sections, k=6",
           "retrieval": {"hybrid/sections": {"per_question": {}, "by_category": {"single_fact": 1.0},
                                             "overall": 1.0}},
           "answers": {"graded": [vars(g) for g in graded], "summary": summary,
                       "totals": {"seconds": 9.0, "seconds_per_answer": 3.0, "input_tokens": 1,
                                  "output_tokens": 1, "dropped_citations": 0}}}
    path = ev.write_reports(run, tmp_path)
    assert json.loads(path.read_text())["questions"] == 3
    md = (tmp_path / "summary.md").read_text()
    assert "| hybrid/sections | 100% | - | - | - | **100%** |" in md and "| **all** | 3 | 2 | 1 | 0 | 83% |" in md
    hand = (tmp_path / "hand_check.md").read_text()
    assert hand.count("| s") == 2 and "| u1 |" not in hand        # only answers the LLM judged


# --------------------------------------------------------------------------- Task 12: comparison


def test_reranked_retrieval_takes_more_candidates_and_keeps_five():
    questions = [ev.Question("h1", "multi_hop", "q?", "a", ["u1", "u9"])]
    asked = []

    def search(q, mode, scheme, k):
        asked.append((mode, k))
        return [FakeHit(f"u{n}") for n in range(1, k + 1)]

    def rerank(q, hits):                               # the cross-encoder puts the 9th chunk first
        return [hits[8], *hits[:4]]

    result = ev.evaluate_retrieval(questions, search, rerank=rerank, candidates=30)
    assert result["hybrid/sections"]["per_question"] == {"h1": 0.5}
    assert result["hybrid+rerank/sections"]["per_question"] == {"h1": 1.0}
    assert ("hybrid", 30) in asked


def test_source_recall_counts_every_source_given_to_the_model():
    q = ev.Question("h1", "multi_hop", "q?", "ref", ["u1", "u2"])
    graded = ev.grade(q, {**ask(), "source_urls": ["u1", "u7", "u1"]}, lambda *a: ("correct", "ok"))
    assert graded.source_recall == 0.5


def test_the_comparison_report_shows_every_system_and_the_disagreements():
    questions = [ev.Question("s1", "single_fact", "How much?", "175 g", ["u1"]),
                 ev.Question("u1", "unanswerable", "Wine?", "-", [])]

    def graded(verdict_s1, refused_u1):
        return [ev.Graded("s1", "single_fact", "How much?", "175 g", "175 g [1]", False, verdict_s1, "", "llm",
                          source_recall=1.0, seconds=2.0),
                ev.Graded("u1", "unanswerable", "Wine?", "-", None, refused_u1,
                          "correct" if refused_u1 else "incorrect", "", "rule")]
    systems = {}
    for name, (v, r) in {"RAG": ("incorrect", True), "GraphRAG": ("correct", True)}.items():
        g = graded(v, r)
        systems[name] = {"graded": [ev.asdict(x) for x in g], **ev._system_summary(g)}
    run = {"started_at": "2026-12-16T10:00:00", "questions": len(questions), "llm_model": "qwen",
           "embed_model": "bge-m3", "rerank_model": "bge-reranker", "rerank_candidates": 30,
           "answer_config": "sections, k=6", "retrieval": {}, "systems": systems}
    md = ev.comparison_markdown(run)
    assert "| single_fact | 1 | 0% (0+0½) | 100% (1+0½) |" in md
    assert "| **all** | 2 | 50% (1+0½) | 100% (2+0½) |" in md
    assert "| s1 | single_fact | ✗ | ✓ |" in md and "| u1 | unanswerable | ✓ R | ✓ R |" in md
    assert "**s1** How much?" in md and "**u1**" not in md.split("## Where the systems disagree")[1]
