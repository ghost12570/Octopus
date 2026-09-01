"""Generate ``timesync_overview.xlsx`` — a one-page user-facing tour
of the cubas_timesync_workflow skill.

Usage::

    python skills/cubas_timesync_workflow/docs/_gen_overview.py

Audience: SARA end-users (colleagues calling timesync via chat).  The
sheet covers, in a single pane:

  1. A pipeline diagram of the three-stage workflow.
  2. The action table (extract / apply / codegen / one-shot / variants).
  3. Environment dependencies (LLM API, project registration, AEEE Pro).
  4. Common error markers + recovery hints.
  5. Reference document pointers (SKILL.md / NOTES.md / schema files).

All data lives in the constants below — regenerate by re-running this
script after the SKILL contract or schema changes.
"""
from __future__ import annotations

import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent / "timesync_overview.xlsx"

# ---------------------------------------------------------------------------
# Section data
# ---------------------------------------------------------------------------
PIPELINE_LINE = (
    "需求文档 PDF  →  [extract]  →  参数 Excel  →  用户审阅  →  "
    "[apply]  →  _new.arxml  →  [codegen]  →  BSW C/H 代码"
)

MAIN_COLS = [
    "阶段", "用户怎么说（触发词）", "作用一句话",
    "输入需要啥", "产出在哪里", "调的脚本",
    "失败时会问你啥", "备注",
]

MAIN_ROWS = [
    {
        "阶段": "1. extract",
        "用户怎么说（触发词）": '"提取 stbm 参数" / "提取 cantsyn 参数" / "extract"',
        "作用一句话": "从需求文档抽 TimeSync 参数到 Excel，含 ARXML 现状对比 + 高亮",
        "输入需要啥": "PDF/DOCX/邮件（必填）+ 页码范围（PDF 必问）+ 同模块 baseline ARXML（可选）",
        "产出在哪里": "<project>/Output/cubas_timesync_workflow/<OEM>_<Model>_<Module>_<时间戳>.xlsx，多 sheet 层级布局",
        "调的脚本": "timesync_extract.py --module <stbm|cantsyn> --input <doc> [--pages 470-500]",
        "失败时会问你啥": "needs_input（找不到文档）/ 自动推断 module",
        "备注": "必先回答页码范围，否则会全文扫慢",
    },
    {
        "阶段": "2. apply",
        "用户怎么说（触发词）": '"生成 stbm ARXML" / "生成 cantsyn ARXML" / "应用参数" / "apply"',
        "作用一句话": "把 Excel 里 Apply=Y 的参数写进 ARXML，产出 _new.arxml",
        "输入需要啥": "extract 生成的 Excel + Input/ 里的源 ARXML（自动找最新）",
        "产出在哪里": "<project>/Output/cubas_timesync_workflow/<Module>_EcucValues_new.arxml；详细变更见 stdout JSON details 字段",
        "调的脚本": "timesync_apply.py --module <stbm|cantsyn>",
        "失败时会问你啥": "needs_params / needs_arxml",
        "备注": "changes=0 是正常的（已一致），不是失败",
    },
    {
        "阶段": "3. codegen",
        "用户怎么说（触发词）": '"生成 stbm 代码" / "生成 cantsyn 代码" / "codegen" / "生成 BSW 代码"',
        "作用一句话": "_new.arxml 覆盖回原 ARXML + 跑 AEEE Pro 出 C/H 代码",
        "输入需要啥": "_new.arxml（apply 已生成）+ PVER 路径（首次问）+ variant 名（首次问）",
        "产出在哪里": "AEEE Pro 在 <PVER>/cubas/.../<Module>/<variant>/... 下生成的 .c/.h 文件",
        "调的脚本": "timesync_codegen.py --module <stbm|cantsyn|both>",
        "失败时会问你啥": "needs_pver / needs_variant / needs_apply",
        "备注": "PVER 是 AEEE 工作目录（含 config/cubas/），variant 来自 variants.mic；都缓存在 <project>/.sara_timesync_config.json",
    },
    {
        "阶段": "一键合并",
        "用户怎么说（触发词）": '"一键生成 stbm ARXML" / "从需求生成 ARXML" / "提取并应用"',
        "作用一句话": "extract + apply 合并跑，一句话出 ARXML",
        "输入需要啥": "extract 的全部输入 + 目标 ARXML 绝对路径",
        "产出在哪里": "同 extract + 同 apply 两份",
        "调的脚本": "timesync_extract.py ... --apply-arxml <path>",
        "失败时会问你啥": "同 extract",
        "备注": '必须明确说"一键 / 提取并应用 / 一次性"',
    },
    {
        "阶段": "辅助：列 variant",
        "用户怎么说（触发词）": '"列出 variant" / "看 variants.mic"',
        "作用一句话": "解析 PVER 下 variants.mic 给候选名（Zeekr_CC1E / J6E_cc1e 等）",
        "输入需要啥": "PVER 绝对路径",
        "产出在哪里": "UI 上的可点击气泡 + JSON available_files",
        "调的脚本": "timesync_list_variants.py --pver <path>",
        "失败时会问你啥": "needs_pver / 解析失败",
        "备注": "给 codegen 准备 variant 时用",
    },
]

