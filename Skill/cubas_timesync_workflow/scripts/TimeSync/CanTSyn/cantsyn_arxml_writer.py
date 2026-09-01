"""ARXML writer — apply extracted CanTSyn parameters to ECUC configuration files.

Reads an existing CanTSyn_EcucValues.arxml, updates parameter values based on
the JSON extraction result, and writes the modified file.
"""
from __future__ import annotations

import json
import logging
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("cantsyn.arxml")

NS = "http://autosar.org/schema/r4.0"
NS_MAP = {"ar": NS}

ET.register_namespace("", NS)
ET.register_namespace("xsi", "http://www.w3.org/2001/XMLSchema-instance")

ECUC_MODULE_DEF_PREFIX = "/AUTOSAR_CanTSyn/EcucModuleDefs/CanTSyn"

_MASTER_CONTAINER = "CanTSynGlobalTimeMaster"
_SLAVE_CONTAINER = "CanTSynGlobalTimeSlave"
_DOMAIN_CONTAINER = "CanTSynGlobalTimeDomain"


def load_params_from_excel(excel_path: str | Path) -> dict:
    """Read Parameters sheet from Excel and rebuild the params dict.

    Expected columns: TimeDomain, Container, Parameter, Value.
    Reconstructs: {"global": {...}, "time_domains": {...}}

    **Filtering precedence** (see StbM writer for full rationale):
      1. ``Apply`` column → only ``Apply == "Y"`` rows.
      2. ``Diff`` column (no Apply) → only ``CHANGED`` / ``NEW`` rows.
      3. Neither → every row.
    Empty ``Value`` cells are always skipped.
    """
    import pandas as pd
    try:
        df = pd.read_excel(str(excel_path), sheet_name="Parameters")
    except ValueError:
        logger.warning("No 'Parameters' sheet in %s, returning empty params", excel_path)
        return {"global": {}, "time_domains": {}}
    params: dict = {"global": {}, "time_domains": {}}

    has_apply = "Apply" in df.columns
    has_diff = "Diff" in df.columns

    for _, row in df.iterrows():
        td = str(row.get("TimeDomain", "")).strip()
        container = str(row.get("Container", "")).strip()
        param = str(row.get("Parameter", "")).strip()
        value = str(row.get("Value", "")).strip()

        if not container or not param:
            continue
        if value in ("", "nan", "NaN", "None"):
            continue

        if has_apply:
            apply_flag = str(row.get("Apply", "")).strip().upper()
            if apply_flag != "Y":
                continue
        elif has_diff:
            diff = str(row.get("Diff", "")).strip().upper()
            if diff in ("", "NAN"):
                continue
            if diff not in ("CHANGED", "NEW"):
                continue

        if td == "(global)" or not td:
            if container not in params["global"]:
                params["global"][container] = {}
            params["global"][container][param] = value
        else:
            if td not in params["time_domains"]:
                params["time_domains"][td] = {}
            if container not in params["time_domains"][td]:
                params["time_domains"][td][container] = {}
            params["time_domains"][td][container][param] = value

    return params


