"""Send story_voice.* log records to stderr without enabling global INFO noise."""

from __future__ import annotations

import logging
import sys

_CONFIGURED = False
_LOGGER_ROOT = "story_voice"


def configure_service_logging() -> None:
    """Enable INFO logging on story_voice loggers only (stderr). Idempotent."""
    global _CONFIGURED
    if _CONFIGURED:
        return
    _CONFIGURED = True

    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter("%(message)s"))

    root = logging.getLogger(_LOGGER_ROOT)
    if not root.handlers:
        root.addHandler(handler)
    root.setLevel(logging.INFO)
    root.propagate = False