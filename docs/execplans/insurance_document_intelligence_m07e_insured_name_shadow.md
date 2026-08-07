# Insurance Document Intelligence — M07e Insured-Name Shadow

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: APPROVED_FOR_IMPLEMENTATION.** Authority effect: `shadow` (telemetry-only). Gemini remains the sole authoritative extraction baseline. No persistence; no new-runtime authority.

## Purpose / Big Picture

Add the next M07 scalar after M07d: deterministic in-memory `policy.insured_name` candidates with value-free shadow telemetry under existing `CANDIDATE_GENERATION_MODE`, following the M07c shadow pattern. Persistence is deferred to M07f.

## Progress

- [x] (2026-08-07) Explorer + Migration Planner (`wfr_cf97afdb`) produced packet `.agent/task_packets/m07e_insured_name_shadow.md`
- [x] (2026-08-07) Explicit user approval recorded below
- [ ] Branch `extract/07e-insured-name-shadow` from latest NEP
- [ ] Extractor + shadow observer + extraction_service wiring
- [ ] Focused + deterministic tests green
- [ ] Docs / `.env.example` / README index
- [ ] Independent Tester + Reviewer
- [ ] Merge to `new-extraction-pipeline`

## Approval record

- **Packet:** `.agent/task_packets/m07e_insured_name_shadow.md`
- **Approved by:** user (chat: "Approve")
- **Approved at:** 2026-08-07
- **Scope approved:** M07e insured-name shadow packet as written (D-M07E decisions in packet); persistence deferred to M07f
- **Authority effect:** `shadow` (telemetry-only)
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_cf97afdb`; user reply Approve in parent thread

## Surprises & Discoveries

- (planning) Runtime field identity is `insured_name` / `policy.insured_name`, not program-roadmap wording `named_insured`.
- (planning) `insured_name` is in `SENSITIVE_KEYS` — PII-critical; telemetry must stay value-free.
- (planning) Multi-token capture + stop heuristics (DBA, Address, …) replace date-parse logic from M07c clone.

## Decision Log

Recorded in the task packet as D-M07E-* (to be copied here on Worker start after approval). Highlights expected at approval:

- Field path `policy.insured_name`
- No new flags; fourth shadow under `CANDIDATE_GENERATION_MODE`
- No persistence / no `CANDIDATE_PERSISTENCE_SPECS` change (M07f)
- Conservative multi-token stop heuristics; no `business_name` invention

## Outcomes & Retrospective

(To be filled after implementation.)

## Validation and Acceptance

See packet verification commands and acceptance criteria.

## Rollback

Runtime: `CANDIDATE_GENERATION_MODE=disabled`. Code: revert milestone branch. No migration / no durable DI rows from this slice.

## Related

- Packet: [`.agent/task_packets/m07e_insured_name_shadow.md`](../../.agent/task_packets/m07e_insured_name_shadow.md)
- Prior: [`insurance_document_intelligence_m07d_expiration_date_persistence.md`](insurance_document_intelligence_m07d_expiration_date_persistence.md)
- Alignment: [`../architecture/nep_architecture_alignment.md`](../architecture/nep_architecture_alignment.md)
