"""Map GitHub Code Search API JSON to result records."""

from __future__ import annotations

from .logger import get_logger

_logger = get_logger()


def map_items(items: list[dict]) -> list[dict[str, str]]:
    """Convert API ``items`` into ``title`` / ``link`` / ``snippet`` / ``repo`` dicts."""
    results: list[dict[str, str]] = []
    for item in items:
        repo = _repo_full_name(item)
        path = item.get("path", "").strip()
        html_url = item.get("html_url", "").strip()
        name = item.get("name", "").strip()

        if not html_url:
            continue

        title = f"{repo}/{path}" if repo and path else (path or name or html_url)
        snippet = _build_snippet(item, repo=repo, path=path)

        record = {
            "title": title,
            "link": html_url,
            "snippet": snippet,
            "repo": repo,
        }
        results.append(record)
        _logger.debug("Mapped result: %s", title)

    return results


def _repo_full_name(item: dict) -> str:
    repository = item.get("repository") or {}
    return str(repository.get("full_name", "")).strip()


def _build_snippet(item: dict, *, repo: str, path: str) -> str:
    """Prefer API text-match fragments; fall back to repo/path metadata."""
    matches = item.get("text_matches") or []
    fragments: list[str] = []
    for match in matches:
        fragment = str(match.get("fragment", "")).strip()
        if fragment:
            fragments.append(" ".join(fragment.split()))

    if fragments:
        return " ... ".join(fragments)

    if repo and path:
        return f"repo: {repo}, path: {path}"
    return ""