"""LLM-based STBM parameter extractor.

Parses documents, sends text to LLM, validates & outputs JSON + Excel.
"""
from __future__ import annotations

import json
import logging
import re
import sys
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("timesync.extractor")

# Make sibling modules importable whether executed directly or via the CLI wrappers.
_TOOL_DIR = Path(__file__).resolve().parent              # skills/cubas_timesync_workflow/scripts/TimeSync/StbM
_TIMESYNC_DIR = _TOOL_DIR.parent                         # skills/cubas_timesync_workflow/scripts/TimeSync
_SCRIPTS_DIR = _TIMESYNC_DIR.parent                      # skills/cubas_timesync_workflow/scripts
for _p in (_SCRIPTS_DIR, _TIMESYNC_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def extract_params_from_file(
    input_file: str | Path,
    output_dir: str | Path | None = None,
    config_profile: Optional[str] = None,
    baseline_arxml: str | Path | None = None,
) -> dict[str, Any]:
    """Single-file convenience wrapper around :func:`extract_params_from_files`.

    Kept for backward compatibility — historical callers (Cursor/Claude
    workspaces, smoke tests, the CLI before multi-input support) all
    use this single-file entry point.  Multi-file behaviour is now in
    :func:`extract_params_from_files`; this wrapper just packages the
    sole input as a one-element list.
    """
    return extract_params_from_files(
        input_files=[input_file],
        output_dir=output_dir,
        config_profile=config_profile,
        baseline_arxml=baseline_arxml,
    )


def extract_params_from_files(
    input_files: list,
    output_dir: str | Path | None = None,
    config_profile: Optional[str] = None,
    baseline_arxml: str | Path | None = None,
    merge_strategy: str = "last_wins",
) -> dict[str, Any]:
    """Extract params from N requirement documents and merge into ONE Excel.

    Two-phase contract (NOTES.md #25):

    1. Run the LLM extraction pipeline on every input → ``per_file_dicts``.
    2. Detect (TimeBase, container, param) triples where ≥2 files
       extracted **different** non-null values
       (:func:`TimeSync._conflict.detect_conflicts`).
       * No conflicts → merge with ``_merge_results`` (last-wins) →
         persist final Excel → return success dict.
       * Conflicts → write each per-file dict as its own tmp Excel
         (``%TEMP%/timesync_<sid>/req<i>_<name>.xlsx``) for offline
         comparison, save the resumable state in
         ``conflict_state.json``, and return a dict with
         ``_action="needs_conflict_resolution"`` so the CLI can emit
         the ``needs_confirm`` bubble. Resumed via
         :func:`continue_with_pick` and finalised by
         :func:`finalize_extraction`.

    ``requirements`` rows are ALWAYS unioned (extend, no dedup) — the
    same REQ-ID can have meaningfully different prose in different
    documents (SWRS vs spec vs email amendment).

    ``merge_strategy`` is currently advisory: ``last_wins`` is the only
    supported value (the conflict bubble effectively turns it into
    "user-wins" for resolved entries and ``last_wins`` for skipped
    ones). The kw is kept for forward-compat.
    """
    if not input_files:
        raise ValueError("extract_params_from_files: input_files must be non-empty")

    output_path = _resolve_output_dir(output_dir)

    # ── Phase A: per-file LLM extraction ──────────────────────────────────
    # NOTES.md #33 (2026-05-14): mirror cantsyn parallel extraction —
    # each ``_extract_pipeline`` call is independent so we run them
    # concurrently (capped at 4 workers) to halve total wall time and
    # stay inside SARA's 300s subprocess timeout. See cantsyn extractor
    # for the full rationale.
    from concurrent.futures import ThreadPoolExecutor
    if len(input_files) <= 1:
        per_file_dicts: list[dict] = [
            _extract_pipeline(input_files[0], config_profile=config_profile)
        ]
    else:
        per_file_dicts = [None] * len(input_files)  # type: ignore[list-item]
        with ThreadPoolExecutor(
            max_workers=min(len(input_files), 4),
            thread_name_prefix="extract_doc",
        ) as ex:
            futures = {
                ex.submit(_extract_pipeline, f, config_profile=config_profile): i
                for i, f in enumerate(input_files)
            }
            for fut in futures:
                idx = futures[fut]
                per_file_dicts[idx] = fut.result()

    # ── Phase B: conflict detection (NOTES.md #25 granularity B) ──────────
    from TimeSync._conflict import (  # noqa: E402
        detect_conflicts, save_state, make_session_id, session_tmp_dir,
        build_prompt, build_choices,
    )
    conflicts = detect_conflicts(per_file_dicts, tb_key="time_bases")

    if not conflicts:
        return _finalize_no_conflicts(
            per_file_dicts, input_files, output_path, baseline_arxml,
        )

    # Conflicts: write tmp Excels + state, return signal to CLI ────────────
    sid = make_session_id()
    tmp_dir = session_tmp_dir(sid)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_excels = _write_per_file_excels(
        per_file_dicts, input_files, tmp_dir, baseline_arxml,
    )

    state = {
        "module": "stbm",
        "source_files": [str(f) for f in input_files],
        "output_dir": str(output_path),
        "baseline_arxml": str(baseline_arxml) if baseline_arxml else None,
        "config_profile": config_profile,
        "per_file_dicts": per_file_dicts,
        "conflicts": conflicts,
        "resolved": {},
        "tmp_excels": [str(p) for p in tmp_excels],
    }
    save_state(sid, state)

    logger.info(
        "Multi-file extract: %d file(s), %d conflict(s) detected — "
        "session %s, tmp Excels in %s",
        len(input_files), len(conflicts), sid, tmp_dir,
    )

    first = conflicts[0]
    return {
        "_action": "needs_conflict_resolution",
        "module": "stbm",
        "_conflict_payload": {
            "sid": sid,
            "prompt": build_prompt(
                first, state["source_files"], (1, len(conflicts)),
                state["tmp_excels"],
            ),
            "choices": build_choices(first, state["source_files"]),
            "progress": [1, len(conflicts)],
            "tmp_files": state["tmp_excels"],
        },
    }


def continue_with_pick(sid: str, pick: int) -> dict[str, Any]:
    """Apply *pick* to the conflict currently being asked about
    (the next un-resolved one, in stable sort order).

    Returns either another ``_action="needs_conflict_resolution"`` dict
    if more conflicts remain, or the success dict from
    :func:`finalize_extraction` once the last pick lands.
    """
    from TimeSync._conflict import (  # noqa: E402
        load_state, save_state, build_prompt, build_choices,
    )
    state = load_state(sid)

    n_resolved = len(state.get("resolved") or {})
    n_total = len(state.get("conflicts") or [])
    if n_resolved >= n_total:
        # Idempotency: a duplicate pick after the last one was already
        # answered just finalises directly instead of erroring out.
        return finalize_extraction(sid)

    state["resolved"][str(n_resolved)] = pick
    save_state(sid, state)
    n_now_resolved = n_resolved + 1
    if n_now_resolved >= n_total:
        return finalize_extraction(sid)

    nxt = state["conflicts"][n_now_resolved]
    return {
        "_action": "needs_conflict_resolution",
        "module": state.get("module", "stbm"),
        "_conflict_payload": {
            "sid": sid,
            "prompt": build_prompt(
                nxt, state["source_files"],
                (n_now_resolved + 1, n_total), state["tmp_excels"],
            ),
            "choices": build_choices(nxt, state["source_files"]),
            "progress": [n_now_resolved + 1, n_total],
            "tmp_files": state["tmp_excels"],
        },
    }


def finalize_extraction(sid: str) -> dict[str, Any]:
    """Apply every resolved pick, write the final merged Excel, and
    delete the session tmp dir. Returns the success dict."""
    from TimeSync._conflict import (  # noqa: E402
        load_state, apply_resolutions, cleanup_session,
    )
    state = load_state(sid)

    merged = apply_resolutions(
        per_file_dicts=state["per_file_dicts"],
        conflicts=state["conflicts"],
        resolved=state.get("resolved") or {},
        merge_fn=_merge_results,
        tb_key="time_bases",
    )

    all_warnings: list[str] = []
    for d in state["per_file_dicts"]:
        all_warnings.extend(d.get("_validation_warnings", []) or [])
    if all_warnings:
        merged["_validation_warnings"] = all_warnings

    output_path = Path(state["output_dir"])
    baseline = state.get("baseline_arxml") or None
    excel_path = _persist_excel(merged, output_path, baseline_arxml=baseline)
    logger.info(
        "Conflict-resolved finalise: %d resolution(s) applied → %s",
        len(state.get("resolved") or {}), excel_path,
    )

    cleanup_session(sid)

    merged["_action"] = "success"
    merged["_excel_path"] = str(excel_path)
    return merged


# ── helpers ───────────────────────────────────────────────────────────────

def _finalize_no_conflicts(
    per_file_dicts: list[dict],
    input_files: list,
    output_path: Path,
    baseline_arxml: str | Path | None,
) -> dict[str, Any]:
    """Original happy-path merge & persist (no user interaction)."""
    merged = _merge_results(per_file_dicts)
    all_warnings: list[str] = []
    for d in per_file_dicts:
        all_warnings.extend(d.get("_validation_warnings", []) or [])
    if all_warnings:
        merged["_validation_warnings"] = all_warnings

    excel_path = _persist_excel(merged, output_path, baseline_arxml=baseline_arxml)
    logger.info(
        "Multi-file extract done: %d files → %s",
        len(input_files), excel_path,
    )
    merged["_action"] = "success"
    merged["_excel_path"] = str(excel_path)
    return merged


def _write_per_file_excels(
    per_file_dicts: list[dict],
    input_files: list,
    tmp_dir: Path,
    baseline_arxml: str | Path | None,
) -> list[Path]:
    """Write each ``per_file_dicts[i]`` as its own Excel inside
    *tmp_dir* with stable filename ``req<i>_<source-stem>.xlsx`` so the
    user can open them side-by-side while answering conflict bubbles.
    Best-effort: a per-file write failure is logged but doesn't abort
    the conflict-resolution flow.
    """
    baseline_dict = None
    baseline_path = _resolve_baseline_arxml(baseline_arxml)
    if baseline_path is not None:
        try:
            from .stbm_arxml_writer import read_existing_params
            baseline_dict = read_existing_params(baseline_path)
        except Exception:
            baseline_dict = None

    paths: list[Path] = []
    for i, (d, src) in enumerate(zip(per_file_dicts, input_files), 1):
        # Strip [1-50] page-range suffix when computing the basename.
        src_str = str(src).split("[", 1)[0]
        stem = Path(src_str).stem or f"file{i}"
        tmp_path = tmp_dir / f"req{i}_{stem}.xlsx"
        try:
            _save_excel(d, tmp_path, baseline=baseline_dict)
            paths.append(tmp_path)
        except Exception as exc:
            logger.warning(
                "Failed to write per-file tmp Excel %s: %s", tmp_path, exc,
            )
    return paths


# ── internal helpers (extracted from the legacy single-file flow) ─────────
def _resolve_output_dir(output_dir: str | Path | None) -> Path:
    """Pick a writable output directory.

    Prefer ``<project>/Output/cubas_timesync_workflow/`` when an active SARA
    project is reachable, fall back to ``<scripts>/output/`` otherwise
    (lets the extractor still work in Cursor/Claude/CLI smoke-tests
    where no SARA project is registered).
    """
    if output_dir is None:
        try:
            import sys as _sys
            _sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
            from _project_paths import project_output_dir as _project_out  # type: ignore
            proj = _project_out()
        except Exception:
            proj = None
        if proj is not None:
            output_dir = proj / "cubas_timesync_workflow"
        else:
            output_dir = Path(__file__).resolve().parents[2] / "output"
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    return output_path


def _extract_pipeline(input_file: str | Path,
                      config_profile: Optional[str] = None) -> dict[str, Any]:
    """Run the full per-file extraction pipeline (no Excel write).

    parse doc → split into chunks → LLM each chunk in parallel
    → chunk-merge → regex fallback if LLM came up empty → validate.
    Returns the merged dict for *one* file.  Multi-file callers
    (:func:`extract_params_from_files`) call this once per input and
    then merge across files separately.
    """
    from TimeSync.doc_parser import parse_document
    from .stbm_prompt_template import build_chunk_prompts

    input_path = Path(input_file)
    logger.info("Parsing document: %s", input_path)
    doc_text = parse_document(input_path)
    logger.info("Document text length: %d characters", len(doc_text))

    prompts = build_chunk_prompts(doc_text)
    logger.info("Split into %d chunk(s) for LLM", len(prompts))

    from concurrent.futures import ThreadPoolExecutor, as_completed
    import time as _time

    # NOTES.md #32 (2026-05-14): elapsed-time tracking per chunk —
    # mirror of cantsyn_llm_extractor's same fix so StbM extract has
    # the same visibility into hung LLM calls.
    _chunk_start: dict[int, float] = {}

    def _process_chunk(idx_prompt):
        idx, prompt = idx_prompt
        logger.info("Processing chunk %d/%d ...", idx + 1, len(prompts))
        _chunk_start[idx] = _time.monotonic()
        return _call_llm(prompt, config_profile=config_profile)

    all_results: list[dict] = []
    max_workers = min(4, len(prompts))
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(_process_chunk, (i, p)): i for i, p in enumerate(prompts)}
        for future in as_completed(futures):
            idx = futures[future]
            elapsed = _time.monotonic() - _chunk_start.get(idx, _time.monotonic())
            try:
                result = future.result()
                if result:
                    all_results.append(result)
                logger.info("Chunk %d/%d done after %.1fs", idx + 1, len(prompts), elapsed)
            except Exception as e:
                logger.warning(
                    "Chunk %d/%d FAILED after %.1fs: %s: %s",
                    idx + 1, len(prompts), elapsed, type(e).__name__, e,
                )

    merged = _merge_results(all_results)

    has_params = any(
        isinstance(v, dict) and v
        for v in merged.get("global", {}).values()
    ) or any(
        isinstance(c, dict) and any(isinstance(p, dict) and p for p in c.values())
        for c in merged.get("time_bases", {}).values()
        if isinstance(c, dict)
    )
    if not has_params:
        logger.info("LLM found no params, falling back to regex extraction")
        regex_result = extract_params_regex_fallback(doc_text)
        merged = _merge_results([merged, regex_result])

    validation_errors = _validate_extracted(merged)
    if validation_errors:
        merged["_validation_warnings"] = validation_errors
        for err in validation_errors:
            logger.warning("Validation: %s", err)

    return merged


