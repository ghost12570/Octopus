"""PDF、Word、Markdown、PowerPoint 本地文件转换工具。"""

from __future__ import annotations

from contextlib import contextmanager
import json
import logging
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence


SUPPORTED_INPUTS = {
    ".pdf": "pdf",
    ".doc": "word",
    ".docx": "word",
    ".md": "markdown",
    ".markdown": "markdown",
    ".ppt": "ppt",
    ".pptx": "ppt",
}
OUTPUT_ALIASES = {
    "pdf": ("pdf", ".pdf"),
    "word": ("word", ".docx"),
    "doc": ("word", ".docx"),
    "docx": ("word", ".docx"),
    "markdown": ("markdown", ".md"),
    "md": ("markdown", ".md"),
    "ppt": ("ppt", ".pptx"),
    "pptx": ("ppt", ".pptx"),
    "powerpoint": ("ppt", ".pptx"),
}
MODERN_EXTENSIONS = {"word": ".docx", "ppt": ".pptx", "markdown": ".md", "pdf": ".pdf"}
PANDOC_FORMATS = {"word": "docx", "ppt": "pptx", "markdown": "gfm"}

ProgressCallback = Callable[[str, str], None]


class ConversionError(RuntimeError):
    """可直接展示给用户的转换错误。"""


@dataclass(frozen=True)
class ConversionRequest:
    input_path: Path
    input_kind: str
    input_extension: str
    output_path: Path
    output_kind: str
    output_extension: str
    overwrite: bool
    timeout: int


