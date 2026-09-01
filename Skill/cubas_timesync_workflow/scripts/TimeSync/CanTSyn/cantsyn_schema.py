"""CanTSyn ECUC parameter schema based on AUTOSAR CP R20-11 specification.

Source: AUTOSAR_SWS_TimeSyncOverCAN (Document ID 674), R20-11
Defines all containers, parameters, types, ranges, and defaults so that:
- LLM prompts know which parameters to extract
- Extracted values can be validated
- ARXML writer knows the DEFINITION-REF paths and XML element types

Note: Some parameters marked (vendor) are not in R20-11 but present in
real-world Bosch CUBAS ARXMLs (e.g. CanTSynHardwareTimestampSupport,
CanTSynMasterConfirmationTimeout). They are included for compatibility.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


class ParamType(str, Enum):
    BOOLEAN = "boolean"
    INTEGER = "integer"
    FLOAT = "float"
    ENUM = "enum"
    FUNCTION_NAME = "function_name"
    REFERENCE = "reference"


@dataclass
class ParamDef:
    name: str
    param_type: ParamType
    multiplicity: str = "1"
    default: Optional[Any] = None
    allowed_values: list[str] = field(default_factory=list)
    range_min: Optional[float] = None
    range_max: Optional[float] = None
    unit: str = ""
    description: str = ""
    ecuc_dest: str = ""

    @property
    def is_optional(self) -> bool:
        return self.multiplicity.startswith("0")

    @property
    def ecuc_def_suffix(self) -> str:
        if self.ecuc_dest:
            return self.ecuc_dest
        return {
            ParamType.BOOLEAN: "ECUC-BOOLEAN-PARAM-DEF",
            ParamType.INTEGER: "ECUC-INTEGER-PARAM-DEF",
            ParamType.FLOAT: "ECUC-FLOAT-PARAM-DEF",
            ParamType.ENUM: "ECUC-ENUMERATION-PARAM-DEF",
            ParamType.FUNCTION_NAME: "ECUC-FUNCTION-NAME-DEF",
            ParamType.REFERENCE: "ECUC-REFERENCE-DEF",
        }.get(self.param_type, "ECUC-PARAM-DEF")


@dataclass
class ContainerDef:
    name: str
    multiplicity: str = "1"
    description: str = ""
    parameters: list[ParamDef] = field(default_factory=list)
    sub_containers: list[ContainerDef] = field(default_factory=list)


# ---------------------------------------------------------------------------
#  Module-level definition path prefix
# ---------------------------------------------------------------------------
ECUC_MODULE_DEF = "/AUTOSAR_CanTSyn/EcucModuleDefs/CanTSyn"

def _def_path(container: str, param: str = "") -> str:
    base = f"{ECUC_MODULE_DEF}/{container}"
    return f"{base}/{param}" if param else base

# ---------------------------------------------------------------------------
#  CanTSynGeneral  [ECUC_CanTSyn_00003]
# ---------------------------------------------------------------------------
CANTSYN_GENERAL = ContainerDef(
    name="CanTSynGeneral",
    multiplicity="1",
    description="General CanTSyn configuration",
    parameters=[
        ParamDef("CanTSynDevErrorDetect", ParamType.BOOLEAN, "1", default=False,
                 description="[ECUC_CanTSyn_00002] Enable/disable development error detection"),
        ParamDef("CanTSynMainFunctionPeriod", ParamType.FLOAT, "1",
                 range_min=0.0, unit="s",
                 description="[ECUC_CanTSyn_00019] Period of CanTSyn_MainFunction in seconds"),
        ParamDef("CanTSynTimeValidationSupport", ParamType.BOOLEAN, "1", default=False,
                 description="[ECUC_CanTSyn_00050] Enable/disable Time Validation support"),
        ParamDef("CanTSynVersionInfoApi", ParamType.BOOLEAN, "1", default=False,
                 description="[ECUC_CanTSyn_00023] Enable CanTSyn_GetVersionInfo API"),
        # Vendor-specific (Bosch CUBAS), not in R20-11 spec
        ParamDef("CanTSynHardwareTimestampSupport", ParamType.BOOLEAN, "0..1", default=False,
                 description="(vendor) Enable hardware timestamp support"),
    ],
)

# ---------------------------------------------------------------------------
#  CanTSynGlobalTimeMasterPdu  [ECUC_CanTSyn_00009]
# ---------------------------------------------------------------------------
CANTSYN_MASTER_PDU = ContainerDef(
    name="CanTSynGlobalTimeMasterPdu",
    multiplicity="1",
    description="[ECUC_CanTSyn_00009] Master PDU configuration",
    parameters=[
        ParamDef("CanTSynGlobalTimeMasterConfirmationHandleId", ParamType.INTEGER, "1",
                 range_min=0, range_max=65535,
                 description="[ECUC_CanTSyn_00008] Handle ID of the master PDU"),
        ParamDef("CanTSynGlobalTimePduRef", ParamType.REFERENCE, "1",
                 ecuc_dest="ECUC-REFERENCE-DEF",
                 description="[ECUC_CanTSyn_00027] Reference to EcuC PDU for Tx"),
    ],
)

# ---------------------------------------------------------------------------
#  CanTSynGlobalTimeMaster  [ECUC_CanTSyn_00007]
# ---------------------------------------------------------------------------
CANTSYN_GLOBAL_TIME_MASTER = ContainerDef(
    name="CanTSynGlobalTimeMaster",
    multiplicity="0..1",
    description="[ECUC_CanTSyn_00007] Time master configuration for a global time domain",
    parameters=[
        ParamDef("CanTSynCyclicMsgResumeTime", ParamType.FLOAT, "1",
                 range_min=0.0, unit="s",
                 description="[ECUC_CanTSyn_00044] Resume time for cyclic msg after immediate Tx"),
        ParamDef("CanTSynGlobalTimeDebounceTime", ParamType.FLOAT, "1",
                 range_min=0.0, unit="s",
                 description="[ECUC_CanTSyn_00045] Tx debounce time between SYNC/FUP/OFS/OFNS"),
        ParamDef("CanTSynGlobalTimeTxCrcSecured", ParamType.ENUM, "1",
                 allowed_values=["CRC_NOT_SUPPORTED", "CRC_SUPPORTED"],
                 description="[ECUC_CanTSyn_00015] CRC secured transmission mode"),
        ParamDef("CanTSynGlobalTimeTxPeriod", ParamType.FLOAT, "1",
                 range_min=0.0, unit="s",
                 description="[ECUC_CanTSyn_00017] Transmission period of SYNC messages"),
        ParamDef("CanTSynImmediateTimeSync", ParamType.BOOLEAN, "1",
                 description="[ECUC_CanTSyn_00043] Enable cyclic polling of StbM_GetTimeBaseUpdateCounter"),
        ParamDef("CanTSynTxTmacCalculated", ParamType.ENUM, "1",
                 allowed_values=["TMAC_CALCULATED", "TMAC_NOT_CALCULATED"],
                 description="[ECUC_CanTSyn_00047] (draft) TMAC calculation control"),
        # Vendor-specific (Bosch CUBAS), not in R20-11 spec
        ParamDef("CanTSynMasterConfirmationTimeout", ParamType.FLOAT, "0..1",
                 range_min=0.0, unit="s",
                 description="(vendor) Timeout for Tx confirmation from CanIf"),
    ],
    sub_containers=[CANTSYN_MASTER_PDU],
)

# ---------------------------------------------------------------------------
#  CanTSynGlobalTimeSlavePdu  [ECUC_CanTSyn_00014]
# ---------------------------------------------------------------------------
CANTSYN_SLAVE_PDU = ContainerDef(
    name="CanTSynGlobalTimeSlavePdu",
    multiplicity="1",
    description="[ECUC_CanTSyn_00014] Slave PDU configuration",
    parameters=[
        ParamDef("CanTSynGlobalTimeSlaveHandleId", ParamType.INTEGER, "1",
                 range_min=0, range_max=65535,
                 description="[ECUC_CanTSyn_00013] Handle ID of the slave PDU"),
        ParamDef("CanTSynGlobalTimePduRef", ParamType.REFERENCE, "1",
                 ecuc_dest="ECUC-REFERENCE-DEF",
                 description="[ECUC_CanTSyn_00040] Reference to EcuC PDU for Rx"),
    ],
)

# ---------------------------------------------------------------------------
#  CanTSynGlobalTimeSlave  [ECUC_CanTSyn_00012]
# ---------------------------------------------------------------------------
CANTSYN_GLOBAL_TIME_SLAVE = ContainerDef(
    name="CanTSynGlobalTimeSlave",
    multiplicity="0..1",
    description="[ECUC_CanTSyn_00012] Time slave configuration for a global time domain",
    parameters=[
        ParamDef("CanTSynGlobalTimeFollowUpTimeout", ParamType.FLOAT, "1",
                 range_min=0.0, unit="s",
                 description="[ECUC_CanTSyn_00006] Rx timeout waiting for FUP after SYNC"),
        ParamDef("CanTSynGlobalTimeMinMsgGap", ParamType.FLOAT, "1",
                 range_min=0.0, default=0,  unit="s",
                 description="[ECUC_CanTSyn_00049] (draft) Min gap time for received msgs"),
        ParamDef("CanTSynGlobalTimeSequenceCounterJumpWidth", ParamType.INTEGER, "1",
                 range_min=1, range_max=15,
                 description="[ECUC_CanTSyn_00011] Max allowed SC gap between SYNC/OFS msgs"),
        ParamDef("CanTSynRxCrcValidated", ParamType.ENUM, "1",
                 allowed_values=["CRC_VALIDATED", "CRC_NOT_VALIDATED",
                                 "CRC_IGNORED", "CRC_OPTIONAL"],
                 description="[ECUC_CanTSyn_00021] CRC validation mode for received messages"),
        ParamDef("CanTSynRxTmacValidated", ParamType.ENUM, "1",
                 allowed_values=["TMAC_VALIDATED", "TMAC_NOT_VALIDATED"],
                 description="[ECUC_CanTSyn_00048] (draft) TMAC validation control"),
    ],
    sub_containers=[CANTSYN_SLAVE_PDU],
)

# ---------------------------------------------------------------------------
#  CanTSynGlobalTimeFupDataIDListElement  [ECUC_CanTSyn_00031]
# ---------------------------------------------------------------------------
CANTSYN_FUP_DATA_ID_LIST_ELEMENT = ContainerDef(
    name="CanTSynGlobalTimeFupDataIDListElement",
    multiplicity="16",
    description="[ECUC_CanTSyn_00031] FUP DataID list element",
    parameters=[
        ParamDef("CanTSynGlobalTimeFupDataIDListIndex", ParamType.INTEGER, "1",
                 range_min=0, range_max=15,
                 description="[ECUC_CanTSyn_00032] FUP DataID list index (0..15)"),
        ParamDef("CanTSynGlobalTimeFupDataIDListValue", ParamType.INTEGER, "1",
                 range_min=0, range_max=255,
                 description="[ECUC_CanTSyn_00033] FUP DataID list value"),
    ],
)

# ---------------------------------------------------------------------------
#  CanTSynGlobalTimeFupDataIDList  [ECUC_CanTSyn_00025]
# ---------------------------------------------------------------------------
CANTSYN_FUP_DATA_ID_LIST = ContainerDef(
    name="CanTSynGlobalTimeFupDataIDList",
    multiplicity="0..1",
    description="[ECUC_CanTSyn_00025] FUP DataID list for CRC calculation",
    sub_containers=[CANTSYN_FUP_DATA_ID_LIST_ELEMENT],
)

# ---------------------------------------------------------------------------
#  CanTSynGlobalTimeSyncDataIDListElement  [ECUC_CanTSyn_00028]
# ---------------------------------------------------------------------------
CANTSYN_SYNC_DATA_ID_LIST_ELEMENT = ContainerDef(
    name="CanTSynGlobalTimeSyncDataIDListElement",
    multiplicity="16",
    description="[ECUC_CanTSyn_00028] SYNC DataID list element",
    parameters=[
        ParamDef("CanTSynGlobalTimeSyncDataIDListIndex", ParamType.INTEGER, "1",
                 range_min=0, range_max=15,
                 description="[ECUC_CanTSyn_00029] SYNC DataID list index (0..15)"),
        ParamDef("CanTSynGlobalTimeSyncDataIDListValue", ParamType.INTEGER, "1",
                 range_min=0, range_max=255,
                 description="[ECUC_CanTSyn_00030] SYNC DataID list value"),
    ],
)

# ---------------------------------------------------------------------------
#  CanTSynGlobalTimeSyncDataIDList  [ECUC_CanTSyn_00024]
# ---------------------------------------------------------------------------
CANTSYN_SYNC_DATA_ID_LIST = ContainerDef(
    name="CanTSynGlobalTimeSyncDataIDList",
    multiplicity="0..1",
    description="[ECUC_CanTSyn_00024] SYNC DataID list for CRC calculation",
    sub_containers=[CANTSYN_SYNC_DATA_ID_LIST_ELEMENT],
)

# ---------------------------------------------------------------------------
#  CanTSynGlobalTimeOfsDataIDListElement  [ECUC_CanTSyn_00034]
# ---------------------------------------------------------------------------
CANTSYN_OFS_DATA_ID_LIST_ELEMENT = ContainerDef(
    name="CanTSynGlobalTimeOfsDataIDListElement",
    multiplicity="16",
    description="[ECUC_CanTSyn_00034] OFS DataID list element",
    parameters=[
        ParamDef("CanTSynGlobalTimeOfsDataIDListIndex", ParamType.INTEGER, "1",
                 range_min=0, range_max=15,
                 description="[ECUC_CanTSyn_00035] OFS DataID list index (0..15)"),
        ParamDef("CanTSynGlobalTimeOfsDataIDListValue", ParamType.INTEGER, "1",
                 range_min=0, range_max=255,
                 description="[ECUC_CanTSyn_00036] OFS DataID list value"),
    ],
)

# ---------------------------------------------------------------------------
#  CanTSynGlobalTimeOfsDataIDList  [ECUC_CanTSyn_00026]
# ---------------------------------------------------------------------------
CANTSYN_OFS_DATA_ID_LIST = ContainerDef(
    name="CanTSynGlobalTimeOfsDataIDList",
    multiplicity="0..1",
    description="[ECUC_CanTSyn_00026] OFS DataID list for CRC calculation",
    sub_containers=[CANTSYN_OFS_DATA_ID_LIST_ELEMENT],
)

# ---------------------------------------------------------------------------
#  CanTSynGlobalTimeOfnsDataIDListElement  [ECUC_CanTSyn_00037]
# ---------------------------------------------------------------------------
CANTSYN_OFNS_DATA_ID_LIST_ELEMENT = ContainerDef(
    name="CanTSynGlobalTimeOfnsDataIDListElement",
    multiplicity="16",
    description="[ECUC_CanTSyn_00037] OFNS DataID list element",
    parameters=[
        ParamDef("CanTSynGlobalTimeOfnsDataIDListIndex", ParamType.INTEGER, "1",
                 range_min=0, range_max=15,
                 description="[ECUC_CanTSyn_00038] OFNS DataID list index (0..15)"),
        ParamDef("CanTSynGlobalTimeOfnsDataIDListValue", ParamType.INTEGER, "1",
                 range_min=0, range_max=255,
                 description="[ECUC_CanTSyn_00039] OFNS DataID list value"),
    ],
)

# ---------------------------------------------------------------------------
#  CanTSynGlobalTimeOfnsDataIDList  [ECUC_CanTSyn_00041]
# ---------------------------------------------------------------------------
CANTSYN_OFNS_DATA_ID_LIST = ContainerDef(
    name="CanTSynGlobalTimeOfnsDataIDList",
    multiplicity="0..1",
    description="[ECUC_CanTSyn_00041] OFNS DataID list for CRC calculation",
    sub_containers=[CANTSYN_OFNS_DATA_ID_LIST_ELEMENT],
)

# ---------------------------------------------------------------------------
#  CanTSynGlobalTimeDomain  [ECUC_CanTSyn_00004]
# ---------------------------------------------------------------------------
CANTSYN_GLOBAL_TIME_DOMAIN = ContainerDef(
    name="CanTSynGlobalTimeDomain",
    multiplicity="1..*",
    description="[ECUC_CanTSyn_00004] Per-domain configuration (one per CAN time sync domain)",
    parameters=[
        ParamDef("CanTSynEnableTimeValidation", ParamType.BOOLEAN, "0..1",
                 description="[ECUC_CanTSyn_00051] Enable time recording for Time Validation per domain"),
        ParamDef("CanTSynGlobalTimeDomainId", ParamType.INTEGER, "1",
                 range_min=0, range_max=31,
                 description="[ECUC_CanTSyn_00005] Global Time Domain ID (0-15 sync, 16-31 offset)"),
        ParamDef("CanTSynGlobalTimeNetworkSegmentId", ParamType.INTEGER, "0..1",
                 range_min=0, range_max=255,
                 description="[ECUC_CanTSyn_00052] Network segment ID for Time Validation"),
        ParamDef("CanTSynGlobalTimeSecureTmacLength", ParamType.INTEGER, "1",
                 range_min=0, range_max=16, default=0,
                 description="[ECUC_CanTSyn_00046] (draft) Truncated MAC byte length; 0=no auth"),
        ParamDef("CanTSynUseExtendedMsgFormat", ParamType.BOOLEAN, "1",
                 default=False,
                 description="[ECUC_CanTSyn_00042] Use 16-byte CAN FD msg format"),
        ParamDef("CanTSynSynchronizedTimeBaseRef", ParamType.REFERENCE, "1",
                 ecuc_dest="ECUC-REFERENCE-DEF",
                 description="[ECUC_CanTSyn_00022] Reference to StbMSynchronizedTimeBase"),
    ],
    sub_containers=[
        CANTSYN_FUP_DATA_ID_LIST,
        CANTSYN_SYNC_DATA_ID_LIST,
        CANTSYN_OFS_DATA_ID_LIST,
        CANTSYN_OFNS_DATA_ID_LIST,
        CANTSYN_GLOBAL_TIME_MASTER,
        CANTSYN_GLOBAL_TIME_SLAVE,
    ],
)

# ---------------------------------------------------------------------------
#  Top-level module schema  [ECUC_CanTSyn_00001]
# ---------------------------------------------------------------------------
CANTSYN_MODULE = ContainerDef(
    name="CanTSyn",
    multiplicity="1",
    description="[ECUC_CanTSyn_00001] AUTOSAR CAN Time Synchronization module (R20-11)",
    sub_containers=[
        CANTSYN_GENERAL,
        CANTSYN_GLOBAL_TIME_DOMAIN,
    ],
)

# ---------------------------------------------------------------------------
#  Helper: flatten all parameter names for quick lookup
# ---------------------------------------------------------------------------
def _collect_params(container: ContainerDef, prefix: str = "") -> dict[str, ParamDef]:
    path = f"{prefix}/{container.name}" if prefix else container.name
    result: dict[str, ParamDef] = {}
    for p in container.parameters:
        result[p.name] = p
    for sc in container.sub_containers:
        result.update(_collect_params(sc, path))
    return result


ALL_PARAMS: dict[str, ParamDef] = _collect_params(CANTSYN_MODULE)
"""Flat dict of every known CanTSyn parameter name -> ParamDef."""

ALL_PARAM_NAMES: list[str] = sorted(ALL_PARAMS.keys())
"""Sorted list of all known CanTSyn parameter names."""


def validate_value(param_name: str, value: Any) -> tuple[bool, str]:
    """Validate a parameter value against its schema definition."""
    if param_name not in ALL_PARAMS:
        return False, f"Unknown parameter: {param_name}"

    pdef = ALL_PARAMS[param_name]

    if pdef.param_type == ParamType.BOOLEAN:
        if str(value).lower() not in ("true", "false", "0", "1"):
            return False, f"{param_name}: expected boolean, got '{value}'"

    elif pdef.param_type == ParamType.INTEGER:
        try:
            v = int(value)
            if pdef.range_min is not None and v < pdef.range_min:
                return False, f"{param_name}: {v} < min {pdef.range_min}"
            if pdef.range_max is not None and v > pdef.range_max:
                return False, f"{param_name}: {v} > max {pdef.range_max}"
        except (ValueError, TypeError):
            return False, f"{param_name}: expected integer, got '{value}'"

    elif pdef.param_type == ParamType.FLOAT:
        try:
            v = float(value)
            if pdef.range_min is not None and v < pdef.range_min:
                return False, f"{param_name}: {v} < min {pdef.range_min}"
            if pdef.range_max is not None and v > pdef.range_max:
                return False, f"{param_name}: {v} > max {pdef.range_max}"
        except (ValueError, TypeError):
            return False, f"{param_name}: expected float, got '{value}'"

    elif pdef.param_type == ParamType.ENUM:
        if pdef.allowed_values and str(value) not in pdef.allowed_values:
            return False, f"{param_name}: '{value}' not in {pdef.allowed_values}"

    return True, ""