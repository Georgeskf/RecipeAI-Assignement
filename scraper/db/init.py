"""Prepare the database. Run once at startup by the `migrate` container; safe to run again (idempotent).

    0. enable the PostgreSQL extensions (pgvector, Phase 2)
    1. create the tables that do not exist yet
    2. add what later tasks added to existing tables (a database created before Task 5 has no
       full-text column yet, one created before Phase 2 Task 3 no chunk vectors; CREATE TABLE IF NOT
       EXISTS does not change existing tables)
    3. create the API accounts from the environment (ADMIN_* and VIEWER_*), or update their password
"""

from __future__ import annotations

import logging
import time

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from ..auth import UserStore
from ..logging_setup import setup_logging
from ..settings import get_settings
from .models import CHUNK_SEARCH_SQL, EMBED_DIM, SEARCH_VECTOR_SQL, Base
from .session import get_engine

log = logging.getLogger(__name__)

# Extensions first: tables created by create_all may need them (Phase 2: vector columns).
EXTENSIONS = ["CREATE EXTENSION IF NOT EXISTS vector"]       # pgvector

UPGRADES = [
    f"ALTER TABLE documents ADD COLUMN IF NOT EXISTS search_vector tsvector "
    f"GENERATED ALWAYS AS ({SEARCH_VECTOR_SQL}) STORED",
    "CREATE INDEX IF NOT EXISTS ix_documents_search ON documents USING gin (search_vector)",
    # Phase 2, Task 3: chunk vectors (a chunks table made in Task 2 has no vector column yet)
    f"ALTER TABLE chunks ADD COLUMN IF NOT EXISTS embedding vector({EMBED_DIM})",
    "ALTER TABLE chunks ADD COLUMN IF NOT EXISTS embed_model varchar(128)",
    "CREATE INDEX IF NOT EXISTS ix_chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops)",
    # Phase 2, Task 3: failed model jobs in the dead-letter queue (no crawl, a document version instead)
    "ALTER TABLE dead_letters ADD COLUMN IF NOT EXISTS job varchar(16) NOT NULL DEFAULT 'crawl'",
    "ALTER TABLE dead_letters ADD COLUMN IF NOT EXISTS document_id bigint "
    "REFERENCES documents (id) ON DELETE CASCADE",
    "ALTER TABLE dead_letters ALTER COLUMN crawl_id DROP NOT NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_dead_letter_job ON dead_letters (job, document_id) "
    "WHERE document_id IS NOT NULL",
    # Phase 2, Task 4: keyword search on chunks (the keyword half of hybrid search)
    f"ALTER TABLE chunks ADD COLUMN IF NOT EXISTS search_vector tsvector "
    f"GENERATED ALWAYS AS ({CHUNK_SEARCH_SQL}) STORED",
    "CREATE INDEX IF NOT EXISTS ix_chunks_search ON chunks USING gin (search_vector)",
    # Phase 2, Task 5: failed answer jobs in the dead-letter queue (the asks table is new: create_all)
    "ALTER TABLE dead_letters ADD COLUMN IF NOT EXISTS ask_id varchar(32) "
    "REFERENCES asks (id) ON DELETE CASCADE",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_dead_letter_ask ON dead_letters (job, ask_id) "
    "WHERE ask_id IS NOT NULL",
    # Phase 2, Task 9: name vectors of the graph nodes (entity resolution; kg_merge is new: create_all)
    f"ALTER TABLE kg_node ADD COLUMN IF NOT EXISTS embedding vector({EMBED_DIM})",
    "ALTER TABLE kg_node ADD COLUMN IF NOT EXISTS embed_model varchar(128)",
    # Phase 2, Task 12: was the question's search re-ranked by the cross-encoder
    "ALTER TABLE asks ADD COLUMN IF NOT EXISTS rerank boolean NOT NULL DEFAULT false",
]


def wait_for_db(timeout_s: float = 60) -> None:
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            with get_engine().connect():
                return
        except OperationalError:
            if time.monotonic() > deadline:
                raise
            log.info("waiting for the database...")
            time.sleep(2)


def create_extensions(engine=None) -> None:
    with (engine or get_engine()).begin() as conn:
        for statement in EXTENSIONS:
            conn.execute(text(statement))


def upgrade(engine=None) -> None:
    with (engine or get_engine()).begin() as conn:
        for statement in UPGRADES:
            conn.execute(text(statement))


def seed_users(store: UserStore | None = None) -> list[str]:
    """The admin and viewer accounts named in the environment. An account without a password is skipped."""
    s, store = get_settings(), store or UserStore()
    created = []
    for username, password, role in ((s.admin_username, s.admin_password, "admin"),
                                     (s.viewer_username, s.viewer_password, "viewer")):
        if username and password:
            store.save(username, password, role)
            created.append(f"{username} ({role})")
        else:
            log.warning("no password set for the %s account: it was not created", role)
    return created


def main() -> None:
    setup_logging()
    wait_for_db()
    create_extensions()
    Base.metadata.create_all(get_engine())   # CREATE TABLE IF NOT EXISTS for every model
    upgrade()
    log.info("accounts ready: %s", ", ".join(seed_users()) or "none")
    log.info("database ready")


if __name__ == "__main__":
    main()
