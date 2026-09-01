"""web_search: a self-contained Bing (cn.bing.com) search tool for Agents.

Public entry point:

    >>> from web_search import bing_search
    >>> results = bing_search("python 异步教程", num_results=10)
    >>> results[0]
    {"title": "...", "link": "https://cn.bing.com/ck/a?...", "snippet": "..."}

Each result is a dict with ``title``, ``link``, and ``snippet``. Links keep
Bing's original redirect form. Raises ``NoResultsError`` when nothing is found.
"""

from __future__ import annotations

from .exceptions import (
    NoResultsError,
    SearchParseError,
    SearchRequestError,
    WebSearchError,
)
from .logger import configure_logging
from .searcher import bing_search

__all__ = [
    "bing_search",
    "configure_logging",
    "WebSearchError",
    "SearchRequestError",
    "SearchParseError",
    "NoResultsError",
]

__version__ = "0.1.0"