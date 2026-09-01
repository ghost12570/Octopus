"""项目版本号读取模块。

从项目根目录的 VERSION 文件读取语义化版本号，供 UI 启动显示与提交流程使用。
读取失败时优雅降级返回 "0.0.0"，绝不抛异常——boot_animation 在主进程启动路径上，
任何异常都会导致程序起不来（与 Common/env_info.py 的降级风格一致）。
"""
from __future__ import annotations

from pathlib import Path

from Common.debug_log import debug

# 项目根目录：本文件位于 Common/ 下，向上一级即为项目根
_ROOT = Path(__file__).resolve().parent.parent
# 版本号文件固定在项目根目录，命名为 VERSION
_VERSION_FILE = _ROOT / "VERSION"
# 兜底版本号：读取失败时返回，避免 UI 启动崩溃
_FALLBACK_VERSION = "0.0.0"

# 模块级缓存：进程内只读一次磁盘，后续直接返回缓存值
_cached_version: str | None = None


def get_version() -> str:
    """返回当前项目版本号字符串（如 "0.7.0"）。

    读取失败（文件缺失 / 格式异常 / IO 错误）时返回兜底值 "0.0.0" 并记录 warning。
    结果在进程内缓存，重复调用不会重复读盘。

    Returns:
        语义化版本号字符串，形如 MAJOR.MINOR.PATCH。
    """
    global _cached_version
    # 已缓存则直接返回，避免重复读盘
    if _cached_version is not None:
        return _cached_version

    try:
        text = _VERSION_FILE.read_text(encoding="utf-8").strip()
        # 格式校验：非空且按 "." 拆分后恰好三段
        parts = text.split(".")
        if not text or len(parts) != 3:
            debug(f"VERSION 文件内容格式异常: {text!r}，降级为 {_FALLBACK_VERSION}", "warning")
            _cached_version = _FALLBACK_VERSION
            return _cached_version
        # 进一步校验每一段都是非负整数
        if not all(part.isdigit() for part in parts):
            debug(f"VERSION 文件内容格式异常: {text!r}，降级为 {_FALLBACK_VERSION}", "warning")
            _cached_version = _FALLBACK_VERSION
            return _cached_version
        # 格式合法，缓存并返回
        _cached_version = text
    except OSError as exc:
        # 文件不存在或读取失败：降级兜底，不让启动崩溃
        debug(f"读取 VERSION 文件失败: {exc}，降级为 {_FALLBACK_VERSION}", "warning")
        _cached_version = _FALLBACK_VERSION
    return _cached_version