def _persist_excel(merged: dict[str, Any], output_path: Path,
                   baseline_arxml: str | Path | None = None) -> Path:
    """Write the merged dict to ``<OEM>_<Model>_StbM_<ts>.xlsx``.

    Picks the timestamp + project prefix and resolves the baseline
    ARXML for diff highlighting (auto-discovers when ``baseline_arxml``
    is None; ``False`` opts out).  Returns the written file's path.
    """
    from datetime import datetime
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    from pathlib import Path as _Path  # noqa: E402  (local import to avoid top clutter)
    import sys as _sys
    _sys.path.insert(0, str(_Path(__file__).resolve().parents[2]))
    from _project_prefix import resolve_project_prefix  # type: ignore
    prefix = resolve_project_prefix(output_path)
    excel_path = output_path / f"{prefix}_StbM_{timestamp}.xlsx"

    baseline_dict: dict | None = None
    baseline_path = _resolve_baseline_arxml(baseline_arxml)
    if baseline_path is not None:
        try:
            from .stbm_arxml_writer import read_existing_params
            baseline_dict = read_existing_params(baseline_path)
            logger.info("Diff baseline loaded from: %s", baseline_path)
        except Exception as exc:
            logger.warning("Failed to read baseline ARXML %s: %s — saving Excel without diff", baseline_path, exc)
            baseline_dict = None

    _save_excel(merged, excel_path, baseline=baseline_dict)
    logger.info("Saved Excel: %s", excel_path)
    return excel_path


