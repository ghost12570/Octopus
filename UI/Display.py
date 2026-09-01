"""Octopus 终端 UI 入口。"""

import asyncio
import html
import json
from pathlib import Path
import threading
import time

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.key_binding.bindings.named_commands import get_by_name
from prompt_toolkit.patch_stdout import patch_stdout
from prompt_toolkit.styles import Style
from prompt_toolkit.validation import ValidationError, Validator
from rich.console import Console
from rich.text import Text

from UACom import AG_UI_protocol as aup
from UI.UIStateMacinie import (
    UIContext,
    UIState,
    UIStateMachine,
    _format_context_label,
    _shorten_path,
)
from UI.conn_dispatcher import AgentConnDispatcher
from Common.permission_mode import PERMISSION_MODES, load_permission_mode, MODE_LABELS
from Common.paths import get_user_cwd
from Common.debug_log import debug


SLASH_COMMANDS = {
    "/model <name>": "切换模型（无参数时 ↑/↓ 选择）",
    "/mode": "切换权限模式（manual 全确认 / auto 破坏性确认 / super 全自动 / ask 仅问答）",
    "/clear": "清空当前会话",
    "/help": "显示命令帮助",
    "/compact": "压缩当前会话",
    "/undo [run|step|list]": "回退 AI 文件改动（默认整轮；step 一步；list 列表）",
    "/selectsession [id]": "选择历史会话（无参数时 ↑/↓ 选择）",
    "/createsession": "创建新会话",
    "/deletesession <id>": "删除会话",
    "/getsessionlist": "显示会话列表",
    "/timer [cancel <idx>]": "显示当前活跃定时器（带 cancel 序号可中途取消）",
    "/skill <name>": "查看当前技能",
    "/mcp [tools|disconnect|reconnect|remove] [target]": "管理 MCP 服务器及查看工具",
    "/role": "切换系统提示词（上下键选择 System 目录下的提示词文件）",
    "/clear": "清空当前会话",
    "/exit": "退出程序（等同 Ctrl+C）",
}

def _configured_model_names() -> list[str]:
    try:
        config = json.loads(
            (Path("config") / "config.json").read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError):
        return []
    return [
        name
        for name, value in config.items()
        if name != "model_select"
        and isinstance(value, dict)
        and value.get("ModelID")
    ]


def _configured_skill_names() -> list[str]:
    """读取技能列表供 /skill 命令补全（读 SkillScan 缓存，替代已删除的 skill_router.yaml）。"""
    try:
        from Skill.SkillsManager.SkillScan import GetSkillList

        return [
            str(skill.get("name") or "").strip()
            for skill in GetSkillList()
            if str(skill.get("name") or "").strip()
        ]
    except Exception:
        return []


# 补全候选参数。值为列表或 callable：
#   - 列表：静态候选（/mode、/undo）
#   - callable：延迟求值，每次补全时实时调用（/model、/skill）。
# 用 callable 是为了避免在模块导入阶段就触发 SkillScan 的 GetSkillList()--
# UI 进程不调用 InitSkillManager，模块级固化求值会引发兜底全量扫描，
# 且运行期新增/切换技能后补全无法刷新。延迟到补全时求值，两个问题一并解决。
COMMAND_ARGS = {
    "/model": _configured_model_names,
    "/skill": _configured_skill_names,
    # /mode 补全：三种合法权限模式。
    "/mode": PERMISSION_MODES,
    "/undo": ["run", "step", "list"],
    "/mcp": ["tools", "disconnect", "reconnect", "remove"],
}


class _PromptInputValidator(Validator):
    """允许「仅粘贴图片、无文字」时按 Enter 发送。"""

    def __init__(self, get_pending_images):
        self._get_pending_images = get_pending_images

    def validate(self, document):
        if document.text.strip():
            return
        if self._get_pending_images():
            return
        raise ValidationError(message="", cursor_position=0)


class SlashCompleter(Completer):
    def __init__(self, command_args: dict):
        self.command_args = command_args

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        if not text.startswith("/"):
            return
        if " " in text:
            command, _, argument = text.partition(" ")
            # 值可能是列表（静态）或 callable（延迟求值，如 /model、/skill）。
            raw = self.command_args.get(command, [])
            candidates = raw() if callable(raw) else raw
            for candidate in candidates:
                if candidate.startswith(argument):
                    yield Completion(
                        candidate,
                        start_position=-len(argument),
                    )
            return
        for command_with_usage, description in SLASH_COMMANDS.items():
            command = command_with_usage.split(maxsplit=1)[0]
            if command.startswith(text):
                yield Completion(
                    command,
                    start_position=-len(text),
                    display=command,
                    display_meta=description,
                )


