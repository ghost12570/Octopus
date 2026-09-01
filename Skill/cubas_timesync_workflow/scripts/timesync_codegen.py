#!/usr/bin/env python3
"""Top-level CLI for cubas_timesync_workflow — optional third stage: BSW codegen.

After ``timesync_apply.py`` produces the modified ARXML (same filename
as the source, written to ``<project>/Output/cubas_timesync_workflow/`` —
NOTES.md #38), this script:

  1. Backs up the original ARXML (``<arxml>.bak_YYYYMMDD-HHMMSS``).
  2. Overwrites the original ARXML with the freshly-applied modified
     copy.
  3. Invokes the skill-embedded ``bsw_codegen.cmd`` (headless AEEE Pro
     launcher) to regenerate BSW code.

Usage::

    python timesync_codegen.py \
        --arxml         <original/target ARXML absolute path> \
        --modified      <modified ARXML produced by timesync_apply> \
        --project-path  <PVER absolute path, passed as -p> \
        --variant       <VARIANT name, passed as -m> \
        [--mode {cdgb|bsw}] [--action {rebuild|build}] \
        [--no-backup] [--codegen-cmd <override cmd path>]

Output is streamed line-by-line to stdout (and to
``scripts/.timesync_codegen.log`` for web UI polling).  The final line is
a compact JSON summary for LLM consumption.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
DEFAULT_CODEGEN_CMD = SCRIPTS_DIR / "bsw_codegen.cmd"
LOG_FILE = SCRIPTS_DIR / ".timesync_codegen.log"


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _log(msg: str, log_fh=None) -> None:
    """Print to stdout and optionally tee to a log file handle."""
    print(msg, flush=True)
    if log_fh is not None:
        try:
            log_fh.write(msg + "\n")
            log_fh.flush()
        except Exception:
            pass


def _backup_arxml(arxml: Path, log_fh) -> Path:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = arxml.with_name(f"{arxml.name}.bak_{ts}")
    shutil.copy2(arxml, backup)
    _log(f"[backup] {arxml} -> {backup}", log_fh)
    return backup


def _replace_arxml(modified: Path, arxml: Path, log_fh) -> None:
    shutil.copy2(modified, arxml)
    _log(f"[replace] {modified} -> {arxml}", log_fh)


def _run_codegen(
    codegen_cmd: Path,
    project_path: Path,
    variant: str,
    mode: str,
    action: str,
    log_fh,
    recipes: Optional[str] = None,
) -> int:
    """Invoke bsw_codegen.cmd with the given mode/action and stream logs.

    When *recipes* is non-empty (e.g. ``"StbM_Validate,StbM_Generate"``)
    it's appended as ``-r <recipes>`` — AEEE Pro needs this to know
    which module-specific actions to run; without it the build either
    no-ops or attempts the full project rebuild (and fails on any
    unrelated module error).
    """
    cmd = (
        f'"{codegen_cmd}" -{mode} {action} '
        f'-p "{project_path}" -m {variant}'
    )
    if recipes:
        cmd += f' -r {recipes}'
    _log("-" * 60, log_fh)
    _log(f"[codegen] cmd: {cmd}", log_fh)
    _log(f"[codegen] cwd: {project_path}", log_fh)
    _log("-" * 60, log_fh)

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(project_path),
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
    except Exception as exc:
        _log(f"[codegen][ERROR] failed to start: {exc}", log_fh)
        return 1

    assert proc.stdout is not None
    try:
        for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            _log(line, log_fh)
        proc.wait(timeout=1800)
    except subprocess.TimeoutExpired:
        proc.kill()
        _log("[codegen][ERROR] timed out after 1800s", log_fh)
        return 124
    except Exception as exc:
        _log(f"[codegen][ERROR] stream failed: {exc}", log_fh)
        try:
            proc.kill()
        except Exception:
            pass
        return 1

    return int(proc.returncode or 0)


def _sara_project_root() -> Optional[Path]:
    """Return the active SARA project root, or None when unresolvable.

    Resolution is delegated to :mod:`_project_paths` (env vars → walk-up
    ``config/projects.json`` → None).  We never guess — no resolvable
    root means we have no place to cache persistent state.
    """
    from _project_paths import active_project_root
    return active_project_root()


# ─── Cache I/O ────────────────────────────────────────────────────────────
#
# We persist two things per SARA project so the user only has to answer
# "what's the CUBAS PVER?" and "which AEEE variant?" once:
#
#   - ``.sara_timesync_config.json``  (new, preferred): JSON with
#     ``pver_path`` and ``variant`` keys.
#   - ``.sara_timesync_pver``         (legacy, pver-only plain-text;
#     still read for back-compat; any write also upgrades the project
#     to the JSON file).
#
# Kept as dotfiles under ``<SARA_project>/`` — stay out of ``Input/``
# and ``Output/`` so users don't see them in the SARA file picker.

def _config_path(sara_project_root: Optional[Path]) -> Optional[Path]:
    return sara_project_root / ".sara_timesync_config.json" if sara_project_root else None


def _legacy_pver_path(sara_project_root: Optional[Path]) -> Optional[Path]:
    return sara_project_root / ".sara_timesync_pver" if sara_project_root else None


def _load_config(sara_project_root: Optional[Path]) -> dict:
    """Return the cached ``{pver_path, variant}`` dict (may be partial).

    Reads the JSON file when present, otherwise falls back to the legacy
    plain-text ``.sara_timesync_pver`` for ``pver_path`` alone.  Never
    raises — returns ``{}`` on any error.
    """
    out: dict = {}
    cfg = _config_path(sara_project_root)
    if cfg and cfg.is_file():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                out.update({k: v for k, v in data.items() if v})
        except Exception:
            pass
    if "pver_path" not in out:
        legacy = _legacy_pver_path(sara_project_root)
        if legacy and legacy.is_file():
            try:
                txt = legacy.read_text(encoding="utf-8").strip()
                if txt:
                    out["pver_path"] = txt
            except Exception:
                pass
    return out


def _save_config(sara_project_root: Optional[Path], pver_path: Path, variant: str) -> Optional[Path]:
    """Persist ``pver_path`` + ``variant`` to the JSON config.  Returns
    the path written (or None if no SARA project root)."""
    cfg = _config_path(sara_project_root)
    if cfg is None:
        return None
    try:
        cfg.parent.mkdir(parents=True, exist_ok=True)
        payload = {"pver_path": str(pver_path), "variant": variant}
        cfg.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception as exc:
        logging.getLogger("timesync").warning("Failed to write %s: %s", cfg, exc)
        return None
    return cfg


def _resolve_pver(
    explicit: Optional[str], sara_project_root: Optional[Path],
) -> tuple[Optional[Path], str]:
    """Decide which PVER path to use and where it came from.

    Returns ``(path_or_None, source)`` where *source* is one of
    ``"arg"`` (explicit --project-path), ``"cache"`` (loaded from the
    project config), or ``"missing"`` (need to ask user).
    """
    if explicit:
        return Path(explicit).expanduser().resolve(), "arg"
    cached = _load_config(sara_project_root).get("pver_path")
    if cached:
        return Path(cached).expanduser().resolve(), "cache"
    return None, "missing"


def _resolve_variant(explicit: Optional[str], sara_project_root: Optional[Path]) -> tuple[Optional[str], str]:
    """Like :func:`_resolve_pver` but for the variant name."""
    if explicit:
        return explicit, "arg"
    cached = _load_config(sara_project_root).get("variant")
    if cached:
        return cached, "cache"
    return None, "missing"


def _normalise_pver(pver: Path) -> Path:
    """If *pver* is a repo root (contains ``config/cubas/AEEE_mic_*``),
    descend into the AEEE workspace — that's what ``bsw_codegen.cmd``'s
    ``-p`` actually wants.  A path that already *is* an AEEE workspace
    (contains ``_metadata/mic/variants.mic``) is returned untouched.

    Falls back to returning the input as-is for anything we can't
    classify — the user is free to pass a non-standard layout.
    """
    try:
        # Already AEEE workspace? Its _metadata is a direct child.
        if (pver / "_metadata" / "mic" / "variants.mic").is_file():
            return pver
        # Repo root → walk one layer under config/cubas looking for the
        # AEEE workspace dir.
        candidates = sorted((pver / "config" / "cubas").glob("*"))
        for c in candidates:
            if c.is_dir() and (c / "_metadata" / "mic" / "variants.mic").is_file():
                return c.resolve()
    except Exception:
        pass
    return pver


_MODULE_CANONICAL = {"stbm": "StbM", "cantsyn": "CanTSyn"}


# ── PVER target ARXML resolution (NOTES.md #31, 2026-05-14) ────────────────
#
# AEEE Pro reads its EcucValues ARXML from inside the PVER project tree
# (e.g. ``<pver>/ecucvalue_files/cubas_Config/StbM_Cfg/cfg/base/...``),
# **not** from SARA's ``<project>/Input/`` directory. Earlier versions
# of this script blindly wrote ``modified`` over ``Input/<Module>_EcucValues.arxml``,
# which had two bad consequences:
#
#   1. Violated the "SARA Input is immutable" principle — every codegen
#      run mutated user-curated baseline copies and produced
#      ``.bak_<ts>`` siblings inside Input/.
#   2. Had **zero effect on the actual codegen** because AEEE Pro never
#      reads from SARA Input. The user's previous successful codegen
#      runs were silently using whatever was already in PVER, with the
#      Input write being pure overhead.
#
# The fix: parse ``<pver>/_metadata/mic/variants.mic`` to discover the
# ARXML files actually wired into the requested variant, filter by
# canonical module filename, return the unique file that exists on
# disk, and write into THAT path. SARA Input stays untouched.
#
# Module → canonical PVER filename mapping. Note CanTSyn lives under
# ``StbM_Cfg/`` and is named ``StbM_CanTSync_EcucValues.arxml`` (note
# the trailing ``c`` — different from SARA Input's ``CanTSyn_*`` name).
# The ``_slave.arxml`` sibling is intentionally excluded: ECUs declared
# as Master only (the common ZEEKR / BAIC case) wire only the master
# file in mic. Slave-only / dual-role variants would need a flag.
_MODULE_TO_PVER_FILENAME = {
    "stbm": "StbM_EcucValues.arxml",
    "cantsyn": "StbM_CanTSync_EcucValues.arxml",
}

# Match lines like:
#   item:ecucvalue_files/cubas_Config/.../X_EcucValues.arxml = [true]
#   item:ecucvalue_files/.../Y.arxml = [VS_AUTOSAR_VERSION==45]
# The first capture is the relative path; the second is the condition
# expression we filter on (currently ``true`` only — future-proofed for
# AUTOSAR-version-gated entries if a project ever needs them).
_MIC_ITEM_RE = re.compile(
    r'^item:(\S+\.arxml)\s*=\s*\[([^\]]+)\]\s*$'
)


def _parse_mic_arxml_items(mic_path: Path, variant: str) -> list[str]:
    """Return ARXML relative paths enabled for *variant* in *mic_path*.

    Combines the unconditional ``[common]`` section with the
    variant-specific ``[conf:<variant>]`` section, keeping only items
    whose condition is the literal ``true`` token. Conditional items
    (e.g. ``[VS_AUTOSAR_VERSION==45]``) are skipped — we don't have
    enough context to evaluate them and the codegen-target lookup
    only needs the always-on entries.

    The returned list preserves source order and may contain duplicates
    (caller dedups during candidate filtering).
    """
    if not mic_path.is_file():
        return []
    try:
        text = mic_path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        logging.getLogger("timesync").warning(
            "Could not read variants.mic at %s: %s", mic_path, exc,
        )
        return []
    sections: dict[str, list[str]] = {}
    current: Optional[str] = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            current = stripped[1:-1].strip()
            sections.setdefault(current, [])
            continue
        if current is None:
            continue
        sections[current].append(stripped)
    out: list[str] = []
    for section_name in ("common", f"conf:{variant}"):
        for line in sections.get(section_name, []):
            m = _MIC_ITEM_RE.match(line)
            if not m:
                continue
            rel, cond = m.group(1), m.group(2).strip()
            if cond == "true":
                out.append(rel)
    return out


def _resolve_pver_target_arxml(
    pver_path: Path, variant: str, module: str,
) -> tuple[Optional[Path], Optional[str]]:
    """Locate the AEEE-Pro-readable ARXML inside *pver_path* for the
    given (*variant*, *module*) tuple.

    Returns ``(absolute_path, None)`` on success or ``(None, error_msg)``
    when the lookup is ambiguous / nothing matches. The caller is
    expected to surface ``error_msg`` via the existing ``[ACTION
    REQUIRED]`` envelope path.

    Resolution algorithm:
      1. Read ``<pver>/_metadata/mic/variants.mic`` for the items
         enabled by *variant* + ``[common]`` (see ``_parse_mic_arxml_items``).
      2. Filter to entries whose basename equals
         ``_MODULE_TO_PVER_FILENAME[module]``.
      3. Resolve each surviving entry to ``<pver>/<rel>``.
      4. Drop entries that don't exist on disk (mic occasionally lists
         files that aren't materialised for every variant).
      5. Require exactly one survivor. Zero → "not found" error;
         multiple → "ambiguous" error so the user must disambiguate
         via ``--arxml``.
    """
    mic = pver_path / "_metadata" / "mic" / "variants.mic"
    if not mic.is_file():
        return None, (
            f"无法解析 PVER 内 ARXML 路径：variants.mic 不存在 ({mic})。"
            "请确认 --project-path 指向真正的 AEEE workspace 目录。"
        )
    target_filename = _MODULE_TO_PVER_FILENAME.get(module.lower())
    if target_filename is None:
        return None, f"未知模块：{module}（仅支持 stbm / cantsyn）。"
    rel_paths = _parse_mic_arxml_items(mic, variant)
    candidates = [
        (pver_path / rel).resolve()
        for rel in rel_paths
        if Path(rel).name == target_filename
    ]
    # Dedup while preserving order — mic can list the same item under
    # both [common] and [conf:variant].
    seen: set[Path] = set()
    deduped: list[Path] = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            deduped.append(c)
    existing = [p for p in deduped if p.is_file()]
    if not existing:
        return None, (
            f"variants.mic 里 variant '{variant}' 启用的 {len(deduped)} 个 "
            f"{target_filename} 候选都不实际存在：{[str(p) for p in deduped] or '(空)'}. "
            "请显式传 --arxml <PVER 内 ARXML 绝对路径>。"
        )
    if len(existing) > 1:
        return None, (
            f"variants.mic 里 variant '{variant}' 启用了多份 {target_filename}："
            f"{[str(p) for p in existing]}. "
            "请显式传 --arxml <绝对路径> 指定要写入的那一份。"
        )
    return existing[0], None


def _detect_module(*paths: Optional[Path]) -> Optional[str]:
    for p in paths:
        if p is None:
            continue
        n = p.name.lower()
        if "stbm" in n:
            return "stbm"
        if "cantsyn" in n:
            return "cantsyn"
    return None


def _autodiscover_paths(
    module: Optional[str],
    arxml: Optional[str],
    modified: Optional[str],
) -> tuple[Optional[Path], Optional[Path], Optional[str], Optional[str]]:
    """Resolve (arxml, modified, module, error_msg).

    Pre-2026-05-14 this also auto-derived ``arxml`` from
    ``$SARA_PROJECT_INPUT_DIR/<Module>_EcucValues.arxml``. That
    behaviour was retired (NOTES.md #31) because SARA Input is the
    user's immutable baseline snapshot — codegen must instead write
    into the PVER-internal ARXML resolved by
    :func:`_resolve_pver_target_arxml`. The ``arxml`` argument here
    is either an explicit ``--arxml`` from the caller or the
    PVER-resolved path injected by ``main()`` after PVER + variant
    are known.

    ``modified`` still falls back to
    ``$SARA_PROJECT_OUTPUT_DIR/cubas_timesync_workflow/<Module>_EcucValues.arxml``
    (the apply stage's standard output location since NOTES.md #38 — the
    legacy ``_new.arxml`` name is still recognised by the discovery
    helper for back-compat). When ``modified`` is omitted and the SARA
    project Output dir is unresolvable, return a
    human-readable error for the caller's ``[ACTION REQUIRED]`` path.
    """
    from _project_paths import project_output_dir

    arxml_p = Path(arxml).resolve() if arxml else None
    modified_p = Path(modified).resolve() if modified else None

    mod = module or _detect_module(arxml_p, modified_p)

    out_dir = project_output_dir()

    if modified_p is None:
        if mod is None:
            return arxml_p, None, None, (
                "无法确定模块。请加 --module stbm 或 --module cantsyn。"
            )
        if out_dir is None:
            return arxml_p, None, mod, (
                "无法定位当前 SARA 项目的 Output 目录。"
                "请显式传 --modified <ARXML 绝对路径>。"
            )
        modified_p = _discover_modified_arxml(out_dir, mod)

    return arxml_p, modified_p, mod, None


# Module → filename tokens accepted in modified-ARXML discovery. CanTSyn
# is matched by both ``cantsyn`` and ``cantsync`` because the user-facing
# source ARXML is sometimes named ``CanTSync_EcucValues.arxml`` (with
# the trailing ``c``, mirroring the PVER convention) and apply keeps the
# source filename verbatim. ``stbm`` accepts any ``stbm``-prefixed file.
_MODULE_NEW_TOKENS = {
    "stbm": ("stbm",),
    "cantsyn": ("cantsyn", "cantsync"),
}


def _discover_modified_arxml(out_dir: Path, module: str) -> Path:
    """Locate the modified ARXML produced by ``timesync_apply.py``.

    Apply preserves the source ARXML's filename verbatim and writes it
    into ``<project>/Output/cubas_timesync_workflow/`` (NOTES.md #38 — the
    ``_new`` suffix was retired so the filename matches what the user
    sees in their source tree). The canonical module label may be
    ``CanTSyn`` while the source file is named ``CanTSync_EcucValues
    .arxml``, so the discovery fans out:

    1. Try the canonical exact name first (back-compat with projects
       whose source ARXML is literally ``<Module>_EcucValues.arxml``).
    2. Try the legacy ``<Module>_EcucValues_new.arxml`` next so older
       output trees still work without re-running apply.
    3. Glob ``*.arxml`` (modulo the ``~$`` lock-file filter) inside
       ``Output/cubas_timesync_workflow/`` and pick the newest one whose
       lower-cased name contains one of the module's accepted tokens.
       Avoids ``CanTSync`` matches when the caller asked for ``stbm``.
    4. Fall back to the canonical path so the caller can produce a
       clear ``[ACTION REQUIRED]`` message when nothing matches.
    """
    base = out_dir / "cubas_timesync_workflow"
    canonical = (base / f"{_MODULE_CANONICAL[module]}_EcucValues.arxml").resolve()
    if canonical.is_file():
        return canonical
    legacy = (base / f"{_MODULE_CANONICAL[module]}_EcucValues_new.arxml").resolve()
    if legacy.is_file():
        return legacy
    if not base.is_dir():
        return canonical

    tokens = _MODULE_NEW_TOKENS.get(module, (module,))
    fresh: list[Path] = []
    legacy_matches: list[Path] = []
    for p in base.glob("*.arxml"):
        if p.name.startswith("~$"):
            continue
        low = p.name.lower()
        if not any(t in low for t in tokens):
            continue
        # CanTSyn ↔ Stbm: avoid CanTSync hits leaking into Stbm bucket.
        if module == "stbm" and "cantsyn" in low:
            continue
        if "_new.arxml" in low:
            legacy_matches.append(p)
        else:
            fresh.append(p)
    pool = fresh if fresh else legacy_matches
    if not pool:
        return canonical
    pool.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return pool[0].resolve()


def _parse_module_list(raw: Optional[str]) -> list[str]:
    """Turn ``--module`` value into a list of canonical module keys.

    Accepts ``None`` (→ ``[]``), ``"stbm"`` / ``"cantsyn"``, ``"all"``
    (→ both), or a comma-separated list like ``"stbm,cantsyn"``.
    """
    if not raw:
        return []
    normalised = raw.strip().lower()
    if normalised in {"all", "both"}:
        return ["stbm", "cantsyn"]
    parts: list[str] = []
    for token in normalised.split(","):
        token = token.strip()
        if not token:
            continue
        if token not in _MODULE_CANONICAL:
            raise SystemExit(
                f"Invalid --module value: {token!r} "
                f"(expected one of: stbm / cantsyn / all / "
                f"'stbm,cantsyn'). Got: {raw!r}"
            )
        parts.append(token)
    # Deduplicate while preserving order.
    seen: set[str] = set()
    return [p for p in parts if not (p in seen or seen.add(p))]


def _run_multi_modules(modules: list[str], args: argparse.Namespace) -> int:
    """Dispatch codegen for each module in a child subprocess.

    Streams each child's stdout to the parent's stdout live, then emits a
    final aggregate ``===== FINAL STATUS =====`` + JSON summary so the
    framework + SKILL.md's "last-FINAL-STATUS-wins" rule gives the LLM a
    correct combined result without extra parsing.

    Returns the parent process exit code (0 if all modules succeeded, 1
    otherwise).
    """
    import subprocess

    self_path = Path(__file__).resolve()

    # Arguments we forward as-is (excluding --module / --arxml / --modified
    # which are per-module, and --codegen-cmd which is a path override).
    forward_scalar = {
        "project_path": "--project-path",
        "variant": "--variant",
        "recipes": "--recipes",
        "codegen_cmd": "--codegen-cmd",
        "mode": "--mode",
        "action": "--action",
    }
    forward_flags = {
        "save": "--save",
        "save_pver": "--save-pver",
        "no_backup": "--no-backup",
    }

    per_results: list[dict] = []
    any_failed = False

    for idx, mod in enumerate(modules, start=1):
        header = (
            f"\n===== [{idx}/{len(modules)}] Dispatching "
            f"{_MODULE_CANONICAL[mod]} codegen =====\n"
        )
        print(header, flush=True)

        cmd = [sys.executable, str(self_path), "--module", mod]
        for attr, flag_name in forward_scalar.items():
            val = getattr(args, attr, None)
            if val:
                cmd.extend([flag_name, str(val)])
        for attr, flag_name in forward_flags.items():
            if getattr(args, attr, False):
                cmd.append(flag_name)

        # Inherit env so SARA_PROJECT_*_DIR propagate unchanged.
        rc = subprocess.call(cmd)
        per_results.append({"module": mod, "exit_code": rc})
        if rc != 0:
            any_failed = True

    sym = "✗" if any_failed else "✓"
    verb = "FAILED" if any_failed else "SUCCESS"
    names = ", ".join(_MODULE_CANONICAL[m] for m in modules)
    summary_line = (
        f"{sym} Multi-module codegen {verb} — modules: {names} "
        f"({sum(1 for r in per_results if r['exit_code'] == 0)}/"
        f"{len(per_results)} succeeded)"
    )
    # Mirror the FINAL STATUS banner into the on-disk log file too so
    # the front-end ``BuildLogPanel`` can detect the terminal marker
    # and flip its status row to "✓ Build 完成" / "✗ Build 失败"
    # (NOTES.md #38 part 5). ``print`` alone only reaches stdout.
    final_block = (
        "\n===== FINAL STATUS =====\n"
        f"{summary_line}\n"
        "========================\n"
    )
    try:
        with LOG_FILE.open("a", encoding="utf-8") as _log_fh:
            _log_fh.write(final_block)
    except Exception:
        pass
    print(final_block, end="")
    print(json.dumps({
        "success": not any_failed,
        "module": "multi",
        "modules": modules,
        "per_module": per_results,
        "summary_line": summary_line,
    }, ensure_ascii=False))
    return 1 if any_failed else 0


_MODULE_RECIPES = {
    "stbm":    "StbM_Validate,StbM_Generate",
    "cantsyn": "CanTSynValidator,CanTSynGenerator",
}


def _guess_recipes(
    arxml: Path,
    modified: Path,
    module: Optional[str] = None,
) -> Optional[str]:
    """Pick the right ``-r`` recipes for the requested codegen.

    *module* (when known) is **always** authoritative: a SARA caller
    that already passed ``--module cantsyn`` must drive the CanTSyn
    action chain, even when the ARXML filename starts with ``StbM_``
    (which is the case in this PVER — CanTSyn's ECUC values live in
    ``StbM_CanTSync_EcucValues.arxml`` because the AUTOSAR convention
    co-locates the time-base files under ``StbM_Cfg/``). Without this
    guard, the filename-token loop below picks ``stbm`` first and
    silently runs ``StbM_Validate,StbM_Generate`` instead of the
    CanTSyn recipes — AEEE Pro happily exits 0 having generated 500
    StbM C/H files but **zero CanTSyn artefacts** (NOTES.md #38 part 4).

    *module* falls back to filename-token sniffing when ``None``,
    keeping back-compat with callers that drive codegen by ARXML alone.

    NOTE: recipe naming is **not** standard across AUTOSAR BSW
    modules — each module's BAMF (Build Action Manifest) defines
    its own action IDs.  The table below was verified against the
    user's ``AEEE_mic_J6e`` PVER by reading every ``*_BAMF.arxml``.
    If a future PVER uses different names, override via ``--recipes``
    or extend ``_MODULE_RECIPES``.

    - StbM  uses oAW template naming (``_Validate`` / ``_Generate``)
    - CanTSyn uses Java-class naming (``Validator`` / ``Generator``,
      no underscore) because its generator is implemented in Java
      under ``cubas/CanStack/CanTSyn/src-java/cantsyn/``.
    """
    if module:
        explicit = _MODULE_RECIPES.get(module.lower())
        if explicit:
            return explicit
    for p in (modified, arxml):
        name = p.name.lower()
        # CanTSyn check goes FIRST so co-located files like
        # ``StbM_CanTSync_EcucValues.arxml`` (which contain BOTH
        # ``stbm`` and ``cantsync`` substrings) resolve correctly
        # when ``module`` happens to be omitted.
        if "cantsync" in name or "cantsyn" in name:
            return _MODULE_RECIPES["cantsyn"]
        if "stbm" in name:
            return _MODULE_RECIPES["stbm"]
    return None


def _tail_log(n: int = 30) -> list[str]:
    """Return the last *n* non-empty lines of the log file (best-effort)."""
    try:
        lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        return [ln for ln in lines if ln.strip()][-n:]
    except Exception:
        return []


def main() -> None:
    _setup_logging()
    # Windows default stdout is cp1252 and chokes on Chinese in messages
    # like ``action_required`` hints.  Reconfigure to UTF-8 so the JSON
    # payload is always serialisable regardless of terminal locale.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        prog="timesync_codegen.py",
        description=(
            "Replace the original ARXML with the freshly-applied modified "
            "version and trigger a headless AEEE Pro BSW codegen."
        ),
    )
    parser.add_argument(
        "--module", default=None,
        help=(
            "Target TimeSync module. Accepts: 'stbm' / 'cantsyn' / "
            "'both' (recommended) / 'stbm,cantsyn' / 'all' (alias of "
            "'both', kept for compatibility but discouraged — 'all' "
            "reads as 'every BSW module in the AEEE project' which is "
            "NOT what this flag does; it still only covers StbM + "
            "CanTSyn). When a list is given, the script dispatches each "
            "module sequentially in a child subprocess — that way the "
            "LLM only needs ONE tool call even if the user asks for "
            "both modules at once. When set (and --arxml / --modified "
            "are omitted), the script auto-discovers the canonical "
            "paths under $SARA_PROJECT_INPUT_DIR / $SARA_PROJECT_OUTPUT_DIR."
        ),
    )
    parser.add_argument(
        "--arxml", "-a", default=None,
        help=(
            "Original/target ARXML absolute path (the file that was fed "
            "into timesync_apply.py as --arxml). If omitted, defaults to "
            "$SARA_PROJECT_INPUT_DIR/<Module>_EcucValues.arxml."
        ),
    )
    parser.add_argument(
        "--modified", "-M", default=None,
        help=(
            "The ARXML produced by timesync_apply.py. If omitted, "
            "defaults to $SARA_PROJECT_OUTPUT_DIR/cubas_timesync_workflow/"
            "<Module>_EcucValues.arxml (auto-discovery falls back to the "
            "legacy ``_new.arxml`` name for older Output trees)."
        ),
    )
    parser.add_argument(
        "--project-path", "-p", default=None,
        help=(
            "CUBAS/AEEE PVER absolute path (what bsw_codegen.cmd's -p "
            "expects). Optional on subsequent runs — if omitted, we read "
            "it from ``<SARA_project>/.sara_timesync_config.json`` where "
            "it was cached the first time the user told us.  See --save."
        ),
    )
    parser.add_argument(
        "--variant", "-m", default=None,
        help=(
            "Variant name from ``variants.mic`` (e.g. ``Zeekr_CC1E``). "
            "Optional on subsequent runs — if omitted, read from the "
            "same cache as --project-path.  Use --save to persist."
        ),
    )
    parser.add_argument(
        "--save", action="store_true",
        help=(
            "Persist --project-path + --variant into "
            "``<SARA_project>/.sara_timesync_config.json`` so future "
            "timesync_codegen.py calls against this SARA project can "
            "omit both.  Only has an effect when BOTH --project-path and "
            "--variant are explicitly given in the same invocation."
        ),
    )
    parser.add_argument(
        "--save-pver", action="store_true",
        help="Deprecated alias for --save (kept for backwards compatibility).",
    )
    parser.add_argument(
        "--mode", choices=["cdgb", "bsw"], default="cdgb",
        help="Codegen mode flag. Default: cdgb (full BSW + compile + link).",
    )
    parser.add_argument(
        "--action", choices=["rebuild", "build"], default="rebuild",
        help="Build action passed after the mode flag. Default: rebuild.",
    )
    parser.add_argument(
        "--recipes", "-r", default=None,
        help=(
            "Comma-separated list of recipes to run (e.g. "
            "``StbM_Validate,StbM_Generate`` or "
            "``CanTSyn_Validate,CanTSyn_Generate``).  Passed to "
            "bsw_codegen.cmd as -r.  When omitted, we auto-pick based on "
            "the ARXML filename (``StbM*`` → StbM recipes, "
            "``CanTSyn*`` → CanTSyn recipes).  AEEE Pro needs -r to know "
            "which module-level actions to run; without it the project "
            "rebuild typically no-ops or fails on unrelated modules."
        ),
    )
    parser.add_argument(
        "--no-backup", action="store_true",
        help="Skip backing up the original ARXML (default: backup is made).",
    )
    parser.add_argument(
        "--codegen-cmd", default=None,
        help=f"Override bsw_codegen.cmd path (default: {DEFAULT_CODEGEN_CMD}).",
    )

    args = parser.parse_args()

    # Multi-module dispatch: when the user (or LLM) passes
    # ``--module all`` or ``--module stbm,cantsyn``, recursively invoke
    # this very script once per module.  That way the LLM only sends
    # ONE tool call for "generate stbm and cantsyn codegen" — no second
    # round-trip required, which the local model frequently forgets.
    modules_requested = _parse_module_list(args.module)
    if len(modules_requested) > 1:
        sys.exit(_run_multi_modules(modules_requested, args))

    codegen_cmd = Path(args.codegen_cmd).resolve() if args.codegen_cmd else DEFAULT_CODEGEN_CMD

    # Resolve the SARA project root (one level above Input/) so we know
    # where to persist / read the cached config.  Falls back to None
    # when running outside the SARA framework.
    sara_project_root = _sara_project_root()
    cfg_path = _config_path(sara_project_root)

    # Figure out the effective --project-path: explicit arg > cache.
    # NOTES.md #31 (2026-05-14): PVER + variant must be resolved
    # BEFORE the ARXML target lookup, because codegen now reads the
    # canonical ARXML location from ``<pver>/_metadata/mic/variants.mic``
    # (only the user / cache knows where the PVER actually is).
    project_path, pver_source = _resolve_pver(args.project_path, sara_project_root)
    if project_path is not None:
        project_path = _normalise_pver(project_path)

    # Figure out the effective --variant: explicit arg > cache > missing.
    variant, variant_source = _resolve_variant(args.variant, sara_project_root)

    # --- Special case 1: missing PVER ------------------------------------
    # Missing PVER / variant are *user-input gaps*, not hard errors.
    # Framework routes success=false tool results into ``error_handler``
    # which just describes the failure — the LLM never gets to ask the
    # user for the missing piece.  By reporting success=true + a
    # needs_* flag here, the framework hands the ``message`` straight
    # back to the chat turn, where SKILL.md tells the LLM to prompt.
    if project_path is None:
        human_msg = (
            "需要 CUBAS PVER 绝对路径才能生成代码。请向用户询问本项目的 "
            "PVER 目录绝对路径（例如 D:\\workspace\\ZEEKR_CC1E_apl\\pver\\"
            "），并在下一次调用时加 --project-path <路径>。若该 SARA 项目"
            "是第一次配置 codegen，请在调用里同时加 --variant <AEEE 里的真实"
            " variant 名> --save，一次性把两项都保存下来，以后自动用。"
        )
        payload = {
            "success": True,
            "needs_pver": True,
            "message": human_msg,
            "config_path": str(cfg_path) if cfg_path else None,
            "action_required": "prompt_user_for_pver",
        }
        print(f"\n[ACTION REQUIRED] {human_msg}\n")
        print(json.dumps(payload, ensure_ascii=False))
        sys.exit(0)

    # --- Special case 2: missing variant --------------------------------
    if variant is None:
        human_msg = (
            "需要 variant 名称才能生成代码（示例：Zeekr_CC1E）。"
            "**严禁**猜测或用车型简称（CC1E）——AEEE 里真实 variant 是带"
            "OEM 前缀的 key。请先调 timesync_list_variants.py --pver <PVER> "
            "让用户从 variants.mic 里选一个，然后重新调用本脚本加 "
            "--variant <用户选的名字> --save。--save 会同时把 PVER + variant "
            "持久化到项目配置，以后自动用。"
        )
        payload = {
            "success": True,
            "needs_variant": True,
            "message": human_msg,
            "project_path": str(project_path),
            "config_path": str(cfg_path) if cfg_path else None,
            "action_required": "list_variants_and_prompt",
        }
        print(f"\n[ACTION REQUIRED] {human_msg}\n")
        print(json.dumps(payload, ensure_ascii=False))
        sys.exit(0)

    # --- PVER target ARXML resolution (NOTES.md #31, 2026-05-14) ---------
    # AEEE Pro reads its EcucValues ARXML from a fixed location inside
    # the PVER tree, NOT from SARA Input. We parse variants.mic for
    # the variant-specific ARXML wired in, filter by canonical module
    # filename, and require exactly one existing match.
    #
    # Explicit ``--arxml`` from the caller short-circuits this lookup
    # (power-user / regression-testing escape hatch). When omitted,
    # the user's intent is "use the canonical PVER target for this
    # variant", which we resolve here.
    explicit_arxml: Optional[str] = args.arxml
    pver_arxml_source = "arg" if explicit_arxml else "pver_mic"
    if explicit_arxml is None:
        # Need a module to know which canonical filename to look up.
        # Fall back to filename-based detection on --modified for the
        # case where the user passed --modified but not --module.
        modified_p = Path(args.modified).resolve() if args.modified else None
        mod_for_lookup = args.module or _detect_module(modified_p)
        if mod_for_lookup is None:
            human_msg = (
                "无法确定模块。请加 --module stbm 或 --module cantsyn。"
                "（PVER 内 ARXML 路径根据模块名查 variants.mic 推导。）"
            )
            payload = {
                "success": True,
                "needs_module": True,
                "message": human_msg,
                "action_required": "prompt_user_for_module",
            }
            print(f"\n[ACTION REQUIRED] {human_msg}\n")
            print(json.dumps(payload, ensure_ascii=False))
            sys.exit(0)
        resolved_arxml, mic_err = _resolve_pver_target_arxml(
            project_path, variant, mod_for_lookup,
        )
        if mic_err is not None:
            payload = {
                "success": True,
                "needs_paths": True,
                "message": mic_err,
                "action_required": "prompt_user_for_arxml",
                "project_path": str(project_path),
                "variant": variant,
                "module": mod_for_lookup,
            }
            print(f"\n[ACTION REQUIRED] {mic_err}\n")
            print(json.dumps(payload, ensure_ascii=False))
            sys.exit(0)
        explicit_arxml = str(resolved_arxml)

    arxml, modified, resolved_module, auto_err = _autodiscover_paths(
        args.module, explicit_arxml, args.modified,
    )
    if auto_err is not None:
        payload = {
            "success": True,
            "needs_paths": True,
            "message": auto_err,
            "action_required": "prompt_user_for_paths",
        }
        print(f"\n[ACTION REQUIRED] {auto_err}\n")
        print(json.dumps(payload, ensure_ascii=False))
        sys.exit(0)

    # --- Special case 3: modified ARXML missing → apply hasn't run yet ----
    # Not a hard error — it's a workflow gap the LLM should ask the user
    # to fill (run timesync_apply first), same UX as missing PVER/variant.
    if not modified.is_file():
        canon = _MODULE_CANONICAL.get(resolved_module or "", "<Module>")
        human_msg = (
            f"找不到 {canon} 的 modified ARXML（{modified.name}）。codegen 依赖 "
            f"apply 先产出的 <Module>_EcucValues.arxml。请先跑 "
            f"`timesync_apply.py --module {resolved_module or '<stbm|cantsyn>'}` "
            f"生成 ARXML，再重试 codegen。"
        )
        payload = {
            "success": True,
            "needs_apply": True,
            "message": human_msg,
            "expected_modified": str(modified),
            "module": resolved_module,
            "action_required": "run_timesync_apply_first",
        }
        print(f"\n[ACTION REQUIRED] {human_msg}\n")
        print(json.dumps(payload, ensure_ascii=False))
        sys.exit(0)

    # Hard validation errors — these are genuinely broken calls.
    errors: list[str] = []
    if not arxml.exists():
        errors.append(f"--arxml not found: {arxml}")
    if not project_path.is_dir():
        errors.append(f"--project-path not a directory: {project_path}")
    if not codegen_cmd.is_file():
        errors.append(f"bsw_codegen.cmd not found: {codegen_cmd}")

    if errors:
        for e in errors:
            print(f"[ERROR] {e}", file=sys.stderr, flush=True)
        payload = {
            "success": False,
            "errors": errors,
            "config_path": str(cfg_path) if cfg_path else None,
        }
        print(json.dumps(payload, ensure_ascii=False))
        sys.exit(2)

    # Persist pver+variant so future calls against this SARA project
    # don't need to re-provide them.  ``--save-pver`` is kept as an alias
    # for backwards compatibility.
    save_requested = bool(args.save or args.save_pver)
    saved_to: Optional[Path] = None
    if save_requested and args.project_path and args.variant:
        saved_to = _save_config(sara_project_root, project_path, variant)

    # Fresh log per run (truncate).
    try:
        LOG_FILE.write_text("", encoding="utf-8")
    except Exception:
        pass

    backup_path: Path | None = None
    # Typical CDGB output root under a Bosch AEEE Pro / CUBAS project —
    # mirrors the convention used by the cubas_mem_nvm_config skill's
    # AutoCDGB.bat (writes into config/cubas/_builds/<variant>/_out/).
    # ``project_path`` at this point is the normalised AEEE workspace
    # (see ``_normalise_pver``).  The CDGB ``_builds`` tree is written
    # next to that workspace, i.e. directly under ``config/cubas/``.
    # ``project_path`` at this point is the AEEE workspace (post-
    # ``_normalise_pver``).  CDGB writes its ``_builds`` tree *inside*
    # that workspace — a directory like
    # ``<pver>\_builds\<variant>\_out\`` holds the final C/H/arxml
    # artefacts (verified empirically against the Bosch Zeekr PVER).
    expected_output_dir = project_path / "_builds" / variant / "_out"
    recipes = args.recipes or _guess_recipes(arxml, modified, resolved_module)
    summary: dict = {
        "success": False,
        "arxml": str(arxml),
        "arxml_source": pver_arxml_source,  # "arg" | "pver_mic"
        "modified_source": str(modified),
        "project_path": str(project_path),
        "pver_source": pver_source,         # "arg" | "cache"
        "variant": variant,
        "variant_source": variant_source,   # "arg" | "cache"
        "config_saved_to": str(saved_to) if saved_to else None,
        "mode": args.mode,
        "action": args.action,
        "recipes": recipes,
        "backup_path": None,
        "codegen_exit_code": None,
        "codegen_cmd": str(codegen_cmd),
        # Filled in later — where the generated code actually landed.
        "codegen_output_dir": str(expected_output_dir),
        "codegen_output_files": [],
    }

    with LOG_FILE.open("a", encoding="utf-8") as log_fh:
        _log(f"[start] timesync_codegen @ {datetime.now().isoformat(timespec='seconds')}", log_fh)
        _log(f"[info] arxml         = {arxml} ({pver_arxml_source})", log_fh)
        _log(f"[info] modified      = {modified}", log_fh)
        _log(f"[info] project_path  = {project_path} ({pver_source})", log_fh)
        _log(f"[info] variant       = {variant} ({variant_source})", log_fh)
        _log(f"[info] mode/action   = -{args.mode} {args.action}", log_fh)
        _log(f"[info] recipes       = {recipes or '(none)'}", log_fh)
        _log(f"[info] codegen_cmd   = {codegen_cmd}", log_fh)
        if saved_to:
            _log(f"[info] config saved  = {saved_to}", log_fh)
        # NOTES.md #31 (2026-05-14): explicit reminder so the user
        # knows backup + replace happen at the PVER ARXML location,
        # not at SARA Input. SARA Input remains the immutable
        # baseline snapshot the extract / apply / modify stages read.
        _log(
            "[info] target policy = SARA Input is read-only; backup + "
            "replace target the PVER ARXML above.",
            log_fh,
        )

        try:
            if not args.no_backup and arxml.is_file():
                backup_path = _backup_arxml(arxml, log_fh)
                summary["backup_path"] = str(backup_path)
            else:
                _log("[backup] skipped", log_fh)

            _replace_arxml(modified, arxml, log_fh)
        except Exception as exc:
            logging.getLogger("timesync").exception("Pre-codegen step failed")
            summary["error"] = f"pre-codegen failure: {exc}"
            _log(f"[ERROR] {summary['error']}", log_fh)
            print(json.dumps(summary, ensure_ascii=False))
            sys.exit(1)

        exit_code = _run_codegen(
            codegen_cmd=codegen_cmd,
            project_path=project_path,
            variant=variant,
            mode=args.mode,
            action=args.action,
            log_fh=log_fh,
            recipes=recipes,
        )
        summary["codegen_exit_code"] = exit_code
        summary["success"] = exit_code == 0

        if exit_code != 0:
            summary["log_tail"] = _tail_log(30)
            # Per the AEEE Pro / CDGB reference (reference/bsw_codegen_usage.md),
            # the detailed build logs live under two well-known paths inside the
            # project's ``_builds/<variant>/`` tree.  Surface them so the user
            # can dig in when ``log_tail`` above isn't enough.
            build_root = project_path / "_builds" / variant
            summary["cdgb_log_dirs"] = {
                "bsw_log":    str(build_root / "_log" / "bsw"),
                "actions":    str(build_root / ".buildframework" / "default" / "actionLogging"),
            }
            _log(f"[codegen] FAILED with exit code {exit_code}", log_fh)
            _log("[hint] backup preserved at: "
                 f"{summary['backup_path'] or '(no backup taken)'}", log_fh)
            _log(f"[hint] detailed build logs under:\n"
                 f"       {summary['cdgb_log_dirs']['bsw_log']}\n"
                 f"       {summary['cdgb_log_dirs']['actions']}", log_fh)
        else:
            _log("[codegen] completed successfully", log_fh)
            # Enumerate concrete C/H artefacts under the expected output
            # directory so the UI can show the user "here's where the
            # code landed" instead of just "generated successfully".
            try:
                if expected_output_dir.is_dir():
                    produced = [
                        str(p) for p in sorted(expected_output_dir.rglob("*"))
                        if p.is_file() and p.suffix.lower() in {".c", ".h", ".a2l", ".arxml"}
                    ]
                    summary["codegen_output_files"] = produced[:200]
                    # Total is the real count before capping, so the
                    # summary_line below reports "504 files" instead of
                    # the capped "200 files".
                    summary["codegen_output_files_total"] = len(produced)
                    _log(
                        f"[codegen] {len(produced)} code file(s) in "
                        f"{expected_output_dir}", log_fh,
                    )
                else:
                    # Expected dir doesn't exist → tell the caller we're
                    # only guessing.  They can fall back to scanning the
                    # project_path root.
                    summary["codegen_output_dir_exists"] = False
                    _log(
                        f"[codegen] expected output dir not found: "
                        f"{expected_output_dir} (CDGB may use a different "
                        f"layout; check the project manually)", log_fh,
                    )
            except Exception as exc:
                _log(f"[codegen] could not enumerate outputs: {exc}", log_fh)

        # Build the ONE human-readable final line the LLM should base
        # its user-facing reply on.  Weak LLMs otherwise latch onto
        # mid-run progress lines like "XX_Prepare :: Success" and
        # report "still running" even though the process already
        # exited cleanly.  By stamping an unmistakable ``FINAL STATUS``
        # line and a ``summary_line`` field in the JSON, we give the
        # LLM a single source of truth keyed to the actual exit_code.
        # NOTES.md #38 part 5: this block now lives INSIDE the
        # ``with LOG_FILE.open("a")`` context so the FINAL STATUS
        # banner reaches the live log file too — without that the
        # front-end ``BuildLogPanel`` never sees the terminal marker
        # and its status row stays stuck at "⏳ Build 进行中"
        # regardless of the actual exit code.
        # NOTES.md #38 part 5: prefer ``resolved_module`` (from
        # ``--module``) over filename-token sniffing — same trap as
        # ``_guess_recipes`` above. ``StbM_CanTSync_EcucValues.arxml``
        # contains BOTH ``StbM`` and ``CanTSync`` substrings, so the old
        # "StbM first" check labelled CanTSyn runs as "StbM codegen
        # SUCCESS" in the FINAL STATUS banner — confusing the user
        # about which module was actually built.
        if resolved_module == "cantsyn":
            module_hint = "CanTSyn"
        elif resolved_module == "stbm":
            module_hint = "StbM"
        else:
            module_hint = (
                "CanTSyn"
                if "CanTSync" in modified.name or "CanTSyn" in modified.name
                or "CanTSync" in arxml.name or "CanTSyn" in arxml.name
                else ("StbM" if "StbM" in modified.name or "StbM" in arxml.name else "TimeSync")
            )
        if summary["success"]:
            # Use the uncapped total (falls back to the capped list
            # length if the scan never ran, e.g. output dir missing).
            out_count = summary.get(
                "codegen_output_files_total",
                len(summary.get("codegen_output_files", [])),
            )
            summary_line = (
                f"✓ {module_hint} codegen SUCCESS — "
                f"{out_count} files under {summary['codegen_output_dir']} "
                f"(variant={variant}, recipes={recipes or 'default'})"
            )
        else:
            summary_line = (
                f"✗ {module_hint} codegen FAILED — exit code "
                f"{summary['codegen_exit_code']} "
                f"(variant={variant}, recipes={recipes or 'default'})"
            )
        summary["summary_line"] = summary_line

        _log("", log_fh)
        _log("===== FINAL STATUS =====", log_fh)
        _log(summary_line, log_fh)
        _log("========================", log_fh)
        _log(f"[end] {datetime.now().isoformat(timespec='seconds')}", log_fh)

    print(json.dumps(summary, ensure_ascii=False))
    sys.exit(0 if summary["success"] else 1)


if __name__ == "__main__":
    main()