"""Search orchestration: the public ``github_search_code`` entry point."""

from __future__ import annotations

from .client import resolve_token, search_code_page
from .exceptions import NoResultsError
from .logger import configure_logging, get_logger
from .mapper import map_items

_logger = get_logger()

_MAX_PAGES = 10


def github_search_code(
    query: str,
    num_results: int = 10,
    *,
    token: str | None = None,
    timeout: float = 15.0,
    debug: bool = False,
    proxy_handler: "object | None" = None,
) -> list[dict[str, str]]:
    """Search GitHub source code via the official Code Search API.

    Args:
        query: GitHub code search query (supports ``language:``, ``repo:``,
            ``path:``, ``org:``, etc.).
        num_results: Desired number of results (default 10). Must be >= 1.
        token: GitHub personal access token. When omitted, reads
            ``GITHUB_TOKEN`` from the environment.
        timeout: Per-request timeout in seconds.
        debug: When True, enable DEBUG logging tracing the whole operation.

    Returns:
        A list of dicts with ``title``, ``link``, ``snippet``, and ``repo``.
        ``link`` is the file's ``html_url`` on GitHub.

    Raises:
        ValueError: If ``query`` is empty or ``num_results`` < 1.
        AuthError: If no token is available or authentication fails.
        SearchRequestError: If the API request fails.
        RateLimitError: If the API rate limit is exceeded.
        NoResultsError: If the search succeeds but yields zero results.
    """
    configure_logging(debug=debug)

    if not query or not query.strip():
        raise ValueError("query must be a non-empty string.")
    if num_results < 1:
        raise ValueError("num_results must be >= 1.")

    query = query.strip()
    resolved_token = resolve_token(token)
    _logger.debug(
        "Starting GitHub code search: query=%r num_results=%d",
        query,
        num_results,
    )

    collected: list[dict[str, str]] = []
    seen_links: set[str] = set()
    page = 0

    while len(collected) < num_results and page < _MAX_PAGES:
        page += 1
        remaining = num_results - len(collected)
        per_page = min(remaining, 100)
        _logger.debug("Fetching page %d (per_page=%d)", page, per_page)

        payload = search_code_page(
            query,
            token=resolved_token,
            page=page,
            per_page=per_page,
            timeout=timeout,
            proxy_handler=proxy_handler,
        )
        items = payload.get("items") or []
        _logger.debug(
            "Page %d returned %d item(s), total_count=%s incomplete=%s",
            page,
            len(items),
            payload.get("total_count"),
            payload.get("incomplete_results"),
        )

        if not items:
            break

        page_results = map_items(items)
        new_count = 0
        for item in page_results:
            if item["link"] in seen_links:
                continue
            seen_links.add(item["link"])
            collected.append(item)
            new_count += 1
            if len(collected) >= num_results:
                break

        _logger.debug("Page %d added %d new result(s); total=%d", page, new_count, len(collected))

        if new_count == 0:
            break

    if not collected:
        raise NoResultsError(f"No GitHub code results found for query {query!r}.")

    _logger.debug("Search finished: returning %d result(s)", len(collected))
    return collected[:num_results]