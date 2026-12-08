"""The vector of a search question, made on an ai-worker (Phase 2, Task 4).

The API never calls a model itself. For a question it:

    1. looks in the model cache: a question asked before (or the same words) is answered at once,
       with a database read and no model call;
    2. otherwise sends a `recipeai.ai.embed_query` job to queue "ai" and waits on the Redis list
       ai:query:{request id} (BLPOP: no polling) until an ai-worker pushes the vector there;
    3. gives up after QUERY_EMBED_TIMEOUT_S (no ai-worker running, Ollama stopped): QueryEmbeddingError,
       which the API turns into 503. The job message expires at the same time, so a worker that comes back
       later does not embed questions nobody is waiting for any more.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable

import redis

from ..ai import get_embedding_model
from ..ai.cache import ModelCache
from ..settings import get_settings


class QueryEmbeddingError(Exception):
    """The question could not be embedded in time (no ai-worker, model down)."""


def normalize(question: str) -> str:
    """Same words, same cache entry: spaces trimmed and collapsed."""
    return " ".join(question.split())


def _publish(request_id: str, text: str, timeout_s: float) -> None:
    from ..worker.ai_tasks import embed_query
    embed_query.apply_async(args=[request_id, text], expires=timeout_s)


def query_vector(question: str, *, timeout_s: float | None = None, cache: ModelCache | None = None,
                 redis_client: redis.Redis | None = None,
                 publish: Callable[[str, str, float], None] = _publish) -> list[float]:
    from ..worker.ai_tasks import QUERY_RESULT_KEY

    s = get_settings()
    text, timeout_s = normalize(question), timeout_s or s.query_embed_timeout_s
    model = get_embedding_model(s).name
    cached = (cache or ModelCache()).cached_vector(model, text, kind="query")
    if cached is not None:
        return cached

    request_id = uuid.uuid4().hex
    publish(request_id, text, timeout_s)
    r = redis_client or redis.Redis.from_url(s.redis_url)
    answer = r.blpop([QUERY_RESULT_KEY.format(request_id)], timeout=timeout_s)
    if answer is None:
        raise QueryEmbeddingError(f"no ai-worker embedded the question within {timeout_s:.0f} s")
    result = json.loads(answer[1])
    if "error" in result:
        raise QueryEmbeddingError(f"the embedding model failed: {result['error']}")
    return result["vector"]
