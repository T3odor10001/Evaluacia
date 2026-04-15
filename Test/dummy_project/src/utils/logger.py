"""Logging helpers.

A thin module-level wrapper around ``logging.basicConfig`` so every
logger in the project shares the same format without the caller having
to configure handlers themselves.
"""
from __future__ import annotations

import logging
import sys

_DEFAULT_FORMAT = "%(asctime)s [%(name)s] %(levelname)s: %(message)s"
_configured = False


def configure(level: int = logging.INFO, fmt: str = _DEFAULT_FORMAT) -> None:
    """Install a stdout handler on the root logger, once."""
    global _configured
    if _configured:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(fmt))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    """Return a logger, configuring the root handler on first use."""
    configure()
    return logging.getLogger(name)


def set_level(level: int) -> None:
    configure()
    logging.getLogger().setLevel(level)
