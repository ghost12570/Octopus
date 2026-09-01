"""终端 UI 状态机与 Agent 协议消息渲染。"""

from dataclasses import dataclass, field
from enum import Enum, auto
import json
from pathlib import Path
import html
import sys
import asyncio
import time
import unicodedata
from typing import Callable

# 安全地转义 HTML
def html_escape(text: str) -> str:
    return html.escape(str(text))

from prompt_toolkit.application import Application
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout
from prompt_toolkit.layout.containers import HSplit, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.styles import Style as PromptStyle
from rich.console import Console, Group
from rich.live import Live
from rich.box import HORIZONTALS
from rich.panel import Panel
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from UACom import AG_UI_protocol as aup
from Common.image_message import (
    current_model_supports_vision,
    extract_image_paths,
    resolve_existing_image,
)
from Common.permission_mode import (
    MODE_DESCRIPTIONS,
    MODE_LABELS,
    PERMISSION_MODES,
    load_permission_mode,
    save_permission_mode,
)
from Common.paths import get_user_cwd
from Common.debug_log import debug
from SessionManage.SessionStorage import list_session_metas

try:
    import msvcrt
except ImportError:  # pragma: no cover - non-Windows
    msvcrt = None

try:
    import select
except ImportError:  # pragma: no cover
    select = None


class UIState(Enum):
    WAIT_INPUT = auto()
    WAIT_AGENT_RESPONSE = auto()
    EXITED = auto()


class UIEvent(Enum):
    USER_SEND_REQUEST = auto()
    USER_EXIT = auto()
    AGENT_RESPONSE_FINISHED = auto()
    AGENT_RESPONSE_TIMEOUT = auto()


@dataclass
class UIContext:
    conn: object
    session: object
    dispatcher: object
    console: Console
    state: UIState = UIState.WAIT_INPUT
    active_run_id: str | None = None
    active_agent_id: str = ""
    session_title: str = "（无会话）"
    request_started_at: float | None = None
    status_text: str = "Thinking"
    cancel_requested: bool = False
    stream_buffers: dict[str, list[str]] = field(default_factory=dict)
    stream_roles: dict[str, str] = field(default_factory=dict)
    tool_names: dict[str, str] = field(default_factory=dict)
    live_output_lines: list[str] = field(default_factory=list)
    live_output_limit: int = 12
    # 当前会话累计上下文 token 及上限，由 RunFinished 上报，供底部状态栏显示。
    context_tokens: int = 0
    context_limit_tokens: int = 0
    # 当前选中的系统提示词文件名（role），由 Agent 上报，供底部状态栏显示。
    current_role: str = "system_prompt.md"
    # Ctrl+V 粘贴截图后暂存，发送时并入 UserMessage.images
    pending_images: list[str] = field(default_factory=list)
    # 活跃定时器映射字典，用于本地维持秒级高精度倒计时：{timer_id: {"started_at": timestamp, "delay": delay, "prompt": prompt}}
    active_timers: dict[str, dict] = field(default_factory=dict)
    # 粘贴图片的原始 KeyBindings
    clipboard_bindings: object = None


def _normalize_newlines(text: str | None) -> str:
    if not text:
        return ""
    return str(text).replace(chr(92) + "n", chr(10))


def _short_id(value: str | None, length: int = 8) -> str:
    if not value:
        return ""
    return value if len(value) <= length else value[:length]


def _format_context_label(used: int, limit: int = 0) -> str:
    """把上下文 token 数格式化为 K 显示（1K = 1024 token）。

    used 为已用 token，limit 为模型上下文上限（0 表示未知/无上限）。
    返回 "已用K/上限K" 或 "已用K"，保留 1 位小数；小于 1K 时按原始整数显示更直观。
    供输入态 toolbar 与运行态 status_line 共用，保证两处显示一致。
    """
    def _to_k(tokens: int) -> str:
        # 小于 1K 直接显示原值，避免 "0.5K" 这种没必要的零碎。
        if tokens < 1024:
            return str(tokens)
        # 保留 1 位小数，去掉无意义的尾随 .0。
        value = tokens / 1024.0
        return f"{value:.1f}".rstrip("0").rstrip(".") + "K"

    used_text = _to_k(used)
    if limit:
        return f"{used_text}/{_to_k(limit)}"
    return used_text


def _format_elapsed(seconds: float) -> str:
    """把秒数格式化为耗时文本，与 RunFinished 的耗时显示风格一致。

    <60 秒显示 "X.X 秒"；≥60 秒显示 "X 分 Y.Y 秒"。负数兜底为 0。
    供 spinner 实时计时与 Done 行耗时共用。
    """
    seconds = max(0.0, seconds)
    if seconds < 60:
        return f"{seconds:.1f} 秒"
    minutes, remain = divmod(seconds, 60)
    return f"{int(minutes)} 分 {remain:.1f} 秒"


def _shorten_path(path_str: str, max_width: int = 40) -> str:
    """按显示宽度缩短路径，超长时保留尾部（含文件名），前缀用 … 省略。

    工作目录路径常很长（Windows 绝对路径），状态栏横向空间有限，故保留
    尾部——文件名与最深层级对定位更有意义。按显示宽度（CJK 算 2 列）计算，
    与 _display_width 的口径一致。max_width 至少保留 8 列，避免极端窄屏下
    只剩省略号。
    """
    text = str(path_str or "").strip()
    max_width = max(8, int(max_width))
    width = _display_width(text)
    if width <= max_width:
        return text
    # 省略号 … 的 east_asian_width 为 "A"，与 _display_width 口径一致算 2 列，
    # 故预留 2 列给前缀，剩余预算从尾部逐字回退累积，保证总宽不超过 max_width。
    ellipsis_width = 2
    budget = max_width - ellipsis_width
    kept = ""
    kept_width = 0
    for char in reversed(text):
        cw = 2 if unicodedata.east_asian_width(char) in ("W", "F", "A") else 1
        if kept_width + cw > budget:
            break
        kept = char + kept
        kept_width += cw
    return "…" + kept


_ORANGE = "#FF8A3D"
_CYAN = "#56B6C2"
_GREEN = "#6A9955"
_RED = "#F44747"
_GRAY = "#979494"


def _load_ui_config() -> dict:
    """读取 config.json 的 ui 节点，返回 UI 相关可调配置。

    config.json 为本地小文件，运行期可被用户改动（如行数阈值），
    故每次调用现读不缓存，与项目内其他 config 读取风格一致。
    解析失败时返回空 dict，调用方各自走默认值。
    """
    try:
        config = json.loads(
            (Path("config") / "config.json").read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError, TypeError):
        return {}
    ui = config.get("ui") if isinstance(config, dict) else None
    return ui if isinstance(ui, dict) else {}


def _display_width(text: str) -> int:
    """计算字符串在终端的显示宽度（列数）。

    prompt_toolkit 的 FormattedTextControl 不按显示宽度对齐，需手动填充。
    用标准库 unicodedata.east_asian_width：全角(W/F)与中日韩宽(A)算 2 列，
    其余算 1 列。控制字符不计宽。CJK 混排对齐够用，无需引入 wcwidth 依赖。
    """
    width = 0
    for char in str(text or ""):
        # 控制字符不计入显示宽度。
        if unicodedata.category(char).startswith("C"):
            continue
        if unicodedata.east_asian_width(char) in ("W", "F", "A"):
            width += 2
        else:
            width += 1
    return width


def _pad_to_width(text: str, width: int, *, align: str = "left") -> str:
    """按显示宽度补齐到指定列宽，返回补空格后的字符串。

    align="left" 左对齐右侧补空格（标题列用）；"right" 右对齐左侧补空格（序号列用）。
    按显示宽度而非 len() 补齐，保证 CJK 与 ASCII 混排时列对齐。
    """
    text = str(text or "")
    pad = max(0, width - _display_width(text))
    if align == "right":
        return " " * pad + text
    return text + " " * pad



