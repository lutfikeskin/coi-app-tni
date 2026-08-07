# Insurance Document Intelligence — M07o VIN Shadow

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: MERGED to `new-extraction-pipeline`.** Authority effect: `shadow` (telemetry-only). Gemini remains the sole authoritative extraction baseline. No persistence; no new-runtime authority.

## Purpose / Big Picture

Add the next M07 scalar after form-number (M07m/M07n): deterministic in-memory `vehicles[].vin` candidates with value-free shadow telemetry under existing `CANDIDATE_GENERATION_MODE`, comparing against the first non-empty baseline vehicle VIN. Persistence deferred to M07p.

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_f65ced35`) produced packet `.agent/task_packets/m07o_vin_shadow.md`
- [x] (2026-08-08) Explicit user approval recorded below (standing approval for remaining M07)
- [x] (2026-08-08) Branch `extract/07o-vin-shadow` from `new-extraction-pipeline` (ancestor `0fc6f20`; tip includes approval docs)
- [x] (2026-08-08) Extractor + shadow observer + ninth extraction_service runner
- [x] (2026-08-08) Independent Tester (`wfr_0bb8abf3`) pass; Reviewer ready after commit hygiene
- [x] (2026-08-08) Commit + FF merge to NEP under standing approval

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
- (implementation) Label trim may strip a trailing `.` from `v.i.n.`; extractor accepts both `v.i.n.` and `v.i.n` after normalize.

## Decision Log

See packet D-M07O-* decisions. Accepted for implementation as written.

## Outcomes & Retrospective

- Tester pass; Reviewer `changes_required` only for uncommitted tree (`wfr_0bb8abf3`).
- Committed + FF-merged under standing approval. Next: M07p VIN persistence.

## Rollback

Runtime: `CANDIDATE_GENERATION_MODE=disabled`. Code: revert milestone branch. No migration. Restores eight-field in-memory shadow set.

## Related

- Packet: [`.agent/task_packets/m07o_vin_shadow.md`](../../.agent/task_packets/m07o_vin_shadow.md)
- Prior: [`insurance_document_intelligence_m07n_form_number_persistence.md`](insurance_document_intelligence_m07n_form_number_persistence.md)
- Follow-on: M07p VIN persistence (not authorized here)
