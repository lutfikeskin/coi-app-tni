# Insurance Document Intelligence — M07o VIN Shadow

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: APPROVED_FOR_IMPLEMENTATION.** Authority effect: `shadow` (telemetry-only). Gemini remains the sole authoritative extraction baseline. No persistence; no new-runtime authority.

## Purpose / Big Picture

Add the next M07 scalar after form-number (M07m/M07n): deterministic in-memory `vehicles[].vin` candidates with value-free shadow telemetry under existing `CANDIDATE_GENERATION_MODE`, comparing against the first non-empty baseline vehicle VIN. Persistence deferred to M07p.

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_f65ced35`) produced packet `.agent/task_packets/m07o_vin_shadow.md`
- [x] (2026-08-08) Explicit user approval recorded below (standing approval for remaining M07)
- [ ] Branch `extract/07o-vin-shadow` from `new-extraction-pipeline` @ `0fc6f20`
- [ ] Extractor + shadow observer + ninth extraction_service runner
- [ ] Independent Tester + Reviewer
- [ ] Merge to `new-extraction-pipeline` (standing approval after Reviewer ready)

## Approval record

- **Packet:** `.agent/task_packets/m07o_vin_shadow.md`
- **Approved by:** user (standing approval — merge and continue until M07 complete)
- **Approved at:** 2026-08-08
- **Scope approved:** M07o VIN shadow packet as written; persistence deferred to M07p
- **Authority effect:** `shadow` (telemetry-only)
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_f65ced35`; parent standing approval

## Surprises & Discoveries

- (planning) Canonical path is `vehicles[].vin` (not `policy.vin`); comparison uses first non-empty baseline vehicle VIN.

## Decision Log

See packet D-M07O-* decisions.

## Outcomes & Retrospective

(To be filled after Tester/Reviewer.)

## Rollback

Runtime: `CANDIDATE_GENERATION_MODE=disabled`. Code: revert milestone branch. No migration.

## Related

- Packet: [`.agent/task_packets/m07o_vin_shadow.md`](../../.agent/task_packets/m07o_vin_shadow.md`)
- Prior: [`insurance_document_intelligence_m07n_form_number_persistence.md`](insurance_document_intelligence_m07n_form_number_persistence.md)
- Follow-on: M07p VIN persistence (not authorized here)
