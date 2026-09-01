#!/usr/bin/env python3
"""Top-level CLI for cubas_timesync_workflow — modify already-extracted Excel
parameters via natural language (NOTES.md #29, 2026-05-12).

Usage::

    python timesync_modify.py --module {stbm|cantsyn} \\
        [--excel <path|auto>] \\
        --changes "TimeDomain.Container.Param=Value;...;Param=Value" \\
        [--no-backup]

Why this exists
---------------
After ``timesync_extract.py`` produces a parameter Excel, the user
often spots a value that is wrong, missing, or needs adjustment
("把 RFC 的 TxPeriod 改成 0.2"). Re-running the LLM is overkill —
we already know exactly which cell to change. This script lets the
LLM translate the natural-language fix into ``--changes
"..."`` and patch the Excel surgically while preserving every
other sheet (Requirements / Validation / per-TimeDomain views).

Design contract
---------------
* **Patch in place** — openpyxl edits the ``Parameters`` sheet
  cells directly. Other sheets (per-TimeDomain views, Requirements,
  Validation) are intentionally NOT regenerated; the ``Parameters``
  sheet is the single source of truth that ``timesync_apply.py``
  reads. A note in the Excel's first column row 1 reminds users.

* **Always backup** unless ``--no-backup`` — every modify writes
  ``<name>.bak.<ts>.xlsx`` next to the original so multiple successive
  edits each preserve a rollback point.

* **Fuzzy 1/2/3 segment lookup** — ``--changes`` accepts:
    - 3 segments: ``Domain.Container.Param=Value`` (precise)
    - 2 segments: ``Container.Param=Value`` (global or any domain)
    - 1 segment: ``Param=Value`` (global or any domain, any container)
  Multiple matches → ``needs_disambiguation`` envelope listing
  candidates; the LLM then asks the user to specify.

* **Diff / Apply column updated** for every patched cell:
    - ``Diff = "MODIFIED"`` (distinct from ``CHANGED`` so the audit
      trail shows which rows were user-edited vs LLM-extracted)
    - ``Apply = "Y"`` so the next ``timesync_apply.py`` picks them up

* **MVP: CanTSyn only** — StbM is structurally identical; the
  module gate is here for future expansion.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
TIMESYNC_DIR = SCRIPTS_DIR / "TimeSync"

for _p in (SCRIPTS_DIR, TIMESYNC_DIR):
    _s = str(_p)
    if _s not in sys.path:
        sys.path.insert(0, _s)

from _project_paths import project_input_dir, project_output_dir  # noqa: E402

logger = logging.getLogger("timesync.modify")


# ── module table mirrors timesync_apply.py ────────────────────────────────

_MODULE_FILE_TOKENS = {
    "stbm": ("stbm",),
    "cantsyn": ("cantsyn", "cantsync"),
}
_MODULE_CANONICAL = {
    "stbm": "StbM",
    "cantsyn": "CanTSyn",
}


# ── envelope helpers (mirrors timesync_extract style) ────────────────────

# Same prefix the framework's subprocess_tool watches for so structured
# data lands in ToolOutput.data instead of opaque stdout text.
SARA_ENVELOPE_PREFIX = "___SARA_RESULT_V1___"


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _emit_envelope(payload: dict) -> None:
    """One ``___SARA_RESULT_V1___{...}`` line on stdout (NOTES.md #22)."""
    sys.stdout.write(SARA_ENVELOPE_PREFIX + json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


# ── Excel discovery (mirrors timesync_apply._pick_latest_params) ─────────

def _matches_module(name: str, module: str) -> bool:
    low = name.lower()
    return any(tok in low for tok in _MODULE_FILE_TOKENS[module])


def _pick_latest_excel(module: str) -> Optional[Path]:
    """Newest ``*_<Module>_*.xlsx`` under ``<project>/Output/cubas_timesync_workflow/``.

    Same logic as ``timesync_apply._pick_latest_params`` so modify and
    apply consistently target the same file. Excludes ``*.bak.*`` files
    (our own backups) and ``*_changes`` legacy sidecars.
    """
    out_dir = project_output_dir()
    if out_dir is None:
        return None
    search_dirs = [out_dir / "cubas_timesync_workflow", out_dir]
    candidates: list[Path] = []
    for d in search_dirs:
        if not d.is_dir():
            continue
        for xlsx in d.glob("*.xlsx"):
            stem = xlsx.stem
            if stem.endswith("_changes"):
                continue
            if ".bak." in xlsx.name:  # skip our own backups
                continue
            if not _matches_module(xlsx.name, module):
                continue
            candidates.append(xlsx)
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def _pick_default_arxml(module: str) -> Optional[Path]:
    """Project Input ``<Module>_EcucValues.arxml`` for diff baseline.

    Reserved for a future ``--rewrite`` mode; the openpyxl-patch flow
    doesn't need it (we don't recompute the Diff column for unmodified
    rows). Kept here so modify mirrors apply's discovery surface.
    """
    in_dir = project_input_dir()
    if in_dir is None:
        return None
    canonical = _MODULE_CANONICAL[module]
    exact = in_dir / f"{canonical}_EcucValues.arxml"
    if exact.is_file():
        return exact
    fuzzy: list[Path] = [
        p for p in in_dir.glob("*.arxml") if _matches_module(p.name, module)
    ]
    if not fuzzy:
        return None
    fuzzy.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return fuzzy[0]


# ── backup ────────────────────────────────────────────────────────────────

def _backup(excel_path: Path) -> Path:
    """Copy the Excel to ``<name>.bak.<YYYYmmdd_HHMMSS>.xlsx`` next to
    the original. Multiple modifies accumulate as separate ``.bak.*``
    files; nothing here ever deletes them — rollback is the user's
    judgement call.
    """
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak_path = excel_path.with_name(f"{excel_path.stem}.bak.{timestamp}{excel_path.suffix}")
    shutil.copy2(excel_path, bak_path)
    logger.info("Backed up %s → %s", excel_path.name, bak_path.name)
    return bak_path


# ── change parsing ────────────────────────────────────────────────────────

# A single change is "Domain.Container.Param=Value", "Container.Param=Value",
# or just "Param=Value". Multiple changes joined by ``;``. Whitespace
# around dots / equals is forgiven.

_DOT_SPLIT_RE = re.compile(r"\s*\.\s*")

# Mirror of ``_save_excel``'s invalid-sheet-char regex (Excel sheet names
# can't contain ``[]:*?/\``) so we can replicate its sanitisation when
# reverse-mapping a domain name to its nested-sheet name. NOTES.md #29
# part 2 — used by ``_find_target_nested_sheet``.
_INVALID_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")


def _parse_changes(changes_csv: str) -> list[dict]:
    """Decode the ``--changes`` string into a list of change descriptors.

    Each descriptor::

        {
          "raw":       "<original token>",      # for error reporting
          "domain":    str | None,              # None when 1/2 segment
          "container": str | None,              # None when 1 segment
          "param":     str,                     # always present
          "value":     str,                     # always present (post strip)
        }

    Empty / malformed tokens (no ``=``) are recorded as descriptors with
    ``param=None`` so the caller can surface a clean error rather than
    silently skipping them. Trailing semicolons are tolerated.
    """
    out: list[dict] = []
    if not changes_csv:
        return out
    for raw in str(changes_csv).split(";"):
        token = raw.strip()
        if not token:
            continue
        if "=" not in token:
            out.append({"raw": token, "domain": None, "container": None,
                        "param": None, "value": None,
                        "_error": f"missing '=' in change spec: {token!r}"})
            continue
        lhs, _, value = token.partition("=")
        lhs = lhs.strip()
        value = value.strip()
        segments = [s.strip() for s in _DOT_SPLIT_RE.split(lhs) if s.strip()]
        if len(segments) == 0 or not value:
            out.append({"raw": token, "domain": None, "container": None,
                        "param": None, "value": None,
                        "_error": f"empty path or value: {token!r}"})
            continue
        if len(segments) == 1:
            domain, container, param = None, None, segments[0]
        elif len(segments) == 2:
            domain, container, param = None, segments[0], segments[1]
        elif len(segments) == 3:
            domain, container, param = segments[0], segments[1], segments[2]
        else:
            # 4+ segments: take last as param, second-last as container,
            # join the rest as domain (defensive — shouldn't happen but
            # keeps malformed input from crashing).
            param = segments[-1]
            container = segments[-2]
            domain = ".".join(segments[:-2])
        out.append({
            "raw": token,
            "domain": domain,
            "container": container,
            "param": param,
            "value": value,
        })
    return out


# ── Excel patching via openpyxl ──────────────────────────────────────────

def _read_parameters_sheet(excel_path: Path) -> tuple[Any, list[dict]]:
    """Open *excel_path* and return ``(workbook, rows)``.

    *rows* is a list of dicts, one per Parameters-sheet data row, with
    every column key mapped to its row-index (1-based) so the patcher
    can locate cells precisely. Shape::

        [
          {
            "_row":      <int 1-based row index in the sheet>,
            "TimeDomain":  "Domain_RFC" | "(global)",
            "Container":   "CanTSynGlobalTimeMaster",
            "Parameter":   "CanTSynGlobalTimeTxPeriod",
            "Value":       "0.5",
            "Diff":        "CHANGED" | "NEW" | "" | None,
            "Apply":       "Y" | "N",
            "_col_value":  <col-letter-or-index for Value cell>,
            "_col_diff":   <col-letter-or-index for Diff cell or None>,
            "_col_apply":  <col-letter-or-index for Apply cell or None>,
          },
          ...
        ]

    We don't load full pandas DataFrame; openpyxl row-index access is
    what we need to write back without touching other sheets.
    """
    try:
        import openpyxl
    except ImportError as exc:
        raise RuntimeError(
            "openpyxl is required for timesync_modify. Install with "
            "`pip install openpyxl`."
        ) from exc

    wb = openpyxl.load_workbook(str(excel_path))
    if "Parameters" not in wb.sheetnames:
        raise RuntimeError(
            f"Excel '{excel_path.name}' has no 'Parameters' sheet — "
            "this isn't a timesync extract Excel. Re-run extract first."
        )
    ws = wb["Parameters"]

    # Header row
    header_row = 1
    headers: dict[str, int] = {}
    for col_idx, cell in enumerate(ws[header_row], start=1):
        if cell.value is None:
            continue
        headers[str(cell.value).strip()] = col_idx

    required = ("TimeDomain", "Container", "Parameter", "Value")
    missing = [c for c in required if c not in headers]
    if missing:
        raise RuntimeError(
            f"Parameters sheet missing required columns: {missing}. "
            f"Found columns: {list(headers.keys())}"
        )

    col_value = headers["Value"]
    col_diff = headers.get("Diff")
    col_apply = headers.get("Apply")

    rows: list[dict] = []
    for row_idx in range(header_row + 1, ws.max_row + 1):
        td = ws.cell(row=row_idx, column=headers["TimeDomain"]).value
        container = ws.cell(row=row_idx, column=headers["Container"]).value
        param = ws.cell(row=row_idx, column=headers["Parameter"]).value
        # Skip blank / heading rows
        if not container or not param:
            continue
        value = ws.cell(row=row_idx, column=col_value).value
        diff = ws.cell(row=row_idx, column=col_diff).value if col_diff else None
        apply = ws.cell(row=row_idx, column=col_apply).value if col_apply else None
        rows.append({
            "_row": row_idx,
            "TimeDomain": str(td).strip() if td is not None else "",
            "Container": str(container).strip(),
            "Parameter": str(param).strip(),
            "Value": "" if value is None else str(value),
            "Diff": "" if diff is None else str(diff),
            "Apply": "" if apply is None else str(apply),
            "_col_value": col_value,
            "_col_diff": col_diff,
            "_col_apply": col_apply,
        })
    return wb, rows


# ── change → row matching ────────────────────────────────────────────────

def _match_rows_for_change(rows: list[dict], change: dict) -> list[dict]:
    """Return every Parameters row that matches *change*'s 1/2/3-segment
    spec (case-insensitive equality on each segment).

    Match rules:
    * ``param``     — exact case-insensitive equality with row.Parameter
    * ``container`` — when set, exact case-insensitive equality with
      row.Container; when None, no container constraint
    * ``domain``    — when set, exact case-insensitive equality with
      row.TimeDomain (treating ``(global)`` and empty as the same
      "global" bucket so users can write ``global.Container.Param``);
      when None, no domain constraint

    Returns 0 rows when not found, 1 when matched, 2+ when ambiguous —
    the caller turns ambiguous into a ``needs_disambiguation`` envelope
    so the LLM asks the user to specify which row.
    """
    p_target = (change["param"] or "").lower()
    c_target = (change["container"] or "").lower() if change["container"] else None
    d_target = (change["domain"] or "").lower() if change["domain"] else None

    def _domain_match(row_td: str) -> bool:
        if d_target is None:
            return True
        rd = row_td.lower()
        # "(global)" / "" equivalence so users can spell it as "global"
        # or just omit it (1/2-segment shorthand handled above by
        # d_target=None).
        if d_target in ("global", "(global)"):
            return rd in ("(global)", "", "global")
        return rd == d_target

    matches = []
    for r in rows:
        if r["Parameter"].lower() != p_target:
            continue
        if c_target is not None and r["Container"].lower() != c_target:
            continue
        if not _domain_match(r["TimeDomain"]):
            continue
        matches.append(r)
    return matches


# ── apply changes ────────────────────────────────────────────────────────

# Sheets that hold the AEEE-style hierarchy view of the same data the
# Parameters sheet already shows. NOTES.md #29 part 2 (2026-05-12 hot-
# fix): when timesync_modify patches Parameters, these nested sheets'
# corresponding cells must also be updated — otherwise the user opens
# the workbook on the default tab (often "1_General" or "2_<domain>")
# and sees the stale pre-modify value, which exactly happened in the
# user's screenshot of MainFunctionPeriod showing 0.005 in 1_General
# while Parameters showed 0.7.
_NESTED_SHEET_PREFIXES = ("1_General", "2_", "3_", "4_", "5_", "6_", "7_", "8_", "9_")
# Sheets that should NEVER be touched by sync (overview / requirements
# / validation are not parameter views, just metadata pages).
_NON_NESTED_SHEETS = {"Parameters", "Overview", "Requirements", "Validation"}


def _is_nested_param_sheet(sheet_name: str) -> bool:
    """A sheet is a "nested per-domain / general" parameter view if its
    name matches the AEEE prefix convention used by ``_save_excel``:
    ``1_General`` for global params, ``<idx>_<TimeDomain>`` for each
    real time-domain (NOTES.md #29 part 2).
    """
    if sheet_name in _NON_NESTED_SHEETS:
        return False
    return any(sheet_name.startswith(p) for p in _NESTED_SHEET_PREFIXES)


def _find_target_nested_sheet(wb: Any, domain: str) -> Optional[str]:
    """Locate the nested sheet that visualises rows for *domain*.

    * ``"(global)"`` → ``"1_General"`` if present
    * other → first sheet whose name (after the ``<idx>_`` prefix)
      equals or contains *domain* (sanitised — ``_save_excel`` may have
      replaced ``[]:*?/`` with ``_`` and truncated to 31 chars)
    """
    if domain in ("(global)", "", "global"):
        return "1_General" if "1_General" in wb.sheetnames else None

    domain_norm = _INVALID_SHEET_CHARS.sub("_", domain).strip()
    for name in wb.sheetnames:
        if not _is_nested_param_sheet(name):
            continue
        if name == "1_General":
            continue
        # Strip the leading "<idx>_" prefix to compare the bare domain part.
        suffix = name.split("_", 1)[1] if "_" in name else name
        if suffix == domain_norm or domain_norm.startswith(suffix) or suffix.startswith(domain_norm):
            return name
    return None


def _sync_to_nested_sheet(
    wb: Any, sheet_name: str, container: str, param: str, new_value: str,
    *, modified_label: str = "MODIFIED",
) -> bool:
    """Find the (Container, Parameter) row in the named nested sheet
    and patch its Value / Diff / Apply cells (NOTES.md #29 part 2).

    Returns True if a row was patched, False if not found. Tolerates:
      * Container indentation prefix (the AEEE tree view indents the
        Container cell with leading spaces per nesting depth — strip
        before compare)
      * Sheet structure: row 1 is a merged banner, row 2 is the column
        header, data rows start at row 3 (with occasional group-header
        rows mixed in — those won't match Container+Param so they
        silently skip)
    """
    if sheet_name not in wb.sheetnames:
        return False
    ws = wb[sheet_name]
    if ws.max_row < 2:
        return False

    # Row 2 is the column header (row 1 is the merged banner).
    header_row = 2
    headers: dict[str, int] = {}
    for col_idx in range(1, ws.max_column + 1):
        v = ws.cell(row=header_row, column=col_idx).value
        if v is not None:
            headers[str(v).strip()] = col_idx
    if "Container" not in headers or "Parameter" not in headers or "Value" not in headers:
        # Sheet doesn't follow our schema — bail out silently.
        return False

    col_value = headers["Value"]
    col_diff = headers.get("Diff")
    col_apply = headers.get("Apply")

    target_container = container.strip()
    target_param = param.strip()
    for r in range(header_row + 1, ws.max_row + 1):
        c_v = ws.cell(row=r, column=headers["Container"]).value
        p_v = ws.cell(row=r, column=headers["Parameter"]).value
        if c_v is None or p_v is None:
            continue
        # Strip the AEEE-style indent prefix from Container.
        if str(c_v).strip() != target_container:
            continue
        if str(p_v).strip() != target_param:
            continue
        ws.cell(row=r, column=col_value).value = new_value
        if col_diff:
            ws.cell(row=r, column=col_diff).value = modified_label
        if col_apply:
            ws.cell(row=r, column=col_apply).value = "Y"
        return True
    return False


def _apply_change_to_workbook(
    wb: Any, row: dict, new_value: str, *, modified_label: str = "MODIFIED",
) -> dict:
    """Patch one row's Value cell + Diff='MODIFIED' + Apply='Y' in the
    Parameters sheet AND in the corresponding nested per-domain sheet
    so both views stay in sync (NOTES.md #29 part 2).

    Returns a log dict::

        {
          "row":          <1-based sheet row in Parameters>,
          "domain":       <row.TimeDomain>,
          "container":    <row.Container>,
          "param":        <row.Parameter>,
          "old_value":    <pre-edit value>,
          "new_value":    <post-edit value>,
          "synced_to":    <nested sheet name> or None when no nested
                          sheet matched (defensively reported so the
                          caller can warn the user when the per-domain
                          view will look stale).
        }
    """
    ws = wb["Parameters"]
    row_idx = row["_row"]
    old_value = row["Value"]

    # Patch Parameters sheet (source of truth).
    ws.cell(row=row_idx, column=row["_col_value"]).value = new_value
    if row["_col_diff"]:
        ws.cell(row=row_idx, column=row["_col_diff"]).value = modified_label
    if row["_col_apply"]:
        ws.cell(row=row_idx, column=row["_col_apply"]).value = "Y"

    # Sync to nested per-domain / 1_General sheet so the user sees the
    # change no matter which tab they open.
    nested_sheet = _find_target_nested_sheet(wb, row["TimeDomain"])
    synced_to: Optional[str] = None
    if nested_sheet:
        if _sync_to_nested_sheet(
            wb, nested_sheet, row["Container"], row["Parameter"], new_value,
            modified_label=modified_label,
        ):
            synced_to = nested_sheet
        else:
            logger.warning(
                "Patched Parameters but failed to sync nested sheet %r "
                "for %s/%s/%s — nested view will show stale value until "
                "next extract.",
                nested_sheet, row["TimeDomain"], row["Container"], row["Parameter"],
            )
    else:
        logger.warning(
            "Patched Parameters but no nested sheet found for domain %r "
            "— nested view (if any) will not reflect this change.",
            row["TimeDomain"],
        )

    return {
        "row": row_idx,
        "domain": row["TimeDomain"],
        "container": row["Container"],
        "param": row["Parameter"],
        "old_value": old_value,
        "new_value": new_value,
        "synced_to": synced_to,
    }


# ── main ─────────────────────────────────────────────────────────────────

def _build_summary_line(applied: list[dict], errors: list[dict]) -> str:
    """One-liner the LLM should quote verbatim in chat.

    Examples:
      ``✓ 已修改 3 项: Domain_RFC.TxPeriod 0.5→0.2, Domain_RRR.MainPeriod 0.005→0.01, ...``
      ``⚠ 部分失败: 已修改 2 项, 1 项报错（参数 'XYZ' 找不到）``
      ``✗ 未修改任何参数: 5 项报错（参见 errors）``
    """
    if not errors and applied:
        head = ", ".join(
            f"{a['domain']}.{a['param']} {a['old_value']}→{a['new_value']}"
            for a in applied[:3]
        )
        more = f" ...还有 {len(applied) - 3} 项" if len(applied) > 3 else ""
        return f"✓ 已修改 {len(applied)} 项: {head}{more}"
    if applied and errors:
        return (
            f"⚠ 部分失败: 已修改 {len(applied)} 项, "
            f"{len(errors)} 项报错（参见 errors 字段）"
        )
    if not applied and errors:
        return f"✗ 未修改任何参数: {len(errors)} 项报错（参见 errors 字段）"
    return "ℹ 未修改任何参数（changes 为空）"


def main() -> None:
    _setup_logging()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        prog="timesync_modify.py",
        description=(
            "Modify already-extracted TimeSync parameters in the latest "
            "Excel via natural-language changes (NOTES.md #29)."
        ),
    )
    parser.add_argument(
        "--module", "-m",
        choices=["stbm", "cantsyn"],
        required=True,
        help="Which TimeSync sub-module's Excel to patch.",
    )
    parser.add_argument(
        "--excel",
        default=None,
        help=(
            "Optional explicit Excel path. When omitted, auto-discovers "
            "the newest ``*_<Module>_*.xlsx`` under "
            "``<project>/Output/cubas_timesync_workflow/`` (same logic as "
            "timesync_apply.py)."
        ),
    )
    parser.add_argument(
        "--changes",
        required=True,
        help=(
            "Semicolon-separated list of changes. Each change is "
            "`Domain.Container.Param=Value`, `Container.Param=Value`, "
            "or `Param=Value`. Examples:\n"
            "  --changes \"Domain_RFC.CanTSynGlobalTimeMaster.CanTSynGlobalTimeTxPeriod=0.2\"\n"
            "  --changes \"CanTSynMainFunctionPeriod=0.005\"\n"
            "  --changes \"TxPeriod=0.5;FollowUpTimeout=0.3\"\n"
            "Multiple matches → needs_disambiguation envelope (LLM "
            "asks the user); zero matches → error envelope."
        ),
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help=(
            "Skip writing the ``<name>.bak.<ts>.xlsx`` backup. Use only "
            "when you're scripting modifies and managing backups out-of-"
            "band — the default behaviour is always to back up first."
        ),
    )

    args = parser.parse_args()

    # ── locate Excel ──────────────────────────────────────────────────
    if args.excel:
        excel_path = Path(args.excel).expanduser().resolve()
        if not excel_path.is_file():
            _emit_envelope({
                "success": False,
                "module": args.module,
                "error": f"--excel path does not exist: {excel_path}",
                "summary_line": f"✗ Excel 不存在: {excel_path}",
            })
            sys.exit(1)
            return
    else:
        excel_path = _pick_latest_excel(args.module)
        if excel_path is None:
            label = _MODULE_CANONICAL[args.module]
            _emit_envelope({
                "success": False,
                "module": args.module,
                "needs_excel": True,
                "error": (
                    f"找不到 {label} 的 Excel — 请先跑 timesync_extract.py "
                    f"生成参数 Excel，或显式传 --excel <路径>。"
                ),
                "summary_line": f"✗ 找不到 {label} 参数 Excel — 先跑 extract",
            })
            sys.exit(1)
            return

    logger.info("Modifying Excel: %s", excel_path)

    # ── parse changes ─────────────────────────────────────────────────
    changes = _parse_changes(args.changes)
    parse_errors = [c for c in changes if c.get("_error")]
    valid_changes = [c for c in changes if not c.get("_error")]

    if not valid_changes and parse_errors:
        _emit_envelope({
            "success": False,
            "module": args.module,
            "excel": str(excel_path),
            "errors": parse_errors,
            "error": "no valid changes parsed from --changes",
            "summary_line": (
                f"✗ --changes 解析失败: {len(parse_errors)} 项格式不对（参见 errors）"
            ),
        })
        sys.exit(1)
        return

    if not valid_changes:
        _emit_envelope({
            "success": False,
            "module": args.module,
            "excel": str(excel_path),
            "error": "--changes was empty after parsing",
            "summary_line": "✗ --changes 为空",
        })
        sys.exit(1)
        return

    # ── load Excel + match changes BEFORE writing anything ────────────
    # We backup-then-write only after match phase confirms everything
    # is unambiguous, so a needs_disambiguation reply doesn't leave
    # behind an empty-modify backup.
    try:
        wb, rows = _read_parameters_sheet(excel_path)
    except Exception as exc:
        logger.exception("Failed to read Parameters sheet")
        _emit_envelope({
            "success": False,
            "module": args.module,
            "excel": str(excel_path),
            "error": str(exc),
            "summary_line": f"✗ 读取 Excel 失败: {exc}",
        })
        sys.exit(1)
        return

    matched: list[tuple[dict, dict]] = []   # (change, row) pairs ready to apply
    not_found: list[dict] = []
    ambiguous: list[dict] = []

    for change in valid_changes:
        hits = _match_rows_for_change(rows, change)
        if len(hits) == 0:
            not_found.append({
                "change": change["raw"],
                "domain": change["domain"],
                "container": change["container"],
                "param": change["param"],
                "value": change["value"],
                "reason": "no matching row in Parameters sheet",
            })
        elif len(hits) == 1:
            matched.append((change, hits[0]))
        else:
            ambiguous.append({
                "change": change["raw"],
                "param": change["param"],
                "value": change["value"],
                "candidates": [
                    {
                        "domain": r["TimeDomain"],
                        "container": r["Container"],
                        "param": r["Parameter"],
                        "current_value": r["Value"],
                        "row": r["_row"],
                    }
                    for r in hits
                ],
            })

    # Disambiguation: emit envelope and exit WITHOUT touching the Excel.
    if ambiguous:
        first = ambiguous[0]
        cand_lines = "\n".join(
            f"  - {c['domain']}.{c['container']}.{c['param']} (current={c['current_value']})"
            for c in first["candidates"]
        )
        hint = (
            f"参数 {first['param']!r} 在 Excel 里有 {len(first['candidates'])} 个匹配 — "
            f"请告诉我具体改哪个（用 Domain.Container.Param 三段式精确指定）：\n{cand_lines}"
        )
        _emit_envelope({
            "success": False,
            "module": args.module,
            "excel": str(excel_path),
            "needs_disambiguation": True,
            "ambiguous": ambiguous,
            "not_found": not_found,
            "parse_errors": parse_errors,
            "error": hint,
            "message": hint,
            "summary_line": (
                f"⚠ 修改 {first['param']!r} 时有 {len(first['candidates'])} "
                f"个匹配候选，需要消歧"
            ),
        })
        sys.exit(1)
        return

    # All matches unambiguous OR not-found-only.
    if not matched and not_found:
        first = not_found[0]
        _emit_envelope({
            "success": False,
            "module": args.module,
            "excel": str(excel_path),
            "errors": not_found,
            "parse_errors": parse_errors,
            "error": (
                f"参数 {first['param']!r} 在 Excel 里找不到匹配行。"
                f"请检查参数名拼写，或先跑 timesync_extract.py 生成包含此参数的 Excel。"
            ),
            "summary_line": (
                f"✗ 未修改: {len(not_found)} 项参数找不到（首项 {first['param']!r}）"
            ),
        })
        sys.exit(1)
        return

    # ── apply changes (we have ≥1 matched) ────────────────────────────
    backup_path: Optional[Path] = None
    if not args.no_backup:
        try:
            backup_path = _backup(excel_path)
        except Exception as exc:
            logger.warning("Backup failed (continuing anyway): %s", exc)

    applied: list[dict] = []
    for change, row in matched:
        try:
            log = _apply_change_to_workbook(wb, row, change["value"])
            applied.append(log)
        except Exception as exc:
            logger.exception("Failed to apply change %r", change["raw"])
            not_found.append({
                "change": change["raw"],
                "param": change["param"],
                "value": change["value"],
                "reason": f"apply error: {exc}",
            })

    # Save back to the SAME path (overwrite). The .bak preserves the
    # pre-modify state — this is the contract the user picked.
    try:
        wb.save(str(excel_path))
    except Exception as exc:
        logger.exception("Failed to save modified Excel")
        _emit_envelope({
            "success": False,
            "module": args.module,
            "excel": str(excel_path),
            "backup": str(backup_path) if backup_path else None,
            "applied": applied,
            "errors": not_found,
            "error": f"failed to save Excel: {exc}",
            "summary_line": f"✗ 保存 Excel 失败: {exc}",
        })
        sys.exit(1)
        return

    summary = _build_summary_line(applied, not_found + parse_errors)
    # Annotate any rows we couldn't sync to a nested per-domain sheet
    # so the user knows the AEEE-style preview tab might lag (rare:
    # domain not in baseline ARXML, or sheet name sanitised beyond
    # recognition).
    n_nested_unsynced = sum(1 for a in applied if not a.get("synced_to"))
    if n_nested_unsynced:
        summary += (
            f" (注意: {n_nested_unsynced} 项未同步到 nested 预览 sheet — "
            f"以 Parameters sheet 为准)"
        )
    print(summary, file=sys.stderr)
    for a in applied:
        synced_note = f" [→ {a['synced_to']}]" if a.get("synced_to") else " [no nested sync]"
        print(
            f"    [row {a['row']}] {a['domain']}.{a['container']}.{a['param']}: "
            f"{a['old_value']!r} → {a['new_value']!r}{synced_note}",
            file=sys.stderr,
        )

    payload: dict = {
        "success": True,
        "module": args.module,
        "excel": str(excel_path),
        "backup": str(backup_path) if backup_path else None,
        "applied": applied,
        "applied_count": len(applied),
        "errors": not_found,
        "parse_errors": parse_errors,
        "message": summary,
        "summary_line": summary,
        "output_files": [str(excel_path)],
    }
    _emit_envelope(payload)


if __name__ == "__main__":
    main()