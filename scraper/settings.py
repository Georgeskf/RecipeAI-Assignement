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
    queue_name: str = field(default_factory=lambda: _env("CRAWL_QUEUE", "crawl"))
    log_level: str = field(default_factory=lambda: _env("LOG_LEVEL", "INFO"))

    @property
    def user_agent(self) -> str:
        """Descriptive User-Agent with a contact address, as the assignment's compliance rules require."""
        return f"{self.crawler_name}/0.1 (+{self.crawler_info_url}; contact: {self.crawler_contact})"


@lru_cache
def get_settings() -> Settings:
    return Settings()
