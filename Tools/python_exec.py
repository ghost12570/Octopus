"""
Python 代码执行工具（Code Interpreter）

在独立子进程中执行一段 Python 代码，捕获 stdout/stderr/返回码。
比 run_bash_command 更适合做数值计算、数据处理、快速验证逻辑——
模型直接写 Python，无需关心 shell 转义。参考 GenericAgent code_run /
OpenAI Code Interpreter 的设计。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

from Common.debug_log import debug
from Common.paths import get_user_cwd

MAX_OUTPUT_CHARS = 10000
MAX_CODE_CHARS = 50000
DEFAULT_TIMEOUT = 30


def _error(message: str) -> str:
    debug(f"python_exec: {message}", "error")
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def python_exec(
    code: str,
    cwd: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
    stdin: str = "",
) -> str:
    """
    在子进程中执行 Python 代码。

    参数:
        code:    要执行的完整 Python 源码
        cwd:     可选工作目录
        timeout: 超时秒数，默认 30，上限 120
        stdin:   可选标准输入内容
    """
    if not isinstance(code, str) or not code.strip():
        return _error("code 不能为空")
    if len(code) > MAX_CODE_CHARS:
        return _error(f"code 长度超过上限 {MAX_CODE_CHARS}")

    try:
        timeout = int(timeout)
    except (TypeError, ValueError):
        return _error("timeout 必须是整数")
    timeout = max(1, min(timeout, 120))

    workdir = None
    if cwd is not None:
        if not isinstance(cwd, str) or not cwd.strip():
            return _error("cwd 必须是非空字符串")
        workdir = Path(cwd.strip()).expanduser()
        if not workdir.is_dir():
            return _error(f"工作目录不存在: {workdir}")
    else:
        # LLM 未指定 cwd 时默认在用户调用目录执行，与注入给 LLM 的"工作目录"一致。
        workdir = get_user_cwd()

    if stdin is None:
        stdin = ""
    if not isinstance(stdin, str):
        return _error("stdin 必须是字符串")

    # 写入临时文件再执行，避免 -c 在 Windows 上的引号/换行问题
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".py",
            encoding="utf-8",
            delete=False,
            dir=str(workdir) if workdir else None,
        ) as tf:
            tf.write(code)
            tmp_path = tf.name

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"

        debug(f"python_exec: 执行临时脚本 {tmp_path}, timeout={timeout}")
        proc = subprocess.run(
            [sys.executable, tmp_path],
            cwd=str(workdir) if workdir else None,
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return _error(f"代码执行超时（>{timeout}s）")
    except OSError as e:
        return _error(f"执行失败: {e}")
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    truncated = False
    if len(stdout) > MAX_OUTPUT_CHARS:
        stdout = stdout[:MAX_OUTPUT_CHARS] + f"\n...[stdout 已截断]"
        truncated = True
    if len(stderr) > MAX_OUTPUT_CHARS:
        stderr = stderr[:MAX_OUTPUT_CHARS] + f"\n...[stderr 已截断]"
        truncated = True

    return json.dumps(
        {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": stdout,
            "stderr": stderr,
            "truncated": truncated,
            "cwd": str(workdir.resolve()) if workdir else os.getcwd(),
            "error": None if proc.returncode == 0 else (stderr.strip() or f"退出码 {proc.returncode}"),
        },
        ensure_ascii=False,
    )