def _current_model_label() -> str:
    try:
        config = json.loads(
            (Path("config") / "config.json").read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError, TypeError):
        return "未设置"
    if not isinstance(config, dict):
        return "未设置"
    selected = str(config.get("model_select") or "").strip()
    if selected:
        return selected
    entry = config.get(selected) if selected else None
    if isinstance(entry, dict):
        model_id = str(entry.get("ModelID") or "").strip()
        if model_id:
            return model_id
    return "未设置"


def _make_status_toolbar(context_holder: dict):
    """输入框下方：长横线 + 当前模型 / 会话标题。"""

    def bottom_toolbar():
        cols = 80
        try:
            from prompt_toolkit.application.current import get_app

            cols = max(20, int(get_app().output.get_size().columns))
        except Exception:
            pass

        ctx = context_holder.get("ctx")
        model = html.escape(_current_model_label())
        title = html.escape(
            str(getattr(ctx, "session_title", None) or "（无会话）")
        )
        # 权限模式：manual=红 / auto=橙 / super=绿 / ask=青，按当前模式上色。
        mode = load_permission_mode()
        mode_label = html.escape(MODE_LABELS.get(mode, mode))
        if mode == "manual":
            mode_color = "#F44747"
        elif mode == "super":
            mode_color = "#6A9955"
        elif mode == "ask":
            mode_color = "#56B6C2"
        else:
            mode_color = "#FF8A3D"
        rule = "─" * cols
        # 上下文长度：ctx 由 RunFinished 上报，按 K 显示（1K=1024），无上限时只显示已用量。
        context_tokens = int(getattr(ctx, "context_tokens", 0) or 0)
        context_limit = int(getattr(ctx, "context_limit_tokens", 0) or 0)
        context_label = _format_context_label(context_tokens, context_limit)
        # 当前 role：由 Agent 上报，显示系统提示词文件名。
        role = html.escape(str(getattr(ctx, "current_role", "") or "system_prompt.md"))
        # 工作目录：与会话注入 <system-reminder> 的路径同源（get_user_cwd），
        # 让用户在状态栏直接看到 LLM 感知的工作目录。长路径尾部保留缩短。
        cwd_label = html.escape(_shorten_path(str(get_user_cwd())))

        # 🚀 实时生成输入框最下方工具栏的倒计时，与状态栏保持一致挂在第一行【最右侧】
        timer_text = ""
        if hasattr(ctx, "active_timers") and ctx.active_timers:
            now = time.time()
            nearest_remaining = float("inf")
            # 获取当前活动会话 ID，强制实行会话级物理隔离，杜绝老会话脏定时器泄露和重叠！
            current_session_id = getattr(ctx, "active_agent_id", "")
            for tid, timer_info in list(ctx.active_timers.items()):
                # 仅显示归属于当前会话的定时器，彻底隔绝！
                if current_session_id and timer_info.get("session_id") and timer_info.get("session_id") != current_session_id:
                    continue
                started_at = timer_info["started_at"]
                delay = timer_info["delay"]
                elapsed = now - started_at
                remaining = delay - elapsed
                if remaining <= 0:
                    continue
                if remaining < nearest_remaining:
                    nearest_remaining = remaining
            if nearest_remaining != float("inf") and nearest_remaining > 0:
                sec_count = max(0, int(nearest_remaining))
                minutes = sec_count // 60
                seconds = sec_count % 60
                timer_color = "#F44747" if sec_count < 30 else "#FF8A3D"
                # 极致精简：直接去除 Timer 英文前缀，仅输出纯净无瑕的 MM:SS 走秒文本
                timer_text = f"{minutes:02d}:{seconds:02d}"

        # 计算并生成工具栏补空格对齐（Padding），且同步将中文前缀修改为“定时器”
        timer_label = f'  ·  <style fg="#6f6f6f">定时器 </style><style fg="{timer_color if "timer_color" in locals() else "#FF8A3D"}">{timer_text}</style>' if timer_text else ""

        # 🚀 输入态工具栏（输入框下方）同步拆分为两行显示：工作目录独占第二行！
        return HTML(
            f'<style fg="#4B5563">{html.escape(rule)}</style>\n'
            f'<style fg="#6f6f6f">模型 </style>'
            f'<style fg="#56B6C2">{model}</style>'
            f'<style fg="#6f6f6f">  ·  会话 </style>'
            f'<style fg="#FF8A3D">{title}</style>'
            f'<style fg="#6f6f6f">  ·  模式 </style>'
            f'<style fg="{mode_color}">{mode_label}</style>'
            f'<style fg="#6f6f6f">  ·  上下文 </style>'
            f'<style fg="#DCDCAA">{html.escape(context_label)}</style>'
            f'<style fg="#6f6f6f">  ·  角色 </style>'
            f'<style fg="#C586C0">{role}</style>'
            f'{timer_label}\n'
            f'<style fg="#6f6f6f">工作目录 </style>'
            f'<style fg="#56B6C2">{cwd_label}</style>'
        )

    return bottom_toolbar


