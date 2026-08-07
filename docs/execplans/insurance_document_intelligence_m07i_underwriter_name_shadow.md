# Insurance Document Intelligence — M07i Underwriter-Name Shadow

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: APPROVED_FOR_IMPLEMENTATION.** Authority effect: `shadow` (telemetry-only). Gemini remains the sole authoritative extraction baseline. No persistence; no new-runtime authority.

## Purpose / Big Picture

Add the next M07 scalar after carrier_name (M07g/M07h): deterministic in-memory `policy.underwriter_name` candidates with value-free shadow telemetry under existing `CANDIDATE_GENERATION_MODE`, cloning the M07g multi-token pattern (invert carrier vs underwriter label rules). Persistence deferred to M07j.

## Progress

- [x] (2026-08-07) Explorer + Migration Planner (`wfr_89cbe53a`) produced packet `.agent/task_packets/m07i_underwriter_name_shadow.md`
- [x] (2026-08-07) Explicit user approval recorded below
- [ ] Branch `extract/07i-underwriter-name-shadow` from `new-extraction-pipeline` tip `f74f454`
- [ ] Extractor + shadow observer + sixth extraction_service runner
- [ ] Focused + deterministic tests green
- [ ] Independent Tester + Reviewer
- [ ] Merge to `new-extraction-pipeline`

## Approval record

- **Packet:** `.agent/task_packets/m07i_underwriter_name_shadow.md`
- **Approved by:** user (chat: "Approve")
- **Approved at:** 2026-08-07
- **Scope approved:** M07i underwriter_name shadow packet as written; persistence deferred to M07j
- **Authority effect:** `shadow` (telemetry-only)
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_89cbe53a`; user reply Approve in parent thread

## Surprises & Discoveries

- (planning) Base is clean NEP after M07e–M07h land (`f74f454`) — no held stack.
- (planning) Clone **M07g carrier** pattern and invert label/stop rules so underwriter labels are positive and carrier labels are stops.
- (planning) Sixth field shadow under `CANDIDATE_GENERATION_MODE`; persistence stays four+carrier (five) until M07j.

## Decision Log

Recorded in the task packet as D-M07I-* (copy on Worker start after approval).

## Outcomes & Retrospective

(To be filled after implementation.)

## Validation and Acceptance

See packet verification commands and acceptance criteria.

## Rollback

Runtime: `CANDIDATE_GENERATION_MODE=disabled`. Code: revert milestone branch. No migration.

## Related

- Packet: [`.agent/task_packets/m07i_underwriter_name_shadow.md`](../../.agent/task_packets/m07i_underwriter_name_shadow.md)
- Prior: [`insurance_document_intelligence_m07h_carrier_name_persistence.md`](insurance_document_intelligence_m07h_carrier_name_persistence.md)
- Follow-on: M07j underwriter_name persistence (not authorized here)