def _resolve_baseline_arxml(explicit: str | Path | None) -> Path | None:
    """Resolve the baseline ARXML path used for diff highlighting.

    - ``explicit is False``: caller opted out → no diff.
    - ``explicit is None``: walk up to find the active SARA project and
      look for ``<project>/Input/StbM_EcucValues.arxml``.
    - ``explicit`` truthy: use as-is (after expanding to absolute).
    Missing files quietly degrade to ``None``; the extract still runs.
    """
    if explicit is False:
        return None
    if explicit:
        p = Path(explicit).expanduser().resolve()
        return p if p.is_file() else None

    try:
        # _project_paths is a sibling helper inside the skill (no agent/ deps).
        from pathlib import Path as _Path
        import sys as _sys
        _sys.path.insert(0, str(_Path(__file__).resolve().parents[2]))
        from _project_paths import project_input_dir  # type: ignore
    except Exception:
        return None

    in_dir = project_input_dir()
    if in_dir is None:
        return None
    candidate = in_dir / "StbM_EcucValues.arxml"
    return candidate if candidate.is_file() else None


def _call_llm(prompt: str, config_profile: Optional[str] = None) -> Optional[dict]:
    """Call the configured LLM and parse the JSON response."""
    try:
        from _llm_client import create_llm
        llm = create_llm(config_profile=config_profile)
    except Exception as e:
        logger.error("Failed to create LLM client: %s", e)
        logger.info("Falling back to regex-based extraction")
        return None

    try:
        response = llm.invoke(prompt)
        text = response.content if response.content else ""
        if not text and hasattr(response, "additional_kwargs"):
            reasoning = response.additional_kwargs.get("reasoning", "")
            if reasoning:
                text = reasoning

        return _parse_json_from_text(text)
    except Exception as e:
        logger.error("LLM call failed: %s", e)
        return None


def _parse_json_from_text(text: str) -> Optional[dict]:
    """Extract JSON object from LLM response text (may contain markdown fences)."""
    text = text.strip()

    json_match = re.search(r"```(?:json)?\s*\n?(.*?)\n?\s*```", text, re.DOTALL)
    if json_match:
        text = json_match.group(1).strip()

    brace_start = text.find("{")
    brace_end = text.rfind("}")
    if brace_start != -1 and brace_end != -1:
        text = text[brace_start:brace_end + 1]

    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        logger.warning("Failed to parse LLM JSON response: %s", e)
        return None


def _merge_results(results: list[dict]) -> dict:
    """Merge parameter extractions from multiple chunks."""
    merged: dict[str, Any] = {
        "global": {},
        "time_bases": {},
        "requirements": [],
    }

    for r in results:
        g = r.get("global", {})
        for container, params in g.items():
            if container not in merged["global"]:
                merged["global"][container] = {}
            if isinstance(params, dict):
                merged["global"][container].update(params)

        tb = r.get("time_bases", {})
        for tb_name, containers in tb.items():
            if tb_name not in merged["time_bases"]:
                merged["time_bases"][tb_name] = {}
            if isinstance(containers, dict):
                for cname, params in containers.items():
                    if cname not in merged["time_bases"][tb_name]:
                        merged["time_bases"][tb_name][cname] = {}
                    if isinstance(params, dict):
                        merged["time_bases"][tb_name][cname].update(params)

        reqs = r.get("requirements", [])
        if isinstance(reqs, list):
            merged["requirements"].extend(reqs)

    return merged


