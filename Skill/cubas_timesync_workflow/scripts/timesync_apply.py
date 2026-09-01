#!/usr/bin/env python3
"""Top-level CLI for cubas_timesync_workflow — apply confirmed params to ARXML.

Unifies the two underlying writers (StbM / CanTSyn) behind a single entry
point.

Usage:
    python timesync_apply.py --module stbm    [--params params.xlsx] [--arxml old.arxml] [--output new.arxml]
    python timesync_apply.py --module cantsyn [--params params.xlsx] [--arxml old.arxml] [--output new.arxml]

``--params`` accepts either the JSON produced by the extractor or the
Excel workbook a user has signed off on (the writer handles both formats).

If ``--params`` / ``--arxml`` are omitted, the script auto-discovers them
by resolving the active SARA project via ``_project_paths`` (which checks
``SARA_PROJECT_{INPUT,OUTPUT}_DIR`` env vars first, then walks up to find
``config/projects.json``):
    * ``--params``: newest ``*_<Module>_*.xlsx`` under ``<project>/Output/cubas_timesync_workflow/``
    * ``--arxml``:  ``<project>/Input/<Module>_EcucValues.arxml``
If the auto-discovery fails, the script exits with ``success=true`` + a
``needs_*`` flag and a ``[ACTION REQUIRED]`` message so the LLM can ask the
user, instead of raising a hard error.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
TIMESYNC_DIR = SCRIPTS_DIR / "TimeSync"

for _p in (SCRIPTS_DIR, TIMESYNC_DIR):
    _s = str(_p)
    if _s not in sys.path:
        sys.path.insert(0, _s)

from _project_paths import project_input_dir, project_output_dir  # noqa: E402


_MODULE_FILE_TOKENS = {
    "stbm": ("stbm",),
    "cantsyn": ("cantsyn", "cantsync"),
}

_MODULE_CANONICAL = {
    "stbm": "StbM",
    "cantsyn": "CanTSyn",
}

# Canonical PVER (AEEE Pro internal) ARXML filename for each module.
# AEEE Pro reads from this exact name inside the PVER project, so when
# the SARA Input directory contains a baseline ARXML with the same
# filename it is **always** the right one to apply against — pick it
# before any other ``cantsyn``-shaped fuzzy match. Mirrors
# ``timesync_codegen._MODULE_TO_PVER_FILENAME`` (kept duplicated to
# avoid pulling codegen into apply's import surface — apply runs in
# environments where the codegen-only deps may be missing).
# NOTES.md #38 part 2 (2026-05-15): preferring this name fixes a real
# user bug where Input contained two files matching the ``cantsync``
# token (e.g. ``CanTSync_EcucValues.arxml`` from one source +
# ``StbM_CanTSync_EcucValues.arxml`` from PVER), the old "newest
# mtime wins" rule picked the wrong baseline, and codegen later
# replaced PVER's correctly-shaped ARXML with the wrong-shaped one.
_MODULE_PVER_FILENAME = {
    "stbm": "StbM_EcucValues.arxml",
    "cantsyn": "StbM_CanTSync_EcucValues.arxml",
}


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _project_output_dir() -> Path | None:
    return project_output_dir()


def _project_input_dir() -> Path | None:
    return project_input_dir()


def _matches_module(name: str, module: str) -> bool:
    low = name.lower()
    return any(tok in low for tok in _MODULE_FILE_TOKENS[module])


def _pick_latest_params(module: str) -> Path | None:
    """Find the newest ``*_<Module>_*.xlsx`` in the project Output dir."""
    out_dir = _project_output_dir()
    if out_dir is None:
        return None
    search_dirs = [out_dir / "cubas_timesync_workflow", out_dir]
    candidates: list[Path] = []
    for d in search_dirs:
        if not d.is_dir():
            continue
        for xlsx in d.glob("*.xlsx"):
            if xlsx.name.startswith("~$"):
                continue
            if xlsx.stem.endswith("_changes"):
                continue
            if _matches_module(xlsx.name, module):
                candidates.append(xlsx)
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def _scan_input_arxmls(module: str) -> tuple[Path | None, list[Path]]:
    """Return ``(preferred, candidates)`` for the apply target ARXML.

    *preferred* is the unambiguous best baseline to apply against, or
    ``None`` when the caller must disambiguate. *candidates* is the
    full list of files matched by the module token (always returned so
    the multi-match ``needs_arxml`` path can list them for the user).

    Preference order (NOTES.md #38 part 2):

    1. ``<Input>/<PVER canonical name>`` — for cantsyn that's
       ``StbM_CanTSync_EcucValues.arxml``, the exact file AEEE Pro
       reads from inside the PVER project. When this exists in Input
       it is **always** the correct baseline regardless of mtime.
    2. ``<Input>/<SARA legacy canonical>`` — e.g.
       ``CanTSyn_EcucValues.arxml``. Kept for projects that still use
       the historical naming.
    3. Fuzzy by module token (``cantsyn`` / ``cantsync`` / ``stbm``):
       a) Exactly one match → use it.
       b) Multiple matches → return ``preferred=None`` so the caller
          emits ``needs_arxml`` with the candidate list. Refuses to
          guess by mtime — silently picking the wrong baseline used
          to corrupt the PVER ARXML during codegen replace.
    """
    in_dir = _project_input_dir()
    candidates: list[Path] = []
    if in_dir is None:
        return None, candidates

    pver_name = _MODULE_PVER_FILENAME.get(module)
    legacy_name = f"{_MODULE_CANONICAL[module]}_EcucValues.arxml"

    if pver_name:
        pver_hit = in_dir / pver_name
        if pver_hit.is_file() and not pver_hit.name.startswith("~$"):
            return pver_hit, [pver_hit]

    legacy_hit = in_dir / legacy_name
    if legacy_hit.is_file() and not legacy_hit.name.startswith("~$"):
        return legacy_hit, [legacy_hit]

    candidates = sorted(
        (
            p for p in in_dir.glob("*.arxml")
            if not p.name.startswith("~$") and _matches_module(p.name, module)
        ),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        return None, candidates
    if len(candidates) == 1:
        return candidates[0], candidates
    return None, candidates


def _pick_default_arxml(module: str) -> Path | None:
    """Back-compat wrapper around :func:`_scan_input_arxmls`. Returns
    just the preferred baseline (or ``None``) so older callers can keep
    using the simple name-only API."""
    preferred, _ = _scan_input_arxmls(module)
    return preferred


def _emit_needs(flag: str, module: str, hint: str, extra: dict | None = None) -> None:
    payload = {
        "success": True,
        "module": module,
        flag: True,
        "message": hint,
        "summary_line": f"[ACTION REQUIRED] {hint}",
    }
    if extra:
        payload.update(extra)
    print(f"[ACTION REQUIRED] {hint}")
    print(json.dumps(payload, ensure_ascii=False))


def _collect_apply_products(output_path) -> tuple[str, list[str]]:
    """Return ``(modified_arxml, [files])`` for the apply tool's report.

    Modern apply only emits the modified ARXML (same filename as the
    source — NOTES.md #38). We still probe for an accompanying
    ``<stem>_changes.xlsx`` purely for backward compatibility — if a
    downstream caller (or an older writer copy) did write one, we pick
    it up and forward it; otherwise the list contains just the ARXML.
    """
    from pathlib import Path as _Path
    modified = _Path(str(output_path))
    files = [str(modified)]
    legacy_changes_xlsx = modified.parent / f"{modified.stem}_changes.xlsx"
    if legacy_changes_xlsx.is_file():
        files.append(str(legacy_changes_xlsx))
    return str(modified), files


def _build_summary(module: str, changes: list, output_file: str, params_file: str) -> str:
    """Build a human-readable one-liner the LLM should quote verbatim.

    Explicitly spells out the ``changes=0`` case so the LLM stops inventing
    stories like "未找到有效的参数 Excel".  Any `changes==0` **after** a
    successful apply means the ARXML already matched every parameter in the
    sign-off Excel, which is a legitimate outcome, not a failure.
    """
    n = len(changes)
    canon = _MODULE_CANONICAL[module]
    params_name = Path(params_file).name if params_file else "(auto)"
    if n == 0:
        return (
            f"✓ {canon} apply SUCCESS — 0 changes: "
            f"ARXML 当前值已与 Excel（{params_name}）完全一致，无需再改。"
        )
    return (
        f"✓ {canon} apply SUCCESS — {n} changes written to "
        f"{Path(output_file).name}. 详细变更见 stdout JSON 的 details 字段。"
    )


def _run_stbm(args: argparse.Namespace) -> dict:
    from StbM.stbm_arxml_writer import apply_params_to_arxml
    output_path, changes = apply_params_to_arxml(
        params_file=args.params,
        arxml_file=args.arxml,
        output_file=args.output,
    )
    output_file, output_files = _collect_apply_products(output_path)
    return {
        "success": True,
        "module": "stbm",
        "changes": len(changes),
        "output_file": output_file,
        "output_files": output_files,
        "details": changes,
        "params_file": args.params,
        "arxml_file": args.arxml,
        "summary_line": _build_summary("stbm", changes, output_file, args.params),
    }


def _run_cantsyn(args: argparse.Namespace) -> dict:
    from CanTSyn.cantsyn_arxml_writer import apply_params_to_arxml
    output_path, changes = apply_params_to_arxml(
        params_file=args.params,
        arxml_file=args.arxml,
        output_file=args.output,
    )
    output_file, output_files = _collect_apply_products(output_path)
    return {
        "success": True,
        "module": "cantsyn",
        "changes": len(changes),
        "output_file": output_file,
        "output_files": output_files,
        "details": changes,
        "params_file": args.params,
        "arxml_file": args.arxml,
        "summary_line": _build_summary("cantsyn", changes, output_file, args.params),
    }


def main() -> None:
    _setup_logging()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        prog="timesync_apply.py",
        description="Apply confirmed TimeSync parameters to an ARXML file.",
    )
    parser.add_argument(
        "--module", "-m",
        choices=["stbm", "cantsyn"],
        required=True,
        help="Which TimeSync sub-module to target.",
    )
    parser.add_argument(
        "--params", "-p",
        default=None,
        help=(
            "Confirmed parameters (JSON from extractor, or the signed-off Excel). "
            "If omitted, auto-discovers the newest *_<Module>_*.xlsx under "
            "$SARA_PROJECT_OUTPUT_DIR/cubas_timesync_workflow/."
        ),
    )
    parser.add_argument(
        "--arxml", "-a",
        default=None,
        help=(
            "Existing ARXML file to patch. If omitted, looks for "
            "$SARA_PROJECT_INPUT_DIR/<Module>_EcucValues.arxml."
        ),
    )
    parser.add_argument(
        "--output", "-o",
        default=None,
        help=(
            "Output ARXML path. Defaults to "
            "<project>/Output/cubas_timesync_workflow/<source name>.arxml "
            "(NOTES.md #38 — keeps the source filename so PVER tooling "
            "can reuse it without renaming)."
        ),
    )

    args = parser.parse_args()

    if not args.params:
        auto = _pick_latest_params(args.module)
        if auto is None:
            _emit_needs(
                "needs_params",
                args.module,
                (
                    f"找不到 {_MODULE_CANONICAL[args.module]} 的参数 Excel。"
                    f"请确认已经提取过参数(应位于 <project>/Output/cubas_timesync_workflow/ 下)，"
                    f"或者显式传入 --params <xlsx 路径>。"
                ),
            )
            return
        args.params = str(auto)
        logging.getLogger("timesync").info(
            "auto-discovered --params: %s", args.params
        )

    if not args.arxml:
        preferred, candidates = _scan_input_arxmls(args.module)
        if preferred is None and not candidates:
            canonical = _MODULE_CANONICAL[args.module]
            pver_name = _MODULE_PVER_FILENAME.get(args.module, f"{canonical}_EcucValues.arxml")
            _emit_needs(
                "needs_arxml",
                args.module,
                (
                    f"找不到目标 ARXML。请把 {pver_name}（PVER 一致）或 "
                    f"{canonical}_EcucValues.arxml 放到 <project>/Input/ 下，"
                    f"或显式传入 --arxml <路径>。"
                ),
            )
            return
        if preferred is None:
            # Multiple ``cantsyn``-shaped baselines in Input — refuse
            # to guess. Force the user to disambiguate so we never
            # apply against the wrong baseline (the bug that produced
            # mismatched PVER replacement, NOTES.md #38 part 2).
            canonical = _MODULE_CANONICAL[args.module]
            pver_name = _MODULE_PVER_FILENAME.get(args.module, f"{canonical}_EcucValues.arxml")
            listing = "\n".join(f"  - {p.name}" for p in candidates)
            _emit_needs(
                "needs_arxml",
                args.module,
                (
                    f"在 <project>/Input/ 下发现 {len(candidates)} 份 "
                    f"{canonical} 形态的 ARXML，无法确定哪一份是 baseline。"
                    f"请显式传入 --arxml <绝对路径> 选一份。"
                    f"建议优先选与 PVER 一致的 {pver_name}（如有）。\n"
                    f"候选：\n{listing}"
                ),
                extra={
                    "available_files": [str(p) for p in candidates],
                    "preferred_filename": pver_name,
                },
            )
            return
        args.arxml = str(preferred)
        logging.getLogger("timesync").info(
            "auto-discovered --arxml: %s", args.arxml
        )

    try:
        if args.module == "stbm":
            result = _run_stbm(args)
        else:
            result = _run_cantsyn(args)

        print(f"\n  Apply complete ({result['module']}):")
        print(f"    Changes applied: {result['changes']}")
        for c in result["details"]:
            print(f"      - {c}")
        print(f"    Output: {result['output_file']}")
        print(json.dumps(result, ensure_ascii=False))
    except Exception as exc:
        logging.getLogger("timesync").exception("Apply failed")
        print(json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()