def read_existing_params(arxml_file: str | Path) -> dict[str, dict]:
    """Read every CanTSyn ECUC parameter currently set in *arxml_file*.

    Returns a dict shaped like the extractor's output:

        {
          "global":       {"<container>": {"<param>": "<value>", ...}, ...},
          "time_domains": {"<td>": {"<container>": {"<param>": "<value>"}, ...}, ...},
        }

    Top-level containers whose DEFINITION-REF references
    ``CanTSynGlobalTimeDomain`` are bucketed under ``time_domains``;
    everything else (e.g. ``CanTSynGeneral``) lands in ``global``.  Sub-
    containers under a time domain are kept under their SHORT-NAME so
    the layout mirrors what the LLM extractor emits.
    """
    arxml_path = Path(arxml_file)
    if not arxml_path.is_file():
        raise FileNotFoundError(f"ARXML file not found: {arxml_path}")

    tree = ET.parse(str(arxml_path))
    root = tree.getroot()

    out: dict[str, dict] = {"global": {}, "time_domains": {}}

    module_elem = _find_cantsyn_module(root)
    if module_elem is None:
        logger.warning(
            "No ECUC-MODULE-CONFIGURATION-VALUES for CanTSyn in %s; "
            "returning empty baseline.", arxml_path,
        )
        return out

    containers_elem = module_elem.find(f"{{{NS}}}CONTAINERS")
    if containers_elem is None:
        return out

    for cv in containers_elem.findall(f"{{{NS}}}ECUC-CONTAINER-VALUE"):
        sn = cv.find(f"{{{NS}}}SHORT-NAME")
        def_ref = cv.find(f"{{{NS}}}DEFINITION-REF")
        if sn is None or sn.text is None:
            continue
        short_name = sn.text
        def_text = def_ref.text if def_ref is not None and def_ref.text else ""

        if _DOMAIN_CONTAINER in def_text:
            td_bucket: dict = out["time_domains"].setdefault(short_name, {})
            td_bucket[_DOMAIN_CONTAINER] = _read_params(cv)
            # Recurse into every nested sub-container under this time
            # domain so deep-nested entries (e.g.
            # CanTSynGlobalTimeMaster → CanTSynGlobalTimeMasterPdu_RRR
            # → CanTSynGlobalTimePduRef) surface in the Excel too.
            _harvest_sub_containers(cv, td_bucket)
        else:
            out["global"][short_name] = _read_params(cv)

    return out


def _harvest_sub_containers(parent_elem: ET.Element, bucket: dict) -> None:
    """Walk every nested ``ECUC-CONTAINER-VALUE`` under *parent_elem* and
    flatten them into *bucket* keyed by their (unique) SHORT-NAME.

    The CanTSyn ECUC tree mixes 2-3 levels of nesting (domain → master
    /slave → MasterPdu/SlavePdu) but every container's SHORT-NAME is
    already disambiguated with the domain suffix, so a flat dict by
    SHORT-NAME is unambiguous.  We don't preserve nesting because the
    Excel layout is tabular — one row per (container, parameter)
    pair — so depth doesn't add value.
    """
    subs = parent_elem.find(f"{{{NS}}}SUB-CONTAINERS")
    if subs is None:
        return
    for sub_cv in subs.findall(f"{{{NS}}}ECUC-CONTAINER-VALUE"):
        sub_sn = sub_cv.find(f"{{{NS}}}SHORT-NAME")
        if sub_sn is None or sub_sn.text is None:
            continue
        params = _read_params(sub_cv)
        # Skip empty containers (purely structural shells) so the Excel
        # doesn't gain rows with all-empty Value/ARXML columns.
        if params:
            bucket[sub_sn.text] = params
        # Continue recursing regardless — empty intermediate containers
        # may still hold nested ones with real data underneath.
        _harvest_sub_containers(sub_cv, bucket)


def _read_params(container_elem: ET.Element) -> dict[str, str]:
    """Return ``{param_name: str_value}`` for one ECUC container.

    Reads three element families:

    * ``ECUC-NUMERICAL-PARAM-VALUE`` / ``ECUC-TEXTUAL-PARAM-VALUE``
      under ``PARAMETER-VALUES``: the numeric / enum / boolean params.
    * ``ECUC-REFERENCE-VALUE`` under ``REFERENCE-VALUES``: cross-
      container links such as ``CanTSynGlobalTimePduRef`` pointing at
      a PDU under ``EcuC/EcucPduCollection/<PduShortName>``. We
      surface the PDU's short-name (the last path segment of the
      ``VALUE-REF``) as the parameter value so the user can quickly
      see *which* PDU each Master/Slave message slot references
      without opening the ARXML.
    """
    out: dict[str, str] = {}

    pvals = container_elem.find(f"{{{NS}}}PARAMETER-VALUES")
    if pvals is not None:
        for param_elem in pvals:
            local_tag = param_elem.tag.split("}")[-1] if "}" in param_elem.tag else param_elem.tag
            if local_tag not in ("ECUC-NUMERICAL-PARAM-VALUE", "ECUC-TEXTUAL-PARAM-VALUE"):
                continue
            dref = param_elem.find(f"{{{NS}}}DEFINITION-REF")
            val_elem = param_elem.find(f"{{{NS}}}VALUE")
            if dref is None or dref.text is None or val_elem is None:
                continue
            param_name = dref.text.rsplit("/", 1)[-1]
            raw = val_elem.text
            out[param_name] = "" if raw is None else str(raw)

    rvals = container_elem.find(f"{{{NS}}}REFERENCE-VALUES")
    if rvals is not None:
        for ref_elem in rvals.findall(f"{{{NS}}}ECUC-REFERENCE-VALUE"):
            dref = ref_elem.find(f"{{{NS}}}DEFINITION-REF")
            vref = ref_elem.find(f"{{{NS}}}VALUE-REF")
            if dref is None or dref.text is None or vref is None or vref.text is None:
                continue
            param_name = dref.text.rsplit("/", 1)[-1]
            # Show only the referenced container's short-name, not the
            # full AUTOSAR path (still uniquely identifies the PDU).
            out[param_name] = vref.text.rsplit("/", 1)[-1]

    return out


