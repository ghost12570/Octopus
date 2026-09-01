"""
浏览器交互工具（Playwright）

与 web_fetch / web_extract_url（静态抓取）不同：本工具可打开真实浏览器、
点击、填写、等待、执行 JS、取渲染后 DOM。参考 Playwright MCP / Browser-Use。
缺失 Playwright 时返回安装指引：pip install playwright && playwright install chromium

线程模型（关键）：
Playwright sync API 的对象（playwright/browser/context/page）绑定到创建它的
线程，跨线程访问会抛 "cannot switch to a different thread (which happens to
have exited)"。而本项目的 LoopTask 每轮会话都可能在不同线程执行工具调用，若用
模块级全局直接复用 page，上一轮的线程退出后，下一轮在新线程碰旧 page 即崩。
因此本模块把所有 Playwright 操作收敛到单个专属常驻 daemon 线程（PlaywrightWorker）：
外部线程把操作打包成任务投递进队列，工作线程串行执行并回传 JSON 结果。page 对象
从不跨线程暴露，对外只返回可序列化的字符串。
"""

from __future__ import annotations

import json
import queue
import threading
from typing import Any, Callable

from Common.debug_log import debug

MAX_CONTENT_CHARS = 20000  # content/html/eval 返回内容的最大字符数，超长截断
DEFAULT_TIMEOUT_MS = 30000  # 页面默认操作超时（毫秒）


def _error(message: str) -> str:
    """构造统一的错误 JSON 字符串并记录日志。"""
    debug(f"browser_action: {message}", "error")
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Playwright 专属工作线程（模块级单例）
# ---------------------------------------------------------------------------
# 任务投递队列；元素为任务元组 (func, args, kwargs, result_box, done_event) 或 None 哨兵
_PW_QUEUE: queue.Queue = queue.Queue()
_PW_LOCK = threading.Lock()  # 保护工作线程的懒启动与崩溃重建
_PW_THREAD: threading.Thread | None = None  # 工作线程句柄，首次调用浏览器工具时懒启动


def _ensure_pw_thread():
    """确保 PlaywrightWorker 线程已启动且存活，死亡则重建。

    工作线程常驻不退：close 动作只清空其内部 PW 对象、不杀线程，以便下次复用；
    仅在线程异常崩溃时由本函数重新拉起。
    """
    global _PW_THREAD
    with _PW_LOCK:
        if _PW_THREAD is not None and _PW_THREAD.is_alive():
            return
        _PW_THREAD = threading.Thread(
            target=_pw_worker,
            name="PlaywrightWorker",
            daemon=True,
        )
        _PW_THREAD.start()


def _pw_worker():
    """PlaywrightWorker 主循环：串行执行队列任务，内部持有所有 PW 对象。

    PW 状态用本地字典 pw_state 维护（pw/browser/context/page），始终只在本线程
    访问，从不跨线程暴露。每个任务是一个 (func, args, kwargs, result_box, done_event)
    元组；func 签名约定为 func(pw_state, *args, **kwargs)。收到 None 哨兵则关闭
    资源并退出循环。
    """
    pw_state = {"pw": None, "browser": None, "context": None, "page": None}
    while True:
        task = _PW_QUEUE.get()
        if task is None:
            # 哨兵：优雅关闭，清理 PW 资源后退出循环（当前无调用方发送，留作扩展钩子）。
            _pw_close_all(pw_state)
            break
        func, args, kwargs, result_box, done_event = task
        try:
            result_box["value"] = func(pw_state, *args, **kwargs)
        except BaseException as exc:
            # 单次任务异常不杀线程，原样回传给调用方重新抛出。
            result_box["error"] = exc
        done_event.set()


def _run_on_pw_thread(func: Callable, *args, **kwargs):
    """把 PW 操作 func 投递给工作线程执行并阻塞等待结果。

    func 签名约定为 func(pw_state, *args, **kwargs)。返回 func 的返回值；
    工作线程内抛出的异常会在此原样重新抛出（ImportError 等也能透传）。
    """
    _ensure_pw_thread()
    result_box: dict = {}
    done_event = threading.Event()
    _PW_QUEUE.put((func, args, kwargs, result_box, done_event))
    done_event.wait()  # 阻塞至工作线程完成本任务
    if "error" in result_box:
        raise result_box["error"]
    return result_box.get("value")


