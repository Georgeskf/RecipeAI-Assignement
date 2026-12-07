"""Local models served by Ollama (https://ollama.com), through its HTTP API.

    chat        POST /api/chat    {"model", "messages", "stream": false, "format": "json"?, "options"}
    embeddings  POST /api/embed   {"model", "input": [texts]}   (several texts in one request)

Ollama runs on the host (it uses the Mac's GPU); the containers reach it at http://host.docker.internal:11434.
"""

from __future__ import annotations

import time

import httpx

from .base import Completion, Embeddings, EmbedKind, ModelError

# Embedding models trained with task prefixes need them for good results; the others take the text as is.
PREFIXES: dict[str, dict[str, str]] = {
    "nomic-embed-text": {"document": "search_document: ", "query": "search_query: "},
}


class OllamaClient:
    def __init__(self, base_url: str, timeout_s: float = 120.0, transport: httpx.BaseTransport | None = None):
        self.http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout_s, transport=transport)

    def post(self, path: str, body: dict) -> dict:
        try:
            response = self.http.post(path, json=body)
        except httpx.TimeoutException as exc:
            raise ModelError(f"Ollama timeout on {path}: {exc!r}", retryable=True) from None
        except httpx.TransportError as exc:          # Ollama not running, connection refused, ...
            raise ModelError(f"cannot reach Ollama at {self.http.base_url}: {exc!r}",
                             retryable=True) from None
        if response.status_code >= 400:
            try:
                detail = response.json().get("error", response.text)
            except ValueError:
                detail = response.text
            retryable = response.status_code >= 500 or response.status_code == 429
            raise ModelError(f"Ollama {path} -> {response.status_code}: {detail}", retryable=retryable,
                             status=response.status_code)
        return response.json()

    def models(self) -> list[str]:
        """Names of the models installed in Ollama."""
        try:
            response = self.http.get("/api/tags")
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ModelError(f"cannot reach Ollama at {self.http.base_url}: {exc!r}",
                             retryable=True) from None
        return [m["name"] for m in response.json().get("models", [])]


class OllamaChat:
    def __init__(self, client: OllamaClient, name: str, num_ctx: int = 8192, keep_alive: str = "30m"):
        self.client, self.name, self.num_ctx, self.keep_alive = client, name, num_ctx, keep_alive

    def generate(self, prompt: str, *, system: str | None = None, json: bool = False,
                 temperature: float = 0.0) -> Completion:
        messages = ([{"role": "system", "content": system}] if system else []) + \
                   [{"role": "user", "content": prompt}]
        body = {"model": self.name, "messages": messages, "stream": False, "keep_alive": self.keep_alive,
                "options": {"temperature": temperature, "num_ctx": self.num_ctx}}
        if json:
            body["format"] = "json"
        start = time.monotonic()
        data = self.client.post("/api/chat", body)
        return Completion(text=data["message"]["content"], model=self.name,
                          input_tokens=data.get("prompt_eval_count", 0),
                          output_tokens=data.get("eval_count", 0), seconds=time.monotonic() - start)


class OllamaEmbeddings:
    def __init__(self, client: OllamaClient, name: str, dim: int, keep_alive: str = "30m"):
        self.client, self.name, self.dim, self.keep_alive = client, name, dim, keep_alive

    def embed(self, texts: list[str], *, kind: EmbedKind = "document") -> Embeddings:
        if not texts:
            return Embeddings([], self.name)
        prefix = PREFIXES.get(self.name.split(":")[0], {}).get(kind, "")
        start = time.monotonic()
        data = self.client.post("/api/embed", {"model": self.name, "input": [prefix + t for t in texts],
                                               "keep_alive": self.keep_alive})
        vectors = data["embeddings"]
        if len(vectors) != len(texts) or any(len(v) != self.dim for v in vectors):
            got = {len(v) for v in vectors}
            raise ModelError(f"{self.name} returned vectors of size {got}, EMBED_DIM is {self.dim}",
                             retryable=False)
        return Embeddings(vectors=vectors, model=self.name, tokens=data.get("prompt_eval_count", 0),
                          seconds=time.monotonic() - start)
