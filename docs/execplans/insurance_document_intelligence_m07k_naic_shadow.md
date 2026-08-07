# Insurance Document Intelligence — M07k NAIC-Number Shadow

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: APPROVED_FOR_IMPLEMENTATION.** Authority effect: `shadow` (telemetry-only). Gemini remains the sole authoritative extraction baseline. No persistence; no new-runtime authority.

## Purpose / Big Picture

Add the next M07 scalar after underwriter (M07i/M07j): deterministic in-memory `policy.naic_number` candidates with value-free shadow telemetry under existing `CANDIDATE_GENERATION_MODE`, cloning the M07a policy-number digit/label pattern. Persistence deferred to M07l. Form/VIN deferred.

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_0afe8d5a`) produced packet `.agent/task_packets/m07k_naic_shadow.md`
- [x] (2026-08-08) Explicit user approval recorded below
- [ ] Branch `extract/07k-naic-shadow` from `new-extraction-pipeline` @ `47e7abf`
- [ ] Extractor + shadow observer + seventh extraction_service runner
- [ ] Independent Tester + Reviewer
- [ ] Merge to `new-extraction-pipeline` (human decision)

## Approval record

- **Packet:** `.agent/task_packets/m07k_naic_shadow.md`
- **Approved by:** user (chat: "approved")
- **Approved at:** 2026-08-08
- **Scope approved:** M07k naic_number shadow packet as written; persistence deferred to M07l; form/VIN deferred
- **Authority effect:** `shadow` (telemetry-only)
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_0afe8d5a`; user reply approved in parent thread

## Surprises & Discoveries

- (planning) Canonical field path is `policy.naic_number` (not `policy.naic`).
- (planning) Base is clean NEP after M07j land (`47e7abf`) — no held stack.
- (planning) Seventh field shadow; six-field persistence unchanged until M07l.
- (planning) `utils/naic_utils.py` remains zero-diff; shadow reimplements digit rules without registry lookup.

## Decision Log

See packet D-M07K-* decisions.

## Outcomes & Retrospective

(To be filled after Tester/Reviewer.)

## Validation and Acceptance

See packet verification commands and acceptance criteria.

## Rollback

Runtime: `CANDIDATE_GENERATION_MODE=disabled`. Code: revert milestone branch. No migration.

## Related

- Packet: [`.agent/task_packets/m07k_naic_shadow.md`](../../.agent/task_packets/m07k_naic_shadow.md)
- Prior: [`insurance_document_intelligence_m07j_underwriter_name_persistence.md`](insurance_document_intelligence_m07j_underwriter_name_persistence.md)
- Follow-on: M07l NAIC persistence (not authorized here)
