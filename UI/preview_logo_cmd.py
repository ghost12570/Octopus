# -*- coding: utf-8 -*-
"""在 Windows CMD/Windows Terminal 中预览 PNG 图片。

示例：
    python preview_logo_cmd.py
    python preview_logo_cmd.py --width 72 --animate
    python preview_logo_cmd.py logo/V4.png --background black
"""

from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import sys
import time
from pathlib import Path

from PIL import Image, ImageChops

RESET = "\x1b[0m"
DEFAULT_IMAGE = Path(__file__).resolve().parent / "logo" / "V4.png"
TEXT_COLORS = {
    "cyan": (76, 201, 240),
    "blue": (96, 165, 250),
    "orange": (255, 166, 64),
    "white": (235, 241, 248),
    "grandma-gray": (174, 184, 198),  # 奶奶灰：略带蓝调的高级灰
    "silver": (203, 213, 225),        # 银灰
    "warm-gray": (190, 181, 171),     # 暖灰
    "cream": (255, 232, 194),         # 奶油白
    "mint": (110, 231, 183),          # 薄荷绿
    "lavender": (196, 181, 253),      # 薰衣草紫
    "pink": (249, 168, 212),          # 樱花粉
    "gold": (250, 204, 21),           # 金色
}

# 2×2 像素到 Unicode 象限字符。相比半块字符，横向分辨率提高一倍。
QUADRANTS = {
    0x0: " ", 0x1: "▗", 0x2: "▖", 0x3: "▄",
    0x4: "▝", 0x5: "▐", 0x6: "▞", 0x7: "▟",
    0x8: "▘", 0x9: "▚", 0xA: "▌", 0xB: "▙",
    0xC: "▀", 0xD: "▜", 0xE: "▛", 0xF: "█",
}


