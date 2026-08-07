# Insurance Document Intelligence — M07j Underwriter-Name Persistence

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: MERGED to `new-extraction-pipeline`.** Authority effect: `shadow` (persistence observation only). Gemini remains the sole authoritative extraction baseline. No new-runtime authority.

## Purpose / Big Picture

Complete the M07i scalar through the persistence leg: at save time, when document-core rows were just persisted, durably write `policy.underwriter_name` candidates, validation results, and region-linked evidence as the sixth `CANDIDATE_PERSISTENCE_SPECS` entry — under existing `CANDIDATE_PERSISTENCE_MODE`, cloning M07h. NAIC/form/VIN deferred.

## Progress

- [x] (2026-08-07) Explorer + Migration Planner (`wfr_c1414037`) produced packet `.agent/task_packets/m07j_underwriter_name_persistence.md`
- [x] (2026-08-07) Explicit user approval recorded below
- [x] (2026-08-07) Branch `extract/07j-underwriter-name-persistence` from `new-extraction-pipeline` (includes NEP tip `63cc209` + approval docs `c011684`)
- [x] (2026-08-07) Sixth persistence spec + focused tests + docs
- [x] (2026-08-07) Independent Tester (`wfr_9ccdd747` Verify) — assessment pass
- [x] (2026-08-07) Independent Reviewer (`wfr_9ccdd747` Review) — verdict `ready`
- [x] (2026-08-07) Commit allowlisted M07j implementation on milestone branch (`c44ecd8`)
- [x] (2026-08-08) FF merge to `new-extraction-pipeline` (`c44ecd8` / `5b31edc`); milestone branch deleted

## Approval record

- **Packet:** `.agent/task_packets/m07j_underwriter_name_persistence.md`
- **Approved by:** user (chat: "Approve")
- **Approved at:** 2026-08-07
- **Scope approved:** M07j underwriter_name persistence packet as written; NAIC/form/VIN deferred
- **Authority effect:** `shadow`
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_c1414037`; user reply Approve in parent thread

## Surprises & Discoveries

- (planning) Base is clean NEP after M07i land (`63cc209`) — no held stack.
- (planning) Hook already field-generic; only `candidate_persistence.py` runtime change (sixth-spec append).
- (planning) Exactly three tests evolve 5→6; leave four/five-field idempotency tests unmodified.
- (implementation) NEP tip at Worker start was `c011684` (approval docs on top of `63cc209`); branch cut from that tip so `63cc209` remains an ancestor.
- (implementation) Six-field idempotency fixture must use compact two-token underwriter labels (`Underwriter UFCC` / `Underwriter MMIC`) because shared `_word_page` vertical spacing overflows 0..1 beyond 18 tokens; longer `Underwritten by …` phrase remains covered by direct success tests.

## Decision Log

- **D-M07J-1 — Pure spec append; zero hook changes.** Required `extraction_jobs.py` diff is a stop condition.
- **D-M07J-2 — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save `persisted` core outcome.** No new flags.
- **D-M07J-3 — Append order: underwriter_name sixth**, after policy number, effective date, expiration date, insured name, carrier name.
- **D-M07J-4 — Call-time global-lookup wrappers** (`_underwriter_name_extract/_validate/_normalize`) so monkeypatches work.
- **D-M07J-5 — One event per field including gated skips → six events per shadowed save.**
- **D-M07J-6 — Zero changes to `_delete_document_core_rows`.** Unfiltered deletes already cover a sixth field.
- **D-M07J-7 — Extend `tests/test_candidate_persistence.py`; exactly three documented 5→6 evolutions; add new six-field idempotency test; leave four- and five-field idempotency tests unmodified.**
- **D-M07J-8 — No per-field rollback lever.** Disabling the flag disables all six fields.
- **D-M07J-9 — Value-free persistence telemetry without `SENSITIVE_KEYS` change.** `core/telemetry.py` remains zero-diff.
- **D-M07J-10 — Branch base is NEP including tip `63cc209`.** Milestone branch `extract/07j-underwriter-name-persistence`; Worker does not merge to NEP.
- **D-M07J-11 — Carrier/underwriter mutual exclusion remains extractor-owned; NAIC/form/VIN remain out of scope.**

## Outcomes & Retrospective

- Tester pass + Reviewer `ready` on `wfr_9ccdd747`; implementation `c44ecd8`.
- FF-merged to NEP 2026-08-08. Six-field candidate persistence live under existing flags; next slice NAIC in-memory shadow.

## Validation and Acceptance

See packet verification commands and acceptance criteria. Worker ran focused + related + deterministic suite (outcomes in handoff).

## Rollback

Runtime: `CANDIDATE_PERSISTENCE_MODE=disabled`. Code: revert milestone branch / remove sixth spec. No migration.

## Related

- Packet: [`.agent/task_packets/m07j_underwriter_name_persistence.md`](../../.agent/task_packets/m07j_underwriter_name_persistence.md)
- Prior: [`insurance_document_intelligence_m07i_underwriter_name_shadow.md`](insurance_document_intelligence_m07i_underwriter_name_shadow.md)
- Template: [`insurance_document_intelligence_m07h_carrier_name_persistence.md`](insurance_document_intelligence_m07h_carrier_name_persistence.md)
- Follow-on: NAIC in-memory shadow (not authorized here)
