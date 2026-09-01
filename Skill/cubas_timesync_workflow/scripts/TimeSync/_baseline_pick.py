"""Baseline-ARXML selection bubble for TimeSync extract (NOTES.md #26).

User-facing flow:

1. ``timesync_extract.py`` is invoked without ``--baseline-arxml`` /
   ``--no-baseline`` / ``--baseline-pick-id``.
2. Before any LLM call, this module:
     * scans the project's ``Input/`` for module-relevant ARXMLs,
     * appends the in-skill ``template/`` Demo file (if shipped),
     * appends a "no baseline diff" sentinel,
   and writes everything plus the original argparse snapshot into
   ``%TEMP%/timesync_baseline_<sid>/baseline_state.json``.
3. The extractor then exits with a ``needs_confirm`` envelope carrying
   the candidate list + a ``baseline_pick`` payload — the front-end
   ``ConfirmGenerate`` bubble (NOTES.md #25) renders one button per
   candidate.
4. The user clicks → front-end emits a
   ``[BASELINE_PICK sid=<sid> pick=<N>]`` user message → the LLM
   re-invokes the script with ``--baseline-pick-id <sid> --pick <N>``.
5. ``resume_state`` loads the snapshot, resolves the picked candidate
   to a concrete path (or ``False`` for the "no baseline" sentinel),
   then control returns to ``timesync_extract.main`` which proceeds
   to ``_run_stbm`` / ``_run_cantsyn`` exactly as if the original
   call had carried ``--baseline-arxml=<resolved>`` from the start.

Mirrors the ``TimeSync._conflict`` module's split (detect/state/build_*)
but keeps a separate session directory so a baseline-pick session
that crashes mid-flight cannot be confused with a conflict-resolution
session.
"""
from __future__ import annotations

import json
import logging
import shutil
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("timesync.baseline_pick")

STATE_FILENAME = "baseline_state.json"
STATE_VERSION = 1
SESSION_PREFIX = "timesync_baseline_"

# Sentinel ``path`` value carried in ``choice["path"]`` when the user
# wants extract to skip baseline-diff entirely (equivalent to
# ``--no-baseline``). Resolved to ``False`` by ``resolve_pick``.
NO_BASELINE_SENTINEL = "__no_baseline__"


# ── candidate scanning ────────────────────────────────────────────────────

def _module_label(module: str) -> str:
    """Return the canonical Pascal-cased module name used in filenames
    (``stbm`` -> ``StbM``, ``cantsyn`` -> ``CanTSyn``)."""
    m = (module or "").lower()
    if m == "stbm":
        return "StbM"
    if m == "cantsyn":
        return "CanTSyn"
    # Defensive fallback: title-case the input. Should never hit because
    # CLI argparse limits ``--module`` to {stbm, cantsyn}.
    return module.title() if module else "Module"


def _project_input_dir() -> Optional[Path]:
    """Resolve the active project's ``Input/`` directory via the
    skill-local ``_project_paths`` helper (no ``agent.*`` import).
    Returns ``None`` when no project is registered or the helper
    can't be loaded — both cases mean "scan picks up zero project
    candidates" rather than crashing the bubble.
    """
    try:
        scripts_dir = Path(__file__).resolve().parents[1]
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        from _project_paths import project_input_dir  # type: ignore
        return project_input_dir()
    except Exception:
        return None


def _template_path(module: str) -> Optional[Path]:
    """Path of the in-skill Demo template ARXML, if shipped.

    The file lives at ``skills/cubas_timesync_workflow/template/EcucValues_<Module>_Template.arxml``
    relative to this module (3 levels up: TimeSync/ → scripts/ → skill/).
    Missing file => no Demo choice in the bubble (gracefully degrades).
    """
    skill_root = Path(__file__).resolve().parents[2]
    candidate = skill_root / "template" / f"EcucValues_{_module_label(module)}_Template.arxml"
    return candidate if candidate.is_file() else None


