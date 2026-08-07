# Insurance Document Intelligence — M07f Insured-Name Candidate Persistence

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: APPROVED_FOR_IMPLEMENTATION.** Authority effect: `shadow` (persistence-only observation). Gemini remains the sole authoritative extraction baseline. Nothing reads persisted candidate rows; no resolution columns; canonical save unchanged.

## Purpose / Big Picture

Complete the M07e scalar through the persistence leg proven in M06c/M07b/M07d: at save time, when document-core rows were just persisted, durably write `policy.insured_name` candidates, validation results, and region-linked evidence as the fourth `CANDIDATE_PERSISTENCE_SPECS` entry — under existing `CANDIDATE_PERSISTENCE_MODE`, with zero changes to the save hook if still generic.

## Progress

- [x] (2026-08-07) Explorer + Migration Planner (`wfr_509930b1`) produced packet `.agent/task_packets/m07f_insured_name_persistence.md`
- [x] (2026-08-07) Explicit user approval recorded below
- [ ] Branch `extract/07f-insured-name-persistence` cut from `extract/07e-insured-name-shadow` tip (not bare NEP)
- [ ] `INSURED_NAME_SPEC` append + focused tests (3→4 evolutions)
- [ ] Independent Tester + Reviewer
- [ ] Human merge sequencing (M07e HOLD; M07f stacks on M07e)

## Approval record

- **Packet:** `.agent/task_packets/m07f_insured_name_persistence.md`
- **Approved by:** user (chat: "approve")
- **Approved at:** 2026-08-07
- **Scope approved:** M07f insured-name persistence packet as written; base = M07e branch tip; M07e remains HOLD unmerged to NEP
- **Authority effect:** `shadow` (persistence-only)
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_509930b1`; user reply approve in parent thread

## Surprises & Discoveries

- (planning) M07e is Reviewer-ready but **held** unmerged; M07f must base on `extract/07e-insured-name-shadow` (`b6f2ec6`), not `new-extraction-pipeline` (`563e894` lacks extractor).
- (planning) Persistence will store name `raw_value`/`normalized_value` in `extraction_candidates` when flag is on — same M05/M06c pattern as other fields; PII at rest accepted for shadow measurement; telemetry remains value-free.
- (planning) Exactly three existing assertion evolutions expected (field counts 3→4), mirroring M07d’s 2→3.

## Decision Log

Recorded in the task packet as D-M07F-* (copy on Worker start after approval). Highlights:

- Spec append only; `extraction_jobs.py` zero-diff is acceptance criterion
- Base branch = M07e tip; do not merge M07e as part of this packet
- Reuse `CANDIDATE_PERSISTENCE_MODE`; no new flags
- Call-time wrappers for test monkeypatches (M07d pattern)

## Outcomes & Retrospective

(To be filled after implementation.)

## Validation and Acceptance

See packet verification commands and acceptance criteria.

## Rollback

Runtime: `CANDIDATE_PERSISTENCE_MODE=disabled` (disables all persisted fields). Code: revert milestone branch. Optional FK-order delete of evidence/candidates/`field_extractor` runs. Gemini untouched.

## Related

- Packet: [`.agent/task_packets/m07f_insured_name_persistence.md`](../../.agent/task_packets/m07f_insured_name_persistence.md)
- Prior shadow: [`insurance_document_intelligence_m07e_insured_name_shadow.md`](insurance_document_intelligence_m07e_insured_name_shadow.md) (HOLD unmerged)
- Clone: [`insurance_document_intelligence_m07d_expiration_date_persistence.md`](insurance_document_intelligence_m07d_expiration_date_persistence.md)
