"""Multi-file conflict detection / resolution for TimeSync extract.

Shared by StbM and CanTSyn extractors. Both modules' per-file dicts
have the same shape::

    {
      "global": {<container>: {<param>: <value>, ...}, ...},
      "<tb_key>": {<tb_or_domain_name>: {<container>: {<param>: <value>, ...}, ...}, ...},
      "requirements": [...],
      "_validation_warnings": [...],
    }

where ``<tb_key>`` is ``"time_bases"`` for StbM and ``"time_domains"``
for CanTSyn.

This module:

- :func:`detect_conflicts` walks a list of per-file dicts at the
  ``(kind, key1, key2, param)`` granularity (the "B" precision the
  user picked: TimeBase/TimeDomain name + container + param) and
  returns one entry per disagreement.
- :func:`apply_resolutions` rewrites the merged dict so each conflict
  takes the user-picked file's value (last-wins fills the gaps).
- :func:`build_prompt` formats one conflict into the ``[ACTION
  REQUIRED]`` text that goes into the ``needs_confirm`` envelope.
- :func:`load_state` / :func:`save_state` (de)serialise the
  ``conflict_state.json`` blob carried between the first ``timesync_
  extract`` call and each ``--resolution-id`` continuation call.
"""
from __future__ import annotations

import json
import logging
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("timesync.conflict")

STATE_FILENAME = "conflict_state.json"
STATE_VERSION = 1


# ── normalisation ─────────────────────────────────────────────────────────

def _normalise(v: Any) -> Optional[str]:
    """Treat ``5`` / ``"5"`` / ``" 5 "`` as the same value, and ``None``
    / empty string / "null" as "no value" (so a missing param doesn't
    create a phantom conflict against an explicit value).
    """
    if v is None:
        return None
    s = str(v).strip()
    if s == "" or s.lower() in ("null", "none", "n/a", "na"):
        return None
    return s


# ── detection ─────────────────────────────────────────────────────────────

def _walk_params(d: dict, tb_key: str):
    """Yield ``(key_tuple, value)`` for every parameter in *d*.

    The key tuple is one of:

    * ``("global", container_name, "", param_name)`` for ``global``
      entries (no TB grouping).
    * ``("tb", tb_or_domain_name, container_name, param_name)`` for
      ``time_bases`` / ``time_domains`` entries.

    Non-dict entries are skipped silently — the LLM occasionally emits
    a stray ``""`` for a container's params field and we don't want
    that to crash conflict detection.
    """
    for cname, params in (d.get("global") or {}).items():
        if not isinstance(params, dict):
            continue
        for pname, pval in params.items():
            yield ("global", cname, "", pname), pval

    for tb_name, containers in (d.get(tb_key) or {}).items():
        if not isinstance(containers, dict):
            continue
        for cname, params in containers.items():
            if not isinstance(params, dict):
                continue
            for pname, pval in params.items():
                yield ("tb", tb_name, cname, pname), pval


def detect_conflicts(per_file_dicts: list[dict], tb_key: str = "time_bases") -> list[dict]:
    """Return one dict per ``(kind, k1, k2, param)`` triple where ≥2
    files extracted **different non-null values**.

    Each returned conflict is::

        {
          "key": [kind, k1, k2, param],          # JSON-serialisable
          "candidates": [
            {"file_idx": int, "value": original_value},
            ...
          ],
        }

    When ≥2 files agree and one disagrees, all disagreeing values are
    listed; the user can still pick any of them or the agreed one
    (UX is "pick a file's value", not "pick a value").  Files that
    didn't extract the param are silently omitted from ``candidates``
    (no "the param is missing in file 3" noise).
    """
    if not per_file_dicts:
        return []

    aggregated: dict[tuple, dict[int, Any]] = {}
    for fi, d in enumerate(per_file_dicts):
        if not isinstance(d, dict):
            continue
        for key, val in _walk_params(d, tb_key):
            norm = _normalise(val)
            if norm is None:
                continue  # missing → never causes a conflict
            aggregated.setdefault(key, {})[fi] = val

    conflicts: list[dict] = []
    for key, file_values in aggregated.items():
        if len(file_values) < 2:
            continue
        norm_values = {fi: _normalise(v) for fi, v in file_values.items()}
        unique = set(norm_values.values())
        if len(unique) <= 1:
            continue
        conflicts.append({
            "key": list(key),
            "candidates": [
                {"file_idx": fi, "value": file_values[fi]}
                for fi in sorted(file_values)
            ],
        })

    # Stable order so the same input always asks conflicts in the same
    # sequence (matters for repro and for the "3/12" progress label).
    conflicts.sort(key=lambda c: tuple(str(x) for x in c["key"]))
    return conflicts