def _clean_path(value: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ConversionError("文件路径不能为空")
    return Path(value.strip().strip("\"'")).expanduser().resolve()


def _create_request(
    input_path: str,
    output_format: str,
    output_path: Optional[str],
    overwrite: bool,
    timeout: int,
) -> ConversionRequest:
    source = _clean_path(input_path)
    if not source.exists():
        raise ConversionError(f"输入文件不存在: {source}")
    if not source.is_file():
        raise ConversionError(f"输入路径不是文件: {source}")

    source_ext = source.suffix.lower()
    input_kind = SUPPORTED_INPUTS.get(source_ext)
    if input_kind is None:
        allowed = ", ".join(sorted(SUPPORTED_INPUTS))
        raise ConversionError(f"不支持输入格式 {source_ext or '(无扩展名)'}；支持: {allowed}")

    if not isinstance(output_format, str):
        raise ConversionError("output_format 必须是字符串")
    output_info = OUTPUT_ALIASES.get(output_format.strip().lower().lstrip("."))
    if output_info is None:
        raise ConversionError("output_format 仅支持 pdf、word/docx、markdown/md、ppt/pptx")
    output_kind, output_ext = output_info

    if not isinstance(overwrite, bool):
        raise ConversionError("overwrite 必须是布尔值")
    if isinstance(timeout, bool):
        raise ConversionError("timeout 必须是整数")
    try:
        normalized_timeout = int(timeout)
    except (TypeError, ValueError) as exc:
        raise ConversionError("timeout 必须是整数") from exc
    if not 1 <= normalized_timeout <= 3600:
        raise ConversionError("timeout 必须在 1 到 3600 秒之间")

    if output_path is None or (isinstance(output_path, str) and not output_path.strip()):
        destination = source.with_suffix(output_ext)
        if destination == source:
            destination = source.with_name(f"{source.stem}_converted{output_ext}")
    else:
        destination = _clean_path(output_path)
        if destination.suffix.lower() != output_ext:
            raise ConversionError(
                f"输出格式 {output_kind} 要求扩展名为 {output_ext}，当前为 "
                f"{destination.suffix or '(无扩展名)'}"
            )

    if destination == source:
        raise ConversionError("输出路径不能与输入文件相同")
    if destination.exists() and not overwrite:
        raise ConversionError(f"输出文件已存在；如需覆盖请设置 overwrite=true: {destination}")

    return ConversionRequest(
        input_path=source,
        input_kind=input_kind,
        input_extension=source_ext,
        output_path=destination,
        output_kind=output_kind,
        output_extension=output_ext,
        overwrite=overwrite,
        timeout=normalized_timeout,
    )


def _plan_conversion(request: ConversionRequest) -> list[str]:
    """返回稳定、可测试的后端执行路线。"""
    if request.input_extension == request.output_extension:
        return ["copy"]
    if request.input_extension in {".doc", ".ppt"}:
        if request.output_kind == "pdf":
            return ["libreoffice"]
        return ["libreoffice-normalize", "pandoc"]
    if request.input_kind == "pdf":
        if request.output_kind == "pdf":
            return ["copy"]
        if request.output_kind == "markdown":
            return ["docling"]
        if request.output_kind == "ppt":
            try:
                _find_executable("pandoc")
                return ["docling", "pandoc"]
            except Exception:
                return ["docling", "python-pptx"]
        return ["docling", "pandoc"]
    if request.output_kind == "pdf":
        if request.input_kind in {"word", "ppt"}:
            return ["libreoffice"]
        return ["pandoc", "libreoffice"]
    # Markdown → PPT: 优先 pandoc，否则 fallback 到 python-pptx
    if request.input_kind == "markdown" and request.output_kind == "ppt":
        try:
            _find_executable("pandoc")
            return ["pandoc"]
        except Exception:
            return ["python-pptx"]
    return ["pandoc"]


def _candidate_executables(name: str) -> list[Path]:
    candidates: list[Path] = []
    if name == "pandoc":
        env_path = os.environ.get("OCTOPUS_PANDOC_PATH")
        if env_path:
            candidates.append(Path(env_path))
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(Path(local_app_data) / "Pandoc" / "pandoc.exe")
        for root_name in ("ProgramFiles", "ProgramFiles(x86)"):
            root = os.environ.get(root_name)
            if root:
                candidates.append(Path(root) / "Pandoc" / "pandoc.exe")
    elif name == "soffice":
        env_path = os.environ.get("OCTOPUS_SOFFICE_PATH")
        if env_path:
            candidates.append(Path(env_path))
        for root_name in ("ProgramFiles", "ProgramFiles(x86)"):
            root = os.environ.get(root_name)
            if root:
                candidates.append(Path(root) / "LibreOffice" / "program" / "soffice.exe")
    return candidates


def _find_executable(name: str) -> str:
    located = shutil.which(name)
    if located:
        return located
    if os.name == "nt":
        located = shutil.which(f"{name}.exe")
        if located:
            return located
    for candidate in _candidate_executables(name):
        if candidate.is_file():
            return str(candidate)

    if name == "pandoc":
        raise ConversionError(
            "未找到 Pandoc。请从 https://pandoc.org/installing.html 安装，并加入 PATH；"
            "也可设置 OCTOPUS_PANDOC_PATH。"
        )
    raise ConversionError(
        "未找到 LibreOffice。请从 https://www.libreoffice.org/download/download-libreoffice/ "
        "安装，并将 soffice 加入 PATH；也可设置 OCTOPUS_SOFFICE_PATH。"
    )


def _decode_process_output(data: bytes) -> str:
    for encoding in ("utf-8", "gbk", "cp936"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _run_process(command: Sequence[str], timeout: int, cwd: Path) -> None:
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        completed = subprocess.run(
            list(command),
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            timeout=timeout,
            check=False,
            creationflags=creation_flags,
        )
    except subprocess.TimeoutExpired as exc:
        raise ConversionError(f"转换命令执行超时（{timeout} 秒）") from exc
    except OSError as exc:
        raise ConversionError(f"无法启动转换后端: {exc}") from exc

    if completed.returncode != 0:
        stderr = _decode_process_output(completed.stderr).strip()
        stdout = _decode_process_output(completed.stdout).strip()
        detail = stderr or stdout or f"退出码 {completed.returncode}"
        raise ConversionError(f"转换后端执行失败: {detail[:2000]}")


def _locate_generated_file(output_dir: Path, stem: str, extension: str) -> Path:
    expected = output_dir / f"{stem}{extension}"
    if expected.is_file():
        return expected
    matches = [
        item
        for item in output_dir.iterdir()
        if item.is_file()
        and item.stem.casefold() == stem.casefold()
        and item.suffix.casefold() == extension.casefold()
    ]
    if len(matches) == 1:
        return matches[0]
    raise ConversionError(f"转换后端未生成预期文件: {expected}")


def _libreoffice_convert(source: Path, extension: str, work_dir: Path, timeout: int) -> Path:
    soffice = _find_executable("soffice")
    profile_dir = work_dir / "lo_profile"
    profile_uri = profile_dir.resolve().as_uri()
    filter_name = {
        ".docx": "Office Open XML Text",
        ".pptx": "Impress MS PowerPoint 2007 XML",
    }.get(extension)
    convert_to = extension.lstrip(".")
    if filter_name:
        convert_to = f"{convert_to}:{filter_name}"

    command = [
        soffice,
        "--headless",
        "--nologo",
        "--nodefault",
        "--nolockcheck",
        "--norestore",
        f"-env:UserInstallation={profile_uri}",
        "--convert-to",
        convert_to,
        "--outdir",
        str(work_dir),
        str(source),
    ]
    _run_process(command, timeout, work_dir)
    return _locate_generated_file(work_dir, source.stem, extension)


def _pandoc_convert(
    source: Path,
    output: Path,
    output_kind: str,
    work_dir: Path,
    timeout: int,
    media_folder_name: Optional[str] = None,
) -> Optional[Path]:
    pandoc = _find_executable("pandoc")
    command = [
        pandoc,
        str(source),
        "--standalone",
        "--to",
        PANDOC_FORMATS[output_kind],
        "--resource-path",
        str(source.parent),
        "--output",
        str(output),
    ]
    media_dir = None
    if output_kind == "markdown":
        command.extend(["--wrap=none"])
        if media_folder_name:
            media_dir = work_dir / media_folder_name
            command.append(f"--extract-media={media_folder_name}")
    _run_process(command, timeout, work_dir)
    if not output.is_file():
        raise ConversionError(f"Pandoc 未生成预期文件: {output}")
    return media_dir if media_dir and media_dir.exists() else None


@contextmanager
def _capture_library_logs(on_progress: Optional[ProgressCallback]):
    """拦截 Docling/RapidOCR 控制台日志，避免刷屏；可选转发到 UI 滚动区。"""
    logger_names = (
        "RapidOCR",
        "rapidocr",
        "docling",
        "docling_core",
        "docling.datamodel",
        "docling.document_converter",
    )

    class _ForwardHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if on_progress is None:
                return
            try:
                message = self.format(record).strip()
            except Exception:
                return
            if not message:
                return
            # 压缩重复初始化噪音，只保留关键信息。
            if "Using engine_name:" in message or "Using CPU device" in message:
                return
            if "File exists and is valid:" in message:
                # 只保留模型文件名，避免超长路径。
                path = message.rsplit(":", 1)[-1].strip()
                message = f"OCR 模型就绪: {Path(path).name}"
            try:
                on_progress("stderr", message)
            except Exception:
                pass

    forward = _ForwardHandler(level=logging.INFO)
    forward.setFormatter(logging.Formatter("%(message)s"))

    snapshots: list[tuple[logging.Logger, int, bool, list[logging.Handler]]] = []
    for name in logger_names:
        logger = logging.getLogger(name)
        snapshots.append(
            (logger, logger.level, logger.propagate, list(logger.handlers))
        )
        logger.setLevel(logging.INFO)
        logger.propagate = False
        for handler in list(logger.handlers):
            if isinstance(handler, logging.StreamHandler) and not isinstance(
                handler, logging.FileHandler
            ):
                logger.removeHandler(handler)
        logger.addHandler(forward)

    try:
        yield
    finally:
        for logger, level, propagate, handlers in snapshots:
            if forward in logger.handlers:
                logger.removeHandler(forward)
            logger.setLevel(level)
            logger.propagate = propagate
            # 恢复原先 handler，避免影响后续转换。
            current = list(logger.handlers)
            for handler in current:
                if handler not in handlers:
                    logger.removeHandler(handler)
            for handler in handlers:
                if handler not in logger.handlers:
                    logger.addHandler(handler)


def _docling_pdf_to_markdown(
    source: Path,
    output: Path,
    on_progress: Optional[ProgressCallback] = None,
) -> None:
    try:
        from docling.document_converter import DocumentConverter
    except ImportError as exc:
        raise ConversionError(
            "PDF 输入需要 Docling。请执行: "
            "python -m pip install -r requirements.txt"
        ) from exc

    if on_progress is not None:
        on_progress("status", "Docling 解析 PDF…")

    with _capture_library_logs(on_progress):
        try:
            if on_progress is not None:
                on_progress("stderr", f"开始解析: {source.name}")
            result = DocumentConverter().convert(str(source))
            if on_progress is not None:
                on_progress("status", "导出 Markdown…")
            markdown = result.document.export_to_markdown()
        except Exception as exc:
            raise ConversionError(f"Docling 解析 PDF 失败: {exc}") from exc
    if not isinstance(markdown, str) or not markdown.strip():
        raise ConversionError("Docling 未从 PDF 中解析出可转换内容；扫描件可能需要 OCR 模型")
    output.write_text(markdown, encoding="utf-8")
    if on_progress is not None:
        on_progress("stderr", f"已导出 {len(markdown)} 字符 Markdown")


def _commit_file(source: Path, destination: Path, overwrite: bool) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if not overwrite:
            raise ConversionError(f"输出文件已存在: {destination}")
        if not destination.is_file():
            raise ConversionError(f"输出路径不是文件: {destination}")
        destination.unlink()
    os.replace(str(source), str(destination))


def _commit_media(source: Optional[Path], destination: Path, overwrite: bool) -> Optional[Path]:
    if source is None or not source.exists():
        return None
    if destination.exists():
        if not overwrite:
            raise ConversionError(f"Markdown 媒体目录已存在: {destination}")
        if destination.is_dir():
            shutil.rmtree(destination)
        else:
            destination.unlink()
    shutil.move(str(source), str(destination))
    return destination


def _conversion_warning(request: ConversionRequest) -> Optional[str]:
    if request.input_kind == request.output_kind:
        return None
    if {request.input_kind, request.output_kind} <= {"word", "markdown"}:
        return None
    return "跨文档类型转换以内容结构为主，版式、动画、分页或复杂图形可能重新排版。"


def _execute_conversion(
    request: ConversionRequest,
    on_progress: Optional[ProgressCallback] = None,
) -> tuple[list[str], Optional[Path]]:
    route = _plan_conversion(request)
    request.output_path.parent.mkdir(parents=True, exist_ok=True)
    media_destination = request.output_path.with_name(f"{request.output_path.stem}_media")

    with tempfile.TemporaryDirectory(
        prefix=".octopus-convert-",
        dir=str(request.output_path.parent),
    ) as temp_name:
        work_dir = Path(temp_name)
        staging_dir = work_dir / "staging"
        intermediate_dir = work_dir / "intermediate"
        staging_dir.mkdir()
        intermediate_dir.mkdir()
        staged_output = staging_dir / f"result{request.output_extension}"
        media_source: Optional[Path] = None

        if route == ["copy"]:
            shutil.copy2(request.input_path, staged_output)
        elif route == ["docling"]:
            _docling_pdf_to_markdown(
                request.input_path,
                staged_output,
                on_progress=on_progress,
            )
        elif route == ["docling", "pandoc"]:
            intermediate = intermediate_dir / "pdf_content.md"
            _docling_pdf_to_markdown(
                request.input_path,
                intermediate,
                on_progress=on_progress,
            )
            if on_progress is not None:
                on_progress("status", "Pandoc 排版…")
            _pandoc_convert(
                intermediate,
                staged_output,
                request.output_kind,
                work_dir,
                request.timeout,
            )
        elif route == ["docling", "python-pptx"]:
            intermediate = intermediate_dir / "pdf_content.md"
            _docling_pdf_to_markdown(
                request.input_path,
                intermediate,
                on_progress=on_progress,
            )
            if on_progress is not None:
                on_progress("status", "python-pptx 排版…")
            # 使用 python-pptx 将 markdown 文本转换成幻灯片
            try:
                from pptx import Presentation
            except ImportError as exc:
                raise ConversionError("未找到 python-pptx 库，请安装") from exc
            
            prs = Presentation()
            content = intermediate.read_text(encoding="utf-8")
            
            # 粗暴拆分幻灯片页面（按 Markdown 的标题或一定段落）
            slides_data = content.split("\n#")
            for i, slide_text in enumerate(slides_data):
                if not slide_text.strip():
                    continue
                lines = [line.strip() for line in slide_text.split("\n") if line.strip()]
                if not lines:
                    continue
                
                title_text = lines[0].lstrip("# ") if i > 0 or slide_text.startswith(" ") else "Slide"
                body_lines = lines[1:] if i > 0 or slide_text.startswith(" ") else lines
                
                blank_slide_layout = prs.slide_layouts[1] # Title and Content
                slide = prs.slides.add_slide(blank_slide_layout)
                slide.shapes.title.text = title_text
                if body_lines:
                    slide.placeholders[1].text = "\n".join(body_lines[:10]) # 最多前10行防止溢出
                    
            prs.save(str(staged_output))
        elif route == ["libreoffice"]:
            generated = _libreoffice_convert(
                request.input_path,
                request.output_extension,
                staging_dir,
                request.timeout,
            )
            if generated != staged_output:
                shutil.move(str(generated), str(staged_output))
        elif route == ["libreoffice-normalize", "pandoc"]:
            normalized_extension = ".docx" if request.input_extension == ".doc" else ".pptx"
            normalized = _libreoffice_convert(
                request.input_path,
                normalized_extension,
                intermediate_dir,
                request.timeout,
            )
            media_source = _pandoc_convert(
                normalized,
                staged_output,
                request.output_kind,
                work_dir,
                request.timeout,
                media_destination.name if request.output_kind == "markdown" else None,
            )
        elif route == ["pandoc", "libreoffice"]:
            intermediate = intermediate_dir / "markdown_content.docx"
            _pandoc_convert(
                request.input_path,
                intermediate,
                "word",
                work_dir,
                request.timeout,
            )
            generated = _libreoffice_convert(
                intermediate,
                ".pdf",
                staging_dir,
                request.timeout,
            )
            if generated != staged_output:
                shutil.move(str(generated), str(staged_output))
        elif route == ["python-pptx"]:
            # 纯 Python 实现的 Markdown → PPT 转换，无需 Pandoc
            if on_progress is not None:
                on_progress("status", "python-pptx 排版中…")
            try:
                from pptx import Presentation
                from pptx.util import Inches, Pt
            except ImportError as exc:
                raise ConversionError(
                    "Markdown 转 PPT 需要 python-pptx。请执行: "
                    "python -m pip install python-pptx"
                ) from exc
            
            content = request.input_path.read_text(encoding="utf-8")
            prs = Presentation()
            
            # 简单解析 Markdown: 按 ## 拆分标题
            sections = content.split("## ")
            slide_count = 0
            
            # 标题页
            if sections and sections[0].strip():
                title_slide = prs.slides.add_slide(prs.slide_layouts[0])
                title_slide.shapes.title.text = request.input_path.stem
                subtitle = title_slide.placeholders[1]
                subtitle.text = "Auto-generated from Markdown"
                slide_count += 1
            
            for section in sections[1:]:
                if not section.strip():
                    continue
                    
                lines = [line.strip() for line in section.split("\n") if line.strip()]
                if not lines:
                    continue
                
                section_title = lines[0]
                body_lines = lines[1:]
                
                # 检测是否有表格 (以 | 开头)
                has_table = any(line.startswith("|") for line in body_lines[:5])
                
                if has_table:
                    # 表格幻灯片
                    slide = prs.slides.add_slide(prs.slide_layouts[5])  # 仅标题
                    slide.shapes.title.text = section_title[:50]
                    
                    # 简单收集表格数据
                    table_rows = []
                    for line in body_lines:
                        if line.startswith("|"):
                            cells = [c.strip() for c in line.split("|")[1:-1]]
                            if not any("---" in c for c in cells):  # 跳过分隔线
                                table_rows.append(cells)
                    
                    if table_rows and len(table_rows) > 1:
                        headers = table_rows[0]
                        data = table_rows[1:8]  # 限制数据行数
                        num_rows = len(data) + 1
                        num_cols = min(len(headers), 6)
                        
                        left = Inches(0.5)
                        top = Inches(1.5)
                        width = Inches(9)
                        height = Inches(0.8 * num_rows)
                        
                        table = slide.shapes.add_table(num_rows, num_cols, left, top, width, height).table
                        
                        for col_idx, h in enumerate(headers[:num_cols]):
                            cell = table.cell(0, col_idx)
                            cell.text = str(h)[:30]
                        
                        for row_idx, row in enumerate(data):
                            for col_idx, cell_data in enumerate(row[:num_cols]):
                                table.cell(row_idx + 1, col_idx).text = str(cell_data)[:40]
                else:
                    # 普通内容幻灯片
                    slide = prs.slides.add_slide(prs.slide_layouts[1])  # 标题+内容
                    slide.shapes.title.text = section_title[:60]
                    
                    if body_lines:
                        tf = slide.placeholders[1].text_frame
                        tf.text = ""
                        for line in body_lines[:12]:  # 限制行数
                            p = tf.add_paragraph()
                            # 去除 Markdown 标记
                            clean_line = line.replace("- ", "").replace("*", "").strip()
                            p.text = clean_line[:100]
                            p.font.size = Pt(18)
                
                slide_count += 1
                if slide_count >= 30:  # 防止幻灯片太多
                    break
            
            prs.save(str(staged_output))
        elif route == ["pandoc"]:
            media_source = _pandoc_convert(
                request.input_path,
                staged_output,
                request.output_kind,
                work_dir,
                request.timeout,
                media_destination.name if request.output_kind == "markdown" else None,
            )
        else:
            raise ConversionError(f"内部错误：未知转换路线 {route}")

        if not staged_output.is_file() or staged_output.stat().st_size == 0:
            raise ConversionError("转换结果为空或未生成")
        committed_media = _commit_media(media_source, media_destination, request.overwrite)
        _commit_file(staged_output, request.output_path, request.overwrite)
        return route, committed_media


def convert_document(
    input_path: str,
    output_format: str,
    output_path: Optional[str] = None,
    overwrite: bool = False,
    timeout: int = 300,
    on_progress: Optional[ProgressCallback] = None,
) -> str:
    """转换本地文档并返回 JSON 字符串结果。"""
    try:
        request = _create_request(
            input_path=input_path,
            output_format=output_format,
            output_path=output_path,
            overwrite=overwrite,
            timeout=timeout,
        )
        if on_progress is not None:
            on_progress(
                "status",
                f"{request.input_extension.lstrip('.')} → "
                f"{request.output_extension.lstrip('.')}",
            )
        route, media_path = _execute_conversion(request, on_progress=on_progress)
        result = {
            "success": True,
            "input_path": str(request.input_path),
            "output_path": str(request.output_path),
            "input_format": request.input_extension.lstrip("."),
            "output_format": request.output_extension.lstrip("."),
            "route": route,
        }
        if media_path is not None:
            result["media_path"] = str(media_path)
        warning = _conversion_warning(request)
        if warning:
            result["warning"] = warning
    except ConversionError as exc:
        result = {"success": False, "error": str(exc)}
    except Exception as exc:
        result = {"success": False, "error": f"文档转换发生未预期错误: {exc}"}
    return json.dumps(result, ensure_ascii=False)