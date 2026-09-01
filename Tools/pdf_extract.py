"""
PDF 文本抽取工具

与 convert_document（格式转换）互补：本工具只读 PDF 正文/元数据，不生成新文件。
优先 PyMuPDF(fitz)，其次 pypdf，都没有则返回安装指引。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from Common.debug_log import debug

MAX_TEXT_CHARS = 30000


def _error(message: str) -> str:
    debug(f"pdf_extract: {message}", "error")
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def _extract_pymupdf(path: Path, page_from: int, page_to: Optional[int]) -> dict:
    import fitz  # PyMuPDF

    doc = fitz.open(path)
    try:
        n = doc.page_count
        start = max(0, page_from - 1)
        end = n if page_to is None else min(n, page_to)
        if start >= n:
            return {"ok": False, "error": f"page_from 超出范围，总页数 {n}"}
        parts = []
        for i in range(start, end):
            parts.append(f"--- 第 {i + 1} 页 ---\n{doc.load_page(i).get_text('text')}")
        meta = doc.metadata or {}
        text = "\n\n".join(parts)
        truncated = False
        if len(text) > MAX_TEXT_CHARS:
            text = text[:MAX_TEXT_CHARS] + f"\n...[已截断，上限 {MAX_TEXT_CHARS}]"
            truncated = True
        return {
            "ok": True,
            "engine": "pymupdf",
            "path": str(path),
            "pages": n,
            "page_from": start + 1,
            "page_to": end,
            "title": meta.get("title") or "",
            "author": meta.get("author") or "",
            "text": text,
            "truncated": truncated,
        }
    finally:
        doc.close()


def _extract_pypdf(path: Path, page_from: int, page_to: Optional[int]) -> dict:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    n = len(reader.pages)
    start = max(0, page_from - 1)
    end = n if page_to is None else min(n, page_to)
    if start >= n:
        return {"ok": False, "error": f"page_from 超出范围，总页数 {n}"}
    parts = []
    for i in range(start, end):
        parts.append(f"--- 第 {i + 1} 页 ---\n{reader.pages[i].extract_text() or ''}")
    meta = reader.metadata or {}
    text = "\n\n".join(parts)
    truncated = False
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS] + f"\n...[已截断，上限 {MAX_TEXT_CHARS}]"
        truncated = True
    title = getattr(meta, "title", None) or (meta.get("/Title") if isinstance(meta, dict) else "") or ""
    author = getattr(meta, "author", None) or (meta.get("/Author") if isinstance(meta, dict) else "") or ""
    return {
        "ok": True,
        "engine": "pypdf",
        "path": str(path),
        "pages": n,
        "page_from": start + 1,
        "page_to": end,
        "title": str(title),
        "author": str(author),
        "text": text,
        "truncated": truncated,
    }


def pdf_extract(
    path: str,
    page_from: int = 1,
    page_to: Optional[int] = None,
) -> str:
    """提取 PDF 文本。page_from/page_to 为 1-based 闭区间。"""
    if not isinstance(path, str) or not path.strip():
        return _error("path 不能为空")
    file_path = Path(path.strip().strip('"').strip("'")).expanduser()
    if not file_path.is_file():
        return _error(f"文件不存在: {file_path}")
    if file_path.suffix.lower() != ".pdf":
        return _error("仅支持 .pdf 文件")

    try:
        page_from = int(page_from)
    except (TypeError, ValueError):
        return _error("page_from 必须是整数")
    if page_from < 1:
        return _error("page_from 必须 >= 1")

    if page_to is not None:
        try:
            page_to = int(page_to)
        except (TypeError, ValueError):
            return _error("page_to 必须是整数")
        if page_to < page_from:
            return _error("page_to 必须 >= page_from")

    errors = []
    try:
        result = _extract_pymupdf(file_path, page_from, page_to)
        return json.dumps(result, ensure_ascii=False)
    except ImportError:
        errors.append("未安装 PyMuPDF（pip install pymupdf）")
    except Exception as e:
        errors.append(f"PyMuPDF 失败: {e}")

    try:
        result = _extract_pypdf(file_path, page_from, page_to)
        return json.dumps(result, ensure_ascii=False)
    except ImportError:
        errors.append("未安装 pypdf（pip install pypdf）")
    except Exception as e:
        errors.append(f"pypdf 失败: {e}")

    return _error(
        "无法抽取 PDF。请安装其一: pip install pymupdf  或  pip install pypdf。详情: "
        + " | ".join(errors)
    )