# ── application ───────────────────────────────────────────────────────────

def apply_resolutions(
    per_file_dicts: list[dict],
    conflicts: list[dict],
    resolved: dict[str, int],
    merge_fn,
    tb_key: str = "time_bases",
) -> dict:
    """Run the supplied last-wins ``merge_fn`` then **overwrite** every
    resolved conflict with the picked file's value.

    *resolved* maps ``str(conflict_idx) -> picked_file_idx`` (or the
    sentinel ``-1`` meaning "skip → keep merge_fn's last-wins choice").
    String keys mirror what JSON deserialisation produces, so callers
    don't have to int-cast on read.
    """
    merged = merge_fn(per_file_dicts)

    for cidx_str, picked in resolved.items():
        try:
            cidx = int(cidx_str)
        except (TypeError, ValueError):
            continue
        if cidx < 0 or cidx >= len(conflicts):
            continue
        if picked is None or picked < 0:
            continue  # sentinel: keep merge_fn's last-wins value
        conf = conflicts[cidx]
        candidate = next(
            (c for c in conf["candidates"] if c["file_idx"] == picked),
            None,
        )
        if candidate is None:
            logger.warning(
                "resolved[%s]=%d but no candidate with that file_idx; skipping",
                cidx_str, picked,
            )
            continue

        kind, k1, k2, pname = conf["key"]
        if kind == "global":
            section = merged.setdefault("global", {})
            container = section.setdefault(k1, {})
            container[pname] = candidate["value"]
        elif kind == "tb":
            section = merged.setdefault(tb_key, {})
            tb_section = section.setdefault(k1, {})
            container = tb_section.setdefault(k2, {})
            container[pname] = candidate["value"]
        else:
            logger.warning("Unknown conflict kind: %r", kind)

    return merged


# ── prompt formatting ─────────────────────────────────────────────────────

def build_prompt(
    conflict: dict,
    source_files: list[str],
    progress: tuple[int, int],
    tmp_files: list[str],
) -> str:
    """Render one conflict into the human-readable text that the
    ``needs_confirm`` envelope's ``message`` carries to the chat UI.

    *progress* is ``(current_index, total_conflicts)`` 1-based for
    user-friendly display.
    """
    cur, total = progress
    kind, k1, k2, pname = conflict["key"]
    if kind == "global":
        scope = f"global → {k1} → {pname}"
    else:
        scope = f"{k1} → {k2} → {pname}"

    lines = [
        f"参数冲突 {cur}/{total}：**{scope}**",
        "",
        "各份需求文档对该参数提取出的值不一致，请选择采用哪一个：",
        "",
    ]
    for i, cand in enumerate(conflict["candidates"], 1):
        fi = cand["file_idx"]
        fname = Path(source_files[fi]).name if fi < len(source_files) else f"file_{fi}"
        lines.append(f"  [{i}] {fname} → `{cand['value']}`")
    lines.append("")
    if tmp_files:
        lines.append("可参考各文档独立提取的临时 Excel：")
        for tf in tmp_files:
            lines.append(f"  - {tf}")
    return "\n".join(lines)


def build_choices(conflict: dict, source_files: list[str]) -> list[dict]:
    """Build the ``confirm_choices`` button list for the front-end
    bubble: one button per candidate plus one "use last-wins" escape
    hatch so the user is never trapped.
    """
    choices: list[dict] = []
    for cand in conflict["candidates"]:
        fi = cand["file_idx"]
        fname = Path(source_files[fi]).name if fi < len(source_files) else f"file_{fi}"
        choices.append({
            "pick": fi,
            "label": f"用 {fname} 的值: {cand['value']}",
        })
    # Sentinel: -1 means "keep what merge_fn produced (last-wins)".
    choices.append({
        "pick": -1,
        "label": "跳过此项（采用默认 last-wins：最后选的文档优先）",
    })
    return choices