ENV_COLS = ["项", "说明"]
ENV_ROWS = [
    ("LLM API",
     "config/.env.local 里 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 三件套（推荐 MSP 网关 "
     "app01-co0611-msp-cn.app.bosch.com/v1 + Qwen/Qwen3.5-27B）"),
    ("项目注册",
     "config/projects.json 里 active 项目 + <project>/Input/ 实际目录有 PDF/ARXML"),
    ("AEEE Pro",
     "codegen 阶段需要本机装好 AEEE Pro / CUBAS toolchain 和正确 PVER"),
    ("BSW codegen",
     "bsw_codegen.cmd 已含在 skill 内，无需额外安装"),
]

ERR_COLS = ["错误信号", "含义", "怎么办"]
ERR_ROWS = [
    ("[ACTION REQUIRED] needs_input",
     "extract 找不到需求文档",
     "检查 Input/ 是否有 PDF；提供文件名原文（不要改写空格/连字符）"),
    ("[ACTION REQUIRED] needs_params",
     "apply 找不到参数 Excel",
     "先跑一次 extract"),
    ("[ACTION REQUIRED] needs_pver / needs_variant",
     "codegen 缺 AEEE 配置",
     '给 PVER 绝对路径；用"列 variant"查可选 variant 名'),
    ("Cannot set the variant CC1E",
     "LLM 把车型当 variant",
     "强调 variant 必须是 variants.mic 里的真实 key（如 Zeekr_CC1E）"),
    ("No Action or Cluster with id ... found!",
     "recipes 命名错",
     "StbM 用下划线 StbM_Validate,StbM_Generate；CanTSyn 用 Java 类名 CanTSynValidator,CanTSynGenerator"),
]

REF_COLS = ["类别", "路径"]
REF_ROWS = [
    ("完整规则",
     "skills/cubas_timesync_workflow/SKILL.md"),
    ("开发记忆 / 历史踩坑",
     "skills/cubas_timesync_workflow/memory/NOTES.md"),
    ("StbM 参数 schema",
     "skills/cubas_timesync_workflow/scripts/TimeSync/StbM/stbm_schema.py"),
    ("CanTSyn 参数 schema",
     "skills/cubas_timesync_workflow/scripts/TimeSync/CanTSyn/cantsyn_schema.py"),
    ("变更日志",
     "skills/cubas_timesync_workflow/docs/CHANGELOG_20260423.md"),
    ("AUTOSAR 规范 PDF",
     "skills/cubas_timesync_workflow/scripts/TimeSync/reference/AUTOSAR_CP_SWS_*.pdf"),
]

# 8-column layout — every section reuses the same 8 column slots so the
# sheet stays visually aligned even though the section row schemas differ.
COL_WIDTHS = [14, 36, 38, 40, 50, 46, 28, 38]
TOTAL_COLS = len(COL_WIDTHS)


# ---------------------------------------------------------------------------
# Workbook rendering
# ---------------------------------------------------------------------------
def _build_formats(wb):
    return {
        "banner":     wb.add_format({
            "bold": True, "bg_color": "#1F4E78", "font_color": "#FFFFFF",
            "font_size": 14, "align": "center", "valign": "vcenter",
            "border": 1,
        }),
        "pipeline":   wb.add_format({
            "bg_color": "#D9E1F2", "font_color": "#1F4E78",
            "font_size": 11, "italic": True,
            "align": "center", "valign": "vcenter",
        }),
        "block_hdr":  wb.add_format({
            "bold": True, "bg_color": "#305496", "font_color": "#FFFFFF",
            "font_size": 12, "align": "left", "valign": "vcenter",
            "border": 1,
        }),
        "table_hdr":  wb.add_format({
            "bold": True, "bg_color": "#8EA9DB", "font_color": "#FFFFFF",
            "font_size": 11, "align": "center", "valign": "vcenter",
            "border": 1, "text_wrap": True,
        }),
        "cell":       wb.add_format({
            "valign": "top", "text_wrap": True, "border": 1,
        }),
        "cell_bold":  wb.add_format({
            "valign": "top", "text_wrap": True, "border": 1, "bold": True,
        }),
        "cell_code":  wb.add_format({
            "valign": "top", "text_wrap": True, "border": 1,
            "font_name": "Consolas", "font_size": 10,
        }),
    }