def _pw_ensure_page(pw_state, headless: bool = True):
    """在工作线程内：按需启动浏览器并创建 page；已存在则直接返回。

    headless 仅在首次启动时生效；复用已有会话时忽略（与旧逻辑一致，避免中途
    切换 headless 模式）。未安装 Playwright 时在此抛 ImportError，由调用方兜底。
    """
    from playwright.sync_api import sync_playwright

    if pw_state.get("page") is not None:
        return
    pw_state["pw"] = sync_playwright().start()
    pw_state["browser"] = pw_state["pw"].chromium.launch(headless=headless)

    # 动态解析并注入 Playwright 上下文代理，避免在企业外网渲染报错
    context_kwargs = {
        "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Octopus-Browser/1.0"
    }
    try:
        from Tools.proxy_util import resolve_playwright_proxy
        # 默认使用 google 域名来测试外网代理，确保如果需要走外网，会自动命中全局 setting 中的 Px 3128 端口
        pw_proxy = resolve_playwright_proxy("https://www.google.com")
        if pw_proxy:
            context_kwargs["proxy"] = pw_proxy
            debug(f"browser_action: 成功注入 Playwright 上下文代理: {pw_proxy}")
    except Exception as e:
        debug(f"browser_action: 加载 Playwright 代理失败: {e}", "warning")

    pw_state["context"] = pw_state["browser"].new_context(**context_kwargs)
    pw_state["page"] = pw_state["context"].new_page()
    pw_state["page"].set_default_timeout(DEFAULT_TIMEOUT_MS)


def _pw_close_all(pw_state):
    """在工作线程内：按序关闭 context/browser/playwright 并清空状态。"""
    try:
        if pw_state.get("context"):
            pw_state["context"].close()
        if pw_state.get("browser"):
            pw_state["browser"].close()
        if pw_state.get("pw"):
            pw_state["pw"].stop()
    except Exception as e:
        debug(f"browser_action shutdown: {e}", "error")
    pw_state["pw"] = None
    pw_state["browser"] = None
    pw_state["context"] = None
    pw_state["page"] = None


def _pw_dispatch(
    pw_state,
    action: str,
    url: str,
    selector: str,
    text: str,
    script: str,
    key: str,
    wait_ms: int,
    screenshot_path: str,
) -> str:
    """在工作线程内执行具体 action，返回 JSON 结果字符串。

    所有 page 操作都在此函数内完成，page 对象（pw_state["page"]）仅在本线程
    访问；返回值均为可跨线程安全传递的 JSON 字符串。
    """
    page = pw_state["page"]

    if action == "open":
        if not url or not isinstance(url, str):
            return _error("open 需要 url")
        if not url.lower().startswith(("http://", "https://", "file://")):
            return _error("url 必须以 http(s):// 或 file:// 开头")
        page.goto(url, wait_until="domcontentloaded")
        return json.dumps(
            {"ok": True, "action": "open", "url": page.url, "title": page.title()},
            ensure_ascii=False,
        )

    if action == "click":
        if not selector:
            return _error("click 需要 selector")
        page.click(selector)
        return json.dumps({"ok": True, "action": "click", "selector": selector, "url": page.url}, ensure_ascii=False)

    if action == "type":
        if not selector:
            return _error("type 需要 selector")
        page.fill(selector, text or "")
        return json.dumps(
            {"ok": True, "action": "type", "selector": selector, "length": len(text or "")},
            ensure_ascii=False,
        )

    if action == "press":
        if not key:
            return _error("press 需要 key，例如 Enter / Tab / Escape")
        if selector:
            page.press(selector, key)
        else:
            page.keyboard.press(key)
        return json.dumps({"ok": True, "action": "press", "key": key}, ensure_ascii=False)

    if action == "wait":
        try:
            wait_ms = int(wait_ms or 0)
        except (TypeError, ValueError):
            return _error("wait_ms 必须是整数")
        if selector:
            page.wait_for_selector(selector, timeout=wait_ms or DEFAULT_TIMEOUT_MS)
        elif wait_ms > 0:
            page.wait_for_timeout(min(wait_ms, 60000))
        else:
            return _error("wait 需要 selector 或 wait_ms")
        return json.dumps({"ok": True, "action": "wait", "selector": selector, "wait_ms": wait_ms}, ensure_ascii=False)

    if action == "content":
        text_content = page.inner_text("body")
        truncated = False
        if len(text_content) > MAX_CONTENT_CHARS:
            text_content = text_content[:MAX_CONTENT_CHARS] + "\n...[已截断]"
            truncated = True
        return json.dumps(
            {
                "ok": True,
                "action": "content",
                "url": page.url,
                "title": page.title(),
                "text": text_content,
                "truncated": truncated,
            },
            ensure_ascii=False,
        )

    if action == "html":
        html = page.content()
        truncated = False
        if len(html) > MAX_CONTENT_CHARS:
            html = html[:MAX_CONTENT_CHARS] + "\n...[已截断]"
            truncated = True
        return json.dumps(
            {"ok": True, "action": "html", "url": page.url, "html": html, "truncated": truncated},
            ensure_ascii=False,
        )

    if action == "eval":
        if not script:
            return _error("eval 需要 script（JavaScript 表达式或函数体）")
        result: Any = page.evaluate(script)
        # 保证可 JSON 序列化
        try:
            json.dumps(result)
        except TypeError:
            result = str(result)
        out = json.dumps({"ok": True, "action": "eval", "result": result}, ensure_ascii=False)
        if len(out) > MAX_CONTENT_CHARS:
            return json.dumps(
                {"ok": True, "action": "eval", "result": str(result)[:MAX_CONTENT_CHARS], "truncated": True},
                ensure_ascii=False,
            )
        return out

    if action == "screenshot":
        if not screenshot_path:
            return _error("screenshot 需要 screenshot_path")
        page.screenshot(path=screenshot_path, full_page=True)
        return json.dumps(
            {"ok": True, "action": "screenshot", "path": screenshot_path, "url": page.url},
            ensure_ascii=False,
        )

    return _error(f"未处理的 action: {action}")


