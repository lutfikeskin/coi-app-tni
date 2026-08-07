# Insurance Document Intelligence — M01 Evaluation and current baseline

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: PROPOSED.** Authority effect: `none`. Gemini remains the sole authoritative extraction baseline. M01 does not grant new-runtime authority and does not add DI schema.

## Purpose / Big Picture

Make extraction quality, latency, and cost **measurable** before any promotion decision: field criticality, null semantics, approved sanitized fixtures, protected holdout handling, field/collection metrics, evidence-location metrics, and stage-level latency/cost accounting. After M01, the program can produce a reproducible baseline report and evaluation protocol suitable for M11 gates.

## Progress

- [x] (2026-08-07) ExecPlan opened as PROPOSED after Phase-1 cleanup Packets 1–4 merged on NEP
- [ ] Scout current fixture count, gold labeler posture, accuracy harness, and holdout gaps (Explorer)
- [ ] Migration Planner produces first bounded M01 task packet (corpus inventory / protocol skeleton — Luna-sized)
- [ ] Explicit user approval of that packet
- [ ] Worker → Tester → Reviewer for first M01 slice
- [ ] Corpus gate evidence toward program targets (see Acceptance)
- [ ] Record baseline report artifacts (no customer PDFs in git)

## Surprises & Discoveries

- Observation: Phase-1 / M02 leftovers (routing, model config, stage timing, schema annotation) closed via cleanup Packets 1–4 before M01 opened, so stage `duration_ms` and env model config can feed M01 cost/latency measurement.
  Evidence: NEP tip includes `df24f87` (stage timing) and `3f11938` (model config); see [`../architecture/nep_architecture_alignment.md`](../architecture/nep_architecture_alignment.md)

## Decision Log

- Decision: D-M01-1 Open M01 as a living ExecPlan after Phase-1 cleanup; do not block remaining shadow M07 slices solely because M01 is incomplete, but do not claim promotion readiness without M01 gates.
  Rationale: Program roadmap: M01 is the measurement dependency for authority decisions; NEP already shipped M02–M07c in shadow.
  Date/Author: 2026-08-07 / architecture alignment remediation

## Outcomes & Retrospective

(To be filled as M01 slices complete.)

## Context and Orientation

Program definition: [`../architecture/insurance_document_intelligence_program_roadmap.md`](../architecture/insurance_document_intelligence_program_roadmap.md) § M01. Alignment map: [`../architecture/nep_architecture_alignment.md`](../architecture/nep_architecture_alignment.md). Local gold labeler (`tools/gold_labeler/`) is an accuracy-fixture aid, not DI authority or review UI.

Current accuracy harness: `tests/test_accuracy.py` (live; requires credentials/fixtures). Deterministic suite excludes accuracy by default.

## Plan of Work

1. Inventory sanitized fixtures vs program targets (40 fixtures / 25 holdouts / 2 live baselines as release readiness targets — calibrate; do not invent current performance).
2. Define field-criticality and null-semantics protocol aligned with `docs/EXTRACTION.md`.
3. Wire stage timing / cost telemetry already present (Packet 4 `duration_ms`, run usage metadata) into an evaluation report format — without logging PII or source text.
4. Protected holdout handling and CI policy (no customer PDFs in repo).
5. Produce first reproducible baseline report under local/private storage conventions.

## Validation and Acceptance (program gates)

From the program roadmap (not yet claimed as met):

- At least 40 approved sanitized fixtures (target)
- 25 protected holdout documents (target; not committed to git)
- Two provider-backed live baselines before promotion claims
- Field-level metrics, evidence support, latency/cost distributions documented

## Non-goals

- New-runtime authority; DI table renames; executing 31-table SQL; replacing Gemini; M08 planner implementation inside M01; shipping unprotected customer documents.

## Rollback

Docs-only slices: revert commits. No migrations expected for M01 protocol work unless a later packet explicitly adds evaluation persistence (separate approval).

## Related

- Cleanup ExecPlan (complete): [`insurance_document_intelligence_nep_cleanup_and_replan.md`](insurance_document_intelligence_nep_cleanup_and_replan.md)
- Next implementation slice (Phase 3): [`insurance_document_intelligence_m07d_expiration_date_persistence.md`](insurance_document_intelligence_m07d_expiration_date_persistence.md)
