"""Document parser — extract text from Word, PDF, Email, and plain text files.

Preserves table structures as Markdown tables so the LLM can interpret them.
"""
from __future__ import annotations

import email
import os
from pathlib import Path
from typing import Optional


def _parse_page_range(spec: str) -> tuple:
    """Parse 'file.pdf[1-50,60-80]' into (path, page_set_or_None)."""
    import re
    m = re.match(r'^(.+?)\[([0-9,\-\s]+)\]$', str(spec).strip())
    if not m:
        return str(spec).strip(), None
    path_str = m.group(1).strip()
    range_str = m.group(2)
    pages = set()
    for part in range_str.split(","):
        part = part.strip()
        if "-" in part:
            lo, hi = part.split("-", 1)
            for p in range(int(lo.strip()), int(hi.strip()) + 1):
                pages.add(p)
        elif part.isdigit():
            pages.add(int(part))
    return path_str, pages if pages else None


def parse_document(file_path: str | Path) -> str:
    """Parse a document and return its text content.

    Page range support:
      - PDF: ``file.pdf[1-50]`` / ``file.pdf[10-30,45-80]`` (always accurate
        because pdfplumber reads physical page objects).
      - DOCX/DOC: ``file.docx[1-50]`` (best-effort; relies on Word's
        ``lastRenderedPageBreak`` markers and user-inserted hard
        ``<w:br w:type="page"/>`` breaks. Files never opened in Word may
        lack soft-pagination markers — in that case the whole document is
        treated as page 1 and the filter silently degrades to "full
        document". Always errs on the side of returning content.)
      - .eml / .msg / .txt / .md: page range silently ignored (these
        formats have no page concept; full-document parse is fast enough).

    Supported formats: .pdf, .docx, .doc, .eml, .msg, .txt, .md
    """
    path_str, page_range = _parse_page_range(str(file_path))
    path = Path(path_str)
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")

    ext = path.suffix.lower()
    parsers = {
        ".pdf": _parse_pdf,
        ".docx": _parse_docx,
        ".doc": _parse_docx,
        ".eml": _parse_eml,
        ".msg": _parse_msg,
        ".txt": _parse_txt,
        ".md": _parse_txt,
    }

    parser = parsers.get(ext)
    if parser is None:
        raise ValueError(
            f"Unsupported file format: {ext}. "
            f"Supported: {', '.join(parsers.keys())}"
        )

    if ext == ".pdf" and page_range:
        return _parse_pdf(path, page_range=page_range)
    if ext in (".docx", ".doc") and page_range:
        return _parse_docx(path, page_range=page_range)
    return parser(path)


def _parse_pdf(path: Path, page_range: set = None) -> str:
    """Extract text from PDF. If page_range is given, only those pages are parsed."""
    try:
        import pdfplumber
    except ImportError:
        raise ImportError(
            "pdfplumber is required for PDF parsing. "
            "Install with: pip install pdfplumber"
        )

    import logging
    _log = logging.getLogger("timesync.doc_parser")

    pages_text: list[str] = []
    try:
        with pdfplumber.open(str(path)) as pdf:
            total = len(pdf.pages)
            if page_range:
                _log.info("PDF page range filter: %d pages selected out of %d", len([p for p in page_range if p <= total]), total)
            for i, page in enumerate(pdf.pages, 1):
                if page_range and i not in page_range:
                    continue
                text_parts: list[str] = []

                try:
                    tables = page.extract_tables()
                    if tables:
                        for table in tables:
                            md_table = _table_to_markdown(table)
                            if md_table:
                                text_parts.append(md_table)
                except Exception as e:
                    _log.debug("Page %d: table extraction failed, skipping: %s", i, e)

                try:
                    page_text = page.extract_text()
                    if page_text:
                        text_parts.append(page_text)
                except Exception as e:
                    _log.debug("Page %d: text extraction failed, skipping: %s", i, e)

                if text_parts:
                    pages_text.append(
                        f"--- Page {i} ---\n" + "\n\n".join(text_parts)
                    )
    except Exception as e:
        _log.error("PDF parsing failed: %s. Returning partial content.", e)

    return "\n\n".join(pages_text)


_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_W_LAST_RENDERED_PAGE_BREAK = f"{_W_NS}lastRenderedPageBreak"
_W_BR = f"{_W_NS}br"
_W_TYPE = f"{_W_NS}type"


def _docx_count_page_breaks(elem) -> int:
    """Count page-break markers anywhere inside an element subtree.

    Two kinds counted:
      - ``<w:lastRenderedPageBreak/>``: Word's auto-pagination memory,
        emitted whenever Word last saved the file. Approximate (depends
        on font/page-size used at last save) but usually within 1-2 pages
        of the visual page. Files saved by LibreOffice / pandoc may be
        missing these markers entirely.
      - ``<w:br w:type="page"/>``: hard page break (Ctrl+Enter). Always
        accurate because the user inserted it explicitly.
    """
    count = 0
    for child in elem.iter():
        if child.tag == _W_LAST_RENDERED_PAGE_BREAK:
            count += 1
        elif child.tag == _W_BR and child.get(_W_TYPE) == "page":
            count += 1
    return count


