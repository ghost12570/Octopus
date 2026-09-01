"""ARXML writer — apply extracted STBM parameters to ECUC configuration files.

Reads an existing StbM_EcucValues.arxml, updates parameter values based on
the JSON extraction result, and writes the modified file.
"""
from __future__ import annotations

import copy
import json
import logging
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("timesync.arxml")

NS = "http://autosar.org/schema/r4.0"
NS_MAP = {"ar": NS}

ET.register_namespace("", NS)
ET.register_namespace("xsi", "http://www.w3.org/2001/XMLSchema-instance")

ECUC_MODULE_DEF_PREFIX = "/AUTOSAR_StbM/EcucModuleDefs/StbM"

# Maps param type categories to ECUC XML element tags
_NUMERICAL_TYPES = {"boolean", "integer", "float"}
_TEXTUAL_TYPES = {"enum", "function_name"}


def load_params_from_excel(excel_path: str | Path) -> dict:
    """Read Parameters sheet from Excel and rebuild the params dict.

    Expected columns: TimeBase, Container, Parameter, Value.
    Reconstructs: {"global": {...}, "time_bases": {...}}

    **Filtering precedence**:
      1. ``Apply`` column (when present): only rows with ``Apply == "Y"``
         are loaded.  This is the user-controllable filter — they can
         hand-edit the column to flip rows on/off before running apply.
      2. ``Diff`` column (when no Apply column): only ``CHANGED`` /
         ``NEW`` rows.  Older-format Excels still load this way.
      3. Neither column: every row is loaded (oldest format).

    Empty ``Value`` cells are always skipped — those are the
    informational ARXML-baseline rows the user shouldn't accidentally
    write back, and they have no useful data anyway.
    """
    import pandas as pd
    try:
        df = pd.read_excel(str(excel_path), sheet_name="Parameters")
    except ValueError:
        logger.warning("No 'Parameters' sheet in %s, returning empty params", excel_path)
        return {"global": {}, "time_bases": {}}
    params: dict = {"global": {}, "time_bases": {}}

    has_apply = "Apply" in df.columns
    has_diff = "Diff" in df.columns

    for _, row in df.iterrows():
        tb = str(row.get("TimeBase", "")).strip()
        container = str(row.get("Container", "")).strip()
        param = str(row.get("Parameter", "")).strip()
        value = str(row.get("Value", "")).strip()

        if not container or not param:
            continue
        # Skip rows where Value is empty (NaN reads back as "nan") —
        # these are baseline-only carry-overs without an actual value
        # to write.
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

        if tb == "(global)" or not tb:
            if container not in params["global"]:
                params["global"][container] = {}
            params["global"][container][param] = value
        else:
            if tb not in params["time_bases"]:
                params["time_bases"][tb] = {}
            if container not in params["time_bases"][tb]:
                params["time_bases"][tb][container] = {}
            params["time_bases"][tb][container][param] = value

    return params


