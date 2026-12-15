"""Phase 2 model jobs, run by the ai-worker containers (queue "ai"), never inside an API request.

    recipeai.ai.check           smoke test of the whole chain: queue -> ai-worker -> cache -> Ollama (one
                                embedding and one small JSON answer). The result is left in Redis for
                                `scraper.admin models check`.
    recipeai.ai.chunk_document  cut one document version into chunks, both schemes (Task 2)
    recipeai.ai.index_document  chunk one document version if needed and embed its chunks (Task 3). Queued
                                by `rag index` and by the crawl job for every new or changed version; a
                                version it chunked gets an extract job (Task 9: the graph follows changes).
    recipeai.ai.embed_query     embed a search question (Task 4). The API waits for the answer on a Redis
                                list (scraper/rag/query.py); no retry: the person searching is waiting, so an
                                error is reported at once, and a message older than the wait expires unread.
    recipeai.ai.answer          answer one stored question with cited sources (Task 5, scraper/rag/asks.py),
                                then push "done" to the Redis list ai:ask:{id} that POST /ask waits on.
    recipeai.ai.judge           grade an answer against a reference answer (Task 6 evaluation); the verdict
                                goes to the Redis list ai:judge:{id}.
    recipeai.ai.extract_document  extract the knowledge graph from the chunks of one document version
                                (Task 8, scraper/graph/extract.py). Queued by `graph extract` and after
                                indexing a new version. When it is done, the page's older versions are
                                retired and its LINKS_TO edges rebuilt (Task 9, scraper/graph/links.py).

Retryable model errors (Ollama busy or restarting, timeouts) are retried with the same exponential backoff
and jitter as the crawl jobs (scraper/backoff.py). An index job that still fails after MAX_RETRIES (or fails
in a way a retry cannot fix) goes to the same dead-letter queue as the crawl jobs, where an admin can send
it back (`dlq retry ID`, the API or the dashboard). Answer and graph-extraction jobs work the same way.
"""

from __future__ import annotations

import json
import logging
import socket

import redis

from ..ai import ModelError, get_chat_model, get_embedding_model, get_reranker
from ..ai.cache import ModelCache
from ..ai.prompts import load_prompt
from ..backoff import backoff_delay
from ..graph.extract import extract_document as run_extraction
from ..graph.links import finish_version
from ..graph.store import GraphStore
from ..jobs import CrawlStore
from ..rag import indexing
from ..rag.asks import AskStore, run_ask
from ..rag.store import ChunkStore
from ..settings import get_settings
from .celery_app import app

log = logging.getLogger(__name__)

CHECK_TEXT = "Hummus is a dip made from cooked chickpeas blended with tahini, lemon juice and garlic."
CHECK_RESULT_KEY = "ai:check:{}"
CHECK_RESULT_TTL_S = 600
MAX_RETRIES = 4


def retry_model_error(task, exc: ModelError):
    """Retry a retryable model error with backoff; give up (raise) otherwise or after MAX_RETRIES."""
    s = get_settings()
    if exc.retryable and task.request.retries < MAX_RETRIES:
        delay = backoff_delay(task.request.retries, s.backoff_base_s, s.backoff_cap_s)
        log.warning("%s -> retry %d/%d in %.1fs", exc, task.request.retries + 1, MAX_RETRIES, delay)
        raise task.retry(countdown=delay, exc=exc, max_retries=None)
    raise exc


def run_check(cache: ModelCache, text: str = CHECK_TEXT) -> dict:
    s = get_settings()
    chat, embedder = get_chat_model(s), get_embedding_model(s)
    vector = cache.embed(embedder, [text])[0]
    prompt = load_prompt("ai_check")
    answer = cache.generate(chat, prompt.render(text=text), prompt_version=prompt.version, json=True)
    return {"worker": socket.gethostname(), "embed_model": embedder.name, "dim": len(vector),
            "chat_model": chat.name, "answer": answer.json(), "cached": answer.cached,
            "tokens": answer.input_tokens + answer.output_tokens, "seconds": round(answer.seconds, 2)}


