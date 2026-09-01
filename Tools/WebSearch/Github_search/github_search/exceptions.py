"""Custom exceptions for the github_search module."""


class GitHubSearchError(Exception):
    """Base exception for all github_search errors."""


class AuthError(GitHubSearchError):
    """Raised when no GitHub token is available or authentication fails."""


class SearchRequestError(GitHubSearchError):
    """Raised when the GitHub API request fails (network / status / timeout)."""


class RateLimitError(GitHubSearchError):
    """Raised when the GitHub API rate limit is exceeded."""


class NoResultsError(GitHubSearchError):
    """Raised when the search succeeds but yields zero usable results."""