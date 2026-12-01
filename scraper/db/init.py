"""Create the tables. Run once at startup by the `migrate` container; safe to run again (idempotent)."""

from __future__ import annotations

import logging
import time

from sqlalchemy.exc import OperationalError

from ..logging_setup import setup_logging
from .models import Base
from .session import get_engine

log = logging.getLogger(__name__)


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


def main() -> None:
    setup_logging()
    wait_for_db()
    Base.metadata.create_all(get_engine())   # CREATE TABLE IF NOT EXISTS for every model
    log.info("database ready")


if __name__ == "__main__":
    main()
