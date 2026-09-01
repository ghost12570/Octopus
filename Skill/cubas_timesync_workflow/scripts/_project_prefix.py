"""Resolve the ``<OEM>_<Model>`` prefix used for generated filenames.

Shared between ``stbm_llm_extractor.py`` and ``cantsyn_llm_extractor.py``
so both modules produce artefacts named after the active project
(``ZEEKR_CC1E_StbM_20260423_141500.xlsx``) instead of the skill's own
directory name (``scripts_StbM_...``).

Resolution order:
  1. ``SARA_PROJECT_INPUT_DIR`` env (its parent is the project root).
  2. ``SARA_PROJECT_OUTPUT_DIR`` env (same, parent = project root).
  3. Walk up from ``start`` looking for the nearest ``project.json``.
  4. Fallback to ``start.name``.

In Cursor / Claude / plain CLI scenarios (no SARA framework injecting
those env vars) the walk-up step (3) still finds the project.json when
the user passes ``--output-dir <project>/Output/.../``.

Keeping the helper inside the skill folder so it ships with the skill
when it's copy-pasted into Cursor / Claude workspaces.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Optional

_log = logging.getLogger(__name__)


def _read_project_json(project_dir: Path) -> Optional[tuple[str, str]]:
    """Return (oem, model) from project.json, or None on any failure."""
    manifest = project_dir / "project.json"
    if not manifest.is_file():
        return None
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except Exception as exc:
        _log.debug("project.json at %s unreadable: %s", manifest, exc)
        return None
    oem = (data.get("oem") or "").strip().replace(" ", "_")
    model = (data.get("model") or "").strip().replace(" ", "_")
    if not (oem and model):
        return None
    return oem, model


def _from_env() -> Optional[tuple[str, str]]:
    """Try ``SARA_PROJECT_INPUT_DIR`` / ``SARA_PROJECT_OUTPUT_DIR``.

    Either one, when set, points inside the project; its parent holds
    ``project.json``.
    """
    for var in ("SARA_PROJECT_INPUT_DIR", "SARA_PROJECT_OUTPUT_DIR"):
        raw = os.environ.get(var, "").strip()
        if not raw:
            continue
        p = Path(raw)
        if not p.exists():
            # The env var may point to a yet-to-be-created Output dir; we
            # still expect its parent (the project root) to exist.
            if p.parent.is_dir():
                got = _read_project_json(p.parent)
                if got:
                    return got
            continue
        got = _read_project_json(p.parent)
        if got:
            return got
    return None


def _walk_up(start: Path, max_levels: int = 6) -> Optional[tuple[str, str]]:
    """Walk up from *start* looking for the nearest ``project.json``."""
    cur = start.resolve()
    for _ in range(max_levels):
        got = _read_project_json(cur)
        if got:
            return got
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def resolve_project_prefix(start: Path) -> str:
    """Return the best-available ``<OEM>_<Model>`` prefix for *start*.

    *start* should be the directory under which the extractor is about
    to write its Excel (typically ``output_path``).  The function is
    pure: no side effects, safe to call many times.
    """
    found = _from_env() or _walk_up(start)
    if found is not None:
        return f"{found[0]}_{found[1]}"
    # Last-ditch: use the starting directory's name so we at least don't
    # collide with an unrelated pre-existing file.
    return start.name or "project"