@app.task(bind=True, name="recipeai.ai.check", acks_late=True, reject_on_worker_lost=True, max_retries=None)
def ai_check(self, check_id: str) -> dict:
    try:
        result = run_check(ModelCache())
    except ModelError as exc:
        result = {"error": str(exc), "retryable": exc.retryable}
        if exc.retryable and self.request.retries < MAX_RETRIES:
            retry_model_error(self, exc)
    r = redis.Redis.from_url(get_settings().redis_url)
    r.set(CHECK_RESULT_KEY.format(check_id), json.dumps(result), ex=CHECK_RESULT_TTL_S)
    log.info("ai check %s: %s", check_id, result)
    return result


@app.task(name="recipeai.ai.chunk_document", acks_late=True, reject_on_worker_lost=True)
def chunk_document(document_id: int) -> dict:
    """Idempotent: a version already chunked is skipped, so a redelivered job changes nothing."""
    created = ChunkStore().chunk(document_id)
    log.info("document %s chunked: %s", document_id, created or "already done")
    return created


def publish_chunk_jobs(document_ids: list[int]) -> None:
    for document_id in document_ids:
        chunk_document.apply_async(args=[document_id])


@app.task(bind=True, name="recipeai.ai.index_document", acks_late=True, reject_on_worker_lost=True,
          max_retries=None)
def index_document(self, document_id: int) -> dict:
    """Idempotent: stored chunks and vectors are skipped, so a redelivered job only finishes the rest."""
    try:
        result = indexing.index_document(document_id, store=ChunkStore(), cache=ModelCache(),
                                         embedder=get_embedding_model(get_settings()))
    except ModelError as exc:
        if exc.retryable and self.request.retries < MAX_RETRIES:
            retry_model_error(self, exc)
        CrawlStore().model_job_failed("index", document_id, str(exc), attempts=self.request.retries + 1,
                                      http_status=exc.status)
        log.error("document %s: indexing failed after %d attempts, sent to the dead-letter queue: %s",
                  document_id, self.request.retries + 1, exc)
        return {"document_id": document_id, "dead_letter": str(exc)}
    log.info("document %s indexed: %s new chunks, %d vectors (%d from the model, %d from the cache)",
             document_id, result.chunked or "no", result.embedded, result.sent_to_model, result.from_cache)
    if result.chunked:
        extract_document.apply_async(args=[document_id])     # a new version: its graph facts (Task 9)
    return {"document_id": document_id, "chunked": result.chunked, "embedded": result.embedded,
            "sent_to_model": result.sent_to_model, "from_cache": result.from_cache}


def publish_index_jobs(document_ids: list[int]) -> None:
    for document_id in document_ids:
        index_document.apply_async(args=[document_id])


QUERY_RESULT_KEY = "ai:query:{}"
QUERY_RESULT_TTL_S = 120


def _redis() -> redis.Redis:
    return redis.Redis.from_url(get_settings().redis_url)


@app.task(name="recipeai.ai.embed_query", acks_late=True, reject_on_worker_lost=True)
def embed_query(request_id: str, text: str) -> None:
    try:
        vector = ModelCache().embed(get_embedding_model(get_settings()), [text], kind="query")[0]
        result = {"vector": vector}
    except ModelError as exc:
        log.warning("query embedding failed: %s", exc)
        result = {"error": str(exc)}
    r, key = _redis(), QUERY_RESULT_KEY.format(request_id)
    r.rpush(key, json.dumps(result))
    r.expire(key, QUERY_RESULT_TTL_S)


ASK_DONE_KEY = "ai:ask:{}"
ASK_DONE_TTL_S = 600


def notify_answered(ask_id: str) -> None:
    """Wake up the API request waiting for this answer (if it still waits)."""
    r, key = _redis(), ASK_DONE_KEY.format(ask_id)
    r.rpush(key, "done")
    r.expire(key, ASK_DONE_TTL_S)


