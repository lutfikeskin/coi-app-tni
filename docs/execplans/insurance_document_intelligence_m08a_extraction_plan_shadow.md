# Insurance Document Intelligence — M08a Extraction Plan Shadow

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: MERGED to `new-extraction-pipeline`.** Authority effect: `shadow` (in-memory plan + shared parse observation only). Gemini remains the sole authoritative extraction baseline. No new-runtime authority.

## Purpose / Big Picture

First M08 foundation slice: after a successful Gemini baseline, when `EXTRACTION_PLAN_MODE=shadow`, build an in-memory `ExtractionPlan` from the registered deterministic extractor ids and emit one value-free telemetry event; when document-core and/or candidate-generation shadows run in the same `process_pdf`, parse `DocumentRepresentation` once via a request-scoped shared `process=` cache. No persistence, no resolution-column writes, no OCR, no quality gate, no extractor selection.

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_e23ae6d7`) produced packet `.agent/task_packets/m08a_extraction_plan_shadow.md`
- [x] (2026-08-08) Explicit user approval recorded below
- [x] (2026-08-08) Branch `extract/08a-extraction-plan-shadow` from `new-extraction-pipeline` (includes `f1f1f55` + approval commit `32a9cc4`)
- [x] (2026-08-08) Shared process + plan shadow + flag wiring (Worker)
- [x] (2026-08-08) Focused tests + docs
- [x] (2026-08-08) Implementation commit `407463f` (closes Reviewer REV-001 uncommitted-work finding)
- [x] (2026-08-08) Independent Tester pass (`wfr_79ed00bd` / M08a-tester-001); Reviewer `changes_required` REV-001 then re-check `ready` (`thr_y6bcd5k4aj`)
- [x] (2026-08-08) Human merge to NEP (FF) — tip includes `65c35d9`

## Approval record

- **Packet:** `.agent/task_packets/m08a_extraction_plan_shadow.md`
- **Approval record:** `.agent/task_packets/m08a_extraction_plan_shadow_approval.md`
- **Approved by:** user (BB thread `thr_pbj83f8yz2`)
- **Approved at:** 2026-08-08
- **Scope approved:** M08a packet as written (shared parse + in-memory plan shadow only)
- **Authority effect:** `shadow`
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_e23ae6d7`; user reply "I approve"

## Decision Log

- **D-M08A-1 — First M08 slice = shared parse + in-memory plan shadow only; full M08 split into follow-ons.**
- **D-M08A-2 — Flag name `EXTRACTION_PLAN_MODE` (`disabled|shadow`); no `extraction_plans` table.**
- **D-M08A-3 — Plan `extractor_ids` = all nine registered deterministic extractors when `CANDIDATE_GENERATION_MODE=shadow`, else empty; no document_type/policy_type routing yet.**
- **D-M08A-4 — Shared `process=` cache activates for document-core + field shadows in one `process_pdf`; plan observe does not require a parse.**
- **D-M08A-5 — M08a does not select/skip extractors; run-all field shadows preserved until M08b.**
- **D-M08A-6 — QualityOutcome vocabulary stays M02 `accept|review|escalate`; historical `shadow_accept` names deferred.**
- **D-M08A-7 — M01 may proceed in parallel; M08a shadow foundation does not wait on evaluation corpus (D-M01-1).**
- **D-M08A-8 — Resolution-column writes explicitly deferred to M08d.**

## Surprises & Discoveries

- Existing field-shadow service tests that asserted exact kwargs `{"compare": True}` required a minimal assertion update to also accept injected `process=` (four files). Document-core injected lambdas needed `**kwargs` for the same reason.
- Packet allowed wiring is `AppRuntime.extraction()` only; `ExtractionJobExecutor` still defaults `extraction_plan_mode` to disabled unless a follow-on passes the flag (same selective-kwargs pattern used for candidate generation). Recorded as follow-on risk, not expanded in M08a.

## Validation

```text
pytest tests/test_extraction_plan_shadow.py -v
pytest tests/test_document_intelligence_contracts.py tests/test_document_core_shadow.py tests/test_effective_date_shadow.py tests/test_policy_number_shadow.py -v
pytest tests/test_candidate_persistence.py -v -k "selected_candidate or resolution"
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
```

## Rollback

Runtime: `EXTRACTION_PLAN_MODE=disabled`. Code: revert milestone branch. No migration. Gemini baseline untouched.

## Related

- Packet: [`.agent/task_packets/m08a_extraction_plan_shadow.md`](../../.agent/task_packets/m08a_extraction_plan_shadow.md)
- Approval: [`.agent/task_packets/m08a_extraction_plan_shadow_approval.md`](../../.agent/task_packets/m08a_extraction_plan_shadow_approval.md)
- Prior: [`insurance_document_intelligence_m07p_vin_persistence.md`](insurance_document_intelligence_m07p_vin_persistence.md) (M07 complete)
- Follow-on: **M08b — plan-driven field registry / selective extractor invocation** (not authorized here)
