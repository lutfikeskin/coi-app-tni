# Insurance Document Intelligence — M07h Carrier-Name Candidate Persistence

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: APPROVED_FOR_IMPLEMENTATION.** Authority effect: `shadow` (persistence-only observation). Gemini remains the sole authoritative extraction baseline. Nothing reads persisted candidate rows; no resolution columns; canonical save unchanged.

## Purpose / Big Picture

Complete the M07g scalar through the persistence leg: at save time, when document-core rows were just persisted, durably write `policy.carrier_name` candidates, validation results, and region-linked evidence as the fifth `CANDIDATE_PERSISTENCE_SPECS` entry — under existing `CANDIDATE_PERSISTENCE_MODE`, with zero changes to the save hook if still generic. Underwriter remains a later slice (M07i).

## Progress

- [x] (2026-08-07) Explorer + Migration Planner (`wfr_7b9f3bae`) produced packet `.agent/task_packets/m07h_carrier_name_persistence.md`
- [x] (2026-08-07) Explicit user approval recorded below
- [ ] Branch `extract/07h-carrier-name-persistence` from `extract/07g-carrier-name-shadow` tip `9e7417b` (not bare NEP)
- [ ] `CARRIER_NAME_SPEC` append + focused tests (4→5 evolutions)
- [ ] Independent Tester + Reviewer
- [ ] Human merge sequencing (HOLD: land M07 slices one-by-one after the series)

## Approval record

- **Packet:** `.agent/task_packets/m07h_carrier_name_persistence.md`
- **Approved by:** user (chat: "Approve")
- **Approved at:** 2026-08-07
- **Scope approved:** M07h carrier_name persistence packet as written; base = M07g tip; underwriter deferred; NEP merge held
- **Authority effect:** `shadow` (persistence-only)
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_7b9f3bae`; user reply Approve in parent thread

## Surprises & Discoveries

- (planning) Held stack tip is M07g `@ 9e7417b`; NEP lacks M07e–M07g. Worker must cut from M07g tip.
- (planning) Exactly three existing assertion evolutions expected (field counts 4→5), mirroring M07f’s 3→4.
- (planning) Underwriter labels stay out of scope; M07g extractor exclusions must not be reopened.

## Decision Log

Recorded in the task packet as D-M07H-* (copy on Worker start after approval).

## Outcomes & Retrospective

(To be filled after implementation.)

## Validation and Acceptance

See packet verification commands and acceptance criteria.

## Rollback

Runtime: `CANDIDATE_PERSISTENCE_MODE=disabled`. Code: revert milestone branch. Gemini untouched.

## Related

- Packet: [`.agent/task_packets/m07h_carrier_name_persistence.md`](../../.agent/task_packets/m07h_carrier_name_persistence.md)
- Prior shadow: [`insurance_document_intelligence_m07g_carrier_name_shadow.md`](insurance_document_intelligence_m07g_carrier_name_shadow.md)
- Follow-on: M07i underwriter_name shadow (not authorized here)
