"""Command-line interface for the web_search tool.

Usage:
    python -m web_search "搜索关键词" -n 10 --debug
    python -m web_search "python tutorial" --lang en --json
"""

from __future__ import annotations

import argparse
import json
import sys

from .exceptions import WebSearchError
from .searcher import bing_search


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="web_search",
        description="Search cn.bing.com and print title/link results.",
    )
    parser.add_argument("query", help="Search text (Chinese, English, or mixed).")
    parser.add_argument(
        "-n",
        "--num-results",
        type=int,
        default=10,
        help="Number of results to return (default: 10).",
    )
    parser.add_argument(
        "--lang",
        choices=["auto", "zh", "en"],
        default="auto",
        help="Query language / Bing market (default: auto-detect).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="Per-request timeout in seconds (default: 15).",
    )
    parser.add_argument(
        "--proxy",
        default=None,
        help="Optional proxy URL, e.g. http://127.0.0.1:7890.",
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
        results = bing_search(
            args.query,
            num_results=args.num_results,
            language=args.lang,
            timeout=args.timeout,
            proxy=args.proxy,
            debug=args.debug,
        )
    except WebSearchError as exc:
        print(f"[web_search] error: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"[web_search] invalid argument: {exc}", file=sys.stderr)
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