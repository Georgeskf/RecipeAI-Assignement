"""Shared test helpers. Every test reads saved files from tests/fixtures/ - no test uses the network."""

from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
USER_AGENT = "RecipeAIBot/0.1 (+https://github.com/Georgeskf/RecipeAI-Assignement; contact: test@example.com)"


@pytest.fixture
def fixture_text():
    """fixture_text("wikibooks_hummus.html") -> the saved file's text."""

    def load(name: str) -> str:
        return (FIXTURES / name).read_text(encoding="utf-8")

    return load


@pytest.fixture
def user_agent() -> str:
    return USER_AGENT


ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="session")
def sites():
    """The real site configuration from config/sites.yaml."""
    from scraper.sites import load_sites

    return load_sites(ROOT / "config" / "sites.yaml")


@pytest.fixture
def redis_client():
    """In-memory Redis with Lua scripting (fakeredis), so tests need no Redis server."""
    import fakeredis

    client = fakeredis.FakeRedis()
    yield client
    client.flushall()


@pytest.fixture
def db_engine():
    """A real PostgreSQL (TEST_DATABASE_URL), emptied before each test. Skipped when not configured."""
    import os

    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set (PostgreSQL integration test)")
    from sqlalchemy import create_engine, text

    from scraper.db.models import Base
    from scraper.db.session import sqlalchemy_url

    engine = create_engine(sqlalchemy_url(url))
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()
