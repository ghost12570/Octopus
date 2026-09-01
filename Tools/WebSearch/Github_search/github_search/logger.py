"""Logging setup for the github_search module."""

from __future__ import annotations

import logging
import sys

LOGGER_NAME = "github_search"

_logger = logging.getLogger(LOGGER_NAME)
_logger.addHandler(logging.NullHandler())

_configured = False


def configure_logging(debug: bool = False, *, to_stderr: bool = True) -> logging.Logger:
    """Configure and return the module logger."""
    global _configured

    level = logging.DEBUG if debug else logging.WARNING
    _logger.setLevel(level)

    if to_stderr and not _has_stream_handler():
        handler = logging.StreamHandler(stream=sys.stderr)
        handler.setFormatter(
            logging.Formatter(
                fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )
        _logger.addHandler(handler)

    for handler in _logger.handlers:
        if isinstance(handler, logging.StreamHandler):
            handler.setLevel(level)

    _configured = True
    _logger.debug("Logging configured (debug=%s)", debug)
    return _logger


def _has_stream_handler() -> bool:
    return any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, logging.NullHandler)
        for h in _logger.handlers
    )


def get_logger() -> logging.Logger:
    """Return the module logger (configuring a quiet default if needed)."""
    if not _configured:
        configure_logging(debug=False)
    return _logger