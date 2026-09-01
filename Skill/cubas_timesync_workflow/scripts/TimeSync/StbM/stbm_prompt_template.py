"""LLM prompt templates for STBM parameter extraction."""
from __future__ import annotations

import logging
import re

from .stbm_schema import ALL_PARAM_NAMES, ALL_PARAMS, ParamType

logger = logging.getLogger("timesync.prompt")

MAX_CHUNK_SIZE = 12000

_RELEVANCE_KEYWORDS = re.compile(
    r"StbM|STBM|stbm"
    r"|Synchronized\s*Time"
    r"|time\s*base\s*manager"
    r"|TimeBase"
    r"|time\s*correction"
    r"|rate\s*correction"
    r"|offset\s*correction"
    r"|time\s*recording"
    r"|time\s*validation"
    r"|time\s*leap"
    r"|sync\s*loss"
    r"|notification\s*customer"
    r"|local\s*time\s*clock"
    r"|MainFunction\s*Period",
    re.IGNORECASE,
)


def _chunk_is_relevant(text: str) -> bool:
    """Fast check whether a chunk likely contains STBM-related content."""
    if _RELEVANCE_KEYWORDS.search(text):
        return True
    text_lower = text.lower()
    for pname in ALL_PARAM_NAMES:
        if pname.lower() in text_lower:
            return True
    return False


def build_extraction_prompt(doc_text: str) -> str:
    """Build the system + user prompt for extracting STBM parameters."""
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
            type_info = f"float[s]" if pdef.unit == "s" else "float"

        default_str = f", default={pdef.default}" if pdef.default is not None else ""
        lines.append(f"  - {name}: {type_info}{default_str}")

    return "\n".join(lines)


SYSTEM_PROMPT = """\
You are an AUTOSAR STBM (Synchronized Time-Base Manager) configuration expert.

Your task: Extract STBM ECUC configuration parameter values from a requirements document.

## Known STBM Parameters
{param_reference}

## Rules
1. Only extract parameters that are EXPLICITLY mentioned with a concrete value in the text.
2. Look for ALL of these patterns (they appear frequently in AUTOSAR requirement documents):
   - "StbMXxx is set to VALUE"
   - "StbMXxx = VALUE"
   - "StbMXxx shall be VALUE"
   - "StbMXxx shall be = VALUE"
   - "StbMXxx to be VALUE"
   - "StbMXxx set to VALUE"
   - "configure StbMXxx to VALUE"
   - Table rows with parameter name and value columns
3. Map parameter names exactly to the known list above (case-sensitive).
4. If a value has a unit (e.g. "0.005s", "5ms", "125ms", "100us"), convert to seconds for float parameters.
   Examples: "0.005s" → 0.005, "125ms" → 0.125, "5ms" → 0.005
5. For boolean parameters, normalize to "true" or "false". Accept TRUE/FALSE/True/False.
6. Group parameters by their time base name if identifiable (e.g. "StbMSynchronizedTimeBase_RTC").
7. If the document mentions multiple time bases, keep them separate.
8. Do NOT invent or assume parameter values not explicitly stated.
9. IMPORTANT: Even if a parameter appears only once in the text, extract it. Do not skip any parameter that has an explicit value.

## Output Format
Return ONLY a JSON object with this structure:
```json
{{
  "global": {{
    "StbMGeneral": {{
      "param_name": "value",
      ...
    }}
  }},
  "time_bases": {{
    "TimeBaseName_or_ID": {{
      "StbMSynchronizedTimeBase": {{
        "param_name": "value",
        ...
      }},
      "StbMTimeCorrection": {{
        "param_name": "value",
        ...
      }},
      "StbMLocalTimeClock": {{
        "param_name": "value",
        ...
      }}
    }}
  }},
  "requirements": [
    {{
      "req_id": "requirement ID if found",
      "parameter": "StbMXxx",
      "value": "extracted value",
      "original_text": "brief quote from document"
    }}
  ]
}}
```

If no STBM parameters are found, return: {{"global": {{}}, "time_bases": {{}}, "requirements": []}}
"""

USER_PROMPT = """\
Extract all STBM configuration parameters from the following document:

---
{document_text}
---

Return the JSON result only, no additional explanation.
"""