def browser_action(
    action: str,
    url: str = "",
    selector: str = "",
    text: str = "",
    script: str = "",
    key: str = "",
    wait_ms: int = 0,
    headless: bool = True,
    screenshot_path: str = "",
) -> str:
    """
    action:
      open       - 打开/跳转 url
      click      - 点击 selector
      type       - 在 selector 中填入 text（清空后输入）
      press      - 对 selector 或页面按键（key，如 Enter）
      wait       - 等待 selector 出现，或纯等待 wait_ms 毫秒
      content    - 获取渲染后页面纯文本
      html       - 获取渲染后 HTML（截断）
      eval       - 执行 script（JS），返回结果
      screenshot - 页面截图到 screenshot_path
      close      - 关闭浏览器会话（清空工作线程内的 PW 对象，线程常驻）
    """
    if not isinstance(action, str) or not action.strip():
        return _error("action 不能为空")
    action = action.strip().lower()
    allowed = {"open", "click", "type", "press", "wait", "content", "html", "eval", "screenshot", "close"}
    if action not in allowed:
        return _error(f"不支持的 action: {action}")

    if not isinstance(headless, bool):
        return _error("headless 必须是布尔值")

    # close：把关闭操作投递给工作线程，清空其内部 PW 状态（线程本身常驻，供下次复用）。
    if action == "close":
        try:
            _run_on_pw_thread(lambda pw_state: _pw_close_all(pw_state))
        except Exception as e:
            debug(f"browser_action close 失败: {e}", "error")
        return json.dumps({"ok": True, "action": "close"}, ensure_ascii=False)

    # 其余 action：先在工作线程内确保 page 就绪（headless 仅首次启动生效）。
    try:
        _run_on_pw_thread(_pw_ensure_page, headless=headless)
    except ImportError as e:
        return _error(str(e))
    except Exception as e:
        # 启动失败：关闭脏状态，避免后续复用半初始化的对象。
        try:
            _run_on_pw_thread(lambda pw_state: _pw_close_all(pw_state))
        except Exception:
            pass
        return _error(f"启动浏览器失败: {e}。若未安装浏览器内核，请执行: playwright install chromium")

    # 第二阶段：在工作线程内执行具体 action，拿到 JSON 结果字符串返回。
    try:
        return _run_on_pw_thread(
            _pw_dispatch,
            action,
            url,
            selector,
            text,
            script,
            key,
            wait_ms,
            screenshot_path,
        )
    except Exception as e:
        return _error(f"{action} 失败: {e}")