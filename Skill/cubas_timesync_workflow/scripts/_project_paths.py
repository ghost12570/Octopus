"""Resolve the active SARA project's root / Input / Output directories.

Scripts under this skill call these helpers so they can auto-discover
project-relative files (parameter Excel under Output/, target ARXML
under Input/, codegen _new.arxml, etc.) without depending on the SARA
framework injecting env vars.

Resolution order for every public helper:

  1. Environment variables ``SARA_PROJECT_INPUT_DIR`` /
     ``SARA_PROJECT_OUTPUT_DIR`` — still honoured when a future
     framework / CI pipeline sets them explicitly, and the most
     deterministic source in that case.
  2. Walk up from this file's location looking for the nearest
     ``config/projects.json``; read its ``active_project_id`` and
     return the matching project's ``path``.
  3. Return ``None`` so the caller can surface a "needs_*" action to
     the LLM instead of hard-erroring.

Kept strictly inside the skill folder (no imports from agent/...) so
the skill stays copy-pasteable into a Cursor / Claude workspace that
doesn't ship the SARA agent layer.
"""
from __future__ import annotations

import json
import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Optional

_log = logging.getLogger(__name__)


def _env_dir(var: str) -> Optional[Path]:
    raw = os.environ.get(var, "").strip()
    if not raw:
        return None
    p = Path(raw)
    return p if p.is_dir() else None


def _default_workspace_root(repo_root: Path) -> Path:
    sara_yaml = repo_root / "config" / "sara.yaml"
    if sara_yaml.is_file():
        for line in sara_yaml.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("workspace_root:"):
                val = stripped.split(":", 1)[1].strip().strip('"\'')
                p = Path(val)
                return p if p.is_absolute() else (repo_root / p).resolve()
    return (repo_root / "workspace").resolve()


def _scan_active_project_root(repo_root: Path, active_id: str) -> Optional[Path]:
    ws_root = _default_workspace_root(repo_root)
    if not ws_root.is_dir():
        return None
    for json_path in ws_root.glob("*/*/*/*/project.json"):
        try:
            meta = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if meta.get("id") == active_id:
            return json_path.parent.resolve()
    return None


@lru_cache(maxsize=1)
def active_project_root() -> Optional[Path]:
    """Return the active project's root directory, or None.

    Walks up from this file until it finds a directory containing
    ``config/projects.json``; that directory is treated as the SARA
    repo root.  From the manifest it reads ``active_project_id``, then
    resolves the project path by scanning ``workspace_root`` for a
    matching ``project.json`` (legacy ``projects[]`` entries in the
    manifest are still honoured as a fallback).
    """
    here = Path(__file__).resolve()
    for candidate in [here.parent, *here.parents]:
        manifest = candidate / "config" / "projects.json"
        if not manifest.is_file():
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except Exception as exc:  # pragma: no cover - malformed manifest
            _log.debug("projects.json unreadable at %s: %s", manifest, exc)
            return None
        active_id = (data.get("active_project_id") or "").strip()
        if not active_id:
            return None
        # ``candidate`` is the SARA repo root (the directory containing
        # config/projects.json).  We anchor relative project paths on it
        # so subprocesses with arbitrary cwd (e.g. SARA framework runs
        # skill scripts with cwd=<scripts>/) still resolve them right.
        repo_root = candidate
        scanned = _scan_active_project_root(repo_root, active_id)
        if scanned is not None:
            return scanned
        for proj in data.get("projects") or []:
            if proj.get("id") == active_id:
                path = (proj.get("path") or "").strip()
                if not path:
                    return None
                p = Path(path)
                if not p.is_absolute():
                    p = repo_root / p
                if p.is_dir():
                    return p.resolve()
                _log.debug(
                    "active project path not a dir: %s (resolved from %r)",
                    p, path,
                )
                return None
        return None
    return None


def project_input_dir() -> Optional[Path]:
    """Return ``<project>/Input`` if discoverable, else None."""
    envv = _env_dir("SARA_PROJECT_INPUT_DIR")
    if envv is not None:
        return envv
    root = active_project_root()
    if root is not None:
        candidate = root / "Input"
        if candidate.is_dir():
            return candidate
    return None


def project_output_dir() -> Optional[Path]:
    """Return ``<project>/Output`` if discoverable, else None.

    Unlike Input, Output may not exist yet — it gets created on first
    write.  We still return the canonical path so callers can mkdir
    on demand; only return None when the project root itself is
    unknown.
    """
    envv = _env_dir("SARA_PROJECT_OUTPUT_DIR")
    if envv is not None:
        return envv
    root = active_project_root()
    if root is not None:
        return root / "Output"
    return None