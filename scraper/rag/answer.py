"""Answers with citations (Phase 2, Task 5).

    1. retrieve: hybrid search gives the k best chunks (current versions only); no chunk -> refusal, and the
       LLM is not called at all
    2. prompt (scraper/ai/prompts/answer.txt): the chunks as numbered sources [1]..[k] with title, heading
       path and URL; the model must use only them, put [n] after every fact, list the numbers it used in
       "sources", and say "refused" when the sources do not contain the answer
    3. generate through the model cache (same question + same sources = the stored answer)
    4. check the citations: a [n] (in the text or in "sources") that points to no retrieved source is removed
       and counted (dropped_citations). A small model sometimes lists its sources but forgets the [n] in
       the text: the valid listed ones are then added at the end. An answer left without any valid
       citation is not trusted and becomes a refusal

The citations returned are the cited sources only, in order of first use, with the page URL, the version
and the heading path, so every fact can be traced back to the page it came from.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field

from ..ai import ChatModel, Completion
from ..ai.cache import ModelCache
from ..ai.prompts import load_prompt
from .hybrid import HybridHit

REFUSAL = "The sources do not contain the answer to this question."
EXCERPT_CHARS = 300
_MARKER = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")          # [2]   [1, 3]


@dataclass
class Citation:
    n: int                       # the number used in the answer text
    chunk_id: int
    document_id: int
    url: str
    version: int
    heading_path: list[str]
    source_url: str | None
    excerpt: str


@dataclass
class Answer:
    answer: str
    refused: bool
    citations: list[Citation] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)     # every retrieved chunk: n, id, url, ranks
    dropped_citations: int = 0
    model: str | None = None
    prompt_version: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    cached: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def format_sources(hits: Sequence[HybridHit]) -> str:
    parts = []
    for n, h in enumerate(hits, 1):
        parts.append(f"[{n}] {' > '.join(h.heading_path)} ({h.url})\n{h.text.strip()}")
    return "\n\n".join(parts)


def check_citations(text: str, n_sources: int) -> tuple[str, list[int], int]:
    """Keep the [n] markers that point to a retrieved source (1..n_sources), remove the others.
    Returns the cleaned text, the sources cited in order of first use, and the number of markers dropped."""
    used: list[int] = []
    dropped = 0

    def keep(match: re.Match) -> str:
        nonlocal dropped
        numbers = [int(x) for x in match.group(1).split(",")]
        valid = [n for n in numbers if 1 <= n <= n_sources]
        dropped += len(numbers) - len(valid)
        for n in valid:
            if n not in used:
                used.append(n)
        return "".join(f"[{n}]" for n in valid)

    cleaned = _MARKER.sub(keep, text)
    cleaned = re.sub(r"[ \t]+([.,;:])", r"\1", re.sub(r"[ \t]{2,}", " ", cleaned)).strip()
    return cleaned, used, dropped


def parse_reply(text: str) -> tuple[str, bool, list[int]]:
    """(answer, refused, listed source numbers) from the model's JSON. Not valid JSON: the raw text is taken
    as the answer, and the citation check decides whether it can be trusted."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return text.strip(), False, []
    if not isinstance(data, dict):
        return "", True, []
    answer = data.get("answer")
    listed = data.get("sources")
    numbers = [int(n) for n in listed if isinstance(n, int | str) and str(n).strip().isdigit()] \
        if isinstance(listed, list) else []
    return (answer.strip() if isinstance(answer, str) else ""), bool(data.get("refused")), numbers


def _source_row(n: int, h: HybridHit) -> dict:
    return {"n": n, "chunk_id": h.chunk_id, "document_id": h.document_id, "url": h.url, "version": h.version,
            "heading_path": h.heading_path, "score": h.score, "keyword_rank": h.keyword_rank,
            "vector_rank": h.vector_rank, "rerank_score": h.rerank_score}


def answer_question(question: str, hits: Sequence[HybridHit], *, chat: ChatModel,
                    cache: ModelCache) -> Answer:
    sources = [_source_row(n, h) for n, h in enumerate(hits, 1)]
    if not hits:
        return Answer(REFUSAL, refused=True, sources=sources)

    prompt = load_prompt("answer")
    reply = cache.generate(chat, prompt.render(sources=format_sources(hits), question=question.strip()),
                           prompt_version=prompt.version, json=True)
    def cite(n: int) -> Citation:
        h = hits[n - 1]
        return Citation(n, h.chunk_id, h.document_id, h.url, h.version, h.heading_path, h.source_url,
                        _excerpt(h.text))
    return checked_answer(reply, prompt.version, sources, len(hits), cite)


def checked_answer(reply: Completion, prompt_version: str, sources: list[dict], n_sources: int,
                   cite: Callable[[int], Citation]) -> Answer:
    """The model's reply as an Answer whose every citation points to a source (step 4 above); also used
    for the graph answers (Task 10). `cite(n)` builds the citation of source n."""
    meta = {"sources": sources, "model": reply.model, "prompt_version": prompt_version,
            "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens,
            "seconds": round(reply.seconds, 2), "cached": reply.cached}
    text, refused, listed = parse_reply(reply.text)
    text, used, dropped = check_citations(text, n_sources)
    valid_listed = [n for n in dict.fromkeys(listed) if 1 <= n <= n_sources]
    dropped += len(set(listed)) - len(valid_listed)
    if text and not used and valid_listed:        # sources listed but no [n] in the text: add them
        text = text.rstrip() + " " + "".join(f"[{n}]" for n in valid_listed)
        used = valid_listed
    used += [n for n in valid_listed if n not in used]
    if refused or not text or not used:     # refused, empty, or nothing in it can be traced to a source
        return Answer(REFUSAL, refused=True, dropped_citations=dropped, **meta)
    return Answer(text, refused=False, citations=[cite(n) for n in used], dropped_citations=dropped, **meta)


def _excerpt(text: str) -> str:
    one_line = " ".join(text.split())
    return one_line if len(one_line) <= EXCERPT_CHARS else one_line[:EXCERPT_CHARS].rsplit(" ", 1)[0] + " …"
