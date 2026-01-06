from __future__ import annotations

import sys

from loguru import logger


def configure_logging(level: str = "INFO", json_logs: bool = False) -> None:
    logger.remove()
    logger.add(sys.stdout, level=level, serialize=json_logs)


__all__ = ["logger", "configure_logging"]