def read_existing_params(arxml_file: str | Path) -> dict[str, dict]:
    """Read every StbM ECUC parameter currently set in *arxml_file*.

    Returns a dict shaped like the extractor's output:

        {
          "global":     {"<container>": {"<param>": "<value as str>", ...}, ...},
          "time_bases": {"<tb>":        {"<container>": {"<param>": "<value>"}, ...}, ...},
        }

    The reader is tolerant: missing module / containers / values just yield
    empty dicts so the extract Excel can still be written even when the
    baseline ARXML is incomplete.  All values are returned as plain strings
    (booleans normalised to lowercase ``"true"`` / ``"false"``) so the diff
    against the LLM-extracted ``str(val)`` is direct equality.
    """
    arxml_path = Path(arxml_file)
    if not arxml_path.is_file():
        raise FileNotFoundError(f"ARXML file not found: {arxml_path}")

    tree = ET.parse(str(arxml_path))
    root = tree.getroot()

    out: dict[str, dict] = {"global": {}, "time_bases": {}}

    module_elem = _find_stbm_module(root)
    if module_elem is None:
        logger.warning(
            "No ECUC-MODULE-CONFIGURATION-VALUES for StbM in %s; "
            "returning empty baseline.", arxml_path,
        )
        return out

    containers_elem = module_elem.find(f"{{{NS}}}CONTAINERS")
    if containers_elem is None:
        return out

    # Walk top-level containers; classify each as either a global container
    # (``StbMGeneral`` / ``StbMTriggeredCustomer`` / ...) or a time-base
    # (``StbMSynchronizedTimeBase``-typed) by inspecting its DEFINITION-REF.
    for cv in containers_elem.findall(f"{{{NS}}}ECUC-CONTAINER-VALUE"):
        sn = cv.find(f"{{{NS}}}SHORT-NAME")
        def_ref = cv.find(f"{{{NS}}}DEFINITION-REF")
        if sn is None or sn.text is None:
            continue
        short_name = sn.text
        def_text = def_ref.text if def_ref is not None and def_ref.text else ""

        if "StbMSynchronizedTimeBase" in def_text:
            # This is a time base. Use its SHORT-NAME as the time-base key.
            tb_bucket: dict = out["time_bases"].setdefault(short_name, {})
            # Direct params on the time base itself live under
            # the synthetic key "StbMSynchronizedTimeBase" so the layout
            # mirrors what the extractor emits (see _save_excel).
            tb_bucket["StbMSynchronizedTimeBase"] = _read_params(cv)

            # Recurse into nested sub-containers under this time base
            # so deeply-nested entries (e.g. StbMTimeCorrection /
            # StbMNotificationCustomer / etc.) all show up.
            _harvest_sub_containers(cv, tb_bucket)
        else:
            # Global / general container.
            out["global"][short_name] = _read_params(cv)

    return out


def _harvest_sub_containers(parent_elem: ET.Element, bucket: dict) -> None:
    """Walk every nested ``ECUC-CONTAINER-VALUE`` under *parent_elem* and
    flatten them into *bucket* keyed by their (unique) SHORT-NAME.

    StbM's ECUC tree is shallower than CanTSyn's, but using the same
    flat-by-SHORT-NAME layout keeps both readers' output dict shape
    identical to what the LLM extractor emits.  Empty containers are
    skipped so the Excel doesn't gain noise rows.
    """
    subs = parent_elem.find(f"{{{NS}}}SUB-CONTAINERS")
    if subs is None:
        return
    for sub_cv in subs.findall(f"{{{NS}}}ECUC-CONTAINER-VALUE"):
        sub_sn = sub_cv.find(f"{{{NS}}}SHORT-NAME")
        if sub_sn is None or sub_sn.text is None:
            continue
        params = _read_params(sub_cv)
        if params:
            bucket[sub_sn.text] = params
        _harvest_sub_containers(sub_cv, bucket)


