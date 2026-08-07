# Insurance Document Intelligence — M07m Form-Number Shadow

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: MERGED to `new-extraction-pipeline`.** Authority effect: `shadow` (telemetry-only). Gemini remains the sole authoritative extraction baseline. No persistence; no new-runtime authority.

## Purpose / Big Picture

Add the next M07 scalar after naic_number (M07k/M07l): deterministic in-memory `endorsement.endorsement_form_number` candidates with value-free shadow telemetry under existing `CANDIDATE_GENERATION_MODE`. Persistence deferred to M07n. VIN deferred to M07o/p.

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_ba7bd262`) produced packet `.agent/task_packets/m07m_form_number_shadow.md`
- [x] (2026-08-08) Explicit user approval recorded below (standing approval for remaining M07)
- [x] (2026-08-08) Branch `extract/07m-form-number-shadow` from `new-extraction-pipeline` (post-`dbae41a`, includes M07l + packet approval commit)
- [x] (2026-08-08) Extractor + shadow observer + eighth extraction_service runner implemented
- [x] (2026-08-08) Independent Tester (`wfr_ba2b82b4`) pass; Reviewer ready
- [x] (2026-08-08) Commit + FF merge to NEP under standing approval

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
- (implementation) Identifier-charset alone would absorb trailing letter prose (`Named` after `CA 20 01`) and letter-only label continuations (`Schedule of Forms`). Extract acceptance requires ≥1 digit in the span; after a digit appears, letter-only tokens stop the span (still no name stop-lists).

## Decision Log

- Applied packet D-M07M-1…D-M07M-10 as written.
- No new flags; eighth runner under `CANDIDATE_GENERATION_MODE`; persistence untouched (seven-field `CANDIDATE_PERSISTENCE_SPECS`).

## Outcomes & Retrospective

- Tester pass + Reviewer ready on `wfr_ba2b82b4`.
- FF-merged under standing approval. Next: M07n persistence.

## Rollback

Runtime: `CANDIDATE_GENERATION_MODE=disabled`. Code: revert milestone branch. No migration.

## Related

- Packet: [`.agent/task_packets/m07m_form_number_shadow.md`](../../.agent/task_packets/m07m_form_number_shadow.md)
- Prior: [`insurance_document_intelligence_m07l_naic_number_persistence.md`](insurance_document_intelligence_m07l_naic_number_persistence.md)
- Follow-on: M07n form-number persistence (not authorized here)
