"""
表格数据工具（CSV / Excel）

结构化读写表格：预览、按条件筛选、写入单元格、导出 CSV。
CSV 用标准库；Excel 需 openpyxl（缺失时给出安装指引）。
适合 Agent 做数据分析、批量改配置表、生成报表。
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Optional

from Common.debug_log import debug

MAX_ROWS_RETURN = 200
MAX_CELL_CHARS = 500


def _error(message: str) -> str:
    debug(f"spreadsheet: {message}", "error")
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def _clip(v: Any) -> Any:
    if isinstance(v, str) and len(v) > MAX_CELL_CHARS:
        return v[:MAX_CELL_CHARS] + "…"
    return v


def _read_csv(path: Path) -> tuple[list[str], list[dict]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        headers = list(reader.fieldnames or [])
        rows = [{k: row.get(k, "") for k in headers} for row in reader]
    return headers, rows


def _write_csv(path: Path, headers: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({h: row.get(h, "") for h in headers})


def _read_xlsx(path: Path, sheet: Optional[str]) -> tuple[list[str], list[dict], str]:
    try:
        from openpyxl import load_workbook
    except ImportError as e:
        raise ImportError("需要 openpyxl：pip install openpyxl") from e

    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb[sheet] if sheet else wb.active
        sheet_name = ws.title
        rows_iter = ws.iter_rows(values_only=True)
        try:
            header_row = next(rows_iter)
        except StopIteration:
            return [], [], sheet_name
        headers = [str(c) if c is not None else f"col_{i}" for i, c in enumerate(header_row)]
        rows = []
        for raw in rows_iter:
            rows.append({headers[i]: ("" if raw[i] is None else raw[i]) for i in range(len(headers))})
        return headers, rows, sheet_name
    finally:
        wb.close()


def _write_xlsx_cell(path: Path, sheet: Optional[str], row: int, column: str, value: Any) -> str:
    try:
        from openpyxl import load_workbook
    except ImportError as e:
        raise ImportError("需要 openpyxl：pip install openpyxl") from e

    wb = load_workbook(path)
    try:
        ws = wb[sheet] if sheet else wb.active
        # column 可以是列名（首行匹配）或 Excel 列字母 / 1-based 索引
        col_idx = None
        if column.isdigit():
            col_idx = int(column)
        elif len(column) <= 3 and column.isalpha():
            # Excel 列字母
            col_idx = 0
            for ch in column.upper():
                col_idx = col_idx * 26 + (ord(ch) - 64)
        else:
            headers = [c.value for c in ws[1]]
            if column in headers:
                col_idx = headers.index(column) + 1
            else:
                raise ValueError(f"找不到列: {column}")
        ws.cell(row=row, column=col_idx, value=value)
        wb.save(path)
        return ws.title
    finally:
        wb.close()


def spreadsheet(
    action: str,
    path: str,
    sheet: str = "",
    filter_column: str = "",
    filter_value: str = "",
    row: int = 0,
    column: str = "",
    value: Any = None,
    max_rows: int = 50,
) -> str:
    """
    action:
      preview  - 预览表头 + 前 N 行
      filter   - 按列等值筛选
      write_cell - 写入单元格（Excel）或按行列更新 CSV
      info     - 行数/列名/工作表信息
    """
    if not isinstance(action, str) or not action.strip():
        return _error("action 不能为空")
    action = action.strip().lower()
    if action not in {"preview", "filter", "write_cell", "info"}:
        return _error("action 必须是 preview/filter/write_cell/info")

    if not isinstance(path, str) or not path.strip():
        return _error("path 不能为空")
    file_path = Path(path.strip().strip('"').strip("'")).expanduser()
    if not file_path.is_file() and action != "write_cell":
        return _error(f"文件不存在: {file_path}")

    suffix = file_path.suffix.lower()
    if suffix not in {".csv", ".xlsx", ".xlsm"}:
        return _error("仅支持 .csv / .xlsx / .xlsm")

    try:
        max_rows = int(max_rows)
    except (TypeError, ValueError):
        return _error("max_rows 必须是整数")
    max_rows = max(1, min(max_rows, MAX_ROWS_RETURN))

    sheet_name = sheet.strip() if isinstance(sheet, str) else ""
    sheet_arg = sheet_name or None

    try:
        if suffix == ".csv":
            if not file_path.is_file():
                return _error(f"文件不存在: {file_path}")
            headers, rows = _read_csv(file_path)
            used_sheet = ""
        else:
            if action == "write_cell":
                if not file_path.is_file():
                    return _error(f"文件不存在: {file_path}")
                try:
                    row = int(row)
                except (TypeError, ValueError):
                    return _error("row 必须是整数（1-based）")
                if row < 1:
                    return _error("row 必须 >= 1")
                if not isinstance(column, str) or not column.strip():
                    return _error("write_cell 需要 column")
                used = _write_xlsx_cell(file_path, sheet_arg, row, column.strip(), value)
                return json.dumps(
                    {
                        "ok": True,
                        "action": "write_cell",
                        "path": str(file_path),
                        "sheet": used,
                        "row": row,
                        "column": column.strip(),
                        "value": value,
                    },
                    ensure_ascii=False,
                )
            headers, rows, used_sheet = _read_xlsx(file_path, sheet_arg)
    except ImportError as e:
        return _error(str(e))
    except Exception as e:
        return _error(f"读写失败: {e}")

    if action == "info":
        return json.dumps(
            {
                "ok": True,
                "action": "info",
                "path": str(file_path),
                "sheet": used_sheet,
                "headers": headers,
                "row_count": len(rows),
                "column_count": len(headers),
            },
            ensure_ascii=False,
        )

    if action == "preview":
        preview = [{k: _clip(v) for k, v in r.items()} for r in rows[:max_rows]]
        return json.dumps(
            {
                "ok": True,
                "action": "preview",
                "path": str(file_path),
                "sheet": used_sheet,
                "headers": headers,
                "rows": preview,
                "shown": len(preview),
                "total": len(rows),
            },
            ensure_ascii=False,
        )

    if action == "filter":
        if not filter_column:
            return _error("filter 需要 filter_column")
        if filter_column not in headers:
            return _error(f"列不存在: {filter_column}，可选: {headers}")
        matched = [r for r in rows if str(r.get(filter_column, "")) == str(filter_value)]
        preview = [{k: _clip(v) for k, v in r.items()} for r in matched[:max_rows]]
        return json.dumps(
            {
                "ok": True,
                "action": "filter",
                "filter_column": filter_column,
                "filter_value": filter_value,
                "rows": preview,
                "shown": len(preview),
                "total_matches": len(matched),
            },
            ensure_ascii=False,
        )

    if action == "write_cell" and suffix == ".csv":
        try:
            row = int(row)
        except (TypeError, ValueError):
            return _error("row 必须是整数（1-based，不含表头；第 1 行数据 = 1）")
        if row < 1 or row > len(rows):
            return _error(f"row 超出范围 1..{len(rows)}")
        if column not in headers:
            return _error(f"列不存在: {column}")
        rows[row - 1][column] = value
        _write_csv(file_path, headers, rows)
        return json.dumps(
            {
                "ok": True,
                "action": "write_cell",
                "path": str(file_path),
                "row": row,
                "column": column,
                "value": value,
            },
            ensure_ascii=False,
        )

    return _error(f"未处理的 action: {action}")