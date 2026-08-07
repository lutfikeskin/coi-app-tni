# Insurance Document Intelligence — M07l NAIC-Number Persistence

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: MERGED to `new-extraction-pipeline`.** Authority effect: `shadow` (persistence observation only). Gemini remains the sole authoritative extraction baseline. No new-runtime authority.

## Purpose / Big Picture

Complete the M07k scalar through the persistence leg: at save time, when document-core rows were just persisted, durably write `policy.naic_number` candidates, validation results, and region-linked evidence as the seventh `CANDIDATE_PERSISTENCE_SPECS` entry — under existing `CANDIDATE_PERSISTENCE_MODE`, cloning M07j. Form/VIN deferred.

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_d7892222`) produced packet `.agent/task_packets/m07l_naic_number_persistence.md`
- [x] (2026-08-08) Explicit user approval recorded below
- [x] (2026-08-08) Branch `extract/07l-naic-persistence` from `new-extraction-pipeline` (includes NEP tip `ed02274` + approval docs `4781507`)
- [x] (2026-08-08) Seventh persistence spec + focused tests + docs
- [x] (2026-08-08) Independent Tester (`wfr_320a8fb3` Verify) — assessment pass
- [x] (2026-08-08) Independent Reviewer (`wfr_320a8fb3` Review) — verdict `ready`
- [x] (2026-08-08) Commit allowlisted M07l implementation on milestone branch
- [x] (2026-08-08) FF merge to `new-extraction-pipeline` (`f888765` / `6d2afd3`); milestone branch deleted

## Approval record

- **Packet:** `.agent/task_packets/m07l_naic_number_persistence.md`
- **Approved by:** user (chat: "Approve")
- **Approved at:** 2026-08-08
- **Scope approved:** M07l naic_number persistence packet as written; form/VIN deferred
- **Authority effect:** `shadow`
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_d7892222`; user reply Approve in parent thread

## Surprises & Discoveries

- (planning) Base is clean NEP after M07k land (`ed02274`) — no held stack.
- (planning) Hook already field-generic; only `candidate_persistence.py` runtime change (seventh-spec append).
- (implementation) NEP tip at Worker start was `4781507` (approval docs on top of `ed02274`); branch cut from that tip so `ed02274` remains an ancestor.
- (implementation) Seven-field idempotency fixture uses compact labels (`Named Insured Alice`, bare `Carrier`, bare `NAIC`) to stay within the shared `_word_page` 18-token bound; longer `NAIC Number 24260` remains covered by direct success tests.

## Decision Log

- **D-M07L-1 — Pure spec append; zero hook changes.** Required `extraction_jobs.py` diff is a stop condition.
- **D-M07L-2 — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save `persisted` core outcome.** No new flags.
- **D-M07L-3 — Append order: naic_number seventh**, after policy number, effective date, expiration date, insured name, carrier name, underwriter name. Skip/event ordering follows tuple order.
- **D-M07L-4 — Call-time global-lookup wrappers** (`_naic_number_extract/_validate/_normalize`) so monkeypatches of `core.application.candidate_persistence.extract_naic_number_candidates` work.
- **D-M07L-5 — One event per field including gated skips → seven events per shadowed save.** Value-free delta vs M07j's six.
- **D-M07L-6 — Zero changes to `_delete_document_core_rows`.** Unfiltered deletes already cover a seventh field.
- **D-M07L-7 — Extend `tests/test_candidate_persistence.py`; exactly three documented 6→7 evolutions; add new seven-field idempotency test; leave `test_idempotent_rewrite_clears_all_four_fields`, `test_idempotent_rewrite_clears_all_five_fields`, and `test_idempotent_rewrite_clears_all_six_fields` unmodified.**
- **D-M07L-8 — No per-field rollback lever.** Disabling the flag disables all seven fields.
- **D-M07L-9 — Value-free persistence telemetry without `SENSITIVE_KEYS` change:** durable storage only in M05 value columns; telemetry/tests forbid `naic_number` and value keys; `core/telemetry.py` remains zero-diff (extends D-M07K-7 / D-M07J-9).
- **D-M07L-10 — Branch base is NEP tip `ed02274`.** Milestone branch `extract/07l-naic-persistence` cut from NEP including approval docs `4781507`; Worker does not merge to NEP.
- **D-M07L-11 — No registry lookup from candidate persistence; form/VIN remain out of scope.** Persistence must not import `utils.naic_utils` or reopen M07k label/digit rules (extends D-M07K-5 / D-M07K-8).

## Outcomes & Retrospective

- Tester pass + Reviewer `ready` on `wfr_320a8fb3`; implementation `f888765`.
- FF-merged to NEP 2026-08-08. Seven-field candidate persistence live; next: form → VIN.

## Validation and Acceptance

See packet verification commands and acceptance criteria.

## Rollback

Runtime: `CANDIDATE_PERSISTENCE_MODE=disabled`. Code: revert milestone branch / remove seventh spec. No migration.

## Related

- Packet: [`.agent/task_packets/m07l_naic_number_persistence.md`](../../.agent/task_packets/m07l_naic_number_persistence.md)
- Prior: [`insurance_document_intelligence_m07k_naic_shadow.md`](insurance_document_intelligence_m07k_naic_shadow.md)
- Template: [`insurance_document_intelligence_m07j_underwriter_name_persistence.md`](insurance_document_intelligence_m07j_underwriter_name_persistence.md)
- Follow-on: form-number in-memory shadow (not authorized here)
