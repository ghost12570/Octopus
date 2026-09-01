"""
图片 OCR 文字识别工具

与 take_screenshot（只截图）互补：把图片/截图中的文字提取出来供 LLM 阅读。
优先 pytesseract + Pillow；也可回退到 RapidOCR（若已安装）。
适合验证 UI 文案、读取验证码以外的界面文字、扫描件数字化等。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from Common.debug_log import debug

MAX_TEXT_CHARS = 20000
SUPPORTED_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


def _error(message: str) -> str:
    debug(f"ocr_image: {message}", "error")
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def _ocr_tesseract(path: Path, lang: str) -> dict:
    from PIL import Image
    import pytesseract

    img = Image.open(path)
    text = pytesseract.image_to_string(img, lang=lang or "eng")
    return {"engine": "pytesseract", "text": text, "width": img.width, "height": img.height}


def _ocr_rapid(path: Path) -> dict:
    from rapidocr_onnxruntime import RapidOCR
    from PIL import Image

    ocr = RapidOCR()
    result, _ = ocr(str(path))
    lines = []
    if result:
        for item in result:
            # item: [box, text, score]
            if len(item) >= 2:
                lines.append(str(item[1]))
    img = Image.open(path)
    return {
        "engine": "rapidocr",
        "text": "\n".join(lines),
        "width": img.width,
        "height": img.height,
    }


def ocr_image(
    path: str,
    lang: str = "eng",
    engine: str = "auto",
) -> str:
    """
    从图片提取文字。

    lang: tesseract 语言包，如 eng / chi_sim / eng+chi_sim
    engine: auto | tesseract | rapidocr
    """
    if not isinstance(path, str) or not path.strip():
        return _error("path 不能为空")
    file_path = Path(path.strip().strip('"').strip("'")).expanduser()
    if not file_path.is_file():
        return _error(f"文件不存在: {file_path}")
    if file_path.suffix.lower() not in SUPPORTED_EXT:
        return _error(f"不支持的格式: {file_path.suffix}，支持: {sorted(SUPPORTED_EXT)}")

    engine = (engine or "auto").strip().lower()
    if engine not in {"auto", "tesseract", "rapidocr"}:
        return _error("engine 必须是 auto/tesseract/rapidocr")

    lang = (lang or "eng").strip()
    errors = []

    order = []
    if engine == "tesseract":
        order = ["tesseract"]
    elif engine == "rapidocr":
        order = ["rapidocr"]
    else:
        order = ["tesseract", "rapidocr"]

    for eng in order:
        try:
            if eng == "tesseract":
                result = _ocr_tesseract(file_path, lang)
            else:
                result = _ocr_rapid(file_path)
            text = (result.get("text") or "").strip()
            truncated = False
            if len(text) > MAX_TEXT_CHARS:
                text = text[:MAX_TEXT_CHARS] + "\n...[已截断]"
                truncated = True
            return json.dumps(
                {
                    "ok": True,
                    "path": str(file_path),
                    "engine": result["engine"],
                    "lang": lang if result["engine"] == "pytesseract" else "auto",
                    "width": result["width"],
                    "height": result["height"],
                    "text": text,
                    "truncated": truncated,
                    "char_count": len(text),
                },
                ensure_ascii=False,
            )
        except ImportError as e:
            errors.append(f"{eng} 未安装: {e}")
        except Exception as e:
            errors.append(f"{eng} 失败: {e}")

    return _error(
        "OCR 失败。可选安装:\n"
        "  1) pip install pytesseract pillow  并安装 Tesseract-OCR 程序\n"
        "  2) pip install rapidocr-onnxruntime pillow\n"
        "详情: " + " | ".join(errors)
    )