@app.task(bind=True, name="recipeai.ai.answer", acks_late=True, reject_on_worker_lost=True, max_retries=None)
def answer(self, ask_id: str) -> dict:
    """Idempotent: a question already answered is not answered again."""
    s, store = get_settings(), AskStore()
    try:
        result = run_ask(ask_id, store=store, cache=ModelCache(), chat=get_chat_model(s),
                         embedder=get_embedding_model(s), reranker=get_reranker(s),
                         candidates=s.rerank_candidates)
    except ModelError as exc:
        if exc.retryable and self.request.retries < MAX_RETRIES:
            retry_model_error(self, exc)
        store.failed(ask_id, str(exc))
        CrawlStore().answer_job_failed(ask_id, str(exc), attempts=self.request.retries + 1,
                                       http_status=exc.status)
        log.error("ask %s failed after %d attempts, sent to the dead-letter queue: %s",
                  ask_id, self.request.retries + 1, exc)
        notify_answered(ask_id)
        return {"ask_id": ask_id, "dead_letter": str(exc)}
    notify_answered(ask_id)
    if result is None:
        return {"ask_id": ask_id, "skipped": "unknown or already answered"}
    log.info("ask %s answered in %.1f s (%s, %d citations, %d dropped)", ask_id, result.seconds,
             "refused" if result.refused else "answered", len(result.citations), result.dropped_citations)
    return {"ask_id": ask_id, "refused": result.refused, "citations": len(result.citations)}


def publish_answer_jobs(ask_ids: list[str]) -> None:
    for ask_id in ask_ids:
        answer.apply_async(args=[ask_id])


JUDGE_RESULT_KEY = "ai:judge:{}"


@app.task(bind=True, name="recipeai.ai.judge", acks_late=True, reject_on_worker_lost=True, max_retries=None)
def judge(self, request_id: str, question: str, reference: str, answer_text: str) -> dict:
    """LLM-as-judge for the evaluation. Retryable errors are retried; the evaluation waits for the reply."""
    prompt = load_prompt("judge")
    try:
        text = prompt.render(question=question, reference=reference, answer=answer_text)
        reply = ModelCache().generate(get_chat_model(get_settings()), text,
                                      prompt_version=prompt.version, json=True)
        result = {"text": reply.text, "prompt_version": prompt.version}
    except ModelError as exc:
        if exc.retryable and self.request.retries < MAX_RETRIES:
            retry_model_error(self, exc)
        result = {"error": str(exc)}
    r, key = _redis(), JUDGE_RESULT_KEY.format(request_id)
    r.rpush(key, json.dumps(result))
    r.expire(key, QUERY_RESULT_TTL_S)
    return result


@app.task(bind=True, name="recipeai.ai.extract_document", acks_late=True, reject_on_worker_lost=True,
          max_retries=None)
def extract_document(self, document_id: int) -> dict:
    """Idempotent: chunks already extracted with the current prompt are skipped, so a retried or
    redelivered job continues with the chunks that are left."""
    store = GraphStore()
    try:
        result = run_extraction(document_id, store=store, cache=ModelCache(),
                                chat=get_chat_model(get_settings()))
    except ModelError as exc:
        if exc.retryable and self.request.retries < MAX_RETRIES:
            retry_model_error(self, exc)
        CrawlStore().model_job_failed("extract", document_id, str(exc), attempts=self.request.retries + 1,
                                      http_status=exc.status)
        log.error("document %s: graph extraction failed after %d attempts, sent to the dead-letter queue: %s",
                  document_id, self.request.retries + 1, exc)
        return {"document_id": document_id, "dead_letter": str(exc)}
    log.info("document %s: graph from %d chunks (%d skipped, %d done before, %d from the cache): %d nodes, "
             "%d edges, %d dropped, %d bad JSON, %.1f s", document_id, result.chunks, result.skipped,
             result.already, result.from_cache, result.nodes, result.edges, result.rejected, result.bad_json,
             result.seconds)
    links = finish_version(store, document_id)       # a new page version replaces the old one's facts
    if links is not None:
        log.info("document %s: older versions retired, %d LINKS_TO edges", document_id, links.edges)
    return {"document_id": document_id, "chunks": result.chunks, "nodes": result.nodes,
            "edges": result.edges, "rejected": result.rejected, "bad_json": result.bad_json}


def publish_extract_jobs(document_ids: list[int]) -> None:
    for document_id in document_ids:
        extract_document.apply_async(args=[document_id])
