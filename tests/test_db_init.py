"""Database preparation at startup (the `migrate` container)."""

import pytest
from sqlalchemy import inspect, text

from scraper.auth import UserStore
from scraper.db import init
from scraper.settings import Settings

pytestmark = pytest.mark.integration


def test_upgrade_adds_full_text_search_to_an_older_database(db_engine):
    with db_engine.begin() as conn:      # a documents table as it was before Task 5
        conn.execute(text("DROP INDEX ix_documents_search"))
        conn.execute(text("ALTER TABLE documents DROP COLUMN search_vector"))
    init.upgrade(db_engine)
    init.upgrade(db_engine)              # safe to run at every start
    columns = {c["name"] for c in inspect(db_engine).get_columns("documents")}
    indexes = {i["name"] for i in inspect(db_engine).get_indexes("documents")}
    assert "search_vector" in columns and "ix_documents_search" in indexes


def test_accounts_come_from_the_environment(db_engine, monkeypatch):
    settings = Settings(admin_username="boss", admin_password="pw1", viewer_username="guest",
                        viewer_password="")
    monkeypatch.setattr(init, "get_settings", lambda: settings)
    users = UserStore(db_engine)
    assert init.seed_users(users) == ["boss (admin)"]          # no password: the viewer is not created
    assert users.authenticate("boss", "pw1").role == "admin"
    assert users.get("guest") is None
