"""屏幕截图工具，支持全屏和指定矩形区域截图。"""

import json
from datetime import datetime
from pathlib import Path

from Common.debug_log import debug
from Common.paths import get_user_cwd


def _error(message: str) -> str:
    debug(f"screenshot: {message}", "error")
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def take_screenshot(
    x=None,
    y=None,
    width=None,
    height=None,
    output_path=None,
    overwrite=False,
):
    """截取全屏或由左上角坐标和宽高指定的屏幕区域。

    坐标使用操作系统屏幕坐标；多显示器环境中，位于主屏左侧或上方的
    显示器可能使用负数坐标。
    """
    region_values = (x, y, width, height)
    has_region = any(value is not None for value in region_values)

    if has_region and not all(value is not None for value in region_values):
        return _error("区域截图必须同时提供 x、y、width、height")

    if has_region:
        names = ("x", "y", "width", "height")
        for name, value in zip(names, region_values):
            if isinstance(value, bool) or not isinstance(value, int):
                return _error(f"{name} 必须是整数")
        if width <= 0 or height <= 0:
            return _error("width 和 height 必须大于 0")
        bbox = (x, y, x + width, y + height)
    else:
        bbox = None

    if output_path is not None and (
        not isinstance(output_path, str) or not output_path.strip()
    ):
        return _error("output_path 必须是非空字符串")
    if not isinstance(overwrite, bool):
        return _error("overwrite 必须是布尔值")

    if output_path is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        target = get_user_cwd() / "screenshots" / f"screenshot_{timestamp}.png"
    else:
        target = Path(output_path.strip().strip('"').strip("'")).expanduser()
        if target.suffix == "":
            target = target.with_suffix(".png")
        elif target.suffix.lower() != ".png":
            return _error("output_path 仅支持 .png 格式")

    target = target.resolve()
    if target.exists() and not overwrite:
        return _error(f"输出文件已存在: {target}；如需覆盖请设置 overwrite=true")

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        from PIL import ImageGrab

        image = ImageGrab.grab(bbox=bbox, all_screens=True)
        image.save(target, format="PNG")
    except ImportError:
        return _error("缺少 Pillow，无法截图；请执行 pip install Pillow")
    except (OSError, ValueError) as exc:
        return _error(f"截图失败: {exc}")

    result = {
        "ok": True,
        "path": str(target),
        "width": image.width,
        "height": image.height,
        "region": (
            {"x": x, "y": y, "width": width, "height": height}
            if has_region
            else "full_screen"
        ),
        "message": (
            "截图已保存，系统会在下一轮自动把该图片作为视觉输入发给模型"
            "（需当前模型 capabilities.vision=true）。"
        ),
        "vision_attached": True,
    }
    debug(f"截图成功: {target}, size={image.width}x{image.height}")
    return json.dumps(result, ensure_ascii=False)


def extract_screenshot_path(tool_name: str, tool_result) -> str | None:
    """从 take_screenshot 工具结果中解析出本地 PNG 绝对路径。"""
    if tool_name != "take_screenshot":
        return None

    payload = tool_result
    for _ in range(3):
        if isinstance(payload, str):
            text = payload.strip()
            if not text:
                return None
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                return None
            continue
        if isinstance(payload, dict) and "ok" not in payload and "result" in payload:
            payload = payload.get("result")
            continue
        break

    if not isinstance(payload, dict) or not payload.get("ok"):
        return None
    path = payload.get("path")
    if not isinstance(path, str) or not path.strip():
        return None
    candidate = Path(path.strip()).expanduser()
    try:
        candidate = candidate.resolve()
    except (OSError, RuntimeError):
        return None
    if candidate.is_file() and candidate.suffix.lower() == ".png":
        return str(candidate)
    return None
