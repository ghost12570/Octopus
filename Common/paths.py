"""路径解析辅助：区分「安装目录」与「用户工作目录」。

Octopus 经 octopus.bat 全局启动时，bat 会 ``cd /d %~dp0`` 切到安装目录，
以便用相对路径定位自带资源（config/、Skill/ 等）。但用户实际调用 octopus
的目录（例如 PowerShell 的当前路径）才是 LLM 应感知的「工作目录」——LLM
的文件操作（edit / rename / delete / 读图等）都应基于该目录。

bat 在 cd 之前把调用者目录写入环境变量 ``OCTOPUS_USER_CWD``；本模块统一读取，
未设置时回退 ``Path.cwd()``，保证非 bat 启动（如直接 ``python main.py``）行为
不变。多进程（UI / Agent）经环境变量继承拿到同一值，跨进程一致。
"""
from __future__ import annotations

import os
from pathlib import Path

# 承载用户调用目录的环境变量名（由 octopus.bat 在 cd 前写入）。
_ENV_USER_CWD = "OCTOPUS_USER_CWD"


def get_user_cwd() -> Path:
    """返回用户调用目录：优先环境变量，否则回退当前工作目录。

    环境变量值解析失败或指向不存在的路径时回退 ``Path.cwd()``，避免脏值
    导致后续文件操作全部落空。
    """
    raw = os.environ.get(_ENV_USER_CWD)
    if raw:
        try:
            p = Path(raw).expanduser().resolve()
            if p.exists():
                return p
        except (OSError, RuntimeError, ValueError):
            pass
    return Path.cwd()