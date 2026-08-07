# Insurance Document Intelligence — M07n Form-Number Persistence

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: APPROVED_FOR_IMPLEMENTATION.** Authority effect: `shadow` (persistence observation only). Gemini remains the sole authoritative extraction baseline. No new-runtime authority.

## Purpose / Big Picture

Complete the M07m scalar through the persistence leg: durably write `endorsement.endorsement_form_number` candidates/evidence as the eighth `CANDIDATE_PERSISTENCE_SPECS` entry under existing `CANDIDATE_PERSISTENCE_MODE`, cloning M07l. VIN deferred.

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_4a74eedb`) produced packet `.agent/task_packets/m07n_form_number_persistence.md`
- [x] (2026-08-08) Explicit user approval recorded below (standing approval for remaining M07)
- [ ] Branch `extract/07n-form-number-persistence` from `new-extraction-pipeline` @ `b2d526c`
- [ ] Eighth persistence spec + focused tests
- [ ] Independent Tester + Reviewer
- [ ] Merge to `new-extraction-pipeline` (standing approval after Reviewer ready)

## Approval record

- **Packet:** `.agent/task_packets/m07n_form_number_persistence.md`
- **Approved by:** user (standing approval — merge and continue until M07 complete)
- **Approved at:** 2026-08-08
- **Scope approved:** M07n form-number persistence packet as written; VIN deferred
- **Authority effect:** `shadow`
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_4a74eedb`; parent standing approval

## Decision Log

See packet D-M07N-* decisions.

## Outcomes & Retrospective

(To be filled after Tester/Reviewer.)

## Rollback

Runtime: `CANDIDATE_PERSISTENCE_MODE=disabled`. Code: revert milestone branch / remove eighth spec. No migration.

## Related

- Packet: [`.agent/task_packets/m07n_form_number_persistence.md`](../../.agent/task_packets/m07n_form_number_persistence.md)
- Prior: [`insurance_document_intelligence_m07m_form_number_shadow.md`](insurance_document_intelligence_m07m_form_number_shadow.md)
- Follow-on: M07o VIN shadow (not authorized here)
