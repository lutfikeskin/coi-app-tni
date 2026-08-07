# Insurance Document Intelligence — M07d Expiration-Date Candidate Persistence

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). M07d has authority effect `shadow` (persistence-only observation): Gemini remains the sole authoritative extraction baseline and rollback path. Nothing reads the persisted candidate rows; no resolution columns are written; canonical save behavior is unchanged.

## Purpose / Big Picture

Complete the M07c scalar field through the persistence leg proven in M06c/M07b: at save time, when document-core rows were just persisted, durably write expiration-date candidates, validation results, and region-linked evidence alongside the existing policy-number and effective-date rows — by appending `EXPIRATION_DATE_SPEC` to the M07b-generalized `CANDIDATE_PERSISTENCE_SPECS`, under the existing `CANDIDATE_PERSISTENCE_MODE` flag, with zero changes to the save hook.

## Scope

- `core/application/candidate_persistence.py` only (runtime): import the M07c module, add call-time extract/validate/normalize wrappers, `EXPIRATION_DATE_SPEC`, append to `CANDIDATE_PERSISTENCE_SPECS`, add `persist_expiration_date_candidates` thin wrapper.
- `core/application/extraction_jobs.py`: **zero diff** — the hook loop, skip construction, and emitter are already spec-generic (acceptance criterion).
- Focused tests extending `tests/test_candidate_persistence.py`; exactly three documented existing-assertion evolutions (field-count assertions 2→3).
- Docs: `docs/EXTRACTION.md` persistence section becomes M06c / M07b / M07d; `.env.example` comment; README index row.

## Explicit non-goals

No other fields, no resolution persistence (M08), no new flags, no migration, no delete-order changes (re-verified unnecessary), no registry or region-index sharing, no changes to the M07c in-memory shadow or `modules/extraction/`, no OCR/provider calls, no canonical save change, no authority.

## Progress

- [x] (2026-08-07) Task packet `.agent/task_packets/m07d_expiration_date_persistence.md` — **APPROVED** for implementation (architecture-alignment remediation after Phase-1 cleanup)
- [x] Branch `extract/07d-expiration-date-persistence` created from latest `new-extraction-pipeline` (tip `b8dc074`; includes cleanup Packets 1–4)
- [x] `EXPIRATION_DATE_SPEC` + wrappers appended; existing M06c/M07b unit tests pass unmodified
- [x] Focused expiration-date persistence tests added (success, empty, invalid, idempotent rewrite, unresolved refs, tenant mismatch, independence, telemetry identity); exactly three documented assertion evolutions
- [x] Deterministic suite green; M04/M06/M07a/M07b/M07c suites untouched
- [x] `docs/EXTRACTION.md` section extended; README index row; `.env.example` comment
- [x] (2026-08-07) Independent Tester verification (`wfr_043bd2d0` Verify) — VERIFIED; 33 / 76 / 1142+14 skipped
- [x] (2026-08-07) Independent Reviewer approval (`wfr_043bd2d0` Review) — verdict `ready` (REV-001 commit-before-merge)
- [x] (2026-08-07) Commit on milestone branch; merge to `new-extraction-pipeline` (`66b4b0a`)
- [x] (2026-08-07) Milestone branch deleted after merge (remote + local)

## Approval record

- **Packet:** `.agent/task_packets/m07d_expiration_date_persistence.md`
- **Approved by:** user (chat; continue remediation / align milestones with original architecture after Packet 4 merge)
- **Approved at:** 2026-08-07
- **Scope approved:** Decision Log D-M07D-1 through D-M07D-9; shadow persistence append only; rebase onto current NEP tip before Worker start
- **Authority effect:** `shadow` (persistence-only)
- **Implementation authorized:** yes
- **Approval evidence:** user instruction after Phase-1 Packet 4 merge — continue remediation to align implemented and future milestones with original architecture; M07d is the next Phase-3 scalar persistence slice per [`../architecture/nep_architecture_alignment.md`](../architecture/nep_architecture_alignment.md)

