# Insurance Document Intelligence — M07n Form-Number Persistence

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: MERGED to `new-extraction-pipeline`.** Authority effect: `shadow` (persistence observation only). Gemini remains the sole authoritative extraction baseline. No new-runtime authority.

## Purpose / Big Picture

Complete the M07m scalar through the persistence leg: durably write `endorsement.endorsement_form_number` candidates/evidence as the eighth `CANDIDATE_PERSISTENCE_SPECS` entry under existing `CANDIDATE_PERSISTENCE_MODE`, cloning M07l. VIN deferred.

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_4a74eedb`) produced packet `.agent/task_packets/m07n_form_number_persistence.md`
- [x] (2026-08-08) Explicit user approval recorded below (standing approval for remaining M07)
- [x] (2026-08-08) Branch `extract/07n-form-number-persistence` from `new-extraction-pipeline` (ancestor `b2d526c`; tip includes approval docs `e9abc60`)
- [x] (2026-08-08) Eighth persistence spec + focused tests + docs (Worker)
- [x] (2026-08-08) Independent Tester (`wfr_e9127300`) pass; Reviewer ready
- [x] (2026-08-08) Commit + FF merge to NEP under standing approval

## Approval record

- **Packet:** `.agent/task_packets/m07n_form_number_persistence.md`
- **Approved by:** user (standing approval — merge and continue until M07 complete)
- **Approved at:** 2026-08-08
- **Scope approved:** M07n form-number persistence packet as written; VIN deferred
- **Authority effect:** `shadow`
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_4a74eedb`; parent standing approval

## Surprises & Discoveries

- (implementation) NEP tip at Worker start was `e9abc60` (approval docs on top of `b2d526c`); branch cut from that tip so `b2d526c` remains an ancestor and specs were still seven entries.
- (implementation) Eight-field idempotency fixture uses prescribed compacted labels (`Policy#` / `EffDate` / `ExpDate` / `NamedInsured` / `Form#`) — 16 tokens within `_word_page` bounds.

## Decision Log

- **D-M07N-1 — Pure spec append; zero hook changes.** Required `extraction_jobs.py` diff is a stop condition. (Mirrors D-M07L-1.)
- **D-M07N-2 — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save `persisted` core outcome.** No new flags.
- **D-M07N-3 — Append order: form_number eighth**, after policy number, effective date, expiration date, insured name, carrier name, underwriter name, naic number. Skip/event ordering follows tuple order.
- **D-M07N-4 — Call-time global-lookup wrappers** (`_form_number_extract/_validate/_normalize`) so monkeypatches of `core.application.candidate_persistence.extract_form_number_candidates` work.
- **D-M07N-5 — One event per field including gated skips → eight events per shadowed save.** Value-free delta vs M07l's seven.
- **D-M07N-6 — Zero changes to `_delete_document_core_rows`.** Unfiltered deletes already cover an eighth field.
- **D-M07N-7 — Extend `tests/test_candidate_persistence.py`; exactly three documented 7→8 evolutions; add new eight-field idempotency test; leave `test_idempotent_rewrite_clears_all_four_fields` … `test_idempotent_rewrite_clears_all_seven_fields` unmodified.** (Mirrors M07l's add-not-mutate pattern.)
- **D-M07N-8 — No per-field rollback lever.** Disabling the flag disables all eight fields.
- **D-M07N-9 — Value-free persistence telemetry without `SENSITIVE_KEYS` change:** durable storage only in M05 value columns; telemetry/tests forbid `endorsement_form_number`, `form_number`, and value keys; `core/telemetry.py` remains zero-diff (extends D-M07M-7 / D-M07L-9).
- **D-M07N-10 — Branch base is NEP tip `b2d526c`.** Milestone branch `extract/07n-form-number-persistence` cut directly from `new-extraction-pipeline` (M07m already merged; no stacked-branch hold). Worker does not merge to NEP.
- **D-M07N-11 — Field path remains `endorsement.endorsement_form_number`; VIN and `policy.form_number` remain out of scope.** Persistence must not reopen M07m label/normalize rules (extends D-M07M-3 / D-M07M-5 / D-M07M-8). First `endorsement.*` persistence field is intentional.

## Outcomes & Retrospective

- Tester pass + Reviewer ready on `wfr_e9127300`.
- FF-merged under standing approval. Next: M07o VIN shadow.

## Validation and Acceptance

See packet verification commands and acceptance criteria.

## Rollback

Runtime: `CANDIDATE_PERSISTENCE_MODE=disabled`. Code: revert milestone branch / remove eighth spec. No migration.

## Related

- Packet: [`.agent/task_packets/m07n_form_number_persistence.md`](../../.agent/task_packets/m07n_form_number_persistence.md)
- Prior: [`insurance_document_intelligence_m07m_form_number_shadow.md`](insurance_document_intelligence_m07m_form_number_shadow.md)
- Template: [`insurance_document_intelligence_m07l_naic_number_persistence.md`](insurance_document_intelligence_m07l_naic_number_persistence.md)
- Follow-on: M07o VIN shadow (not authorized here)
