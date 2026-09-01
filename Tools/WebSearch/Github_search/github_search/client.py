"""GitHub Code Search API client."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from .exceptions import AuthError, RateLimitError, SearchRequestError
from .logger import get_logger

_logger = get_logger()

API_URL = "https://api.github.com/search/code"
TOKEN_ENV = "GITHUB_TOKEN"

# Request text-match metadata so snippets can be populated when available.
_ACCEPT = "application/vnd.github.text-match+json"
_API_VERSION = "2022-11-28"

# GitHub allows up to 100 results per page for search.
_MAX_PER_PAGE = 100


def resolve_token(token: str | None = None) -> str:
    """Return an explicit token or read ``GITHUB_TOKEN`` from the environment."""
    resolved = token or os.environ.get(TOKEN_ENV, "").strip()
    if not resolved:
        raise AuthError(
            f"GitHub token is required. Set the {TOKEN_ENV} environment variable "
            "or pass token= explicitly."
        )
    return resolved


def search_code_page(
    query: str,
    *,
    token: str,
    page: int,
    per_page: int,
    timeout: float,
    proxy_handler: "urllib.request.BaseHandler | None" = None,
) -> dict:
    """Fetch one page of GitHub code search results.

    Raises:
        SearchRequestError: Network failure, timeout, or unexpected HTTP status.
        AuthError: Missing/invalid credentials (401).
        RateLimitError: API rate limit exceeded (403 with limit headers).
    """
    per_page = max(1, min(per_page, _MAX_PER_PAGE))
    params = urllib.parse.urlencode(
        {"q": query, "page": page, "per_page": per_page, "sort": "indexed", "order": "desc"}
    )
    url = f"{API_URL}?{params}"
    _logger.debug("Requesting GitHub API: %s", url)

    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": _ACCEPT,
            "X-GitHub-Api-Version": _API_VERSION,
            "User-Agent": "github-search-tool",
        },
        method="GET",
    )

    # 代理: 传入 proxy_handler 时用 opener 走代理, 否则直连
    urlopen = urllib.request.urlopen
    if proxy_handler is not None:
        opener = urllib.request.build_opener(proxy_handler)
        urlopen = opener.open

    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            _logger.debug(
                "Response status=%s length=%d bytes",
                response.status,
                len(body),
            )
            return json.loads(body)
    except urllib.error.HTTPError as exc:
        detail = _read_error_body(exc)
        _logger.debug("HTTPError status=%s detail=%s", exc.code, detail)

        if exc.code == 401:
            raise AuthError(
                "GitHub authentication failed. Check that your token is valid."
            ) from exc
        if exc.code == 403 and _is_rate_limited(exc):
            reset = exc.headers.get("X-RateLimit-Reset", "unknown")
            raise RateLimitError(
                f"GitHub API rate limit exceeded. Resets at epoch {reset}."
            ) from exc
        if exc.code == 422:
            raise SearchRequestError(
                f"GitHub rejected the query: {detail or query!r}"
            ) from exc
        raise SearchRequestError(
            f"GitHub API returned HTTP {exc.code}: {detail or exc.reason}"
        ) from exc
    except urllib.error.URLError as exc:
        _logger.debug("URLError: %s", exc)
        raise SearchRequestError(f"Request to GitHub API failed: {exc}") from exc
    except TimeoutError as exc:
        raise SearchRequestError(f"Request to GitHub API timed out after {timeout}s.") from exc


def _read_error_body(exc: urllib.error.HTTPError) -> str:
    try:
        return exc.read().decode("utf-8", errors="replace").strip()
    except Exception:
        return ""


def _is_rate_limited(exc: urllib.error.HTTPError) -> bool:
    remaining = exc.headers.get("X-RateLimit-Remaining")
    if remaining == "0":
        return True
    body = _read_error_body(exc).lower()
    return "rate limit" in body