# Insurance Document Intelligence — M07m Form-Number Shadow

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: APPROVED_FOR_IMPLEMENTATION.** Authority effect: `shadow` (telemetry-only). Gemini remains the sole authoritative extraction baseline. No persistence; no new-runtime authority.

## Purpose / Big Picture

Add the next M07 scalar after naic_number (M07k/M07l): deterministic in-memory `endorsement.endorsement_form_number` candidates with value-free shadow telemetry under existing `CANDIDATE_GENERATION_MODE`. Persistence deferred to M07n. VIN deferred to M07o/p.

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_ba7bd262`) produced packet `.agent/task_packets/m07m_form_number_shadow.md`
- [x] (2026-08-08) Explicit user approval recorded below (standing approval for remaining M07)
- [ ] Branch `extract/07m-form-number-shadow` from `new-extraction-pipeline` @ `dbae41a`
- [ ] Extractor + shadow observer + eighth extraction_service runner
- [ ] Independent Tester + Reviewer
- [ ] Merge to `new-extraction-pipeline` (authorized under standing approval after Reviewer ready)

## Approval record

- **Packet:** `.agent/task_packets/m07m_form_number_shadow.md`
- **Approved by:** user (standing approval: merge and continue until M07 complete)
- **Approved at:** 2026-08-08
- **Scope approved:** M07m endorsement_form_number shadow packet as written; persistence deferred to M07n; VIN deferred
- **Authority effect:** `shadow` (telemetry-only)
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_ba7bd262`; parent standing approval

## Surprises & Discoveries

- (planning) Canonical path is `endorsement.endorsement_form_number` — `policy.form_number` does not exist in baseline schemas.
- (planning) Form IDs are multi-token identifier spans (e.g. CA 20 01), not single digit tokens.

## Decision Log

See packet D-M07M-* decisions.

## Outcomes & Retrospective

(To be filled after Tester/Reviewer.)

## Rollback

Runtime: `CANDIDATE_GENERATION_MODE=disabled`. Code: revert milestone branch. No migration.

## Related

- Packet: [`.agent/task_packets/m07m_form_number_shadow.md`](../../.agent/task_packets/m07m_form_number_shadow.md)
- Prior: [`insurance_document_intelligence_m07l_naic_number_persistence.md`](insurance_document_intelligence_m07l_naic_number_persistence.md)
- Follow-on: M07n form-number persistence (not authorized here)
