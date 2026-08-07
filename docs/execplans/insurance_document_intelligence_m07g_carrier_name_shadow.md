# Insurance Document Intelligence — M07g Carrier-Name Shadow

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: APPROVED_FOR_IMPLEMENTATION.** Authority effect: `shadow` (telemetry-only). Gemini remains the sole authoritative extraction baseline. No persistence; no new-runtime authority.

## Purpose / Big Picture

Add the next M07 scalar after insured-name (M07e/M07f): deterministic in-memory `policy.carrier_name` candidates with value-free shadow telemetry under existing `CANDIDATE_GENERATION_MODE`, cloning the M07e multi-token pattern. Persistence deferred to M07h. Underwriter is a separate later slice (M07i).

## Progress

- [x] (2026-08-07) Explorer + Migration Planner (`wfr_c3184117`) produced packet `.agent/task_packets/m07g_carrier_name_shadow.md`
- [x] (2026-08-07) Explicit user approval recorded below
- [ ] Branch `extract/07g-carrier-name-shadow` from `extract/07f-insured-name-persistence` tip `a4d9aa0` (not bare NEP)
- [ ] Extractor + shadow observer + fifth extraction_service runner
- [ ] Focused + deterministic tests green
- [ ] Independent Tester + Reviewer
- [ ] Human merge sequencing (held stack M07e→M07f→M07g)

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

## Decision Log

Recorded in the task packet as D-M07G-* (copy on Worker start after approval).

## Outcomes & Retrospective

(To be filled after implementation.)

## Validation and Acceptance

See packet verification commands and acceptance criteria.

## Rollback

Runtime: `CANDIDATE_GENERATION_MODE=disabled`. Code: revert milestone branch. No migration.

## Related

- Packet: [`.agent/task_packets/m07g_carrier_name_shadow.md`](../../.agent/task_packets/m07g_carrier_name_shadow.md)
- Prior: [`insurance_document_intelligence_m07f_insured_name_persistence.md`](insurance_document_intelligence_m07f_insured_name_persistence.md) (HOLD stack)
- Follow-on: M07h carrier_name persistence (not authorized here)
