# Insurance Document Intelligence — M07k NAIC-Number Shadow

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: MERGED to `new-extraction-pipeline`.** Authority effect: `shadow` (telemetry-only). Gemini remains the sole authoritative extraction baseline. No persistence; no new-runtime authority.

## Purpose / Big Picture

Add the next M07 scalar after underwriter (M07i/M07j): deterministic in-memory `policy.naic_number` candidates with value-free shadow telemetry under existing `CANDIDATE_GENERATION_MODE`, cloning the M06a policy-number digit/label pattern. Persistence deferred to M07l. Form/VIN deferred.

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_0afe8d5a`) produced packet `.agent/task_packets/m07k_naic_shadow.md`
- [x] (2026-08-08) Explicit user approval recorded below
- [x] (2026-08-08) Branch `extract/07k-naic-shadow` from `new-extraction-pipeline` (tip after `47e7abf`; includes six field shadows through underwriter)
- [x] (2026-08-08) Extractor + shadow observer + seventh extraction_service runner + focused tests + docs
- [x] (2026-08-08) Independent Tester (`wfr_0fc88a57` Verify) — assessment pass
- [x] (2026-08-08) Independent Reviewer (`wfr_0fc88a57` Review) — verdict `ready`
- [x] (2026-08-08) Commit allowlisted M07k implementation on milestone branch
- [x] (2026-08-08) FF merge to `new-extraction-pipeline` (`aa4a19a`); milestone branch deleted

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
- (implementation) Worker cut from current NEP tip that ancestors `47e7abf` and still contains the six-field shadow set + six-field `CANDIDATE_PERSISTENCE_SPECS`.

## Decision Log

See packet D-M07K-* decisions. Accepted for this slice without change.

## Outcomes & Retrospective

- Tester pass + Reviewer `ready` on `wfr_0fc88a57`; implementation `aa4a19a`.
- FF-merged to NEP 2026-08-08. Seventh in-memory field shadow live; six-field persistence unchanged until M07l.

## Validation and Acceptance

See packet verification commands and acceptance criteria. Worker ran focused + deterministic suite (ignore accuracy + e2e); see Worker handoff for observed outcomes.

## Rollback

Runtime: `CANDIDATE_GENERATION_MODE=disabled`. Code: revert milestone branch. No migration.

## Related

- Packet: [`.agent/task_packets/m07k_naic_shadow.md`](../../.agent/task_packets/m07k_naic_shadow.md)
- Prior: [`insurance_document_intelligence_m07j_underwriter_name_persistence.md`](insurance_document_intelligence_m07j_underwriter_name_persistence.md)
- Follow-on: M07l NAIC persistence (not authorized here)
