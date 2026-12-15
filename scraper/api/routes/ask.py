"""Questions answered with cited sources (viewer), Phase 2, Task 5.

    POST /ask        store the question, queue the answer job for the ai-workers, wait for it a little
    GET  /ask/{id}   the question's status and, when done, its answer, citations and sources

The answer is never made inside the request: the request only waits (BLPOP on a Redis list the job pushes
to when it finishes), so an answer that takes longer than the wait simply arrives later via GET /ask/{id}.
"""

from __future__ import annotations

from typing import Annotated

import redis
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from ...rag.asks import AskStore
from ...settings import get_settings
from .. import schemas
from ..deps import DB, CurrentUser, viewer

router = APIRouter(tags=["questions"], dependencies=[Depends(viewer)])


def publish(ask_id: str) -> None:
    from ...worker.ai_tasks import publish_answer_jobs
    publish_answer_jobs([ask_id])


def wait_for_answer(ask_id: str, seconds: float) -> None:
    from ...worker.ai_tasks import ASK_DONE_KEY
    if seconds > 0:
        redis.Redis.from_url(get_settings().redis_url).blpop([ASK_DONE_KEY.format(ask_id)], timeout=seconds)


def _out(row) -> schemas.AskOut:
    return schemas.AskOut(
        id=row.id, status=row.status, question=row.question, mode=row.mode, site=row.site_id,
        scheme=row.scheme, k=row.k, rerank=bool(row.rerank), answer=row.answer, refused=row.refused,
        citations=row.citations or [],
        sources=row.sources or [],
        dropped_citations=row.dropped_citations or 0, model=row.model, prompt_version=row.prompt_version,
        input_tokens=row.input_tokens or 0, output_tokens=row.output_tokens or 0, seconds=row.seconds or 0.0,
        cached=bool(row.cached), error=row.error, created_at=row.created_at, finished_at=row.finished_at)


@router.post("/ask", response_model=schemas.AskOut,
             responses={202: {"description": "still being answered: poll GET /ask/{id}"}})
def ask(body: schemas.AskIn, engine: DB, response: Response, user: Annotated[CurrentUser, Depends(viewer)],
        wait: float | None = Query(None, ge=0, le=300,
                                   description="seconds to wait for the answer (default ASK_WAIT_S; 0: reply "
                                               "at once with 202)")) -> schemas.AskOut:
    """**Viewer.** Answer a question from the crawled recipes, with a citation ([1], [2] ...) after every
    fact pointing to the page it comes from. Citations to chunks that were not retrieved are removed; when
    the sources do not contain the answer, the reply is a refusal (`refused: true`) instead of a guess.

    `mode`: `rag` answers from the chunks of hybrid search; `graph` (GraphRAG) from the facts of the
    knowledge graph around the recipes the question names (up to two edges away) plus the best three
    passages. A graph fact is cited with the page it was extracted from.

    200 with the answer if it is ready within `wait` seconds, otherwise 202 with the id."""
    s, store = get_settings(), AskStore(engine)
    rerank = (s.ask_rerank if body.rerank is None else body.rerank) and bool(s.rerank_model)
    ask_id = store.create(body.question, mode=body.mode, site=body.site, scheme=body.scheme,
                          k=body.k or s.ask_k, rerank=rerank, username=user.username)
    publish(ask_id)
    wait_for_answer(ask_id, s.ask_wait_s if wait is None else wait)
    row = store.get(ask_id)
    if row.status not in ("done", "failed"):
        response.status_code = status.HTTP_202_ACCEPTED
    return _out(row)


@router.get("/ask/{ask_id}", response_model=schemas.AskOut)
def get_ask(ask_id: str, engine: DB) -> schemas.AskOut:
    """**Viewer.** A question's status, and its answer once it is done."""
    row = AskStore(engine).get(ask_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no question {ask_id}")
    return _out(row)
