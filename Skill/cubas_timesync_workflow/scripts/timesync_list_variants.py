#!/usr/bin/env python3
"""List CUBAS variants declared in a PVER's ``variants.mic``.

The timesync_codegen workflow needs a valid ``--variant`` value that
matches what AEEE Pro / ISOLAR-B expects.  The SARA project metadata
stores only a short model name (``CC1E``) which rarely matches the
variant key used inside CUBAS (typically ``J6E_cc1e``, ``J6E_b41vs``,
…).  Instead of asking the user to remember the exact name, this
helper parses the ``variants.mic`` manifest under a PVER and lists the
variants it declares, so the LLM can present them as a pick list.

Usage::

    python timesync_list_variants.py --pver <PVER absolute path>

Output: JSON on stdout (last line) with the same shape SARA's framework
already understands — ``needs_selection`` + ``available_files`` means
"please ask the user which one" (a selector bubble is rendered for free).

Stand-alone — no dependency on ``agent.*`` or other skills, so the
skill folder stays drop-in portable.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from pathlib import Path
from typing import List, Tuple


_CONF_RE = re.compile(r"^\[conf:(.+?)\]\s*$")

# Where the project-level ``variants.mic`` lives relative to the PVER
# root.  Real-world Bosch CUBAS layouts tried in order:
#   1. ``config/cubas/<AEEE_platform>/_metadata/mic/variants.mic``
#      e.g. ``config/cubas/AEEE_mic_J6e/_metadata/mic/variants.mic``
#      (used by the Zeekr / Volvo middletrim projects)
#   2. ``config/cubas/_metadata/mic/variants.mic`` — older / flatter
#      project shape kept as fallback.
# Per-module ``variants.mic`` files deeper in the tree (CanStack,
# E2EServices, etc.) only list per-module variant config, not the
# project's variant catalogue, so we don't touch them.
_MANIFEST_CANDIDATES = [
    # PVER is the code-repo root:
    #   <repo>/config/cubas/AEEE_mic_<platform>/_metadata/mic/variants.mic
    "config/cubas/*/_metadata/mic/variants.mic",
    # Older / flatter project shape:
    "config/cubas/_metadata/mic/variants.mic",
    # PVER is already the AEEE workspace directory
    # (e.g. ``...\config\cubas\AEEE_mic_J6e`` itself):
    "_metadata/mic/variants.mic",
]

logger = logging.getLogger("timesync.list_variants")


def _locate_manifest(pver: Path) -> "Path | None":
    """Find the project-level ``variants.mic`` under *pver*.

    Returns the best match (shallowest path wins, and ``AEEE_mic_*``
    beats any other directory that matches the shape) or ``None`` when
    no candidate exists.
    """
    hits: List[Path] = []
    for pat in _MANIFEST_CANDIDATES:
        hits.extend(pver.glob(pat))
    if not hits:
        return None
    hits.sort(key=lambda p: (len(p.parts), 0 if "AEEE_mic" in str(p) else 1))
    return hits[0]


def list_variants(pver: Path) -> Tuple[List[str], Path]:
    """Return (variants, manifest_path).

    Raises ``FileNotFoundError`` when no project-level manifest is found
    anywhere under *pver*.

    Uses ``utf-8-sig`` to silently drop any BOM a Windows editor /
    PowerShell ``Out-File`` may have prefixed — without this, the first
    section header ``[conf:...]`` on line 1 wouldn't match ``_CONF_RE``.
    """
    manifest = _locate_manifest(pver)
    if manifest is None or not manifest.is_file():
        raise FileNotFoundError(
            f"No project-level variants.mic found under {pver}. "
            f"Tried: {', '.join(_MANIFEST_CANDIDATES)}."
        )
    variants: List[str] = []
    for raw in manifest.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        m = _CONF_RE.match(raw.strip())
        if m:
            variants.append(m.group(1))
    # Preserve declaration order but drop duplicates just in case.
    seen = set()
    deduped = []
    for v in variants:
        if v not in seen:
            seen.add(v)
            deduped.append(v)
    return deduped, manifest


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # Windows default stdout is cp1252 and chokes on Chinese characters in
    # the JSON payload.  Reconfigure to UTF-8 so the JSON line is always
    # serialisable regardless of terminal locale.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        prog="timesync_list_variants.py",
        description=(
            "Enumerate variants declared in a CUBAS PVER's variants.mic, "
            "so the user can pick one for timesync_codegen."
        ),
    )
    parser.add_argument(
        "--pver", "-p", required=True,
        help="Absolute path to the CUBAS/AEEE PVER root directory.",
    )
    args = parser.parse_args()

    pver = Path(args.pver).expanduser().resolve()

    if not pver.is_dir():
        payload = {
            "success": False,
            "error": f"PVER path is not a directory: {pver}",
            "needs_pver": True,
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 2

    try:
        variants, manifest = list_variants(pver)
    except FileNotFoundError as exc:
        payload = {
            "success": False,
            "error": str(exc),
            "needs_pver": True,
            "hint": (
                f"Expected ``{_VARIANTS_MIC_REL}`` under the provided PVER. "
                "Double-check the path is the CUBAS/AEEE project root "
                "(the dir that contains ``config\\cubas\\_metadata\\mic\\``)."
            ),
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 1

    if not variants:
        payload = {
            "success": False,
            "error": f"No [conf:<variant>] sections found in {manifest}",
            "pver": str(pver),
            "variants_mic": str(manifest),
            "variants": [],
            "variants_count": 0,
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 1

    # Return in SARA-selector-friendly shape so the UI can render a pick
    # list directly (needs_selection + available_files are what the
    # framework already knows how to turn into clickable bubbles).
    payload = {
        "success": True,
        "message": (
            f"在 {manifest.name} 里找到 {len(variants)} 个 variant，"
            "请选择一个用于本次 timesync_codegen 调用。"
        ),
        "pver": str(pver),
        "variants_mic": str(manifest),
        "variants": variants,
        "variants_count": len(variants),
        "needs_selection": True,
        "available_files": variants,
    }
    # Human-readable preview + JSON sentinel on the last line.
    print("\n  Variants found:")
    for v in variants:
        print(f"    - {v}")
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())