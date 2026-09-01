"""Command-line interface for the github_search tool.

Usage:
    set GITHUB_TOKEN=ghp_xxx
    python -m github_search "Semaphore language:python" -n 5 --debug
"""

from __future__ import annotations

import argparse
import json
import sys

from .exceptions import GitHubSearchError
from .searcher import github_search_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="github_search",
        description="Search GitHub source code via the Code Search API.",
    )
    parser.add_argument("query", help="GitHub code search query.")
    parser.add_argument(
        "-n",
        "--num-results",
        type=int,
        default=10,
        help="Number of results to return (default: 10).",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="GitHub token (default: read from GITHUB_TOKEN env var).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="Per-request timeout in seconds (default: 15).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output results as JSON instead of plain text.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable DEBUG logging tracing the whole operation.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        results = github_search_code(
            args.query,
            num_results=args.num_results,
            token=args.token,
            timeout=args.timeout,
            debug=args.debug,
        )
    except GitHubSearchError as exc:
        print(f"[github_search] error: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"[github_search] invalid argument: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for i, item in enumerate(results, start=1):
            print(f"{i}. {item['title']}")
            print(f"   {item['link']}")
            snippet = item.get("snippet", "")
            if snippet:
                print(f"   {snippet}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())