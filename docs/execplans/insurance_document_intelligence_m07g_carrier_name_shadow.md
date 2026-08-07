# Insurance Document Intelligence — M07g Carrier-Name Shadow

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: APPROVED / merge-ready on held stack.** Authority effect: `shadow` (telemetry-only). Gemini remains the sole authoritative extraction baseline. No persistence; no new-runtime authority.

## Purpose / Big Picture

Add the next M07 scalar after insured-name (M07e/M07f): deterministic in-memory `policy.carrier_name` candidates with value-free shadow telemetry under existing `CANDIDATE_GENERATION_MODE`, cloning the M07e multi-token pattern. Persistence deferred to M07h. Underwriter is a separate later slice (M07i).

## Progress

- [x] (2026-08-07) Explorer + Migration Planner (`wfr_c3184117`) produced packet `.agent/task_packets/m07g_carrier_name_shadow.md`
- [x] (2026-08-07) Explicit user approval recorded below
- [x] (2026-08-07) Branch `extract/07g-carrier-name-shadow` from `extract/07f-insured-name-persistence` tip (contains `a4d9aa0`; not bare NEP)
- [x] (2026-08-07) Extractor + shadow observer + fifth extraction_service runner
- [x] (2026-08-07) Focused + deterministic tests green (Worker-observed: 29 carrier + 91 prior-field + 41 persistence + 1207 suite)
- [x] (2026-08-07) Independent Tester (`wfr_a941c398` Verify) — assessment pass
- [x] (2026-08-07) Independent Reviewer (`wfr_a941c398` Review) — verdict `ready`
- [x] (2026-08-07) Commit allowlisted M07g implementation on milestone branch
- [ ] Human merge sequencing (held stack M07e→M07f→M07g → NEP when you decide)

## Approval record

- **Packet:** `.agent/task_packets/m07g_carrier_name_shadow.md`
- **Approved by:** user (chat: "Approve")
- **Approved at:** 2026-08-07
- **Scope approved:** M07g carrier_name shadow packet as written; base = M07f tip; underwriter/persistence deferred
- **Authority effect:** `shadow` (telemetry-only)
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_c3184117`; user reply Approve in parent thread

## Surprises & Discoveries

- (planning) Program “carrier/underwriter” splits into two fields in runtime: `carrier_name` (brand) vs `underwriter_name` (legal entity). M07g is brand only.
- (planning) Must **not** reuse `document_routing.carrier_name_from_early_text` or `naic_utils._normalize_carrier_name` — different contracts.
- (planning) Held stack: base = `extract/07f-insured-name-persistence` @ `a4d9aa0`; NEP lacks M07e/M07f.
- (implementation) Longer label phrases must be matched before bare `carrier` so `Carrier Name` does not treat `Name` as a value token.

## Decision Log

- **D-M07G-1** — M07g is `policy.carrier_name` in-memory shadow only; persistence deferred to M07h.
- **D-M07G-2** — Reuse `CANDIDATE_GENERATION_MODE` / `SHADOW_FIELD_COMPARISON_MODE`; five independent field shadows when generation is `shadow`.
- **D-M07G-3** — Canonical field identifier is dotted path `policy.carrier_name`.
- **D-M07G-4** — Independent module pair; no shared name-extractor abstraction or representation cache (M08).
- **D-M07G-5** — `normalize_carrier_name` reimplements `canonical_field_value` string semantics; not `naic_utils`.
- **D-M07G-6** — Conservative label-anchored multi-token extraction; bare `company` not a label; logo/header without labels → `candidate_missing`.
- **D-M07G-7** — Value-free telemetry event `carrier_name_shadow_observed` with fixed allowlist.
- **D-M07G-8** — Exclude underwriter labels (`underwriter`, `underwritten by`).
- **D-M07G-9** — Exclude routing/hints matcher, NAIC/form/VIN, M01, M08, authority promotion.
- **D-M07G-10** — Worker base is held stack tip `extract/07f-insured-name-persistence`, not NEP-only.

## Outcomes & Retrospective

(To be filled after Tester/Reviewer.)

## Validation and Acceptance

See packet verification commands and acceptance criteria.

## Rollback

Runtime: `CANDIDATE_GENERATION_MODE=disabled`. Code: revert milestone branch. No migration.

## Related

- Packet: [`.agent/task_packets/m07g_carrier_name_shadow.md`](../../.agent/task_packets/m07g_carrier_name_shadow.md)
- Prior: [`insurance_document_intelligence_m07f_insured_name_persistence.md`](insurance_document_intelligence_m07f_insured_name_persistence.md) (HOLD stack)
- Follow-on: M07h carrier_name persistence (not authorized here)
