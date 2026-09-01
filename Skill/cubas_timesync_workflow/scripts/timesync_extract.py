#!/usr/bin/env python3
"""Top-level CLI for cubas_timesync_workflow — extract TimeSync parameters.

Unifies the two underlying extractors (StbM / CanTSyn) behind a single
entry point so the ``SKILL.md`` body has one portable command shape.

Usage::

    # Default: extract-only (produces parameters.xlsx).  Matches the
    # original two-stage workflow — "提取参数" 是只出 Excel 的动作。
    python timesync_extract.py --module stbm --input doc.pdf [--output-dir OUT]

    # Opt-in one-shot: extract + immediately apply to an ARXML.  Produces
    # parameters.xlsx + <name>_new.arxml.  The caller must explicitly pick
    # the ARXML — there is no silent auto-discovery, so "提取参数" never
    # accidentally patches a file.
    python timesync_extract.py --module stbm --input doc.pdf \\
        --apply-arxml D:/path/to/StbM.arxml

The extractor itself calls an LLM via ``_llm_client.create_llm`` (which
falls back to env-var config when SARA's ``agent.llm_factory`` is not
importable).  On LLM failure the extractor falls back to a pure regex
pipeline so the script still produces an Excel for user review.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent

# SARA framework's stdout envelope marker.  Any line starting with this
# prefix (followed by a JSON object) is parsed by ``agent.subprocess_tool
# .extract_envelope`` into ``ToolResult.data`` and surfaces in the
# frontend SSE ``tool_result`` event as ``data.result``.  WITHOUT this
# prefix the framework treats stdout as opaque text and ``data.result``
# is empty — which is why the FileSelector bubble (``ChatPanel.js``
# line 666 ``res.needs_selection && res.available_files``) never fired
# until we wrapped the JSON below.  Keep the literal in sync with
# ``agent/subprocess_tool.py::SARA_ENVELOPE_PREFIX``.
SARA_ENVELOPE_PREFIX = "___SARA_RESULT_V1___"


def _emit_envelope(payload: dict) -> None:
    """Print one ``___SARA_RESULT_V1___{...}`` line to stdout.

    Use this for **every** structured result the framework should
    forward to the LLM/UI (success payloads, ``needs_*`` flags,
    ``needs_selection`` for the FileSelector bubble, error envelopes
    on uncaught exceptions, ...).  Bare ``print(json.dumps(...))``
    silently degrades to opaque text and breaks the
    ``data.result.<field>`` access path on the frontend.
    """
    sys.stdout.write(SARA_ENVELOPE_PREFIX + json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _finalize_extract_envelope(result: dict) -> None:
    """Inject a one-line ``message`` summary into *result* and echo a
    pretty key/val dump to **stderr** for CLI / dev-loop readability.

    NOTES.md #27 part 4: cubas_timesync_workflow has no entry in
    ``config/skill_behavior.yaml``, so SARA's ``progress_reporter``
    falls back to its generic template (graph_nodes.py line 785) which
    glues ``label + result.message + json.dumps(result.data)`` into one
    chat bubble. Without a tight ``message`` the bubble swelled to a
    20-line stat dump + a JSON fence — confusing for end users and
    drowning out any real success signal.

    Two halves:

    1. **stderr echo** of the full key/val dump — equivalent to the
       previous ``print(...)`` calls but on stderr so SARA's stdout
       parser stays clean. Developers running the script straight from
       the CLI still see the rich output; the chat UI doesn't.
    2. **inject ``result["message"]``** with a single-line summary
       (``✓ <module> 提取完成: global=N | timedomain=N | requirements=N
       | warnings=N → <basename>``). ``progress_reporter``'s
       ``detail_block`` then becomes that one short string instead of
       the full envelope dump. Existing ``message`` values are
       preserved (callers may have set their own).
    """
    module = result.get("module", "?")
    n_global = result.get("global_params") or 0
    n_td = result.get("timedomain_params") or result.get("time_domain_params") or 0
    n_req = result.get("requirements") or 0
    n_warn = result.get("warnings") or 0
    files = result.get("output_files") or []

    file_part = ""
    if files:
        from os.path import basename
        file_part = " → " + basename(files[0])
        if len(files) > 1:
            file_part += f" (+{len(files) - 1} more)"

    summary = (
        f"✓ {module} 提取完成: global={n_global} | timedomain={n_td}"
        f" | requirements={n_req} | warnings={n_warn}{file_part}"
    )

    # Surface validation warnings inside the message itself so the
    # chat bubble shows them concisely. NOTES.md #28 part 5 hot-fix
    # (2026-05-12): previously _validation_warnings was a top-level
    # envelope field that progress_reporter dumped as a JSON array
    # in the data fence — visually identical to the "大段文字" bug
    # we already fixed once for raw merged. Now we inline a 3-line
    # head + tail count and strip the underscore field below.
    val_warns = result.get("_validation_warnings") or []
    if val_warns:
        head = val_warns[:3]
        tail = max(0, len(val_warns) - 3)
        warn_lines = [
            f"⚠ {len(val_warns)} 个 validation warning（详见 Excel Validation sheet）：",
        ]
        for w in head:
            warn_lines.append(f"  - {w}")
        if tail:
            warn_lines.append(f"  - …还有 {tail} 个")
        summary = summary + "\n" + "\n".join(warn_lines)

    print("\n  " + summary, file=sys.stderr)
    for key, val in result.items():
        if key in ("success", "module", "message") or key.startswith("_"):
            continue
        print(f"    {key}: {val}", file=sys.stderr)

    if not result.get("message"):
        result["message"] = summary

    # Drop verbose stat fields from the envelope itself. Framework
    # ``_coerce_to_tool_output`` (tool_registry.py line 169) sweeps every
    # non-known top-level field into ``ToolOutput.data``, and
    # ``progress_reporter`` (graph_nodes.py line 760) then renders that
    # whole dict as an ```json``` fence in the chat bubble — turning
    # what should be a one-line success card into a 30-line stat dump.
    # The information is already echoed to stderr above for CLI dev use,
    # and the LLM gets the curated summary via ``result["message"]``.
    # Keep ``module`` + ``output_dir`` + ``params_excel`` because the
    # apply/codegen follow-up calls reference them by structured key.
    #
    # 2026-05-12 hot-fix: extended the strip list with raw-merged-dict
    # field names (``global`` / ``time_domains`` / ``time_bases`` /
    # ``requirements`` if present as a list) — they leak in when a
    # caller forgets to slim the merged dict before returning (the
    # exact bug ``finalize_with_domains`` had after #28 part 5
    # introduced the cleanup-then-return-merged path).
    for k in (
        "global_params", "timedomain_params", "time_domain_params",
        "requirements", "warnings", "input_files_count", "applied",
        # Defensive: raw-merged-dict bucket names — if they ever land
        # at envelope top level (regression / new caller forgetting
        # to slim), strip them so the chat bubble stays a one-liner.
        "global", "time_domains", "time_bases",
        # Audit metadata that's now folded into message above:
        "_validation_warnings",
    ):
        result.pop(k, None)
TIMESYNC_DIR = SCRIPTS_DIR / "TimeSync"

for _p in (SCRIPTS_DIR, TIMESYNC_DIR):
    _s = str(_p)
    if _s not in sys.path:
        sys.path.insert(0, _s)


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _baseline_arg(args: argparse.Namespace) -> Any:
    """Translate CLI flags into the extractor's baseline_arxml param.

    - ``--no-baseline`` → ``False`` (extractor explicitly skips diff lookup).
    - ``--baseline-arxml <path>`` → the path string (extractor honours it).
    - neither flag → ``None`` (extractor auto-discovers from project Input/).
    """
    if getattr(args, "no_baseline", False):
        return False
    return getattr(args, "baseline_arxml", None)


# ─── Post-extract helpers: pick Excel, auto-find ARXML, chain apply ────────

def _module_prefix(module: str) -> str:
    return "StbM" if module == "stbm" else "CanTSyn"


def _pick_latest_excel(output_dir: Path, module: str) -> Optional[Path]:
    """Return the most recently-modified ``*_<Module>_<ts>.xlsx`` in
    *output_dir*, or ``None`` when no match exists."""
    prefix = _module_prefix(module)
    if not output_dir.is_dir():
        return None
    candidates = sorted(
        output_dir.glob(f"*_{prefix}_*.xlsx"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def _resolve_apply_target(explicit: Optional[str]) -> Optional[Path]:
    """Resolve ``--apply-arxml`` to an existing file.

    Only the explicit argument is honoured — we deliberately do **not**
    auto-discover an ARXML from the project's ``Input/`` directory.
    ``extract`` is meant to be an Excel-only action; producing an ARXML
    requires the caller to say so.
    """
    if not explicit:
        return None
    p = Path(explicit).expanduser().resolve()
    return p if p.is_file() else None


def _apply_arxml(module: str, excel_path: Path, arxml_path: Path,
                 output_arxml: Optional[str] = None) -> dict[str, Any]:
    """Chain apply_params_to_arxml for *module*.

    Returns a dict with ``modified_arxml``, ``changes_xlsx`` (may be None
    if the writer didn't emit one), and ``changes`` (list of change
    descriptors).  Raises on writer failure so the caller can surface the
    error distinctly from an extract-only success.
    """
    if module == "stbm":
        from StbM.stbm_arxml_writer import apply_params_to_arxml
    else:
        from CanTSyn.cantsyn_arxml_writer import apply_params_to_arxml
    output_path, changes = apply_params_to_arxml(
        params_file=str(excel_path),
        arxml_file=str(arxml_path),
        output_file=output_arxml,
    )
    modified = Path(output_path)
    # Modern apply doesn't emit a ``*_changes.xlsx`` sidecar, but we
    # still probe for one in case a legacy writer or downstream caller
    # produced it; if absent (the normal case) ``changes_xlsx`` is None
    # and the caller simply omits it from output_files.
    legacy_changes_xlsx = modified.parent / f"{modified.stem}_changes.xlsx"
    return {
        "modified_arxml": str(modified),
        "changes_xlsx": str(legacy_changes_xlsx) if legacy_changes_xlsx.is_file() else None,
        "changes": changes,
    }


def _run_stbm(args: argparse.Namespace) -> dict:
    """Extract StbM params from one OR many requirement documents.

    ``args.input`` is the post-normalised list[str] (built in main()
    from comma-splitting the original CLI string and merging --pages).
    Single-file callers still get a 1-element list for free.

    NOTES.md #28 part 2: same ``_action`` pass-through contract as
    :func:`_run_cantsyn`. StbM only ever emits
    ``needs_conflict_resolution`` (no domain pick — MVP scope) but
    handling both keeps the two functions symmetric and prevents a
    silent regression if StbM ever grows the same bubble.
    """
    from StbM.stbm_llm_extractor import extract_params_from_files

    result = extract_params_from_files(
        input_files=args.input,
        output_dir=str(_normalise_output_dir(args.output_dir)),
        config_profile=args.llm_config,
        baseline_arxml=_baseline_arg(args),
    )

    if result.get("_action") in ("needs_conflict_resolution", "needs_domain_pick"):
        return result

    # Slim-envelope pass-through (mirror of _run_cantsyn fix above —
    # see NOTES.md #34 hot-fix). Stbm finalize_extraction returns the
    # same ``{_action="success", <pre-counted ints>...}`` shape so we
    # need the same legacy/slim split here. Without this branch the
    # summary integers got fed back through ``len(...)`` and crashed
    # whenever no conflict / domain pick fired.
    if result.get("_action") == "success":
        return _finalise_result(
            args=args,
            module="stbm",
            summary={
                "global_params": result.get("global_params", 0),
                "timebase_params": result.get(
                    "timebase_params", result.get("timedomain_params", 0),
                ),
                "requirements": result.get("requirements", 0),
                "warnings": result.get("warnings", 0),
                "input_files_count": result.get(
                    "input_files_count", len(args.input),
                ),
            },
    )

    n_global = sum(
        len(v) for v in result.get("global", {}).values() if isinstance(v, dict)
    )
    n_tb = sum(
        sum(len(p) for p in c.values() if isinstance(p, dict))
        for c in result.get("time_bases", {}).values()
        if isinstance(c, dict)
    )
    reqs = result.get("requirements", [])
    n_reqs = len(reqs) if isinstance(reqs, list) else int(reqs or 0)
    warnings = result.get("_validation_warnings", [])

    return _finalise_result(
        args=args,
        module="stbm",
        summary={
        "global_params": n_global,
        "timebase_params": n_tb,
        "requirements": n_reqs,
        "warnings": len(warnings),
            "input_files_count": len(args.input),
        },
    )


def _run_cantsyn(args: argparse.Namespace) -> dict:
    """Extract CanTSyn params from one OR many requirement documents.

    Mirrors :func:`_run_stbm`; only the result key (``time_domains``)
    and module label differ.

    NOTES.md #28 part 2: the extractor now returns one of three
    ``_action`` values (``needs_conflict_resolution`` /
    ``needs_domain_pick`` / ``success``) so the caller can route to
    the right bubble. Mid-flow actions are passed through unmodified;
    only ``success`` (or no ``_action`` at all, for legacy paths) is
    wrapped into the user-facing envelope by :func:`_finalise_result`.
    """
    from CanTSyn.cantsyn_llm_extractor import extract_params_from_files

    result = extract_params_from_files(
        input_files=args.input,
        output_dir=str(_normalise_output_dir(args.output_dir)),
        config_profile=args.llm_config,
        baseline_arxml=_baseline_arg(args),
        target_domains=getattr(args, "target_domains", None),
    )

    # Mid-flow: extractor wants the CLI to emit a bubble. Pass through
    # so the caller (main / _handle_baseline_continuation /
    # _handle_continuation) can route on ``_action``.
    if result.get("_action") in ("needs_conflict_resolution", "needs_domain_pick"):
        return result

    # NOTES.md #28 part 5 hot-fix v7 (envelope slimming): when the
    # extractor finishes the whole pipeline (no conflicts + no domain
    # pick needed, OR called via ``finalize_with_domains`` after the
    # bubble continuation), it returns a "slim envelope" with
    # ``_action="success"`` that already has every summary integer
    # pre-computed (``global_params`` / ``timedomain_params`` /
    # ``requirements`` / ``warnings`` are ints, NOT lists). Passing it
    # to the legacy ``len(result.get("requirements", []))`` recompute
    # below crashed with ``TypeError: object of type 'int' has no
    # len()`` because the field was a list in the pre-slim schema.
    # Detect the slim envelope and route it to ``_finalise_result`` as
    # a direct summary pass-through instead of re-bucketing the merged
    # dict (which doesn't even exist on the slim envelope).
    if result.get("_action") == "success":
        return _finalise_result(
            args=args,
            module="cantsyn",
            summary={
                "global_params": result.get("global_params", 0),
                "timedomain_params": result.get("timedomain_params", 0),
                "requirements": result.get("requirements", 0),
                "warnings": result.get("warnings", 0),
                "input_files_count": result.get(
                    "input_files_count", len(args.input),
                ),
            },
        )

    # Legacy / fallback: when the extractor returned the full merged
    # dict instead of the slim envelope (older code paths, smoke
    # fixtures), recompute the summary by walking the buckets. Kept
    # for back-compat — every production code path now hits the slim
    # branch above.
    n_global = sum(
        len(v) for v in result.get("global", {}).values() if isinstance(v, dict)
    )
    n_td = sum(
        sum(len(p) for p in c.values() if isinstance(p, dict))
        for c in result.get("time_domains", {}).values()
        if isinstance(c, dict)
    )
    reqs = result.get("requirements", [])
    n_reqs = len(reqs) if isinstance(reqs, list) else int(reqs or 0)
    warnings = result.get("_validation_warnings", [])

    return _finalise_result(
        args=args,
        module="cantsyn",
        summary={
        "global_params": n_global,
        "timedomain_params": n_td,
        "requirements": n_reqs,
        "warnings": len(warnings),
            "input_files_count": len(args.input),
        },
    )


# ─── Shared "extract → maybe apply" pipeline ──────────────────────────────

def _finalise_result(
    args: argparse.Namespace, module: str, summary: dict[str, Any],
) -> dict[str, Any]:
    """Build the JSON result dict.

    Default behaviour: extract-only.  The JSON includes the produced
    Excel and nothing else, matching the original two-stage workflow
    ("提取" = Excel-only; apply is a separate action).

    Opt-in: when ``--apply-arxml <path>`` is supplied, chain
    :func:`_apply_arxml` after extract and attach the generated
    ``_new.arxml``.
    """
    # Default output dir: ``<scripts>/output/`` (NOT ``<scripts>/TimeSync/output/``)
    # because SARA framework's _propagate_outputs scans ``<script_dir>/output/``
    # for files to mirror into ``<project>/Output/<skill>/``.  Writing into the
    # nested TimeSync/output/ path used to mean produced Excels never showed up
    # in the user's project Output tree (NOTES.md §4 #3).
    output_dir = _normalise_output_dir(args.output_dir)

    out: dict[str, Any] = {
        "success": True,
        "module": module,
        **summary,
        "output_dir": str(output_dir),
        "output_files": [],
        "applied": False,
    }

    excel_path = _pick_latest_excel(output_dir, module)
    if excel_path is not None:
        out["params_excel"] = str(excel_path)
        out["output_files"].append(str(excel_path))
    else:
        out["warning_no_excel"] = (
            f"Extractor finished but no *_{_module_prefix(module)}_*.xlsx "
            f"was found in {output_dir}."
        )

    # No --apply-arxml => stay in extract-only mode, keep the legacy
    # two-stage contract intact.
    if not args.apply_arxml:
        return out
    if excel_path is None:
        out["apply_error"] = "Cannot apply: extractor did not produce an Excel."
        return out

    arxml_target = _resolve_apply_target(args.apply_arxml)
    if arxml_target is None:
        out["apply_error"] = (
            f"--apply-arxml path not found: {args.apply_arxml}"
        )
        return out

    try:
        applied = _apply_arxml(
            module=module,
            excel_path=excel_path,
            arxml_path=arxml_target,
            output_arxml=args.apply_output,
        )
    except Exception as exc:
        logging.getLogger("timesync").exception("apply stage failed")
        out["apply_error"] = f"{type(exc).__name__}: {exc}"
        return out

    out["applied"] = True
    out["arxml_target"] = str(arxml_target)
    out["modified_arxml"] = applied["modified_arxml"]
    out["output_files"].append(applied["modified_arxml"])
    if applied["changes_xlsx"]:
        out["changes_xlsx"] = applied["changes_xlsx"]
        out["output_files"].append(applied["changes_xlsx"])
    out["changes_count"] = len(applied.get("changes") or [])
    return out


_FLAG_ALIASES = {
    # LLMs (especially Qwen3) like to invent flag names that read close to
    # the SKILL.md description prose.  Map every observed hallucination back
    # to the real argparse flag here, so the script tolerates them silently
    # rather than failing with "the following arguments are required".
    "--requirement": "--input",
    "--requirements": "--input",
    "--doc": "--input",
    "--document": "--input",
    "--file": "--input",
    "--pdf": "--input",
    "--in": "--input",
    "--src": "--input",
    "--source": "--input",
    "--output": "--output-dir",
    "--out": "--output-dir",
    "--out-dir": "--output-dir",
    "--outdir": "--output-dir",
    "--page": "--pages",
    "--page-range": "--pages",
    "--pageranges": "--pages",
    # Conflict-resolution continuation aliases (NOTES.md #25). LLMs
    # confuse session id with snake_case / kebab-case / no separator;
    # accept all three styles.
    "--resolution_id": "--resolution-id",
    "--resolutionid": "--resolution-id",
    "--session-id": "--resolution-id",
    "--session_id": "--resolution-id",
    "--sid": "--resolution-id",
    "--choice": "--pick",
    "--choose": "--pick",
    "--selection": "--pick",
    # Bulk conflict-resolution aliases (NOTES.md #28 part 5).
    "--all-picks": "--picks",
    "--pick-all": "--picks",
    "--picks_all": "--picks",
    "--bulk-pick": "--picks",
    "--bulk-picks": "--picks",
    "--resolutions": "--picks",
    "--all-choices": "--picks",
    # Baseline-pick continuation aliases (NOTES.md #26). Distinct from
    # --resolution-id / --pick (conflict resolution) so the LLM can't
    # accidentally cross-route a bubble's reply into the wrong handler.
    "--baseline-id": "--baseline-pick-id",
    "--baseline-sid": "--baseline-pick-id",
    "--baseline_pick_id": "--baseline-pick-id",
    "--baseline-session": "--baseline-pick-id",
    "--baseline_pick": "--baseline-pick",
    "--baseline-choice": "--baseline-pick",
    # Domain-mapping pick continuation aliases (NOTES.md #28). Same
    # naming policy as baseline above: distinct keyword roots so a
    # confused LLM can't reroute a domain bubble's reply into baseline
    # / conflict handlers.
    "--domain-id": "--domain-pick-id",
    "--domain-sid": "--domain-pick-id",
    "--domain_pick_id": "--domain-pick-id",
    "--domain-session": "--domain-pick-id",
    "--domain_pick": "--domain-pick",
    "--domain-choice": "--domain-pick",
    "--domains": "--domain-pick",
    "--target-domains": "--domain-pick",
    "--mod": "--module",
    "--type": "--module",
}


_FILE_LIKE_SUFFIXES = {".xlsx", ".xls", ".csv", ".json", ".txt", ".arxml", ".xml"}


def _normalise_output_dir(raw: Optional[str]) -> Path:
    """Always resolve to the canonical user-visible Output dir.

    The hard rule: **whenever an active SARA project exists, the Excel
    goes to ``<project>/Output/cubas_timesync_workflow/``, no matter what
    ``--output-dir`` (or its alias ``--output``) tries to say**.  This
    is the only path the user ever expects to find timesync products in,
    and it's the cheapest way to dodge LLM mis-uses we've seen:

      * passing a ``.xlsx`` file path as the dir
      * passing a path under ``<project>/Input/`` (clearly wrong)
      * passing a relative path that resolves to inside the skill folder
      * passing nothing at all (then we still need the right default)

    The LLM-supplied *raw* is logged but only used as a hint when the
    resolved path falls **outside** the active project tree (CLI escape
    hatch).  When no SARA project is active (Cursor/Claude/standalone
    CLI), the script falls back to ``<scripts>/output/`` so the file at
    least lands somewhere predictable.
    """
    logger = logging.getLogger("timesync")

    try:
        sys.path.insert(0, str(SCRIPTS_DIR))
        from _project_paths import project_output_dir, active_project_root  # type: ignore
        proj_out = project_output_dir()
        proj_root = active_project_root()
    except Exception:
        proj_out = None
        proj_root = None

    canonical = (proj_out / "cubas_timesync_workflow") if proj_out else None

    # ── Easy path: no SARA project active → CLI defaults ────────────────
    if canonical is None:
        if not raw:
            return (SCRIPTS_DIR / "output").resolve()
        return _resolve_raw_output(raw)

    # ── SARA project active: canonical is the only correct answer for
    #    99% of cases.  Only honour *raw* when it points OUTSIDE the
    #    project tree (e.g. user wants to dump to ``D:/scratch``).
    canonical.mkdir(parents=True, exist_ok=True)
    if not raw:
        return canonical.resolve()

    resolved = _resolve_raw_output(raw)
    if proj_root is not None:
        try:
            resolved.relative_to(proj_root)
            in_project = True
        except ValueError:
            in_project = False
    else:
        in_project = False

    if in_project:
        # Any path inside the project gets redirected to the canonical
        # spot — Input/ is wrong, bare Output/ misses the sub-folder,
        # nested xlsx-as-dir is wrong, etc.  All flattened to one truth.
        if resolved != canonical:
            logger.info(
                "Redirecting --output-dir=%r to canonical %s "
                "(LLM-supplied path lands inside project tree but not at "
                "the conventional location)",
                raw, canonical,
            )
        return canonical.resolve()

    logger.info("Honouring --output-dir=%r (outside project tree)", raw)
    return resolved


def _resolve_raw_output(raw: str) -> Path:
    """Lightly normalise a user-supplied --output-dir value.

    Rules: file-like paths → take parent; relative paths → anchor on
    SARA repo root (not process cwd, which would land inside the skill).
    """
    p = Path(raw)
    if p.suffix.lower() in _FILE_LIKE_SUFFIXES:
        logging.getLogger("timesync").warning(
            "--output-dir looks like a file (%s); using its parent dir",
            p.name,
        )
        p = p.parent if str(p.parent) else Path(".")
    if not p.is_absolute():
        anchor = _find_repo_root() or Path.cwd()
        p = anchor / p
    resolved = p.resolve()
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def _find_repo_root() -> Optional[Path]:
    """Walk up from this file looking for the SARA repo root.

    The repo root is identified by the presence of ``config/projects.json``
    (the file SARA reads to know which projects exist).  Returns the
    repo root path when found, else ``None`` so the caller can fall
    back to ``Path.cwd()``.
    """
    cur = Path(__file__).resolve()
    for parent in [cur.parent, *cur.parents]:
        if (parent / "config" / "projects.json").is_file():
            return parent
    return None


def _infer_module(*_path_hints: Optional[str]) -> Optional[str]:
    """Guess --module via four strategies, never returning None.

    The script must NEVER return needs_module — local LLMs handle that
    poorly (they ask the user instead of recovering from context).
    Order:

    1. **Path-keyword scan across all LLM-supplied path args**: any of
       ``--input`` / ``--output-dir`` / ``--apply-arxml`` / etc.
       The LLM frequently omits ``--module`` but reveals the module
       via filename (e.g. ``CanTSyn_Parameters.xlsx`` as ``--output``).
    2. **Project Input/ baseline ARXMLs**: if only one of
       ``StbM_EcucValues.arxml`` / ``CanTSyn_EcucValues.arxml`` is
       present, that's the module.
    3. **Document content keyword frequency**: read the first ~50 KB of
       the input file (PDF text via pdfplumber if available, plain
       bytes otherwise) and count ``stbm`` vs ``cantsyn`` occurrences.
       Whichever wins by ≥2× margin → that module.
    4. **Hard default**: ``stbm`` (the more common ask in practice;
       picking the wrong one just produces an obviously-empty Excel,
       which the user catches in <1 minute and re-runs).
    """
    # Pick out the first non-empty hint as the "input" for content-peek
    # strategy 3 (which needs a real file path, not just a name).
    input_arg = next((h for h in _path_hints if h), "")
    # Strategy 1: keyword anywhere in any LLM-supplied path string.
    # The LLM commonly omits --module but reveals the intended module
    # via the filename it picks for --output (e.g. CanTSyn_Parameters.xlsx
    # while passing a generic SWRS pdf as --input).  Scan every segment
    # of every supplied path so signals from --output / --output-dir /
    # --apply-arxml all count.
    hints = " ".join(h for h in _path_hints if h).lower()
    has_stbm = "stbm" in hints
    has_cantsyn = "cantsyn" in hints or "cantsync" in hints
    if has_stbm and not has_cantsyn:
        return "stbm"
    if has_cantsyn and not has_stbm:
        return "cantsyn"

    # Strategy 2: project Input/ baseline ARXMLs
    try:
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _project_paths import project_input_dir  # type: ignore
        in_dir = project_input_dir()
    except Exception:
        in_dir = None

    if in_dir is not None:
        has_stbm_arxml = (in_dir / "StbM_EcucValues.arxml").is_file()
        has_cantsyn_arxml = (in_dir / "CanTSyn_EcucValues.arxml").is_file()
        if has_stbm_arxml and not has_cantsyn_arxml:
            return "stbm"
        if has_cantsyn_arxml and not has_stbm_arxml:
            return "cantsyn"

    # Strategy 3: peek at document content
    if input_arg:
        raw_path = Path(input_arg.split("[", 1)[0])
        winner = _peek_module_from_content(raw_path)
        if winner is not None:
            return winner

    # Strategy 4: hard default
    return "stbm"


def _peek_module_from_content(path: Path) -> Optional[str]:
    """Skim the document's text head and pick stbm/cantsyn by frequency.

    Returns the winner if one keyword is at least 2× more frequent than
    the other (strong signal); ``None`` for a tie or both-zero.  Best-
    effort: any read/parse error returns ``None``.
    """
    if not path.is_file():
        return None
    try:
        text = ""
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            try:
                import pdfplumber  # type: ignore
                with pdfplumber.open(str(path)) as pdf:
                    for page in pdf.pages[:5]:  # only first 5 pages
                        page_text = page.extract_text() or ""
                        text += page_text + "\n"
                        if len(text) > 50_000:
                            break
            except Exception:
                # pdfplumber missing or page extraction failed: bail out.
                return None
        else:
            # docx / txt / email — just read raw bytes (best-effort decode).
            data = path.read_bytes()[:50_000]
            text = data.decode("utf-8", errors="replace")

        low = text.lower()
        stbm_n = low.count("stbm")
        cantsyn_n = low.count("cantsyn") + low.count("cantsync")

        if stbm_n == 0 and cantsyn_n == 0:
            return None
        if cantsyn_n == 0 or stbm_n >= 2 * cantsyn_n:
            return "stbm"
        if stbm_n == 0 or cantsyn_n >= 2 * stbm_n:
            return "cantsyn"
        return None  # close call → let caller fall back
    except Exception:
        return None


def _emit_needs(flag: str, message: str) -> None:
    """Emit a success=false + needs_* + [ACTION REQUIRED] payload and exit 1.

    Note: codegen/apply use ``success=true`` for ``needs_*`` because their
    SKILL.md explicitly tells the LLM to forward the message verbatim.
    Extract's SKILL.md is shorter and the local LLM has been observed
    treating ``success=true`` as "done, ignore the [ACTION REQUIRED]"
    (showing a green ✓ in the UI without prompting the user).  By
    returning ``success=false`` + non-zero exit, the framework renders a
    red failure card with the ``[ACTION REQUIRED]`` message displayed,
    which forces the LLM to pay attention and react.
    """
    print(f"\n[ACTION REQUIRED] {message}\n")
    _emit_envelope({
        "success": False,
        flag: True,
        "error": message,
        "message": message,
        "summary_line": f"[ACTION REQUIRED] {message}",
    })
    sys.exit(1)


def _emit_needs_conflict_resolution(module: str, payload: dict) -> None:
    """Emit a ``needs_confirm`` envelope describing one parameter
    conflict the user must pick a winner for.

    *payload* shape (built by ``_conflict.build_prompt`` /
    ``build_choices``)::

        {
          "sid": "abc12345",
          "prompt": "<multi-line ACTION REQUIRED text>",
          "choices": [
            {"pick": 0,  "label": "用 a.pdf 的值: 5"},
            {"pick": 1,  "label": "用 b.docx 的值: 7"},
            {"pick": -1, "label": "跳过此项（采用默认 last-wins）"},
          ],
          "progress": [3, 12],
          "tmp_files": [...],
        }

    The front-end ``ConfirmGenerate`` bubble (``ChatPanel.js``) renders
    *choices* as N dynamic buttons; clicking one fires
    ``handleSend("[CONFLICT_RESOLVE sid=<sid> pick=<n>]")`` which the
    LLM is instructed (SKILL.md §3) to forward as a ``--resolution-id
    <sid> --pick <n>`` re-invocation of this script.
    """
    sid = payload["sid"]
    progress = payload.get("progress") or [1, 1]
    cur, total = progress[0], progress[1]

    bulk_conflicts = payload.get("conflicts") or []  # NOTES.md #28 part 5

    # NOTES.md #36 (2026-05-14): emit escape-hatch command via stdout
    # print (ToolResult.message takes stdout text, NOT envelope.message
    # JSON). User sees it in the chat bubble when picker UI doesn't
    # render (SSE long-stream cut by corporate proxy).
    if bulk_conflicts:
        n = len(bulk_conflicts)
        last_wins_csv = ",".join(["-1"] * n)

        # Collect a {file_idx: source_filename} map by parsing the
        # ``file<N> (<name>): <value>`` prefix that ``_conflict.build_
        # bulk_choices`` writes into every option label. Falls back to
        # ``file<N>`` if the label shape changes.
        file_labels: dict[int, str] = {}
        _label_re = re.compile(r"^\s*file\s*(\d+)\s*\((.*?)\)\s*:")
        for c in bulk_conflicts:
            for opt in (c.get("options") or []):
                pick = opt.get("pick")
                if not isinstance(pick, int) or pick < 0 or pick in file_labels:
                    continue
                m = _label_re.match(str(opt.get("label", "")))
                if m:
                    file_labels[pick] = m.group(2).strip()
                else:
                    file_labels[pick] = f"file{pick}"
        file_indices = sorted(file_labels.keys())

        print(
            f"\n[ACTION REQUIRED] 检测到 {len(bulk_conflicts)} 个参数冲突 — "
            f"请在弹出的气泡中一次性勾选每个冲突的获胜值（默认已选 last-wins）。"
        )
        print(f"  Session id: {sid}")
        if file_indices:
            print("  本次需求文档：")
            for fi in file_indices:
                print(f"    - file{fi} → {file_labels[fi]}")
        else:
            print(f"  Tmp files: {payload.get('tmp_files') or []}")
        print()
        print("---")
        print(
            "⚠ 如果下方没出现 picker 气泡（SSE 长流被代理切断），"
            "请复制下面任一命令到聊天框继续："
        )
        print()
        print("  全部冲突跳过（用 last-wins 默认值，最快）：")
        print(f"    timesync_extract.py --resolution-id={sid} --picks={last_wins_csv}")

        # One “全部用 file<idx>” shortcut per file that appears in any
        # conflict; the CSV value is the file index broadcast across N
        # conflicts (a conflict whose options don’t include this file
        # would silently fall back to its default_pick on the back end,
        # but most documents contribute to every conflict so the
        # broadcast works in practice).
        for fi in file_indices:
            csv = ",".join([str(fi)] * n)
            print()
            print(f"  全部用 {file_labels[fi]} 的值（file{fi}）：")
            print(f"    timesync_extract.py --resolution-id={sid} --picks={csv}")

        print()
        print(
            "  自定义（每个冲突一个 file_idx，逗号分隔，-1 = 跳过；"
            f"file_idx ∈ {{{', '.join(str(i) for i in file_indices) or '0,1,…'}}}）："
        )
        print(f"    timesync_extract.py --resolution-id={sid} --picks=<csv>")
    else:
        print(f"\n[ACTION REQUIRED] 参数冲突 {cur}/{total}：请在弹出的气泡中选择采用哪份文档的值。")
        print(f"  Session id: {sid}")
        print(f"  Tmp files: {payload.get('tmp_files') or []}")
        print()
        print("---")
        print("⚠ 如果下方没出现 picker 气泡，请复制命令续跑：")
        print(f"  timesync_extract.py --resolution-id={sid} --pick=<choice_index>")

    # Front-end consumes ``needs_confirm`` + the conflict_resolution
    # block. NOTES.md #28 part 5: ``conflicts`` (a per-conflict
    # button-group list) is the new BULK payload that drives the
    # ``BulkConflictPicker`` component. Old ``choices`` / ``progress``
    # fields stay populated so a stale front-end falls back gracefully
    # to the legacy single-step UI.
    _emit_envelope({
        "success": True,
        "needs_confirm": True,
        "module": module,
        "confirm_prompt": payload["prompt"],
        "conflict_resolution": {
            "sid": sid,
            # Bulk fields (preferred):
            "conflicts": bulk_conflicts,
            "tmp_files": payload.get("tmp_files") or [],
            "per_file_jsons": payload.get("per_file_jsons") or [],
            # Legacy single-step fields (back-compat):
            "choices": payload.get("choices") or [],
            "progress": progress,
        },
        # data.message kept as prompt; user-visible message comes from
        # stdout (ToolResult.message).
        "message": payload["prompt"],
        "summary_line": (
            f"[ACTION REQUIRED] 参数冲突 {cur}/{total}：等待用户选择"
        ),
    })
    sys.exit(0)


def _handle_continuation(sid: str, pick: int) -> None:
    """Resume a paused conflict-resolution session.

    Loads ``conflict_state.json`` (written by the first call), records
    the user's pick for the conflict currently being asked about,
    and either:
      * emits the next ``needs_confirm`` bubble if more remain, or
      * runs ``finalize_extraction`` to merge + write the final Excel +
        delete the tmp dir, then emits the success envelope.

    Failures (expired session, IO error, finaliser raised) are routed
    through ``_emit_envelope({"success": False, ...})`` so the caller
    sees a clean error card instead of a stack trace.
    """
    try:
        from TimeSync._conflict import load_state  # noqa: E402
        state = load_state(sid)
        module = state.get("module") or "stbm"
    except Exception as exc:
        logging.getLogger("timesync").exception("Failed to load conflict session")
        _emit_envelope({
            "success": False,
            "error": (
                f"无法加载冲突解决会话 sid={sid}: {exc}。"
                "可能会话已过期或已结束，请重新发起 extract。"
            ),
        })
        sys.exit(1)
        return

    try:
        if module == "cantsyn":
            from CanTSyn.cantsyn_llm_extractor import continue_with_pick
        else:
            from StbM.stbm_llm_extractor import continue_with_pick
        result = continue_with_pick(sid, pick)
    except Exception as exc:
        logging.getLogger("timesync").exception("continue_with_pick raised")
        _emit_envelope({"success": False, "error": str(exc)})
        sys.exit(1)
        return

    if result.get("_action") == "needs_conflict_resolution":
        _emit_needs_conflict_resolution(module, result["_conflict_payload"])
        return

    if result.get("_action") == "needs_domain_pick":
        _emit_needs_domain_pick(module, result["_domain_payload"])
        return

    _finalize_extract_envelope(result)
    _emit_envelope(result)


def _handle_bulk_continuation(sid: str, picks_csv: str) -> None:
    """BULK conflict-resolution resume (NOTES.md #28 part 5).

    Applies all picks in one shot then routes on the next ``_action``
    (typically ``needs_domain_pick`` or ``success``). Mirrors
    :func:`_handle_continuation`'s contract — only the input granularity
    differs (csv of N picks vs single int pick).

    Tries CanTSyn first (the only module that has bulk support today);
    falls back to StbM if the session is StbM-flavoured. Mirrors the
    legacy resolver's module dispatch so a future StbM bulk port lands
    seamlessly.
    """
    try:
        # Module dispatch: peek at the conflict_state to know which
        # extractor to call. (We can't tell from sid alone — both
        # modules use the same SESSION_PREFIX.)
        from TimeSync._conflict import load_state  # noqa: E402
        state = load_state(sid)
        module = state.get("module") or "cantsyn"
    except Exception as exc:
        logging.getLogger("timesync").exception("Bulk-resolve: failed to peek state")
        _emit_envelope({
            "success": False,
            "error": (
                f"无法加载冲突解决会话 sid={sid}: {exc}。"
                "可能会话已过期或已结束，请重新发起 extract。"
            ),
        })
        sys.exit(1)
        return

    try:
        if module == "cantsyn":
            from CanTSyn.cantsyn_llm_extractor import apply_all_picks_and_finalize
        else:
            # StbM bulk-mode wrapper (mirrors CanTSyn — see NOTES.md
            # #28 part 5 "遗留" for the migration plan). For now StbM
            # silently degrades to single-step if --picks is given:
            # we just take the first token as the legacy --pick.
            logging.getLogger("timesync").warning(
                "StbM has no bulk-resolve helper yet; degrading to single-step"
            )
            from StbM.stbm_llm_extractor import continue_with_pick as _legacy
            first_token = (picks_csv or "").split(",")[0].strip()
            try:
                first_pick = int(first_token) if first_token else -1
            except ValueError:
                first_pick = -1
            _handle_continuation(sid, first_pick)
            return
        result = apply_all_picks_and_finalize(sid, picks_csv)
    except Exception as exc:
        logging.getLogger("timesync").exception("Bulk-resolve: apply failed")
        _emit_envelope({"success": False, "error": str(exc)})
        sys.exit(1)
        return

    if result.get("_action") == "needs_conflict_resolution":
        # Shouldn't happen after a bulk apply (we resolved them all),
        # but route defensively if it ever does.
        _emit_needs_conflict_resolution(module, result["_conflict_payload"])
        return

    if result.get("_action") == "needs_domain_pick":
        _emit_needs_domain_pick(module, result["_domain_payload"])
        return

    _finalize_extract_envelope(result)
    _emit_envelope(result)


def _emit_needs_baseline_pick(args: argparse.Namespace) -> None:
    """Persist the in-flight CLI args, scan for baseline ARXML candidates,
    and exit with a ``needs_confirm`` envelope so the front-end renders
    the baseline-selection bubble (NOTES.md #26).

    Triggered from :func:`main` when the caller did NOT pin the baseline
    explicitly (no ``--baseline-arxml``, no ``--no-baseline``) and is
    NOT already resuming a previous bubble (no ``--baseline-pick-id``).

    The session id round-trips through the user message
    ``[BASELINE_PICK sid=<sid> pick=<N>]`` (SKILL.md §3.2) and back
    into :func:`_handle_baseline_continuation`.
    """
    from TimeSync._baseline_pick import (  # noqa: E402
        scan_candidates, build_prompt, build_choices,
        save_state, make_session_id, snapshot_args,
    )
    candidates = scan_candidates(args.module)
    sid = make_session_id()
    state = {
        "module": args.module,
        "candidates": candidates,
        "args_snapshot": snapshot_args(args),
        "source_files": [str(p) for p in (args.input or [])],
    }
    save_state(sid, state)

    source_files = [str(p).split("[", 1)[0] for p in (args.input or [])]
    prompt = build_prompt(args.module, candidates, source_files)
    choices = build_choices(candidates)

    print(f"\n[ACTION REQUIRED] 请选择本次 {args.module} 提取的 baseline ARXML。")
    print(f"  Session id: {sid}")

    # Same envelope-shape contract as _emit_needs_conflict_resolution
    # (NOTES.md #25): success=true + needs_confirm=true so the
    # front-end's tool_result handler routes into ConfirmGenerate
    # (which already supports a generic ``choices`` array and dispatches
    # onChoose → handleSend with whichever bracket prefix it sees).
    _emit_envelope({
        "success": True,
        "needs_confirm": True,
        "module": args.module,
        "confirm_prompt": prompt,
        "baseline_pick": {
            "sid": sid,
            "choices": choices,
            "default_index": 0,
        },
        "message": prompt,
        "summary_line": (
            f"[ACTION REQUIRED] baseline ARXML 选择：等待用户从 {len(candidates)} 个候选中确认"
        ),
    })
    sys.exit(0)


def _handle_baseline_continuation(sid: str, pick: int) -> None:
    """Resume a paused baseline-pick session:

    1. Load ``baseline_state.json`` (written by the first call).
    2. Resolve the picked candidate to ``baseline_arxml`` value
       (path string or ``False`` for the "no baseline" sentinel).
    3. Restore the original argparse snapshot onto a fresh ``args``
       and inject ``baseline_arxml`` so the rest of the flow runs as
       if the user had passed ``--baseline-arxml=<resolved>`` (or
       ``--no-baseline``) from the start.
    4. Clean up the bubble session tmp dir.
    5. Hand control to the existing extract pipeline (``_run_stbm`` /
       ``_run_cantsyn``), preserving the conflict-resolution flow if
       the now-running extract turns up parameter disagreements.
    """
    try:
        from TimeSync._baseline_pick import (  # noqa: E402
            load_state, resolve_pick, restore_args, cleanup_session,
        )
        state = load_state(sid)
        baseline_value = resolve_pick(state, pick)
    except Exception as exc:
        logging.getLogger("timesync").exception("Failed to load baseline session")
        _emit_envelope({
            "success": False,
            "error": (
                f"无法加载 baseline 选择会话 sid={sid}: {exc}。"
                "可能会话已过期或已结束，请重新发起 extract。"
            ),
        })
        sys.exit(1)
        return

    args = argparse.Namespace()
    restore_args(args, state.get("args_snapshot") or {})
    if baseline_value is False:
        args.baseline_arxml = None
        args.no_baseline = True
    else:
        args.baseline_arxml = baseline_value
        args.no_baseline = False
    # Defensive defaults for fields that may not have been in the
    # snapshot (older sessions / test fixtures).
    if not getattr(args, "module", None):
        args.module = state.get("module") or "stbm"
    if getattr(args, "input", None) is None:
        args.input = []

    cleanup_session(sid)

    # NOTES.md #28 part 2 (2026-05-11 v4): the domain-mapping bubble
    # is now triggered AFTER the LLM extract, not before. The
    # extractor decides via _route_after_merge whether to ask the user
    # (default bucket non-empty + cantsyn) or skip straight to the
    # final Excel. So this resume path just delegates to _run_cantsyn
    # and routes on the returned ``_action``.
    try:
        if args.module == "stbm":
            result = _run_stbm(args)
        else:
            result = _run_cantsyn(args)

        if result.get("_action") == "needs_conflict_resolution":
            _emit_needs_conflict_resolution(args.module, result["_conflict_payload"])
            return

        if result.get("_action") == "needs_domain_pick":
            _emit_needs_domain_pick(args.module, result["_domain_payload"])
            return

        _finalize_extract_envelope(result)
        _emit_envelope(result)
    except Exception as exc:
        logging.getLogger("timesync").exception("Extraction (post-baseline-pick) failed")
        _emit_envelope({"success": False, "error": str(exc)})
        sys.exit(1)


def _emit_needs_domain_pick(module: str, payload: dict) -> None:
    """Wrap the extractor-supplied ``_domain_payload`` into the
    ``needs_confirm + domain_pick`` SSE envelope.

    NOTES.md #28 part 2: domain pick now fires AFTER the LLM extract
    (and after any conflict resolution). The extractor builds
    ``payload`` itself — including the merged dict, baseline
    candidates list, and the prompt text — so this helper only has
    to format the envelope, not gather state from ``args``.

    The ``payload`` shape matches
    :code:`cantsyn_llm_extractor._route_after_merge`'s return value::

        {
          "sid":                   <pipeline session id>,
          "prompt":                <[ACTION REQUIRED] body>,
          "choices":               [{"pick": <name>, "label": ...}, ...],
          "default_all_checked":   True,
          "allow_manual":          True,
          "baseline_arxml":        <path or None>,
          "per_file_excels":       [<path>, ...],
        }
    """
    sid = payload["sid"]
    choices = payload.get("choices") or []
    candidate_rows: list[tuple[str, str]] = []
    for c in choices:
        if not isinstance(c, dict):
            continue
        name = str(c.get("pick") or "").strip()
        if not name:
            continue
        label = str(c.get("label") or name).strip() or name
        if all(prev_name != name for prev_name, _ in candidate_rows):
            candidate_rows.append((name, label))
    # NOTES.md #36 (2026-05-14, 替代失败的 SSE recovery 方案):
    # framework ``ToolResult.message`` 取自 subprocess stdout text
    # (subprocess_tool.py line 258 `message=stdout`),不是 envelope
    # JSON 里的 ``message`` 字段。所以 escape hatch 必须 print 到
    # stdout 才能进 progress_reporter 拼的 AIMessage,picker UI 没弹
    # 时(SSE 长流被代理切断时常见)用户在文字气泡里看到的就是 stdout
    # text + 命令模板,可直接 copy-paste 续跑。``confirm_prompt`` 字段
    # 保持干净,picker UI 弹出时显示原始 prompt 不会被命令模板污染。
    module_label = "CanTSyn" if str(module).lower() == "cantsyn" else str(module)
    print(
        f"\n[ACTION REQUIRED] 请选择本次 {module_label} 提取结果中的 default "
        f"参数要应用到哪些 TimeDomain。"
    )
    print(f"  Session id: {sid}")
    print()
    print("---")
    print(
        "⚠ 如果没有看到 TimeDomain 选择气泡，"
        "可以直接复制下面的命令到聊天框继续。"
    )
    print()
    if candidate_rows:
        print("  候选 TimeDomain（来自 baseline）：")
        for name, label in candidate_rows:
            if label != name:
                print(f"    - {name}  ({label})")
            else:
                print(f"    - {name}")
        print()
    print("  1. 推荐：应用到全部 baseline TimeDomain")
    print(f"    timesync_extract.py --domain-pick-id={sid} --domain-pick=*")
    print()
    print("  2. 跳过映射：先保留 default，后续 apply 阶段再广播")
    print(f"    timesync_extract.py --domain-pick-id={sid} --domain-pick=\"\"")
    print()
    print("  3. 只应用到单个指定 domain: ")
    if candidate_rows:
        for name, label in candidate_rows:
            if label != name:
                print(f"    -   ({label}) 用如下指令")
            else:
                print(f"    - {name} 用如下指令：")
            print(f"      timesync_extract.py --domain-pick-id={sid} --domain-pick={name}")
    else:
        print(f"    timesync_extract.py --domain-pick-id={sid} --domain-pick=Domain1")

    _emit_envelope({
        "success": True,
        "needs_confirm": True,
        "module": module,
        "confirm_prompt": payload["prompt"],
        "domain_pick": {
            "sid": sid,
            "choices": payload["choices"],
            "default_all_checked": payload.get("default_all_checked", True),
            "allow_manual": payload.get("allow_manual", True),
            "baseline_arxml": payload.get("baseline_arxml"),
            "per_file_excels": payload.get("per_file_excels") or [],
        },
        # ``message`` field stays as the prompt for downstream
        # consumers that read it (data.message); the user-visible
        # AIMessage comes from stdout above (ToolResult.message).
        "message": payload["prompt"],
        "summary_line": (
            f"[ACTION REQUIRED] TimeDomain 映射：等待用户确认 default 参数"
            f"应用到哪些目标 domain（{len(payload.get('choices') or [])} 个 baseline 候选）"
        ),
    })
    sys.exit(0)


def _handle_domain_continuation(sid: str, pick_str: str) -> None:
    """Step 6 of the extract pipeline (NOTES.md #28 part 2).

    The user clicked 确定 / 跳过映射 in the domain bubble; we now have
    everything we need to write the final Excel — no LLM re-run, no
    re-extract. Pipeline state was already persisted by
    :func:`cantsyn_llm_extractor._route_after_merge` and either the
    no-conflict path of :func:`extract_params_from_files` or
    :func:`finalize_extraction` (post-conflict).

    Steps:
      1. Load ``domain_state.json`` (the merged dict + baseline + output
         dir all live there now).
      2. Resolve ``--domain-pick "<csv>"`` into the target domain list
         (or ``None`` for skip).
      3. Hand to ``finalize_with_domains`` which expands ``default``
         into the picked targets, writes the Excel, and cleans up the
         whole tmp dir.
      4. Emit the final success envelope.
    """
    try:
        from TimeSync._domain_pick import load_state, resolve_pick  # noqa: E402
        from CanTSyn.cantsyn_llm_extractor import finalize_with_domains  # noqa: E402
        state = load_state(sid)
        target_domains = resolve_pick(state, pick_str)
    except Exception as exc:
        logging.getLogger("timesync").exception("Failed to load domain session")
        _emit_envelope({
            "success": False,
            "error": (
                f"无法加载 domain 选择会话 sid={sid}: {exc}。"
                "可能会话已过期或已结束，请重新发起 extract。"
            ),
        })
        sys.exit(1)
        return

    try:
        result = finalize_with_domains(sid, target_domains)
        _finalize_extract_envelope(result)
        _emit_envelope(result)
    except Exception as exc:
        logging.getLogger("timesync").exception("Extraction finalisation failed")
        _emit_envelope({"success": False, "error": str(exc)})
        sys.exit(1)


def _emit_needs_selection(available_files: list, message: str) -> None:
    """Emit a ``needs_selection + available_files`` payload that the
    SARA web frontend recognises as "render the FileSelector bubble".

    Unlike :func:`_emit_needs`, this MUST exit with ``success=True`` and
    return code 0 — otherwise SARA dispatches the response to the
    failure handler instead of the ``tool_result`` handler that owns
    the FileSelector rendering path (see ``ChatPanel.js`` ``tool_result``
    branch checking ``res.needs_selection && res.available_files``).

    The LLM still receives a clear ``message`` field so it knows NOT to
    immediately re-issue the tool_call — a fresh user message will
    arrive automatically once the user submits the selector bubble.
    """
    print(f"\n[ACTION REQUIRED] {message}")
    _emit_envelope({
        "success": True,
        "needs_selection": True,
        "available_files": [str(p) for p in available_files],
        "message": message,
        "summary_line": (
            f"[ACTION REQUIRED] {message} "
            f"({len(available_files)} 个候选文件)"
        ),
    })
    sys.exit(0)


# Extensions accepted by ``TimeSync.doc_parser.parse_document``.
_SUPPORTED_INPUT_EXTS = {".pdf", ".docx", ".doc", ".eml", ".msg", ".txt", ".md"}


def _scan_input_candidates() -> list:
    """Return absolute paths of every supported requirement document
    under the active SARA project's ``Input/`` directory.

    Files are sorted by name for deterministic UI ordering.  Used when
    the user invokes extract WITHOUT ``--input`` so the script can
    decide between ``needs_input`` (0 candidates), direct-use (1), and
    ``needs_selection`` (≥2).  Also skips Excel temp lock files
    (``~$*``) and recursion artefacts (``output/`` subtree, since the
    convention is Input/ stays flat).
    """
    try:
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _project_paths import project_input_dir  # type: ignore
        in_dir = project_input_dir()
    except Exception:
        return []
    if in_dir is None or not in_dir.is_dir():
        return []

    candidates: list = []
    for child in sorted(in_dir.iterdir()):
        if not child.is_file():
            continue
        if child.name.startswith("~$"):
            continue
        if child.suffix.lower() not in _SUPPORTED_INPUT_EXTS:
            continue
        candidates.append(child.resolve())
    return candidates


_NEEDS_DASH_GLUE = {
    # Flags whose VALUE may legitimately start with ``-`` (SKIP_PICK
    # sentinel ``-1``, negative pages, etc.). When the LLM transmits
    # ``--picks "-1,-1,..."`` via tool_call args[] (split on whitespace
    # not equals), argparse sees ``--picks`` followed by a token starting
    # with ``-`` and bails with "expected one argument". Glue them back
    # together as ``--picks=-1,-1,...`` so argparse parses correctly.
    "--picks", "--pick",
    "--domain-pick", "--baseline-pick",
    "--pages",
}


def _normalise_argv(argv: list[str]) -> list[str]:
    """Rewrite known LLM-hallucinated flag names into the real ones.

    Only rewrites tokens that start with ``--`` and live in the alias map.
    Values, positional args, and unknown flags are passed through unchanged
    so argparse still reports them as bad in a useful way.

    NOTES.md #33 hot-fix: also re-glues ``--flag`` + ``-value`` pairs
    (where the value starts with ``-``) into ``--flag=-value`` for the
    flags listed in :data:`_NEEDS_DASH_GLUE` so argparse doesn't mistake
    the value for another flag.
    """
    pre: list[str] = []
    skip = False
    for i, token in enumerate(argv):
        if skip:
            skip = False
            continue
        if (
            token in _NEEDS_DASH_GLUE
            and i + 1 < len(argv)
            and argv[i + 1].startswith("-")
            and not argv[i + 1].startswith("--")
        ):
            pre.append(f"{token}={argv[i + 1]}")
            skip = True
        else:
            pre.append(token)

    out: list[str] = []
    for token in pre:
        if token.startswith("--") and "=" in token:
            head, _, tail = token.partition("=")
            mapped = _FLAG_ALIASES.get(head)
            out.append(f"{mapped}={tail}" if mapped else token)
        else:
            out.append(_FLAG_ALIASES.get(token, token))
    return out


def main() -> None:
    _setup_logging()

    # Normalise sys.argv early so the rest of the parser sees only the
    # real flag names. ``parser.parse_args`` is called below with the
    # default (sys.argv[1:]) so we mutate sys.argv in place.
    if len(sys.argv) > 1:
        sys.argv[1:] = _normalise_argv(sys.argv[1:])

    parser = argparse.ArgumentParser(
        prog="timesync_extract.py",
        description="Extract TimeSync (StbM / CanTSyn) parameters from a document.",
    )
    parser.add_argument(
        "--module", "-m",
        choices=["stbm", "cantsyn"],
        default=None,
        help=(
            "Which TimeSync sub-module to target. When omitted, the script "
            "tries to infer it from --input filename (containing 'stbm' / "
            "'cantsyn') and falls back to a needs_module action-required "
            "exit so the LLM prompts the user instead of hard-failing."
        ),
    )
    parser.add_argument(
        "--input", "-i",
        default=None,
        help=(
            "Input document (PDF / DOCX / email / txt).  For PDFs you can "
            "embed a page range directly in the path, e.g. "
            "``file.pdf[1-50]`` or ``file.pdf[10-30,60-80]``.  "
            "Alternatively use the separate --pages flag.  When omitted, "
            "the script returns a needs_input action-required exit."
        ),
    )
    parser.add_argument(
        "--pages", "-p",
        default=None,
        help=(
            "Optional page range for PDF input.  Format: ``N``, ``N-M`` "
            "or ``N-M,X-Y`` (e.g. ``470-500`` or ``10-30,60-80``).  When "
            "supplied it's merged into --input as ``file.pdf[<pages>]`` "
            "before handing off to the extractor, so either syntax works."
        ),
    )
    parser.add_argument(
        "--output-dir", "-o",
        default=None,
        help="Output directory (default: <module>/output/ under the skill).",
    )
    parser.add_argument(
        "--llm-config",
        default=None,
        help="Optional LLM config profile (SARA only; ignored elsewhere).",
    )
    parser.add_argument(
        "--apply-arxml",
        default=None,
        help=(
            "Optional: absolute path to an existing ARXML the extracted "
            "parameters should immediately be applied to, producing "
            "<name>_new.arxml in addition to the parameters Excel. "
            "When omitted, the script stays in the legacy extract-only "
            "mode (Excel only)."
        ),
    )
    parser.add_argument(
        "--apply-output",
        default=None,
        help=(
            "Override the path of the patched ARXML (ignored unless "
            "--apply-arxml is also given). Defaults to the writer's "
            "convention (<arxml>_new.arxml next to the original)."
        ),
    )
    parser.add_argument(
        "--baseline-arxml",
        default=None,
        help=(
            "Optional path to an existing ARXML used as the baseline for "
            "the diff highlight in the produced Excel.  When omitted, the "
            "extractor auto-discovers ``<project>/Input/<Module>_EcucValues."
            "arxml`` from the active SARA project; pass --no-baseline to "
            "skip the lookup entirely."
        ),
    )
    parser.add_argument(
        "--no-baseline",
        action="store_true",
        help=(
            "Disable the ARXML baseline diff: the Excel will only contain "
            "the PDF-extracted values, with no ``ARXML 现有值`` / ``Diff`` "
            "columns and no yellow highlights."
        ),
    )
    parser.add_argument(
        "--resolution-id",
        default=None,
        help=(
            "Continuation flag for the conflict-resolution flow: when a "
            "previous run returned ``needs_confirm`` for a multi-file "
            "extract, the front-end (or the LLM) re-invokes the script "
            "with this session id (printed inside the previous payload) "
            "plus --pick to record the user's choice for the conflict "
            "currently being asked about. See NOTES.md #25."
        ),
    )
    parser.add_argument(
        "--pick",
        type=int,
        default=None,
        help=(
            "Companion to --resolution-id (legacy single-step mode, "
            "NOTES.md #25): zero-based index of the input file whose "
            "value should win for the conflict the previous payload "
            "was asking about. Use -1 to skip (keeps the default "
            "last-wins value). Superseded by --picks (bulk mode, "
            "NOTES.md #28 part 5) for new flows; kept as a fallback."
        ),
    )
    parser.add_argument(
        "--picks",
        default=None,
        help=(
            "Companion to --resolution-id (BULK mode, NOTES.md #28 "
            "part 5): comma-separated zero-based file indexes, one "
            "per conflict in detection order. Use -1 for any conflict "
            "the user wants to skip (keep last-wins). Empty or missing "
            "tokens default to -1. Examples:\n"
            "  --picks=\"0,1,-1,1\"  → 4 conflicts: pick file 0 / "
            "file 1 / skip / file 1\n"
            "  --picks=\"\"         → skip all (every conflict uses "
            "last-wins)\n"
            "Preferred over --pick once the front-end's BulkConflictPicker "
            "ships the consolidated bubble; --pick still works for "
            "back-compat / older front-ends."
        ),
    )
    parser.add_argument(
        "--baseline-pick-id",
        default=None,
        help=(
            "Continuation flag for the baseline-ARXML-pick bubble "
            "(NOTES.md #26). When extract first runs without "
            "--baseline-arxml / --no-baseline, it scans the project "
            "Input/ + the in-skill template/ directory, writes a "
            "session to %%TEMP%%/timesync_baseline_<sid>/, and exits "
            "with a needs_confirm bubble. The user picks → front-end "
            "re-invokes the script with this id plus --baseline-pick "
            "to resume. Independent of --resolution-id (conflict flow)."
        ),
    )
    parser.add_argument(
        "--baseline-pick",
        type=int,
        default=None,
        help=(
            "Companion to --baseline-pick-id: zero-based index of the "
            "baseline ARXML candidate the user chose in the bubble. "
            "Required when --baseline-pick-id is supplied; ignored "
            "otherwise."
        ),
    )
    parser.add_argument(
        "--domain-pick-id",
        default=None,
        help=(
            "Continuation flag for the domain-mapping bubble (NOTES.md "
            "#28). Triggered for CanTSyn extracts when --domain-pick "
            "is not pinned: the script reads the chosen baseline ARXML's "
            "CanTSynGlobalTimeDomain list, persists a session under "
            "%%TEMP%%/timesync_domain_<sid>/, and exits with a "
            "needs_confirm bubble. The user picks (checkbox + optional "
            "manual entry) → front-end re-invokes the script with this "
            "id plus --domain-pick to resume. Independent of "
            "--resolution-id / --baseline-pick-id."
        ),
    )
    parser.add_argument(
        "--domain-pick",
        default=None,
        help=(
            "Companion to --domain-pick-id: comma-separated list of "
            "TimeDomain SHORT-NAMEs that should receive the LLM "
            "extractor's ``default`` parameters. Special values:\n"
            "  *  → expand to every baseline domain (== legacy broadcast).\n"
            "  '' → skip mapping; default rows pass through unchanged "
            "and apply-side broadcast still kicks in (--no-baseline "
            "fallback).\n"
            "  Anything else → only the listed domains receive the "
            "expansion. Names not present in the baseline are accepted "
            "verbatim (apply-side broadcast still covers them)."
        ),
    )

    args = parser.parse_args()

    # ── Continuation: --resolution-id supplied → resume conflict resolution.
    # Two modes (NOTES.md #28 part 5):
    #   * --picks "<csv>"  (preferred, new BULK mode): apply ALL
    #     conflicts' answers in one shot, then go straight to step 5/6.
    #   * --pick <int>     (legacy single-step mode, NOTES.md #25):
    #     answer one conflict, emit the next bubble or finalize.
    # Picks-mode wins when both are supplied.
    if args.resolution_id:
        if args.picks is not None:
            _handle_bulk_continuation(args.resolution_id, args.picks)
            return
        if args.pick is None:
            _emit_needs(
                "needs_pick",
                "缺少 --picks 或 --pick 参数：bulk 模式（NOTES.md #28 part 5）"
                "需要 --picks=\"<csv>\"（每个冲突一个 file_idx，逗号分隔，"
                "用 -1 跳过单个）；遗留单步模式需要 --pick=<int>。",
            )
            return
        _handle_continuation(args.resolution_id, args.pick)
        return

    # ── Continuation: --baseline-pick-id supplied → resume the baseline
    # bubble. We load the persisted argparse snapshot, resolve the user's
    # pick to a concrete baseline path (or the no-baseline sentinel),
    # then run extraction for real. Any in-flight extract conflict
    # bubble (NOTES.md #25) still fires from inside _run_stbm/_run_cantsyn.
    if args.baseline_pick_id:
        if args.baseline_pick is None:
            _emit_needs(
                "needs_baseline_pick",
                "缺少 --baseline-pick 参数：需要传入用户选择的候选索引（0/1/...）。",
            )
            return
        _handle_baseline_continuation(args.baseline_pick_id, args.baseline_pick)
        return

    # ── Continuation: --domain-pick-id supplied → resume the domain-
    # mapping bubble (NOTES.md #28). The persisted snapshot already
    # carries baseline_arxml / no_baseline (#26 ran first), so this
    # handler only injects ``args.target_domains`` before re-running
    # extract. Independent of #25 / #26 sessions: distinct sid space,
    # distinct tmp dir prefix.
    if args.domain_pick_id:
        if args.domain_pick is None:
            _emit_needs(
                "needs_domain_pick",
                "缺少 --domain-pick 参数：需要传入用户选择的 TimeDomain 列表"
                "（逗号分隔，例 'CanTSynGlobalTimeDomain_0_FRL,CanTSynGlobalTimeDomain_1_RRL'，"
                "或 '*' 全选 = 等同旧广播，'' 跳过映射）。",
            )
            return
        _handle_domain_continuation(args.domain_pick_id, args.domain_pick)
        return

    # ── Action-required fallbacks (NOTES.md §2 "约定下沉到脚本") ──────────
    # The local LLM frequently forgets --module / --input even though
    # SKILL.md says they're required.  Instead of hard-erroring through
    # argparse (which gives the LLM no path forward), surface a needs_*
    # exit so SARA's chat layer can prompt the user.
    #
    # 2026-05-09 v2 (NOTES.md #21): no more "1-candidate fast-path".
    # The previous heuristic ("if exactly 1 candidate, auto-use it")
    # let the LLM bypass the selector bubble entirely on the common
    # single-PDF case — and it still tried to ask page ranges in chat
    # text (skipping the per-file inputs the FileSelector renders).
    # We now ALWAYS hand off to the FileSelector bubble whenever the
    # caller didn't pin --input, even for a single candidate. The
    # bubble renders a per-file pages input for every PDF (default
    # empty = full document) so the conversation never has to ask
    # for pages in plain text again.
    #   * 0 candidates  -> needs_input (genuinely empty, ask user to upload)
    #   * ≥1 candidates -> needs_selection + available_files, the SARA
    #     web frontend's FileSelector bubble (step=select then
    #     step=pages) collects both the file picks and per-PDF page
    #     ranges in one round-trip.
    if not args.input:
        candidates = _scan_input_candidates()
        if len(candidates) == 0:
            _emit_needs(
                "needs_input",
                "Input/ 目录下找不到任何 PDF / DOCX / EML / MSG / TXT / MD "
                "需求文档。请先把文档放入项目 Input/ 目录，或显式传 --input。",
            )
            return
        msg = (
            "请勾选要提取的需求文档（支持多选）。"
        )
        _emit_needs_selection(available_files=candidates, message=msg)
        return  # _emit_needs_selection sys.exit(0)s; never reached

    if args.module is None:
        # _infer_module always returns a value now (filename keyword →
        # project Input ARXML → document content frequency → default
        # 'stbm').  We log the decision so a wrong inference is easy to
        # diagnose from web.log.
        # Pass every LLM-supplied path arg as a hint so the keyword
        # scan can spot module hints in --output-dir / --apply-arxml etc.
        inferred = _infer_module(
            args.input, args.output_dir, args.apply_arxml, args.apply_output,
        ) or "stbm"
        logging.getLogger("timesync").info(
            "auto-inferred --module=%s (no explicit --module arg)", inferred,
        )
        args.module = inferred

    # Merge --pages into --input so downstream code only has to know one
    # syntax.  Values accepted: "N", "N-M", "N-M,X-Y"; whitespace tolerated.
    # When --input is multi-file (comma-separated, post-FileSelector
    # submit) we apply --pages to every paginated input (PDF + DOCX/DOC)
    # that doesn't already carry an embedded [range], and silently leave
    # truly non-paginated entries (eml/msg/txt/md) untouched. DOCX
    # pagination relies on Word's lastRenderedPageBreak markers which can
    # be off by 1-2 pages — see doc_parser._parse_docx.
    _PAGINATED_EXTS = (".pdf", ".docx", ".doc")
    if args.pages:
        pages_clean = args.pages.replace(" ", "")
        parts = [p.strip() for p in args.input.split(",") if p.strip()]
        rewritten: list[str] = []
        for p in parts:
            if "[" in p and "]" in p:
                # Per-file range already embedded (e.g. from FileSelector).
                if len(parts) > 1:
                    pass  # multi-file: silent, common case
                else:
                    logging.getLogger("timesync").warning(
                        "Both --pages and path-embedded [range] were given; "
                        "using the embedded one from --input and ignoring --pages=%s",
                        pages_clean,
                    )
                rewritten.append(p)
            elif p.lower().endswith(_PAGINATED_EXTS):
                rewritten.append(f"{p}[{pages_clean}]")
            else:
                # --pages on truly non-paginated inputs is meaningless;
                # pass through (eml/msg/txt/md → full document).
                rewritten.append(p)
        args.input = ",".join(rewritten)

    # Multi-file split: ``--input "a.pdf[1-50],b.docx,c.eml"`` becomes
    # ``["a.pdf[1-50]", "b.docx", "c.eml"]``.  Single-file callers see
    # a 1-element list — _run_stbm / _run_cantsyn handle both uniformly.
    args.input = [p.strip() for p in str(args.input).split(",") if p.strip()]
    if not args.input:
        _emit_needs(
            "needs_input",
            "需求文档路径解析后为空，请检查 --input 参数（多文件用逗号分隔）。",
        )
        return

    # ── Baseline-ARXML pick bubble (NOTES.md #26) ─────────────────────────
    # When the caller pinned the baseline (--baseline-arxml or --no-baseline),
    # honour it and skip the bubble. Otherwise scan candidates and exit
    # with a needs_confirm so the front-end FileSelector-style bubble
    # surfaces the choice. Resumed by --baseline-pick-id (handled above
    # in main()); when that resume completes the args namespace is
    # rebuilt with baseline_arxml/no_baseline already set, so this
    # branch is a no-op on the second pass.
    if not args.baseline_arxml and not args.no_baseline:
        _emit_needs_baseline_pick(args)
        return

    # ── Domain-mapping pick (NOTES.md #28 part 2) ─────────────────────────
    # The bubble is no longer triggered HERE. The extractor's
    # ``_route_after_merge`` decides whether to ask the user (via the
    # returned ``_action="needs_domain_pick"``) AFTER the LLM extract
    # and any conflict resolution have completed. This removes the
    # "user picks domains before seeing the data" problem (#28 part 2
    # rationale: user explicitly asked for "先抽数据 → 解决冲突 → 决定 domain
    # → 写 Excel"). The CLI-override path below stays so callers can
    # short-circuit the bubble by pinning ``--domain-pick`` from the
    # very first call.
    target_domains_raw = getattr(args, "domain_pick", None)
    if target_domains_raw is not None and not getattr(args, "target_domains", None):
        from TimeSync._domain_pick import resolve_pick as _domain_resolve  # noqa: E402
        # First-call CLI override has no session state; pass an empty
        # candidates list so resolve_pick honours WILDCARD/SKIP literally
        # but degrades wildcard to None (no domains to expand to).
        args.target_domains = _domain_resolve(
            {"candidates": []}, target_domains_raw,
        )

    try:
        if args.module == "stbm":
            result = _run_stbm(args)
        else:
            result = _run_cantsyn(args)

        # NOTES.md #28 part 2: extractor returns an ``_action`` field
        # to describe what comes next. Routing matches the resume
        # paths above so all three entrypoints into the extractor
        # behave identically.
        if result.get("_action") == "needs_conflict_resolution":
            _emit_needs_conflict_resolution(args.module, result["_conflict_payload"])
            return

        if result.get("_action") == "needs_domain_pick":
            _emit_needs_domain_pick(args.module, result["_domain_payload"])
            return

        _finalize_extract_envelope(result)
        _emit_envelope(result)
    except Exception as exc:
        logging.getLogger("timesync").exception("Extraction failed")
        _emit_envelope({"success": False, "error": str(exc)})
        sys.exit(1)


if __name__ == "__main__":
    main()