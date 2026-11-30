"""One log format for every container: time, level, logger, message."""

from __future__ import annotations

import logging

from .settings import get_settings


def setup_logging() -> None:
    logging.basicConfig(
        level=get_settings().log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
