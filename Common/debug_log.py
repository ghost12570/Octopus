"""工程统一 debug 日志：UI / Agent 进程直接写同一文件，不经管道转发。"""

from __future__ import annotations

import os
import threading
from datetime import datetime
from pathlib import Path

_LOG_DIR = Path(__file__).resolve().parent.parent / "log"
_LOG_FILE = _LOG_DIR / "agent_debug.log"
_lock = threading.Lock()


def log_path() -> Path:
    return _LOG_FILE


def debug(message, level: str = "info") -> None:
    """追加一条 debug 日志。level: info / warning / error。"""
    if message is None:
        return
    text = str(message).rstrip("\n")
    if not text:
        return
    level = (level or "info").lower()
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    pid = os.getpid()
    line = f"{ts} [{level}] [pid={pid}] {text}\n"

    with _lock:
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        # 每次追加打开，便于多进程同时写；utf-8-sig 方便 Windows 识别编码
        with open(_LOG_FILE, "a", encoding="utf-8-sig") as fp:
            fp.write(line)
            fp.flush()


def info(message) -> None:
    debug(message, "info")


def warning(message) -> None:
    debug(message, "warning")


def error(message) -> None:
    debug(message, "error")