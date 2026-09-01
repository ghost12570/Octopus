"""LLM prompt templates for CanTSyn parameter extraction."""
from __future__ import annotations

import logging
import re

from .cantsyn_schema import ALL_PARAM_NAMES, ALL_PARAMS, ParamType

logger = logging.getLogger("cantsyn.prompt")

MAX_CHUNK_SIZE = 12000

_RELEVANCE_KEYWORDS = re.compile(
    r"CanTSyn|CANTSYN|cantsyn"
    r"|CAN\s*Time\s*Sync"
    r"|Time\s*Sync.*CAN"
    r"|TimeDomain"
    r"|time\s*domain"
    r"|time\s*master"
    r"|time\s*slave"
    r"|CRC_SUPPORTED|CRC_VALIDATED|CRC_NOT_SUPPORTED|CRC_NOT_VALIDATED"
    r"|SYNC\s*message|FUP\s*message|OFS\s*message|OFNS\s*message"
    r"|DataIDList"
    r"|FollowUpTimeout"
    r"|TxPeriod"
    r"|DebounceTime"
    r"|ImmediateTimeSync"
    r"|SequenceCounter"
    r"|TxCrcSecured|RxCrcValidated",
    re.IGNORECASE,
)


def _chunk_is_relevant(text: str) -> bool:
    """Fast check whether a chunk likely contains CanTSyn-related content."""
    if _RELEVANCE_KEYWORDS.search(text):
        return True
    text_lower = text.lower()
    for pname in ALL_PARAM_NAMES:
        if pname.lower() in text_lower:
            return True
    return False


def build_extraction_prompt(doc_text: str) -> str:
    """Build the system + user prompt for extracting CanTSyn parameters."""
    param_list = _build_param_reference()
    system = SYSTEM_PROMPT.format(param_reference=param_list)

    if len(doc_text) > MAX_CHUNK_SIZE:
        doc_text = doc_text[:MAX_CHUNK_SIZE] + "\n\n... [truncated] ..."

    user = USER_PROMPT.format(document_text=doc_text)
    return system + "\n\n" + user


def build_chunk_prompts(doc_text: str) -> list[str]:
    """Split long documents into chunk prompts, skipping irrelevant chunks."""
    if len(doc_text) <= MAX_CHUNK_SIZE:
        return [build_extraction_prompt(doc_text)]

    raw_chunks = []
    for i in range(0, len(doc_text), MAX_CHUNK_SIZE):
        raw_chunks.append(doc_text[i:i + MAX_CHUNK_SIZE])

    total = len(raw_chunks)
    relevant = [c for c in raw_chunks if _chunk_is_relevant(c)]
    skipped = total - len(relevant)

    if skipped > 0:
        logger.info(
            "Keyword pre-filter: %d/%d chunks relevant, %d skipped",
            len(relevant), total, skipped,
        )

    if not relevant:
        logger.warning("No relevant chunks found; sending first chunk as fallback")
        relevant = raw_chunks[:1]

    return [build_extraction_prompt(c) for c in relevant]


def _build_param_reference() -> str:
    """Build a compact parameter reference table for the LLM."""
    lines = []
    for name in ALL_PARAM_NAMES:
        pdef = ALL_PARAMS[name]
        type_info = pdef.param_type.value
        if pdef.param_type == ParamType.ENUM and pdef.allowed_values:
            type_info = f"enum({', '.join(pdef.allowed_values)})"
        elif pdef.param_type == ParamType.INTEGER:
            parts = []
            if pdef.range_min is not None:
                parts.append(str(int(pdef.range_min)))
            if pdef.range_max is not None:
                parts.append(str(int(pdef.range_max)))
            if parts:
                type_info = f"int[{' .. '.join(parts)}]"
        elif pdef.param_type == ParamType.FLOAT:
            type_info = "float[s]" if pdef.unit == "s" else "float"

        default_str = f", default={pdef.default}" if pdef.default is not None else ""
        lines.append(f"  - {name}: {type_info}{default_str}")

    return "\n".join(lines)