def _parse_docx(path: Path, page_range: set = None) -> str:
    """Extract text from Word .docx including tables, optionally
    filtered to ``page_range``.

    Page numbering rule: scan body elements top-to-bottom, starting on
    page 1; any element containing a page break increments the page
    counter for the **next** element (heuristic — matches Word's mental
    model that ``lastRenderedPageBreak`` "marks the end of the previous
    page", though in the file it physically lives at the start of the
    next-page run).

    With no page-break markers in the file at all (LibreOffice exports
    sometimes), the whole doc lands on page 1 and any page filter
    degrades to "full document" — never empty output.
    """
    try:
        import docx
    except ImportError:
        raise ImportError(
            "python-docx is required for Word parsing. "
            "Install with: pip install python-docx"
        )

    import logging
    _log = logging.getLogger("timesync.doc_parser")

    doc = docx.Document(str(path))

    # Pass 1: assign every body element a page number based on cumulative
    # break count seen *before* it (so the first element is page 1).
    body_elements = list(doc.element.body)
    page_of: dict = {}
    cur = 1
    for elem in body_elements:
        page_of[id(elem)] = cur
        cur += _docx_count_page_breaks(elem)

    total_pages = cur
    # Degrade to full-document when the file has no page-break markers
    # at all (often the case for LibreOffice/pandoc exports). We could
    # raise/return-empty, but the LLM extractor will already complain
    # about empty input — better to surface *some* content + a warning
    # so the user has something to look at and can manually narrow down.
    if page_range and total_pages == 1:
        _log.warning(
            "DOCX %s contains no page-break markers — file likely "
            "saved by LibreOffice/pandoc; page filter %s degrades to "
            "full-document parse.",
            path.name, sorted(page_range),
        )
        page_range = None
    elif page_range:
        kept = sum(1 for e in body_elements if page_of[id(e)] in page_range)
        _log.info(
            "DOCX page filter: %d body element(s) on %d page(s) selected (total ~%d page(s))",
            kept, len(page_range), total_pages,
        )

    # Pass 2: emit text, skipping elements whose page is filtered out.
    parts: list[str] = []
    for element in body_elements:
        if page_range and page_of[id(element)] not in page_range:
            continue
        tag = element.tag.split("}")[-1] if "}" in element.tag else element.tag

        if tag == "p":
            for para in doc.paragraphs:
                if para._element is element:
                    text = para.text.strip()
                    if text:
                        parts.append(text)
                    break

        elif tag == "tbl":
            for table in doc.tables:
                if table._tbl is element:
                    rows = []
                    for row in table.rows:
                        cells = [cell.text.strip() for cell in row.cells]
                        rows.append(cells)
                    md = _table_to_markdown(rows)
                    if md:
                        parts.append(md)
                    break

    return "\n\n".join(parts)


def _parse_eml(path: Path) -> str:
    """Extract text from .eml email file."""
    raw = path.read_bytes()
    msg = email.message_from_bytes(raw)
    parts: list[str] = []

    subject = msg.get("Subject", "")
    if subject:
        parts.append(f"Subject: {subject}")
    sender = msg.get("From", "")
    if sender:
        parts.append(f"From: {sender}")
    date = msg.get("Date", "")
    if date:
        parts.append(f"Date: {date}")

    parts.append("")

    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == "text/plain":
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    parts.append(payload.decode(charset, errors="replace"))
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            parts.append(payload.decode(charset, errors="replace"))

    return "\n".join(parts)


def _parse_msg(path: Path) -> str:
    """Extract text from Outlook .msg file."""
    try:
        import extract_msg
    except ImportError:
        raise ImportError(
            "extract-msg is required for .msg parsing. "
            "Install with: pip install extract-msg"
        )

    msg = extract_msg.Message(str(path))
    parts: list[str] = []

    if msg.subject:
        parts.append(f"Subject: {msg.subject}")
    if msg.sender:
        parts.append(f"From: {msg.sender}")
    if msg.date:
        parts.append(f"Date: {msg.date}")

    parts.append("")

    if msg.body:
        parts.append(msg.body)

    msg.close()
    return "\n".join(parts)


def _parse_txt(path: Path) -> str:
    """Read plain text file."""
    for enc in ("utf-8", "gbk", "gb2312", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def _table_to_markdown(rows: list[list[Optional[str]]]) -> str:
    """Convert a list of rows (each a list of cell strings) to Markdown table."""
    if not rows or len(rows) < 1:
        return ""

    clean_rows = []
    for row in rows:
        clean_rows.append([
            (cell or "").replace("\n", " ").strip()
            for cell in row
        ])

    if not any(any(c for c in row) for row in clean_rows):
        return ""

    col_count = max(len(r) for r in clean_rows)
    for row in clean_rows:
        while len(row) < col_count:
            row.append("")

    header = clean_rows[0]
    separator = ["---"] * col_count
    body = clean_rows[1:]

    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(separator) + " |",
    ]
    for row in body:
        lines.append("| " + " | ".join(row) + " |")

    return "\n".join(lines)