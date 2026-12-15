"""Runtime settings, read from environment variables.

Every component (API, worker) reads its configuration here, so the same image behaves
differently only because of the environment it is started with. Defaults are for local
development; docker-compose.yml passes the real values.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    database_url: str = field(
        default_factory=lambda: _env("DATABASE_URL", "postgresql://scraper:scraper@localhost:5433/scraper")
    )
    redis_url: str = field(default_factory=lambda: _env("REDIS_URL", "redis://localhost:6379/0"))
    broker_url: str = field(default_factory=lambda: _env("BROKER_URL", "amqp://scraper:scraper@localhost:5672//"))
    sites_file: str = field(default_factory=lambda: _env("SITES_FILE", "config/sites.yaml"))

    crawler_name: str = field(default_factory=lambda: _env("CRAWLER_NAME", "RecipeAIBot"))
    crawler_contact: str = field(default_factory=lambda: _env("CRAWLER_CONTACT", "your.email@example.com"))
    crawler_info_url: str = field(
        default_factory=lambda: _env("CRAWLER_INFO_URL", "https://github.com/Georgeskf/RecipeAI-Assignement")
    )

    fetch_timeout_s: float = field(default_factory=lambda: float(_env("FETCH_TIMEOUT_S", "20")))
    backoff_base_s: float = field(default_factory=lambda: float(_env("BACKOFF_BASE_S", "2")))
    backoff_cap_s: float = field(default_factory=lambda: float(_env("BACKOFF_CAP_S", "120")))
    # A worker waits for a site's rate limit at most this long; a longer wait puts the job back in the
    # queue (delayed) so the worker can take a job of another site meanwhile.
    rate_defer_after_s: float = field(default_factory=lambda: float(_env("RATE_DEFER_AFTER_S", "1")))
    stale_task_seconds: int = field(default_factory=lambda: int(_env("STALE_TASK_SECONDS", "600")))
    rabbitmq_api_url: str = field(
        default_factory=lambda: _env("RABBITMQ_API_URL", "http://scraper:scraper@localhost:15672/api")
    )
    queue_name: str = field(default_factory=lambda: _env("CRAWL_QUEUE", "crawl"))
    log_level: str = field(default_factory=lambda: _env("LOG_LEVEL", "INFO"))

    # API authentication (Task 5): signed tokens and the two accounts created at startup
    jwt_secret: str = field(
        default_factory=lambda: _env("JWT_SECRET", "dev-only-secret-change-me-in-the-env-file")
    )
    token_ttl_minutes: int = field(default_factory=lambda: int(_env("TOKEN_TTL_MINUTES", "720")))
    admin_username: str = field(default_factory=lambda: _env("ADMIN_USERNAME", "admin"))
    admin_password: str = field(default_factory=lambda: _env("ADMIN_PASSWORD", ""))
    viewer_username: str = field(default_factory=lambda: _env("VIEWER_USERNAME", "viewer"))
    viewer_password: str = field(default_factory=lambda: _env("VIEWER_PASSWORD", ""))

    # Phase 2 models (scraper/ai): local models served by Ollama on the host; "fake" for tests
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "ollama"))
    ollama_url: str = field(default_factory=lambda: _env("OLLAMA_URL", "http://localhost:11434"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "qwen2.5:7b-instruct"))
    llm_num_ctx: int = field(default_factory=lambda: int(_env("LLM_NUM_CTX", "8192")))
    llm_timeout_s: float = field(default_factory=lambda: float(_env("LLM_TIMEOUT_S", "180")))
    embed_model: str = field(default_factory=lambda: _env("EMBED_MODEL", "bge-m3"))
    embed_dim: int = field(default_factory=lambda: int(_env("EMBED_DIM", "1024")))
    # Prices in US dollars per million tokens, for the cost report (local models: 0)
    llm_price_in_per_mtok: float = field(default_factory=lambda: float(_env("LLM_PRICE_IN_PER_MTOK", "0")))
    llm_price_out_per_mtok: float = field(default_factory=lambda: float(_env("LLM_PRICE_OUT_PER_MTOK", "0")))
    embed_price_per_mtok: float = field(default_factory=lambda: float(_env("EMBED_PRICE_PER_MTOK", "0")))
    ai_queue: str = field(default_factory=lambda: _env("AI_QUEUE", "ai"))
    # Sites whose documents are chunked and indexed for questions (the test sites sim/faults are not)
    rag_sites: str = field(
        default_factory=lambda: _env("RAG_SITES", "wikibooks,eatfresh,reciperadar,editable"))
    # How long a search request waits for an ai-worker to embed the question (the first call may load the
    # model into memory). A question asked before is answered from the cache without waiting.
    query_embed_timeout_s: float = field(default_factory=lambda: float(_env("QUERY_EMBED_TIMEOUT_S", "20")))
    # Answers (Task 5): chunks given to the LLM, and how long POST /ask waits before answering 202
    ask_k: int = field(default_factory=lambda: int(_env("ASK_K", "6")))
    ask_wait_s: float = field(default_factory=lambda: float(_env("ASK_WAIT_S", "60")))
    # Re-ranking (Task 12 bonus): hybrid search's best RERANK_CANDIDATES chunks are re-ordered by a
    # cross-encoder before the best k go to the LLM. ASK_RERANK: the default for a question.
    rerank_model: str = field(default_factory=lambda: _env("RERANK_MODEL", "Xenova/ms-marco-MiniLM-L-6-v2"))
    rerank_cache_dir: str = field(default_factory=lambda: _env("RERANK_CACHE_DIR", ""))
    rerank_candidates: int = field(default_factory=lambda: int(_env("RERANK_CANDIDATES", "30")))
    ask_rerank: bool = field(
        default_factory=lambda: _env("ASK_RERANK", "true").lower() in ("1", "true", "yes"))

    @property
    def user_agent(self) -> str:
        """Descriptive User-Agent with a contact address, as the assignment's compliance rules require."""
        return f"{self.crawler_name}/0.1 (+{self.crawler_info_url}; contact: {self.crawler_contact})"


@lru_cache
def get_settings() -> Settings:
    return Settings()