def scan_candidates(module: str) -> list[dict]:
    """Build the ordered candidate list shown to the user.

    Layout (top → bottom in the bubble):

    * ``kind="auto"``: the canonical ``<Module>_EcucValues.arxml`` if
      it exists in the project's ``Input/`` directory. This is the
      "recommended / default" choice.
    * ``kind="other"``: any other ``.arxml`` whose filename contains
      the module name (case-insensitive); covers project-specific
      naming like ``StbM_EcucValues_v3.arxml`` or
      ``MyECU_StbM_baseline.arxml``.
    * ``kind="demo"``: the in-skill ``template/`` ARXML (lifted from
      ZEEKR CC1E — see ``skills/cubas_timesync_workflow/template/README.md``).
    * ``kind="no_baseline"``: always present as the bottom-most option
      so the user is never trapped — equivalent to ``--no-baseline``.

    Each entry is a dict with stable JSON-serialisable fields::

        {
          "kind": "auto" | "other" | "demo" | "no_baseline",
          "path": <absolute path string> | "__no_baseline__",
          "label": <human-readable button label>,
          "filename": <basename for compact UI display>,
        }
    """
    label = _module_label(module)
    canonical_name = f"{label}_EcucValues.arxml"
    in_dir = _project_input_dir()
    candidates: list[dict] = []

    canonical: Optional[Path] = None
    if in_dir is not None:
        cand = in_dir / canonical_name
        if cand.is_file():
            canonical = cand.resolve()
            candidates.append({
                "kind": "auto",
                "path": str(canonical),
                "label": f"自动识别（推荐）：{canonical_name}",
                "filename": canonical_name,
            })

    if in_dir is not None and in_dir.is_dir():
        keyword = label.lower()
        for p in sorted(in_dir.glob("*.arxml")):
            if not p.is_file():
                continue
            if p.name.startswith("~$"):
                continue
            if canonical is not None and p.resolve() == canonical:
                continue
            if keyword not in p.name.lower():
                continue
            candidates.append({
                "kind": "other",
                "path": str(p.resolve()),
                "label": f"{p.name}",
                "filename": p.name,
            })

    template = _template_path(module)
    if template is not None:
        candidates.append({
            "kind": "demo",
            "path": str(template),
            "label": f"{template.name}",
            "filename": template.name,
        })

    candidates.append({
        "kind": "no_baseline",
        "path": NO_BASELINE_SENTINEL,
        "label": "不要 baseline diff（产出无对比的 5 列 Excel）",
        "filename": "(no baseline)",
    })

    return candidates


# ── argparse snapshot helpers ─────────────────────────────────────────────

# Fields of ``argparse.Namespace`` that need to survive across the
# bubble round-trip so ``resume_state`` can rebuild equivalent CLI
# state. Path-like values are serialised as ``str``; lists pass through
# verbatim. Anything not listed here is intentionally dropped (notably
# ``baseline_arxml`` / ``no_baseline`` / ``baseline_pick_id`` /
# ``pick`` itself, since they are about to be REPLACED by the user's
# pick in the resumed run).
_ARGS_SNAPSHOT_FIELDS = (
    "module", "input", "pages", "output_dir", "llm_config",
    "apply_arxml", "apply_output",
)


def snapshot_args(args) -> dict:
    """Serialise the relevant subset of an argparse ``Namespace`` so
    ``resume_state`` can faithfully rebuild it after the bubble round-trip."""
    snap: dict = {}
    for f in _ARGS_SNAPSHOT_FIELDS:
        v = getattr(args, f, None)
        if v is None:
            snap[f] = None
        elif isinstance(v, (list, tuple)):
            snap[f] = [str(x) for x in v]
        elif isinstance(v, Path):
            snap[f] = str(v)
        else:
            snap[f] = v
    return snap


def restore_args(args, snap: dict) -> None:
    """Apply a previously taken ``snapshot_args`` back onto a fresh
    argparse ``Namespace``. Mutates *args* in place and returns nothing.
    """
    for k, v in (snap or {}).items():
        setattr(args, k, v)


# ── prompt + choice rendering ─────────────────────────────────────────────

