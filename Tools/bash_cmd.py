#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bash_tool.py

给 AI Agent 提供“运行 bash 指令”能力的工具函数实现。

设计要点：
1. 使用 subprocess 在子进程中执行命令，避免阻塞主进程。
2. 支持超时控制（timeout），防止命令挂起拖死 agent。
3. 支持指定工作目录（cwd）。
4. 分别捕获 stdout / stderr，并返回结构化结果（dict），方便上层序列化为
   tool_result 返回给模型。
5. 对超长输出做截断处理，避免把巨量文本塞回给模型浪费上下文。
6. 保留 returncode，方便模型判断命令是否执行成功。

⚠️ 安全提示：
该工具允许模型执行任意 shell 命令，等价于给模型开了一个终端权限。
请务必：
  - 在沙箱 / 容器 / 虚拟机等隔离环境中运行，不要在生产主机或有敏感数据的
    机器上直接暴露。
  - 结合白名单 / 黑名单、资源限制（cpu、内存、网络出口）等手段做进一步限制。
  - 对于高危场景，建议在调用前加入人工确认（human-in-the-loop）环节。
"""

import subprocess
import os
import re
import signal
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional, Dict, Any, TextIO

from Common.debug_log import debug
from Common.paths import get_user_cwd

# stream_name: "stdout" | "stderr" | "status"
OutputCallback = Callable[[str, str], None]
# 单次输出最大保留字符数，超出部分会被截断，避免污染模型上下文
MAX_OUTPUT_CHARS = 8000
MAX_TIMEOUT_SECONDS = 120
MAX_COMMAND_LENGTH = 2000

# 完整 bash 输出实时落盘目录（不做截断）
BASH_LOG_DIR = Path(__file__).resolve().parent.parent / "log"

# 是否在终端实时打印命令执行过程（命令、退出码、stdout、stderr、执行状态）。
# 调试/观察 agent 行为时设为 True；生产环境为减少日志可设为 False。
VERBOSE_PRINT = True
# 实时打印时单段（stdout/stderr）最多显示的字符数，避免巨量输出刷屏
PRINT_PREVIEW_CHARS = 800

# 默认拦截的高危命令模式（大小写不敏感）
DANGEROUS_COMMAND_PATTERNS = [
    r"(^|\s)rm\s+-rf\s+/",
    r"(^|\s)mkfs(\.|\s)",
    r"(^|\s)dd\s+if=",
    # r"(^|\s)(shutdown|reboot|poweroff)(\s|$)",
    r":\s*\(\s*\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:",
    r"(^|\s)format\s+[a-zA-Z]:",
    r"(^|\s)del\s+/(f|s|q)",
    r"(^|\s)rd\s+/s\s+/q",
]

# 禁止覆盖可能影响 shell 行为或加载动态库的环境变量
BLOCKED_ENV_KEYS = {
    "PATH",
    "PATHEXT",
    "COMSPEC",
    "SHELL",
    "LD_PRELOAD",
    "DYLD_INSERT_LIBRARIES",
}

# 子进程输出解码的候选编码列表，按优先级依次尝试。
# 中文 Windows 下 cmd/PowerShell 默认输出 GBK(cp936)，但 git/python 等程序常输出 UTF-8，
# 混合环境下单一编码必然踩雷，故采用多重 fallback；latin-1 作为末端兜底（任意字节均可映射，永不抛异常）。
CANDIDATE_ENCODINGS = ("utf-8", "gbk", "cp936", "latin-1")

# 命令"未被系统识别"的典型错误特征（中英文均覆盖），用于把"语法/程序不存在"与"程序自身报错"区分开。
# 这两类失败的 returncode 都可能非 0，但语义完全不同，LLM 极易混淆，需显式标记。
COMMAND_NOT_RECOGNIZED_MARKERS = (
    "is not recognized as",                 # 英文：'xxx' is not recognized as an internal or external command
    "不是内部或外部命令",                      # 中文 Windows 经典提示
    "系统找不到指定的路径",                    # 中文：路径类错误
    "no such file or directory",            # 类 Unix 风格
    "command not found",                    # bash 风格
)


def _truncate(text: str, max_chars: int = MAX_OUTPUT_CHARS) -> str:
    """截断过长输出并保留末尾，错误与测试汇总通常出现在最后。"""
    if text is None:
        return ""
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    return (
        f"...[输出过长，已省略前部 {omitted} 个字符]...\n\n"
        + text[-max_chars:]
    )


def _is_safe_env_key(key: str) -> bool:
    return re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) is not None


def _decode_output(raw_bytes: Optional[bytes]) -> str:
    """
    把子进程的原始字节输出按候选编码依次尝试解码为字符串。

    中文 Windows 上不同程序输出编码不一致（PowerShell/cmd 常为 GBK，Python/git 常为 UTF-8），
    若直接用单一编码解码，遇到不匹配时要么抛 UnicodeDecodeError，要么产生乱码，
    会让上层 LLM 误读错误信息（典型表现：把 HTTP 404 报错读成"命令无法识别"）。

    策略：逐个候选编码尝试严格解码，首个成功的即为结果；全部失败时用 latin-1 兜底
    （latin-1 对任意字节都有一一映射，保证不抛异常，最坏情况下也只是"可读性差但无信息丢失"的字节视图）。
    """
    if raw_bytes is None:
        return ""
    if isinstance(raw_bytes, str):  # 防御：上游已解码过则直接返回
        return raw_bytes
    for enc in CANDIDATE_ENCODINGS:
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    # 理论上 latin-1 不会走到这里，仅作显式兜底
    return raw_bytes.decode("latin-1", errors="replace")


# 长驻服务进程的识别特征：(正则模式, 说明)。
# 当命令命中这些模式且未做后台化处理（没有 nohup/& 或 start "" /b 拉起并立刻断开）时，
# subprocess 会因等待管道 EOF 而永久阻塞，必须提前告警。
LONG_RUNNING_PATTERNS = [
    (r"\buvicorn\.run\b", "uvicorn 启动的 ASGI 服务"),
    (r"\bgunicorn\b", "gunicorn 启动的 WSGI 服务"),
    (r"\bfastapi\b.*\b(run|serve)\b", "fastapi 服务"),
    (r"\bflask\b.*\b(run|serve)\b", "flask 服务"),
    (r"webpack\s+dev", "webpack dev server"),
    (r"\bnode\b.*\b(serve|dev)\b", "node 长驻服务"),
    (r"\bhttp\.server\b", "Python 内置 http server"),
    (r"while\s+True\s*:", "while True 死循环"),
]

# 标志命令已被"可靠后台化"的特征，命中则视为已正确处理，不再告警。
# 注意：Windows 的 `start /b`（无论是否带引号）并不能可靠断开 stdout 管道继承，
# subprocess 仍会因等待 EOF 而阻塞，因此不放入白名单；只有 PowerShell 的 Start-Process
# （配合 -RedirectStandardOutput/-RedirectStandardError）才能真正与当前 shell 管道脱钩。
DETACHED_MARKERS = (
    "nohup",          # Unix 后台运行，配合 > log 2>&1 & 可脱钩
    "Start-Process",  # PowerShell 后台启动，可彻底断开管道继承
    "disown",         # bash 脱离作业控制
)


def _detect_long_running(command: str) -> Optional[str]:
    """
    检测命令是否会启动一个长驻服务进程且未做后台化脱钩处理。

    返回值：
      - 命中且未后台化：返回警告说明字符串（供上层写入 result 让 LLM 看到正确做法）。
      - 已后台化或未命中：返回 None。

    背景：subprocess.run(capture_output=True) 会等待子进程 stdout/stderr 管道 EOF。
    若命令直接在前台启动 uvicorn/flask 等长驻服务（或用 start /b 拉起但管道未断开），
    父 shell 退出后子进程仍持有管道句柄 → subprocess 永久阻塞直到超时，且超时后子进程
    可能残留为孤儿进程占用端口。此函数在执行前给出明确告警，避免 LLM 陷入这种死局。
    """
    if not command:
        return None
    # 已显式后台化的命令不告警
    if any(marker in command for marker in DETACHED_MARKERS):
        return None
    for pattern, desc in LONG_RUNNING_PATTERNS:
        if re.search(pattern, command, flags=re.IGNORECASE):
            return (
                f"检测到命令可能启动长驻服务（{desc}），该类进程不会退出，"
                f"会导致 run_bash_command 因等待管道 EOF 永久阻塞直到超时，"
                f"且超时后子进程可能残留占用端口。"
                f"正确做法：1) 用 'start \"\" /b <cmd> > log 2>&1'（Windows）或 "
                f"'nohup <cmd> > log 2>&1 &'（Unix）后台拉起；"
                f"2) 单独发一次命令等待启动并 type/cat 日志或 curl 探活；"
                f"3) 验证完用 taskkill /F /PID 或 kill 显式关停。"
            )
    return None


def _classify_execution(returncode: Optional[int], stdout: str, stderr: str) -> str:
    """
    根据 returncode 与输出内容判定命令的执行语义类别，供 LLM 快速理解失败性质。

    返回值取值：
      - "succeeded"        : 命令成功执行且退出码为 0。
      - "program_error"    : 命令已被 shell 正常调起并执行，但目标程序自身报错（如 HTTP 404、
                             编译失败、测试失败）。这类错误的 stderr 通常包含程序自身的错误信息，
                             而非"命令无法识别"类系统提示。
      - "command_not_found": shell 未能识别命令本身（命令拼写错误、程序未安装、路径不存在）。
      - "no_output"        : returncode 为 0 但 stdout/stderr 均为空，无法判断更多语义。

    说明：returncode 非 0 既可能来自"程序自身报错"也可能来自"命令不存在"，二者语义截然不同。
    此函数通过 stderr 是否命中 COMMAND_NOT_RECOGNIZED_MARKERS 来区分，避免 LLM 把程序错误误判为命令语法错误。
    """
    # 退出码为 0：视为成功（程序自身是否"逻辑成功"需 LLM 结合 stdout 进一步判断）
    if returncode is not None and returncode == 0:
        return "succeeded" if (stdout or stderr) else "no_output"

    # 退出码非 0：进一步区分"命令未识别"与"程序自身报错"
    combined = (stderr or "") + "\n" + (stdout or "")
    combined_lower = combined.lower()
    for marker in COMMAND_NOT_RECOGNIZED_MARKERS:
        if marker.lower() in combined_lower:
            return "command_not_found"

    return "program_error"


def _print_execution_detail(command: str, result: Dict[str, Any]) -> None:
    """
    在终端打印命令的完整执行过程，供人工观察 agent 的命令行行为。

    打印内容：命令原文、退出码、执行状态、是否超时、stdout 预览、stderr 预览。
    仅当 VERBOSE_PRINT 开启时生效；每段输出截断到 PRINT_PREVIEW_CHARS 字符并附截断提示，
    避免巨量输出刷屏（注意：此截断只影响"打印"，回传给 LLM 的 result 仍保留 MAX_OUTPUT_CHARS 全量）。
    """
    if not VERBOSE_PRINT:
        return

    def _preview(text: str) -> str:
        """截取输出预览，超出部分用省略号标注。"""
        if not text:
            return ""
        if len(text) <= PRINT_PREVIEW_CHARS:
            return text
        return text[:PRINT_PREVIEW_CHARS] + f"\n   ...[打印预览已截断，完整 {len(text)} 字符见返回结果]"

    # 分隔线 + 命令 + 各项结果，写入统一 debug 日志
    lines = [
        "=" * 60,
        f"[CMD] {command}",
        f"[exit={result.get('returncode')}] [status={result.get('execution_status')}] "
        f"[timed_out={result.get('timed_out')}] [success={result.get('success')}]",
    ]
    if result.get("error"):
        lines.append(f"[error] {result['error']}")
    stdout_preview = _preview(result.get("stdout", ""))
    stderr_preview = _preview(result.get("stderr", ""))
    if stdout_preview:
        lines.append(f"[stdout]\n{stdout_preview}")
    if stderr_preview:
        lines.append(f"[stderr]\n{stderr_preview}")
    if not stdout_preview and not stderr_preview:
        lines.append("[stdout] (空)")
    lines.append("=" * 60)
    debug("\n".join(lines))


def _find_dangerous_pattern(command: str) -> Optional[str]:
    for pattern in DANGEROUS_COMMAND_PATTERNS:
        if re.search(pattern, command, flags=re.IGNORECASE):
            return pattern
    return None


class _BashRunLog:
    """把一次 bash 命令的完整输出实时写入 log/ 目录。"""

    def __init__(self, command: str, cwd: Optional[str], timeout: int):
        self.path: Optional[Path] = None
        self._fp: Optional[TextIO] = None
        self._lock = threading.Lock()
        self._started_at = datetime.now()
        try:
            BASH_LOG_DIR.mkdir(parents=True, exist_ok=True)
            stamp = self._started_at.strftime("%Y%m%d_%H%M%S")
            short_id = uuid.uuid4().hex[:8]
            self.path = BASH_LOG_DIR / f"bash_{stamp}_{short_id}.log"
            self._fp = open(self.path, "w", encoding="utf-8", newline="\n")
            self._fp.write(
                "# bash command log\n"
                f"# started_at: {self._started_at.isoformat(timespec='seconds')}\n"
                f"# cwd: {cwd or os.getcwd()}\n"
                f"# timeout: {timeout}\n"
                f"# command: {command}\n"
                "# ---- output ----\n"
            )
            self._fp.flush()
        except OSError as exc:
            debug(f"创建 bash 日志失败: {exc}", "warning")
            self.path = None
            self._fp = None

    def write_line(self, stream_name: str, line: str) -> None:
        if self._fp is None or stream_name not in {"stdout", "stderr"}:
            return
        prefix = "STDOUT" if stream_name == "stdout" else "STDERR"
        try:
            with self._lock:
                self._fp.write(f"[{prefix}] {line}\n")
                self._fp.flush()
        except OSError as exc:
            debug(f"写入 bash 日志失败: {exc}", "warning")

    def finalize(self, result: Dict[str, Any]) -> Optional[str]:
        if self._fp is None:
            return None
        ended = datetime.now()
        try:
            with self._lock:
                self._fp.write("# ---- summary ----\n")
                self._fp.write(
                    f"# ended_at: {ended.isoformat(timespec='seconds')}\n"
                    f"# success: {result.get('success')}\n"
                    f"# returncode: {result.get('returncode')}\n"
                    f"# timed_out: {result.get('timed_out')}\n"
                    f"# execution_status: {result.get('execution_status')}\n"
                )
                if result.get("error"):
                    self._fp.write(f"# error: {result['error']}\n")
                self._fp.flush()
                self._fp.close()
        except OSError as exc:
            debug(f"关闭 bash 日志失败: {exc}", "warning")
        finally:
            self._fp = None
        return str(self.path) if self.path else None


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """强制结束命令及其子进程（pip 等会再拉起子进程）。"""
    if proc.poll() is not None:
        return
    pid = proc.pid
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                text=True,
                timeout=15,
            )
        else:
            try:
                os.killpg(os.getpgid(pid), signal.SIGTERM)
            except (OSError, ProcessLookupError):
                proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(pid), signal.SIGKILL)
                except (OSError, ProcessLookupError):
                    proc.kill()
    except Exception as exc:  # noqa: BLE001
        debug(f"结束 bash 进程树失败: {exc}", "warning")
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=3)
    except Exception:
        pass


def _emit_lines(
    buffer: bytearray,
    stream_name: str,
    sink: list[str],
    on_output: Optional[OutputCallback],
    *,
    flush: bool = False,
) -> None:
    """从字节缓冲拆出完整行，解码后写入 sink，并可选实时回调。"""
    if not flush:
        if b"\n" not in buffer and b"\r" not in buffer:
            return
        parts = re.split(rb"[\r\n]+", bytes(buffer))
        complete, remainder = parts[:-1], parts[-1]
        buffer.clear()
        buffer.extend(remainder)
        for raw_line in complete:
            if not raw_line:
                continue
            line = _decode_output(raw_line).rstrip("\r\n")
            if not line:
                continue
            sink.append(line)
            if on_output is not None:
                try:
                    on_output(stream_name, line)
                except Exception as exc:  # noqa: BLE001
                    debug(f"bash on_output 回调失败: {exc}", "warning")
        return

    if not buffer:
        return
    line = _decode_output(bytes(buffer)).rstrip("\r\n")
    buffer.clear()
    if not line:
        return
    sink.append(line)
    if on_output is not None:
        try:
            on_output(stream_name, line)
        except Exception as exc:  # noqa: BLE001
            debug(f"bash on_output 回调失败: {exc}", "warning")


def _read_stream(
    pipe,
    stream_name: str,
    sink: list[str],
    on_output: Optional[OutputCallback],
) -> None:
    buffer = bytearray()
    try:
        while True:
            chunk = pipe.read(256)
            if not chunk:
                break
            buffer.extend(chunk)
            _emit_lines(buffer, stream_name, sink, on_output, flush=False)
        _emit_lines(buffer, stream_name, sink, on_output, flush=True)
    except Exception as exc:  # noqa: BLE001
        debug(f"bash 读取 {stream_name} 失败: {exc}", "warning")
    finally:
        try:
            pipe.close()
        except Exception:
            pass


def run_bash_command(
    command: str,
    timeout: int = 60,
    cwd: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    max_timeout: int = MAX_TIMEOUT_SECONDS,
    on_output: Optional[OutputCallback] = None,
    cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
    """
    执行一条 bash 命令并返回结构化结果。

    参数:
        command: 需要执行的 bash 命令字符串，例如 "ls -la /tmp"
        timeout: 命令最大执行时间（秒），超时会被强制终止
        cwd:     命令执行时的工作目录，默认为当前目录
        env:     追加 / 覆盖的环境变量（会与当前进程环境变量合并）
        on_output: 可选回调 ``(stream_name, line)``，用于 UI 实时滚动显示
        cancel_event: 可选取消事件；置位后立即终止进程树

    返回:
        {
            "success": bool,          # 命令是否正常执行完成（不代表退出码为0）
            "returncode": int | None, # 进程退出码，超时/异常时为 None
            "stdout": str,            # 标准输出（已做长度截断）
            "stderr": str,            # 标准错误（已做长度截断）
            "timed_out": bool,        # 是否因超时被终止
            "error": str | None,      # 执行过程中出现的异常信息
            "log_path": str | None,   # 完整输出实时日志路径（log/bash_*.log）
            "cancelled": bool,        # 是否被用户取消
        }
    """
    result: Dict[str, Any] = {
        "success": False,
        "returncode": None,
        "stdout": "",
        "stderr": "",
        "timed_out": False,
        "error": None,
        "execution_status": "no_output",  # 执行语义类别，详见 _classify_execution
        "log_path": None,
        "cancelled": False,
    }
    debug(f"run_bash_command: command={command}, timeout={timeout}, cwd={cwd}")
    if not command or not command.strip():
        result["error"] = "命令不能为空"
        return result

    if len(command) > MAX_COMMAND_LENGTH:
        result["error"] = f"命令长度超过限制（>{MAX_COMMAND_LENGTH}）"
        return result

    if not isinstance(timeout, int):
        result["error"] = "timeout 必须是整数"
        return result

    if timeout <= 0:
        result["error"] = "timeout 必须大于 0"
        return result

    timeout = min(timeout, max_timeout)

    matched_pattern = _find_dangerous_pattern(command)
    if matched_pattern:
        result["error"] = f"命令包含高危模式，已拒绝执行（匹配: {matched_pattern}）"
        return result

    # 长驻服务检测：命中则不执行，直接返回告警，避免 subprocess 永久阻塞。
    # 注意这里不直接拒绝（不算"危险命令"），而是把告警写进 error + execution_status，
    # 让 LLM 知道正确做法并换一种方式重试。
    long_running_warn = _detect_long_running(command)
    if long_running_warn:
        result["error"] = long_running_warn
        result["execution_status"] = "long_running_blocked"
        return result

    resolved_cwd = None
    if cwd is not None:
        if not isinstance(cwd, str) or not cwd.strip():
            result["error"] = "cwd 必须是非空字符串"
            return result
        resolved_cwd = os.path.abspath(cwd)
        if not os.path.isdir(resolved_cwd):
            result["error"] = f"cwd 不存在或不是目录: {cwd}"
            return result
    else:
        # LLM 未指定 cwd 时默认在用户调用目录执行，与注入给 LLM 的"工作目录"一致。
        resolved_cwd = str(get_user_cwd())

    # 合并环境变量；默认打开 Python 无缓冲，便于 pip/脚本实时刷出日志。
    run_env = os.environ.copy()
    run_env.setdefault("PYTHONUNBUFFERED", "1")
    if env:
        if not isinstance(env, dict):
            result["error"] = "env 必须是字典"
            return result
        for key, value in env.items():
            if not isinstance(key, str) or not _is_safe_env_key(key):
                result["error"] = f"环境变量名非法: {key}"
                return result
            if key.upper() in BLOCKED_ENV_KEYS:
                result["error"] = f"禁止覆盖敏感环境变量: {key}"
                return result
            if not isinstance(value, str):
                result["error"] = f"环境变量值必须是字符串: {key}"
                return result
        run_env.update(env)

    # Windows 通常没有 /bin/bash；仅在类 Unix 环境显式指定 bash。
    shell_executable = None if os.name == "nt" else "/bin/bash"
    stdout_lines: list[str] = []
    stderr_lines: list[str] = []
    bash_log = _BashRunLog(command, resolved_cwd, timeout)

    def combined_output(stream_name: str, line: str) -> None:
        bash_log.write_line(stream_name, line)
        if on_output is not None:
            on_output(stream_name, line)

    try:
        popen_kwargs = {
            "args": command,
            "shell": True,
            "executable": shell_executable,
            "cwd": resolved_cwd,
            "env": run_env,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": False,
            "bufsize": 0,
        }
        if os.name == "nt":
            # 独立进程组，便于后续 taskkill /T 清理 pip 等子进程。
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(**popen_kwargs)
        readers = [
            threading.Thread(
                target=_read_stream,
                args=(proc.stdout, "stdout", stdout_lines, combined_output),
                name="bash-stdout",
                daemon=True,
            ),
            threading.Thread(
                target=_read_stream,
                args=(proc.stderr, "stderr", stderr_lines, combined_output),
                name="bash-stderr",
                daemon=True,
            ),
        ]
        for thread in readers:
            thread.start()

        started = time.monotonic()
        deadline = started + timeout
        last_heartbeat = 0.0
        returncode = None
        cancelled = False
        while True:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            code = proc.poll()
            if code is not None:
                returncode = code
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.2, remaining))
            now = time.monotonic()
            if now - last_heartbeat >= 1.0:
                try:
                    combined_output("status", f"running… {int(now - started)}s")
                except Exception as exc:  # noqa: BLE001
                    debug(f"bash status 回调失败: {exc}", "warning")
                last_heartbeat = now

        if cancelled:
            _kill_process_tree(proc)
            for thread in readers:
                thread.join(timeout=1)
            stdout_text = "\n".join(stdout_lines)
            stderr_text = "\n".join(stderr_lines)
            result["cancelled"] = True
            result["timed_out"] = False
            result["stdout"] = _truncate(stdout_text)
            result["stderr"] = _truncate(stderr_text)
            result["returncode"] = proc.poll()
            result["execution_status"] = "cancelled"
            result["error"] = "命令已被用户取消"
        elif returncode is None and proc.poll() is None:
            result["timed_out"] = True
            _kill_process_tree(proc)
            for thread in readers:
                thread.join(timeout=1)
            stdout_text = "\n".join(stdout_lines)
            stderr_text = "\n".join(stderr_lines)
            result["stdout"] = _truncate(stdout_text)
            result["stderr"] = _truncate(stderr_text)
            result["execution_status"] = "timed_out"
            result["error"] = f"命令执行超时（超过 {timeout} 秒），已被强制终止"
        else:
            for thread in readers:
                thread.join(timeout=2)
            if returncode is None:
                returncode = proc.returncode
            stdout_text = "\n".join(stdout_lines)
            stderr_text = "\n".join(stderr_lines)
            result["returncode"] = returncode
            result["stdout"] = _truncate(stdout_text)
            result["stderr"] = _truncate(stderr_text)
            result["execution_status"] = _classify_execution(
                returncode, stdout_text, stderr_text
            )
            result["success"] = True

    except Exception as e:  # noqa: BLE001
        result["error"] = f"命令执行出现异常：{type(e).__name__}: {e}"
        result["execution_status"] = "exception"
        result["stdout"] = _truncate("\n".join(stdout_lines))
        result["stderr"] = _truncate("\n".join(stderr_lines))

    result["log_path"] = bash_log.finalize(result)
    if result["log_path"]:
        debug(f"bash 完整输出已保存: {result['log_path']}")

    # 在返回前打印完整执行过程（命令、退出码、stdout、stderr、状态），让命令行行为对人工可见
    _print_execution_detail(command, result)
    return result


# --------------------------------------------------------------------------
# 作为 agent tool 调用的入口函数。
# 命名与参数结构对应下方 JSON Schema 中的 function.name / parameters。
# 上层 agent 框架通常会：
#   1. 解析模型返回的 tool_call（包含 name 和 arguments）
#   2. 找到同名 python 函数并以 **arguments 方式调用
#   3. 将返回的 dict 序列化为字符串，作为 tool 的执行结果回传给模型
# --------------------------------------------------------------------------
def run_bash_command_tool(
    arguments: Dict[str, Any],
    on_output: Optional[OutputCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    """
    Agent 工具调用入口，接收模型传来的 arguments dict，做基本校验后转发给
    run_bash_command 执行。
    """
    command = arguments.get("command")
    timeout = arguments.get("timeout", 60)
    cwd = arguments.get("cwd")
    env = arguments.get("env")

    if not isinstance(command, str):
        return {
            "success": False,
            "error": "参数 command 必须是字符串",
        }

    try:
        timeout = int(timeout)
    except (TypeError, ValueError):
        timeout = 60

    return run_bash_command(
        command=command,
        timeout=timeout,
        cwd=cwd,
        env=env,
        on_output=on_output,
        cancel_event=cancel_event,
    )