def _validate_extracted(data: dict) -> list[str]:
    """Validate all extracted parameter values against schema."""
    from .stbm_schema import validate_value

    errors = []

    def _check(params: dict):
        if not isinstance(params, dict):
            return
        for name, val in params.items():
            ok, msg = validate_value(name, val)
            if not ok:
                errors.append(msg)

    for container_params in data.get("global", {}).values():
        _check(container_params)

    for tb_containers in data.get("time_bases", {}).values():
        if isinstance(tb_containers, dict):
            for container_params in tb_containers.values():
                _check(container_params)

    return errors


def _save_json(data: dict, path: Path) -> None:
    """Save extraction result as formatted JSON."""
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def _values_equal(pdf_val: str, arxml_val: str) -> bool:
    """Compare two stringified parameter values loosely.

    The LLM emits ``"TRUE"`` / ``"True"`` while ARXML stores ``"true"``;
    integers may show as ``"3"`` vs ``"3.0"`` after Excel round-trip.
    Normalise case + numeric form before comparing.
    """
    a = (pdf_val or "").strip()
    b = (arxml_val or "").strip()
    if a.lower() == b.lower():
        return True
    try:
        return float(a) == float(b)
    except (ValueError, TypeError):
        return False


# ---------------------------------------------------------------------------
# Hierarchical Excel layout helpers (added 2026-05-08, mirrors CanTSyn's
# tree-shaped sheets so the StbM Excel matches the AEEE Pro tree view).
#
# StbM ECUC tree (AUTOSAR R23-11):
#
#   StbM
#   ├── StbMGeneral                            (singleton)
#   ├── StbMRbExternalCounter (1..*)           (top-level under StbM)
#   ├── StbMTriggeredCustomer (0..*)           (top-level under StbM)
#   └── StbMSynchronizedTimeBase (1..*)        (one per time base)
#       ├── StbMLocalTimeClock                 (nested)
#       ├── StbMTimeCorrection                 (nested)
#       ├── StbMTimeRecording                  (nested)
#       ├── StbMTimeValidation                 (nested)
#       ├── StbMTimeValidationThresholds       (nested)
#       ├── StbMNotificationCustomer (0..*)    (nested)
#       └── StbMFallbackTimeClock              (nested)
#
# Real ARXML SHORT-NAMEs are typically suffixed with the time-base name
# (e.g. ``StbMLocalTimeClock_PMT``); use prefix-match to recover the
# canonical container name.
# ---------------------------------------------------------------------------
_CONTAINER_HIERARCHY: list[str] = [
    "StbMSynchronizedTimeBase",      # tb root (own params sit here)
    "StbMLocalTimeClock",
    "StbMTimeCorrection",
    "StbMTimeRecording",
    "StbMTimeValidation",
    "StbMTimeValidationThresholds",
    "StbMNotificationCustomer",
    "StbMFallbackTimeClock",
]

# Children → parent inside StbMSynchronizedTimeBase.  All listed
# sub-containers nest directly under the time base (no deeper levels).
_PARENT_OF: dict[str, str] = {
    "StbMLocalTimeClock":           "StbMSynchronizedTimeBase",
    "StbMTimeCorrection":           "StbMSynchronizedTimeBase",
    "StbMTimeRecording":            "StbMSynchronizedTimeBase",
    "StbMTimeValidation":           "StbMSynchronizedTimeBase",
    "StbMTimeValidationThresholds": "StbMSynchronizedTimeBase",
    "StbMNotificationCustomer":     "StbMSynchronizedTimeBase",
    "StbMFallbackTimeClock":        "StbMSynchronizedTimeBase",
}


def _container_order(container_name: str) -> tuple[int, str]:
    """Sort key for AUTOSAR-hierarchy ordering of (sub-)container names."""
    for idx, prefix in enumerate(_CONTAINER_HIERARCHY):
        if container_name == prefix or container_name.startswith(f"{prefix}_"):
            return (idx, container_name)
    return (999, container_name)


def _canonical_container(container_name: str) -> str:
    """Strip the ``_<tb>`` suffix to recover the AUTOSAR canonical name."""
    for prefix in _CONTAINER_HIERARCHY:
        if container_name == prefix or container_name.startswith(f"{prefix}_"):
            return prefix
    return container_name


_INVALID_SHEET_CHARS = re.compile(r"[\[\]\:\*\?\/\\]")


def _sanitize_sheet_name(name: str, used: set[str]) -> str:
    """Excel sheet name: ≤31 chars, no ``[]:*?/\``, must be unique."""
    safe = _INVALID_SHEET_CHARS.sub("_", name).strip() or "Sheet"
    safe = safe[:31]
    if safe not in used:
        used.add(safe)
        return safe
    for i in range(1, 100):
        suffix = f"_{i}"
        cand = (safe[: 31 - len(suffix)] + suffix)
        if cand not in used:
            used.add(cand)
            return cand
    used.add(safe)
    return safe


def _param_description(param_name: str) -> str:
    """Return the schema description for a StbM parameter, or ''."""
    try:
        from .stbm_schema import ALL_PARAMS  # type: ignore
    except Exception:
        return ""
    pdef = ALL_PARAMS.get(param_name)
    return getattr(pdef, "description", "") or ""