def build_prompt(module: str, candidates: list[dict], source_files: list[str]) -> str:
    """Render the ``[ACTION REQUIRED]`` text body that ships in the
    ``needs_confirm`` envelope's ``message`` / ``confirm_prompt``.
    """
    label = _module_label(module)
    # lines = [" "]
    # for i, c in enumerate(candidates, 1):
    #     marker = " （推荐）" if c["kind"] == "auto" else ""
    #     lines.append(f"  [{i}] {c['filename']}{marker}")
    lines = ["请点击要使用的Baseline ARXML文件，本轮提取到的参数将以所选ARXML为基准生成EXCEL："]
    # if source_files:
    #     lines.append("当前 extract 已锁定的需求文档：")
    #     for sf in source_files:
    #         lines.append(f"  - {Path(sf).name}")
    return "\n".join(lines)


def build_choices(candidates: list[dict]) -> list[dict]:
    """Convert the candidate list into the front-end ``choices`` array
    used by ``ChatPanel.js`` ``ConfirmGenerate``: each entry needs a
    numeric ``pick`` (the index passed back via ``--pick``) plus a
    human-readable ``label``.
    """
    return [
        {"pick": i, "label": c["label"], "filename": c.get("filename") or c["label"]}
        for i, c in enumerate(candidates)
    ]


# ── on-disk session ───────────────────────────────────────────────────────

def make_session_id() -> str:
    """Short hex id used as both the bubble's correlation id and the
    session tmp directory's suffix.  8 hex chars is plenty for human-
    driven sessions and keeps tmp dir names readable in error messages.
    """
    return uuid.uuid4().hex[:8]


def session_tmp_dir(sid: str) -> Path:
    """Resolve the per-session tmp directory.  Independent from the
    conflict-resolution session dir (NOTES.md #25) so a debug glance
    at ``%TEMP%/timesync_*`` immediately tells the two flows apart.
    """
    return Path(tempfile.gettempdir()) / f"{SESSION_PREFIX}{sid}"


def save_state(sid: str, state: dict) -> Path:
    """Write ``baseline_state.json`` under the session dir, creating
    the directory if needed.  Returns the absolute file path."""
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
    """Read ``baseline_state.json`` for *sid*. Raises
    ``FileNotFoundError`` (with a user-friendly message) when the
    session has expired / been cleaned up — callers route this into a
    ``success=false + error`` envelope so the UI shows a clear error.
    """
    state_path = session_tmp_dir(sid) / STATE_FILENAME
    if not state_path.is_file():
        raise FileNotFoundError(
            f"No baseline-pick session at {state_path} — "
            "the session may have expired or already been finalised. "
            "Re-run extract from the start."
        )
    return json.loads(state_path.read_text(encoding="utf-8"))


def cleanup_session(sid: str) -> None:
    """Remove the entire session tmp directory.

    Best-effort: failures (file in use, AV scan, ...) are logged but
    don't propagate — the OS eventually cleans ``%TEMP%`` anyway.
    """
    tmp_dir = session_tmp_dir(sid)
    if not tmp_dir.exists():
        return
    try:
        shutil.rmtree(tmp_dir)
        logger.info("Cleaned up baseline-pick session tmp dir: %s", tmp_dir)
    except Exception as exc:
        logger.warning(
            "Could not remove baseline-pick session tmp dir %s: %s "
            "(left for OS temp cleanup)", tmp_dir, exc,
        )


def resolve_pick(state: dict, pick: int) -> Any:
    """Translate a ``--pick <N>`` integer back into the value the
    extractor expects on ``args.baseline_arxml``:

    - normal ARXML candidate → its absolute path string.
    - ``no_baseline`` sentinel → ``False`` (matches ``--no-baseline``).

    Raises ``IndexError`` for an out-of-range pick so the CLI surfaces
    a clean "invalid pick" error instead of silently using a wrong
    file.
    """
    candidates = state.get("candidates") or []
    if pick < 0 or pick >= len(candidates):
        raise IndexError(
            f"--pick={pick} is out of range; "
            f"baseline session has {len(candidates)} candidate(s)."
        )
    chosen = candidates[pick]
    if chosen.get("path") == NO_BASELINE_SENTINEL:
        return False
    return chosen.get("path")