def apply_params_to_arxml(
    params_file: str | Path,
    arxml_file: str | Path,
    output_file: str | Path | None = None,
) -> tuple[str, list[str]]:
    """Apply extracted parameters to an existing CanTSyn ECUC ARXML file.

    Returns:
        Tuple of (output_path, list_of_changes).
    """
    params_path = Path(params_file)
    arxml_path = Path(arxml_file)

    if not params_path.exists():
        raise FileNotFoundError(f"Params file not found: {params_path}")
    if not arxml_path.exists():
        raise FileNotFoundError(f"ARXML file not found: {arxml_path}")

    if params_path.suffix.lower() == ".xlsx":
        params = load_params_from_excel(params_path)
    else:
        params = json.loads(params_path.read_text(encoding="utf-8"))

    if output_file is None:
        # Prefer <project>/Output/cubas_timesync_workflow/ so the user sees
        # the modified ARXML right next to the params Excel. Output keeps
        # the source filename (no ``_new`` suffix) but lives under a
        # different directory so the immutable ``Input/`` baseline stays
        # untouched (NOTES.md #38).
        try:
            import sys as _sys
            _sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
            from _project_paths import project_output_dir as _project_out  # type: ignore
            proj = _project_out()
        except Exception:
            proj = None
        if proj is not None:
            out_dir = proj / "cubas_timesync_workflow"
        else:
            out_dir = Path(__file__).resolve().parents[2] / "output"
        out_dir.mkdir(parents=True, exist_ok=True)
        output_file = out_dir / f"{arxml_path.stem}{arxml_path.suffix}"
    output_path = Path(output_file)

    shutil.copy2(arxml_path, output_path)

    tree = ET.parse(str(output_path))
    root = tree.getroot()

    module_elem = _find_cantsyn_module(root)
    if module_elem is None:
        raise ValueError(
            "Could not find ECUC-MODULE-CONFIGURATION-VALUES for CanTSyn in the ARXML file"
        )

    changes = []

    change_details = []

    # --- Apply global parameters (CanTSynGeneral) ---
    global_params = params.get("global", {})
    for container_name, param_values in global_params.items():
        if not isinstance(param_values, dict):
            continue
        container_elem = _find_container(module_elem, container_name)
        if container_elem is None:
            logger.warning("Container '%s' not found in ARXML, skipping", container_name)
            continue
        for pname, pvalue in param_values.items():
            old_val, changed = _update_param(container_elem, container_name, pname, pvalue)
            if changed:
                changes.append(f"{container_name}/{pname} = {pvalue}")
                change_details.append({
                    "Path": container_name,
                    "Parameter": pname,
                    "Old Value": old_val or "(new)",
                    "New Value": str(pvalue),
                    "Action": "Added" if old_val is None else "Modified",
                })

    # --- Apply per-domain parameters ---
    # Pre-compute the list of REAL time-domain containers in the ARXML so
    # we can broadcast generic ``default`` (or any other unmatched) Excel
    # rows across all of them.  LLM extractors typically tag every
    # CanTSyn param with ``TimeDomain='default'`` because the requirement
    # document doesn't name domains, but the ARXML usually has 1-N
    # concrete domains (e.g. ``CanTSynGlobalTimeDomain_RRR / _RFC /
    # _RRL``).  Without broadcasting, apply emits 0 changes and the new
    # ARXML is byte-identical to the old one — the symptom the user just
    # ran into.
    real_domain_elems = _list_time_domain_containers(module_elem)

    td_params = params.get("time_domains", {})
    for domain_name, containers in td_params.items():
        if not isinstance(containers, dict):
            continue

        # Resolve the LLM-supplied domain name to a list of target
        # ARXML elements:
        #   * exact short-name match → 1 element
        #   * by-id match → 1 element
        #   * "default" / unmatched → broadcast to ALL real domains
        targets: list[tuple[str, ET.Element]] = []
        exact = _find_container(module_elem, domain_name)
        if exact is not None:
            targets.append((domain_name, exact))
        else:
            by_id = _find_domain_by_id(module_elem, containers)
            if by_id is not None:
                # Recover the actual short-name for the change report.
                sn = by_id.find(f"{{{NS}}}SHORT-NAME")
                real_name = sn.text if sn is not None and sn.text else domain_name
                targets.append((real_name, by_id))
            elif real_domain_elems:
                logger.info(
                    "Time domain '%s' not found in ARXML; broadcasting to "
                    "%d real domain(s): %s",
                    domain_name, len(real_domain_elems),
                    ", ".join(n for n, _ in real_domain_elems),
                )
                targets = list(real_domain_elems)
            else:
                logger.warning(
                    "Time domain '%s' not found and no real domains "
                    "available in ARXML; skipping",
                    domain_name,
                )
                continue

        for real_name, domain_elem in targets:
            for cname, param_values in containers.items():
                if not isinstance(param_values, dict):
                    continue

                if cname == _DOMAIN_CONTAINER:
                    target = domain_elem
                elif cname in (_MASTER_CONTAINER, _SLAVE_CONTAINER):
                    target = _find_sub_container(domain_elem, cname)
                    if target is None:
                        # domain role mismatch (e.g. params for Master in
                        # a Slave-only domain) — silently skip this
                        # broadcast target rather than spam the log.
                        continue
                else:
                    target = _find_sub_container(domain_elem, cname)
                    if target is None and param_values:
                        target = _create_sub_container(
                            domain_elem, cname,
                            f"{ECUC_MODULE_DEF_PREFIX}/{_DOMAIN_CONTAINER}/{cname}",
                        )

                if target is None:
                    continue

                def_container = cname if cname != _DOMAIN_CONTAINER else _DOMAIN_CONTAINER
                for pname, pvalue in param_values.items():
                    old_val, changed = _update_param(target, def_container, pname, pvalue)
                    if changed:
                        path_str = f"{real_name}/{def_container}"
                        changes.append(f"{path_str}/{pname} = {pvalue}")
                        change_details.append({
                            "Path": path_str,
                            "Parameter": pname,
                            "Old Value": old_val or "(new)",
                            "New Value": str(pvalue),
                            "Action": "Added" if old_val is None else "Modified",
                        })

    _indent_tree(root)
    tree.write(str(output_path), encoding="UTF-8", xml_declaration=True)

    # See StbM writer: ``_new_changes.xlsx`` sidecar removed at user
    # request; ``_save_change_report`` retained for explicit callers.

    logger.info("Applied %d parameter changes to %s", len(changes), output_path)
    return str(output_path), changes


