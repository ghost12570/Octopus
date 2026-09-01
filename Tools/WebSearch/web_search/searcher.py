"""Search orchestration: the public ``bing_search`` entry point.

Ties together language resolution, HTTP fetching, HTML parsing and paging.
This is the single function an Agent (or any caller) is expected to import.
"""

from __future__ import annotations

from .client import fetch_html
from .exceptions import NoResultsError
from .lang import resolve_market
from .logger import configure_logging, get_logger
from .parser import parse_results

_logger = get_logger()

# Bing serves roughly this many organic results per page.
_RESULTS_PER_PAGE = 10
# Safety cap so a large ``num_results`` can never loop forever.
_MAX_PAGES = 10


def bing_search(
    query: str,
    num_results: int = 10,
    *,
    language: str | None = "auto",
    timeout: float = 15.0,
    proxy: str | None = None,
    debug: bool = False,
) -> list[dict[str, str]]:
    """Search cn.bing.com and return organic results as title/link records.

    Args:
        query: The search text. May be Chinese, English, or mixed.
        num_results: Desired number of results (default 10). Must be >= 1.
        language: ``"zh"``, ``"en"``, or ``"auto"`` (default). ``"auto"``
            detects Chinese vs English from the query and picks the Bing market.
        timeout: Per-request timeout in seconds.
        proxy: Optional proxy URL (e.g. ``"http://127.0.0.1:7890"``).
        debug: When True, enable DEBUG logging tracing the whole operation.

    Returns:
        A list of ``{"title": str, "link": str, "snippet": str}`` dicts.
        Links keep Bing's original redirect (``bing.com/ck/a``) form.
        ``snippet`` is the result description text when Bing provides it.

    Raises:
        ValueError: If ``query`` is empty or ``num_results`` < 1.
        SearchRequestError: If the HTTP request(s) fail.
        NoResultsError: If no usable results are found.
    """
    configure_logging(debug=debug)

    if not query or not query.strip():
        raise ValueError("query must be a non-empty string.")
    if num_results < 1:
        raise ValueError("num_results must be >= 1.")

    query = query.strip()
    resolved_lang, market = resolve_market(query, language)
    _logger.debug(
        "Starting search: query=%r num_results=%d language=%s market=%s",
        query,
        num_results,
        resolved_lang,
        market,
    )

    collected: list[dict[str, str]] = []
    seen_links: set[str] = set()
    offset = 0
    page = 0

    while len(collected) < num_results and page < _MAX_PAGES:
        page += 1
        remaining = num_results - len(collected)
        _logger.debug("Fetching page %d (offset=%d, remaining=%d)", page, offset, remaining)

        html = fetch_html(
            query,
            count=_RESULTS_PER_PAGE,
            offset=offset,
            market=market,
            timeout=timeout,
            proxy=proxy,
        )
        page_results = parse_results(html, max_results=_RESULTS_PER_PAGE)

        if not page_results:
            _logger.debug("Page %d yielded no results; stopping pagination.", page)
            break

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

        # If a page returns only duplicates, further paging is unlikely to help.
        if new_count == 0:
            break

        offset += _RESULTS_PER_PAGE

    if not collected:
        raise NoResultsError(f"No results found for query {query!r}.")

    _logger.debug("Search finished: returning %d result(s)", len(collected))
    return collected[:num_results]