def _save_excel(data: dict, path: Path, baseline: dict | None = None) -> None:
    """Save extraction result as Excel with structured sheets.

    When *baseline* is provided (the ARXML's current parameter values, as
    returned by ``stbm_arxml_writer.read_existing_params``), two extra
    columns are added — ``ARXML 现有值`` and ``Diff`` — and any row whose
    PDF-extracted value differs from the baseline is highlighted with a
    yellow background + bold red font in the ``Value`` cell.  Parameters
    not present in the baseline get a ``NEW`` flag in the ``Diff`` column.
    """
    try:
        import pandas as pd
    except ImportError:
        logger.warning("pandas not available, skipping Excel output")
        return

    has_baseline = baseline is not None and (
        baseline.get("global") or baseline.get("time_bases")
    )
    base_global = (baseline or {}).get("global", {}) if baseline else {}
    base_tb = (baseline or {}).get("time_bases", {}) if baseline else {}

    def _baseline_lookup(tb: str, container: str, param: str) -> tuple[str | None, str]:
        """Return (existing_value_or_None, diff_label).

        Time-base name matching is tolerant: ARXML uses concrete names
        (``StbMSynchronizedTimeBase_RTC``) while the LLM extractor often
        emits a generic ``default`` placeholder.  When an exact tb match
        fails, fall back to scanning every time base for the same
        (container, param) pair and pick the first hit — good enough
        for diff highlighting (the user mainly wants to see "is this
        value different from any existing one?").
        """
        if not has_baseline:
            return None, ""
        if tb == "(global)" or not tb:
            existing = base_global.get(container, {}).get(param)
            return existing, ("NEW" if existing is None else "")

        # Exact tb match first.
        existing = base_tb.get(tb, {}).get(container, {}).get(param)
        if existing is not None:
            return existing, ""

        # Fallback: tolerate generic "default" / mismatched naming by
        # scanning every baseline tb for the same container+param.
        for tb_conts in base_tb.values():
            cand = tb_conts.get(container, {}).get(param)
            if cand is not None:
                return cand, ""
        return None, "NEW"

    # Two-pass merge so the Excel is a complete ARXML snapshot annotated
    # with PDF extraction deltas.  The user wanted "all ARXML params
    # visible, with the rows the PDF mentioned highlighted yellow" so
    # they can review both the proposed updates AND the params the PDF
    # didn't touch.
    #
    # Pass 1: walk every PDF-extracted entry, look it up in the baseline,
    #   produce a row with Source="LLM extraction".  Track which baseline
    #   coordinates were "consumed" so pass 2 doesn't double-list them.
    # Pass 2: walk every baseline coordinate that pass 1 didn't consume,
    #   produce a row with Source="ARXML existing", Value blank.
    rows: list[dict] = []
    consumed: set[tuple[str, str, str]] = set()

    def _consume_coord(tb: str, container: str, pname: str, existing: Optional[str]) -> None:
        """Record which baseline (tb, container, param) was matched.

        Only consume a baseline coordinate when the LLM-extracted TB name
        **exactly** matches a real baseline TB.  When the LLM emits a
        generic placeholder like ``"default"`` and we just *peeked* at
        some other TB's baseline value for diff highlighting, we must
        NOT mark that other TB's coordinate as consumed — otherwise the
        real TB sheet (PMT / RTC / ...) would lose that row entirely
        during pass-2 baseline backfill.

        Bug context (2026-05-08): a real ARXML had
        ``StbMSynchronizedTimeBaseIdentifier`` set on PMT and RTC; LLM
        emitted ``default → StbMSynchronizedTimeBaseIdentifier=0``;
        the old code "consumed" PMT's row → PMT sheet rendered without
        ``StbMSynchronizedTimeBaseIdentifier`` while RTC kept it.
        """
        if existing is None:
            return
        if tb == "(global)" or not tb:
            if base_global.get(container, {}).get(pname) is not None:
                consumed.add(("(global)", container, pname))
            return
        # Exact tb match → consume.  Fallback peek (no exact match) →
        # leave consumed-set untouched so every real tb keeps its row.
        if base_tb.get(tb, {}).get(container, {}).get(pname) is not None:
            consumed.add((tb, container, pname))

    def _push_extract(tb: str, container: str, pname: str, val: object) -> None:
        existing, diff_label = _baseline_lookup(tb, container, pname)
        row: dict = {
            "TimeBase": tb,
                    "Container": container,
                    "Parameter": pname,
                    "Value": str(val),
                    "Source": "LLM extraction",
        }
        if has_baseline:
            row["ARXML 现有值"] = "" if existing is None else existing
            if diff_label == "NEW":
                row["Diff"] = "NEW"
                row["Apply"] = "Y"  # CHANGED/NEW default to "yes apply"
            elif _values_equal(str(val), existing or ""):
                row["Diff"] = ""
                row["Apply"] = "N"  # value already matches → no need to write
            else:
                row["Diff"] = "CHANGED"
                row["Apply"] = "Y"
        else:
            # No baseline → user is in extract-only mode without ARXML;
            # default to Y so apply (when later run) writes everything.
            row["Apply"] = "Y"
        rows.append(row)
        _consume_coord(tb, container, pname, existing)

    def _push_baseline(tb: str, container: str, pname: str, existing: str) -> None:
        """Push a row for an ARXML param the PDF did NOT mention."""
        rows.append({
            "TimeBase": tb,
            "Container": container,
            "Parameter": pname,
            "Value": "",
            "Source": "ARXML existing",
            "ARXML 现有值": existing,
            "Diff": "",
            "Apply": "N",  # ARXML-only rows: untouched by default
        })

    # ── Pass 1: LLM-extracted rows ──────────────────────────────────────
    for container, params in data.get("global", {}).items():
        if isinstance(params, dict):
            for pname, val in params.items():
                _push_extract("(global)", container, pname, val)

    for tb_name, containers in data.get("time_bases", {}).items():
        if isinstance(containers, dict):
            for cname, params in containers.items():
                if isinstance(params, dict):
                    for pname, val in params.items():
                        _push_extract(tb_name, cname, pname, val)

    # ── Pass 2: baseline rows the PDF didn't touch ──────────────────────
    if has_baseline:
        for container, params in base_global.items():
            for pname, val in params.items():
                if ("(global)", container, pname) in consumed:
                    continue
                _push_baseline("(global)", container, pname, val)
        for tb_name, containers in base_tb.items():
            for cname, params in containers.items():
                for pname, val in params.items():
                    if (tb_name, cname, pname) in consumed:
                        continue
                    _push_baseline(tb_name, cname, pname, val)

    req_rows = []
    for req in data.get("requirements", []):
        if isinstance(req, dict):
            req_rows.append({
                "RequirementID": req.get("req_id", ""),
                "Parameter": req.get("parameter", ""),
                "Value": str(req.get("value", "")),
                "OriginalText": req.get("original_text", ""),
            })

    try:
        with pd.ExcelWriter(str(path), engine="xlsxwriter") as writer:
            wb = writer.book
            fmts = _build_excel_formats(wb)

            # ---- 0. Overview sheet ----
            _write_overview_sheet(writer, fmts, rows, has_baseline)

            # ---- 1. General sheet (StbMGeneral container) ----
            _write_general_sheet(writer, fmts, rows, has_baseline)

            # ---- 2..N. One sheet per StbMSynchronizedTimeBase ----
            _write_tb_sheets(writer, fmts, rows, has_baseline)

            # ---- N+1. Parameters sheet (flat — kept verbatim for apply) ----
            if rows:
                df = pd.DataFrame(rows)
                df.to_excel(writer, sheet_name="Parameters", index=False)

                ws = writer.sheets["Parameters"]
                val_idx = df.columns.get_loc("Value")
                source_col = df["Source"].tolist()
                diff_col = df["Diff"].tolist() if "Diff" in df.columns else []
                for r_offset in range(len(df)):
                    src = source_col[r_offset]
                    diff_val = diff_col[r_offset] if r_offset < len(diff_col) else ""
                    if src != "LLM extraction":
                        continue
                    fmt = fmts["diff"] if diff_val in ("CHANGED", "NEW") else fmts["extracted"]
                    ws.write(
                        r_offset + 1,
                        val_idx,
                        df.iloc[r_offset]["Value"],
                        fmt,
                    )

                for i, col in enumerate(df.columns):
                    max_len = max(df[col].astype(str).str.len().max(), len(col)) + 2
                    ws.set_column(i, i, min(max_len, 50))

            if req_rows:
                df_req = pd.DataFrame(req_rows)
                df_req.to_excel(writer, sheet_name="Requirements", index=False)

                ws_req = writer.sheets["Requirements"]
                for i, col in enumerate(df_req.columns):
                    max_len = max(df_req[col].astype(str).str.len().max(), len(col)) + 2
                    ws_req.set_column(i, i, min(max_len, 80))

            warnings = data.get("_validation_warnings", [])
            if warnings:
                df_warn = pd.DataFrame({"Warning": warnings})
                df_warn.to_excel(writer, sheet_name="Validation", index=False)

    except Exception as e:
        logger.error("Failed to write Excel: %s", e)


