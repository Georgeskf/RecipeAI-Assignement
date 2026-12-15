"""Re-ranking with a cross-encoder (Phase 2, Task 12 bonus), run on the CPU of the ai-worker with ONNX
(fastembed). Ollama has no re-ranking API, so this is the one model that does not run in Ollama.

The model files are downloaded once from Hugging Face into RERANK_CACHE_DIR (a Docker volume) and loaded
once per worker process. Scores are not cached: scoring 30 chunks takes about a second, less than it
would cost to look 30 pairs up and store them.
"""

from __future__ import annotations

import threading

from .base import ModelError


class CrossEncoderReranker:
    def __init__(self, name: str, cache_dir: str | None = None):
        self.name, self.cache_dir = name, cache_dir
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._model is None:
                try:
                    from fastembed.rerank.cross_encoder import TextCrossEncoder
                    self._model = TextCrossEncoder(self.name, cache_dir=self.cache_dir)
                except Exception as e:                      # no network for the first download, bad name
                    raise ModelError(f"cannot load the re-ranker {self.name}: {e}", retryable=True) from e
        return self._model

    def scores(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        return [float(s) for s in self._load().rerank(query, passages)]