def enable_windows_ansi() -> None:
    """启用 Windows 控制台 ANSI/UTF-8 输出。"""
    if sys.platform != "win32":
        return

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
    mode = ctypes.c_uint32()
    if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    kernel32.SetConsoleOutputCP(65001)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def detect_background(image: Image.Image) -> tuple[int, int, int]:
    """根据四角像素自动推断图片背景色。"""
    rgb = image.convert("RGB")
    width, height = rgb.size
    corners = [
        rgb.getpixel((0, 0)),
        rgb.getpixel((width - 1, 0)),
        rgb.getpixel((0, height - 1)),
        rgb.getpixel((width - 1, height - 1)),
    ]
    return tuple(sorted(channel)[len(channel) // 2] for channel in zip(*corners))


def crop_background(image: Image.Image, background: tuple[int, int, int]) -> Image.Image:
    """去除与背景接近的外围空白，保留少量边距。"""
    rgb = image.convert("RGB")
    bg = Image.new("RGB", rgb.size, background)
    diff = ImageChops.difference(rgb, bg).convert("L")
    # 忽略 JPEG/缩放产生的微小色差。
    mask = diff.point(lambda value: 255 if value > 12 else 0)
    box = mask.getbbox()
    if box is None:
        return image

    padding = max(2, min(image.size) // 100)
    left, top, right, bottom = box
    return image.crop(
        (
            max(0, left - padding),
            max(0, top - padding),
            min(image.width, right + padding),
            min(image.height, bottom + padding),
        )
    )


def add_letter_spacing(
    image: Image.Image,
    background: tuple[int, int, int],
    output_width: int,
    spacing: float = 0.5,
    letter_count: int = 7,
) -> Image.Image:
    """在字母低密度边界处插入空白，spacing 单位为终端字符宽度。"""
    if spacing <= 0 or letter_count <= 1:
        return image

    rgba = image.convert("RGBA")
    rgb = rgba.convert("RGB")
    width, height = rgb.size
    density: list[int] = []
    for x in range(width):
        density.append(
            sum(
                max(
                    abs(rgb.getpixel((x, y))[channel] - background[channel])
                    for channel in range(3)
                )
                > 48
                for y in range(height)
            )
        )

    # 每个理论边界附近搜索笔画最少的位置，避免直接切断字符主体。
    search_radius = max(4, round(width / letter_count * 0.24))
    boundaries: list[int] = []
    for index in range(1, letter_count):
        expected = round(index * width / letter_count)
        start = max(1, expected - search_radius)
        end = min(width - 1, expected + search_radius)
        boundary = min(range(start, end + 1), key=lambda x: (density[x], abs(x - expected)))
        boundaries.append(boundary)

    # 半个字符在原图中约为 5 px；按目标宽度动态换算以保持视觉一致。
    gap_pixels = max(1, round(width / max(1, output_width) * spacing))
    result = Image.new(
        "RGBA",
        (width + gap_pixels * len(boundaries), height),
        (*background, 255),
    )
    source_left = 0
    target_left = 0
    for boundary in [*boundaries, width]:
        segment = rgba.crop((source_left, 0, boundary, height))
        result.alpha_composite(segment, (target_left, 0))
        target_left += segment.width
        if boundary != width:
            target_left += gap_pixels
        source_left = boundary
    return result


def composite_image(
    image: Image.Image, background: tuple[int, int, int]
) -> Image.Image:
    """将透明像素合成到指定背景，避免透明边缘出现杂色。"""
    rgba = image.convert("RGBA")
    canvas = Image.new("RGBA", rgba.size, (*background, 255))
    canvas.alpha_composite(rgba)
    return canvas.convert("RGB")


def color_escape(foreground: tuple[int, int, int], background: tuple[int, int, int]) -> str:
    fr, fg, fb = foreground
    br, bg, bb = background
    return f"\x1b[38;2;{fr};{fg};{fb}m\x1b[48;2;{br};{bg};{bb}m"


def foreground_escape(color: tuple[int, int, int]) -> str:
    red, green, blue = color
    return f"\x1b[38;2;{red};{green};{blue}m"


def render_rows(
    image: Image.Image,
    width: int,
    transparent_color: tuple[int, int, int] | None = None,
    text_color: tuple[int, int, int] = TEXT_COLORS["cyan"],
    accent_color: tuple[int, int, int] | None = None,
) -> list[str]:
    """使用 2×2 象限字符渲染，提升曲线和斜线的清晰度。"""
    pixel_width = width * 2
    # CMD 字符单元格约为 1:2。横向虽然进行 2 倍采样，但物理宽度不变，
    # 因此高度仍按终端字符宽度计算，避免 Logo 被纵向拉伸两倍。
    pixel_height = max(2, round(image.height * width / image.width))
    if pixel_height % 2:
        pixel_height += 1

    resized = image.convert("RGBA").resize(
        (pixel_width, pixel_height), Image.Resampling.LANCZOS
    )
    pixels = resized.load()
    rows: list[str] = []

    def sample(x: int, y: int) -> tuple[int, int, int] | None:
        red, green, blue, alpha = pixels[x, y]
        if alpha < 24:
            return None
        if transparent_color is not None:
            distance = max(
                abs(red - transparent_color[0]),
                abs(green - transparent_color[1]),
                abs(blue - transparent_color[2]),
            )
            # 较高阈值会彻底去掉原白底抗锯齿产生的浅灰色光晕。
            if distance <= 48:
                return None

        # 原图的黑/灰文字在深色终端中不可见；统一映射为高亮主题色。
        spread = max(red, green, blue) - min(red, green, blue)
        if spread < 42 or (red < 105 and green < 105 and blue < 105):
            # 默认点亮第 3、5 个字母（t、p），形成均衡的三色视觉节奏。
            letter_index = min(6, x * 7 // max(1, pixel_width))
            if accent_color is not None and letter_index in (2, 4):
                return accent_color
            return text_color

        # 保留橙色等彩色细节，并稍微提升饱和度，避免缩放后发灰。
        low = min(red, green, blue)
        if low > 0:
            red, green, blue = (
                min(255, red + (red - low) // 3),
                min(255, green + (green - low) // 3),
                min(255, blue + (blue - low) // 3),
            )
        return red, green, blue

    for y in range(0, pixel_height, 2):
        chunks: list[str] = []
        previous_style = ""
        for x in range(width):
            samples = (
                sample(x * 2, y),
                sample(x * 2 + 1, y),
                sample(x * 2, y + 1),
                sample(x * 2 + 1, y + 1),
            )
            mask = sum(bit for bit, color in zip((8, 4, 2, 1), samples) if color)
            active = [color for color in samples if color is not None]
            if not active:
                style = RESET
            else:
                color = tuple(
                    round(sum(pixel[channel] for pixel in active) / len(active))
                    for channel in range(3)
                )
                style = RESET + foreground_escape(color)
            character = QUADRANTS[mask]

            if style != previous_style:
                chunks.append(style)
                previous_style = style
            chunks.append(character)
        chunks.append(RESET)
        rows.append("".join(chunks))
    return rows


def show_logo(
    image_path: Path,
    width: int | None,
    background_name: str,
    text_color_name: str,
    accent_color_name: str,
    letter_spacing: float,
    animate: bool,
    delay: float,
) -> None:
    enable_windows_ansi()
    if not image_path.is_file():
        raise FileNotFoundError(f"找不到图片：{image_path}")

    terminal_width = shutil.get_terminal_size(fallback=(100, 30)).columns
    render_width = width or min(76, max(20, terminal_width - 4))
    render_width = max(10, min(render_width, max(10, terminal_width - 1)))

    with Image.open(image_path) as source:
        inferred = detect_background(source)
        cropped = crop_background(source, inferred)
        cropped = add_letter_spacing(cropped, inferred, render_width, letter_spacing)
        if background_name == "auto":
            image = cropped.convert("RGBA")
            transparent_color = inferred
        else:
            background = {
                "black": (0, 0, 0),
                "white": (255, 255, 255),
            }[background_name]
            image = composite_image(cropped, background)
            transparent_color = None

    rows = render_rows(
        image,
        render_width,
        transparent_color,
        TEXT_COLORS[text_color_name],
        None if accent_color_name == "none" else TEXT_COLORS[accent_color_name],
    )
    left_padding = " " * max(0, (terminal_width - render_width) // 2)

    print()
    for row in rows:
        print(left_padding + row)
        if animate:
            time.sleep(delay)
    print(RESET)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="在 CMD 中以真彩色字符显示 PNG 图片")
    parser.add_argument("image", nargs="?", type=Path, default=DEFAULT_IMAGE, help="PNG 图片路径")
    parser.add_argument("-w", "--width", type=int, help="输出宽度（字符数），默认自动适配")
    parser.add_argument(
        "-b",
        "--background",
        choices=("auto", "black", "white"),
        default="auto",
        help="背景模式；auto 使用终端原背景（默认：auto）",
    )
    parser.add_argument(
        "-c",
        "--text-color",
        choices=tuple(TEXT_COLORS),
        default="cyan",
        help=(
            "文字颜色：cyan 青蓝、blue 蓝、orange 橙、white 白、"
            "grandma-gray 奶奶灰、silver 银灰、warm-gray 暖灰、"
            "cream 奶油白、mint 薄荷绿、lavender 薰衣草紫、"
            "pink 樱花粉、gold 金色（默认：cyan）"
        ),
    )
    parser.add_argument(
        "--accent-color",
        choices=("none", *TEXT_COLORS),
        default="lavender",
        help="第 3、5 个字母的强调色；none 表示关闭（默认：lavender）",
    )
    parser.add_argument(
        "--letter-spacing",
        type=float,
        default=0.5,
        help="额外字间距，单位为终端字符宽度；0 表示关闭（默认：0.5）",
    )
    parser.add_argument("-a", "--animate", action="store_true", help="逐行显示图片")
    parser.add_argument("--delay", type=float, default=0.025, help="动画每行延迟秒数")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        show_logo(
            args.image.resolve(),
            args.width,
            args.background,
            args.text_color,
            args.accent_color,
            max(0, args.letter_spacing),
            args.animate,
            max(0, args.delay),
        )
    except (FileNotFoundError, OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())