# ---------------------------------------------------------------------------
# Hierarchical sheet writers (mirror CanTSyn's _save_excel design;
# differ only in the per-tb key name `time_bases` / `TimeBase`,
# the container hierarchy, and the AEEE Pro labels.)
# ---------------------------------------------------------------------------
def _build_excel_formats(wb) -> dict:
    """Build the named cell formats reused across all hierarchy sheets."""
    return {
        "extracted":        wb.add_format({"bg_color": "#FFF7CC"}),
        "diff":             wb.add_format({"bg_color": "#FFF200", "bold": True, "font_color": "#C00000"}),
        "header":           wb.add_format({
            "bold": True, "bg_color": "#1F4E78", "font_color": "#FFFFFF",
            "border": 1, "align": "center", "valign": "vcenter",
        }),
        "container_hdr":    wb.add_format({
            "bold": True, "bg_color": "#D9D9D9", "font_color": "#000000",
            "border": 1, "align": "left", "valign": "vcenter", "italic": True,
        }),
        "container_hdr_l1": wb.add_format({
            "bold": True, "bg_color": "#305496", "font_color": "#FFFFFF",
            "border": 1, "align": "left", "valign": "vcenter",
        }),
        "container_hdr_l2": wb.add_format({
            "bold": True, "bg_color": "#8EA9DB", "font_color": "#FFFFFF",
            "border": 1, "align": "left", "valign": "vcenter",
        }),
        "container_hdr_l3": wb.add_format({
            "bold": True, "bg_color": "#D9E1F2", "font_color": "#000000",
            "border": 1, "align": "left", "valign": "vcenter",
        }),
        "section_hdr":      wb.add_format({
            "bold": True, "bg_color": "#1F4E78", "font_color": "#FFFFFF",
            "font_size": 14, "border": 1, "align": "left",
        }),
        "muted":            wb.add_format({"font_color": "#7F7F7F", "italic": True}),
        "wrap":             wb.add_format({"text_wrap": True, "valign": "top"}),
    }


def _hdr_format_for_depth(fmts: dict, depth: int):
    return fmts.get(f"container_hdr_l{min(max(depth, 1), 3)}",
                    fmts["container_hdr"])


_INDENT_BY_DEPTH = ("", "  ", "    ", "      ", "        ")


def _depth_indent(depth: int) -> str:
    return _INDENT_BY_DEPTH[min(max(depth, 0), len(_INDENT_BY_DEPTH) - 1)]


def _value_cell_format(fmts: dict, src: str, diff: str):
    if src == "LLM extraction":
        return fmts["diff"] if diff in ("CHANGED", "NEW") else fmts["extracted"]
    return None


def _tb_rows(rows: list[dict]) -> dict[str, list[dict]]:
    """Group rows by TimeBase (excluding global rows)."""
    out: dict[str, list[dict]] = {}
    for r in rows:
        tb = r.get("TimeBase", "")
        if tb in ("(global)", "", "None"):
            continue
        out.setdefault(tb, []).append(r)
    return out


def _global_rows(rows: list[dict]) -> list[dict]:
    """Subset of rows whose TimeBase is global / empty."""
    return [r for r in rows if r.get("TimeBase", "") in ("(global)", "", "None")]


def _hierarchy_columns(has_baseline: bool) -> list[str]:
    """Column list for hierarchy sheets (per-TimeBase / general)."""
    cols = ["Container", "Parameter", "Value"]
    if has_baseline:
        cols += ["ARXML 现有值", "Diff"]
    cols += ["Apply", "Description"]
    return cols


def _write_overview_sheet(writer, fmts, rows: list[dict], has_baseline: bool) -> None:
    """First-page navigation aid: counts + per-TimeBase summary."""
    wb = writer.book
    ws = wb.add_worksheet("Overview")
    writer.sheets["Overview"] = ws

    ws.set_column("A:A", 28)
    ws.set_column("B:B", 32)
    ws.set_column("C:C", 60)

    ws.merge_range(0, 0, 0, 2, "StbM 参数概览", fmts["section_hdr"])
    ws.set_row(0, 22)

    glob = _global_rows(rows)
    by_tb = _tb_rows(rows)

    info_rows = [
        ("Sheet 布局", "Overview / 1_General / 每个 SynchronizedTimeBase 一个 sheet / Parameters (apply 用) / Requirements / Validation"),
        ("StbMGeneral 参数行数", str(len(glob))),
        ("发现的 TimeBase 数", str(len(by_tb))),
        ("baseline ARXML", "✓ 已对比" if has_baseline else "(无)"),
    ]
    r = 2
    for label, val in info_rows:
        ws.write(r, 0, label, fmts["container_hdr"])
        ws.merge_range(r, 1, r, 2, val)
        r += 1

    r += 1
    ws.merge_range(r, 0, r, 2, "TimeBase 列表", fmts["section_hdr"])
    ws.set_row(r, 22)
    r += 1
    ws.write_row(r, 0, ["TimeBase", "包含子容器", "参数行数"], fmts["header"])
    r += 1

    if not by_tb:
        ws.merge_range(r, 0, r, 2, "（未发现任何 SynchronizedTimeBase）", fmts["muted"])
        return

    for tb_name in sorted(by_tb.keys()):
        tb_rows = by_tb[tb_name]
        containers = sorted({rr.get("Container", "") for rr in tb_rows if rr.get("Container")},
                            key=_container_order)
        ws.write(r, 0, tb_name)
        ws.write(r, 1, ", ".join(containers))
        ws.write(r, 2, str(len(tb_rows)))
        r += 1