def _find_cantsyn_module(root: ET.Element) -> Optional[ET.Element]:
    """Find the ECUC-MODULE-CONFIGURATION-VALUES element for CanTSyn."""
    for module in root.iter(f"{{{NS}}}ECUC-MODULE-CONFIGURATION-VALUES"):
        sn = module.find(f"{{{NS}}}SHORT-NAME")
        if sn is not None and sn.text == "CanTSyn":
            return module
    return None


def _list_time_domain_containers(
    module_elem: ET.Element,
) -> list[tuple[str, ET.Element]]:
    """Return ``[(short_name, element), ...]`` for every time domain
    container directly under the CanTSyn module.

    Used by ``apply_params_to_arxml`` when an LLM-supplied row says
    ``TimeDomain='default'`` (or any other name not present in the
    ARXML): we broadcast the params across every concrete domain so
    the user-provided value still lands somewhere meaningful.
    """
    containers_elem = module_elem.find(f"{{{NS}}}CONTAINERS")
    if containers_elem is None:
        return []
    out: list[tuple[str, ET.Element]] = []
    for cv in containers_elem.findall(f"{{{NS}}}ECUC-CONTAINER-VALUE"):
        def_ref = cv.find(f"{{{NS}}}DEFINITION-REF")
        if def_ref is None or not def_ref.text:
            continue
        if _DOMAIN_CONTAINER not in def_ref.text:
            continue
        sn = cv.find(f"{{{NS}}}SHORT-NAME")
        if sn is None or not sn.text:
            continue
        out.append((sn.text, cv))
    return out


