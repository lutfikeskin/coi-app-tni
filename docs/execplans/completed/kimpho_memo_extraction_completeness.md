# Kimpho memorandum extraction completeness

This ExecPlan is a living document. Maintain `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` per [`.agent/PLANS.md`](../../.agent/PLANS.md).

## Purpose / Big Picture

After this work, uploading a GEICO-style Memorandum of Insurance (Kimpho Inc Memo as the golden example) extracts Auto CSL, UM/UIM, Med Pay, Motor Truck GL aggregates, Motor Truck Cargo, Reefer Breakdown, vehicles/drivers, and per-vehicle Comp/Coll deductibles. Process Policies review shows those fields for edit/approve; save persists them including `CARGO_REEFER` and VIN-scoped COMP/COLL rows.

## Progress

- [x] (2026-07-09) Live-extract Kimpho memo; capture ground truth vs payload
- [x] (2026-07-09) Prove GL text repair returns `{}` because collapsed GEICO lines break `\b` section regexes
- [x] Milestone 1: Fix `gl_flat_limits` collapsed-text normalization + Kimpho fixture
- [x] Milestone 2: Wire reefer through coi_summary schema/prompt/save/backfill + review UI
- [x] Milestone 3: Multi-vehicle Comp/Coll schedule parser → VIN-scoped COMP/COLL + review columns
- [x] Milestone 4: Live Kimpho re-extract proves GL/reefer/comp-coll; unit tests green
- [x] Docs: EXTRACTION.md note; this ExecPlan checked in

## Surprises & Discoveries

- Observation: Root cause of GL miss was not `policy_type` gating (`commercial_auto` was correct) but collapsed text like `INCLSchedule` / `LIABILITYEach` defeating `\b` word boundaries in `_SECTION_START_RE`.
  Evidence: `_section_chunks` returned 0; after `_normalize_memo_collapsed_text`, Kimpho PDF yields occ/agg/products `$1,000,000`.

- Observation: Naive 17-char VIN regex matched mid-token (`TRANSIT1FDB…`). Fixed by locating known VINs via substring search against extracted vehicle list, then assigning each Comp/Coll stanza to VINs since the previous stanza.
  Evidence: `tests/test_memo_coverage_repairs.py` — 10 VINs, Freightliner `3ALACWDT7FDGT3539` at `$2,500`.

- Observation: Live re-extract after fixes: cargo `$100,000`/`$1,000`, reefer `$100,000`/`$2,500`, GL agg/products present, 20 VIN-scoped COMP/COLL rows, modal Comp/Coll `$1,000`.
  Evidence: `.cache/kimpho_memo_extraction_after.json` (gitignored).

## Decision Log

- Decision: Keep memoranda on `coi_summary`; close gaps with deterministic text repair.
  Rationale: Identity/vehicles/drivers already extract well; flipping to full_policy would bloat tokens.
  Date/Author: 2026-07-09

- Decision: Persist mixed Comp/Coll as VIN-scoped coverage rows (`vehicle_vin` / `Coverage.vehicle_id`), modal deductible as policy flat fields.
  Rationale: No Alembic; matches ontology COMP/COLL; COI Lienholder still has a single Comp/Coll pair.
  Date/Author: 2026-07-09

- Decision: Preserve non-empty flat cargo/reefer/GL when `apply_derived_limit_display` runs against VIN-only coverages[].
  Rationale: Otherwise COMP/COLL rows blank repaired flats before save backfill.
  Date/Author: 2026-07-09

## Outcomes & Retrospective

Kimpho memorandum extraction now surfaces the coverages operators need on review. Live accuracy golden checked in at `tests/data/geico/memorandum/kimpho_inc_memo.{pdf,json}`. Remaining follow-ups: optional GL premises/med-exp flat fields on review; rotate any API key pasted in chat.

## Context and Orientation

See `modules/extraction/gl_flat_limits.py`, `memo_cargo_reefer.py`, `memo_physical_damage.py`, `extraction_assembly.py`, `coverage_backfill.py`, `views/process_policy_limit_fields.py`, `views/process_policies_review_form.py`.

## Plan of Work

Implemented as described in the original ExecPlan milestones 1–4.

## Concrete Steps

    .\.venv\Scripts\python.exe -m pytest tests/test_gl_flat_limits.py tests/test_memo_coverage_repairs.py tests/test_extraction_prompt_vocabulary.py -v
    .\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py

## Validation and Acceptance

Live Kimpho extract after fix shows reefer, GL aggregates, and VIN Comp/Coll `$2500` on `3ALACWDT7FDGT3539`. Review UI exposes Reefer inputs and vehicle Comp/Coll columns.

## Idempotence and Recovery

Repairs skip fields already populated. Cache version hashes include the new memo modules.

## Artifacts and Notes

Post-fix live extract summary:

    cargo $100,000 / $1,000
    reefer $100,000 / $2,500
    gl_occ/agg/prod $1,000,000
    comp/coll modal $1,000
    coverages: 20 VIN-scoped COMP/COLL rows

## Interfaces and Dependencies

- `extract_memo_cargo_reefer_limits(processor) -> dict`
- `extract_memo_physical_damage_schedule(processor, vehicles) -> dict`
- `synthesize_missing_coverages` creates `CARGO_REEFER` from flat reefer fields
