"""
通用 HTTP 请求工具

与 web_fetch（抓网页转纯文本）不同：本工具面向 API 调用，支持
任意方法、自定义 Header、JSON/表单/原始 Body、查询参数，并返回
结构化状态码与响应体。适合调用 REST API、Webhook、本地服务等。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

from Common.debug_log import debug

DEFAULT_TIMEOUT = 30
MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_TEXT_CHARS = 20000
DEFAULT_UA = "Mozilla/5.0 (compatible; Octopus-Agent/1.0)"


def _error(message: str) -> str:
    debug(f"http_request: {message}", "error")
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def http_request(
    url: str,
    method: str = "GET",
    headers: Optional[dict] = None,
    params: Optional[dict] = None,
    body: Any = None,
    json_body: Any = None,
    timeout: int = DEFAULT_TIMEOUT,
    follow_redirects: bool = True,
) -> str:
    """
    发送 HTTP 请求并返回结构化结果。

    - json_body 与 body 互斥；提供 json_body 时自动设置 Content-Type: application/json
    - params 会拼接到 URL query string
    """
    if not isinstance(url, str) or not url.strip():
        return _error("url 不能为空")
    url = url.strip()
    if not url.lower().startswith(("http://", "https://")):
        return _error("url 必须以 http:// 或 https:// 开头")

    method = (method or "GET").strip().upper()
    allowed = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
    if method not in allowed:
        return _error(f"不支持的 method: {method}")

    try:
        timeout = int(timeout)
    except (TypeError, ValueError):
        return _error("timeout 必须是整数")
    timeout = max(1, min(timeout, 120))

    if not isinstance(follow_redirects, bool):
        return _error("follow_redirects 必须是布尔值")

    if params is not None:
        if not isinstance(params, dict):
            return _error("params 必须是对象（字典）")
        query = urllib.parse.urlencode({str(k): str(v) for k, v in params.items()})
        sep = "&" if ("?" in url) else "?"
        url = f"{url}{sep}{query}" if query else url

    req_headers: dict[str, str] = {"User-Agent": DEFAULT_UA}
    if headers is not None:
        if not isinstance(headers, dict):
            return _error("headers 必须是对象（字典）")
        for k, v in headers.items():
            if not isinstance(k, str) or not isinstance(v, (str, int, float, bool)):
                return _error("headers 的键必须是字符串，值必须是标量")
            req_headers[k] = str(v)

    data: Optional[bytes] = None
    if json_body is not None and body is not None:
        return _error("json_body 与 body 不能同时提供")

    if json_body is not None:
        try:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError) as e:
            return _error(f"json_body 无法序列化: {e}")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
    elif body is not None:
        if isinstance(body, bytes):
            data = body
        elif isinstance(body, str):
            data = body.encode("utf-8")
        elif isinstance(body, dict):
            data = urllib.parse.urlencode({str(k): str(v) for k, v in body.items()}).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        else:
            return _error("body 必须是字符串、字典或已编码内容")

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802
            return None

    handlers = []
    if not follow_redirects:
        handlers.append(_NoRedirect())

    # 统一注入代理处理器
    try:
        from Tools.proxy_util import get_urllib_proxy_handler
        proxy_handler = get_urllib_proxy_handler(url)
        if proxy_handler is not None:
            handlers.append(proxy_handler)
    except Exception as e:
        debug(f"http_request: 加载代理失败: {e}", "warning")

    opener = urllib.request.build_opener(*handlers)

    request = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    debug(f"http_request: {method} {url}")

    try:
        with opener.open(request, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            resp_headers = {k: v for k, v in resp.headers.items()}
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            truncated = len(raw) > MAX_RESPONSE_BYTES
            if truncated:
                raw = raw[:MAX_RESPONSE_BYTES]
            content_type = resp_headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        status = e.code
        resp_headers = {k: v for k, v in (e.headers.items() if e.headers else [])}
        raw = e.read(MAX_RESPONSE_BYTES) if e.fp else b""
        truncated = False
        content_type = resp_headers.get("Content-Type", "")
    except urllib.error.URLError as e:
        return _error(f"请求失败: {e.reason}")
    except TimeoutError:
        return _error(f"请求超时（>{timeout}s）")
    except OSError as e:
        return _error(f"网络错误: {e}")

    text = raw.decode("utf-8", errors="replace")
    parsed_json = None
    if "application/json" in content_type.lower() or text.lstrip().startswith(("{", "[")):
        try:
            parsed_json = json.loads(text)
        except json.JSONDecodeError:
            parsed_json = None

    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS] + f"\n...[响应已截断，上限 {MAX_TEXT_CHARS} 字符]"
        truncated = True

    result = {
        "ok": 200 <= int(status) < 400,
        "status": int(status),
        "url": url,
        "method": method,
        "headers": resp_headers,
        "body": text,
        "json": parsed_json,
        "truncated": truncated,
        "bytes": len(raw),
    }
    return json.dumps(result, ensure_ascii=False)