def list_time_domains(arxml_file: str | Path) -> list[dict]:
    """Public helper — list every ``CanTSynGlobalTimeDomain`` container in
    *arxml_file* together with its numeric ``CanTSynGlobalTimeDomainId``
    and its **AUTOSAR role** (master / slave).

    Powers the domain-mapping picker bubble (NOTES.md #28): the bubble
    shows one checkbox per real domain so the user can decide which
    domains receive the ``default`` parameters that the LLM extractor
    emits when the requirement document does not name a domain
    (requirement docs essentially never do — the parameter is a
    business rule like "heartbeat 100ms", not an ECUC layout decision).

    Shape::

        [
          {"name": "CanTSynGlobalTimeDomain_0_FRL", "id": 0, "role": "master"},
          {"name": "CanTSynGlobalTimeDomain_1_RRL", "id": 1, "role": "slave"},
          {"name": "CanTSynGlobalTimeDomain_2_FrSync", "id": 2, "role": None},
          ...
        ]

    Field semantics:

    * ``name`` — SHORT-NAME, also the Excel ``TimeDomain`` cell value.
    * ``id`` — numeric ``CanTSynGlobalTimeDomainId``, or ``None`` when
      the container omits it (rare but technically possible).
    * ``role`` — ``"master"`` if the domain has a non-empty
      ``CanTSynGlobalTimeMaster`` sub-container, ``"slave"`` if it has
      a non-empty ``CanTSynGlobalTimeSlave`` sub-container, ``None``
      when neither (newly-bootstrapped domain) or both (malformed
      ARXML — AUTOSAR forbids it but we don't error). Drives the
      role-aware ``default`` expansion in ``cantsyn_llm_extractor._expand_default_into_targets``
      so a Master-only domain doesn't end up with stray Slave params
      and vice versa (NOTES.md #28 part 6, 2026-05-12).
    """
    arxml_path = Path(arxml_file)
    if not arxml_path.is_file():
        raise FileNotFoundError(f"ARXML file not found: {arxml_path}")

    tree = ET.parse(str(arxml_path))
    root = tree.getroot()
    module_elem = _find_cantsyn_module(root)
    if module_elem is None:
        return []

    out: list[dict] = []
    for sn, elem in _list_time_domain_containers(module_elem):
        domain_id: Any = None
        pvals = elem.find(f"{{{NS}}}PARAMETER-VALUES")
        if pvals is not None:
            for npv in pvals.findall(f"{{{NS}}}ECUC-NUMERICAL-PARAM-VALUE"):
                dref = npv.find(f"{{{NS}}}DEFINITION-REF")
                if dref is None or not dref.text:
                    continue
                if not dref.text.endswith("CanTSynGlobalTimeDomainId"):
                    continue
                val_elem = npv.find(f"{{{NS}}}VALUE")
                if val_elem is not None and val_elem.text is not None:
                    try:
                        domain_id = int(val_elem.text)
                    except (TypeError, ValueError):
                        domain_id = val_elem.text
                break

        # Role detection: peek SUB-CONTAINERS for Master / Slave shells.
        # We only check existence — empty sub-containers still count
        # because an ECUC tool can ship a Master shell with no params
        # filled in yet. This is the user-facing role classification:
        # "this domain plays the master / slave role in the network".
        has_master = _find_sub_container(elem, _MASTER_CONTAINER) is not None
        has_slave = _find_sub_container(elem, _SLAVE_CONTAINER) is not None
        if has_master and not has_slave:
            role: Optional[str] = "master"
        elif has_slave and not has_master:
            role = "slave"
        else:
            # Neither (fresh bootstrap) or both (malformed AUTOSAR — log
            # but don't crash). ``None`` lets the expander fall back to
            # "expand both" for safety.
            if has_master and has_slave:
                logger.warning(
                    "Domain '%s' has BOTH Master and Slave sub-containers — "
                    "AUTOSAR forbids this. Returning role=None so default "
                    "expansion stays permissive (user must clean up by hand).",
                    sn,
                )
            role = None
        out.append({"name": sn, "id": domain_id, "role": role})
    return out


