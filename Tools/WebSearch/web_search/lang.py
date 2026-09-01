"""Query language detection and Bing market/language mapping.

The tool supports both Chinese and English queries. We use a regex over the
CJK Unicode ranges to decide whether a query is (partly) Chinese and pick the
matching Bing market (``mkt``) and interface language (``setlang``).
"""

from __future__ import annotations

import re
from typing import Literal

Language = Literal["zh", "en"]

# Covers common CJK ideographs (incl. Ext-A) so mixed zh/en queries count as zh.
_CJK_PATTERN = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002a6df]"
)

# Bing query params per language.
_MARKET_MAP: dict[Language, dict[str, str]] = {
    "zh": {"mkt": "zh-CN", "setlang": "zh-Hans"},
    "en": {"mkt": "en-US", "setlang": "en"},
}


def detect_language(query: str) -> Language:
    """Return ``"zh"`` if the query contains any CJK character, else ``"en"``."""
    return "zh" if _CJK_PATTERN.search(query) else "en"


def market_params(language: Language) -> dict[str, str]:
    """Return Bing ``mkt``/``setlang`` params for the given language."""
    return dict(_MARKET_MAP[language])


def resolve_market(query: str, language: str | None = None) -> tuple[Language, dict[str, str]]:
    """Resolve the effective language and Bing market params.

    Args:
        query: The search query.
        language: Optional override, one of ``"zh"``, ``"en"``, or ``"auto"``.
            When ``None`` or ``"auto"``, the language is auto-detected.

    Returns:
        A ``(language, params)`` tuple.
    """
    if language in (None, "auto"):
        resolved: Language = detect_language(query)
    elif language in ("zh", "en"):
        resolved = language  # type: ignore[assignment]
    else:
        raise ValueError(
            f"Unsupported language {language!r}; expected 'zh', 'en', or 'auto'."
        )
    return resolved, market_params(resolved)