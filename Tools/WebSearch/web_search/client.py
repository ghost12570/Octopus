"""HTTP client for fetching Bing search result pages.

Uses ``curl_cffi`` with Chrome TLS impersonation to reduce the chance of being
blocked by Bing's bot detection. Falls back cleanly to a clear exception when
the request fails.
"""

from __future__ import annotations

from urllib.parse import urlencode

from curl_cffi import requests as cffi_requests

from .exceptions import SearchRequestError
from .logger import get_logger

_logger = get_logger()

BING_BASE_URL = "https://cn.bing.com/search"

# A realistic desktop Chrome fingerprint for curl_cffi to impersonate.
_IMPERSONATE = "chrome"

_DEFAULT_HEADERS = {
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Upgrade-Insecure-Requests": "1",
}


def build_search_url(query: str, count: int, offset: int, market: dict[str, str]) -> str:
    """Build a Bing search URL with query, paging and market params."""
    params = {
        "q": query,
        "count": count,
        "first": offset + 1,  # Bing uses 1-based result offset.
        **market,
    }
    return f"{BING_BASE_URL}?{urlencode(params)}"


def fetch_html(
    query: str,
    *,
    count: int,
    offset: int,
    market: dict[str, str],
    timeout: float,
    proxy: str | None = None,
) -> str:
    """Fetch the raw HTML of a Bing search page.

    Raises:
        SearchRequestError: On network failure, timeout, or non-2xx status.
    """
    url = build_search_url(query, count=count, offset=offset, market=market)
    _logger.debug("Requesting Bing URL: %s", url)
    _logger.debug("Timeout=%.1fs proxy=%s impersonate=%s", timeout, proxy, _IMPERSONATE)

    proxies = {"http": proxy, "https": proxy} if proxy else None

    try:
        response = cffi_requests.get(
            url,
            headers=_DEFAULT_HEADERS,
            timeout=timeout,
            impersonate=_IMPERSONATE,
            proxies=proxies,
        )
    except Exception as exc:  # curl_cffi raises its own error hierarchy.
        _logger.debug("Request raised %s: %s", type(exc).__name__, exc)
        raise SearchRequestError(f"Request to Bing failed: {exc}") from exc

    _logger.debug("Response status=%s length=%d bytes", response.status_code, len(response.content))

    if response.status_code != 200:
        raise SearchRequestError(
            f"Bing returned unexpected HTTP status {response.status_code}."
        )

    return response.text