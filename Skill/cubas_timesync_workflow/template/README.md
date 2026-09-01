# TimeSync Demo Template ARXMLs

Last refreshed: 2026-05-09

## What's here

Two ECUC-XML files used as the `[Demo]` baseline option in the
`timesync_extract` flow when:

- the active SARA project's `Input/` directory does **not** contain
  `<Module>_EcucValues.arxml`, **or**
- the user explicitly picks "Demo template" in the baseline-selection
  bubble even when a real one exists (testing / smoke).

| File | Module | Lifted from |
|---|---|---|
| `EcucValues_StbM_Template.arxml` | StbM | `workspace/HorizonJ6/ZEEKR/CC1E/ETAS/Input/StbM_EcucValues.arxml` |
| `EcucValues_CanTSyn_Template.arxml` | CanTSyn | `workspace/HorizonJ6/ZEEKR/CC1E/ETAS/Input/CanTSyn_EcucValues.arxml` |

## Why ZEEKR CC1E specifically

These are the only fully-populated, real-project StbM/CanTSyn ECUC
configurations the team had on hand at template-introduction time
(2026-05-09). They are **not** intentionally generic.

Concretely they carry ZEEKR-specific identifiers like:

- `TimeBase` names (e.g. concrete TB ids in `StbMSynchronizedTimeBase`)
- `TimeDomain` ids and CanTSyn TX/RX message-name references
- Any project-specific PDU references in the CanTSyn file

For the `[Demo]` use case (extract picks a baseline so it can compute
the `ARXML 现有值` / `Diff` columns in the output Excel) this is fine —
the worst case is the `Diff` column shows "CHANGED" against ZEEKR
values, which a user starting from scratch can simply ignore.

## Making them more generic (optional manual cleanup)

If a future maintainer wants a true vendor-neutral skeleton:

1. Open the file in any text editor (or AEEE Pro).
2. Inside `<ECUC-CONTAINER-VALUE>` blocks, blank out concrete values
   for `*-IDENTIFIER`, `*-MAIN-TIME-BASE-REF` and similar
   project-specific references — keep the container hierarchy intact.
3. Re-run the extract smoke (see `skills/cubas_timesync_workflow/memory/NOTES.md` #25 / #26)
   to confirm the bubble still finds the file.

Until that happens, treat these two files as "ZEEKR-flavoured demo".

## Do NOT delete

These files are referenced by:

- `skills/cubas_timesync_workflow/scripts/TimeSync/_baseline_pick.py::scan_candidates`
- `skills/cubas_timesync_workflow/SKILL.md` §3.2 ("baseline 选择气泡")
- `skills/cubas_timesync_workflow/memory/NOTES.md` #26

Deleting them does not crash the extractor (the `[Demo]` choice will
just disappear from the bubble) but the `[Demo]` UX will be lost for
users with empty project Input/ directories.