"""从系统剪贴板读取图片并落盘为本地文件。"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from typing import Any

from Common.image_message import resolve_existing_image
from Common.debug_log import debug

CLIPBOARD_DIR = Path("tmp") / "clipboard"


def _save_pil_image(image: Any, out_path: Path) -> Path | None:
    try:
        if image.mode not in {"RGB", "RGBA"}:
            image = image.convert(
                "RGBA" if "A" in image.getbands() else "RGB"
            )
        image.save(out_path, format="PNG", optimize=True)
        return out_path.resolve()
    except Exception as exc:
        debug(f"保存剪贴板图片失败: {exc}", "warning")
        return None


def _grab_via_pillow() -> Any:
    try:
        from PIL import ImageGrab
    except ImportError:
        debug("剪贴板读图失败: 未安装 Pillow", "warning")
        return None
    try:
        return ImageGrab.grabclipboard()
    except Exception as exc:
        debug(f"Pillow 读取剪贴板失败: {exc}", "warning")
        return None


def _grab_via_win32() -> Any:
    """Pillow 失败时，直接读 Windows CF_DIB / PNG 剪贴板。"""
    try:
        import ctypes
        from ctypes import wintypes

        from PIL import Image
    except ImportError:
        return None

    CF_DIB = 8

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterClipboardFormatW.restype = wintypes.UINT
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.restype = ctypes.c_size_t

    if not user32.OpenClipboard(None):
        return None
    try:
        png_fmt = user32.RegisterClipboardFormatW("PNG")
        handle = None
        fmt_used = None
        if png_fmt and user32.IsClipboardFormatAvailable(png_fmt):
            handle = user32.GetClipboardData(png_fmt)
            fmt_used = "PNG"
        elif user32.IsClipboardFormatAvailable(CF_DIB):
            handle = user32.GetClipboardData(CF_DIB)
            fmt_used = "DIB"
        if not handle:
            return None

        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            size = int(kernel32.GlobalSize(handle))
            raw = ctypes.string_at(ptr, size)
        finally:
            kernel32.GlobalUnlock(handle)

        if fmt_used == "PNG":
            return Image.open(io.BytesIO(raw))
        # CF_DIB: BITMAPINFOHEADER + pixels → 拼成 BMP 文件头给 Pillow。
        if len(raw) < 40:
            return None
        header_size = int.from_bytes(raw[0:4], "little")
        file_size = 14 + len(raw)
        bmp = (
            b"BM"
            + file_size.to_bytes(4, "little")
            + (0).to_bytes(4, "little")
            + (14 + header_size).to_bytes(4, "little")
            + raw
        )
        return Image.open(io.BytesIO(bmp))
    except Exception as exc:
        debug(f"Win32 读取剪贴板失败: {exc}", "warning")
        return None
    finally:
        user32.CloseClipboard()


def save_clipboard_image(dest_dir: Path | None = None) -> Path | None:
    """若剪贴板含图片（或图片文件路径），保存并返回绝对路径；否则返回 None。"""
    try:
        from PIL import Image
    except ImportError:
        debug("剪贴板读图失败: 未安装 Pillow", "warning")
        return None

    data: Any = _grab_via_pillow()
    if data is None:
        data = _grab_via_win32()

    if data is None:
        return None

    # 资源管理器复制的文件列表：优先取已存在的图片路径。
    if isinstance(data, (list, tuple)):
        for item in data:
            resolved = resolve_existing_image(item)
            if resolved is not None:
                return resolved
        return None

    if not isinstance(data, Image.Image):
        return None

    out_dir = Path(dest_dir) if dest_dir is not None else CLIPBOARD_DIR
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        debug(f"创建剪贴板目录失败: {exc}", "warning")
        return None

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out_path = out_dir / f"clipboard_{stamp}.png"
    return _save_pil_image(data, out_path)


def clipboard_has_image() -> bool:
    """快速判断剪贴板是否可能含图（不落盘）。"""
    data = _grab_via_pillow()
    if data is None:
        data = _grab_via_win32()
    if data is None:
        return False
    if isinstance(data, (list, tuple)):
        return any(resolve_existing_image(item) is not None for item in data)
    try:
        from PIL import Image
    except ImportError:
        return False
    return isinstance(data, Image.Image)