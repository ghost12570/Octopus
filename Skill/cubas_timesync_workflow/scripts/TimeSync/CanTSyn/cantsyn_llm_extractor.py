"""LLM-based CanTSyn parameter extractor.

Parses documents, sends text to LLM, validates & outputs JSON + Excel.
"""
from __future__ import annotations

import json
import logging
import re
import sys
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("cantsyn.extractor")

_TOOL_DIR = Path(__file__).resolve().parent              # skills/cubas_timesync_workflow/scripts/TimeSync/CanTSyn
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
    target_domains: list | None = None,
) -> dict[str, Any]:
    """Single-file convenience wrapper around :func:`extract_params_from_files`.

    Kept for backward compatibility — historical callers (Cursor/Claude
    workspaces, smoke tests, the CLI before multi-input support) all
    use this single-file entry.  Multi-file behaviour now lives in
    :func:`extract_params_from_files`; this wrapper packages the sole
    input as a one-element list.  Mirrors the StbM extractor's API.
    """
    return extract_params_from_files(
        input_files=[input_file],
        output_dir=output_dir,
        config_profile=config_profile,
        baseline_arxml=baseline_arxml,
        target_domains=target_domains,
    )


def extract_params_from_files(
    input_files: list,
    output_dir: str | Path | None = None,
    config_profile: Optional[str] = None,
    baseline_arxml: str | Path | None = None,
    merge_strategy: str = "last_wins",
    target_domains: list | None = None,
) -> dict[str, Any]:
    """Multi-file extract — pipeline orchestrator (NOTES.md #28 part 2).

    Six-step user flow chosen by the user on 2026-05-11:

    1. FileSelector picks N requirement docs (handled in CLI before us).
    2. **For every file**, run the LLM and write a per-file tmp Excel
       (ALWAYS — not only when a conflict is detected like the original
       #25 design). This makes single-file truth visible to the user
       even when no conflict exists, which is what surfaces "the LLM
       silently dropped Word's data" failure modes.
    3. Detect cross-file conflicts at ``(domain, container, param)``
       granularity — exit with ``_action=needs_conflict_resolution``
       to let the CLI emit a confirm bubble per conflict.
    4. Once conflicts are resolved (or there were none), merge into a
       single dict.
    5. If the merged ``time_domains["default"]`` bucket is non-empty
       and module == cantsyn, exit with
       ``_action=needs_domain_pick`` so the CLI emits the domain
       mapping bubble. ``target_domains`` already supplied by the
       caller (CLI override) short-circuits the bubble.
    6. ``finalize_with_domains`` (called from
       ``_handle_domain_continuation`` in the CLI) expands ``default``
       into the picked domains and writes the final Excel.

    Returns one of three actions, mirrored by StbM extractor too:

    * ``{"_action": "needs_conflict_resolution", "_conflict_payload": ...}``
    * ``{"_action": "needs_domain_pick", "_domain_payload": ...}``
    * ``{"_action": "success", "_excel_path": ..., ...merged...}``

    The CLI (``timesync_extract.py``) routes on ``_action``.
    """
    if not input_files:
        raise ValueError("extract_params_from_files: input_files must be non-empty")

    output_path = _resolve_output_dir(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    # Pre-compute timestamp once so per-file JSONs (written below) and
    # the final merged Excel (written by ``finalize_with_domains``)
    # share the same ``<ts>`` prefix. NOTES.md #28 part 3: visible
    # grouping is the whole point of the per-file JSON feature — user
    # asked for "多份需求文档提取结果输出多个 json 文件" and a shared
    # timestamp lets ``ZEEKR_CC1E_CanTSyn_<ts>.xlsx`` be visually
    # paired with ``ZEEKR_CC1E_CanTSyn_<ts>_req<i>_<stem>.json``.
    from datetime import datetime
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    # Step 2a: per-file LLM extract → list of dicts.
    # NOTES.md #33 (2026-05-14): documents are processed in PARALLEL —
    # each ``_extract_pipeline`` call is independent (no shared state)
    # so we can run them under a ThreadPoolExecutor. Pre-fix: 2 docs
    # × ~120s each (4 chunks × 60s timeout / 4 workers) = ~240s total
    # which was right at the SARA framework subprocess timeout (300s)
    # safety boundary — first run with baseline pick triggered the
    # framework kill at exactly 300s. Post-fix: max(per-doc time) ≈
    # ~120s, comfortably inside the 300s budget. Worker count is
    # capped at 4 (mirrors the per-chunk ThreadPoolExecutor inside
    # ``_extract_pipeline`` to avoid thread explosion when many docs
    # × many chunks all queue LLM calls).
    from concurrent.futures import ThreadPoolExecutor
    if len(input_files) <= 1:
        # Single-file fast path skips the executor overhead.
        per_file_dicts: list[dict] = [
            _extract_pipeline(input_files[0], config_profile=config_profile)
        ]
    else:
        # Preserve input order with a list pre-allocated to len(input_files)
        # so per-file JSONs and the merged dict's last-wins semantics
        # stay stable across runs (don't depend on which thread finishes
        # first).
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

    # Fold LLM-invented numeric / non-baseline TimeDomain bucket names
    # (e.g. ``"9"`` / ``"0"`` from DomainId confusion) into ``default``
    # *before* conflict detection and per-file audit Excels. Without
    # this, ``detect_conflicts`` treats ``(tb, "9", ...)`` and
    # ``(tb, "0", ...)`` as unrelated coordinates and misses DomainId
    # disagreements (NOTES.md #28 — user repro 2026-05-22).
    for d in per_file_dicts:
        if isinstance(d, dict):
            _normalize_extracted_time_domains(d, baseline_arxml)

    # Step 2b: write per-file extraction JSONs to project Output (NOTES.md
    # #28 part 3, 2026-05-11 v5). One JSON per requirement document so
    # the user can inspect raw LLM output side-by-side without opening
    # tmp Excels. These persist beyond pipeline cleanup — they're the
    # audit trail for "did the LLM read this file correctly?". Files
    # land next to the final merged Excel sharing its ``<ts>`` prefix.
    per_file_jsons = _write_per_file_jsons(
        per_file_dicts, input_files, output_path, timestamp,
    )

    # Step 2c: ALWAYS write per-file tmp Excels (conflict or not).
    # NOTES.md #28 part 2: in the old design these were only generated
    # when a conflict was detected, hiding silent-drop failures (the
    # Word bug user reported on 2026-05-11). Now they're always there
    # for the user to inspect, and cleanup happens at pipeline end.
    from TimeSync._domain_pick import (  # noqa: E402
        make_session_id, session_tmp_dir, save_state as save_pipeline_state,
    )
    sid = make_session_id()
    tmp_dir = session_tmp_dir(sid)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_excels = _write_per_file_excels(
        per_file_dicts, input_files, tmp_dir, baseline_arxml,
    )

    # Step 3: detect conflicts.
    from TimeSync._conflict import (  # noqa: E402
        detect_conflicts, save_state as save_conflict_state,
        build_prompt, build_choices,
    )
    conflicts = detect_conflicts(per_file_dicts, tb_key="time_domains")

    if conflicts:
        # Conflict path: persist conflict state alongside pipeline state
        # in the SAME tmp dir (#28 part 2 — _domain_pick now uses the
        # same SESSION_PREFIX as _conflict so both writes land in
        # ``%TEMP%/timesync_<sid>/``). After the user resolves all
        # conflicts, ``apply_all_picks_and_finalize`` re-merges and
        # re-routes to needs_domain_pick (or straight to success when
        # default is empty).
        c_state = {
            "module": "cantsyn",
            "source_files": [str(f) for f in input_files],
            "output_dir": str(output_path),
            "baseline_arxml": str(baseline_arxml) if baseline_arxml else None,
            "config_profile": config_profile,
            "per_file_dicts": per_file_dicts,
            "conflicts": conflicts,
            "resolved": {},
            "tmp_excels": [str(p) for p in tmp_excels],
            "per_file_jsons": [str(p) for p in per_file_jsons],
            "target_domains": list(target_domains) if target_domains else None,
            "timestamp": timestamp,
        }
        save_conflict_state(sid, c_state)

        logger.info(
            "Multi-file extract: %d file(s), %d conflict(s) detected — "
            "session %s, tmp Excels in %s",
            len(input_files), len(conflicts), sid, tmp_dir,
        )

        # NOTES.md #28 part 5: bulk payload now ships ALL conflicts in
        # one bubble so the user picks every winner in a single round-
        # trip. Old per-conflict ``prompt`` / ``choices`` / ``progress``
        # fields are kept for back-compat (a stale front-end falls back
        # to the legacy single-step UI; the LLM also sees them and
        # could in principle still drive ``--pick``). The new
        # ``conflicts`` field carries N independent button groups for
        # the new ``BulkConflictPicker`` component.
        from TimeSync._conflict import (  # noqa: E402
            build_bulk_prompt, build_bulk_choices,
        )
        first = conflicts[0]
        return {
            "_action": "needs_conflict_resolution",
            "module": "cantsyn",
            "_conflict_payload": {
                "sid": sid,
                # New bulk fields (preferred):
                "prompt": build_bulk_prompt(
                    conflicts, c_state["source_files"],
                    c_state["tmp_excels"], c_state["per_file_jsons"],
                ),
                "conflicts": build_bulk_choices(conflicts, c_state["source_files"]),
                "tmp_files": c_state["tmp_excels"],
                "per_file_jsons": c_state["per_file_jsons"],
                # Legacy single-step fields (kept for back-compat /
                # graceful degradation; new front-end ignores these):
                "choices": build_choices(first, c_state["source_files"]),
                "progress": [1, len(conflicts)],
            },
        }

    # No-conflict path: merge directly and decide step 5 vs 6.
    merged = _merge_results(per_file_dicts)
    all_warnings: list[str] = []
    for d in per_file_dicts:
        all_warnings.extend(d.get("_validation_warnings", []) or [])
    if all_warnings:
        merged["_validation_warnings"] = all_warnings

    return _route_after_merge(
        sid=sid,
        merged=merged,
        per_file_excels=[str(p) for p in tmp_excels],
        per_file_jsons=[str(p) for p in per_file_jsons],
        baseline_arxml=baseline_arxml,
        output_path=output_path,
        source_files=[str(f) for f in input_files],
        module="cantsyn",
        target_domains=target_domains,
        timestamp=timestamp,
    )


def continue_with_pick(sid: str, pick: int) -> dict[str, Any]:
    """CanTSyn mirror of StbM's :func:`continue_with_pick`."""
    from TimeSync._conflict import (  # noqa: E402
        load_state, save_state, build_prompt, build_choices,
    )
    state = load_state(sid)

    n_resolved = len(state.get("resolved") or {})
    n_total = len(state.get("conflicts") or [])
    if n_resolved >= n_total:
        return finalize_extraction(sid)

    state["resolved"][str(n_resolved)] = pick
    save_state(sid, state)
    n_now_resolved = n_resolved + 1
    if n_now_resolved >= n_total:
        return finalize_extraction(sid)

    nxt = state["conflicts"][n_now_resolved]
    return {
        "_action": "needs_conflict_resolution",
        "module": state.get("module", "cantsyn"),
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
    """All conflicts resolved — merge and route to step 5 (domain
    pick) or step 6 (final Excel directly).

    NOTES.md #28 part 2: previously this also wrote the final Excel
    and cleaned up the session. Now it stops at the merge + route
    decision; the actual write happens in
    :func:`finalize_with_domains` once the domain bubble (or the
    skip path) returns.
    """
    from TimeSync._conflict import (  # noqa: E402
        load_state, apply_resolutions,
    )
    state = load_state(sid)

    merged = apply_resolutions(
        per_file_dicts=state["per_file_dicts"],
        conflicts=state["conflicts"],
        resolved=state.get("resolved") or {},
        merge_fn=_merge_results,
        tb_key="time_domains",
    )

    all_warnings: list[str] = []
    for d in state["per_file_dicts"]:
        all_warnings.extend(d.get("_validation_warnings", []) or [])
    if all_warnings:
        merged["_validation_warnings"] = all_warnings

    return _route_after_merge(
        sid=sid,
        merged=merged,
        per_file_excels=state.get("tmp_excels") or [],
        per_file_jsons=state.get("per_file_jsons") or [],
        baseline_arxml=state.get("baseline_arxml") or None,
        output_path=Path(state["output_dir"]),
        source_files=state.get("source_files") or [],
        module=state.get("module", "cantsyn"),
        target_domains=state.get("target_domains") or None,
        timestamp=state.get("timestamp"),
    )


def apply_all_picks_and_finalize(sid: str, picks_csv: str) -> dict[str, Any]:
    """Bulk variant of :func:`continue_with_pick` (NOTES.md #28 part 5).

    Decode *picks_csv* into a ``{conflict_idx_str: file_idx}`` dict
    covering ALL conflicts at once, persist it into the session state,
    then call :func:`finalize_extraction` which already knows how to
    re-merge and route to step 5 (domain pick) or step 6 (final Excel).

    *picks_csv* shape: comma-separated ints, one per conflict in the
    same order ``detect_conflicts`` returned. ``-1`` = skip (use
    last-wins). Empty / missing tokens default to ``-1`` (defensively
    forgiving — the user message is the LLM-generated; we'd rather
    apply with sensible defaults than crash on a malformed picks
    string).
    """
    from TimeSync._conflict import (  # noqa: E402
        load_state, save_state, parse_bulk_picks,
    )
    state = load_state(sid)
    n_conflicts = len(state.get("conflicts") or [])
    resolved = parse_bulk_picks(picks_csv, n_conflicts)
    state["resolved"] = resolved
    save_state(sid, state)

    logger.info(
        "Bulk-resolved %d conflict(s): %s — finalising session %s",
        n_conflicts,
        ", ".join(f"#{i}={p}" for i, p in resolved.items()),
        sid,
    )
    return finalize_extraction(sid)


def finalize_with_domains(
    sid: str, target_domains: list | None,
) -> dict[str, Any]:
    """Step 6 — apply *target_domains* to the persisted pipeline merged
    dict, write the final Excel, clean up the whole tmp session.

    Called by ``timesync_extract._handle_domain_continuation`` after
    the user clicks 确定 / 跳过映射 in the domain bubble. Also called
    by ``_route_after_merge`` directly when the bubble is skippable
    (default bucket empty, or target_domains pre-supplied via CLI).
    """
    from TimeSync._domain_pick import load_state, cleanup_session  # noqa: E402
    state = load_state(sid)

    merged = state.get("merged") or {}
    output_path = Path(state["output_dir"])
    baseline = state.get("baseline_arxml") or None
    timestamp = state.get("timestamp")
    per_file_jsons = state.get("per_file_jsons") or []
    module = state.get("module", "cantsyn")

    excel_path = _persist_excel(
        merged, output_path,
        baseline_arxml=baseline,
        target_domains=target_domains,
        timestamp=timestamp,
    )
    logger.info(
        "Pipeline finalised: target_domains=%s → %s",
        target_domains, excel_path,
    )

    # Cleanup removes conflict_state.json + domain_state.json + every
    # per-file tmp Excel. The user has the final Excel; the per-file
    # tmps were already shown via the bubble's tmp_files reference.
    # NOTE: per-file JSONs in the project Output dir are NOT cleaned —
    # they're the persistent audit trail (NOTES.md #28 part 3).
    cleanup_session(sid)

    # Build a SLIM envelope-friendly result instead of returning the
    # raw merged dict (NOTES.md #28 part 5 hot-fix, 2026-05-12). The
    # raw merged dict contains the entire LLM extraction tree (global
    # / time_domains nested by container/param + requirements list)
    # which, when promoted to the envelope top level, gets dumped
    # by progress_reporter as a 50+ line ```json``` fence — exactly
    # the "大段文字" symptom #27 part 4 was supposed to fix. The slim
    # shape mirrors what ``_finalise_result`` produces from the
    # ``_run_cantsyn`` path so ``_finalize_extract_envelope``'s strip
    # list (global_params / timedomain_params / requirements / ...
    # as integers) actually matches the field names this returns.
    n_global = sum(
        len(v) for v in (merged.get("global") or {}).values()
        if isinstance(v, dict)
    )
    n_td = sum(
        sum(len(p) for p in c.values() if isinstance(p, dict))
        for c in (merged.get("time_domains") or {}).values()
        if isinstance(c, dict)
    )
    n_reqs = len(merged.get("requirements") or [])
    warnings = merged.get("_validation_warnings") or []

    out: dict[str, Any] = {
        "_action": "success",
        "_excel_path": str(excel_path),
        "module": module,
        "global_params": n_global,
        "timedomain_params": n_td,
        "requirements": n_reqs,
        "warnings": len(warnings),
        "input_files_count": len(state.get("source_files") or []),
        "output_dir": str(output_path),
        "output_files": [str(excel_path)],
        "params_excel": str(excel_path),
        "applied": False,
    }
    if per_file_jsons:
        out["_per_file_jsons"] = per_file_jsons
        # Also surface JSONs in user-visible output_files so the
        # frontend's "✓ 提取完成 输出: ..." bubble shows them.
        out["output_files"].extend(str(p) for p in per_file_jsons)
    if warnings:
        # Keep validation warnings under the underscore-prefixed key so
        # _finalize_extract_envelope's strip-non-underscore-fields rule
        # leaves them alone, AND make a one-line summary the LLM can
        # surface verbatim ("N validation warnings — see Excel
        # Validation sheet").
        out["_validation_warnings"] = warnings
    return out


def _route_after_merge(
    sid: str,
    merged: dict,
    per_file_excels: list[str],
    per_file_jsons: list[str],
    baseline_arxml: Any,
    output_path: Path,
    source_files: list,
    module: str,
    target_domains: list | None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Common step-5 routing for both the no-conflict path and the
    post-conflict-resolve path. Persists pipeline state into the
    domain session file then either:

    - ``target_domains`` pre-supplied (CLI override) → bypass the
      bubble, call ``finalize_with_domains`` directly.
    - ``module != cantsyn`` (StbM MVP) → bypass, finalize directly.
    - ``time_domains["default"]`` empty / missing → no expansion
      needed, bypass and finalize directly.
    - else → emit ``_action=needs_domain_pick``.
    """
    from TimeSync._domain_pick import save_state, scan_domains  # noqa: E402

    _normalize_extracted_time_domains(merged, baseline_arxml)

    pipeline_state = {
        "phase": "ready_for_domain_pick",
        "module": module,
        "merged": merged,
        "per_file_excels": per_file_excels,
        "per_file_jsons": per_file_jsons,
        "baseline_arxml": str(baseline_arxml) if baseline_arxml else baseline_arxml,
        "output_dir": str(output_path),
        "source_files": source_files,
        "timestamp": timestamp,
    }

    skip_bubble = (
        module != "cantsyn"
        or not _default_bucket_non_empty(merged)
        or target_domains is not None
    )
    if skip_bubble:
        # Persist enough for finalize_with_domains to do its job, then
        # short-circuit. Cleanup still happens inside finalize_with_domains.
        save_state(sid, pipeline_state)
        logger.info(
            "Skipping domain pick (module=%s, default_empty=%s, "
            "target_domains_pinned=%s) → finalising directly",
            module, not _default_bucket_non_empty(merged),
            target_domains is not None,
        )
        return finalize_with_domains(sid, target_domains=target_domains)

    # Domain bubble path: scan baseline candidates + persist + emit.
    candidates = scan_domains(module, baseline_arxml)
    pipeline_state["candidates"] = candidates
    save_state(sid, pipeline_state)
    logger.info(
        "Routing to domain pick: sid=%s, %d baseline candidates, "
        "default bucket has %d container(s)",
        sid, len(candidates),
        len((merged.get("time_domains") or {}).get("default") or {}),
    )

    # Build the prompt + choices payload (mirrors _emit_needs_domain_pick
    # in CLI but without the envelope wrapper — that's the CLI's job).
    from TimeSync._domain_pick import build_prompt, build_choices  # noqa: E402
    prompt = build_prompt(module, candidates, source_files, baseline_arxml)
    return {
        "_action": "needs_domain_pick",
        "module": module,
        "_domain_payload": {
            "sid": sid,
            "prompt": prompt,
            "choices": build_choices(candidates),
            "default_all_checked": True,
            "allow_manual": True,
            "baseline_arxml": str(baseline_arxml) if baseline_arxml else None,
            "per_file_excels": per_file_excels,
            "per_file_jsons": per_file_jsons,
        },
    }


def _default_bucket_non_empty(merged: dict) -> bool:
    """Helper for routing decision: is the LLM-extracted ``default``
    domain bucket non-empty? When empty, the domain bubble has nothing
    to map, so we skip it (the user wouldn't be making any meaningful
    decision and would feel pestered).
    """
    bucket = (merged.get("time_domains") or {}).get("default")
    if not isinstance(bucket, dict):
        return False
    # Non-empty if any container has at least one parameter.
    for _cname, params in bucket.items():
        if isinstance(params, dict) and params:
            return True
    return False


def _normalize_extracted_time_domains(
    merged: dict[str, Any],
    baseline_arxml: str | Path | None,
) -> None:
    """Fold non-baseline TimeDomain buckets back into ``default``.

    Requirement documents may mention a numeric
    ``CanTSynGlobalTimeDomainId`` value such as ``3``. That is a
    parameter value, not a real ECUC TimeDomain short-name. If the LLM
    emits ``time_domains={"3": ...}``, allowing that bucket to survive
    would create a synthetic Excel sheet (for example ``2_3``) and skip
    the domain picker because ``default`` appears empty. SARA must never
    invent new TimeDomains from requirement text, so only baseline-known
    short-names are allowed to remain as concrete buckets.
    """
    time_domains = merged.get("time_domains")
    if not isinstance(time_domains, dict) or not time_domains:
        return

    baseline_path = _resolve_baseline_arxml(baseline_arxml)
    allowed_domains: set[str] = {"default"}
    if baseline_path is not None:
        try:
            from .cantsyn_arxml_writer import list_time_domains

            allowed_domains.update(
                str(entry.get("name")).strip()
                for entry in list_time_domains(baseline_path)
                if str(entry.get("name") or "").strip()
            )
        except Exception as exc:
            logger.warning(
                "Could not load baseline TimeDomain names from %s: %s. "
                "Non-default extracted buckets will be folded into default.",
                baseline_path,
                exc,
            )

    normalized: dict[str, dict[str, dict[str, Any]]] = {}
    remapped: list[str] = []
    for raw_domain_name, containers in time_domains.items():
        domain_name = str(raw_domain_name or "").strip()
        if not domain_name or domain_name.lower() == "none":
            domain_name = "default"

        bucket_name = domain_name if domain_name in allowed_domains else "default"
        if bucket_name != domain_name:
            remapped.append(domain_name)

        bucket = normalized.setdefault(bucket_name, {})
        if not isinstance(containers, dict):
            continue
        for container_name, params in containers.items():
            if container_name not in bucket:
                bucket[container_name] = {}
            if isinstance(params, dict):
                bucket[container_name].update(params)

    merged["time_domains"] = normalized

    if remapped:
        remapped_sorted = sorted(set(remapped))
        warning = (
            "Moved extracted non-baseline TimeDomain buckets to default: "
            + ", ".join(remapped_sorted)
            + ". SARA does not create new TimeDomains from requirement text."
        )
        warnings = merged.setdefault("_validation_warnings", [])
        if isinstance(warnings, list) and warning not in warnings:
            warnings.append(warning)
        logger.warning(warning)


# ── helpers ───────────────────────────────────────────────────────────────

# AUTOSAR ECUC role classification: a CanTSynGlobalTimeDomain may host
# a Master sub-container OR a Slave sub-container, never both. NOTES.md
# #28 part 6 (2026-05-12): _expand_default_into_targets now consults a
# baseline-derived role map so it skips Master params on slave domains
# and vice versa — without this filter, expanding default into ALL
# domains produced Excels that mixed Master + Slave rows under the
# same domain (visible in user's 2026-05-12 screenshot). Containers
# that aren't role-specific (e.g. CanTSynGlobalTimeDomain shell with
# DomainId / UseExtendedMsgFormat) are always expanded.
_MASTER_CONTAINER_NAMES = {"CanTSynGlobalTimeMaster", "CanTSynGlobalTimeMasterPdu"}
_SLAVE_CONTAINER_NAMES = {"CanTSynGlobalTimeSlave", "CanTSynGlobalTimeSlavePdu"}


def _container_role_filter(container_name: str, role: str | None) -> bool:
    """Return True iff *container_name*'s params should be expanded
    into a target domain whose AUTOSAR role is *role*.

    * ``role="master"`` → drop slave-only containers
    * ``role="slave"``  → drop master-only containers
    * ``role=None``     → permissive (expand both — back-compat for
      ``--no-baseline`` and unknown / freshly-typed domain names)
    * Containers that aren't tagged as master- or slave-specific
      (the ``CanTSynGlobalTimeDomain`` shell itself, holding
      ``CanTSynGlobalTimeDomainId`` / ``CanTSynUseExtendedMsgFormat``
      etc.) → always expand.
    """
    if role is None:
        return True
    if container_name in _MASTER_CONTAINER_NAMES:
        return role == "master"
    if container_name in _SLAVE_CONTAINER_NAMES:
        return role == "slave"
    return True


def _expand_default_into_targets(
    merged: dict,
    target_domains: list[str] | None,
    domain_roles: dict[str, str | None] | None = None,
) -> None:
    """In-place: copy ``merged["time_domains"]["default"]`` into every
    name in *target_domains* and drop the ``default`` bucket.

    NOTES.md #28: the LLM extractor groups params with no explicit
    domain hint into ``time_domains["default"]`` — historically the
    apply-side broadcast in :func:`apply_params_to_arxml` then
    fanned them out across every real domain. With the new domain-
    mapping picker the user can be more selective: only the domains
    they ticked in the bubble (or ``*`` = all → equivalent to the
    legacy broadcast) receive the expansion. We do the expansion
    here, in extractor space, so the produced Excel becomes the
    single source of truth and apply-side broadcast is no longer
    silently amplifying the row count.

    NOTES.md #28 part 6 (2026-05-12): *domain_roles* maps each target
    domain name to ``"master"`` / ``"slave"`` / ``None`` (derived
    from the baseline ARXML by ``list_time_domains``). Master-only
    containers (``CanTSynGlobalTimeMaster`` etc.) are not expanded
    into slave domains and vice versa, matching AUTOSAR's "one role
    per domain" rule. ``None`` (unknown role) falls back to the old
    permissive "expand both" behaviour so ``--no-baseline`` users
    and user-typed manual domain names don't silently lose params.

    No-op when *target_domains* is falsy:
      * ``None`` (no picker used / picker resume not yet finished /
        ``--no-baseline`` user skipped the bubble),
      * ``[]`` (user explicitly unticked everything),
      * empty string after normalisation upstream.

    In those cases the ``default`` bucket survives in the Excel and
    apply-side broadcast still kicks in as the back-compat path.

    Per-domain merge rule: existing values in a target bucket take
    precedence over the ``default`` value being copied in. Concretely,
    if the LLM extracted ``CanTSynGlobalTimeMaster.cycle = 100ms``
    under ``default`` AND ``cycle = 50ms`` under
    ``CanTSynGlobalTimeDomain_2_FrSync``, the target bucket keeps
    50ms and only inherits parameters not already set. This mirrors
    the apply-side ``_find_container`` precedence (exact match wins
    over broadcast).
    """
    if not target_domains:
        return
    td_dict = merged.get("time_domains") or {}
    default_bucket = td_dict.pop("default", None)
    if not isinstance(default_bucket, dict) or not default_bucket:
        return
    roles = domain_roles or {}
    for tname in target_domains:
        if not isinstance(tname, str) or not tname.strip():
            continue
        role = roles.get(tname)  # "master" / "slave" / None
        bucket = td_dict.setdefault(tname, {})
        for cname, params in default_bucket.items():
            if not isinstance(params, dict):
                continue
            # Role gate: skip containers that don't belong to this
            # domain's role. AUTOSAR forbids master+slave coexistence;
            # silently letting both expand led to the "Slave params
            # under a Master-only domain" Excel rows in the user's
            # 2026-05-12 screenshot.
            if not _container_role_filter(cname, role):
                logger.debug(
                    "_expand_default_into_targets: skipping %s for domain "
                    "%s (role=%s) — container is opposite-role only",
                    cname, tname, role,
                )
                continue
            existing = bucket.setdefault(cname, {})
            if not isinstance(existing, dict):
                # Defensive: if a malformed bucket is in the way,
                # don't blow up — log and skip this container.
                logger.warning(
                    "Cannot expand default→%s for container %s: "
                    "existing bucket is %s, expected dict",
                    tname, cname, type(existing).__name__,
                )
                continue
            for pname, pval in params.items():
                if pname not in existing:
                    existing[pname] = pval
    merged["time_domains"] = td_dict


def _write_per_file_excels(
    per_file_dicts: list[dict],
    input_files: list,
    tmp_dir: Path,
    baseline_arxml: str | Path | None,
) -> list[Path]:
    """CanTSyn mirror of StbM's :func:`_write_per_file_excels`. Writes
    one Excel per input file into *tmp_dir* for offline comparison
    while the user answers conflict bubbles."""
    baseline_dict = None
    baseline_path = _resolve_baseline_arxml(baseline_arxml)
    if baseline_path is not None:
        try:
            from .cantsyn_arxml_writer import read_existing_params
            baseline_dict = read_existing_params(baseline_path)
        except Exception:
            baseline_dict = None

    paths: list[Path] = []
    for i, (d, src) in enumerate(zip(per_file_dicts, input_files), 1):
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


def _write_per_file_jsons(
    per_file_dicts: list[dict],
    input_files: list,
    output_path: Path,
    timestamp: str,
) -> list[Path]:
    """Persist one JSON per requirement document into the project Output
    dir (NOTES.md #28 part 3, 2026-05-11 v5).

    Filename convention: ``<prefix>_CanTSyn_<ts>_req<i>_<stem>.json`` —
    visually paired with the final merged Excel
    ``<prefix>_CanTSyn_<ts>.xlsx`` via the shared timestamp.

    Each JSON contains the **raw LLM extraction result** for one
    requirement document — exactly what ``_extract_pipeline`` returned,
    no merge / no filter / no Excel-style row flattening. This is the
    ground truth audit trail: when a user asks "did the LLM read my
    Word file at all?", they open ``req2_<word>.json`` and immediately
    see global / time_domains / requirements buckets the LLM produced.

    Unlike per-file tmp Excels (which live under ``%TEMP%/timesync_<sid>/``
    and get cleaned at pipeline end), these JSONs **persist** in the
    project Output dir so the user has a stable per-document record
    to reference long after the extract finishes. ``page_range`` (if
    embedded in the input path) is preserved in the JSON header so the
    audit can pin down "what slice of the file the LLM saw".
    """
    from pathlib import Path as _Path
    import sys as _sys
    _sys.path.insert(0, str(_Path(__file__).resolve().parents[2]))
    from _project_prefix import resolve_project_prefix  # type: ignore

    prefix = resolve_project_prefix(output_path)

    paths: list[Path] = []
    for i, (d, src) in enumerate(zip(per_file_dicts, input_files), 1):
        raw_input = str(src)
        # Split the optional ``[pages]`` suffix so we can store both the
        # bare path and the requested page range as audit metadata.
        if "[" in raw_input and raw_input.endswith("]"):
            src_path, _, page_range = raw_input.rpartition("[")
            page_range = page_range.rstrip("]")
        else:
            src_path = raw_input
            page_range = None
        stem = _Path(src_path).stem or f"file{i}"
        # Sanitise the stem so it's a safe filename component — strip
        # path separators and trim length to keep the final name readable.
        safe_stem = stem.replace("/", "_").replace("\\", "_").strip()[:80] or f"file{i}"

        out_path = output_path / f"{prefix}_CanTSyn_{timestamp}_req{i}_{safe_stem}.json"
        try:
            payload = {
                "module": "cantsyn",
                "source_file": src_path,
                "page_range": page_range,
                "extracted_at": timestamp,
                "extraction": d,
            }
            out_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
            paths.append(out_path)
            logger.info("Wrote per-file extraction JSON: %s", out_path)
        except Exception as exc:
            logger.warning(
                "Failed to write per-file JSON %s: %s", out_path, exc,
            )
    return paths


# ── internal helpers (extracted from the legacy single-file flow) ─────────
def _resolve_output_dir(output_dir: str | Path | None) -> Path:
    """Pick a writable output directory.  See StbM extractor for the
    full rationale (project Output preferred, skill /output/ fallback)."""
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


def _fuzzy_match_param_name(
    name: str, candidates: set[str], threshold: float = 0.85,
) -> tuple[Optional[str], float]:
    """Map a possibly-fragmented parameter name to a canonical one in
    *candidates* using difflib (NOTES.md #28 part 4).

    Strategy:
      1. **Exact match** (case-insensitive) → ``(canonical, 1.0)``
      2. **Fuzzy match** (difflib) — best similarity ≥ *threshold* AND
         no other candidate within 0.05 of it → ``(canonical, sim)``
      3. **Ambiguous / no match** → ``(None, 0.0)``

    Step 3's "bail out on ambiguity" is critical: cantsyn parameter
    names share long shared prefixes (every name starts with
    ``CanTSynGlobalTime``…), so a sloppy fuzzy match can easily flip
    ``TxPeriod`` to ``RxPeriod`` or ``MasterCrcSecured`` to
    ``RxCrcValidated``. Refusing to guess in tight calls keeps the
    feature trustworthy enough that we don't have to gate it behind
    a per-document opt-in.
    """
    import difflib
    if not name or not candidates:
        return None, 0.0
    name_clean = name.strip()
    if not name_clean:
        return None, 0.0

    name_lower = name_clean.lower()
    for c in candidates:
        if c.lower() == name_lower:
            return c, 1.0

    matches = difflib.get_close_matches(name_clean, list(candidates), n=3, cutoff=threshold)
    if not matches:
        return None, 0.0

    best = matches[0]
    best_sim = difflib.SequenceMatcher(None, name_clean, best).ratio()

    if len(matches) >= 2:
        second_sim = difflib.SequenceMatcher(None, name_clean, matches[1]).ratio()
        if (best_sim - second_sim) < 0.05:
            return None, 0.0

    return best, best_sim


def _normalise_for_extraction(doc_text: str) -> tuple[str, list[str]]:
    """Pre-process *doc_text* so both the LLM and the regex fallback can
    recognise parameters embedded in Markdown tables (NOTES.md #28 part 4).

    Why this matters
    ----------------
    Word `.docx` and PDF tables come out of python-docx / pdfplumber as
    Markdown rows: ``| param | unit | description | value |``. Our
    requirement docs typically put the parameter value in the **last**
    cell, but:

    * The LLM is much better at "ParamName is set to Value" sentences
      than at "value is the 4th column of a table" reasoning.
    * Word's auto-wrap inside cells produces fragmented names like
      ``"CanTSynGlobalTimeFollowUp Timeout"`` (space) or
      ``"StbMTimeLeapFutureThreshol d"`` (newline). Both the LLM and
      ``extract_params_regex_fallback``'s sentence pattern miss these.
    * Documents from different OEMs may have idiosyncratic typos
      (e.g. ``Domainld`` for ``DomainId``); a hardcoded typo table is
      not maintainable.

    Strategy
    --------
    1. Detect Markdown table rows (``^\\s*\\|.+\\|\\s*$``).
    2. Split into cells; pull out cell-0 (likely param name) and
       last-non-empty cell (likely value).
    3. Strip header rows / separator rows / overlong descriptions
       so we don't pollute the appended block with garbage.
    4. Collapse whitespace inside the param-name candidate so
       fragmented names recombine.
    5. Run :func:`_fuzzy_match_param_name` against the schema's
       ``ALL_PARAM_NAMES``; only accept matches that pass the
       similarity + ambiguity guards.
    6. **Append** ``<canonical> = <value>`` lines after the original
       text under a clear separator. We append (not replace) so the
       LLM still sees the table for context but ALSO sees explicit
       sentence-form assignments it can latch onto.

    Returns ``(normalised_text, fuzzy_warnings)`` where
    *fuzzy_warnings* is a list of "X → Y (similarity 0.92)" strings
    callers should surface in ``_validation_warnings`` so the user can
    audit each non-exact rewrite.
    """
    from .cantsyn_schema import ALL_PARAM_NAMES

    table_row_re = re.compile(r"^\s*\|(.+)\|\s*$")

    appended_lines: list[str] = []
    warnings: list[str] = []
    seen_pairs: set[tuple[str, str]] = set()

    # Header-cell tokens that should never be treated as a value (case-
    # insensitive). Add new header words here as we encounter them in
    # field documents from other OEMs.
    HEADER_TOKENS = {
        "value", "values", "参数值", "参数", "值",
        "gwm 参数", "gwm参数", "default", "default value",
        "description", "desc", "描述", "单位", "unit",
    }

    candidates_set = set(ALL_PARAM_NAMES)

    for line in doc_text.splitlines():
        m = table_row_re.match(line)
        if not m:
            continue
        cells = [c.strip() for c in m.group(1).split("|")]
        # Skip Markdown header separator rows like "| --- | --- |"
        if all((not c) or c.replace("-", "").replace(":", "") == "" for c in cells):
            continue
        non_empty = [c for c in cells if c]
        if len(non_empty) < 2:
            continue

        raw_name = non_empty[0]
        raw_value = non_empty[-1]

        if raw_value == raw_name:
            continue
        if raw_value.lower() in HEADER_TOKENS:
            continue
        if raw_name.lower() in HEADER_TOKENS:
            continue
        # Values are typically short numbers/enums/booleans; anything
        # over 80 chars is almost certainly a description that
        # accidentally landed in the last column (some docs have
        # description as the last column instead of value).
        if len(raw_value) > 80:
            continue

        candidate = re.sub(r"\s+", "", raw_name)
        if not candidate:
            continue

        canonical, sim = _fuzzy_match_param_name(candidate, candidates_set)
        if canonical is None:
            continue

        if (canonical, raw_value) in seen_pairs:
            continue
        seen_pairs.add((canonical, raw_value))

        appended_lines.append(f"{canonical} = {raw_value}")
        if sim < 1.0:
            warnings.append(
                f"Fuzzy-matched table parameter '{raw_name}' → "
                f"'{canonical}' (similarity {sim:.2f}) with value "
                f"'{raw_value}' — please verify."
            )

    if not appended_lines:
        return doc_text, warnings

    # Clear separator so the LLM understands these are auto-extracted
    # supplements, not part of the original document.
    appended_block = (
        "\n\n--- Auto-extracted parameter assignments "
        "(NOTES.md #28 part 4 table normalisation) ---\n"
        + "\n".join(appended_lines) + "\n"
    )
    return doc_text + appended_block, warnings


def _extract_pipeline(input_file: str | Path,
                      config_profile: Optional[str] = None) -> dict[str, Any]:
    """Per-file extraction pipeline (no Excel write).  Same shape as
    the StbM extractor's helper but uses CanTSyn schema/prompt/
    fallback and the ``time_domains`` key in the returned dict."""
    from TimeSync.doc_parser import parse_document
    from .cantsyn_prompt_template import build_chunk_prompts

    input_path = Path(input_file)
    logger.info("Parsing document: %s", input_path)
    doc_text = parse_document(input_path)
    logger.info("Document text length: %d characters", len(doc_text))

    # NOTES.md #28 part 4: normalise Markdown tables so Word /PDF tabular
    # parameter sheets become digestible to both the LLM and the
    # regex fallback. Append-only — original text is preserved.
    doc_text, table_warnings = _normalise_for_extraction(doc_text)
    if table_warnings:
        logger.info(
            "Table normalisation appended %d sentence-form line(s) "
            "with %d fuzzy-match warning(s)",
            len(table_warnings),
            sum(1 for w in table_warnings if "Fuzzy-matched" in w),
        )

    prompts = build_chunk_prompts(doc_text)
    logger.info("Split into %d chunk(s) for LLM", len(prompts))

    from concurrent.futures import ThreadPoolExecutor, as_completed
    import time as _time

    # NOTES.md #32 (2026-05-14): elapsed-time tracking per chunk so a
    # hung LLM call is visible in stderr instead of looking like a
    # script-wide hang. Pre-fix: a 5-min hang showed only "Processing
    # chunk 3/6 ..." and the user / LLM had no clue what was wrong.
    # Now stderr says "Chunk 3/6 done after 47.2s" or
    # "Chunk 3/6 FAILED after 60.1s: ReadTimeout(...)" — the latter
    # immediately points at the LLM_REQUEST_TIMEOUT cap.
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
        for c in merged.get("time_domains", {}).values()
        if isinstance(c, dict)
    )
    if not has_params:
        logger.info("LLM found no params, falling back to regex extraction")
        regex_result = extract_params_regex_fallback(doc_text)
        merged = _merge_results([merged, regex_result])

    validation_errors = _validate_extracted(merged)
    # Surface fuzzy-table-match warnings (NOTES.md #28 part 4) alongside
    # schema validation errors. Both belong to ``_validation_warnings``
    # so the produced Excel's "Validation" sheet shows them in one place.
    combined_warnings = list(table_warnings or []) + list(validation_errors or [])
    if combined_warnings:
        merged["_validation_warnings"] = combined_warnings
        for w in combined_warnings:
            logger.warning("Validation: %s", w)

    return merged


def _persist_excel(merged: dict[str, Any], output_path: Path,
                   baseline_arxml: str | Path | None = None,
                   target_domains: list[str] | None = None,
                   timestamp: str | None = None) -> Path:
    """Write merged dict to ``<OEM>_<Model>_CanTSyn_<ts>.xlsx``.  Same
    structure as StbM's helper; only the module label and baseline
    ARXML lookup differ.

    *target_domains* (NOTES.md #28): when non-empty, the LLM
    extractor's ``time_domains["default"]`` bucket is expanded into
    one bucket per listed domain *before* the Excel is written. Apply-
    side broadcast is then unnecessary for these rows, but stays
    available as a back-compat path for callers that pass
    ``target_domains=None``.

    *timestamp*: optional pre-computed ``YYYYmmdd_HHMMSS`` string. When
    provided, the final Excel filename uses it instead of generating
    one fresh — this lets callers (NOTES.md #28 part 3) pair the
    final Excel with per-file extraction JSONs written earlier in the
    pipeline (same ``<ts>`` prefix → user can group by name).
    """
    # NOTES.md #28 part 6 (2026-05-12): consult the baseline ARXML to
    # build a {domain_name: role} map BEFORE expanding default — so
    # Master params don't leak into Slave domains and vice versa
    # (AUTOSAR forbids both roles on the same domain). When no
    # baseline is available, ``domain_roles`` is empty and the
    # expander falls back to the legacy permissive expand-everything
    # behaviour for back-compat.
    _normalize_extracted_time_domains(merged, baseline_arxml)

    domain_roles: dict[str, str | None] = {}
    if target_domains and baseline_arxml:
        try:
            from .cantsyn_arxml_writer import list_time_domains
            baseline_path = _resolve_baseline_arxml(baseline_arxml)
            if baseline_path is not None:
                for entry in list_time_domains(baseline_path):
                    name = entry.get("name")
                    if name:
                        domain_roles[name] = entry.get("role")
                logger.info(
                    "Role-aware default expansion: %d baseline domain "
                    "role(s) loaded for filtering — %s",
                    len(domain_roles),
                    {k: v for k, v in domain_roles.items() if k in (target_domains or [])},
                )
        except Exception as exc:
            logger.warning(
                "Could not load baseline domain roles (%s) — falling "
                "back to permissive expand. The Excel may show both "
                "Master and Slave rows under the same domain; user "
                "would need to delete the wrong-role rows by hand.",
                exc,
            )

    _expand_default_into_targets(merged, target_domains, domain_roles=domain_roles)

    from datetime import datetime
    if timestamp is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    from pathlib import Path as _Path  # noqa: E402  (local import to keep top clean)
    import sys as _sys
    _sys.path.insert(0, str(_Path(__file__).resolve().parents[2]))
    from _project_prefix import resolve_project_prefix  # type: ignore
    prefix = resolve_project_prefix(output_path)
    excel_path = output_path / f"{prefix}_CanTSyn_{timestamp}.xlsx"

    baseline_dict: dict | None = None
    baseline_path = _resolve_baseline_arxml(baseline_arxml)
    if baseline_path is not None:
        try:
            from .cantsyn_arxml_writer import read_existing_params
            baseline_dict = read_existing_params(baseline_path)
            logger.info("Diff baseline loaded from: %s", baseline_path)
        except Exception as exc:
            logger.warning("Failed to read baseline ARXML %s: %s — saving Excel without diff", baseline_path, exc)
            baseline_dict = None

    _save_excel(merged, excel_path, baseline=baseline_dict)
    logger.info("Saved Excel: %s", excel_path)
    return excel_path


def _resolve_baseline_arxml(explicit: str | Path | None) -> Path | None:
    """Resolve the baseline ARXML path for diff highlighting (CanTSyn)."""
    if explicit is False:
        return None
    if explicit:
        p = Path(explicit).expanduser().resolve()
        return p if p.is_file() else None

    try:
        from pathlib import Path as _Path
        import sys as _sys
        _sys.path.insert(0, str(_Path(__file__).resolve().parents[2]))
        from _project_paths import project_input_dir  # type: ignore
    except Exception:
        return None

    in_dir = project_input_dir()
    if in_dir is None:
        return None
    candidate = in_dir / "CanTSyn_EcucValues.arxml"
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
    """Extract JSON object from LLM response text."""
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


def _param_to_canonical_container() -> dict[str, str]:
    """Return parameter name -> AUTOSAR container name from CanTSyn schema."""
    from .cantsyn_schema import CANTSYN_MODULE

    mapping: dict[str, str] = {}

    def visit(container) -> None:
        for pdef in getattr(container, "parameters", []) or []:
            mapping[pdef.name] = container.name
        for child in getattr(container, "sub_containers", []) or []:
            visit(child)

    visit(CANTSYN_MODULE)
    return mapping


def _normalize_global_param_containers(data: dict) -> dict:
    """Move schema-known per-domain params out of the global bucket.

    LLMs occasionally emit valid CanTSynGlobalTimeDomain parameters under
    ``global``. Excel generation trusts the bucket, so correct it here before
    conflict detection / domain picking / workbook writing see the data.
    """
    global_bucket = data.get("global")
    if not isinstance(global_bucket, dict) or not global_bucket:
        return data

    param_to_container = _param_to_canonical_container()
    time_domains = data.setdefault("time_domains", {})
    if not isinstance(time_domains, dict):
        time_domains = {}
        data["time_domains"] = time_domains
    default_domain = time_domains.setdefault("default", {})
    if not isinstance(default_domain, dict):
        default_domain = {}
        time_domains["default"] = default_domain

    moved: list[str] = []
    empty_containers: list[str] = []

    for container, params in list(global_bucket.items()):
        if not isinstance(params, dict):
            continue
        for pname, value in list(params.items()):
            canonical = param_to_container.get(pname)
            if not canonical or canonical == container:
                continue

            if canonical == "CanTSynGeneral":
                target = global_bucket.setdefault("CanTSynGeneral", {})
            else:
                target = default_domain.setdefault(canonical, {})
            if isinstance(target, dict) and pname not in target:
                target[pname] = value
            params.pop(pname, None)
            moved.append(f"{pname}: {container} -> {canonical}")

        if not params:
            empty_containers.append(container)

    for container in empty_containers:
        global_bucket.pop(container, None)

    if moved:
        logger.info(
            "Normalized misplaced CanTSyn global params into schema containers: %s",
            "; ".join(moved),
        )
    if not default_domain:
        time_domains.pop("default", None)
    return data


def _is_concrete_stbm_timebase_ref(value: object) -> bool:
    """True when *value* looks like an ECUC StbM time-base reference.

    Requirement docs sometimes contain prose like "configure to the
    interactive Synchronized Time Base". That is not a writable ARXML
    reference; keep only a concrete path or a StbMSynchronizedTimeBase
    short-name.
    """
    text = str(value or "").strip()
    if not text:
        return False
    if text.startswith("/") and "StbMSynchronizedTimeBase" in text:
        return True
    return bool(re.fullmatch(r"StbMSynchronizedTimeBase[0-9A-Za-z_]*", text))


def _drop_invalid_cantsyn_references(data: dict) -> dict:
    """Remove natural-language CanTSyn references that cannot be applied."""
    removed: list[str] = []
    for domain_name, containers in list((data.get("time_domains") or {}).items()):
        if not isinstance(containers, dict):
            continue
        params = containers.get("CanTSynGlobalTimeDomain")
        if not isinstance(params, dict):
            continue
        value = params.get("CanTSynSynchronizedTimeBaseRef")
        if value is None or _is_concrete_stbm_timebase_ref(value):
            continue
        params.pop("CanTSynSynchronizedTimeBaseRef", None)
        removed.append(f"{domain_name}: {value}")

    if removed:
        data["requirements"] = [
            req for req in (data.get("requirements") or [])
            if not (
                isinstance(req, dict)
                and req.get("parameter") == "CanTSynSynchronizedTimeBaseRef"
            )
        ]
        warning = (
            "Dropped non-concrete CanTSynSynchronizedTimeBaseRef value(s): "
            + "; ".join(removed)
            + ". This reference must be an ARXML path or StbMSynchronizedTimeBase* short-name."
        )
        warnings = data.setdefault("_validation_warnings", [])
        if isinstance(warnings, list) and warning not in warnings:
            warnings.append(warning)
        logger.warning(warning)
    return data


def _merge_results(results: list[dict]) -> dict:
    """Merge parameter extractions from multiple chunks."""
    merged: dict[str, Any] = {
        "global": {},
        "time_domains": {},
        "requirements": [],
    }

    for r in results:
        g = r.get("global", {})
        for container, params in g.items():
            if container not in merged["global"]:
                merged["global"][container] = {}
            if isinstance(params, dict):
                merged["global"][container].update(params)

        td = r.get("time_domains", {})
        for domain_name, containers in td.items():
            if domain_name not in merged["time_domains"]:
                merged["time_domains"][domain_name] = {}
            if isinstance(containers, dict):
                for cname, params in containers.items():
                    if cname not in merged["time_domains"][domain_name]:
                        merged["time_domains"][domain_name][cname] = {}
                    if isinstance(params, dict):
                        merged["time_domains"][domain_name][cname].update(params)

        reqs = r.get("requirements", [])
        if isinstance(reqs, list):
            merged["requirements"].extend(reqs)

    merged = _normalize_global_param_containers(merged)
    return _drop_invalid_cantsyn_references(merged)


def _validate_extracted(data: dict) -> list[str]:
    """Validate all extracted parameter values against schema."""
    from .cantsyn_schema import validate_value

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

    for domain_containers in data.get("time_domains", {}).values():
        if isinstance(domain_containers, dict):
            for container_params in domain_containers.values():
                _check(container_params)

    return errors


def _save_json(data: dict, path: Path) -> None:
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def _values_equal(pdf_val: str, arxml_val: str) -> bool:
    """Loose comparison: case-insensitive + numeric-aware (TRUE/true, 3/3.0)."""
    a = (pdf_val or "").strip()
    b = (arxml_val or "").strip()
    if a.lower() == b.lower():
        return True
    try:
        return float(a) == float(b)
    except (ValueError, TypeError):
        return False


# ---------------------------------------------------------------------------
# Hierarchical Excel layout helpers (per-user request 2026-05-08).
#
# CanTSyn ECUC tree (AUTOSAR R20-11):
#
#   CanTSyn
#   ├── CanTSynGeneral                                  (singleton)
#   └── CanTSynGlobalTimeDomain (1..*)                  (one per CAN TimeDomain)
#       ├── CanTSynGlobalTimeMaster (0..1)
#       │   └── CanTSynGlobalTimeMasterPdu
#       ├── CanTSynGlobalTimeSlave (0..1)
#       │   └── CanTSynGlobalTimeSlavePdu
#       ├── CanTSynGlobalTimeFupDataIDList (0..1)
#       │   └── ...FupDataIDListElement (16)
#       ├── CanTSynGlobalTimeSyncDataIDList
#       │   └── ...SyncDataIDListElement
#       ├── CanTSynGlobalTimeOfsDataIDList
#       │   └── ...OfsDataIDListElement
#       └── CanTSynGlobalTimeOfnsDataIDList
#           └── ...OfnsDataIDListElement
#
# In real ARXMLs every sub-container's SHORT-NAME is suffixed with the
# domain name (e.g. ``CanTSynGlobalTimeMaster_RRR``), so prefix-match on
# the canonical name to find the hierarchy index.
# ---------------------------------------------------------------------------
_CONTAINER_HIERARCHY: list[str] = [
    "CanTSynGlobalTimeDomain",
    "CanTSynGlobalTimeMaster",
    "CanTSynGlobalTimeMasterPdu",
    "CanTSynGlobalTimeSlave",
    "CanTSynGlobalTimeSlavePdu",
    "CanTSynGlobalTimeFupDataIDList",
    "CanTSynGlobalTimeFupDataIDListElement",
    "CanTSynGlobalTimeSyncDataIDList",
    "CanTSynGlobalTimeSyncDataIDListElement",
    "CanTSynGlobalTimeOfsDataIDList",
    "CanTSynGlobalTimeOfsDataIDListElement",
    "CanTSynGlobalTimeOfnsDataIDList",
    "CanTSynGlobalTimeOfnsDataIDListElement",
]

# True parent → child relationship inside a CanTSynGlobalTimeDomain
# (mirrors the AEEE Pro tree view: MasterPdu nests under Master,
# DataIDListElement nests under its enclosing DataIDList, etc.).
# Anything NOT listed here is a top-level sub-container under
# CanTSynGlobalTimeDomain (Master, Slave, the 4 DataIDList shells).
_PARENT_OF: dict[str, str] = {
    "CanTSynGlobalTimeMasterPdu":             "CanTSynGlobalTimeMaster",
    "CanTSynGlobalTimeSlavePdu":              "CanTSynGlobalTimeSlave",
    "CanTSynGlobalTimeFupDataIDListElement":  "CanTSynGlobalTimeFupDataIDList",
    "CanTSynGlobalTimeSyncDataIDListElement": "CanTSynGlobalTimeSyncDataIDList",
    "CanTSynGlobalTimeOfsDataIDListElement":  "CanTSynGlobalTimeOfsDataIDList",
    "CanTSynGlobalTimeOfnsDataIDListElement": "CanTSynGlobalTimeOfnsDataIDList",
}


def _container_order(container_name: str) -> tuple[int, str]:
    """Sort key for AUTOSAR-hierarchy ordering of (sub-)container names."""
    for idx, prefix in enumerate(_CONTAINER_HIERARCHY):
        if container_name == prefix or container_name.startswith(f"{prefix}_"):
            return (idx, container_name)
    return (999, container_name)


def _canonical_container(container_name: str) -> str:
    """Strip the ``_<domain>`` suffix to recover the AUTOSAR canonical name."""
    for prefix in _CONTAINER_HIERARCHY:
        if container_name == prefix or container_name.startswith(f"{prefix}_"):
            return prefix
    return container_name


def _container_parent_canonical(container_name: str) -> str | None:
    """Return canonical parent container name, or ``None`` if top-level
    inside a domain (Master / Slave / *DataIDList) or above (Domain itself)."""
    canon = _canonical_container(container_name)
    return _PARENT_OF.get(canon)


_INVALID_SHEET_CHARS = re.compile(r"[\[\]\:\*\?\/\\]")


def _sanitize_sheet_name(name: str, used: set[str]) -> str:
    """Excel sheet names cap at 31 chars, can't contain ``[]:*?/\``,
    and must be unique within the workbook.  Truncate + suffix on collision.
    """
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
    """Return the schema description for a CanTSyn parameter, or ''."""
    try:
        from .cantsyn_schema import ALL_PARAMS  # type: ignore
    except Exception:
        return ""
    pdef = ALL_PARAMS.get(param_name)
    return getattr(pdef, "description", "") or ""


def _save_excel(data: dict, path: Path, baseline: dict | None = None) -> None:
    """Save extraction result as Excel with structured sheets.

    See StbM ``_save_excel`` for the diff-highlight contract.  CanTSyn
    differs only in the per-domain key (``time_domains`` / ``TimeDomain``).
    """
    try:
        import pandas as pd
    except ImportError:
        logger.warning("pandas not available, skipping Excel output")
        return

    has_baseline = baseline is not None and (
        baseline.get("global") or baseline.get("time_domains")
    )
    base_global = (baseline or {}).get("global", {}) if baseline else {}
    base_td = (baseline or {}).get("time_domains", {}) if baseline else {}

    def _baseline_lookup(td: str, container: str, param: str) -> tuple[str | None, str]:
        """Return (existing_value_or_None, diff_label).

        See StbM ``_baseline_lookup`` for the time-base / time-domain
        tolerant match rationale.  CanTSyn's baseline keys come from
        ARXML (e.g. ``CanTSynGlobalTimeDomain_0``) but the extractor
        often emits generic placeholder names like ``default``.
        """
        if not has_baseline:
            return None, ""
        if td == "(global)" or not td:
            existing = base_global.get(container, {}).get(param)
            return existing, ("NEW" if existing is None else "")

        existing = base_td.get(td, {}).get(container, {}).get(param)
        if existing is not None:
            return existing, ""

        for td_conts in base_td.values():
            cand = td_conts.get(container, {}).get(param)
            if cand is not None:
                return cand, ""
        return None, "NEW"

    # See StbM extractor for the two-pass merge rationale: Pass 1 emits
    # PDF-extracted rows + tracks which baseline coordinates they
    # consumed; Pass 2 emits baseline rows the PDF didn't touch.
    rows: list[dict] = []
    consumed: set[tuple[str, str, str]] = set()

    def _consume_coord(td: str, container: str, pname: str, existing: Optional[str]) -> None:
        """Mark a baseline coordinate as consumed only on EXACT TimeDomain
        match — so generic placeholder rows (LLM emits ``td='default'``)
        don't accidentally swallow real domains' baseline rows during
        pass-2 backfill.  See StbM extractor's ``_consume_coord`` for
        the full bug rationale (2026-05-08)."""
        if existing is None:
            return
        if td == "(global)" or not td:
            if base_global.get(container, {}).get(pname) is not None:
                consumed.add(("(global)", container, pname))
            return
        if base_td.get(td, {}).get(container, {}).get(pname) is not None:
            consumed.add((td, container, pname))

    def _push_extract(td: str, container: str, pname: str, val: object) -> None:
        existing, diff_label = _baseline_lookup(td, container, pname)
        row: dict = {
            "TimeDomain": td,
                    "Container": container,
                    "Parameter": pname,
                    "Value": str(val),
                    "Source": "LLM extraction",
        }
        if has_baseline:
            row["ARXML 现有值"] = "" if existing is None else existing
            if diff_label == "NEW":
                row["Diff"] = "NEW"
                row["Apply"] = "Y"
            elif _values_equal(str(val), existing or ""):
                row["Diff"] = ""
                row["Apply"] = "N"
            else:
                row["Diff"] = "CHANGED"
                row["Apply"] = "Y"
        else:
            row["Apply"] = "Y"
        rows.append(row)
        _consume_coord(td, container, pname, existing)

    def _push_baseline(td: str, container: str, pname: str, existing: str) -> None:
        rows.append({
            "TimeDomain": td,
            "Container": container,
            "Parameter": pname,
            "Value": "",
            "Source": "ARXML existing",
            "ARXML 现有值": existing,
            "Diff": "",
            "Apply": "N",
        })

    for container, params in data.get("global", {}).items():
        if isinstance(params, dict):
            for pname, val in params.items():
                _push_extract("(global)", container, pname, val)

    for domain_name, containers in data.get("time_domains", {}).items():
        if isinstance(containers, dict):
            for cname, params in containers.items():
                if isinstance(params, dict):
                    for pname, val in params.items():
                        _push_extract(domain_name, cname, pname, val)

    if has_baseline:
        for container, params in base_global.items():
            for pname, val in params.items():
                if ("(global)", container, pname) in consumed:
                    continue
                _push_baseline("(global)", container, pname, val)
        for td_name, containers in base_td.items():
            for cname, params in containers.items():
                for pname, val in params.items():
                    if (td_name, cname, pname) in consumed:
                        continue
                    _push_baseline(td_name, cname, pname, val)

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
            # ---- shared cell formats reused across hierarchy sheets ----
            fmts = _build_excel_formats(wb)

            # ---- 0. Overview sheet (general layout reference) ----
            _write_overview_sheet(writer, fmts, rows, has_baseline)

            # ---- 1. General sheet (CanTSynGeneral container) ----
            _write_general_sheet(writer, fmts, rows, has_baseline)

            # ---- 2..N. One sheet per TimeDomain (hierarchical) ----
            _write_domain_sheets(writer, fmts, rows, has_baseline)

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

            # ---- N+2. Requirements sheet ----
            if req_rows:
                df_req = pd.DataFrame(req_rows)
                df_req.to_excel(writer, sheet_name="Requirements", index=False)

                ws_req = writer.sheets["Requirements"]
                for i, col in enumerate(df_req.columns):
                    max_len = max(df_req[col].astype(str).str.len().max(), len(col)) + 2
                    ws_req.set_column(i, i, min(max_len, 80))

            # ---- N+3. Validation sheet ----
            warnings = data.get("_validation_warnings", [])
            if warnings:
                df_warn = pd.DataFrame({"Warning": warnings})
                df_warn.to_excel(writer, sheet_name="Validation", index=False)

    except Exception as e:
        logger.error("Failed to write Excel: %s", e)


# ---------------------------------------------------------------------------
# Excel hierarchy sheet writers
# ---------------------------------------------------------------------------
def _build_excel_formats(wb) -> dict:
    """Build the named cell formats reused across all hierarchy sheets.

    Three depth-coded ``container_hdr_l{1,2,3}`` formats let the
    nested AUTOSAR layout visually distinguish:

    * level 1 — direct sub-containers of CanTSynGlobalTimeDomain
                (Master, Slave, the 4 DataIDList shells)  → darker.
    * level 2 — child of those (MasterPdu / SlavePdu /
                FupDataIDListElement / ...)               → mid tone.
    * level 3 — reserved for any future deeper nesting    → lightest.
    """
    return {
        "extracted":        wb.add_format({"bg_color": "#FFF7CC"}),
        "diff":             wb.add_format({"bg_color": "#FFF200", "bold": True, "font_color": "#C00000"}),
        "header":           wb.add_format({
            "bold": True, "bg_color": "#1F4E78", "font_color": "#FFFFFF",
            "border": 1, "align": "center", "valign": "vcenter",
        }),
        # Generic container header (used by 1_General sheet only, where
        # there's no real nesting — kept for backwards compatibility).
        "container_hdr":    wb.add_format({
            "bold": True, "bg_color": "#D9D9D9", "font_color": "#000000",
            "border": 1, "align": "left", "valign": "vcenter", "italic": True,
        }),
        # Depth-coded container headers for the per-domain tree view.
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
    """Pick the right ``container_hdr_l*`` format for a nesting depth."""
    return fmts.get(f"container_hdr_l{min(max(depth, 1), 3)}",
                    fmts["container_hdr"])


_INDENT_BY_DEPTH = ("", "  ", "    ", "      ", "        ")


def _depth_indent(depth: int) -> str:
    """Spaces prepended to the Container column to convey nesting depth."""
    return _INDENT_BY_DEPTH[min(max(depth, 0), len(_INDENT_BY_DEPTH) - 1)]


def _value_cell_format(fmts: dict, src: str, diff: str):
    """Return the cell format that should colour a Value cell for a given row."""
    if src == "LLM extraction":
        return fmts["diff"] if diff in ("CHANGED", "NEW") else fmts["extracted"]
    return None


def _domain_rows(rows: list[dict]) -> dict[str, list[dict]]:
    """Group rows by TimeDomain (excluding the global ones)."""
    out: dict[str, list[dict]] = {}
    for r in rows:
        td = r.get("TimeDomain", "")
        if td in ("(global)", "", "None"):
            continue
        out.setdefault(td, []).append(r)
    return out


def _global_rows(rows: list[dict]) -> list[dict]:
    """Subset of rows whose TimeDomain is global / empty."""
    return [r for r in rows if r.get("TimeDomain", "") in ("(global)", "", "None")]


def _hierarchy_columns(has_baseline: bool) -> list[str]:
    """Column list for the per-domain / general sheets (hierarchy view)."""
    cols = ["Container", "Parameter", "Value"]
    if has_baseline:
        cols += ["ARXML 现有值", "Diff"]
    cols += ["Apply", "Description"]
    return cols


def _write_overview_sheet(writer, fmts, rows: list[dict], has_baseline: bool) -> None:
    """First-page navigation aid: counts + per-domain summary."""
    wb = writer.book
    ws = wb.add_worksheet("Overview")
    writer.sheets["Overview"] = ws

    ws.set_column("A:A", 28)
    ws.set_column("B:B", 32)
    ws.set_column("C:C", 60)

    ws.merge_range(0, 0, 0, 2, "CanTSyn 参数概览", fmts["section_hdr"])
    ws.set_row(0, 22)

    glob = _global_rows(rows)
    by_dom = _domain_rows(rows)

    info_rows = [
        ("Sheet 布局", "Overview / 1_General / 每个 TimeDomain 一个 sheet / Parameters (apply 用) / Requirements / Validation"),
        ("CanTSynGeneral 参数行数", str(len(glob))),
        ("发现的 TimeDomain 数", str(len(by_dom))),
        ("baseline ARXML", "✓ 已对比" if has_baseline else "(无)"),
    ]
    r = 2
    for label, val in info_rows:
        ws.write(r, 0, label, fmts["container_hdr"])
        ws.merge_range(r, 1, r, 2, val)
        r += 1

    r += 1
    ws.merge_range(r, 0, r, 2, "TimeDomain 列表", fmts["section_hdr"])
    ws.set_row(r, 22)
    r += 1
    ws.write_row(r, 0, ["TimeDomain", "包含子容器", "参数行数"], fmts["header"])
    r += 1

    if not by_dom:
        ws.merge_range(r, 0, r, 2, "（未发现任何 TimeDomain）", fmts["muted"])
        return

    for td_name in sorted(by_dom.keys()):
        td_rows = by_dom[td_name]
        containers = sorted({rr.get("Container", "") for rr in td_rows if rr.get("Container")},
                            key=_container_order)
        ws.write(r, 0, td_name)
        ws.write(r, 1, ", ".join(containers))
        ws.write(r, 2, str(len(td_rows)))
        r += 1


def _write_general_sheet(writer, fmts, rows: list[dict], has_baseline: bool) -> None:
    """``1_General`` sheet — CanTSynGeneral container, AEEE-style header."""
    glob = _global_rows(rows)
    if not glob:
        return

    cols = _hierarchy_columns(has_baseline)
    wb = writer.book
    ws = wb.add_worksheet("1_General")
    writer.sheets["1_General"] = ws

    ws.outline_settings(visible=True, symbols_below=False,
                        symbols_right=True, auto_style=False)

    ws.merge_range(0, 0, 0, len(cols) - 1,
                   "CanTSynGeneral", fmts["section_hdr"])
    ws.set_row(0, 22)

    ws.write_row(1, 0, cols, fmts["header"])

    grouped: dict[str, list[dict]] = {}
    for r in glob:
        grouped.setdefault(r.get("Container", "CanTSynGeneral"), []).append(r)

    row_idx = 2
    for container in sorted(grouped.keys(), key=_container_order):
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


def _build_domain_tree(td_rows: list[dict]) -> dict:
    """Convert flat per-domain rows into a nested AUTOSAR-shaped tree.

    Tree shape::

        {
          "domain_params": [row, ...],             # the GlobalTimeDomain
                                                   # container's own params
          "children": OrderedDict({                # direct sub-containers
            "<short_name>": {                      # of CanTSynGlobalTimeDomain
              "label":    "<short_name>",
              "params":   [row, ...],
              "children": OrderedDict({            # nested sub-sub-containers
                "<sub_short>": {                   # (e.g. MasterPdu_RRR
                  "label":    "<sub_short>",      #  under Master)
                  "params":   [row, ...],
                  "children": OrderedDict(),
                },
                ...
              }),
            },
            ...
          }),
        }

    Sub-containers are placed under their *real* AUTOSAR parent
    (per :data:`_PARENT_OF`), not as siblings — this is what the AEEE
    Pro tree view shows: ``CanTSynGlobalTimeMasterPdu_RRR`` lives
    *inside* ``CanTSynGlobalTimeMaster``, not next to it.

    If a child is present but its parent has no rows in the input, we
    synthesise an empty parent shell so the rendered hierarchy stays
    intact.
    """
    from collections import OrderedDict

    tree: dict = {"domain_params": [], "children": OrderedDict()}

    by_short: dict[str, list[dict]] = {}
    for r in td_rows:
        cname = r.get("Container", "")
        canon = _canonical_container(cname)
        if canon == "CanTSynGlobalTimeDomain":
            tree["domain_params"].append(r)
            continue
        by_short.setdefault(cname, []).append(r)

    # Sort short-names so AUTOSAR hierarchy + lexicographic order is honoured.
    sorted_shorts = sorted(by_short.keys(), key=_container_order)

    for short_name in sorted_shorts:
        canon = _canonical_container(short_name)
        parent_canon = _PARENT_OF.get(canon)
        node = {
            "label":    short_name,
            "params":   by_short[short_name],
            "children": OrderedDict(),
        }
        if parent_canon is None:
            tree["children"][short_name] = node
            continue

        # Find the parent already in tree.children (may be canonical
        # name or with a SHORT-NAME suffix); fall back to synthesis.
        placed = False
        for child_name, child_node in tree["children"].items():
            if _canonical_container(child_name) == parent_canon:
                child_node["children"][short_name] = node
                placed = True
                break
        if not placed:
            shell = {
                "label":    parent_canon,
                "params":   [],
                "children": OrderedDict({short_name: node}),
            }
            tree["children"][parent_canon] = shell

    # Re-sort top-level children after potential synthesis.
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


def _write_domain_sheets(writer, fmts, rows: list[dict], has_baseline: bool) -> None:
    """One sheet per TimeDomain, sub-containers nested per AUTOSAR tree.

    Rendering rules:

    * Banner row at top: ``TimeDomain: <short_name>``.
    * Column header row.
    * Domain's own params under a depth-1 header (mimics AEEE Pro's
      ``GlobalTimeDomain Mandatory Autosar parameters [N]``).
    * Each direct sub-container (Master / Slave / 4 DataIDList shells)
      becomes a depth-1 header + its own params + its nested children
      (Pdu / DataIDListElement) emitted recursively at depth 2.
    * Outline grouping is enabled with ``symbols_below=False`` so
      Excel's [+]/[-] collapse buttons sit *above* each header,
      matching AEEE Pro's tree-view affordance.
    """
    by_dom = _domain_rows(rows)
    if not by_dom:
        return

    cols = _hierarchy_columns(has_baseline)
    wb = writer.book
    used_names: set[str] = {ws.name for ws in wb.worksheets()}

    for idx, td_name in enumerate(sorted(by_dom.keys()), start=2):
        td_rows = by_dom[td_name]
        sheet_name = _sanitize_sheet_name(f"{idx}_{td_name}", used_names)
        ws = wb.add_worksheet(sheet_name)
        writer.sheets[sheet_name] = ws

        # Outline collapse buttons appear above each group (AEEE-like).
        ws.outline_settings(visible=True, symbols_below=False,
                            symbols_right=True, auto_style=False)

        # Banner + column headers (rows 1-2 stay at outline level 0).
        ws.merge_range(0, 0, 0, len(cols) - 1,
                       f"TimeDomain: {td_name}", fmts["section_hdr"])
        ws.set_row(0, 22)
        ws.write_row(1, 0, cols, fmts["header"])

        tree = _build_domain_tree(td_rows)

        row_idx = 2

        # 1) GlobalTimeDomain's own parameters.
        if tree["domain_params"]:
            n = len(tree["domain_params"])
            ws.merge_range(
                row_idx, 0, row_idx, len(cols) - 1,
                f"GlobalTimeDomain Mandatory Autosar parameters [{n}]",
                _hdr_format_for_depth(fmts, 1),
            )
            row_idx += 1
            for r in sorted(tree["domain_params"],
                            key=lambda x: x.get("Parameter", "")):
                _write_param_row(ws, fmts, row_idx, cols, r, depth=1)
                ws.set_row(row_idx, None, None, {"level": 1})
                row_idx += 1
            row_idx += 1  # blank separator

        # 2) Direct sub-containers and their nested descendants.
        for child_name, child_node in tree["children"].items():
            row_idx = _emit_subgroup(
                ws, fmts, row_idx, cols,
                name=child_name, node=child_node, depth=1,
            )

        _autosize_columns(ws, cols)


def _emit_subgroup(ws, fmts, row_idx: int, cols: list[str],
                   *, name: str, node: dict, depth: int) -> int:
    """Recursively emit one container header + its params + its children.

    ``depth`` controls both the visual indent of the Container column
    AND the Excel outline grouping level for collapse/expand:

    * Header row sits at outline level ``depth - 1`` (so it stays
      visible when the group below is collapsed).
    * Param rows sit at outline level ``depth`` (collapsible).
    * Recursion advances ``depth + 1`` for nested sub-containers.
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
    """Write a single parameter row into a hierarchy sheet.

    ``depth`` indents the ``Container`` column text so that a flat
    Excel grid still conveys the AUTOSAR nesting visually (the
    Container column sits next to a header with the same indent).
    """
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
    """Regex-based extraction fallback when LLM is unavailable."""
    from .cantsyn_schema import ALL_PARAM_NAMES

    param_pattern = "|".join(re.escape(n) for n in ALL_PARAM_NAMES)
    pattern = re.compile(
        rf"({param_pattern})\s+(?:is\s+set\s+to|shall\s+be\s*=?\s*|set\s+to|to\s+be|=)\s*"
        rf"([0-9]+\.?[0-9]*[a-zA-Z]*|[A-Z_]+[A-Z0-9_]*|TRUE|FALSE|true|false)",
        re.IGNORECASE,
    )

    results: dict[str, Any] = {
        "global": {"CanTSynGeneral": {}},
        "time_domains": {"default": {
            "CanTSynGlobalTimeDomain": {},
            "CanTSynGlobalTimeMaster": {},
            "CanTSynGlobalTimeSlave": {},
        }},
        "requirements": [],
    }

    general_params = {
        "CanTSynDevErrorDetect", "CanTSynMainFunctionPeriod",
        "CanTSynTimeValidationSupport", "CanTSynVersionInfoApi",
        "CanTSynHardwareTimestampSupport",
    }
    master_params = {
        "CanTSynCyclicMsgResumeTime", "CanTSynGlobalTimeDebounceTime",
        "CanTSynGlobalTimeTxCrcSecured", "CanTSynGlobalTimeTxPeriod",
        "CanTSynImmediateTimeSync", "CanTSynTxTmacCalculated",
        "CanTSynMasterConfirmationTimeout",
    }
    slave_params = {
        "CanTSynGlobalTimeFollowUpTimeout", "CanTSynGlobalTimeMinMsgGap",
        "CanTSynGlobalTimeSequenceCounterJumpWidth",
        "CanTSynRxCrcValidated", "CanTSynRxTmacValidated",
    }

    for match in pattern.finditer(doc_text):
        name = match.group(1)
        value = match.group(2).strip().rstrip(".")

        if value.lower().endswith("ms") and value[:-2].replace(".", "").isdigit():
            value = str(float(value[:-2]) / 1000)
        elif value.lower().endswith("s") and value[:-1].replace(".", "").isdigit():
            value = value[:-1]

        canonical = None
        for known in ALL_PARAM_NAMES:
            if known.lower() == name.lower():
                canonical = known
                break
        if not canonical:
            continue

        if canonical in general_params:
            results["global"]["CanTSynGeneral"][canonical] = value
        elif canonical in master_params:
            results["time_domains"]["default"]["CanTSynGlobalTimeMaster"][canonical] = value
        elif canonical in slave_params:
            results["time_domains"]["default"]["CanTSynGlobalTimeSlave"][canonical] = value
        else:
            results["time_domains"]["default"]["CanTSynGlobalTimeDomain"][canonical] = value

        results["requirements"].append({
            "req_id": "",
            "parameter": canonical,
            "value": value,
            "original_text": match.group(0).strip(),
        })

    return results