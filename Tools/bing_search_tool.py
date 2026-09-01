"""Bing / GitHub 搜索工具封装(供 MainToolCall 调用)。

从旧 websearch_tool.py 迁移而来: websearch_agent 那套(7后端+trafilatura抽取)
已删除, 只保留这两个免依赖的搜索封装 + web_fetch。

- bing_web_search:  cn.bing.com 搜索(curl_cffi, 免 key)
- github_code_search: GitHub Code Search API(urllib, 需 GITHUB_TOKEN)
"""

from __future__ import annotations

# 确保 WebSearch 子包路径在 sys.path 中(web_search / github_search 子模块)
import os as _os
import sys as _sys

_WEBSEARCH_ROOT = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "WebSearch")
_WEBSEARCH_GITHUB_PATH = _os.path.join(_WEBSEARCH_ROOT, "Github_search")
for _p in (_WEBSEARCH_ROOT, _WEBSEARCH_GITHUB_PATH):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)


def _format_result_list(results: list[dict], fields: tuple[str, ...]) -> str:
    """把搜索结果列表格式化为 Agent 可读的纯文本。"""
    if not results:
        return "未找到搜索结果"
    lines: list[str] = []
    for i, item in enumerate(results, 1):
        parts = [f"[{i}] {item.get('title', '')}"]
        for field in fields:
            if field == "title":
                continue
            value = item.get(field, "")
            if value:
                label = field.upper() if field in {"url", "link"} else field
                if field in {"link", "url"}:
                    parts.append(f"URL: {value}")
                elif field == "repo":
                    parts.append(f"Repo: {value}")
                else:
                    parts.append(str(value))
        lines.append("\n".join(parts))
    return "\n\n".join(lines)


def bing_web_search(
    query: str,
    num_results: int = 10,
    language: str = "auto",
    proxy: str = "",
    use_proxy: bool = False,
) -> str:
    """Bing 网页搜索(cn.bing.com)，返回标题+链接+摘要。无需 API key。"""
    try:
        from web_search import bing_search

        # use_proxy 优先于显式 proxy: 开启时按目标 URL 用 PAC 解析
        if use_proxy and not proxy:
            from Tools.proxy_util import resolve_curlcffi_proxy
            resolved = resolve_curlcffi_proxy("https://cn.bing.com/search")
            if resolved:
                proxy = resolved

        results = bing_search(
            query.strip(),
            num_results=num_results,
            language=language or "auto",
            proxy=proxy or None,
        )
        return _format_result_list(results, ("title", "link", "snippet"))
    except Exception as e:
        return f"错误: Bing 搜索失败: {e}"


def github_code_search(
    query: str,
    num_results: int = 10,
    token: str = "",
    use_proxy: bool = False,
) -> str:
    """GitHub 源码搜索，支持 language:/repo:/path: 等语法。需 GITHUB_TOKEN。"""
    try:
        from github_search import github_search_code

        # use_proxy 时按 GitHub API URL 解析代理(urllib ProxyHandler)
        proxy_handler = None
        if use_proxy:
            from Tools.proxy_util import get_urllib_proxy_handler
            proxy_handler = get_urllib_proxy_handler("https://api.github.com/search/code")

        results = github_search_code(
            query.strip(),
            num_results=num_results,
            token=token or None,
            proxy_handler=proxy_handler,
        )
        return _format_result_list(results, ("title", "link", "repo", "snippet"))
    except Exception as e:
        return f"错误: GitHub 搜索失败: {e}"