def _write_general_sheet(writer, fmts, rows: list[dict], has_baseline: bool) -> None:
    """``1_General`` sheet — StbMGeneral (and any other top-level singleton)."""
    glob = _global_rows(rows)
    if not glob:
        return

    cols = _hierarchy_columns(has_baseline)
    wb = writer.book
    ws = wb.add_worksheet("1_General")
    writer.sheets["1_General"] = ws

    ws.outline_settings(visible=True, symbols_below=False,
                        symbols_right=True, auto_style=False)

    ws.merge_range(0, 0, 0, len(cols) - 1, "StbMGeneral", fmts["section_hdr"])
    ws.set_row(0, 22)

    ws.write_row(1, 0, cols, fmts["header"])

    grouped: dict[str, list[dict]] = {}
    for r in glob:
        grouped.setdefault(r.get("Container", "StbMGeneral"), []).append(r)

    row_idx = 2
    for container in sorted(grouped.keys()):
        n = len(grouped[container])
        ws.merge_range(
            row_idx, 0, row_idx, len(cols) - 1,
            f"{container} Mandatory Autosar parameters [{n}]",
            _hdr_format_for_depth(fmts, 1),
        )
        row_idx += 1
        for r in sorted(grouped[container], key=lambda x: x.get("Parameter", "")):
            _write_param_row(ws, fmts, row_idx, cols, r, depth=1)
            ws.set_row(row_idx, None, None, {"level": 1})
            row_idx += 1
        row_idx += 1  # blank separator

    _autosize_columns(ws, cols)


def _build_tb_tree(tb_rows: list[dict]) -> dict:
    """Convert flat per-TimeBase rows into a nested AUTOSAR-shaped tree.

    Tree shape::

        {
          "tb_params": [row, ...],         # the StbMSynchronizedTimeBase
                                           # container's own params
          "children": OrderedDict({        # nested sub-containers
            "<sub_short_name>": {
              "label":    "<sub_short_name>",
              "params":   [row, ...],
              "children": OrderedDict(),   # StbM has no level-3 nesting,
                                           # but kept for API symmetry
                                           # with the recursive renderer.
            },
            ...
          }),
        }
    """
    from collections import OrderedDict

    tree: dict = {"tb_params": [], "children": OrderedDict()}

    by_short: dict[str, list[dict]] = {}
    for r in tb_rows:
        cname = r.get("Container", "")
        canon = _canonical_container(cname)
        if canon == "StbMSynchronizedTimeBase":
            tree["tb_params"].append(r)
            continue
        by_short.setdefault(cname, []).append(r)

    sorted_shorts = sorted(by_short.keys(), key=_container_order)
    for short_name in sorted_shorts:
        node = {
            "label":    short_name,
            "params":   by_short[short_name],
            "children": OrderedDict(),
        }
        tree["children"][short_name] = node

    sorted_top = sorted(tree["children"].keys(), key=_container_order)
    tree["children"] = OrderedDict(
        (k, tree["children"][k]) for k in sorted_top
    )
    return tree


def _count_node_params(node: dict) -> int:
    """Total parameter rows under ``node`` and its descendants."""
    return len(node.get("params", [])) + sum(
        _count_node_params(c) for c in node.get("children", {}).values()
    )


def _write_tb_sheets(writer, fmts, rows: list[dict], has_baseline: bool) -> None:
    """One sheet per StbMSynchronizedTimeBase, sub-containers nested.

    StbM only has 2 levels of nesting (TimeBase + its sub-containers),
    so the recursion only goes one extra deep — but we use the same
    ``_emit_subgroup`` helper for symmetry with the CanTSyn writer.
    """
    by_tb = _tb_rows(rows)
    if not by_tb:
        return

    cols = _hierarchy_columns(has_baseline)
    wb = writer.book
    used_names: set[str] = {ws.name for ws in wb.worksheets()}

    for idx, tb_name in enumerate(sorted(by_tb.keys()), start=2):
        tb_rows_for_sheet = by_tb[tb_name]
        sheet_name = _sanitize_sheet_name(f"{idx}_{tb_name}", used_names)
        ws = wb.add_worksheet(sheet_name)
        writer.sheets[sheet_name] = ws

        ws.outline_settings(visible=True, symbols_below=False,
                            symbols_right=True, auto_style=False)

        ws.merge_range(0, 0, 0, len(cols) - 1,
                       f"SynchronizedTimeBase: {tb_name}", fmts["section_hdr"])
        ws.set_row(0, 22)
        ws.write_row(1, 0, cols, fmts["header"])

        tree = _build_tb_tree(tb_rows_for_sheet)

        row_idx = 2

        # 1) StbMSynchronizedTimeBase's own parameters.
        if tree["tb_params"]:
            n = len(tree["tb_params"])
            ws.merge_range(
                row_idx, 0, row_idx, len(cols) - 1,
                f"StbMSynchronizedTimeBase Mandatory Autosar parameters [{n}]",
                _hdr_format_for_depth(fmts, 1),
            )
            row_idx += 1
            for r in sorted(tree["tb_params"],
                            key=lambda x: x.get("Parameter", "")):
                _write_param_row(ws, fmts, row_idx, cols, r, depth=1)
                ws.set_row(row_idx, None, None, {"level": 1})
                row_idx += 1
            row_idx += 1  # blank separator

        # 2) Sub-containers (LocalTimeClock / TimeCorrection / ...).
        for child_name, child_node in tree["children"].items():
            row_idx = _emit_subgroup(
                ws, fmts, row_idx, cols,
                name=child_name, node=child_node, depth=1,
            )

        _autosize_columns(ws, cols)


def _emit_subgroup(ws, fmts, row_idx: int, cols: list[str],
                   *, name: str, node: dict, depth: int) -> int:
    """Recursively emit one container header + its params + its children.

    See CanTSyn's identically-named helper for the depth/outline contract.
    StbM's tree never goes past depth 2 in practice but the recursion is
    written generically so future schema additions Just Work.
    """
    n_total = _count_node_params(node)
    label = f"{_depth_indent(depth - 1)}{name}"
    if n_total:
        label += f"  [{n_total}]"
    ws.merge_range(row_idx, 0, row_idx, len(cols) - 1,
                   label, _hdr_format_for_depth(fmts, depth))
    ws.set_row(row_idx, None, None, {"level": max(depth - 1, 0)})
    row_idx += 1

    for r in sorted(node["params"], key=lambda x: x.get("Parameter", "")):
        _write_param_row(ws, fmts, row_idx, cols, r, depth=depth)
        ws.set_row(row_idx, None, None, {"level": depth})
        row_idx += 1

    for sub_name, sub_node in node["children"].items():
        row_idx = _emit_subgroup(
            ws, fmts, row_idx, cols,
            name=sub_name, node=sub_node, depth=depth + 1,
        )

    return row_idx