def _find_container(
    parent: ET.Element, short_name: str
) -> Optional[ET.Element]:
    """Find an ECUC-CONTAINER-VALUE by SHORT-NAME (direct children only)."""
    containers_elem = parent.find(f"{{{NS}}}CONTAINERS")
    if containers_elem is None:
        containers_elem = parent
    for cv in containers_elem.findall(f"{{{NS}}}ECUC-CONTAINER-VALUE"):
        sn = cv.find(f"{{{NS}}}SHORT-NAME")
        if sn is not None and sn.text == short_name:
            return cv
    return None


def _find_sub_container(
    parent: ET.Element, short_name: str
) -> Optional[ET.Element]:
    """Find a sub-container by SHORT-NAME."""
    subs = parent.find(f"{{{NS}}}SUB-CONTAINERS")
    if subs is None:
        return None
    for cv in subs.findall(f"{{{NS}}}ECUC-CONTAINER-VALUE"):
        sn = cv.find(f"{{{NS}}}SHORT-NAME")
        if sn is not None and sn.text == short_name:
            return cv
    return None


def _find_domain_by_id(
    module_elem: ET.Element, containers: dict
) -> Optional[ET.Element]:
    """Try to find a time domain container by its CanTSynGlobalTimeDomainId."""
    domain_params = containers.get(_DOMAIN_CONTAINER, {})
    target_id = domain_params.get("CanTSynGlobalTimeDomainId")
    if target_id is None:
        return None

    containers_elem = module_elem.find(f"{{{NS}}}CONTAINERS")
    if containers_elem is None:
        return None

    for cv in containers_elem.findall(f"{{{NS}}}ECUC-CONTAINER-VALUE"):
        def_ref = cv.find(f"{{{NS}}}DEFINITION-REF")
        if def_ref is None or not def_ref.text or _DOMAIN_CONTAINER not in def_ref.text:
            continue
        pvals = cv.find(f"{{{NS}}}PARAMETER-VALUES")
        if pvals is None:
            continue
        for npv in pvals.findall(f"{{{NS}}}ECUC-NUMERICAL-PARAM-VALUE"):
            dref = npv.find(f"{{{NS}}}DEFINITION-REF")
            if dref is not None and dref.text and dref.text.endswith("CanTSynGlobalTimeDomainId"):
                val_elem = npv.find(f"{{{NS}}}VALUE")
                if val_elem is not None and val_elem.text == str(target_id):
                    return cv
    return None


def _create_sub_container(parent: ET.Element, container_name: str, def_ref_path: str) -> ET.Element:
    """Create a new sub-container element."""
    subs = parent.find(f"{{{NS}}}SUB-CONTAINERS")
    if subs is None:
        subs = ET.SubElement(parent, f"{{{NS}}}SUB-CONTAINERS")

    cv = ET.SubElement(subs, f"{{{NS}}}ECUC-CONTAINER-VALUE")
    sn = ET.SubElement(cv, f"{{{NS}}}SHORT-NAME")
    sn.text = container_name

    def_ref = ET.SubElement(cv, f"{{{NS}}}DEFINITION-REF")
    def_ref.set("DEST", "ECUC-PARAM-CONF-CONTAINER-DEF")
    def_ref.text = def_ref_path

    ET.SubElement(cv, f"{{{NS}}}PARAMETER-VALUES")
    return cv


