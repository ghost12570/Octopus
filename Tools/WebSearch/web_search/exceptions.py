"""Custom exceptions for the web_search module."""


class WebSearchError(Exception):
    """Base exception for all web_search errors."""


class SearchRequestError(WebSearchError):
    """Raised when the HTTP request to Bing fails (network / status / timeout)."""


class SearchParseError(WebSearchError):
    """Raised when the Bing HTML response cannot be parsed as expected."""


class NoResultsError(WebSearchError):
    """Raised when the search succeeds but yields zero usable results."""