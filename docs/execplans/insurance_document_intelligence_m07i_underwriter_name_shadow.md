# Insurance Document Intelligence — M07i Underwriter-Name Shadow

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: MERGED to `new-extraction-pipeline`.** Authority effect: `shadow` (telemetry-only). Gemini remains the sole authoritative extraction baseline. No persistence; no new-runtime authority.

## Purpose / Big Picture

Add the next M07 scalar after carrier_name (M07g/M07h): deterministic in-memory `policy.underwriter_name` candidates with value-free shadow telemetry under existing `CANDIDATE_GENERATION_MODE`, cloning the M07g multi-token pattern (invert carrier vs underwriter label rules). Persistence deferred to M07j.

## Progress

- [x] (2026-08-07) Explorer + Migration Planner (`wfr_89cbe53a`) produced packet `.agent/task_packets/m07i_underwriter_name_shadow.md`
- [x] (2026-08-07) Explicit user approval recorded below
- [x] (2026-08-07) Branch `extract/07i-underwriter-name-shadow` from `new-extraction-pipeline` (tip after `f74f454`; HEAD includes M07e–M07h)
- [x] (2026-08-07) Extractor + shadow observer + sixth extraction_service runner
- [x] (2026-08-07) Focused + deterministic tests green (Worker-observed: 1245 passed, 14 skipped)
- [x] (2026-08-07) Independent Tester (`wfr_b7b9dab2` Verify) — assessment pass; 1245/14 deterministic
- [x] (2026-08-07) Independent Reviewer (`wfr_b7b9dab2` Review) — verdict `ready`
- [x] (2026-08-07) Commit allowlisted M07i implementation on milestone branch
- [x] (2026-08-07) FF merge to `new-extraction-pipeline` (`6557d8e`); milestone branch deleted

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
- (implementation) Worker cut from NEP tip after `f74f454` (ancestor check passed); no prior `underwriter_name_*` modules existed.

## Decision Log

- **D-M07I-1** — M07i is `policy.underwriter_name` in-memory shadow only; persistence deferred to M07j.
- **D-M07I-2** — Reuse `CANDIDATE_GENERATION_MODE` / `SHADOW_FIELD_COMPARISON_MODE`; six independently contained field shadows when generation is `shadow`.
- **D-M07I-3** — Canonical field identifier is dotted path `policy.underwriter_name`.
- **D-M07I-4** — Independent module pair mirroring M07g; no shared name-extractor abstraction or representation cache.
- **D-M07I-5** — `normalize_underwriter_name` reimplements `canonical_field_value` string semantics inside `modules/extraction`.
- **D-M07I-6** — Labels only `underwriter` / `underwritten by` (+ compacted); max 8 value tokens; stop before carrier/insurer and second underwriter token; do not stop on `insurance`/`company`.
- **D-M07I-7** — Value-free telemetry event `underwriter_name_shadow_observed`.
- **D-M07I-8** — Mutual exclusion with carrier: underwriter rejects carrier labels; carrier modules zero-diff and still reject underwriter labels.
- **D-M07I-9** — Exclude NAIC/form/VIN/persistence/authority promotion.
- **D-M07I-10** — Worker base is `new-extraction-pipeline` at/after `f74f454`.

## Outcomes & Retrospective

- Tester pass + Reviewer `ready` on `wfr_b7b9dab2`; implementation committed as `6557d8e`.
- FF-merged to NEP 2026-08-07. Sixth in-memory field shadow live under existing flags; five-field persistence unchanged until M07j.

## Validation and Acceptance

See packet verification commands and acceptance criteria.

## Rollback

Runtime: `CANDIDATE_GENERATION_MODE=disabled`. Code: revert milestone branch. No migration.

## Related

- Packet: [`.agent/task_packets/m07i_underwriter_name_shadow.md`](../../.agent/task_packets/m07i_underwriter_name_shadow.md)
- Prior: [`insurance_document_intelligence_m07h_carrier_name_persistence.md`](insurance_document_intelligence_m07h_carrier_name_persistence.md)
- Follow-on: M07j underwriter_name persistence (not authorized here)