def _build_clipboard_bindings(state_machine_holder: dict) -> KeyBindings:
    """粘贴截图快捷键。

    Windows Terminal 常把 Ctrl+V 拦在终端层，应用收不到；因此同时绑定
    Alt+V（escape+v）/ F9，并保留 Ctrl+V（在未拦截的终端里可用）。
    """
    from prompt_toolkit.application import run_in_terminal

    bindings = KeyBindings()

    def _try_paste_image(event) -> bool:
        machine = state_machine_holder.get("machine")
        if machine is None:
            return False
        # 必须同步读剪贴板：run_in_terminal 异步时会误判为无图并走文本粘贴。
        saved = machine.attach_clipboard_image(notify=False)
        if saved is None:
            return False

        def _notify() -> None:
            machine.notify_clipboard_image(saved)

        run_in_terminal(_notify)
        buffer = event.current_buffer
        marker = f"[图片:{saved.name}]"
        if marker not in buffer.text:
            if buffer.text and not buffer.text.endswith((" ", "\n")):
                buffer.insert_text(" ")
            buffer.insert_text(marker)
        return True

    def _warn_no_image(hint: str) -> None:
        def _print() -> None:
            machine = state_machine_holder.get("machine")
            if machine is not None:
                machine.ctx.console.print(
                    Text(hint, style="#F44747")
                )

        run_in_terminal(_print)

    @bindings.add("c-v", eager=True)
    def _paste_ctrl_v(event) -> None:
        if _try_paste_image(event):
            return
        get_by_name("paste").call(event)

    # Alt+V：终端通常发成 Escape 后再发 v（prompt_toolkit 不认 a-v / A-v）
    @bindings.add("escape", "v", eager=True)
    def _paste_alt_v(event) -> None:
        if not _try_paste_image(event):
            _warn_no_image("剪贴板里没有图片（请先截图再按 Alt+V）")

    @bindings.add("f9", eager=True)
    def _paste_f9(event) -> None:
        if not _try_paste_image(event):
            _warn_no_image("剪贴板里没有图片（请先截图再按 F9）")

    return bindings


def UI_display(UI_conn):
    debug(f"UI 进程已启动，线程ID: {threading.get_ident()}")
    console = Console(highlight=False)
    style = Style.from_dict(
        {
            "completion-menu.completion": "bg:#252526 #D4D4D4",
            "completion-menu.completion.current": "bg:#094771 #FFFFFF",
            "completion-menu.meta.completion": "bg:#252526 #979494",
            "placeholder": "#6f6f6f",
            # 去掉默认反色底栏，只保留前景文字。
            "bottom-toolbar": "noreverse",
            "bottom-toolbar.text": "noreverse",
        }
    )

    # PromptSession 创建时 machine 尚未就绪；绑定通过 holder 延迟取值。
    machine_holder: dict = {"machine": None}
    context_holder: dict = {"ctx": None}

    clipboard_bindings = _build_clipboard_bindings(machine_holder)

    prompt_session = PromptSession(
        completer=SlashCompleter(COMMAND_ARGS),
        complete_while_typing=True,
        style=style,
        validator=_PromptInputValidator(
            lambda: bool(
                context_holder["ctx"] and context_holder["ctx"].pending_images
            )
        ),
        validate_while_typing=False,
        key_bindings=clipboard_bindings,
        bottom_toolbar=_make_status_toolbar(context_holder),
    )

    dispatcher = AgentConnDispatcher(UI_conn)
    dispatcher.start()
    context = UIContext(
        conn=UI_conn,
        session=prompt_session,
        dispatcher=dispatcher,
        console=console,
        state=UIState.WAIT_INPUT,
        clipboard_bindings=clipboard_bindings,
    )
    context_holder["ctx"] = context
    state_machine = UIStateMachine(
        ctx=context,
        slash_commands=SLASH_COMMANDS,
    )
    machine_holder["machine"] = state_machine

    console.print(
        Text.assemble(
            ("Octopus", "bold #FF8A3D"),
            ("  Ready · ", "#6A9955"),
            (
                "Esc 取消 · Alt+V/F9 粘贴截图 · Ctrl+C 退出 · /help",
                "#979494",
            ),
        )
    )
    try:
        with patch_stdout(raw=True):
            asyncio.run(state_machine.run_async())
    except KeyboardInterrupt:
        debug("UI 进程收到 Ctrl+C 中断信号，准备优雅退出...")
    except Exception as e:
        debug(f"UI 进程由于未知异常崩溃: {e}", "error")
    finally:
        if not state_machine.done:
            dispatcher.send(aup.ExitRequest())
        dispatcher.stop()