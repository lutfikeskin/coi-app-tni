# Insurance Document Intelligence — M07e Insured-Name Shadow

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: APPROVED / merge-ready.** Authority effect: `shadow` (telemetry-only). Gemini remains the sole authoritative extraction baseline. No persistence; no new-runtime authority.

## Purpose / Big Picture

Add the next M07 scalar after M07d: deterministic in-memory `policy.insured_name` candidates with value-free shadow telemetry under existing `CANDIDATE_GENERATION_MODE`, following the M07c shadow pattern. Persistence is deferred to M07f.

## Progress

- [x] (2026-08-07) Explorer + Migration Planner (`wfr_cf97afdb`) produced packet `.agent/task_packets/m07e_insured_name_shadow.md`
- [x] (2026-08-07) Explicit user approval recorded below
- [x] (2026-08-07) Branch `extract/07e-insured-name-shadow` from latest NEP (`563e894`)
- [x] (2026-08-07) Extractor + shadow observer + extraction_service wiring
- [x] (2026-08-07) Focused + deterministic tests green (1170 passed, 14 skipped)
- [x] (2026-08-07) Docs / `.env.example` / README index
- [x] (2026-08-07) Independent Tester (`wfr_103c34a2` Verify) — assessment pass; 28 focused + prior shadows + 1170/14 deterministic
- [x] (2026-08-07) Reviewer (`wfr_103c34a2` Review) — `changes_required` for REV-001 uncommitted tree only (no code blockers)
- [x] (2026-08-07) Commit allowlisted M07e implementation on milestone branch (clears REV-001)
- [x] (2026-08-07) Re-Reviewer on committed diff (`45f5aef`) — verdict `ready` (REV-001 fixed)
- [x] (2026-08-07) Merged to  (FF stack land)`new-extraction-pipeline` (human decision)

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

- **D-M07E-1 — M07e is `policy.insured_name` in-memory shadow only, mirroring M07c; save-time persistence for this field is deferred to M07f.** Proven shadow→persist pairing; one field per slice.
- **D-M07E-2 — Reuse `CANDIDATE_GENERATION_MODE` and `SHADOW_FIELD_COMPARISON_MODE`; when generation is `shadow`, all four field shadows run, each in its own containment boundary.** No new flags. Accepted consequence: operators already in shadow mode gain one extra value-free event and one extra local parse per document.
- **D-M07E-3 — Canonical field identifier is the dotted path `policy.insured_name`**, extending D-M07-3. Program-roadmap wording “named insured” is terminology only; runtime identity is `insured_name`. Baseline JSON key under `data["policy"]` remains the comparison read path only.
- **D-M07E-4 — Independent module pair mirroring M07c; no multi-field orchestrator, no shared name-extractor abstraction, and no shared-representation cache in this slice.** Accepted cost: up to five local parses with all shadows on, measured via `duration_ms`. Representation sharing is an M08 planner concern.
- **D-M07E-5 — `normalize_insured_name` reimplements `canonical_field_value` string semantics (whitespace-collapse + strip + casefold) inside `modules/extraction`, with a test asserting agreement with `canonical_field_value("insured_name", ...)`.** Do not use `duplicate_detection._normalize_name`. Preserves modules→application dependency direction.
- **D-M07E-6 — Conservative extraction: labels `named insured` / `insured name` (+ compacted forms); multi-token value span with max 8 tokens; stop before address/policy/carrier/date/DBA/`trading` tokens; bare `insured` is not a label.** Contiguous reading-order only; stacked multi-line layouts are non-goals and surface as `candidate_missing`.
- **D-M07E-7 — New value-free telemetry event `insured_name_shadow_observed`** with the identical fixed allowlist shape as M07c; names are PII and never emitted.
- **D-M07E-8 — Explicitly exclude `business_name`.** DBA/`trading as` is a stop boundary for the insured_name span only; no second field extractor in this slice.
- **D-M07E-9 — Carrier, NAIC, form, VIN, M01, M08, and authority promotion are excluded.** Natural follow-ons: M07f persistence, then remaining M07 scalars per program roadmap, then M01, then M08+.

## Outcomes & Retrospective

(To be filled after Tester/Reviewer.)

## Validation and Acceptance

See packet verification commands and acceptance criteria.

## Rollback

Runtime: `CANDIDATE_GENERATION_MODE=disabled`. Code: revert milestone branch. No migration / no durable DI rows from this slice.

## Related

- Packet: [`.agent/task_packets/m07e_insured_name_shadow.md`](../../.agent/task_packets/m07e_insured_name_shadow.md)
- Prior: [`insurance_document_intelligence_m07d_expiration_date_persistence.md`](insurance_document_intelligence_m07d_expiration_date_persistence.md)
- Alignment: [`../architecture/nep_architecture_alignment.md`](../architecture/nep_architecture_alignment.md)
