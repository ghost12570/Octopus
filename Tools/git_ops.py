"""
结构化 Git 操作工具

给 Agent 提供安全、结构化的 git 能力，避免通过 bash 拼命令时参数转义出错。
参考 Aider / OpenHands 的 git 集成思路：status / diff / log / commit / branch 等
常用操作走白名单，危险操作（force push、hard reset）默认拦截。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Optional

from Common.debug_log import debug

MAX_OUTPUT_CHARS = 12000
DEFAULT_TIMEOUT = 60

ALLOWED_ACTIONS = {
    "status",
    "diff",
    "log",
    "branch",
    "checkout",
    "add",
    "commit",
    "pull",
    "push",
    "stash",
    "show",
    "remote",
}


def _error(message: str) -> str:
    debug(f"git_ops: {message}", "error")
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def _run_git(args: list[str], cwd: Path, timeout: int) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError:
        return {"ok": False, "error": "未找到 git 可执行文件，请先安装 Git 并加入 PATH"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"git 命令超时（>{timeout}s）"}
    except OSError as e:
        return {"ok": False, "error": f"执行 git 失败: {e}"}

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    truncated = False
    if len(stdout) > MAX_OUTPUT_CHARS:
        stdout = stdout[:MAX_OUTPUT_CHARS] + f"\n...[stdout 已截断，共超过 {MAX_OUTPUT_CHARS} 字符]"
        truncated = True
    if len(stderr) > MAX_OUTPUT_CHARS:
        stderr = stderr[:MAX_OUTPUT_CHARS] + f"\n...[stderr 已截断]"
        truncated = True

    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "args": args,
        "truncated": truncated,
        "error": None if proc.returncode == 0 else (stderr or f"git 退出码 {proc.returncode}"),
    }


def git_ops(
    action: str,
    path: str = ".",
    message: str = "",
    files: Optional[list] = None,
    ref: str = "",
    staged: bool = False,
    max_count: int = 20,
    timeout: int = DEFAULT_TIMEOUT,
) -> str:
    """
    执行结构化 git 操作。

    action:
      status / diff / log / branch / checkout / add / commit /
      pull / push / stash / show / remote
    """
    if not isinstance(action, str) or not action.strip():
        return _error("action 不能为空")
    action = action.strip().lower()
    if action not in ALLOWED_ACTIONS:
        return _error(f"不支持的 action: {action}，可选: {', '.join(sorted(ALLOWED_ACTIONS))}")

    cwd = Path(path.strip().strip('"').strip("'") if isinstance(path, str) else ".").expanduser()
    if not cwd.exists() or not cwd.is_dir():
        return _error(f"工作目录不存在: {cwd}")

    try:
        timeout = int(timeout)
    except (TypeError, ValueError):
        return _error("timeout 必须是整数")
    timeout = max(1, min(timeout, 300))

    try:
        max_count = int(max_count)
    except (TypeError, ValueError):
        return _error("max_count 必须是整数")
    max_count = max(1, min(max_count, 100))

    if not isinstance(staged, bool):
        return _error("staged 必须是布尔值")

    files = files or []
    if files is not None and not isinstance(files, list):
        return _error("files 必须是字符串列表")
    clean_files = []
    for i, f in enumerate(files):
        if not isinstance(f, str) or not f.strip():
            return _error(f"files[{i}] 必须是非空字符串")
        clean_files.append(f.strip())

    ref = (ref or "").strip()
    message = (message or "").strip()

    # 危险操作拦截
    if action == "push" and ("--force" in ref or "-f" == ref):
        return _error("默认禁止 force push")

    args: list[str]
    if action == "status":
        args = ["status", "--short", "--branch"]
    elif action == "diff":
        args = ["diff"]
        if staged:
            args.append("--cached")
        if clean_files:
            args.extend(["--", *clean_files])
    elif action == "log":
        args = ["log", f"-{max_count}", "--oneline", "--decorate"]
        if ref:
            args.append(ref)
    elif action == "branch":
        args = ["branch", "-vv"]
        if ref:
            # 创建分支: ref = 新分支名
            args = ["branch", ref]
    elif action == "checkout":
        if not ref:
            return _error("checkout 需要 ref（分支名或 commit）")
        args = ["checkout", ref]
    elif action == "add":
        if clean_files:
            args = ["add", "--", *clean_files]
        else:
            args = ["add", "-A"]
    elif action == "commit":
        if not message:
            return _error("commit 需要 message")
        # 强制拦截额外标志，保证 commit 安全
        args = ["commit", "-m", message]
    elif action == "pull":
        args = ["pull", "--ff-only"]
        if ref:
            parts = ref.split()
            args.extend(parts)
    elif action == "push":
        args = ["push"]
        if ref:
            args.extend(ref.split())
        if any(p in ("--force", "-f", "--force-with-lease") for p in args):
            return _error("默认禁止 force push")
    elif action == "stash":
        # ref 用作子命令: push/pop/list/drop，默认 list
        sub = ref or "list"
        if sub not in {"push", "pop", "list", "drop", "show"}:
            return _error("stash 的 ref 仅支持 push/pop/list/drop/show")
        args = ["stash", sub]
        if sub == "push" and message:
            args.extend(["-m", message])
    elif action == "show":
        args = ["show", "--stat"]
        if ref:
            args.append(ref)
    elif action == "remote":
        args = ["remote", "-v"]
    else:
        return _error(f"未实现的 action: {action}")

    debug(f"git_ops: action={action}, cwd={cwd}, args={args}")
    result = _run_git(args, cwd, timeout)
    result["action"] = action
    result["cwd"] = str(cwd.resolve())
    return json.dumps(result, ensure_ascii=False)