## Surprises & Discoveries

- (planning) The M07b generalization fully absorbed the hook: `_maybe_persist_candidates_after_save`, per-spec skip outcomes, and the emitter are all spec-driven, so M07d changes exactly one runtime file — `extraction_jobs.py` zero-diff is an acceptance criterion, not an aspiration.
- (planning) Exactly three existing assertions count field totals (`run count == 2`, two `len(outcomes) == 2`); every other existing test uses per-field lookups or implementation-name filters and passes unmodified — verified line-by-line before scoping the permitted evolutions.
- (planning) `test_idempotent_rewrite_clears_both_fields` calls the two field wrappers directly rather than the spec loop, so it is unaffected; a new all-three-fields idempotency test is added instead of evolving it.
- (implementation) Append absorbed without `extraction_jobs.py` changes; call-time wrappers enable monkeypatch failure/unresolved-ref tests for the third field.

## Decision Log

- Decision (D-M07D-1): Pure spec append; zero hook changes; a required `extraction_jobs.py` diff is a stop condition.
  Rationale: Verified the hook iterates `CANDIDATE_PERSISTENCE_SPECS` generically and the emitter reads identity from outcomes.
- Decision (D-M07D-2): Reuse `CANDIDATE_PERSISTENCE_MODE`; inherit the hard same-save dependency on a `persisted` core outcome.
  Rationale: The flag names the capability (precedent D-M07-2/D-M07B-2).
- Decision (D-M07D-3): Expiration appended third; tuple order drives event/skip ordering.
  Rationale: Extends D-M07B-4; stable ordering keeps per-index test assertions meaningful.
- Decision (D-M07D-4): Call-time global-lookup wrappers mirroring the existing `_effective_date_*` pattern.
  Rationale: Test monkeypatches of module attributes (failure injection, unresolved refs) must keep working.
- Decision (D-M07D-5): One event per field including gated skips — three events per shadowed save.
  Rationale: Symmetric per-field observability; value-free delta vs M07b's two.
- Decision (D-M07D-6): No `_delete_document_core_rows` changes.
  Rationale: Re-verified unfiltered deletes of candidates and `field_extractor` runs.
- Decision (D-M07D-7): Extend `tests/test_candidate_persistence.py`; exactly three documented existing-assertion evolutions.
  Rationale: Reuses module-private job fixtures; explicit list lets the Reviewer distinguish extension from weakening.
- Decision (D-M07D-8): No per-field rollback lever; disabling the flag disables all three fields.
  Rationale: Flag-scope precedent (D-M07B-9); decide otherwise at approval, not after implementation.
- Decision (D-M07D-9): Third scalar completes its shadow→persist pairing; further scalars are separate slices; the spec tuple remains a static constant, not a registry.
  Rationale: AGENTS.md M07 one-field-per-slice discipline; planner/registry work is M08.

## Validation and Acceptance

```text
pytest tests/test_candidate_persistence.py -v
pytest tests/test_expiration_date_shadow.py tests/test_effective_date_shadow.py tests/test_policy_number_shadow.py tests/test_document_core_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

No migration commands (no schema change). Live accuracy intentionally skipped: no provider behavior changes.

## Rollback

- Runtime: set `CANDIDATE_PERSISTENCE_MODE=disabled` — immediate; disables persistence for all three fields; no reader depends on rows.
- Data: inert shadow rows; optional cleanup in FK order evidence → candidates → `field_extractor` component runs.
- Code: revert milestone branch commits; restores the M07b two-field spec tuple exactly; stale expiration rows are cleared by the next re-save's shared delete.
- Gemini baseline untouched throughout.

## Outcomes & Retrospective

(Complete at closure. Natural next slices: M07e — `named_insured` shadow (first non-date, non-identifier scalar with normalization questions to plan carefully), or begin M08 planner/resolver groundwork including region-index sharing and the per-field test-module split flagged in packet R5.)