def _write_param_row(ws, fmts, row_idx: int, cols: list[str],
                     row: dict, depth: int = 0) -> None:
    """Write a single parameter row into a hierarchy sheet (with indent)."""
    src = row.get("Source", "")
    diff = row.get("Diff", "") if "Diff" in row else ""
    val_fmt = _value_cell_format(fmts, src, diff)
    indent = _depth_indent(depth)

    for col_idx, col_name in enumerate(cols):
        if col_name == "Container":
            ws.write(row_idx, col_idx, indent + str(row.get(col_name, "")))
            continue
        if col_name == "Description":
            ws.write(row_idx, col_idx,
                     _param_description(row.get("Parameter", "")),
                     fmts["wrap"])
            continue
        cell_val = row.get(col_name, "")
        if col_name == "Value" and val_fmt is not None:
            ws.write(row_idx, col_idx, cell_val, val_fmt)
        else:
            ws.write(row_idx, col_idx, cell_val)


def _autosize_columns(ws, cols: list[str]) -> None:
    """Reasonable per-column widths for the hierarchy sheets."""
    width_map = {
        "Container":     32,
        "Parameter":     38,
        "Value":         22,
        "ARXML 现有值":  22,
        "Diff":          10,
        "Apply":         8,
        "Description":   60,
    }
    for i, col in enumerate(cols):
        ws.set_column(i, i, width_map.get(col, 18))


def extract_params_regex_fallback(doc_text: str) -> dict[str, Any]:
    """Regex-based extraction fallback when LLM is unavailable.

    Handles four common shapes seen in real-world SWRS documents:

    1. Direct: ``StbMXxx is set to 0`` / ``StbMXxx = 0`` / ``StbMXxx shall be 0``
    2. With an inline parenthetical description between name and verb:
       ``StbMXxx (Time Base ID) of Synchronized Time Base is set to 0``
    3. Soft-wrapped across a single line break (``... is\nset to 0``).
    4. Table form: ``StbMXxx\\t0`` or ``StbMXxx: 0`` or ``StbMXxx | 0``.

    The ``{0,200}?`` cap in the middle section stays non-greedy and, by
    excluding ``.`` / ``;``, won't bleed into a neighbouring sentence.
    """
    from .stbm_schema import ALL_PARAM_NAMES

    param_pattern = "|".join(re.escape(n) for n in ALL_PARAM_NAMES)
    value_pattern = (
        r"[0-9]+\.?[0-9]*[a-zA-Z]*"  # numeric / numeric-with-unit
        r"|[A-Z_]+[A-Z0-9_]*"         # ENUM-style identifier
        r"|TRUE|FALSE|true|false"
    )
    # Shapes 1–3: "<name> [optional description] <verb> <value>"
    # Middle section caps at 200 chars, does not cross a sentence
    # terminator (``.``/``;``) so we don't glue unrelated clauses.
    verbose_pattern = re.compile(
        rf"({param_pattern})"
        rf"(?:[^.;]{{0,200}}?)"
        rf"(?:is\s+set\s+to|shall\s+be\s*=?\s*|set\s+to|to\s+be|=)\s*"
        rf"({value_pattern})",
        re.IGNORECASE | re.DOTALL,
    )
    # Shape 4: table-style separator (tab / colon / pipe / 2+ spaces).
    table_pattern = re.compile(
        rf"({param_pattern})\s*[:\t|]+\s*({value_pattern})",
        re.IGNORECASE,
    )
    # Shape 4b: two or more spaces between name and value on the same line
    # (what pdfplumber's .extract_text() emits for aligned table columns).
    spaced_pattern = re.compile(
        rf"({param_pattern})[ \t]{{2,}}({value_pattern})\b",
        re.IGNORECASE,
    )
    patterns = (verbose_pattern, table_pattern, spaced_pattern)

    results: dict[str, Any] = {
        "global": {"StbMGeneral": {}},
        "time_bases": {"default": {"StbMSynchronizedTimeBase": {}, "StbMTimeCorrection": {}, "StbMLocalTimeClock": {}}},
        "requirements": [],
    }

    general_params = {
        "StbMDevErrorDetect", "StbMMainFunctionPeriod",
        "StbMTimeRecordingSupport", "StbMVersionInfoApi",
        "StbMGetCurrentTimeExtendedAvailable", "StbMTimerStartThreshold",
    }
    correction_params = {
        "StbMAllowMasterRateCorrection", "StbMMasterRateDeviationMax",
        "StbMOffsetCorrectionAdaptionInterval", "StbMOffsetCorrectionJumpThreshold",
        "StbMRateCorrectionMeasurementDuration", "StbMRateCorrectionsPerMeasurementDuration",
        "StbMRateCorrectionThreshold",
    }
    clock_params = {"StbMClockFrequency", "StbMClockPrescaler", "StbMLocalTimeHardware"}

    seen: set[tuple[str, str]] = set()
    for pat in patterns:
        for match in pat.finditer(doc_text):
            name = match.group(1)
            value = match.group(2).strip().rstrip(".")

            if value.lower().endswith("s") and value[:-1].replace(".", "").isdigit():
                value = value[:-1]

            canonical = None
            for known in ALL_PARAM_NAMES:
                if known.lower() == name.lower():
                    canonical = known
                    break
            if not canonical:
                continue

            # Dedupe across the three patterns — first match wins.
            key = (canonical, value)
            if key in seen:
                continue
            seen.add(key)

            if canonical in general_params:
                results["global"]["StbMGeneral"][canonical] = value
            elif canonical in correction_params:
                results["time_bases"]["default"]["StbMTimeCorrection"][canonical] = value
            elif canonical in clock_params:
                results["time_bases"]["default"]["StbMLocalTimeClock"][canonical] = value
            else:
                results["time_bases"]["default"]["StbMSynchronizedTimeBase"][canonical] = value

            results["requirements"].append({
                "req_id": "",
                "parameter": canonical,
                "value": value,
                "original_text": match.group(0).strip()[:200],
            })

    return results