# ── bulk (one-shot) variant — NOTES.md #28 part 5 ─────────────────────────
#
# Original design (#25, 2026-05-09): the front-end shows ONE conflict
# bubble at a time, the user picks, then the back-end emits the next
# bubble. UX rationale was "low cognitive load — one decision at a
# time". Field rationale (2026-05-12): users with N=5+ conflicts hate
# the round-trip — each pick costs a full LLM turn (~15s on Bosch MSP
# gateway), so 5 conflicts = 75s of pure waiting.
#
# New default (#28 part 5): show ALL N conflicts in one bubble, the
# user picks every winner, the front-end emits ONE consolidated
# ``[CONFLICT_RESOLVE_ALL sid=x picks="<csv>"]`` user message. Single
# back-end call applies them all and routes straight to step 5
# (domain pick) or step 6 (final Excel) per ``_route_after_merge``.
#
# Wire format: ``picks_csv = "0,1,-1,1,-1"`` — one int per conflict
# in the same order ``detect_conflicts`` returned them. Each int is
# either a ``file_idx`` or ``-1`` for "skip this one, keep last-wins".

def build_bulk_prompt(
    conflicts: list[dict],
    source_files: list[str],
    tmp_files: list[str],
    per_file_jsons: list[str] | None = None,
) -> str:
    """Render ALL conflicts in one ``[ACTION REQUIRED]`` body.

    Listed compactly: one short header per conflict (scope + per-file
    values) so the user can scan and decide without losing context.
    Long lists (≥10 conflicts) still render fine — the front-end
    component scrolls; this function just emits text.
    """
    lines = [
        f"检测到 **{len(conflicts)} 个参数冲突** —— 各份需求文档对同一参数提取出了不同的值。"
        f"请在气泡里逐项选择（默认勾选最后一份文档的值，保持原 last-wins 行为）。"
        f"全部选好后点\"确定\"一次提交。",
        "",
    ]
    for ci, conflict in enumerate(conflicts, 1):
        kind, k1, k2, pname = conflict["key"]
        scope = f"global → {k1} → {pname}" if kind == "global" else f"{k1} → {k2} → {pname}"
        lines.append(f"  ① 冲突 {ci}/{len(conflicts)}：**{scope}**".replace("①", "▸"))
        for cand in conflict["candidates"]:
            fi = cand["file_idx"]
            fname = Path(source_files[fi]).name if fi < len(source_files) else f"file_{fi}"
            lines.append(f"      file{fi} ({fname}) → `{cand['value']}`")
        lines.append("")

    refs = []
    if per_file_jsons:
        refs.append("各文档原始 LLM 提取 JSON（可对照值的上下文）：")
        for j in per_file_jsons:
            refs.append(f"  - {Path(j).name}")
    if tmp_files:
        refs.append("各文档独立提取的临时 Excel：")
        for tf in tmp_files:
            refs.append(f"  - {Path(tf).name}")
    if refs:
        lines.extend(refs)
    return "\n".join(lines)


def build_bulk_choices(
    conflicts: list[dict], source_files: list[str],
) -> list[dict]:
    """Per-conflict choice descriptors for the front-end ``BulkConflictPicker``.

    Each entry is one conflict's metadata — the front-end uses this to
    render N independent button-groups inside a single bubble. Default
    selection (``default_pick``) is the LAST candidate's ``file_idx``
    so doing nothing matches legacy last-wins.

    Shape::

        [
          {
            "conflict_idx": 0,
            "scope": "default → CanTSynGlobalTimeDomain → CanTSynGlobalTimeDomainId",
            "options": [
              {"pick": 0, "label": "file0 (zeekr.pdf): 0"},
              {"pick": 1, "label": "file1 (超声波.docx): 5"},
              {"pick": -1, "label": "跳过 (last-wins)"}
            ],
            "default_pick": 1,            # last file_idx among candidates
          },
          ...
        ]
    """
    out: list[dict] = []
    for ci, conflict in enumerate(conflicts):
        kind, k1, k2, pname = conflict["key"]
        scope = f"global → {k1} → {pname}" if kind == "global" else f"{k1} → {k2} → {pname}"
        options: list[dict] = []
        for cand in conflict["candidates"]:
            fi = cand["file_idx"]
            fname = Path(source_files[fi]).name if fi < len(source_files) else f"file_{fi}"
            options.append({
                "pick": fi,
                "label": f"file{fi} ({fname}): {cand['value']}",
            })
        options.append({
            "pick": -1,
            "label": "跳过 (用 last-wins)",
        })
        # Default = last candidate's file_idx (matches last-wins).
        last_fi = conflict["candidates"][-1]["file_idx"] if conflict["candidates"] else -1
        out.append({
            "conflict_idx": ci,
            "scope": scope,
            "options": options,
            "default_pick": last_fi,
        })
    return out