def _read_params(container_elem: ET.Element) -> dict[str, str]:
    """Return ``{param_name: stringified_value}`` for one ECUC container.

    Reads three element families:

    * ``ECUC-NUMERICAL-PARAM-VALUE`` / ``ECUC-TEXTUAL-PARAM-VALUE``
      under ``PARAMETER-VALUES``.  Booleans are normalised to lowercase
      ``"true"`` / ``"false"`` to match the writer's round-trip form.
    * ``ECUC-REFERENCE-VALUE`` under ``REFERENCE-VALUES``: cross-
      container links such as ``StbMSyncMasterTimebase`` →
      ``StbMSynchronizedTimeBase_<X>``.  The referenced container's
      short-name (last path segment of ``VALUE-REF``) is surfaced as
      the parameter value so the user can read the link directly in
      the Excel without opening the ARXML.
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
            out[param_name] = vref.text.rsplit("/", 1)[-1]

    return out


def apply_params_to_arxml(
    params_file: str | Path,
    arxml_file: str | Path,
    output_file: str | Path | None = None,
) -> str:
    """Apply extracted parameters to an existing ECUC ARXML file.

    Args:
        params_file: Path to the JSON extraction result.
        arxml_file: Path to the existing StbM_EcucValues.arxml.
        output_file: Output path. Defaults to output/ directory.

    Returns:
        Path to the written output file.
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
        # Prefer <project>/Output/cubas_timesync_workflow/ so the user sees the
        # modified ARXML right next to the params Excel. Output keeps the
        # source filename (no ``_new`` suffix) but lives under a
        # different directory so the immutable ``Input/`` baseline stays
        # untouched (NOTES.md #38). Falls back to <scripts>/output/ for
        # CLI standalone use.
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

    module_elem = _find_stbm_module(root)
    if module_elem is None:
        raise ValueError(
            "Could not find ECUC-MODULE-CONFIGURATION-VALUES for StbM in the ARXML file"
        )

    changes = []
    change_details = []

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

    # Pre-compute the list of REAL time-base containers so we can
    # broadcast generic ``default`` Excel rows across all of them when
    # the LLM didn't (or couldn't) specify the concrete TimeBase name.
    # See cantsyn writer for full rationale.
    real_tb_elems = _list_time_base_containers(module_elem)

    tb_params = params.get("time_bases", {})
    for tb_name, containers in tb_params.items():
        if not isinstance(containers, dict):
            continue

        targets: list[tuple[str, ET.Element]] = []
        exact = _find_container(module_elem, tb_name)
        if exact is not None:
            targets.append((tb_name, exact))
        else:
            by_id = _find_timebase_by_id(module_elem, containers)
            if by_id is not None:
                sn = by_id.find(f"{{{NS}}}SHORT-NAME")
                real_name = sn.text if sn is not None and sn.text else tb_name
                targets.append((real_name, by_id))
            elif real_tb_elems:
                logger.info(
                    "Time base '%s' not found in ARXML; broadcasting to "
                    "%d real time base(s): %s",
                    tb_name, len(real_tb_elems),
                    ", ".join(n for n, _ in real_tb_elems),
                )
                targets = list(real_tb_elems)
            else:
                logger.warning(
                    "Time base '%s' not found and no real time bases "
                    "available in ARXML; skipping", tb_name,
                )
                continue

        for real_name, tb_elem in targets:
            for cname, param_values in containers.items():
                if not isinstance(param_values, dict):
                    continue

                if cname == "StbMSynchronizedTimeBase":
                    target = tb_elem
                else:
                    target = _find_sub_container(tb_elem, cname)
                    if target is None and param_values:
                        target = _create_sub_container(tb_elem, cname)
                        logger.info("Created sub-container '%s' under '%s'", cname, real_name)

                if target is None:
                    continue

                parent_container = cname if cname != "StbMSynchronizedTimeBase" else "StbMSynchronizedTimeBase"
                for pname, pvalue in param_values.items():
                    old_val, changed = _update_param(target, parent_container, pname, pvalue)
                    if changed:
                        path_str = f"{real_name}/{parent_container}"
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

    # Per user decision (2026-05-06): apply no longer writes the
    # ``<name>_new_changes.xlsx`` sidecar.  The same change list is
    # already surfaced via the apply tool's stdout JSON ``details``
    # field and via the orchestrator's chat reply, so the extra Excel
    # was redundant and forced users to clean up two files.
    # ``_save_change_report`` is kept below for downstream callers that
    # still want the report explicitly.

    logger.info("Applied %d parameter changes to %s", len(changes), output_path)
    return str(output_path), changes


def _find_stbm_module(root: ET.Element) -> Optional[ET.Element]:
    """Find the ECUC-MODULE-CONFIGURATION-VALUES element for StbM."""
    for module in root.iter(f"{{{NS}}}ECUC-MODULE-CONFIGURATION-VALUES"):
        sn = module.find(f"{{{NS}}}SHORT-NAME")
        if sn is not None and sn.text == "StbM":
            return module
    return None


