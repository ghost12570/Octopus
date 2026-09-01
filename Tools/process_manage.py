"""
后台进程管理工具

参考 Cursor AwaitShell / OpenHands 后台 shell：启动长任务、列出、读输出、等待结束、终止。
与 run_bash_command（同步阻塞）互补——适合 npm run dev、测试服务器、训练任务等。
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from Common.debug_log import debug
from Common.paths import get_user_cwd

MAX_OUTPUT_CHARS = 12000
MAX_LOG_CHARS = 2_000_000
LOG_DIR = Path(__file__).resolve().parent.parent / "tmp" / "bg_processes"

# process_id -> meta
_PROCESSES: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()


def _error(message: str) -> str:
    debug(f"process_manage: {message}", "error")
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def _reader(stream, log_path: Path, bucket: list[str], name: str):
    try:
        with open(log_path, "a", encoding="utf-8", errors="replace") as f:
            for line in iter(stream.readline, ""):
                if not line:
                    break
                bucket.append(line)
                # 限制内存中的行缓冲
                if sum(len(x) for x in bucket) > MAX_LOG_CHARS:
                    bucket[:] = bucket[-500:]
                f.write(line)
                f.flush()
    except Exception as e:
        debug(f"process_manage reader({name}) 异常: {e}", "error")
    finally:
        try:
            stream.close()
        except Exception:
            pass


def _snapshot(pid: str, meta: dict, tail: int = 80) -> dict:
    alive = meta["proc"].poll() is None
    out_lines = meta["stdout_buf"]
    err_lines = meta["stderr_buf"]
    stdout = "".join(out_lines[-tail:])
    stderr = "".join(err_lines[-tail:])
    if len(stdout) > MAX_OUTPUT_CHARS:
        stdout = stdout[-MAX_OUTPUT_CHARS:]
    if len(stderr) > MAX_OUTPUT_CHARS:
        stderr = stderr[-MAX_OUTPUT_CHARS:]
    return {
        "id": pid,
        "command": meta["command"],
        "cwd": meta["cwd"],
        "pid": meta["proc"].pid,
        "running": alive,
        "returncode": meta["proc"].returncode,
        "started_at": meta["started_at"],
        "elapsed_sec": round(time.time() - meta["started_at"], 2),
        "stdout_tail": stdout,
        "stderr_tail": stderr,
        "log_stdout": str(meta["log_stdout"]),
        "log_stderr": str(meta["log_stderr"]),
    }


def process_manage(
    action: str,
    command: str = "",
    process_id: str = "",
    cwd: Optional[str] = None,
    timeout: int = 0,
    wait_seconds: float = 0,
    pattern: str = "",
) -> str:
    """
    action:
      start  - 启动后台命令，返回 process_id
      list   - 列出已知进程
      status - 查看某进程状态与输出尾部
      await  - 等待结束，或等待 stdout 匹配 pattern；timeout 秒后返回当前状态
      kill   - 终止进程
    """
    if not isinstance(action, str) or not action.strip():
        return _error("action 不能为空")
    action = action.strip().lower()
    if action not in {"start", "list", "status", "await", "kill"}:
        return _error("action 必须是 start/list/status/await/kill")

    if action == "list":
        with _LOCK:
            items = [_snapshot(pid, m) for pid, m in _PROCESSES.items()]
        return json.dumps({"ok": True, "action": "list", "processes": items}, ensure_ascii=False)

    if action == "start":
        if not isinstance(command, str) or not command.strip():
            return _error("start 需要 command")
        workdir = str(get_user_cwd())
        if cwd is not None:
            if not isinstance(cwd, str) or not cwd.strip():
                return _error("cwd 必须是非空字符串")
            p = Path(cwd.strip()).expanduser()
            if not p.is_dir():
                return _error(f"工作目录不存在: {p}")
            workdir = str(p.resolve())

        LOG_DIR.mkdir(parents=True, exist_ok=True)
        pid_key = uuid.uuid4().hex[:10]
        log_out = LOG_DIR / f"{pid_key}.stdout.log"
        log_err = LOG_DIR / f"{pid_key}.stderr.log"

        try:
            # Windows 用 shell；Unix 同样 shell 以支持管道
            proc = subprocess.Popen(
                command,
                shell=True,
                cwd=workdir,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except OSError as e:
            return _error(f"启动失败: {e}")

        meta = {
            "command": command.strip(),
            "cwd": workdir,
            "proc": proc,
            "started_at": time.time(),
            "stdout_buf": [],
            "stderr_buf": [],
            "log_stdout": log_out,
            "log_stderr": log_err,
        }
        t1 = threading.Thread(target=_reader, args=(proc.stdout, log_out, meta["stdout_buf"], "stdout"), daemon=True)
        t2 = threading.Thread(target=_reader, args=(proc.stderr, log_err, meta["stderr_buf"], "stderr"), daemon=True)
        t1.start()
        t2.start()

        with _LOCK:
            _PROCESSES[pid_key] = meta

        # 短暂等待让进程有机会立刻失败
        time.sleep(0.3)
        snap = _snapshot(pid_key, meta)
        debug(f"process_manage start: id={pid_key}, cmd={command}")
        return json.dumps({"ok": True, "action": "start", "process": snap}, ensure_ascii=False)

    if not process_id:
        return _error(f"{action} 需要 process_id")

    with _LOCK:
        meta = _PROCESSES.get(process_id)
    if not meta:
        return _error(f"未知 process_id: {process_id}")

    if action == "status":
        return json.dumps({"ok": True, "action": "status", "process": _snapshot(process_id, meta)}, ensure_ascii=False)

    if action == "kill":
        proc = meta["proc"]
        if proc.poll() is not None:
            return json.dumps(
                {"ok": True, "action": "kill", "message": "进程已结束", "process": _snapshot(process_id, meta)},
                ensure_ascii=False,
            )
        try:
            if os.name == "nt":
                proc.terminate()
            else:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM) if hasattr(os, "killpg") else proc.terminate()
        except Exception:
            proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        return json.dumps({"ok": True, "action": "kill", "process": _snapshot(process_id, meta)}, ensure_ascii=False)

    if action == "await":
        try:
            wait_seconds = float(wait_seconds or timeout or 30)
        except (TypeError, ValueError):
            return _error("wait_seconds/timeout 必须是数字")
        wait_seconds = max(0.5, min(wait_seconds, 600))
        pattern = (pattern or "").strip()
        deadline = time.time() + wait_seconds
        matched = False
        while time.time() < deadline:
            if meta["proc"].poll() is not None:
                break
            if pattern:
                blob = "".join(meta["stdout_buf"][-200:]) + "".join(meta["stderr_buf"][-200:])
                if pattern in blob:
                    matched = True
                    break
            time.sleep(0.4)
        snap = _snapshot(process_id, meta)
        snap["matched_pattern"] = matched if pattern else None
        snap["waited_sec"] = wait_seconds
        return json.dumps({"ok": True, "action": "await", "process": snap}, ensure_ascii=False)

    return _error(f"未知 action: {action}")