"""Logging setup for the web_search module.

Provides a single module-level logger with a debug switch. The logger records
the whole search workflow (request params, URLs, status, parsing steps) so that
issues can be traced afterwards. Debug output can be turned off later with a
single call to ``configure_logging(debug=False)`` (the default).
"""

from __future__ import annotations

import logging
import sys

LOGGER_NAME = "web_search"

_logger = logging.getLogger(LOGGER_NAME)
_logger.addHandler(logging.NullHandler())

_configured = False


def configure_logging(debug: bool = False, *, to_stderr: bool = True) -> logging.Logger:
    """Configure and return the module logger.

    Args:
        debug: When True, emit DEBUG-level logs tracing the full operation.
            When False, only WARNING and above are emitted (quiet by default).
        to_stderr: When True, attach a stream handler writing to stderr. Set to
            False if the host application manages handlers itself.

    Returns:
        The configured ``web_search`` logger.
    """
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

    # Keep every attached stream handler in sync with the requested level.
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