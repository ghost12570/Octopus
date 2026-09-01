# -*- coding: utf-8 -*-
"""Octopus 启动动画：V4.png 透明背景真彩色象限字符渲染。"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from rich.align import Align
from rich.console import Console
from rich.text import Text

from Common.version import get_version
from UI.preview_logo_cmd import (
    TEXT_COLORS,
    add_letter_spacing,
    crop_background,
    detect_background,
    render_rows,
)

_ROOT = Path(__file__).resolve().parent.parent
LOGO_PATH = _ROOT / "logo" / "V4.png"
ICON_PATH = _ROOT / "logo" / "octopus.ico"

LOGO_WIDTH = 76
LOGO_COLOR = TEXT_COLORS["cyan"]
LOGO_ACCENT_COLOR = TEXT_COLORS["mint"]
LOGO_LETTER_SPACING = 0.5
GRAY_DIM = "#5A5A5A"
ORANGE = "#FFA500"


def _set_console_icon() -> None:
    """通过 Win32 API 设置控制台窗口图标。"""
    if sys.platform != "win32" or not ICON_PATH.is_file():
        return
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if not hwnd:
            return
        hicon_big = user32.LoadImageW(0, str(ICON_PATH), 1, 0, 0, 0x0010)
        hicon_small = user32.LoadImageW(0, str(ICON_PATH), 1, 16, 16, 0x0010)
        if hicon_big:
            user32.SendMessageW(hwnd, 0x0080, 1, hicon_big)
        if hicon_small:
            user32.SendMessageW(hwnd, 0x0080, 0, hicon_small)
    except Exception:
        pass


def _enable_windows_terminal() -> None:
    """启用 Windows 控制台 UTF-8、ANSI 真彩色、标题和图标。"""
    if sys.platform == "win32":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-11)
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)
            kernel32.SetConsoleOutputCP(65001)
            kernel32.SetConsoleTitleW(f"Octopus v{get_version()}")
            _set_console_icon()
        except Exception:
            pass

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _make_console(console=None) -> Console:
    _enable_windows_terminal()
    if console is not None:
        return console
    return Console(
        force_terminal=True,
        legacy_windows=False,
        color_system="truecolor",
        highlight=False,
    )


def _load_logo(console: Console) -> list[Align]:
    """按预览确认的青蓝＋薄荷绿方案生成居中的 Logo 行。"""
    from PIL import Image

    if not LOGO_PATH.is_file():
        raise FileNotFoundError(f"logo not found: {LOGO_PATH}")

    with Image.open(LOGO_PATH) as source:
        background = detect_background(source)
        image = crop_background(source, background).convert("RGBA")

    terminal_width = console.size.width or 100
    width = max(10, min(LOGO_WIDTH, max(10, terminal_width - 1)))
    image = add_letter_spacing(
        image,
        background,
        width,
        LOGO_LETTER_SPACING,
    )
    ansi_rows = render_rows(
        image,
        width,
        background,
        LOGO_COLOR,
        LOGO_ACCENT_COLOR,
    )
    return [Align.center(Text.from_ansi(row)) for row in ansi_rows]


def _reveal_logo(console: Console, lines: list[Align], step: float, hold: float) -> None:
    """逐行显示 Logo，避免 Windows 控制台全屏重绘闪烁。"""
    console.print()
    for row in lines:
        console.print(row)
        time.sleep(step)

    tag = Text()
    tag.append("Octopus", style=f"bold {ORANGE}")
    tag.append("  V", style=GRAY_DIM)
    tag.append(get_version(), style=f"bold {ORANGE}")
    tag.append("  ·  Welcome back!", style=GRAY_DIM)
    console.print()
    console.print(Align.center(tag))
    time.sleep(hold)
    console.print()


def _fallback_logo(console: Console) -> list[Align]:
    """logo/V4.png 缺失时的纯文本回退，保证主流程不被装饰资源阻塞。"""
    text = Text()
    text.append("O C T O P U S", style=f"bold {LOGO_COLOR}")
    return [Align.center(text)]


def boot_animation(console=None, total=None) -> None:
    """展示 V4.png Logo；保留原有调用接口。

    logo 资源缺失时走 _fallback_logo 输出纯文字版，不阻塞主流程启动。
    """
    console = _make_console(console)
    try:
        logo_lines = _load_logo(console)
    except FileNotFoundError as e:
        console.print(f"[{GRAY_DIM}][boot_animation] {e} -- using text fallback[/{GRAY_DIM}]")
        logo_lines = _fallback_logo(console)
    reveal_step = 0.04 if total is None else (total * 0.65) / max(1, len(logo_lines))
    hold = 0.8 if total is None else total * 0.35
    _reveal_logo(console, logo_lines, reveal_step, hold)


if __name__ == "__main__":
    boot_animation()