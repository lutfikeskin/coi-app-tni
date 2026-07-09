# Process Policies review: memo coverage integrity

This ExecPlan is a living document. Maintain `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` per [`.agent/PLANS.md`](../../.agent/PLANS.md). Builds on [`kimpho_memo_extraction_completeness.md`](kimpho_memo_extraction_completeness.md).

## Purpose / Big Picture

After this work, a CCM reviewing a GEICO-style memorandum (Kimpho) sees Coverage Type as Comprehensive/Collision (not "None"), Has GL / Has Auto / Has Cargo / Has Reefer captions match the flat limits, and the Coverages inventory includes the same Auto/Cargo/Reefer/GL/Med Pay rows that save will persist—while VIN Comp/Coll deductibles remain editable. Save no longer drops COMP/COLL rows solely because `type` was empty.

## Progress

- [x] Milestone 1: Post-repair enrich + single-policy coi_summary synthesize in `extraction_assembly.py`
- [x] Milestone 2: Review Coverage Type fallback, save skip fix, Has_* flat flag merge
- [x] Milestone 3: Repair audit expander, Comp/Coll varies caption, diff label fallback
- [x] Milestone 4: Docs + verification

## Surprises & Discoveries

- Observation: `_vin_physical_damage_deductibles_vary` requires `normalize_vin()` success; one-character stub VINs are rejected.
  Evidence: Unit test failed until real 17-char VINs were used.

- Observation: Single-policy GL memo assembly now synthesizes GL coverage rows; prior test asserting `coverages == []` was updated.
  Evidence: `test_coi_summary_memo_gets_gl_flat_repairs_without_coverage_rows` now asserts GL codes + display_name.

## Decision Log

- Decision: Re-enrich all coverages after memo/GL/synthesize; do not move enrich into each repair module only.
  Rationale: One final pass covers memo, synthesize, and future backfills.
  Date/Author: 2026-07-09

- Decision: Synthesize flat→coverages for coi_summary only when `len(policies) <= 1`.
  Rationale: Multi-policy COIs cannot share one coverages[] across policy rows.
  Date/Author: 2026-07-09

- Decision: Review save uses registry fallback when Coverage Type is empty but Code is set.
  Rationale: Defense in depth if assembly enrich is skipped or cache is stale.
  Date/Author: 2026-07-09

## Outcomes & Retrospective

Pipeline + review/save defenses fix the Coverages tab "None" bug and Has_* captions for Kimpho-style memos. Single-policy synthesize aligns review inventory with save-time backfill without flipping memoranda to full_policy. Multi-policy COI synthesize remains skipped. Verification: focused domain tests 24 passed; full non-accuracy suite 544 passed, 3 skipped; live `pytest tests/test_accuracy.py -k kimpho` 1 passed (golden liability/UM wording refreshed for CSL prefixes). Follow-up: multi-policy Coverages tab scoping; Progressive accuracy triage (separate).

## Context and Orientation

Key files: `modules/extraction/extraction_assembly.py`, `views/process_policies_review_form.py`, `views/policy_update_diff_display.py`, `core/coverage_normalization.enrich_coverage_from_registry`, `modules/extraction/coverage_backfill.synthesize_missing_coverages`.

## Plan of Work

Implemented per milestones 1–4 in the approved Cursor plan.

## Concrete Steps

    .\.venv\Scripts\python.exe -m pytest tests/test_memo_coverage_repairs.py tests/test_extraction_assembly.py tests/test_process_policies_review_form.py tests/test_policy_update_diff_display.py -v
    .\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py
    .\.venv\Scripts\python.exe -m pytest tests/test_accuracy.py -k kimpho -v

## Validation and Acceptance

See Success criteria in the Cursor plan: labeled COMP/COLL, Has_* flags, single-policy synthesize, multi-policy skip, suites green.

## Idempotence and Recovery

Enrich and synthesize are additive; re-running assembly on the same payload does not invent limits. Cache version already hashes assembly + memo modules.

## Artifacts and Notes

Living ExecPlan path: `docs/execplans/review_screen_memo_coverage_integrity.md`.

## Interfaces and Dependencies

- `enrich_coverage_from_registry(c) -> dict`
- `synthesize_missing_coverages(existing, flat, policy_type) -> list`
- `_should_synthesize_flat_coverages(policy_data_source, final) -> bool`
- Review helpers: `_coverage_editor_rows`, `_coverages_from_editor_rows`, `_merge_flat_has_flags`
