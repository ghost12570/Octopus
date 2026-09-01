"""Domain-mapping picker bubble for TimeSync extract (NOTES.md #28).

Why this exists
---------------
Requirement documents **never** name an ECUC TimeDomain — they describe
business rules like "heartbeat 100 ms" or "timeout 500 ms". The
CanTSyn ARXML, in contrast, has 1..N concrete
``CanTSynGlobalTimeDomain_<i>_<bus>`` containers and each one needs
its own copy of those parameters.

The historical workaround inside the LLM extractor is to label every
"no-domain-named" parameter as ``TimeDomain='default'``. Then
``cantsyn_arxml_writer.apply_params_to_arxml`` broadcasts every
``default`` row to *every* real domain. That broadcast is unsafe in
projects with heterogeneous domains (e.g. one OEM uses
``Domain_0_FRL`` for the front-radar bus and ``Domain_2_FrSync`` for
a backup time base — those usually need different values, not the
same value copy-pasted).

The fix introduced in NOTES.md #28 is a **third bubble** in the
extract flow (after FileSelector and the baseline picker, before the
actual LLM call): user picks which subset of the baseline ARXML's
real domains should receive the ``default`` parameters. Default is
"all of them" — fully backward compatible with the broadcast
behaviour. Power users can untick the domains that should keep their
baseline values, or type in a new domain name not yet in the ARXML
(rare, mostly for ``--no-baseline`` users bootstrapping a fresh
project).

End-to-end sequence
-------------------
1. ``timesync_extract.py``'s ``main()`` calls :func:`scan_domains` to
   read the chosen baseline ARXML's domain list (or returns ``[]``
   when ``--no-baseline``).
2. The CLI persists ``{candidates, args_snapshot, baseline_arxml}``
   into ``%TEMP%/timesync_domain_<sid>/domain_state.json`` and emits a
   ``needs_confirm + domain_pick`` envelope so the front-end renders
   the dedicated :code:`DomainPicker` bubble (NOTES.md #28 part 2 in
   ``ChatPanel.js``).
3. User clicks a checkbox combination (and/or types in extra names)
   then hits 确定 → front-end emits a
   ``[DOMAIN_PICK sid=<sid> pick="name1,name2,name3"]`` user message.
4. The LLM re-invokes ``timesync_extract.py --domain-pick-id <sid>
   --domain-pick "<csv>"``. ``main()`` calls :func:`load_state` +
   :func:`resolve_pick`, restores the original argparse Namespace,
   and injects ``args.target_domains`` so ``_run_cantsyn`` can pass
   the list down to the LLM extractor's ``_persist_excel``.

Sentinels
---------
- ``"*"`` → expand into the full baseline ARXML domain list (== the
  legacy broadcast behaviour). Front-end's "全选" button maps to this
  whenever the user did not deselect anything *and* did not add manual
  entries.
- ``""`` (empty string) → user explicitly skipped the mapping;
  ``default`` rows pass through unchanged so the older
  ``apply_params_to_arxml`` broadcast path still kicks in. Provided
  so ``--no-baseline`` users with no idea what their domain names
  should be can still get a usable Excel.
- comma-separated names → only those domains receive the ``default``
  expansion; everything else keeps the baseline value.

Module contract mirrors :mod:`_baseline_pick` for symmetry: identical
session-state primitives, identical ``snapshot_args`` / ``restore_args``
handshake, separate session-dir prefix so a debug glance at
``%TEMP%/timesync_*`` immediately tells the three flows apart
(``timesync_<sid>`` = conflict, ``timesync_baseline_<sid>`` = baseline,
``timesync_domain_<sid>`` = domain mapping).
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

logger = logging.getLogger("timesync.domain_pick")

STATE_FILENAME = "domain_state.json"
STATE_VERSION = 2  # bumped: new flow stores merged + per_file_excels here
# Aligned with _conflict.SESSION_PREFIX so conflict + domain bubbles in
# the same pipeline share one tmp dir (a single ``%TEMP%/timesync_<sid>/``
# now hosts ``conflict_state.json`` + ``domain_state.json`` + the
# per-file tmp Excels). NOTES.md #28 part 2 redesign: extract pipeline is
# one logical session, the bubbles are stages inside it — not three
# orthogonal flows. Cleanup at the end removes the whole dir.
SESSION_PREFIX = "timesync_"

# ``pick`` string sentinels. See module docstring for semantics.
WILDCARD_PICK = "*"
SKIP_PICK = ""


# ── candidate scanning ────────────────────────────────────────────────────

def _module_label(module: str) -> str:
    """Pascal-case the module slug used in ARXML container labels."""
    m = (module or "").lower()
    if m == "cantsyn":
        return "CanTSyn"
    if m == "stbm":
        return "StbM"
    return module.title() if module else "Module"


def scan_domains(module: str, baseline_arxml: Any) -> list[dict]:
    """Read every domain (CanTSyn) / time base (StbM) container from
    *baseline_arxml* and return them as picker candidates.

    *baseline_arxml* takes the same value space as
    ``timesync_extract._baseline_arg``:

    - ``False`` → ``--no-baseline`` was passed: no ARXML to scan,
      return ``[]``. The bubble still pops up (with 0 checkbox
      candidates + the manual-entry textbox) so the user can either
      type names in or pick the SKIP_PICK button.
    - ``str`` / ``Path`` → absolute baseline ARXML path. ``scan_domains``
      delegates to the per-module ARXML helper (``list_time_domains``
      for CanTSyn; the StbM equivalent will be wired in once StbM
      support lands — see NOTES.md #28 "MVP scope: CanTSyn only").
    - ``None`` → unreachable in practice (the baseline-picker bubble
      runs first, so ``args.baseline_arxml`` is always set by the
      time we get here). Defensively returns ``[]``.

    Each entry is a dict with stable JSON-serialisable fields::

        {
          "kind": "baseline",
          "name": "CanTSynGlobalTimeDomain_0_FRL",
          "id":   0,                  # CanTSynGlobalTimeDomainId, may be None
          "label": "CanTSynGlobalTimeDomain_0_FRL (id=0)",
        }
    """
    if baseline_arxml is False or baseline_arxml is None:
        return []

    label = _module_label(module)
    if label != "CanTSyn":
        # MVP: only CanTSyn for now — see NOTES.md #28. StbM uses
        # ``StbMSynchronizedTimeBase`` containers + a different id
        # field (``StbMSynchronizedTimeBaseIdentifier``); when it
        # ships, dispatch a sibling helper here.
        return []

    try:
        # Local import keeps this module loadable even when the
        # CanTSyn writer is missing (e.g. someone runs the smoke
        # tests with a stub installation).
        scripts_dir = Path(__file__).resolve().parents[1]
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        from CanTSyn.cantsyn_arxml_writer import list_time_domains  # type: ignore
    except Exception:
        logger.exception(
            "Could not import CanTSyn.cantsyn_arxml_writer.list_time_domains; "
            "domain picker will show 0 baseline candidates."
        )
        return []

    try:
        raw = list_time_domains(baseline_arxml)
    except Exception:
        logger.exception(
            "list_time_domains(%s) raised — returning empty candidate list",
            baseline_arxml,
        )
        return []

    out: list[dict] = []
    for entry in raw:
        name = entry.get("name") or ""
        if not name:
            continue
        domain_id = entry.get("id")
        id_part = "" if domain_id is None else f" (id={domain_id})"
        out.append({
            "kind": "baseline",
            "name": name,
            "id": domain_id,
            "label": f"{name}{id_part}",
        })
    return out


# ── argparse snapshot helpers ─────────────────────────────────────────────

# Subset of ``argparse.Namespace`` that needs to round-trip across the
# bubble. ``baseline_arxml`` IS included this time (the picker bubble
# already ran, so we want to preserve its outcome verbatim and not
# re-trigger #26's bubble after this round-trip). ``target_domains``
# is intentionally excluded — it gets injected fresh by ``resolve_pick``.
_ARGS_SNAPSHOT_FIELDS = (
    "module", "input", "pages", "output_dir", "llm_config",
    "apply_arxml", "apply_output",
    "baseline_arxml", "no_baseline",
)


def snapshot_args(args) -> dict:
    """Serialise the relevant slice of an argparse ``Namespace``.

    Path-like values become ``str``; lists pass through verbatim.
    ``False`` (the sentinel for ``--no-baseline``) is preserved
    literally so ``restore_args`` can replay it without confusing it
    with an unset field.
    """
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
    Namespace. Mutates *args* in place."""
    for k, v in (snap or {}).items():
        setattr(args, k, v)


# ── prompt + choice rendering ─────────────────────────────────────────────

def build_prompt(
    module: str,
    candidates: list[dict],
    source_files: list[str],
    baseline_arxml: Any,
) -> str:
    """Render the ``[ACTION REQUIRED]`` text body for the bubble.

    Lists every baseline domain candidate inline and explains the
    "default 全选 = 旧广播行为" tradeoff so the user can make an
    informed pick without having to read NOTES.md.
    """
    label = _module_label(module)
    lines = ["由于需求文档TimeDomain信息缺失，请在下面勾选这批参数要应用到哪些 TimeDomain："]
    if candidates:
        # lines.append("【已从 baseline ARXML 检测到以下候选 TimeDomain】")
        # for c in candidates:
        #     lines.append(f"  ☑ {c['label']}")
        lines.append("")
        lines.append("说明：")
        lines.append("  - 默认全选：所有 domain 都接收这批参数。")
        lines.append("  - 取消勾选某个 domain：该 domain 保持 baseline 当前值。")
    else:
        lines.append("【baseline 中未找到可用的 CanTSyn TimeDomain】")
        if baseline_arxml is False:
            lines.append("  - 你刚才在 baseline 选择里选了 \"不要 baseline diff\"。")
        else:
            lines.append(f"  - baseline ARXML: {baseline_arxml}")
            lines.append("  - 该 ARXML 的 CanTSyn 模块下没有 CanTSynGlobalTimeDomain 容器。")
        lines.append("请在前端的手动输入框中补充 domain 名称（逗号分隔），"
                     "或选择跳过映射，让 default 行原样保留，后续 apply 阶段再走旧广播兜底。")
    lines.append("")
    # if source_files:
    #     lines.append("本次已锁定的需求文档：")
    #     for sf in source_files:
    #         lines.append(f"  - {Path(sf).name}")
    return "\n".join(lines)


def build_choices(candidates: list[dict]) -> list[dict]:
    """Convert candidates into the front-end checkbox list. Unlike
    :func:`_baseline_pick.build_choices`, here ``pick`` is the domain
    *name* string (not an index) — the front-end accumulates the
    user's selected names and joins them with commas before sending
    the ``[DOMAIN_PICK sid=... pick=...]`` user message back.
    """
    return [
        {"pick": c["name"], "label": c["label"]}
        for c in candidates
    ]


# ── on-disk session ───────────────────────────────────────────────────────

def make_session_id() -> str:
    """8-char hex id for the bubble + tmp dir suffix. See
    :mod:`_baseline_pick.make_session_id` for the rationale."""
    return uuid.uuid4().hex[:8]


def session_tmp_dir(sid: str) -> Path:
    """Per-session tmp dir. Independent prefix from #25 (conflict) and
    #26 (baseline) so a glance at ``%TEMP%/timesync_*`` separates the
    three flows visually."""
    return Path(tempfile.gettempdir()) / f"{SESSION_PREFIX}{sid}"


def save_state(sid: str, state: dict) -> Path:
    """Write ``domain_state.json`` under the session dir."""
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
    """Read ``domain_state.json`` for *sid*. Raises ``FileNotFoundError``
    when the session has expired so callers can route into a clean
    error envelope."""
    state_path = session_tmp_dir(sid) / STATE_FILENAME
    if not state_path.is_file():
        raise FileNotFoundError(
            f"No domain-pick session at {state_path} — "
            "the session may have expired or already been finalised. "
            "Re-run extract from the start."
        )
    return json.loads(state_path.read_text(encoding="utf-8"))


def cleanup_session(sid: str) -> None:
    """Best-effort tmp-dir removal; OS cleans ``%TEMP%`` eventually."""
    tmp_dir = session_tmp_dir(sid)
    if not tmp_dir.exists():
        return
    try:
        shutil.rmtree(tmp_dir)
        logger.info("Cleaned up domain-pick session tmp dir: %s", tmp_dir)
    except Exception as exc:
        logger.warning(
            "Could not remove domain-pick session tmp dir %s: %s "
            "(left for OS temp cleanup)", tmp_dir, exc,
        )


# ── pick resolution ───────────────────────────────────────────────────────

def resolve_pick(state: dict, pick_str: str) -> Optional[list[str]]:
    """Translate the front-end's ``--domain-pick "<csv>"`` string into
    a concrete domain-name list.

    Return value
        - ``["name1", "name2", ...]`` — apply default expansion to
          exactly these domain names. The CLI plumbs this into
          ``args.target_domains``; the LLM extractor consults it
          inside ``_persist_excel`` to expand each ``default`` row
          into N rows (one per target domain).
        - ``None`` — the user picked SKIP_PICK; the CLI leaves
          ``args.target_domains`` unset and the extractor skips
          expansion entirely (``default`` rows survive in the Excel
          and the legacy apply-side broadcast still kicks in).

    Special inputs
        - ``WILDCARD_PICK`` (``"*"``) — resolves to every name in the
          state's baseline candidate list. Same effect as ticking
          every checkbox in the bubble.
        - empty string — same as SKIP_PICK.
        - whitespace-only / unknown sentinel — treated as SKIP_PICK
          to fail safe; if the user really wanted "no expansion" the
          legacy broadcast is the closest equivalent.

    Manual entries (names typed into the bubble's text box that are
    *not* present in the baseline candidates) are accepted verbatim
    — the front-end already concatenated them into *pick_str*.
    Downstream code treats unknown names as "create a new TimeDomain
    row in the Excel" rather than rejecting; the apply-side ARXML
    writer's ``_find_container`` logic falls back to broadcast for
    these, so the worst case is "still broadcasted" (no regression
    vs the legacy behaviour).
    """
    if pick_str is None:
        return None
    raw = str(pick_str).strip()
    if raw == SKIP_PICK or raw == "":
        return None

    candidates = state.get("candidates") or []
    candidate_names = [c.get("name") for c in candidates if c.get("name")]

    if raw == WILDCARD_PICK:
        return list(candidate_names)

    names = [n.strip() for n in raw.split(",") if n.strip()]
    if not names:
        return None
    return names