class UIStateMachine:
    _TRANSITIONS = {
        (UIState.WAIT_INPUT, UIEvent.USER_EXIT): UIState.EXITED,
        (UIState.WAIT_INPUT, UIEvent.USER_SEND_REQUEST):
            UIState.WAIT_AGENT_RESPONSE,
        (UIState.WAIT_AGENT_RESPONSE, UIEvent.AGENT_RESPONSE_FINISHED):
            UIState.WAIT_INPUT,
        # AGENT_RESPONSE_TIMEOUT 保留枚举值(编号稳定)，但已不再使用：UI 不再
        # 因固定超时单方面判负，超时路径被 Esc/Ctrl+C 主动取消取代。
        (UIState.WAIT_AGENT_RESPONSE, UIEvent.USER_EXIT): UIState.EXITED,
    }

    def __init__(
        self,
        ctx: UIContext,
        slash_commands: dict[str, str],
        on_user_message: Callable[[str], None] | None = None,
    ):
        self.ctx = ctx
        self.slash_commands = slash_commands
        self._on_user_message = on_user_message or (lambda text: None)
        # 事件循环引用：在 run_async 真正运行起来后赋值，
        # 供后台 reader 线程通过 run_coroutine_threadsafe 跨线程投递协程。
        self._loop = None

        # 核心物理修复：向 dispatcher 注册专用的定时唤醒与状态通知处理事件
        if hasattr(self.ctx.dispatcher, "on_timer_wakeup"):
            self.ctx.dispatcher.on_timer_wakeup = self._on_timer_wakeup_received
        if hasattr(self.ctx.dispatcher, "on_timer_registered"):
            self.ctx.dispatcher.on_timer_registered = self._on_timer_registered_received
        if hasattr(self.ctx.dispatcher, "on_timer_cancelled"):
            self.ctx.dispatcher.on_timer_cancelled = self._on_timer_cancelled_received

    def _on_timer_registered_received(self, msg) -> None:
        """Agent 注册了新的定时器。UI 本地进行同步挂载以驱动高精度秒级倒计时"""
        timer_id = getattr(msg, "timer_id", "")
        delay = getattr(msg, "delay_seconds", 0.0)
        prompt = getattr(msg, "prompt", "")

        # 🚀 终极救砖大招：彻底摒弃跨进程 Agent 的 started_at 绝对时间戳！
        # 直接使用 UI 本地进程在收到包的第 0 毫秒获取的 time.time() 作为零点。
        # 确保 elapsed = now - started_at 完全局限在 UI 同一个进程内计算，时钟差永远为零，时序乱跳顽疾彻底根除！
        self.ctx.active_timers[timer_id] = {
            "started_at": time.time(),
            "delay": delay,
            "prompt": prompt
        }
        debug(f"UI 成功挂载本地倒计时: id={timer_id}, delay={delay}s, prompt={prompt}")

    def _on_timer_cancelled_received(self, msg) -> None:
        """定时器中途被取消。UI 本地注销该倒计时"""
        timer_id = getattr(msg, "timer_id", "")
        self.ctx.active_timers.pop(timer_id, None)
        debug(f"UI 已注销本地倒计时: id={timer_id}")

    def _on_timer_wakeup_received(self, msg) -> None:
        """定时器到期收到唤醒信号的处理。直接在 UI 主 Loop 线程异步抛出任务唤醒，杜绝抢包。"""
        prompt_text = getattr(msg, "prompt", "")
        timer_id = getattr(msg, "timer_id", "")
        # 到期自动销毁本地活跃定时器
        self.ctx.active_timers.pop(timer_id, None)
        debug(f"UI 收到定时器唤醒回调: id={timer_id}, prompt={prompt_text}")

        async def _trigger():
            from prompt_toolkit.application.current import get_app
            if self.ctx.state == UIState.WAIT_INPUT:
                self.ctx.console.print(
                    Text(f"\n⏱️  [定时器触发] 自动唤醒会话...", style=f"bold {_ORANGE}")
                )
                # 使用 rich 的 Text.assemble 替换 prompt_toolkit 的 HTML，确保在 rich.console 中完美解析并炫酷上色
                self.ctx.console.print(
                    Text.assemble(
                        ("You > ", f"bold #c586c0"),
                        (prompt_text, "#D4D4D4")
                    )
                )
                # 模拟发送追问
                self._send_user_prompt(prompt_text)

                # 强行退出当前空闲 prompt 进程
                try:
                    get_app().exit(result="/_finished_signal_")
                except Exception:
                    pass

        # 本回调运行在后台 reader 线程（非事件循环线程），
        # 必须用 run_coroutine_threadsafe 把协程跨线程投递回主事件循环。
        loop = self._loop
        if loop is None or loop.is_closed():
            debug("事件循环尚未就绪或已关闭，忽略本次定时器唤醒", "warning")
            return
        try:
            asyncio.run_coroutine_threadsafe(_trigger(), loop)
        except Exception as e:
            debug(f"提交定时器唤醒任务失败: {e}", "warning")

    @property
    def state(self) -> UIState:
        return self.ctx.state

    @property
    def done(self) -> bool:
        return self.ctx.state == UIState.EXITED

    def _transition(self, event: UIEvent) -> None:
        next_state = self._TRANSITIONS.get((self.ctx.state, event))
        if next_state is None:
            debug(
                f"UI 无效状态转移: {self.ctx.state.name} + {event.name}",
                "warning",
            )
            return
        debug(
            f"UI transition: {self.ctx.state.name} + {event.name} "
            f"-> {next_state.name}"
        )
        self.ctx.state = next_state

    async def run_async(self) -> None:
        # 记录当前正在运行的事件循环，供后台 reader 线程跨线程投递协程。
        self._loop = asyncio.get_running_loop()
        # 🚀 在 UI 运行期间挂载专属秒级重绘协程。当在 WAIT_INPUT 状态有定时器在跑时，
        # 强制促使 prompt_toolkit 重新渲染底部的状态栏与工具栏，实现绝不卡死的走秒跃动！
        ui_timer_refresher = asyncio.create_task(self._watch_timer_ui_refresher_loop())
        try:
            while not self.done:
                if self.ctx.state is UIState.WAIT_INPUT:
                    await self._tick_wait_input_async()
                elif self.ctx.state is UIState.WAIT_AGENT_RESPONSE:
                    await self._tick_agent_response_async()
        finally:
            ui_timer_refresher.cancel()

    async def _watch_timer_ui_refresher_loop(self) -> None:
        """后台重绘协程：如果当前处于 WAIT_INPUT 空闲且有定时器在跑，每隔一秒强制进行 UI 画面无效化促使数字走秒。"""
        from prompt_toolkit.application.current import get_app
        while not self.done:
            try:
                # 只有在空闲态（WAIT_INPUT）并且确实存在挂载的活动定时器时，才执行走秒重绘，不浪费 CPU 资源
                if self.ctx.state == UIState.WAIT_INPUT and hasattr(self.ctx, "active_timers") and self.ctx.active_timers:
                    try:
                        get_app().invalidate()
                    except Exception:
                        pass
                await asyncio.sleep(1.0)
            except asyncio.CancelledError:
                break
            except Exception as e:
                debug(f"定时重绘协程异常: {e}", "warning")
                await asyncio.sleep(1.0)

    async def _tick_wait_input_async(self) -> None:
        try:
            text = (await self.ctx.session.prompt_async(
                HTML('<b><style fg="#c586c0">You &gt;</style></b> '),
                placeholder=HTML(
                    '<style fg="#6f6f6f">输入问题，或 Alt+V / F9 粘贴截图</style>'
                ),
                key_bindings=self.ctx.clipboard_bindings,
            )).strip()
            # 核心物理修复：当正常 WAIT_INPUT 阶段用户按 Enter 提交后，
            # 由于 user_text 可能不满足结束哨兵，在 prompt_toolkit 的物理控制中
            # 已经产生了一轮 You > 渲染。但在发送 U2A_USER_MESSAGE 切换到 WAIT_AGENT_RESPONSE 时，
            # 为了防止在接力的“运行中” prompt_async 内因为初始化调用多吐出一个 You > 导致两行并存，
            # 在这里，如果有正常文本需要发送，我们将它作为首要触发点，但不再在 wait_input 重叠印刷。
            # 为了防范在 _wait_agent_until_finished_async 的 while 循环开启瞬间产生首轮 get_prompt_html 残留，
            # 我们在状态机中把 _agent_finished 先置为 True，等到进入 _wait_agent_until_finished_async 时再重置为 False。
            if text == "/_finished_signal_":
                return
            pending = list(self.ctx.pending_images)
            if not text and not pending:
                return
            if text.startswith("/"):
                # 斜杠命令优先；剪贴板图片继续保留到下次普通发送。
                await self._handle_slash_command(text)
                return
            cleaned, images = extract_image_paths(text)
            cleaned = self._strip_clipboard_markers(cleaned)
            for path in pending:
                if path not in images:
                    images.append(path)
            self.ctx.pending_images.clear()
            self._send_user_prompt(cleaned, images)
        except (EOFError, KeyboardInterrupt):
            self.ctx.pending_images.clear()
            self.ctx.dispatcher.send(aup.ExitRequest())
            self._transition(UIEvent.USER_EXIT)

    def attach_clipboard_image(self, *, notify: bool = True) -> Path | None:
        """从剪贴板保存图片并加入 pending_images，供 Alt+V / F9 快捷键调用。"""
        from Common.clipboard_image import save_clipboard_image

        saved = save_clipboard_image()
        if saved is None:
            return None
        path_text = str(saved)
        if path_text not in self.ctx.pending_images:
            self.ctx.pending_images.append(path_text)
        if notify:
            self.notify_clipboard_image(saved)
        return saved

    def notify_clipboard_image(self, saved: Path) -> None:
        self.ctx.console.print(
            Text(f"已从剪贴板附带图片: {saved.name}", style=_GREEN)
        )
        if not current_model_supports_vision():
            self.ctx.console.print(
                Text(
                    "当前模型不支持视觉，发送时图片不会发给模型",
                    style=_RED,
                )
            )

    def _strip_clipboard_markers(self, text: str) -> str:
        """去掉输入框里的 [图片:xxx] 占位标记。"""
        import re

        cleaned = re.sub(r"\[图片:[^\]]+\]", "", text or "")
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
        return cleaned.strip()

    def _send_user_prompt(self, text: str, images: list[str] | None = None) -> None:
        """发送带可选图片附件的用户消息，并打印确认。"""
        image_list = list(images or [])
        display_text = (text or "").strip()
        if not display_text and not image_list:
            return

        if image_list and not current_model_supports_vision():
            self.ctx.console.print(
                Text(
                    "当前模型不支持视觉，图片不会发给模型（仍写入会话路径引用）",
                    style=_RED,
                )
            )
        if image_list:
            names = ", ".join(Path(path).name for path in image_list)
            self.ctx.console.print(
                Text(f"已附带图片: {names}", style=_GREEN)
            )

        self._on_user_message(display_text or f"[image: {Path(image_list[0]).name}]")
        self.ctx.request_started_at = time.monotonic()
        self.ctx.cancel_requested = False
        self.ctx.dispatcher.send(
            aup.UserMessage(message=display_text, images=image_list),
            agent_id=self.ctx.active_agent_id or None,
        )
        self._transition(UIEvent.USER_SEND_REQUEST)

    def _parse_image_command(self, args: str) -> tuple[str | None, str]:
        """解析 `/image` 参数，返回 (绝对路径, 说明文本)。"""
        raw = (args or "").strip()
        if not raw:
            return None, ""

        path_candidate = ""
        caption = ""
        if raw[0] in {"\"", "'"}:
            quote = raw[0]
            end = raw.find(quote, 1)
            if end > 0:
                path_candidate = raw[1:end]
                caption = raw[end + 1 :].strip()
            else:
                path_candidate = raw[1:].strip()
        else:
            # 先尝试整段里自动识别路径；再退回首段路径。
            cleaned, found = extract_image_paths(raw)
            if found:
                return found[0], cleaned
            parts = raw.split(maxsplit=1)
            path_candidate = parts[0]
            caption = parts[1] if len(parts) > 1 else ""

        resolved = resolve_existing_image(path_candidate)
        if resolved is None:
            return None, caption
        return str(resolved), caption

    async def _tick_agent_response_async(self) -> None:
        try:
            # 不再用固定超时等待：长任务（多轮工具调用）可能远超 10 分钟，
            # 固定超时会让 UI 单方面判负而 agent 仍在后台狂奔，状态分裂。
            # 改为一直等到 agent 发回 End/出错，或管道断开，或用户 Esc/Ctrl+C。
            finished = await self._wait_agent_until_finished_async()

            # 在任务结束回到 WAIT_INPUT 前，使用 ANSI 光标退格序列彻底、无痕地抹去
            # 上一次 prompt_async 被 exit 强制提交时残留并在终端刻下的那行空 You >。
            # 保证有且只有新一轮输入框在屏幕上单独呈现，坚决杜绝双行 You > 重叠！
            try:
                import sys
                sys.stdout.write("\033[A\033[K")
                sys.stdout.flush()
            except Exception:
                pass

            if finished:
                self._transition(UIEvent.AGENT_RESPONSE_FINISHED)
            else:
                # 仅在用户主动取消(Esc/Ctrl+C)或连接断开时走到这里。
                self._transition(UIEvent.AGENT_RESPONSE_FINISHED)
        except KeyboardInterrupt:
            self._request_exit()

    def _request_exit(self) -> None:
        """Ctrl+C：直接退出软件。"""
        self.ctx.console.print(Text("正在退出…", style=f"italic {_ORANGE}"))
        self.ctx.dispatcher.send(aup.ExitRequest())
        self._transition(UIEvent.USER_EXIT)

    def _request_cancel_task(self) -> bool:
        """Esc：取消当前任务但保留会话。返回是否应继续等待结束。"""
        if not self.ctx.active_run_id:
            return False
        if self.ctx.cancel_requested:
            return True
        self.ctx.cancel_requested = True
        self.ctx.status_text = "Cancelling"
        self.ctx.dispatcher.send(
            aup.CancelLoop(run_id=self.ctx.active_run_id),
            agent_id=self.ctx.active_agent_id or None,
        )
        self.ctx.console.print(
            Text("已取消当前任务（Esc）", style=f"italic {_ORANGE}")
        )
        debug(f"UI Esc 取消 Run: {self.ctx.active_run_id}", "warning")
        return True

    @staticmethod
    def _poll_control_key() -> str | None:
        """非阻塞读取热键：Esc=cancel，Ctrl+C 通常走 KeyboardInterrupt。"""
        if msvcrt is not None:
            while msvcrt.kbhit():
                key = msvcrt.getch()
                if key in (b"\x00", b"\xe0"):
                    # 功能键前缀，丢弃第二字节
                    if msvcrt.kbhit():
                        msvcrt.getch()
                    continue
                if key == b"\x1b":
                    return "cancel"
                if key == b"\x03":
                    return "exit"
            return None

        if select is None or not sys.stdin.isatty():
            return None
        try:
            ready, _, _ = select.select([sys.stdin], [], [], 0)
        except (OSError, ValueError):
            return None
        if not ready:
            return None
        try:
            key = sys.stdin.read(1)
        except OSError:
            return None
        if key == "\x1b":
            return "cancel"
        if key == "\x03":
            return "exit"
        return None

    def _status_model_label(self) -> str:
        """读取当前选中的模型名（与 Display._current_model_label 逻辑一致）。"""
        try:
            config = json.loads(
                (Path("config") / "config.json").read_text(encoding="utf-8")
            )
        except (OSError, json.JSONDecodeError, TypeError):
            return "未设置"
        if not isinstance(config, dict):
            return "未设置"
        selected = str(config.get("model_select") or "").strip()
        return selected or "未设置"

    def _format_timer_status_label(self) -> tuple[str, str]:
        """寻找当前最临近到期的定时器，返回格式化后的倒计时文本和颜色标记。

        例如最近的倒计时还有 4分12秒，返回 ("⏱️ 04:12", "#FF8A3D")
        如果当前无定时器，返回 ("", "")
        """
        if not hasattr(self.ctx, "active_timers") or not self.ctx.active_timers:
            return "", ""
        now = time.time()
        nearest_remaining = float("inf")
        expired_ids = []
        for timer_id, timer_info in list(self.ctx.active_timers.items()):
            started_at = timer_info["started_at"]
            delay = timer_info["delay"]
            elapsed = now - started_at
            remaining = delay - elapsed
            if remaining <= 0:
                expired_ids.append(timer_id)
                continue
            if remaining < nearest_remaining:
                nearest_remaining = remaining

        # 垃圾回收
        for tid in expired_ids:
            self.ctx.active_timers.pop(tid, None)

        if nearest_remaining == float("inf") or nearest_remaining <= 0:
            # 清理已经失效的
            return "", ""

        # 向上取整使秒数表现为正常下跳，且为正整数
        sec_count = max(0, int(nearest_remaining))
        if sec_count <= 0:
            return "", ""

        # 🚀 物理防御：舍弃 divmod，直接用原生 // 60 和 % 60 进行秒数折算。
        # 绝无产生 00:79 异常格式的可能（ seconds 物理受限在 0~59 闭环）！
        minutes = sec_count // 60
        seconds = sec_count % 60
        # 🚀 极致精简：直接去除 Timer 英文前缀，仅输出纯净无瑕的 MM:SS 走秒文本，纯 ASCII 位宽 100% 精确对齐！
        time_str = f"{minutes:02d}:{seconds:02d}"

        # 倒计时颜色：小于30秒警告红闪烁，其余橙色
        color = _RED if sec_count < 30 else _ORANGE
        return time_str, color

    def _render_status_line(self) -> Text:
        """生成固定贴底的状态行：模型 · 会话 · 模式 · 上下文 · 角色 · 工作目录 · [定时]（运行时 Live 也会渲染它）。"""
        model = self._status_model_label()
        title = str(getattr(self.ctx, "session_title", None) or "（无会话）")
        mode = load_permission_mode()
        mode_label = MODE_LABELS.get(mode, mode)
        # 模式上色：manual=红 / auto=橙 / super=绿 / ask=青。
        if mode == "manual":
            mode_color = _RED
        elif mode == "super":
            mode_color = _GREEN
        elif mode == "ask":
            mode_color = _CYAN
        else:
            mode_color = _ORANGE
        # 上下文长度：与输入态 toolbar 一致，无上限时只显示已用量，按 K 显示。
        context_tokens = int(getattr(self.ctx, "context_tokens", 0) or 0)
        context_limit = int(getattr(self.ctx, "context_limit_tokens", 0) or 0)
        context_label = _format_context_label(context_tokens, context_limit)
        # 当前 role：与输入态 toolbar 一致，显示系统提示词文件名。
        role = str(getattr(self.ctx, "current_role", "") or "system_prompt.md")
        # 工作目录：与会话注入 <system-reminder> 的路径同源（get_user_cwd），
        # 让用户在状态栏直接看到 LLM 感知的工作目录。长路径尾部保留缩短。
        cwd_label = _shorten_path(str(get_user_cwd()))

        # 🚀 实时生成定时器倒计时
        timer_text, timer_color = self._format_timer_status_label()

        # 第一行所有的状态属性（绝对干净隔离，不含换行和工作目录）
        status_parts = [
            ("模型 ", "#6f6f6f"),
            (model, _CYAN),
            ("  ·  会话 ", "#6f6f6f"),
            (title, _ORANGE),
            ("  ·  模式 ", "#6f6f6f"),
            (mode_label, mode_color),
            ("  ·  上下文 ", "#6f6f6f"),
            (context_label, "#DCDCAA"),
            ("  ·  角色 ", "#6f6f6f"),
            (role, "#C586C0"),
        ]
        # 🚀 定时器挂载在第一行的最右侧
        if timer_text:
            status_parts.extend([
                ("  ·  定时器 ", "#6f6f6f"),
                (timer_text, timer_color),
            ])

        # 🚀 第二行（工作目录）独立建组，完全从物理上与第一行切片隔离！
        cwd_parts = [
            ("\n工作目录 ", "#6f6f6f"),
            (cwd_label, "#56B6C2"),
        ]

        # 🚀 组装两行并使用终端最大列宽强制双重对齐冲刷，一击必杀清除任何历史脏残留
        try:
            line1_text = Text.assemble(*status_parts)
            line2_text = Text.assemble(*cwd_parts)

            cols = self.ctx.console.width
            line1_width = _display_width(line1_text.plain)
            line2_width = _display_width(line2_text.plain.strip()) # 去掉首部换行

            # 计算两行补齐列宽各自所需的空格数
            pad1 = max(0, cols - line1_width - 1)
            pad2 = max(0, cols - line2_width - 1)

            # 物理冲刷，绝对干净对齐！
            return Text.assemble(
                line1_text,
                Text(" " * pad1),
                line2_text,
                Text(" " * pad2)
            )
        except Exception as e:
            debug(f"状态栏双行对齐重组异常: {e}", "warning")

        # 兜底直接返回
        return Text.assemble(*(status_parts + cwd_parts))

    async def _wait_agent_until_finished_async(self) -> bool:
        self.ctx.pending_question_request = None
        self._agent_finished = False

        # 创建 Spinner
        spinner = Spinner(
            "dots",
            text=Text(f"  {self.ctx.status_text}", style=_GRAY),
            style=_ORANGE,
            speed=0.65,
        )

        cols = self.ctx.console.width or 80
        rule = Text("\n" + "─" * cols, style="#4B5563")

        def make_live_view():
            status_text = self.ctx.status_text
            if self.ctx.request_started_at is not None:
                elapsed = time.monotonic() - self.ctx.request_started_at
                status_text = f"{status_text} · {_format_elapsed(elapsed)}"
            spinner.update(
                text=Text(f"  {status_text}", style=_GRAY)
            )
            status_line = self._render_status_line()
            # 状态行：空行 + 横线分隔 + 模型/会话/模式/上下文，固定贴底，运行时也常驻。
            if not self.ctx.live_output_lines:
                return Group(spinner, rule, status_line)
            preview = Text()
            for line in self.ctx.live_output_lines[-self.ctx.live_output_limit :]:
                preview.append("  |  ", style=_GRAY)
                preview.append(line[:160], style=f"dim {_GRAY}")
                preview.append("\n")
            # 滚动预览在上，Running/Thinking 状态居中，状态行固定贴底。
            return Group(preview, spinner, rule, status_line)

        with Live(
            make_live_view(),
            console=self.ctx.console,
            refresh_per_second=8,
            transient=True,
        ) as live:
            while not self._agent_finished and not self.done:
                hotkey = self._poll_control_key()
                if hotkey == "exit":
                    self._request_exit()
                    break
                if hotkey == "cancel":
                    self._request_cancel_task()
                    live.update(make_live_view())

                try:
                    msg = await asyncio.to_thread(self.ctx.dispatcher.recv_agent, timeout=0.05)
                except ConnectionError:
                    self.ctx.console.print(
                        Text("Agent 连接已断开", style=f"bold {_RED}")
                    )
                    break
                except Exception as e:
                    debug(f"recv_agent error: {e}", "warning")
                    await asyncio.sleep(0.05)
                    continue

                if msg is None:
                    await asyncio.sleep(0.05)
                    live.update(make_live_view())
                    continue

                if getattr(msg, "type", None) == "A2U_QUESTION_REQUEST":
                    live.stop()
                    try:
                        answers = await self._prompt_questions(msg.questions)
                        self.ctx.dispatcher.send(
                            aup.QuestionResponse(
                                tool_call_id=msg.tool_call_id,
                                answers=answers,
                            ),
                            agent_id=self.ctx.active_agent_id or None,
                        )
                    except Exception as e:
                        debug(f"Error answering question: {e}", "error")
                    finally:
                        self.ctx.pending_question_request = None
                        live.start()
                    continue

                if self._handle_agent_response_msg(msg):
                    self._agent_finished = True
                    break

                live.update(make_live_view())

        return self._agent_finished

    def _remember_envelope(self, msg) -> None:
        agent_id = getattr(msg, "agent_id", "")
        if agent_id:
            self.ctx.active_agent_id = agent_id

    def _print_agent_text(self, text: str) -> None:
        normalized = _normalize_newlines(text).strip()
        if not normalized:
            return
        # 标题换成可爱的机器人 emoji 🤖
        title = "🤖"
        self.ctx.console.print(
            Panel(
                Text(normalized, style="#D4D4D4"),
                title=title,
                title_align="left",
                border_style=_CYAN,
                # 只保留上下两条横线，去掉左右竖线，让 Agent 回复更轻盈。
                box=HORIZONTALS,
                padding=(0, 1),
            )
        )

    async def _prompt_questions(self, questions: list[dict]) -> list[dict]:
        answers = []
        for number, question in enumerate(questions or [], start=1):
            header = str(question.get("header") or f"问题 {number}")
            question_text = str(question.get("question") or "").strip()
            options = [
                option
                for option in question.get("options", [])
                if isinstance(option, dict) and str(option.get("label") or "").strip()
            ]
            multi = bool(question.get("multiSelect", False))

            # 无选项：退化为自由输入，不渲染选项表。
            if not options:
                raw = (await self.ctx.session.prompt_async(
                    HTML(f'<b><style fg="{_CYAN}">请输入你的回答 &gt; </style></b>')
                )).strip()
                answers.append(
                    {
                        "question": question_text,
                        "header": header,
                        "answer": raw or "(空)",
                    }
                )
                continue

            # 单选 + 有选项：用上下键选择器（含「其他（手动输入）」）。
            if not multi:
                selected = await self._arrow_select_question(
                    header=header,
                    question_text=question_text,
                    options=options,
                )
                answers.append(
                    {
                        "question": question_text,
                        "header": header,
                        "answer": "" if selected is None else selected,
                    }
                )
                continue

            # 多选：保留数字输入（上下键多选交互复杂，沿用原逻辑）。
            table = Table(
                title=f"{header} · {question_text}",
                title_style=f"bold {_CYAN}",
                border_style="#4B5563",
                show_header=False,
                box=None,
                padding=(0, 1),
            )
            table.add_column(style=_ORANGE, width=4)
            table.add_column(style="#D4D4D4")
            for index, option in enumerate(options, start=1):
                label = str(option.get("label") or "")
                description = str(option.get("description") or "")
                text = label if not description else f"{label} — {description}"
                table.add_row(str(index), text)
            if options:
                table.add_row("0", "其他（手动输入）")
            self.ctx.console.print(table)

            while True:
                hint = "选择（可多选，如 1,3）&gt; " if multi else "选择 &gt; "
                raw = (await self.ctx.session.prompt_async(
                    HTML(f'<b><style fg="{_CYAN}">{hint}</style></b>')
                )).strip()
                if not options:
                    answer = raw
                    break
                if raw == "0":
                    answer = (await self.ctx.session.prompt_async(
                        HTML(f'<b><style fg="{_CYAN}">自定义回答 &gt; </style></b>')
                    )).strip()
                    break
                parts = [part for part in raw.replace(",", " ").split() if part]
                try:
                    indices = [int(part) for part in parts]
                except ValueError:
                    self.ctx.console.print(Text("请输入有效序号", style=_RED))
                    continue
                if (
                    not indices
                    or any(index < 1 or index > len(options) for index in indices)
                    or (not multi and len(indices) != 1)
                ):
                    self.ctx.console.print(Text("选择超出范围，请重试", style=_RED))
                    continue
                labels = [str(options[index - 1]["label"]) for index in indices]
                answer = " | ".join(labels)
                break
            answers.append(
                {
                    "question": question_text,
                    "header": header,
                    "answer": answer,
                }
            )
        return answers

    def _handle_agent_response_msg(self, msg) -> bool:
        self._remember_envelope(msg)
        msg_type = getattr(msg, "type", None)
        debug(
            f"UI 收到协议消息: type={msg_type}, "
            f"agent_id={getattr(msg, 'agent_id', '')}"
        )

        if msg_type in {"A2U_DEBUG_MESSAGE", "A2U_AGENT_DEBUG_MESSAGE"}:
            return False
        if msg_type == "A2U_CONTEXT_PROGRESS":
            # 运行中上下文进度：更新 ctx，状态栏每帧重渲染会自动刷新显示。
            # return False 不结束等待态，任务继续跑。
            self.ctx.context_tokens = int(getattr(msg, "context_tokens", 0) or 0)
            self.ctx.context_limit_tokens = int(
                getattr(msg, "context_limit_tokens", 0) or 0
            )
            return False
        if msg_type == "A2U_RUN_STARTED":
            self.ctx.active_run_id = msg.run_id
            self.ctx.status_text = "Thinking"
            self.ctx.cancel_requested = False
            self.ctx.live_output_lines = []
            # 不再打印 "Run <id>" 分隔线：active_run_id 仍保留供 Esc 取消任务定位。
            return False
        if msg_type == "A2U_RUN_FINISHED":
            metadata = getattr(msg, "metadata", {}) or {}
            cancelled = bool(metadata.get("cancelled"))
            rounds = metadata.get("rounds")
            label = "任务已取消" if cancelled else "任务处理完成"
            if rounds is not None:
                label += f" · {rounds} 轮"
            total_tokens = int(metadata.get("total_tokens") or 0)
            input_tokens = int(metadata.get("input_tokens") or 0)
            output_tokens = int(metadata.get("output_tokens") or 0)
            label += (
                f" · Token {total_tokens:,}"
                f"（输入 {input_tokens:,} / 输出 {output_tokens:,}）"
            )
            context_tokens = int(metadata.get("context_tokens") or 0)
            context_limit = int(metadata.get("context_limit_tokens") or 0)
            # 缓存到 ctx，供底部状态栏持续显示当前上下文长度。
            self.ctx.context_tokens = context_tokens
            self.ctx.context_limit_tokens = context_limit
            # 缓存当前 role，供底部状态栏显示。
            role = str(metadata.get("role") or "").strip()
            if role:
                self.ctx.current_role = role
            label += f" · 上下文 {_format_context_label(context_tokens, context_limit)}"
            if self.ctx.request_started_at is not None:
                elapsed = time.monotonic() - self.ctx.request_started_at
                label += f" · 耗时 {_format_elapsed(elapsed)}"
            self.ctx.console.print(
                Text(
                    f"Done · {label}",
                    style=f"{_ORANGE if cancelled else _GREEN}",
                )
            )
            self.ctx.active_run_id = None
            self.ctx.request_started_at = None
            self.ctx.cancel_requested = False
            self.ctx.status_text = "Finalizing"
            return False
        if msg_type == "A2U_RUN_ERROR":
            self.ctx.console.print(
                Panel(
                    Text(_normalize_newlines(msg.message), style=_RED),
                    title="Agent error",
                    border_style=_RED,
                )
            )
            self.ctx.active_run_id = None
            return False
        if msg_type == "A2U_AGENT_SESSION_STATUS":
            self.ctx.status_text = msg.session_message or msg.session_status
            session_name = getattr(msg, "session_name", None)
            if session_name:
                self.ctx.session_title = str(session_name)
            if getattr(msg, "session_id", None):
                self.ctx.active_agent_id = str(msg.session_id)
            if msg.session_status == "Start":
                self.ctx.console.print(
                    Text(
                        f"Session · {msg.session_name}",
                        style=f"bold {_CYAN}",
                    )
                )
            if msg.session_status == "End":
                return True
            return False
        if msg_type == "A2U_SESSION_HISTORY_REPLAY":
            # 切换会话后 Agent 回放的历史摘要：在会话 Start 状态后、实时消息前渲染。
            # 返回 False 不结束等待态，后续 Start/实时消息正常处理。
            self._print_history_replay(msg)
            return False
        if msg_type == "A2U_TEXT_MESSAGE_CONTENT_SHORT":
            self._print_agent_text(msg.message)
            return False
        if msg_type == "A2U_TEXT_MESSAGE_START":
            self.ctx.stream_buffers[msg.message_id] = []
            self.ctx.stream_roles[msg.message_id] = msg.role
            return False
        if msg_type == "A2U_TEXT_MESSAGE_CONTENT":
            self.ctx.stream_buffers.setdefault(msg.message_id, []).append(
                _normalize_newlines(msg.delta)
            )
            return False
        if msg_type == "A2U_TEXT_MESSAGE_END":
            content = "".join(
                self.ctx.stream_buffers.pop(msg.message_id, [])
            )
            self.ctx.stream_roles.pop(msg.message_id, None)
            self._print_agent_text(content)
            return False
        if msg_type == "A2U_TOOL_CALL_START":
            self.ctx.tool_names[msg.tool_call_id] = msg.tool_call_name
            self.ctx.status_text = f"Running {msg.tool_call_name}"
            self.ctx.live_output_lines = []
            self.ctx.console.print(
                Text.assemble(
                    ("  +- ", _GRAY),
                    (msg.tool_call_name, f"bold {_ORANGE}"),
                )
            )
            return False
        if msg_type == "A2U_TOOL_CALL_ARGS":
            arguments = _normalize_newlines(msg.delta).strip()
            if arguments:
                tool_name = self.ctx.tool_names.get(msg.tool_call_id, "tool")
                arguments = self._format_tool_args(tool_name, arguments)
            if arguments:
                self.ctx.console.print(
                    Text(f"  |  {arguments}", style=f"dim {_GRAY}")
                )
            return False
        if msg_type == "A2U_TOOL_CALL_PROGRESS":
            stream = getattr(msg, "stream", "stdout") or "stdout"
            delta = _normalize_newlines(getattr(msg, "delta", "")).strip()
            if not delta:
                return False
            if stream == "status":
                tool_name = self.ctx.tool_names.get(msg.tool_call_id, "tool")
                self.ctx.status_text = f"Running {tool_name} · {delta}"
                return False
            prefix = "err" if stream == "stderr" else "out"
            self.ctx.live_output_lines.append(f"[{prefix}] {delta}")
            limit = max(1, self.ctx.live_output_limit)
            # 只保留窗口内可见的最后若干行，避免长日志撑爆 Live 区域。
            self.ctx.live_output_lines = self.ctx.live_output_lines[-limit:]
            tool_name = self.ctx.tool_names.get(msg.tool_call_id, "tool")
            self.ctx.status_text = f"Running {tool_name}"
            return False
        if msg_type == "A2U_TOOL_CALL_END":
            self.ctx.live_output_lines = []
            return False
        if msg_type == "A2U_TOOL_CALL_RESULT":
            tool_name = self.ctx.tool_names.pop(
                msg.tool_call_id,
                "tool",
            )
            self.ctx.live_output_lines = []
            result_text = self._format_tool_result(tool_name, msg.content)
            self.ctx.console.print(
                Panel(
                    Text(result_text, style="#B8B8B8"),
                    title=f"{tool_name} result",
                    title_align="left",
                    border_style="#4B5563",
                    padding=(0, 1),
                )
            )
            self.ctx.status_text = "Thinking"
            return False
        if msg_type == "A2U_SESSION_LIST_RESPONSE":
            self._print_session_list(msg)
            return True
        if msg_type == "A2U_MODEL_LIST_RESPONSE":
            models = "\n".join(f"• {model}" for model in msg.models)
            self.ctx.console.print(Panel(models or "暂无可用模型", title="Models"))
            return True
        if msg_type == "A2U_MCP_STATUS_RESPONSE":
            servers = getattr(msg, "servers", []) or []
            if not servers:
                self.ctx.console.print(Panel("暂未连接或配置任何 MCP 服务器。\n可在 config/MCPConfig.json 中进行配置。", title="MCP Status", border_style=_CYAN))
                return True

            table = Table(title="MCP Servers Status", border_style="#4B5563", box=HORIZONTALS)
            table.add_column("Server Name", style=f"bold {_ORANGE}")
            table.add_column("Type", style=_CYAN)
            table.add_column("Status")
            table.add_column("Error/Message", style=_RED)

            for s in servers:
                name = s.get("name", "unknown")
                stype = s.get("type", "unknown")
                status = s.get("status", "unknown")
                error = s.get("error", "") or ""

                status_colored = Text(status)
                if status == "connected":
                    status_colored.stylize(f"bold {_GREEN}")
                elif status == "disconnected":
                    status_colored.stylize(f"bold {_RED}")
                else:
                    status_colored.stylize(f"bold {_ORANGE}")

                table.add_row(name, stype, status_colored, error)

            self.ctx.console.print(table)
            return True
        if msg_type == "A2U_MCP_TOOLS_RESPONSE":
            server_name = getattr(msg, "server_name", "unknown")
            tools_text = getattr(msg, "tools_text", "") or "该服务器未提供或未连接任何工具。"
            self.ctx.console.print(
                Panel(
                    Text(tools_text, style="#D4D4D4"),
                    title=f"MCP Tools - {server_name}",
                    border_style=_CYAN,
                    padding=(0, 1)
                )
            )
            return True
        if msg_type == "A2U_RESPONSE_MESSAGE":
            success = msg.Status == "success"
            # /role 等命令在 metadata 里回传当前 role，缓存到 ctx 供底部状态栏显示。
            metadata = getattr(msg, "metadata", {}) or {}
            role = str(metadata.get("role") or "").strip()
            if role:
                self.ctx.current_role = role
            # 批量删除含当前会话时 Agent 置 session_cleared=True：清掉活动会话
            # 标记与标题，使 UI 回到无活动会话状态（底部状态栏会话显示「（无会话）」）。
            if metadata.get("session_cleared"):
                self.ctx.active_agent_id = ""
                self.ctx.session_title = "（无会话）"
            self.ctx.console.print(
                Text(
                    msg.message or ("操作成功" if success else "操作失败"),
                    style=_GREEN if success else _RED,
                )
            )
            return True
        if msg_type == "A2U_TIMER_WAKEUP":
            # 如果在运行中偶尔收到唤醒消息（比如前一个任务拖延太久没结束），仅打印提示。
            # 大多数情况下由 _watch_idle_wakeup_loop 在空闲时进行唤醒捕获。
            prompt_text = getattr(msg, "prompt", "")
            self.ctx.console.print(
                Text(f"\n⏱️  [定时器到期] 当前任务运行中，忽略该唤醒（触发内容: '{prompt_text}'）", style="dim #979494")
            )
            return False

        debug(f"UI 忽略未知协议消息: {msg_type}", "warning")
        return False

    @staticmethod
    def _decode_json_layers(content):
        value = content
        for _ in range(3):
            if not isinstance(value, str):
                break
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                break
        if isinstance(value, dict) and set(value) == {"result"}:
            return UIStateMachine._decode_json_layers(value["result"])
        return value

    @staticmethod
    def _truncate_preview(text: str, limit: int = 700, *, tail: bool = False) -> str:
        if len(text) <= limit:
            return text
        omitted = len(text) - limit
        if tail:
            return f"…（省略前部 {omitted} 字符）\n{text[-limit:]}"
        return f"{text[:limit]}\n…（其余 {omitted} 字符已隐藏）"

    @staticmethod
    def _truncate_preview_lines(text: str, max_lines: int = 50, *, tail: bool = False) -> str:
        """按行数截断预览，适合多行文件内容。

        max_lines 为保留的最大行数；超出则在保留段后/前提示省略了多少行。
        tail=False 保留头部（看文件开头），tail=True 保留尾部（看文件末尾）。
        不含换行的单行长文本退化为整段返回（按行截断无意义）。
        """
        text = str(text or "")
        lines = text.split("\n")
        if len(lines) <= max_lines:
            return text
        omitted = len(lines) - max_lines
        if tail:
            return f"…（省略前部 {omitted} 行）\n" + "\n".join(lines[-max_lines:])
        return "\n".join(lines[:max_lines]) + f"\n…（其余 {omitted} 行已隐藏）"

    @classmethod
    def _format_tool_args(cls, tool_name: str, content: str) -> str:
        value = cls._decode_json_layers(content)
        if tool_name == "todo_write" and isinstance(value, dict):
            todos = value.get("todos") or []
            return f"更新 {len(todos)} 个任务"
        if tool_name == "ask_user_question":
            return "等待用户选择…"
        if tool_name == "run_bash_command" and isinstance(value, dict):
            return cls._truncate_preview(str(value.get("command") or ""), 360)
        if isinstance(value, (dict, list)):
            text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        else:
            text = str(value)
        return cls._truncate_preview(text, 420)

    @staticmethod
    def _tool_result_max_lines() -> int:
        """从 config.json 读取工具结果按行截断上限，缺失或非法时回退默认 10 行。

        每次渲染现读：用户改完 config 后下一条工具结果即时生效，
        与项目内 permission_mode 等配置的读取风格一致。
        """
        raw = _load_ui_config().get("tool_result_max_lines", 10)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return 10
        return value if value > 0 else 10

    @classmethod
    def _format_tool_result(cls, tool_name: str, content: str) -> str:
        # 先解析 JSON 再处理换行；提前把 "\\n" 替换成真换行会破坏 JSON 字符串。
        value = cls._decode_json_layers(content)
        # 按行截断上限：所有工具结果统一用它，超出部分折叠并提示省略行数。
        max_lines = cls._tool_result_max_lines()
        if tool_name == "todo_write" and isinstance(value, dict):
            if not value.get("ok", False):
                return f"✗ {value.get('error', '任务清单更新失败')}"
            todos = value.get("todos") or []
            icons = {"completed": "✓", "in_progress": "●", "pending": "○"}
            if todos:
                return "\n".join(
                    f"{icons.get(item.get('status'), '○')} {item.get('content', '')}"
                    for item in todos
                )
            return str(value.get("text") or "任务清单已更新")
        if tool_name == "ask_user_question" and isinstance(value, dict):
            if not value.get("ok", False):
                return f"✗ {value.get('error', '未获得用户回答')}"
            answers = value.get("answers") or []
            return "\n".join(
                f"✓ {answer.get('header') or answer.get('question')}: "
                f"{answer.get('answer', '')}"
                for answer in answers
            ) or "✓ 已收到用户回答"
        if tool_name == "run_bash_command" and isinstance(value, dict):
            status = value.get("execution_status", "unknown")
            returncode = value.get("returncode")
            lines = [
                f"状态: {status} · 退出码: {returncode} · "
                f"超时: {'是' if value.get('timed_out') else '否'}"
            ]
            if value.get("log_path"):
                lines.append(f"完整日志: {value['log_path']}")
            if value.get("cancelled"):
                lines.append("已取消: 是")
            if value.get("error"):
                lines.append(f"错误: {value['error']}")
            if value.get("stdout"):
                # bash 输出看末尾（错误/结果通常在尾部），按行截断避免长日志撑爆面板。
                lines.append(
                    "stdout（末尾）:\n"
                    + cls._truncate_preview_lines(
                        str(value["stdout"]), max_lines, tail=True
                    )
                )
            if value.get("stderr"):
                lines.append(
                    "stderr（末尾）:\n"
                    + cls._truncate_preview_lines(
                        str(value["stderr"]), max_lines, tail=True
                    )
                )
            return "\n".join(lines)
        if tool_name == "read_file":
            # 文件内容按行截断（比按字符更符合阅读习惯）：默认保留前若干行，
            # 超出则提示省略行数。出错信息（"Error in read: ..."）很短，不受影响。
            return cls._truncate_preview_lines(str(value), max_lines)
        if isinstance(value, (dict, list)):
            text = json.dumps(value, ensure_ascii=False, indent=2)
        else:
            text = str(value)
        try:
            text = _normalize_newlines(text)
        except TypeError:
            text = str(text)
        return cls._truncate_preview_lines(text, max_lines)

    def _print_session_list(self, msg) -> None:
        if msg.status != "success":
            self.ctx.console.print(
                Text(msg.message or "获取会话列表失败", style=_RED)
            )
            return
        table = Table(
            title="Sessions",
            border_style="#4B5563",
            header_style=f"bold {_CYAN}",
            show_lines=False,
        )
        table.add_column("#", justify="right", style=_GRAY)
        table.add_column("Title")
        table.add_column("Session ID", style=_CYAN)
        table.add_column("Created", style=_GRAY)
        for index, session in enumerate(msg.sessions, start=1):
            table.add_row(
                str(index),
                str(session.get("title", "未命名")),
                str(session.get("session_id", "?")),
                str(session.get("created_at", "")),
            )
        if msg.sessions:
            self.ctx.console.print(table)
        else:
            self.ctx.console.print(Text("暂无会话", style=_GRAY))

    def _print_history_replay(self, msg) -> None:
        """渲染切换会话后回放的历史摘要。

        仅 user/assistant 文本，整体包在「历史」Panel 内，与实时「Agent」Panel
        视觉区分。user 用 > 前缀灰色，assistant 用普通文本 + 角色 tag。空历史
        打印一行「（无历史消息）」。
        """
        entries = getattr(msg, "entries", None) or []
        session_id = str(getattr(msg, "session_id", "") or "")
        # 切换会话时 Agent 在 metadata 里带上该会话的上下文 token 用量，
        # 缓存到 ctx 供底部状态栏立即显示（无需等到首轮 RunFinished）。
        metadata = getattr(msg, "metadata", {}) or {}
        self.ctx.context_tokens = int(metadata.get("context_tokens") or 0)
        self.ctx.context_limit_tokens = int(
            metadata.get("context_limit_tokens") or 0
        )
        # 同步当前 role，切换会话后底部状态栏立即显示正确的提示词文件。
        role = str(metadata.get("role") or "").strip()
        if role:
            self.ctx.current_role = role
        title = f"历史 · {_short_id(session_id, 12)}" if session_id else "历史"
        if not entries:
            self.ctx.console.print(
                Panel(
                    Text("（无历史消息）", style=_GRAY),
                    title=title,
                    title_align="left",
                    border_style=_GRAY,
                    padding=(0, 1),
                )
            )
            return
        lines: list[Text] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            role = str(entry.get("role") or "")
            text = str(entry.get("text") or "").strip()
            if not text:
                continue
            if role == "user":
                # 用户消息用 > 前缀 + 灰色，区别于 AI 回复。
                lines.append(Text.assemble(("> ", _GRAY), (text, _GRAY)))
            else:
                # assistant 用默认前景色 + 角色 tag，弱化强调（历史非实时）。
                lines.append(Text.assemble(("AI: ", _CYAN), (text, "#B8B8B8")))
        if not lines:
            self.ctx.console.print(
                Panel(
                    Text("（无历史消息）", style=_GRAY),
                    title=title,
                    title_align="left",
                    border_style=_GRAY,
                    padding=(0, 1),
                )
            )
            return
        body = Group(*lines)
        self.ctx.console.print(
            Panel(
                body,
                title=title,
                title_align="left",
                border_style=_GRAY,
                padding=(0, 1),
            )
        )

    def GetCurrentState(self) -> UIState:
        return self.state

    async def _handle_slash_command(self, text: str) -> None:
        command, _, args = text.partition(" ")
        args = args.strip()

        if command == "/timer":
            self._handle_timer_command(args)
            return

        if command == "/help":
            self._print_help()
            return
        if command == "/exit":
            self._request_exit()
            return
        if command == "/model":
            await self._select_model(args or None)
            return
        if command == "/image":
            path, caption = self._parse_image_command(args)
            if path is None:
                self.ctx.console.print(
                    Text(
                        "用法: /image <本地图片路径> [说明文字]",
                        style=_RED,
                    )
                )
                if args:
                    self.ctx.console.print(
                        Text(f"未找到图片文件: {args}", style=_RED)
                    )
                return
            self._send_user_prompt(caption, [path])
            return
        if command == "/skill":
            self._handle_skill(args)
            return
        if command == "/mode":
            await self._select_mode(args or None)
            return
        if command == "/role":
            await self._select_role(args or None)
            return
        if command == "/selectsession":
            await self._select_session(args or None)
            return
        if command == "/deletesession" and not args:
            # 无参 = 交互式多选删除：空格勾选多个会话，Enter 批量删除。
            # 有参时仍走下方单删/全删分支。
            await self._delete_sessions_interactive()
            return
        if command == "/undo":
            mode = (args or "run").strip().lower() or "run"
            if mode not in {"run", "step", "list", "one", "1", "ls", "show"}:
                self.ctx.console.print(
                    Text(
                        "用法: /undo 或 /undo run；/undo step；/undo list",
                        style=_RED,
                    )
                )
                return
            if mode in {"one", "1"}:
                mode = "step"
            if mode in {"ls", "show"}:
                mode = "list"
            message = aup.UndoFileChanges(mode=mode)
        elif command == "/clear" and not args:
            message = aup.ClearCurrentSession()
        elif command == "/createsession" and not args:
            message = aup.CreateNewSession()
        elif command == "/getsessionlist" and not args:
            message = aup.GetSessionList(session_id="")
        elif command == "/compact" and not args:
            message = aup.CompactCurrentSession()
        elif command == "/deletesession" and args:
            message = aup.DeleteSession(session_id=args)
        elif command == "/mcp":
            message = aup.UserCommand(command=command, args=args)
        else:
            self.ctx.console.print(
                Text(f"命令或参数无效: {text}", style=_RED)
            )
            return

        self.ctx.dispatcher.send(
            message,
            agent_id=self.ctx.active_agent_id or None,
        )
        self._transition(UIEvent.USER_SEND_REQUEST)

    @staticmethod
    def _load_session_index() -> list[dict]:
        # 扫描每会话 meta.json，不再读全局 sessions.json（多开无锁隔离）。
        # 返回结构（session_id/title/created_at/file）与旧实现一致，下游无需改动。
        try:
            return list_session_metas()
        except OSError:
            return []

    async def _select_session(self, requested: str | None) -> None:
        async def _run():
            sessions = self._load_session_index()
            if not sessions:
                self.ctx.console.print(Text("暂无历史会话", style=_GRAY))
                return

            selected = (requested or "").strip()
            current = self.ctx.active_agent_id or ""
            if not selected:
                # 构造对齐 of 选项列表：序号右对齐、标题左对齐定宽、session_id、
                # created_at 四列用 · 分隔。按显示宽度填充，保证 CJK 与 ASCII 混排对齐。
                index_width = len(str(len(sessions)))
                title_max_width = 0
                prepared = []
                for index, session in enumerate(sessions, start=1):
                    session_id = str(session.get("session_id") or "")
                    title = str(session.get("title") or "未命名")
                    created = str(session.get("created_at") or "")
                    title_max_width = max(title_max_width, _display_width(title))
                    prepared.append((index, session_id, title, created))
                choices = []
                for index, session_id, title, created in prepared:
                    index_col = _pad_to_width(f"{index}.", index_width + 1, align="right")
                    title_col = _pad_to_width(title, title_max_width, align="left")
                    label = f"{index_col} {title_col}  ·  {session_id}"
                    if created:
                        label += f"  ·  {created}"
                    choices.append((session_id, label))
                selected = await self._arrow_select(
                    choices,
                    title=f"选择会话 · 共 {len(sessions)} 个",
                    current=current or None,
                )
                if selected is None:
                    self.ctx.console.print(Text("已取消会话选择", style=_GRAY))
                    return
            elif selected.isdigit():
                index = int(selected) - 1
                if index < 0 or index >= len(sessions):
                    self.ctx.console.print(Text(f"会话序号无效: {selected}", style=_RED))
                    return
                selected = str(sessions[index].get("session_id") or "")

            available = {str(session.get("session_id") or "") for session in sessions}
            if selected not in available:
                self.ctx.console.print(Text(f"会话不存在: {selected}", style=_RED))
                return

            title = next(
                (
                    str(session.get("title") or "未命名")
                    for session in sessions
                    if str(session.get("session_id") or "") == selected
                ),
                "未命名",
            )
            self.ctx.console.print(
                Text(f"正在切换会话: {title} ({selected})", style=_CYAN)
            )
            self.ctx.session_title = title
            self.ctx.dispatcher.send(
                aup.SelectSession(session_id=selected),
                agent_id=self.ctx.active_agent_id or None,
            )
            self._transition(UIEvent.USER_SEND_REQUEST)

        await _run()

    async def _delete_sessions_interactive(self) -> None:
        """交互式多选删除会话：空格勾选 -> Enter 批量删除。

        复用 _select_session 的会话列表加载与对齐逻辑构造选项，再调
        _multi_select 让用户勾选。取消则不删；勾选为空提示；否则发
        DeleteSessions 批量删除协议消息。
        """
        async def _run():
            sessions = self._load_session_index()
            if not sessions:
                self.ctx.console.print(Text("暂无历史会话", style=_GRAY))
                return
            # 复用与 _select_session 一致的对齐选项构造。
            index_width = len(str(len(sessions)))
            title_max_width = 0
            prepared = []
            for index, session in enumerate(sessions, start=1):
                session_id = str(session.get("session_id") or "")
                title = str(session.get("title") or "未命名")
                created = str(session.get("created_at") or "")
                title_max_width = max(title_max_width, _display_width(title))
                prepared.append((index, session_id, title, created))
            choices = []
            # 第一项固定为「全部删除」哨兵：勾选它并确认后删除列表中的全部会话，
            # 免去逐个空格勾选。value 用特殊标记，下方据此展开为所有 session_id。
            choices.append(("__ALL__", "全部删除（勾选此项将删除以下所有会话）"))
            for index, session_id, title, created in prepared:
                index_col = _pad_to_width(f"{index}.", index_width + 1, align="right")
                title_col = _pad_to_width(title, title_max_width, align="left")
                label = f"{index_col} {title_col}  ·  {session_id}"
                if created:
                    label += f"  ·  {created}"
                choices.append((session_id, label))
            selected_ids = await self._multi_select(
                choices,
                title=f"删除会话 · 共 {len(sessions)} 个（空格勾选）",
            )
            if selected_ids is None:
                self.ctx.console.print(Text("已取消删除会话", style=_GRAY))
                return
            # 勾选了「全部删除」哨兵 -> 展开为全部会话 id。
            if "__ALL__" in selected_ids:
                selected_ids = [session_id for _, session_id, _, _ in prepared]
            if not selected_ids:
                self.ctx.console.print(Text("未勾选任何会话，已取消", style=_GRAY))
                return
            self.ctx.console.print(
                Text(f"正在删除 {len(selected_ids)} 个会话...", style=_CYAN)
            )
            self.ctx.dispatcher.send(
                aup.DeleteSessions(session_ids=selected_ids),
                agent_id=self.ctx.active_agent_id or None,
            )
            self._transition(UIEvent.USER_SEND_REQUEST)

        await _run()

    @staticmethod
    async def _arrow_select(
        options: list[tuple[str, str]],
        *,
        title: str,
        current: str | None = None,
    ) -> str | None:
        """上下键选择列表项。options=(value, label)。返回 value，取消返回 None。"""
        if not options:
            return None
        index = 0
        if current:
            for i, (value, _) in enumerate(options):
                if value == current:
                    index = i
                    break
        state = {"index": index, "result": None, "cancelled": False}

        def render_text():
            lines = [
                ("class:title", f"{title}\n"),
                ("class:hint", "↑/↓ 选择 · Enter 确认 · Esc 取消\n\n"),
            ]
            for i, (value, label) in enumerate(options):
                marker = "❯ " if i == state["index"] else "  "
                style = "class:selected" if i == state["index"] else "class:item"
                suffix = "  (当前)" if value == current else ""
                lines.append((style, f"{marker}{label}{suffix}\n"))
            return lines

        bindings = KeyBindings()

        @bindings.add("up")
        @bindings.add("c-p")
        def _up(_event):
            state["index"] = (state["index"] - 1) % len(options)

        @bindings.add("down")
        @bindings.add("c-n")
        def _down(_event):
            state["index"] = (state["index"] + 1) % len(options)

        @bindings.add("enter")
        def _enter(event):
            state["result"] = options[state["index"]][0]
            event.app.exit()

        @bindings.add("escape")
        @bindings.add("c-c")
        @bindings.add("q")
        def _cancel(event):
            state["cancelled"] = True
            event.app.exit()

        control = FormattedTextControl(render_text, focusable=True)
        application = Application(
            layout=Layout(HSplit([Window(content=control)])),
            key_bindings=bindings,
            full_screen=False,
            style=PromptStyle.from_dict(
                {
                    "title": "bold ansicyan",
                    "hint": "ansiyellow",
                    "selected": "bold ansigreen",
                    "item": "",
                }
            ),
        )
        # 核心修复：当从 asyncio 驱动的运行事件循环中启动另外一个 prompt_toolkit Application 时，
        # 绝不能调用同步的 application.run()，因为其内部调用了 asyncio.run()，在已有 loop 中会触发
        # "RuntimeError: asyncio.run() cannot be called from a running event loop"。
        # 我们必须采用原生异步的 await application.run_async()，无缝复用当前正在运转的事件循环，彻底消除该崩溃！
        await application.run_async()
        if state["cancelled"]:
            return None
        return state["result"]

    async def _arrow_select_question(
        self,
        *,
        header: str,
        question_text: str,
        options: list[dict],
    ) -> str | None:
        """单选问题的上下键选择器。

        options 为 [{"label", "description"}]；末尾自动追加「其他（手动输入）」。
        返回选中的 label，或「其他」时返回用户手动输入的文本；Esc 取消返回 None。
        多选场景不使用本方法（仍走数字输入）。
        """
        # 构造 (value, label) 选项；value 用 label 本身，便于直接回传。
        choices: list[tuple[str, str]] = []
        for opt in options:
            label = str(opt.get("label") or "").strip()
            if not label:
                continue
            desc = str(opt.get("description") or "").strip()
            display = f"{label} - {desc}" if desc else label
            choices.append((label, display))
        # 「其他（手动输入）」用特殊哨兵值，选中后转入手动输入。
        manual_sentinel = "\x00manual"
        choices.append((manual_sentinel, "其他（手动输入）"))
        if not choices:
            return None

        index = 0
        state = {"index": index, "result": None, "cancelled": False}

        def render_text():
            lines = [
                ("class:title", f"{header}\n"),
                ("class:question", f"{question_text}\n\n"),
                ("class:hint", "↑/↓ 选择 · Enter 确认 · Esc 取消\n\n"),
            ]
            for i, (_, label) in enumerate(choices):
                marker = "❯ " if i == state["index"] else "  "
                style = "class:selected" if i == state["index"] else "class:item"
                lines.append((style, f"{marker}{label}\n"))
            return lines

        bindings = KeyBindings()

        @bindings.add("up")
        @bindings.add("c-p")
        def _up(_event):
            state["index"] = (state["index"] - 1) % len(choices)

        @bindings.add("down")
        @bindings.add("c-n")
        def _down(_event):
            state["index"] = (state["index"] + 1) % len(choices)

        @bindings.add("enter")
        def _enter(event):
            state["result"] = choices[state["index"]][0]
            event.app.exit()

        @bindings.add("escape")
        @bindings.add("c-c")
        def _cancel(event):
            state["cancelled"] = True
            event.app.exit()

        control = FormattedTextControl(render_text, focusable=True)
        application = Application(
            layout=Layout(HSplit([Window(content=control)])),
            key_bindings=bindings,
            full_screen=False,
            style=PromptStyle.from_dict(
                {
                    "title": "bold ansicyan",
                    "question": "#D4D4D4",
                    "hint": "ansiyellow",
                    "selected": "bold ansigreen",
                    "item": "",
                }
            ),
        )
        await application.run_async()
        if state["cancelled"]:
            return None
        selected = state["result"]
        # 选中「其他」时转入普通输入框收集自定义文本。
        if selected == manual_sentinel:
            raw = (await self.ctx.session.prompt_async(
                HTML(f'<b><style fg="{_CYAN}">自定义回答 &gt; </style></b>')
            )).strip()
            return raw or "(空)"
        return selected

    @staticmethod
    async def _multi_select(
        options: list[tuple[str, str]],
        *,
        title: str,
    ) -> list[str] | None:
        """空格勾选的多选列表项。options=(value, label)。

        ↑/↓ 移动光标，空格切换勾选，Enter 返回所有已勾选项的 value 列表
        （可为空列表），Esc/Ctrl-C/q 取消返回 None。复用 _arrow_select 的
        Application/FormattedTextControl 渲染框架，区别在于勾选态集合与 space 绑定。
        用于 /deletesession 无参时批量选择会话删除。
        """
        if not options:
            return None
        state = {"index": 0, "checked": set(), "cancelled": False}

        def render_text():
            lines = [
                ("class:title", f"{title}\n"),
                ("class:hint", "↑/↓ 选择 · 空格勾选 · Enter 确认 · Esc 取消\n\n"),
            ]
            for i, (value, label) in enumerate(options):
                # 勾选标记 + 光标标记：勾选 ☑、未勾选 ☐；当前行前缀 ❯，其余两个空格。
                check = "☑" if i in state["checked"] else "☐"
                cursor = "❯ " if i == state["index"] else "  "
                style = "class:selected" if i == state["index"] else "class:item"
                lines.append((style, f"{cursor}{check} {label}\n"))
            return lines

        bindings = KeyBindings()

        @bindings.add("up")
        @bindings.add("c-p")
        def _up(_event):
            state["index"] = (state["index"] - 1) % len(options)

        @bindings.add("down")
        @bindings.add("c-n")
        def _down(_event):
            state["index"] = (state["index"] + 1) % len(options)

        @bindings.add("space")
        def _toggle(_event):
            # 空格切换当前光标项的勾选态，不移动光标。
            if state["index"] in state["checked"]:
                state["checked"].discard(state["index"])
            else:
                state["checked"].add(state["index"])

        @bindings.add("enter")
        def _enter(event):
            # 返回所有已勾选项的 value，按列表顺序排列（不按勾选顺序，结果稳定）。
            state["result"] = [
                options[i][0] for i in range(len(options)) if i in state["checked"]
            ]
            event.app.exit()

        @bindings.add("escape")
        @bindings.add("c-c")
        @bindings.add("q")
        def _cancel(event):
            state["cancelled"] = True
            event.app.exit()

        control = FormattedTextControl(render_text, focusable=True)
        application = Application(
            layout=Layout(HSplit([Window(content=control)])),
            key_bindings=bindings,
            full_screen=False,
            style=PromptStyle.from_dict(
                {
                    "title": "bold ansicyan",
                    "hint": "ansiyellow",
                    "selected": "bold ansigreen",
                    "item": "",
                }
            ),
        )
        await application.run_async()
        if state["cancelled"]:
            return None
        return state.get("result") or []

    async def _select_model(self, requested_model: str | None) -> None:
        async def _run():
            config_path = Path("config") / "config.json"
            try:
                config = json.loads(config_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                self.ctx.console.print(Text(f"读取模型配置失败: {exc}", style=_RED))
                return
            models = [
                (name, value.get("ModelID", name))
                for name, value in config.items()
                if name != "model_select"
                and isinstance(value, dict)
                and value.get("ModelID")
            ]
            if not models:
                self.ctx.console.print(Text("配置中没有可用模型", style=_RED))
                return
            selected = requested_model
            current = str(config.get("model_select") or "")
            if not selected:
                def _cap_tags(entry: dict) -> str:
                    caps = entry.get("capabilities") if isinstance(entry, dict) else None
                    if not isinstance(caps, dict):
                        return ""
                    tags = []
                    if caps.get("vision"):
                        tags.append("视觉")
                    if caps.get("tools"):
                        tags.append("工具")
                    if caps.get("thinking"):
                        tags.append("思考")
                    ctx = caps.get("context_tokens")
                    if isinstance(ctx, int) and ctx > 0:
                        if ctx >= 1_000_000:
                            tags.append(f"{ctx // 1_000_000}M上下文")
                        elif ctx >= 1000:
                            tags.append(f"{ctx // 1000}k上下文")
                    return "/".join(tags)

                # 只显示配置键名；按最长名字对齐，能力标签落在同一列。
                name_width = max((len(name) for name, _ in models), default=16)
                name_width = min(max(name_width, 16), 48)
                choices = []
                for name, _model_id in models:
                    entry = config.get(name) or {}
                    tags = _cap_tags(entry)
                    display_name = name if len(name) <= name_width else name[: name_width - 1] + "…"
                    label = f"{display_name:<{name_width}}"
                    if tags:
                        label = f"{label}  ·  {tags}"
                    choices.append((name, label))
                selected = await self._arrow_select(
                    choices,
                    title=f"选择模型 · 当前 {current or '未设置'}",
                    current=current or None,
                )
                if selected is None:
                    self.ctx.console.print(Text("已取消模型切换", style=_GRAY))
                    return
            available_names = {name for name, _ in models}
            if selected not in available_names:
                self.ctx.console.print(Text(f"模型不存在: {selected}", style=_RED))
                return
            config["model_select"] = selected
            temporary_path = config_path.with_suffix(".json.tmp")
            try:
                temporary_path.write_text(
                    json.dumps(config, ensure_ascii=False, indent=4) + "\n",
                    encoding="utf-8",
                )
                temporary_path.replace(config_path)
            except OSError as exc:
                self.ctx.console.print(Text(f"保存模型配置失败: {exc}", style=_RED))
                return
            self.ctx.console.print(Text(f"已切换模型: {selected}", style=_GREEN))

        await _run()

    def _handle_skill(self, args: str) -> None:
        # 读 SkillScan 缓存（替代已删除的 skill_router.yaml）。
        try:
            from Skill.SkillsManager.SkillScan import GetSkillList

            skills = [
                skill
                for skill in GetSkillList()
                if isinstance(skill, dict) and skill.get("name")
            ]
        except Exception as exc:
            self.ctx.console.print(Text(f"读取技能列表失败: {exc}", style=_RED))
            return
        if not args:
            if not skills:
                self.ctx.console.print(Text("暂无已配置技能", style=_GRAY))
                return
            table = Table(
                title="Skills",
                border_style="#4B5563",
                header_style=f"bold {_CYAN}",
            )
            table.add_column("Name", style=_CYAN)
            table.add_column("Description")
            table.add_column("Path")
            for skill in skills:
                table.add_row(
                    str(skill.get("name") or ""),
                    str(skill.get("description") or ""),
                    str(skill.get("path") or ""),
                )
            self.ctx.console.print(table)
            return

        needle = args.strip().lower()
        matched = None
        for skill in skills:
            name = str(skill.get("name") or "")
            path = str(skill.get("path") or "")
            names = {name.lower(), path.lower(), Path(path).stem.lower()}
            if needle in names:
                matched = skill
                break
        if matched is None:
            self.ctx.console.print(Text(f"未找到技能: {args}", style=_RED))
            return
        skill_file = Path(str(matched.get("path") or ""))
        try:
            content = skill_file.read_text(encoding="utf-8")
        except OSError as exc:
            self.ctx.console.print(Text(f"读取技能文件失败: {exc}", style=_RED))
            return
        preview = content[:4000] + ("\n…" if len(content) > 4000 else "")
        self.ctx.console.print(
            Panel(
                preview,
                title=f"Skill · {skill_file.as_posix()}",
                border_style=_CYAN,
            )
        )

    async def _select_mode(self, requested_mode: str | None) -> None:
        """切换权限模式（manual / auto / super）。

        模式写回 config.json，Agent 每次执行工具时现读，因此即时生效。
        不转交 Agent、不切换 UI 状态机（仅本地写文件）。
        """
        async def _run():
            current = load_permission_mode()
            # 无参数时用上下键选择器。
            if not requested_mode:
                name_width = max((len(MODE_LABELS[m]) for m in PERMISSION_MODES), default=8)
                choices = []
                for mode in PERMISSION_MODES:
                    label = f"{MODE_LABELS[mode]:<{name_width}}  ·  {MODE_DESCRIPTIONS[mode]}"
                    choices.append((mode, label))
                selected = await self._arrow_select(
                    choices,
                    title=f"选择权限模式 · 当前 {MODE_LABELS.get(current, current)}",
                    current=current or None,
                )
                if selected is None:
                    self.ctx.console.print(Text("已取消权限模式切换", style=_GRAY))
                    return
            else:
                selected = requested_mode.strip().lower()
                if selected not in PERMISSION_MODES:
                    self.ctx.console.print(
                        Text(
                            f"无效权限模式: {requested_mode}（可选: {', '.join(PERMISSION_MODES)}）",
                            style=_RED,
                        )
                    )
                    return
            if selected == current:
                self.ctx.console.print(
                    Text(f"当前已是该模式: {MODE_LABELS.get(selected, selected)}", style=_GRAY)
                )
                return
            if not save_permission_mode(selected):
                self.ctx.console.print(Text("保存权限模式失败", style=_RED))
                return
            # 切换成功后按模式上色提示。
            color = (
                _RED if selected == "manual"
                else _GREEN if selected == "super"
                else _CYAN if selected == "ask"
                else _ORANGE
            )
            self.ctx.console.print(
                Text(
                    f"已切换权限模式: {MODE_LABELS.get(selected, selected)}",
                    style=f"bold {color}",
                )
            )

        await _run()

    @staticmethod
    def _list_system_prompt_files() -> list[Path]:
        """列出 System 目录下的直接子文件（不递归子目录），按文件名排序。"""
        system_dir = Path("System")
        if not system_dir.is_dir():
            return []
        files = [
            entry
            for entry in system_dir.iterdir()
            if entry.is_file() and not entry.name.startswith(".")
        ]
        return sorted(files, key=lambda p: p.name.lower())

    @staticmethod
    def _first_meaningful_line(path: Path, limit: int = 40) -> str:
        """取文件首条有意义的行作为摘要（跳过空行，截断显示）。"""
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return ""
        for line in text.splitlines():
            stripped = line.strip().lstrip("#").strip()
            if stripped:
                return stripped[:limit]
        return ""

    async def _select_role(self, requested: str | None) -> None:
        """选择 System 目录下的系统提示词文件，切换当前会话的 system 消息。

        上下键选择后发 UserCommand("/role", 文件名) 给 Agent，
        Agent 替换当前会话 history 的 system 消息。仅空闲态可切
        （任务运行中输入框不接收输入，天然无法触发）。
        """
        async def _run():
            files = self._list_system_prompt_files()
            if not files:
                self.ctx.console.print(
                    Text("System 目录下没有提示词文件", style=_RED)
                )
                return
            # 选中的文件名：无参数时上下键选择，有参数时直接匹配。
            if not requested:
                name_width = max((len(f.name) for f in files), default=12)
                name_width = min(max(name_width, 12), 40)
                choices = []
                for f in files:
                    summary = self._first_meaningful_line(f)
                    label = f"{f.name:<{name_width}}"
                    if summary:
                        label = f"{label}  ·  {summary}"
                    choices.append((f.name, label))
                selected = await self._arrow_select(
                    choices,
                    title="选择系统提示词",
                )
                if selected is None:
                    self.ctx.console.print(Text("已取消系统提示词切换", style=_GRAY))
                    return
            else:
                # 参数直接给文件名；只取 name 防路径穿越，与 Agent 侧一致。
                selected = Path(requested).name
                if not any(f.name == selected for f in files):
                    self.ctx.console.print(
                        Text(f"System 目录下未找到提示词文件: {requested}", style=_RED)
                    )
                    return
            # 发给 Agent 执行替换；切换 UI 状态等待 ResponseMessage 回传。
            self.ctx.dispatcher.send(
                aup.UserCommand(command="/role", args=selected),
                agent_id=self.ctx.active_agent_id or None,
            )
            self._transition(UIEvent.USER_SEND_REQUEST)

        await _run()

    def _handle_timer_command(self, args: str) -> None:
        """处理 /timer 交互命令，提供活跃定时器展现和强行取消能力。"""
        # 解析参数
        parts = args.strip().split()
        sub_cmd = parts[0].lower() if parts else ""
        target = parts[1] if len(parts) > 1 else ""

        if sub_cmd == "cancel" or sub_cmd == "delete":
            if not target:
                self.ctx.console.print(Text("用法: /timer cancel <定时器序号/ID>", style=_RED))
                return

            # 定位定时器
            timer_id_to_cancel = ""
            timers_list = []
            now = time.time()
            for tid, info in self.ctx.active_timers.items():
                elapsed = now - info["started_at"]
                remaining = max(0.0, info["delay"] - elapsed)
                timers_list.append((tid, remaining))
            # 按到期由近到远排序，与列表编号顺序保持一致
            timers_list = sorted(timers_list, key=lambda x: x[1])

            if target.isdigit():
                idx = int(target) - 1
                if 0 <= idx < len(timers_list):
                    timer_id_to_cancel = timers_list[idx][0]
                else:
                    self.ctx.console.print(Text(f"定时器序号超出有效范围: {target}", style=_RED))
                    return
            else:
                if target in self.ctx.active_timers:
                    timer_id_to_cancel = target
                else:
                    self.ctx.console.print(Text(f"未找到指定的定时器 ID: {target}", style=_RED))
                    return

            # 发送 Cancel 协议到 Agent 强行打断定时线程
            cancel_msg = aup.CancelLoop(run_id=f"timer:{timer_id_to_cancel}") # 借助 CancelLoop 传输特定协议消息
            cancel_msg.direction = "U2A"
            # 为了能在 U2A 端准确路由，我们将该取消信号用 aup.CancelLoop 或 direct 发送
            # 最规范的方式是发送刚刚协议定义的 aup.CancelTimerRequest (U2A_CANCEL_TIMER)
            real_cancel_msg = aup.CancelTimerRequest(timer_id=timer_id_to_cancel)
            self.ctx.dispatcher.send(real_cancel_msg)

            # 本地先注销以防止由于延迟导致状态栏倒计时闪烁
            self.ctx.active_timers.pop(timer_id_to_cancel, None)
            self.ctx.console.print(Text(f"已向 Agent 发送强行终止定时器请求...", style=f"bold {_ORANGE}"))
            return

        # 默认列表展示
        if not self.ctx.active_timers:
            self.ctx.console.print(Text("当前没有活跃的定时器 ⏱️", style=_GRAY))
            return

        table = Table(
            title="⏱️ 活跃定时器列表",
            border_style="#4B5563",
            header_style=f"bold {_CYAN}",
        )
        table.add_column("#", justify="right", style=_GRAY, width=4)
        table.add_column("剩余时间", style=_ORANGE)
        table.add_column("定时器 ID", style=_CYAN)
        table.add_column("触发时的 Prompt", style="#D4D4D4")

        now = time.time()
        timers_data = []
        for tid, info in self.ctx.active_timers.items():
            elapsed = now - info["started_at"]
            remaining = max(0.0, info["delay"] - elapsed)
            timers_data.append((tid, remaining, info["prompt"]))

        # 由近到远展示
        timers_data = sorted(timers_data, key=lambda x: x[1])
        for index, (tid, remaining, prompt) in enumerate(timers_data, start=1):
            minutes, seconds = divmod(int(remaining), 60)
            rem_str = f"{minutes}分 {seconds}秒" if minutes > 0 else f"{seconds}秒"
            # 截断超长 prompt
            trunc_prompt = prompt if len(prompt) <= 65 else prompt[:62] + "..."
            table.add_row(
                str(index),
                rem_str,
                _short_id(tid),
                trunc_prompt
            )

        self.ctx.console.print(table)
        self.ctx.console.print(Text("💡 提示: 输入 '/timer cancel <序号>' (如 '/timer cancel 1') 可强行终止指定的定时器。", style=f"dim {_GRAY}"))

    def _print_help(self) -> None:
        table = Table(
            title="Commands",
            border_style="#4B5563",
            show_header=False,
            box=None,
        )
        table.add_column(style=_CYAN)
        table.add_column(style=_GRAY)
        for command, description in self.slash_commands.items():
            table.add_row(command, description)
        self.ctx.console.print(table)