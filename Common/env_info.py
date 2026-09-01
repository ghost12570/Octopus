"""电脑环境信息采集模块（注入到 LLM 上下文用）。

纯标准库实现 + 可选 psutil（仅内存项用到）。UI/Agent 两个进程均可调用。
所有采集函数均做优雅降级：任何单项采集失败都返回降级提示文本，绝不抛异常，
避免单个环境项不可用就阻断整个环境注入。
"""
from __future__ import annotations

import os
import platform
import socket
import subprocess
from pathlib import Path

from Common.debug_log import debug
from Common.paths import get_user_cwd


def _collect_os_block() -> str:
    """采集操作系统版本与主机名。纯标准库，必成功。

    主机名获取失败时降级为 "unknown"，不影响整体。
    """
    try:
        host = socket.gethostname()
    except OSError:
        host = "unknown"
    # platform.system()/release() 在各平台均返回字符串，无异常路径。
    return f"操作系统: {platform.system()} {platform.release()}\n主机名: {host}"


def _collect_cpu_mem_block() -> str:
    """采集 CPU 核心数与内存总量。

    CPU 用标准库 os.cpu_count()；内存依赖可选包 psutil，延迟导入：
    - 未安装 psutil：跳过内存行，仅报 CPU（不强制装依赖）。
    - psutil 异常（如权限/不支持）：降级为 "(读取失败)"。
    """
    cpu = os.cpu_count() or "unknown"  # cpu_count() 理论上可能返回 None
    parts = [f"CPU 核心数: {cpu}"]
    try:
        import psutil  # 延迟可选导入，避免模块加载期硬依赖
        mem = psutil.virtual_memory()
        # 字节换算为 GB，保留 1 位小数。
        parts.append(f"内存总量: {mem.total / (1024 ** 3):.1f} GB")
    except ImportError:
        # psutil 未安装：降级提示，不阻断其它环境项。
        parts.append("内存总量: (未安装 psutil，跳过)")
    except Exception as exc:  # noqa: BLE001 - 采集降级，需兜住所有 psutil 异常
        debug(f"psutil 读取内存失败: {exc}", "warning")
        parts.append("内存总量: (读取失败)")
    return "\n".join(parts)


def _collect_python_block() -> str:
    """采集 Python 版本与当前工作目录。纯标准库，必成功。"""
    return f"Python: {platform.python_version()}\n工作目录: {get_user_cwd()}"


def _collect_git_block() -> str:
    """采集 Git 当前分支与短 commit hash。

    通过 subprocess 调用 git 命令而非读 .git 目录（.git 内部格式随 git 版本
    变动，脆弱）。非 Git 仓库 / git 未安装 / 超时等异常均降级为提示文本。
    """
    try:
        # 取当前分支名（HEAD 处于分离状态时返回 "HEAD"）。
        _user_cwd = str(get_user_cwd())
        branch = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=3,
            cwd=_user_cwd,
        ).stdout.strip()
        # 取短 commit hash，便于定位代码版本。
        commit = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=3,
            cwd=_user_cwd,
        ).stdout.strip()
        # 两个都为空通常是 git 不可用或非 Git 仓库。
        if not branch and not commit:
            return "Git: 非 Git 仓库或 git 不可用"
        return f"Git 分支: {branch or 'unknown'}\nGit 提交: {commit or 'unknown'}"
    except (OSError, subprocess.SubprocessError) as exc:
        debug(f"Git 状态采集失败: {exc}", "warning")
        return "Git: (采集失败)"


def collect_environment_info() -> str:
    """组装完整电脑环境信息文本块。

    返回纯文本（不含 <system-reminder> 包裹，由调用方统一包裹）。
    4 个采集块各独立降级，单块失败不影响其余块。
    """
    blocks = [
        _collect_os_block(),
        _collect_cpu_mem_block(),
        _collect_python_block(),
        _collect_git_block(),
    ]
    return "\n".join(blocks)


def collect_geolocation_info() -> str:
    """采集地理位置信息（占位）。

    本次仅留占位实现，返回空串。调用方检测到空串时应跳过该 reminder，
    不注入空的 <system-reminder> 块。后续在此补 IP 定位 / GPS 采集逻辑。
    """
    # TODO: 后续补 IP 定位（如 ip-api.com）或本机 GPS 采集。
    return ""