def _update_param(
    container_elem: ET.Element,
    container_name: str,
    param_name: str,
    value: Any,
) -> tuple:
    """Update or create a parameter value. Returns (old_value, changed)."""
    from .cantsyn_schema import ALL_PARAMS, ParamType

    pdef = ALL_PARAMS.get(param_name)
    if pdef is None:
        logger.warning("Unknown parameter '%s', skipping", param_name)
        return None, False

    # Build DEFINITION-REF path based on container hierarchy
    if container_name == "CanTSynGeneral":
        def_ref_path = f"{ECUC_MODULE_DEF_PREFIX}/CanTSynGeneral/{param_name}"
    elif container_name in (_MASTER_CONTAINER, _SLAVE_CONTAINER):
        def_ref_path = f"{ECUC_MODULE_DEF_PREFIX}/{_DOMAIN_CONTAINER}/{container_name}/{param_name}"
    elif container_name == _DOMAIN_CONTAINER:
        def_ref_path = f"{ECUC_MODULE_DEF_PREFIX}/{_DOMAIN_CONTAINER}/{param_name}"
    elif container_name.startswith("CanTSynGlobalTime"):
        def_ref_path = f"{ECUC_MODULE_DEF_PREFIX}/{_DOMAIN_CONTAINER}/{container_name}/{param_name}"
    else:
        def_ref_path = f"{ECUC_MODULE_DEF_PREFIX}/{container_name}/{param_name}"

    value_str = str(value)
    if pdef.param_type == ParamType.BOOLEAN:
        value_str = value_str.lower()
        if value_str in ("1", "yes"):
            value_str = "true"
        elif value_str in ("0", "no"):
            value_str = "false"

    is_textual = pdef.param_type in (ParamType.ENUM, ParamType.FUNCTION_NAME)
    tag_name = "ECUC-TEXTUAL-PARAM-VALUE" if is_textual else "ECUC-NUMERICAL-PARAM-VALUE"

    pvals = container_elem.find(f"{{{NS}}}PARAMETER-VALUES")
    if pvals is None:
        pvals = ET.SubElement(container_elem, f"{{{NS}}}PARAMETER-VALUES")

    for param_elem in pvals:
        local_tag = param_elem.tag.split("}")[-1] if "}" in param_elem.tag else param_elem.tag
        if local_tag not in ("ECUC-NUMERICAL-PARAM-VALUE", "ECUC-TEXTUAL-PARAM-VALUE"):
            continue
        dref = param_elem.find(f"{{{NS}}}DEFINITION-REF")
        if dref is not None and dref.text and dref.text.endswith(param_name):
            val_elem = param_elem.find(f"{{{NS}}}VALUE")
            if val_elem is not None:
                old = val_elem.text
                val_elem.text = value_str
                if old != value_str:
                    logger.info("Updated %s: %s -> %s", param_name, old, value_str)
                    return old, True
                return old, False

    new_elem = ET.SubElement(pvals, f"{{{NS}}}{tag_name}")
    new_def_ref = ET.SubElement(new_elem, f"{{{NS}}}DEFINITION-REF")
    new_def_ref.set("DEST", pdef.ecuc_def_suffix)
    new_def_ref.text = def_ref_path
    new_val = ET.SubElement(new_elem, f"{{{NS}}}VALUE")
    new_val.text = value_str
    logger.info("Added %s = %s", param_name, value_str)
    return None, True


def _save_change_report(change_details: list, output_path: Path) -> None:
    """Save parameter change report as Excel alongside the modified ARXML."""
    if not change_details:
        return
    try:
        import pandas as pd
        report_path = output_path.parent / f"{output_path.stem}_changes.xlsx"
        df = pd.DataFrame(change_details, columns=["Path", "Parameter", "Old Value", "New Value", "Action"])
        with pd.ExcelWriter(str(report_path), engine="xlsxwriter") as writer:
            df.to_excel(writer, sheet_name="Changes", index=False)
            ws = writer.sheets["Changes"]
            for i, col in enumerate(df.columns):
                max_len = max(df[col].astype(str).str.len().max(), len(col)) + 2
                ws.set_column(i, i, min(max_len, 60))
        logger.info("Saved change report: %s", report_path)
    except ImportError:
        logger.warning("pandas not available, skipping change report")
    except Exception as e:
        logger.warning("Failed to write change report: %s", e)


def _indent_tree(elem: ET.Element, level: int = 0) -> None:
    """Add indentation to XML tree for readable output."""
    indent = "\n" + "  " * level
    child_indent = "\n" + "  " * (level + 1)

    children = list(elem)
    if children:
        if not elem.text or not elem.text.strip():
            elem.text = child_indent
        for child in children:
            _indent_tree(child, level + 1)
            if not child.tail or not child.tail.strip():
                child.tail = child_indent
        if not children[-1].tail or not children[-1].tail.strip():
            children[-1].tail = indent
    elif level and (not elem.tail or not elem.tail.strip()):
        elem.tail = indent