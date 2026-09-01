#!/usr/bin/env python3
"""CanTSyn tool — extract CAN Time Sync parameters from documents and apply to ARXML.

Usage:
    # Phase 1: Extract parameters from a requirements document
    python cantsyn_main.py extract --input doc.pdf [--output-dir output/]

    # Phase 2: Apply confirmed parameters to an existing ARXML
    python cantsyn_main.py apply --params params.json --arxml old.arxml [--output new.arxml]
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent          # skills/cubas_timesync_workflow/scripts/TimeSync/CanTSyn
TIMESYNC_DIR = TOOL_DIR.parent                      # skills/cubas_timesync_workflow/scripts/TimeSync
SCRIPTS_DIR = TIMESYNC_DIR.parent                   # skills/cubas_timesync_workflow/scripts
for p in (SCRIPTS_DIR, TIMESYNC_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def _setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def cmd_extract(args):
    """Extract CanTSyn parameters from a document."""
    from CanTSyn.cantsyn_llm_extractor import extract_params_from_file

    result = extract_params_from_file(
        input_file=args.input,
        output_dir=args.output_dir,
        config_profile=args.llm_config,
    )

    n_global = sum(len(v) for v in result.get("global", {}).values() if isinstance(v, dict))
    n_td = sum(
        sum(len(p) for p in c.values() if isinstance(p, dict))
        for c in result.get("time_domains", {}).values()
        if isinstance(c, dict)
    )
    n_reqs = len(result.get("requirements", []))
    warnings = result.get("_validation_warnings", [])

    print(f"\n  Extraction complete:")
    print(f"    Global parameters:      {n_global}")
    print(f"    TimeDomain parameters:  {n_td}")
    print(f"    Requirements traced:    {n_reqs}")
    if warnings:
        print(f"    Validation warnings:    {len(warnings)}")
    print(f"    Output: {args.output_dir or TOOL_DIR / 'output'}")

    return json.dumps({
        "success": True,
        "global_params": n_global,
        "timedomain_params": n_td,
        "requirements": n_reqs,
        "warnings": len(warnings),
    })


def cmd_apply(args):
    """Apply extracted parameters to an ARXML file."""
    from CanTSyn.cantsyn_arxml_writer import apply_params_to_arxml

    output_path, changes = apply_params_to_arxml(
        params_file=args.params,
        arxml_file=args.arxml,
        output_file=args.output,
    )

    print(f"\n  Apply complete:")
    print(f"    Changes applied: {len(changes)}")
    for c in changes:
        print(f"      - {c}")
    print(f"    Output: {output_path}")

    return json.dumps({
        "success": True,
        "changes": len(changes),
        "output_file": output_path,
        "details": changes,
    })


def main():
    _setup_logging()

    parser = argparse.ArgumentParser(
        prog="cantsyn_main.py",
        description="CanTSyn — Extract CAN Time Sync parameters from documents and apply to ARXML",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_extract = subparsers.add_parser("extract", help="Extract CanTSyn parameters from a document")
    p_extract.add_argument("--input", "-i", required=True, help="Input document (PDF/Word/Email)")
    p_extract.add_argument("--output-dir", "-o", default=None, help="Output directory (default: output/)")
    p_extract.add_argument("--llm-config", default=None, help="LLM config profile name")

    p_apply = subparsers.add_parser("apply", help="Apply parameters to ARXML")
    p_apply.add_argument("--params", "-p", required=True, help="JSON parameter file from extract step")
    p_apply.add_argument("--arxml", "-a", required=True, help="Existing ARXML file to modify")
    p_apply.add_argument("--output", "-o", default=None, help="Output ARXML path (default: output/<name>_new.arxml)")

    args = parser.parse_args()

    try:
        if args.command == "extract":
            result = cmd_extract(args)
        elif args.command == "apply":
            result = cmd_apply(args)
        else:
            parser.print_help()
            sys.exit(1)

        print(result)
    except Exception as e:
        logging.getLogger("cantsyn").exception("Error")
        print(json.dumps({"success": False, "error": str(e)}))
        sys.exit(1)


if __name__ == "__main__":
    main()