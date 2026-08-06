# Insurance Document Intelligence — M06c Save-Time Candidate and Evidence Persistence

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). M06c has authority effect `shadow`: Gemini remains the sole authoritative extraction baseline. Persisted candidates and evidence must not affect canonical saves, returned tuples, or resolution columns on `extracted_fields`.

## Purpose / Big Picture

Complete the M06 walking skeleton's persistence leg for `policy.policy_number`: after save-time Path B regions (M06b), durably write competing candidates and region-linked evidence behind `CANDIDATE_PERSISTENCE_MODE`, with FK-safe rewrite coordination and value-free telemetry.

## Progress

- [x] Task packet approved (2026-08-06) — including D-M06C-3 and D-M06C-4 amendments.
- [x] Branch `extract/06c-candidate-evidence-persistence` created from `new-extraction-pipeline`.
- [x] Flag + threading (`CANDIDATE_PERSISTENCE_MODE`, config/runtime/streamlit/`.env.example`)
- [x] Writer module + evidence_ref → region_id mapping (`core/application/candidate_persistence.py`)
- [x] Extended M06b delete order (unconditional) in `_delete_document_core_rows`
- [x] `save_review_for_job` hook after document-core persist (both call sites)
- [x] Focused tests + M06b rewrite regression
- [x] Worker deterministic suite green (`1059 passed, 14 skipped`)
- [x] Independent Tester verification (PASS)
- [x] Independent Reviewer approval (ready — MEDIUM: SQLite FK pragma; LOW: uncommitted WT)
- [x] Commit + merge to `new-extraction-pipeline` (FF-merged at `079b128`, 2026-08-06).

## Approval record

- **Packet:** `.agent/task_packets/m06c_candidate_evidence_persistence.md`
- **Approved by:** user (explicit chat approval)
- **Approved at:** 2026-08-06
- **Scope approved:** M06c including D-M06C-1..11 with amendments D-M06C-3 (`field_extractor`) and D-M06C-4 (unconditional FK-safe delete)
- **Authority effect:** `shadow`
- **Implementation authorized:** yes

## Decision Log

- D-M06C-1: `CANDIDATE_PERSISTENCE_MODE` disabled|shadow, default disabled.
- D-M06C-2: Hard dependency on same-save document-core `persisted` outcome.
- D-M06C-3: `component_type="field_extractor"` (implementation_name attributes the policy-number extractor).
- D-M06C-4: Unconditional extended delete order before region rewrite.
- D-M06C-5: Persist all candidates with validation columns.
- D-M06C-6: Unresolved evidence refs skipped, never invented.
- D-M06C-7: No `extracted_fields` resolution column writes.
- D-M06C-8: `policy.policy_number` only.
- D-M06C-9: Hook after successful document-core persist; SAVEPOINT; never fail save.
- D-M06C-10: Value-free telemetry; values only in authorized DB JSON columns.
- D-M06C-11: Reuse M06b representation (no second parse).

## Surprises & Discoveries

- Evidence refs resolve via `(document_id, page_number, region_type='word', reading_order)` against the same representation M06b just persisted; unresolved refs increment `unresolved_evidence_count` only.
- Extending `_delete_document_core_rows` unconditionally is required so disabling `CANDIDATE_PERSISTENCE_MODE` after a shadow write cannot leave RESTRICT FKs blocking region rewrite.

## Validation

Worker observed (Tester must re-verify independently):

```text
.venv/bin/pytest tests/test_candidate_persistence.py -v
# 13 passed

.venv/bin/pytest tests/test_document_core_persistence.py tests/test_policy_number_shadow.py -v
# 32 passed

.venv/bin/pytest tests/test_document_core_shadow.py -v
# (included in full suite)

.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
# 1059 passed, 14 skipped

git diff --check
# clean
```

Live accuracy: skipped (no provider behavior changes).

## Rollback

- Runtime: `CANDIDATE_PERSISTENCE_MODE=disabled`
- Data: evidence → candidates → field_extractor component runs
- Code: revert milestone branch
- Gemini baseline untouched

## Outcomes & Retrospective

(Complete at closure after Tester/Reviewer.)
