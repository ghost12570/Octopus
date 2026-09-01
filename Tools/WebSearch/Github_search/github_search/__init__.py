"""github_search: a standalone GitHub Code Search tool for Agents.

Public entry point:

    >>> from github_search import github_search_code
    >>> results = github_search_code("Semaphore language:python", num_results=5)
    >>> results[0]
    {"title": "python/cpython/Lib/asyncio/locks.py", "link": "https://github.com/...", ...}

Requires a GitHub token via the ``GITHUB_TOKEN`` environment variable or the
``token=`` argument. Raises ``NoResultsError`` when nothing is found.
"""

from __future__ import annotations

from .exceptions import (
    AuthError,
    GitHubSearchError,
    NoResultsError,
    RateLimitError,
    SearchRequestError,
)
from .logger import configure_logging
from .searcher import github_search_code

__all__ = [
    "github_search_code",
    "configure_logging",
    "GitHubSearchError",
    "AuthError",
    "SearchRequestError",
    "RateLimitError",
    "NoResultsError",
]

__version__ = "0.1.0"