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


def test_upgrade_adds_chunk_vectors_to_a_task_2_database(db_engine):
    with db_engine.begin() as conn:      # a chunks table as it was before Task 3
        conn.execute(text("DROP INDEX ix_chunks_embedding"))
        conn.execute(text("ALTER TABLE chunks DROP COLUMN embedding, DROP COLUMN embed_model"))
    init.upgrade(db_engine)
    init.upgrade(db_engine)
    columns = {c["name"]: c for c in inspect(db_engine).get_columns("chunks")}
    indexes = {i["name"] for i in inspect(db_engine).get_indexes("chunks")}
    assert {"embedding", "embed_model"} <= set(columns) and "ix_chunks_embedding" in indexes
    with db_engine.connect() as conn:
        index_sql = conn.execute(text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_chunks_embedding'"))
        definition = index_sql.scalar()
    assert "hnsw" in definition and "vector_cosine_ops" in definition


def test_upgrade_lets_model_jobs_into_an_older_dead_letter_queue(db_engine):
    with db_engine.begin() as conn:      # dead_letters as it was in Phase 1
        conn.execute(text("DROP INDEX uq_dead_letter_job"))
        conn.execute(text("ALTER TABLE dead_letters DROP COLUMN job, DROP COLUMN document_id"))
        conn.execute(text("ALTER TABLE dead_letters ALTER COLUMN crawl_id SET NOT NULL"))
    init.upgrade(db_engine)
    init.upgrade(db_engine)
    columns = {c["name"]: c for c in inspect(db_engine).get_columns("dead_letters")}
    indexes = {i["name"] for i in inspect(db_engine).get_indexes("dead_letters")}
    assert {"job", "document_id"} <= set(columns) and columns["crawl_id"]["nullable"]
    assert "uq_dead_letter_job" in indexes


def test_upgrade_adds_keyword_search_to_chunks(db_engine):
    with db_engine.begin() as conn:      # a chunks table as it was before Task 4
        conn.execute(text("DROP INDEX ix_chunks_search"))
        conn.execute(text("ALTER TABLE chunks DROP COLUMN search_vector"))
    init.upgrade(db_engine)
    init.upgrade(db_engine)
    columns = {c["name"] for c in inspect(db_engine).get_columns("chunks")}
    indexes = {i["name"] for i in inspect(db_engine).get_indexes("chunks")}
    assert "search_vector" in columns and "ix_chunks_search" in indexes


def test_upgrade_lets_answer_jobs_into_the_dead_letter_queue(db_engine):
    with db_engine.begin() as conn:      # dead_letters as it was in Task 4
        conn.execute(text("DROP INDEX uq_dead_letter_ask"))
        conn.execute(text("ALTER TABLE dead_letters DROP COLUMN ask_id"))
    init.upgrade(db_engine)
    init.upgrade(db_engine)
    assert "ask_id" in {c["name"] for c in inspect(db_engine).get_columns("dead_letters")}
    assert "uq_dead_letter_ask" in {i["name"] for i in inspect(db_engine).get_indexes("dead_letters")}


def test_pgvector_extension_is_enabled(db_engine):
    init.create_extensions(db_engine)
    init.create_extensions(db_engine)    # safe to run at every start
    with db_engine.connect() as conn:
        version = conn.execute(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar()
        distance = conn.execute(text("SELECT '[1,0,0]'::vector <=> '[0,1,0]'::vector")).scalar()
    assert version and distance == pytest.approx(1.0)      # cosine distance of two orthogonal vectors


def test_accounts_come_from_the_environment(db_engine, monkeypatch):
    settings = Settings(admin_username="boss", admin_password="pw1", viewer_username="guest",
                        viewer_password="")
    monkeypatch.setattr(init, "get_settings", lambda: settings)
    users = UserStore(db_engine)
    assert init.seed_users(users) == ["boss (admin)"]          # no password: the viewer is not created
    assert users.authenticate("boss", "pw1").role == "admin"
    assert users.get("guest") is None