def _write_banner(ws, fmts, row_idx: int) -> int:
    ws.merge_range(row_idx, 0, row_idx, TOTAL_COLS - 1,
                   "TimeSync Workflow 工具总览  —  给 SARA 使用者看的一页纸",
                   fmts["banner"])
    ws.set_row(row_idx, 28)
    return row_idx + 1


def _write_pipeline(ws, fmts, row_idx: int) -> int:
    ws.merge_range(row_idx, 0, row_idx, TOTAL_COLS - 1,
                   PIPELINE_LINE, fmts["pipeline"])
    ws.set_row(row_idx, 24)
    return row_idx + 2  # one blank row after


def _write_section(ws, fmts, row_idx: int, title: str,
                   cols: list[str], rows: list,
                   *, code_col: str | None = None,
                   bold_col: str | None = None) -> int:
    """Write one labelled block: block header + table header + rows.

    ``code_col`` (column name) is rendered with monospace font for CLI hints.
    ``bold_col`` (column name) is rendered bold for the trigger/keyword
    column so it's quick to spot in the action table.
    Each block stretches across ``TOTAL_COLS`` so every section visually
    spans the same width even when ``cols`` is shorter.
    """
    # Block title row
    ws.merge_range(row_idx, 0, row_idx, TOTAL_COLS - 1,
                   f"  {title}", fmts["block_hdr"])
    ws.set_row(row_idx, 22)
    row_idx += 1

    # Distribute the section's logical columns across the 8-column canvas
    # so sub-tables of different widths still align to the banner edges.
    n = len(cols)
    if n == TOTAL_COLS:
        col_spans = [(i, i) for i in range(TOTAL_COLS)]
    else:
        # Spread columns roughly evenly; last col absorbs leftover.
        slot_size = TOTAL_COLS // n
        col_spans = []
        used = 0
        for i in range(n):
            start = used
            end = used + slot_size - 1 if i < n - 1 else TOTAL_COLS - 1
            col_spans.append((start, end))
            used = end + 1

    # Table header row
    for ci, header in enumerate(cols):
        s, e = col_spans[ci]
        if s == e:
            ws.write(row_idx, s, header, fmts["table_hdr"])
        else:
            ws.merge_range(row_idx, s, row_idx, e, header, fmts["table_hdr"])
    ws.set_row(row_idx, 26)
    row_idx += 1

    # Data rows
    for r in rows:
        if isinstance(r, dict):
            values = [r.get(c, "") for c in cols]
        else:
            values = list(r)
        # Fit dynamic row height — xlsxwriter doesn't auto-size; pick a
        # generous default and let text_wrap handle multi-line content.
        ws.set_row(row_idx, 60)
        for ci, val in enumerate(values):
            col_name = cols[ci]
            if code_col and col_name == code_col:
                fmt = fmts["cell_code"]
            elif bold_col and col_name == bold_col:
                fmt = fmts["cell_bold"]
            else:
                fmt = fmts["cell"]
            s, e = col_spans[ci]
            if s == e:
                ws.write(row_idx, s, str(val), fmt)
            else:
                ws.merge_range(row_idx, s, row_idx, e, str(val), fmt)
        row_idx += 1

    return row_idx + 1  # blank separator after section


def _set_column_widths(ws) -> None:
    for i, w in enumerate(COL_WIDTHS):
        ws.set_column(i, i, w)


def main() -> int:
    # Skill-wide convention (NOTES.md §4): reconfigure stdout so Chinese
    # console messages don't trip Windows cp1252.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    try:
        import xlsxwriter
    except ImportError:
        print("ERROR: xlsxwriter not installed. pip install xlsxwriter")
        return 1

    OUT.parent.mkdir(parents=True, exist_ok=True)
    wb = xlsxwriter.Workbook(str(OUT))
    ws = wb.add_worksheet("Overview")
    fmts = _build_formats(wb)

    _set_column_widths(ws)

    row = 0
    row = _write_banner(ws, fmts, row)
    row = _write_pipeline(ws, fmts, row)
    row = _write_section(
        ws, fmts, row, "1. 动作总表 — 用户对话视角",
        MAIN_COLS, MAIN_ROWS,
        code_col="调的脚本",
        bold_col="用户怎么说（触发词）",
    )
    row = _write_section(
        ws, fmts, row, "2. 环境依赖",
        ENV_COLS, ENV_ROWS,
    )
    row = _write_section(
        ws, fmts, row, "3. 常见错误码 / [ACTION REQUIRED] 信号",
        ERR_COLS, ERR_ROWS,
    )
    row = _write_section(
        ws, fmts, row, "4. 参考文档",
        REF_COLS, REF_ROWS,
        code_col="路径",
    )

    ws.freeze_panes(2, 0)  # keep banner + pipeline visible while scrolling
    wb.close()

    print(f"[OK] wrote {OUT}")
    print(f"     {OUT.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())