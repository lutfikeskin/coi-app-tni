# Insurance Document Intelligence — M07f Insured-Name Candidate Persistence

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: APPROVED / merge-ready on stacked branch** (M07e HOLD). Authority effect: `shadow` (persistence-only observation). Gemini remains the sole authoritative extraction baseline. Nothing reads persisted candidate rows; no resolution columns; canonical save unchanged.

## Purpose / Big Picture

Complete the M07e scalar through the persistence leg proven in M06c/M07b/M07d: at save time, when document-core rows were just persisted, durably write `policy.insured_name` candidates, validation results, and region-linked evidence as the fourth `CANDIDATE_PERSISTENCE_SPECS` entry — under existing `CANDIDATE_PERSISTENCE_MODE`, with zero changes to the save hook if still generic.

## Progress

- [x] (2026-08-07) Explorer + Migration Planner (`wfr_509930b1`) produced packet `.agent/task_packets/m07f_insured_name_persistence.md`
- [x] (2026-08-07) Explicit user approval recorded below
- [x] (2026-08-07) Branch `extract/07f-insured-name-persistence` cut from `extract/07e-insured-name-shadow` tip `9a87765` (includes `b6f2ec6` / M07e; not bare NEP)
- [x] (2026-08-07) `INSURED_NAME_SPEC` append + focused tests (exactly three 3→4 evolutions) + docs
- [x] (2026-08-07) Independent Tester (`wfr_a47c1f4f` Verify) — assessment pass; 41 / 104 / 1178+14 skipped
- [x] (2026-08-07) Independent Reviewer (`wfr_a47c1f4f` Review) — verdict `ready` (commit then human merge sequencing)
- [x] (2026-08-07) Commit allowlisted M07f implementation on milestone branch
- [ ] Human merge sequencing (M07e HOLD; M07f stacks on M07e → NEP when you decide)

## Approval record

- **Packet:** `.agent/task_packets/m07f_insured_name_persistence.md`
- **Approved by:** user (chat: "approve")
- **Approved at:** 2026-08-07
- **Scope approved:** M07f insured-name persistence packet as written; base = M07e branch tip; M07e remains HOLD unmerged to NEP
- **Authority effect:** `shadow` (persistence-only)
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_509930b1`; user reply approve in parent thread

## Surprises & Discoveries

- (planning) M07e is Reviewer-ready but **held** unmerged; M07f must base on `extract/07e-insured-name-shadow` (`b6f2ec6`), not `new-extraction-pipeline` (`563e894` lacks extractor).
- (planning) Persistence will store name `raw_value`/`normalized_value` in `extraction_candidates` when flag is on — same M05/M06c pattern as other fields; PII at rest accepted for shadow measurement; telemetry remains value-free.
- (planning) Exactly three existing assertion evolutions expected (field counts 3→4), mirroring M07d’s 2→3.

## Decision Log

Accepted from packet (Worker start):

- **D-M07F-1** — Pure spec append; zero `extraction_jobs.py` changes
- **D-M07F-2** — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save core `persisted`
- **D-M07F-3** — Append order: insured_name fourth
- **D-M07F-4** — Call-time global-lookup wrappers for monkeypatches
- **D-M07F-5** — One event per field including gated skips → four events per shadowed save
- **D-M07F-6** — Zero changes to `_delete_document_core_rows`
- **D-M07F-7** — Exactly three documented 3→4 test evolutions; new four-field idempotency test; leave three-field idempotency unmodified
- **D-M07F-8** — No per-field rollback lever
- **D-M07F-9** — PII-safe persistence: values only in M05 columns; telemetry forbids `insured_name`/value keys
- **D-M07F-10** — Branch base is M07e tip under HOLD; Worker does not merge

## Outcomes & Retrospective

- Worker implemented `INSURED_NAME_SPEC` as fourth `CANDIDATE_PERSISTENCE_SPECS` entry with thin wrapper `persist_insured_name_candidates`.
- `git diff -- core/application/extraction_jobs.py` empty (D-M07F-1).
- Focused + deterministic suite results recorded in Worker handoff; Tester/Reviewer next.

## Validation and Acceptance

See packet verification commands and acceptance criteria.

## Rollback

Runtime: `CANDIDATE_PERSISTENCE_MODE=disabled` (disables all persisted fields). Code: revert milestone branch. Optional FK-order delete of evidence/candidates/`field_extractor` runs. Gemini untouched.

## Related

- Packet: [`.agent/task_packets/m07f_insured_name_persistence.md`](../../.agent/task_packets/m07f_insured_name_persistence.md)
- Prior shadow: [`insurance_document_intelligence_m07e_insured_name_shadow.md`](insurance_document_intelligence_m07e_insured_name_shadow.md) (HOLD unmerged)
- Clone: [`insurance_document_intelligence_m07d_expiration_date_persistence.md`](insurance_document_intelligence_m07d_expiration_date_persistence.md)
