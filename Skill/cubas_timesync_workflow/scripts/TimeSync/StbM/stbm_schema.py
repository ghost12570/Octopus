"""STBM ECUC parameter schema derived from AUTOSAR CP R23-11 specification.

Defines all containers, parameters, types, ranges, and defaults so that:
- LLM prompts know which parameters to extract
- Extracted values can be validated
- ARXML writer knows the DEFINITION-REF paths and XML element types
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
    multiplicity: str = "1"          # "1", "0..1", "0..*", "1..*"
    default: Optional[Any] = None
    allowed_values: list[str] = field(default_factory=list)
    range_min: Optional[float] = None
    range_max: Optional[float] = None
    unit: str = ""
    description: str = ""
    ecuc_dest: str = ""              # DEST attribute in DEFINITION-REF

    @property
    def is_optional(self) -> bool:
        return self.multiplicity.startswith("0")

    @property
    def ecuc_def_suffix(self) -> str:
        """Maps ParamType to the ECUC DEFINITION-REF DEST attribute."""
        if self.ecuc_dest:
            return self.ecuc_dest
        return {
            ParamType.BOOLEAN: "ECUC-BOOLEAN-PARAM-DEF",
            ParamType.INTEGER: "ECUC-INTEGER-PARAM-DEF",
            ParamType.FLOAT: "ECUC-FLOAT-PARAM-DEF",
            ParamType.ENUM: "ECUC-ENUMERATION-PARAM-DEF",
            ParamType.FUNCTION_NAME: "ECUC-FUNCTION-NAME-DEF",
            ParamType.REFERENCE: "ECUC-CHOICE-REFERENCE-DEF",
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
ECUC_MODULE_DEF = "/AUTOSAR_StbM/EcucModuleDefs/StbM"

def _def_path(container: str, param: str = "") -> str:
    """Build DEFINITION-REF path."""
    base = f"{ECUC_MODULE_DEF}/{container}"
    return f"{base}/{param}" if param else base

# ---------------------------------------------------------------------------
#  StbMGeneral
# ---------------------------------------------------------------------------
STBM_GENERAL = ContainerDef(
    name="StbMGeneral",
    multiplicity="1",
    description="General STBM configuration",
    parameters=[
        ParamDef("StbMDevErrorDetect", ParamType.BOOLEAN, "1", default=False,
                 description="Enable/disable development error detection"),
        ParamDef("StbMMainFunctionPeriod", ParamType.FLOAT, "1",
                 range_min=0.0, unit="s",
                 description="Period of StbM_MainFunction in seconds"),
        ParamDef("StbMTimeRecordingSupport", ParamType.BOOLEAN, "1",
                 description="Enable time precision measurement recording"),
        ParamDef("StbMTimerStartThreshold", ParamType.FLOAT, "0..1",
                 range_min=0.0, unit="s",
                 description="GPT timer start threshold for notifications"),
        ParamDef("StbMVersionInfoApi", ParamType.BOOLEAN, "1", default=False,
                 description="Enable StbM_GetVersionInfo API"),
        ParamDef("StbMGetCurrentTimeExtendedAvailable", ParamType.BOOLEAN, "0..1",
                 description="Obsolete: 64-bit GetCurrentTime variant"),
    ],
)

# ---------------------------------------------------------------------------
#  StbMLocalTimeClock (sub-container of StbMSynchronizedTimeBase)
# ---------------------------------------------------------------------------
STBM_LOCAL_TIME_CLOCK = ContainerDef(
    name="StbMLocalTimeClock",
    multiplicity="0..1",
    description="Local time hardware configuration",
    parameters=[
        ParamDef("StbMClockFrequency", ParamType.INTEGER, "0..1",
                 range_min=0, range_max=4294967295, unit="Hz",
                 description="Hardware clock frequency"),
        ParamDef("StbMClockPrescaler", ParamType.INTEGER, "0..1",
                 range_min=0, range_max=4294967295,
                 description="Clock prescaler"),
        ParamDef("StbMLocalTimeHardware", ParamType.REFERENCE, "1",
                 ecuc_dest="ECUC-CHOICE-REFERENCE-DEF",
                 description="Reference to local time hardware (OsCounter, GptChannel, EthTSyn, CanTSyn)"),
    ],
)

# ---------------------------------------------------------------------------
#  StbMTimeCorrection (sub-container of StbMSynchronizedTimeBase)
# ---------------------------------------------------------------------------
STBM_TIME_CORRECTION = ContainerDef(
    name="StbMTimeCorrection",
    multiplicity="0..1",
    description="Rate/offset correction configuration",
    parameters=[
        ParamDef("StbMAllowMasterRateCorrection", ParamType.BOOLEAN, "0..1",
                 default=False,
                 description="Allow StbM_SetRateCorrection API"),
        ParamDef("StbMMasterRateDeviationMax", ParamType.INTEGER, "0..1",
                 range_min=0, range_max=32000, default=0, unit="ppm",
                 description="Max absolute rate deviation from master API"),
        ParamDef("StbMOffsetCorrectionAdaptionInterval", ParamType.FLOAT, "0..1",
                 range_min=0.0, unit="s",
                 description="Interval for adaptive offset/rate cancellation"),
        ParamDef("StbMOffsetCorrectionJumpThreshold", ParamType.FLOAT, "0..1",
                 range_min=0.0, unit="s",
                 description="Below: linear correction; above: jump"),
        ParamDef("StbMRateCorrectionMeasurementDuration", ParamType.FLOAT, "0..1",
                 range_min=0.0, default=1.0, unit="s",
                 description="Window for slave rate measurement"),
        ParamDef("StbMRateCorrectionsPerMeasurementDuration", ParamType.INTEGER, "0..1",
                 range_min=1, range_max=65535, default=1,
                 description="Parallel rate measurements"),
        ParamDef("StbMRateCorrectionThreshold", ParamType.INTEGER, "0..1",
                 range_min=0, range_max=32000, default=0,
                 description="Rate deviation limit (0 = off)"),
    ],
)

# ---------------------------------------------------------------------------
#  StbMTimeRecording (sub-container of StbMSynchronizedTimeBase)
# ---------------------------------------------------------------------------
STBM_TIME_RECORDING = ContainerDef(
    name="StbMTimeRecording",
    multiplicity="0..1",
    description="Precision measurement recording",
    parameters=[
        ParamDef("StbMSyncTimeRecordTableBlockCount", ParamType.INTEGER, "1",
                 range_min=0, range_max=65535,
                 description="Sync record table block count"),
        ParamDef("StbMOffsetTimeRecordTableBlockCount", ParamType.INTEGER, "1",
                 range_min=0, range_max=65535,
                 description="Offset record table block count"),
        ParamDef("StbMSyncTimeRecordBlockCallback", ParamType.FUNCTION_NAME, "0..1",
                 description="Callback for sync TB measurement data"),
        ParamDef("StbMOffsetTimeRecordBlockCallback", ParamType.FUNCTION_NAME, "0..1",
                 description="Callback for offset TB measurement data"),
    ],
)

# ---------------------------------------------------------------------------
#  StbMTimeValidation (sub-container of StbMSynchronizedTimeBase)
# ---------------------------------------------------------------------------
STBM_TIME_VALIDATION = ContainerDef(
    name="StbMTimeValidation",
    multiplicity="0..1",
    description="Time validation configuration",
    parameters=[
        ParamDef("StbMTimeValidationRecordTableBlockCount", ParamType.INTEGER, "1",
                 range_min=0, range_max=65535,
                 description="Time validation record table size"),
    ],
)

# ---------------------------------------------------------------------------
#  StbMTimeValidationThresholds (sub of StbMSynchronizedTimeBase) - draft
# ---------------------------------------------------------------------------
STBM_TIME_VALIDATION_THRESHOLDS = ContainerDef(
    name="StbMTimeValidationThresholds",
    multiplicity="0..1",
    description="Time validation thresholds (draft)",
    parameters=[
        ParamDef("StbMPdelayValidationThreshold", ParamType.FLOAT, "0..1",
                 range_min=0.0, unit="s",
                 description="Max allowed Pdelay"),
        ParamDef("StbMRateJitterThreshold", ParamType.FLOAT, "0..1",
                 range_min=0.0,
                 description="Max rate jitter"),
        ParamDef("StbMRateWanderIntervalWindow", ParamType.INTEGER, "0..1",
                 range_min=0, range_max=255,
                 description="Sample window for rate wander"),
        ParamDef("StbMRateWanderThreshold", ParamType.FLOAT, "0..1",
                 range_min=0.0,
                 description="Max rate wander"),
    ],
)

# ---------------------------------------------------------------------------
#  StbMNotificationCustomer (sub of StbMSynchronizedTimeBase)
# ---------------------------------------------------------------------------
STBM_NOTIFICATION_CUSTOMER = ContainerDef(
    name="StbMNotificationCustomer",
    multiplicity="0..*",
    description="Per-customer time notification",
    parameters=[
        ParamDef("StbMNotificationCustomerId", ParamType.INTEGER, "1",
                 range_min=0, range_max=65535,
                 description="Notification customer ID"),
        ParamDef("StbMTimeNotificationCallback", ParamType.FUNCTION_NAME, "0..1",
                 description="Callback when configured time is reached"),
    ],
)

# ---------------------------------------------------------------------------
#  StbMFallbackTimeClock (sub of StbMSynchronizedTimeBase) - draft
# ---------------------------------------------------------------------------
STBM_FALLBACK_TIME_CLOCK = ContainerDef(
    name="StbMFallbackTimeClock",
    multiplicity="0..1",
    description="Fallback virtual local time (draft)",
    parameters=[
        ParamDef("StbMFallbackTimeClockFrequency", ParamType.INTEGER, "0..1",
                 range_min=0, range_max=4294967295, unit="Hz",
                 description="Fallback clock frequency"),
        ParamDef("StbMFallbackTimeClockPrescaler", ParamType.INTEGER, "0..1",
                 range_min=0, range_max=4294967295,
                 description="Fallback clock prescaler"),
        ParamDef("StbMFallbackTimeHardware", ParamType.REFERENCE, "1",
                 ecuc_dest="ECUC-CHOICE-REFERENCE-DEF",
                 description="Reference to fallback hardware"),
    ],
)

# ---------------------------------------------------------------------------
#  StbMSynchronizedTimeBase (main per-TB container)
# ---------------------------------------------------------------------------
STBM_SYNCHRONIZED_TIME_BASE = ContainerDef(
    name="StbMSynchronizedTimeBase",
    multiplicity="1..*",
    description="Per-time-base configuration",
    parameters=[
        ParamDef("StbMSynchronizedTimeBaseIdentifier", ParamType.INTEGER, "1",
                 range_min=0, range_max=65535,
                 description="Unique time base ID (0-15 for sync, 16-31 for offset, etc.)"),
        ParamDef("StbMSynchronizedTimeBaseType", ParamType.ENUM, "1",
                 allowed_values=["TBTYPE_OFFSET", "TBTYPE_PURELOCAL", "TBTYPE_SYNCHRONIZED"],
                 default="TBTYPE_SYNCHRONIZED",
                 description="Time base kind (draft)"),
        ParamDef("StbMIsSystemWideGlobalTimeMaster", ParamType.BOOLEAN, "1",
                 description="This TB is system-wide Global Time Master"),
        ParamDef("StbMAllowSystemWideGlobalTimeMaster", ParamType.BOOLEAN, "0..1",
                 description="Post-build: allow system-wide GTM ports"),
        ParamDef("StbMNotificationInterface", ParamType.ENUM, "1",
                 allowed_values=["CALLBACK", "CALLBACK_AND_SR_INTERFACE",
                                 "NO_NOTIFICATION", "SR_INTERFACE"],
                 description="Status notification delivery method"),
        ParamDef("StbMStatusNotificationCallback", ParamType.FUNCTION_NAME, "0..1",
                 description="Callback for status events"),
        ParamDef("StbMStatusNotificationMask", ParamType.INTEGER, "0..1",
                 range_min=0, range_max=4294967295, default=0,
                 description="Initial notification mask"),
        ParamDef("StbMStoreTimebaseNonVolatile", ParamType.ENUM, "0..1",
                 allowed_values=["NO_STORAGE", "STORAGE"],
                 description="NvRam storage for time base"),
        ParamDef("StbMCyclicBackupInterval", ParamType.FLOAT, "0..1",
                 range_min=0.0, range_max=65535.0, unit="s",
                 description="NvM backup interval"),
        ParamDef("StbMSyncLossTimeout", ParamType.FLOAT, "0..1",
                 range_min=0.0, unit="s",
                 description="Sync loss timeout"),
        ParamDef("StbMTimeLeapFutureThreshold", ParamType.FLOAT, "0..1",
                 range_min=0.0, unit="s",
                 description="Max positive time leap (future)"),
        ParamDef("StbMTimeLeapPastThreshold", ParamType.FLOAT, "0..1",
                 range_min=0.0, unit="s",
                 description="Max negative time leap (past)"),
        ParamDef("StbMClearTimeleapCount", ParamType.INTEGER, "0..1",
                 range_min=1, range_max=65535, default=1,
                 description="Updates within leap thresholds to clear TIMELEAP bits"),
        ParamDef("StbMMaxProgressionMismatchThreshold", ParamType.FLOAT, "1",
                 range_min=0.0, unit="s",
                 description="Max local vs fallback time diff (draft)"),
        ParamDef("StbMOffsetTimeBase", ParamType.REFERENCE, "0..1",
                 ecuc_dest="ECUC-REFERENCE-DEF",
                 description="Underlying sync TB for offset TB"),
        ParamDef("StbMSourceTimeBase", ParamType.REFERENCE, "0..1",
                 ecuc_dest="ECUC-REFERENCE-DEF",
                 description="Source TB for cloning"),
    ],
    sub_containers=[
        STBM_LOCAL_TIME_CLOCK,
        STBM_TIME_CORRECTION,
        STBM_TIME_RECORDING,
        STBM_TIME_VALIDATION,
        STBM_TIME_VALIDATION_THRESHOLDS,
        STBM_NOTIFICATION_CUSTOMER,
        STBM_FALLBACK_TIME_CLOCK,
    ],
)

# ---------------------------------------------------------------------------
#  StbMTriggeredCustomer
# ---------------------------------------------------------------------------
STBM_TRIGGERED_CUSTOMER = ContainerDef(
    name="StbMTriggeredCustomer",
    multiplicity="0..*",
    description="OS schedule table synchronization",
    parameters=[
        ParamDef("StbMTriggeredCustomerPeriod", ParamType.INTEGER, "1",
                 range_min=0, range_max=4294967295, unit="us",
                 description="Trigger period for StbM_MainFunction"),
        ParamDef("StbMOSScheduleTableRef", ParamType.REFERENCE, "1",
                 ecuc_dest="ECUC-REFERENCE-DEF",
                 description="Reference to OsScheduleTable"),
        ParamDef("StbMSynchronizedTimeBaseRef", ParamType.REFERENCE, "1",
                 ecuc_dest="ECUC-REFERENCE-DEF",
                 description="Reference to StbMSynchronizedTimeBase"),
    ],
)

# ---------------------------------------------------------------------------
#  Top-level module schema
# ---------------------------------------------------------------------------
STBM_MODULE = ContainerDef(
    name="StbM",
    multiplicity="1",
    description="AUTOSAR Synchronized Time-Base Manager module",
    sub_containers=[
        STBM_GENERAL,
        STBM_SYNCHRONIZED_TIME_BASE,
        STBM_TRIGGERED_CUSTOMER,
    ],
)

# ---------------------------------------------------------------------------
#  Helper: flatten all parameter names for quick lookup
# ---------------------------------------------------------------------------
def _collect_params(container: ContainerDef, prefix: str = "") -> dict[str, ParamDef]:
    """Recursively collect all parameters with their container path."""
    path = f"{prefix}/{container.name}" if prefix else container.name
    result: dict[str, ParamDef] = {}
    for p in container.parameters:
        result[p.name] = p
    for sc in container.sub_containers:
        result.update(_collect_params(sc, path))
    return result


ALL_PARAMS: dict[str, ParamDef] = _collect_params(STBM_MODULE)
"""Flat dict of every known STBM parameter name -> ParamDef."""

ALL_PARAM_NAMES: list[str] = sorted(ALL_PARAMS.keys())
"""Sorted list of all known STBM parameter names."""


def validate_value(param_name: str, value: Any) -> tuple[bool, str]:
    """Validate a parameter value against its schema definition.

    Returns (is_valid, error_message).
    """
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