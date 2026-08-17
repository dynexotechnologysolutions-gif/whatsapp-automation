from __future__ import annotations

import logging
import sys
from typing import Optional


def get_logger(name: str, level: Optional[str] = None) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.setLevel(getattr(logging, (level or "INFO").upper(), logging.INFO))

    if logger.handlers:
        return logger

    handler = logging.StreamHandler(sys.stdout)
    # Structured format: event=... component=... message=...
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    logger.propagate = False
    return logger

def log_structured(logger: logging.Logger, level: int, event: str, component: str, message: str, **kwargs: object) -> None:
    """Log a structured message."""
    extra = {"event": event, "component": component, **kwargs}
    msg = f"{event} | {message}"
    logger.log(level, msg, extra=extra)