def _list_time_base_containers(
    module_elem: ET.Element,
) -> list[tuple[str, ET.Element]]:
    """Return ``[(short_name, element), ...]`` for every StbMSynchronized-
    TimeBase container directly under the StbM module.

    Used by ``apply_params_to_arxml`` when an LLM-supplied row says
    ``TimeBase='default'`` (or any other name not present in the
    ARXML): we broadcast across every concrete time base.
    """
    containers_elem = module_elem.find(f"{{{NS}}}CONTAINERS")
    if containers_elem is None:
        return []
    out: list[tuple[str, ET.Element]] = []
    for cv in containers_elem.findall(f"{{{NS}}}ECUC-CONTAINER-VALUE"):
        def_ref = cv.find(f"{{{NS}}}DEFINITION-REF")
        if def_ref is None or not def_ref.text:
            continue
        if "StbMSynchronizedTimeBase" not in def_ref.text:
            continue
        sn = cv.find(f"{{{NS}}}SHORT-NAME")
        if sn is None or not sn.text:
            continue
        out.append((sn.text, cv))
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


def _find_timebase_by_id(
    module_elem: ET.Element, containers: dict
) -> Optional[ET.Element]:
    """Try to find a time base container by its StbMSynchronizedTimeBaseIdentifier."""
    tb_params = containers.get("StbMSynchronizedTimeBase", {})
    target_id = tb_params.get("StbMSynchronizedTimeBaseIdentifier")
    if target_id is None:
        return None

    containers_elem = module_elem.find(f"{{{NS}}}CONTAINERS")
    if containers_elem is None:
        return None

    for cv in containers_elem.findall(f"{{{NS}}}ECUC-CONTAINER-VALUE"):
        def_ref = cv.find(f"{{{NS}}}DEFINITION-REF")
        if def_ref is None or not def_ref.text or "StbMSynchronizedTimeBase" not in def_ref.text:
            continue
        pvals = cv.find(f"{{{NS}}}PARAMETER-VALUES")
        if pvals is None:
            continue
        for npv in pvals.findall(f"{{{NS}}}ECUC-NUMERICAL-PARAM-VALUE"):
            dref = npv.find(f"{{{NS}}}DEFINITION-REF")
            if dref is not None and dref.text and dref.text.endswith("StbMSynchronizedTimeBaseIdentifier"):
                val_elem = npv.find(f"{{{NS}}}VALUE")
                if val_elem is not None and val_elem.text == str(target_id):
                    return cv
    return None


def _create_sub_container(parent: ET.Element, container_name: str) -> ET.Element:
    """Create a new sub-container element."""
    subs = parent.find(f"{{{NS}}}SUB-CONTAINERS")
    if subs is None:
        subs = ET.SubElement(parent, f"{{{NS}}}SUB-CONTAINERS")

    cv = ET.SubElement(subs, f"{{{NS}}}ECUC-CONTAINER-VALUE")
    sn = ET.SubElement(cv, f"{{{NS}}}SHORT-NAME")
    sn.text = container_name

    def_ref = ET.SubElement(cv, f"{{{NS}}}DEFINITION-REF")
    def_ref.set("DEST", "ECUC-PARAM-CONF-CONTAINER-DEF")

    parent_def = parent.find(f"{{{NS}}}DEFINITION-REF")
    if parent_def is not None and parent_def.text:
        def_ref.text = f"{parent_def.text}/{container_name}"
    else:
        def_ref.text = f"{ECUC_MODULE_DEF_PREFIX}/StbMSynchronizedTimeBase/{container_name}"

    ET.SubElement(cv, f"{{{NS}}}PARAMETER-VALUES")
    return cv


def _update_param(
    container_elem: ET.Element,
    container_name: str,
    param_name: str,
    value: Any,
) -> tuple:
    """Update or create a parameter value. Returns (old_value, changed)."""
    from .stbm_schema import ALL_PARAMS, ParamType

    pdef = ALL_PARAMS.get(param_name)
    if pdef is None:
        logger.warning("Unknown parameter '%s', skipping", param_name)
        return None, False

    def_ref_path = f"{ECUC_MODULE_DEF_PREFIX}/{container_name}/{param_name}"
    if container_name in ("StbMTimeCorrection", "StbMLocalTimeClock",
                          "StbMTimeRecording", "StbMTimeValidation",
                          "StbMNotificationCustomer", "StbMDisciplinedClock",
                          "StbMFallbackTimeClock", "StbMTimeValidationThresholds"):
        def_ref_path = f"{ECUC_MODULE_DEF_PREFIX}/StbMSynchronizedTimeBase/{container_name}/{param_name}"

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