def parse_bulk_picks(picks_csv: str, expected_count: int) -> dict[str, int]:
    """Decode ``picks_csv`` from the user message into the
    ``{conflict_idx_str: picked_file_idx}`` dict that
    :func:`apply_resolutions` consumes.

    *expected_count* is ``len(conflicts)``. Mismatched lengths are
    handled defensively: extra picks are ignored, missing picks default
    to ``-1`` (skip → last-wins). This makes the front-end / LLM
    forgiving without silent data loss — the result is always a clean
    apply, not a crash.

    Special inputs:
      - empty / None → all conflicts get ``-1`` (skip everything,
        equivalent to clicking "全部跳过")
      - non-numeric tokens → treated as ``-1`` for that slot + warning
        logged
    """
    out: dict[str, int] = {}
    if not picks_csv:
        return {str(i): -1 for i in range(expected_count)}

    raw_tokens = [t.strip() for t in str(picks_csv).split(",")]
    for i in range(expected_count):
        if i < len(raw_tokens) and raw_tokens[i]:
            try:
                out[str(i)] = int(raw_tokens[i])
            except (ValueError, TypeError):
                logger.warning(
                    "parse_bulk_picks: token %r at index %d is not an int; "
                    "treating as -1 (skip → last-wins).",
                    raw_tokens[i], i,
                )
                out[str(i)] = -1
        else:
            out[str(i)] = -1
    if len(raw_tokens) > expected_count:
        logger.warning(
            "parse_bulk_picks: got %d picks for %d conflicts; "
            "trailing %d tokens ignored.",
            len(raw_tokens), expected_count, len(raw_tokens) - expected_count,
        )
    return out


# ── conflict_state.json on-disk session ───────────────────────────────────

def make_session_id() -> str:
    """Short, filesystem-safe id for the per-session tmp directory.

    8 hex chars is enough collision resistance for human-driven
    sessions and short enough that the tmp dir name stays readable in
    error messages."""
    return uuid.uuid4().hex[:8]


def session_tmp_dir(sid: str) -> Path:
    """Resolve the tmp directory used to hold one conflict-resolution
    session's artefacts. Created on first write, removed by
    :func:`cleanup_session` after the final Excel ships.
    """
    return Path(tempfile.gettempdir()) / f"timesync_{sid}"


def save_state(sid: str, state: dict) -> Path:
    """Write *state* to ``<tmp_dir>/conflict_state.json`` (creates the
    tmp dir if needed). Returns the JSON file path.
    """
    tmp_dir = session_tmp_dir(sid)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    state_path = tmp_dir / STATE_FILENAME
    state.setdefault("version", STATE_VERSION)
    state.setdefault("sid", sid)
    state_path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return state_path


def load_state(sid: str) -> dict:
    """Read ``conflict_state.json`` for *sid*. Raises ``FileNotFoundError``
    if the session has expired or was already cleaned up — callers
    should surface the error verbatim so the user understands the
    bubble-resume window has closed.
    """
    state_path = session_tmp_dir(sid) / STATE_FILENAME
    if not state_path.is_file():
        raise FileNotFoundError(
            f"No conflict-resolution session at {state_path} — "
            "the session may have expired or already been finalised. "
            "Re-run extract from the start."
        )
    return json.loads(state_path.read_text(encoding="utf-8"))


def cleanup_session(sid: str) -> None:
    """Remove the entire session tmp dir (state + per-file Excels).

    Best-effort: failures (file in use by Excel preview, antivirus
    scan, etc.) are logged but do not block the final-Excel ship —
    the OS will eventually clean ``%TEMP%`` anyway.
    """
    tmp_dir = session_tmp_dir(sid)
    if not tmp_dir.exists():
        return
    try:
        shutil.rmtree(tmp_dir)
        logger.info("Cleaned up conflict-resolution session tmp dir: %s", tmp_dir)
    except Exception as exc:
        logger.warning(
            "Could not remove conflict session tmp dir %s: %s "
            "(left for OS temp cleanup)", tmp_dir, exc,
        )