SYSTEM_PROMPT = """\
You are an AUTOSAR CanTSyn (CAN Time Synchronization) configuration expert.

Your task: Extract CanTSyn ECUC configuration parameter values from a requirements document.

## Known CanTSyn Parameters
{param_reference}

## Container Hierarchy (AUTOSAR CP R20-11)
- CanTSynGeneral (global settings)
- CanTSynGlobalTimeDomain (per CAN time domain, can have multiple)
  - CanTSynGlobalTimeMaster (master role for this domain)
    - CanTSynGlobalTimeMasterPdu (Tx PDU reference + handle ID)
  - CanTSynGlobalTimeSlave (slave role for this domain)
    - CanTSynGlobalTimeSlavePdu (Rx PDU reference + handle ID)
  - CanTSynGlobalTimeSyncDataIDList → CanTSynGlobalTimeSyncDataIDListElement (16 entries)
  - CanTSynGlobalTimeFupDataIDList → CanTSynGlobalTimeFupDataIDListElement (16 entries)
  - CanTSynGlobalTimeOfsDataIDList → CanTSynGlobalTimeOfsDataIDListElement (16 entries)
  - CanTSynGlobalTimeOfnsDataIDList → CanTSynGlobalTimeOfnsDataIDListElement (16 entries)

## Rules
1. Only extract parameters that are EXPLICITLY mentioned with a concrete value in the text.
2. Look for ALL of these patterns (they appear frequently in AUTOSAR requirement documents):
   - "CanTSynXxx is set to VALUE"
   - "CanTSynXxx = VALUE"
   - "CanTSynXxx shall be VALUE"
   - "CanTSynXxx shall be = VALUE"
   - "CanTSynXxx to be VALUE"
   - "CanTSynXxx set to VALUE"
   - "configure CanTSynXxx to VALUE"
   - Table rows with parameter name and value columns
3. Map parameter names exactly to the known list above (case-sensitive).
4. If a value has a unit (e.g. "0.005s", "5ms", "125ms", "100us"), convert to seconds for float parameters.
   Examples: "0.005s" → 0.005, "125ms" → 0.125, "5ms" → 0.005
5. For boolean parameters, normalize to "true" or "false". Accept TRUE/FALSE/True/False.
6. For enum parameters like CanTSynGlobalTimeTxCrcSecured and CanTSynRxCrcValidated, extract the exact enum value (e.g. CRC_SUPPORTED, CRC_VALIDATED, CRC_NOT_VALIDATED, CRC_IGNORED, CRC_OPTIONAL).
7. Group parameters by their time domain name if identifiable.
8. CRITICAL — Master vs Slave role awareness:
   Master-ONLY parameters (only valid when ECU is Time Master for this domain):
     CanTSynCyclicMsgResumeTime, CanTSynGlobalTimeDebounceTime,
     CanTSynGlobalTimeTxCrcSecured, CanTSynGlobalTimeTxPeriod,
     CanTSynImmediateTimeSync, CanTSynTxTmacCalculated,
     CanTSynMasterConfirmationTimeout
   Slave-ONLY parameters (only valid when ECU is Time Slave for this domain):
     CanTSynGlobalTimeFollowUpTimeout, CanTSynGlobalTimeMinMsgGap,
     CanTSynGlobalTimeSequenceCounterJumpWidth,
     CanTSynRxCrcValidated, CanTSynRxTmacValidated
   Place Master params under "CanTSynGlobalTimeMaster" and Slave params under "CanTSynGlobalTimeSlave".
   If the document states the ECU is a Time Master, do NOT extract Slave-only params, and vice versa.
   If the role is unclear, extract both and let the downstream tool filter.
9. Do NOT invent or assume parameter values not explicitly stated.
10. IMPORTANT: Even if a parameter appears only once in the text, extract it. Do not skip any parameter that has an explicit value.

## Output Format
Return ONLY a JSON object with this structure:
```json
{{
  "global": {{
    "CanTSynGeneral": {{
      "param_name": "value",
      ...
    }}
  }},
  "time_domains": {{
    "DomainName_or_ID": {{
      "CanTSynGlobalTimeDomain": {{
        "param_name": "value",
        ...
      }},
      "CanTSynGlobalTimeMaster": {{
        "param_name": "value",
        ...
      }},
      "CanTSynGlobalTimeSlave": {{
        "param_name": "value",
        ...
      }}
    }}
  }},
  "requirements": [
    {{
      "req_id": "requirement ID if found",
      "parameter": "CanTSynXxx",
      "value": "extracted value",
      "original_text": "brief quote from document"
    }}
  ]
}}
```

If no CanTSyn parameters are found, return: {{"global": {{}}, "time_domains": {{}}, "requirements": []}}
"""

USER_PROMPT = """\
Extract all CanTSyn configuration parameters from the following document:

---
{document_text}
---

Return the JSON result only, no additional explanation.
"""