"""Runtime configuration from HARNESS_* environment variables (drift item 1)."""

from __future__ import annotations

import logging
import os

import structlog

DEFAULT_MODEL = "claude-sonnet-4-6"
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_LOG_LEVEL = "INFO"


def harness_model() -> str:
    return os.environ.get("HARNESS_MODEL") or DEFAULT_MODEL


def harness_max_attempts() -> int:
    raw = os.environ.get("HARNESS_MAX_ATTEMPTS", "")
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_ATTEMPTS
    return value if value >= 1 else DEFAULT_MAX_ATTEMPTS


def harness_log_level() -> int:
    name = (os.environ.get("HARNESS_LOG_LEVEL") or DEFAULT_LOG_LEVEL).upper()
    level = logging.getLevelName(name)
    return level if isinstance(level, int) else logging.INFO


def configure_logging() -> None:
    """Apply HARNESS_LOG_LEVEL to stdlib logging and structlog."""
    level = harness_log_level()
    logging.basicConfig(level=level)
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(level))
