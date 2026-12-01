"""One log format for every container: time, level, logger, message."""

from __future__ import annotations

import logging

from .settings import get_settings


def quiet_libraries() -> None:
    """httpx logs every request at INFO; our own log lines already say what was fetched."""
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def setup_logging() -> None:
    logging.basicConfig(
        level=get_settings().log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    quiet_libraries()
