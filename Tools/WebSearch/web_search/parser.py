"""Parse Bing search result HTML into structured records.

Only organic ("blue link") results are extracted. Links are kept exactly as
Bing returns them (including ``bing.com/ck/a`` redirect wrappers) per the
tool's requirement to preserve Bing redirect links.
"""

from __future__ import annotations

from bs4 import BeautifulSoup

from .logger import get_logger

_logger = get_logger()

# Selectors for the description text under an organic result, in priority order.
_SNIPPET_SELECTORS = (
    ".b_caption p",
    "p.b_lineclamp2",
    "p.b_lineclamp3",
    "p.b_lineclamp4",
    ".b_lineclamp2",
    ".b_lineclamp3",
    ".b_lineclamp4",
    ".b_algoSlug",
    "div.b_caption",
)


def _extract_snippet(block) -> str:
    """Return the snippet text for a ``li.b_algo`` block, or empty string."""
    for selector in _SNIPPET_SELECTORS:
        element = block.select_one(selector)
        if element is None:
            continue
        text = element.get_text(separator=" ", strip=True)
        if text:
            return text
    return ""


def parse_results(html: str, max_results: int) -> list[dict[str, str]]:
    """Extract organic results from Bing SERP HTML.

    Args:
        html: Raw HTML of a Bing ``/search`` response.
        max_results: Maximum number of records to return.

    Returns:
        A list of ``{"title": str, "link": str, "snippet": str}`` dicts,
        in page order. ``snippet`` is empty when Bing does not provide one.
    """
    soup = BeautifulSoup(html, "html.parser")
    results: list[dict[str, str]] = []
    seen_links: set[str] = set()

    algo_blocks = soup.select("li.b_algo")
    _logger.debug("Found %d 'li.b_algo' blocks in HTML", len(algo_blocks))

    for block in algo_blocks:
        anchor = block.select_one("h2 a[href]")
        if anchor is None:
            # Some layouts nest the primary link under a title container.
            anchor = block.select_one("a.tilk[href]") or block.select_one("a[href]")
        if anchor is None:
            continue

        link = anchor.get("href", "").strip()
        title = anchor.get_text(separator=" ", strip=True)

        if not link or not title:
            continue
        if not link.lower().startswith(("http://", "https://")):
            # Skip in-page anchors / javascript: links.
            continue
        if link in seen_links:
            continue

        snippet = _extract_snippet(block)
        seen_links.add(link)
        results.append({"title": title, "link": link, "snippet": snippet})
        _logger.debug(
            "Parsed result #%d: %s -> %s snippet=%r",
            len(results),
            title,
            link,
            snippet[:80] + ("..." if len(snippet) > 80 else ""),
        )

        if len(results) >= max_results:
            break

    _logger.debug("Parser produced %d result(s)", len(results))
    return results