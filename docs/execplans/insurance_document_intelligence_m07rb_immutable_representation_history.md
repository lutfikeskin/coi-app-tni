# Insurance Document Intelligence — M07R-B Immutable Representation History

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: MERGED to `new-extraction-pipeline` via PR #20.** Authority effect: `none` (shadow persistence semantics only). Gemini remains the sole authoritative extraction baseline. No new-runtime authority.

## Purpose / Big Picture

Stop destructive document-core rewrite so multiple `document_processor` runs (and their pages/regions/candidates) can coexist for bake-off, audit, and evaluation. Scope evidence linking to the latest processor run. Supersedes M06b/M06c delete-then-insert decisions for the persist path.

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_969b5605`) produced packet `.agent/task_packets/m07rb_immutable_representation_history.md`
- [x] (2026-08-08) Explicit user approval recorded below
- [x] Branch `extract/07rb-immutable-representation-history` from `new-extraction-pipeline` (includes `f950be4` + approval commit)
- [x] Alembic `q3r4s5t6u7v8` + append-only persist + latest-run evidence index (Worker)
- [x] Focused tests + docs (Worker)
- [x] (2026-08-08) Independent Tester pass (`wfr_5fa59e8c` / M07R-B-tester-001); Reviewer `ready` (REV-001 uncommitted only)
- [x] (2026-08-08) Human merge to NEP via GitHub PR #20 (`aa8c686`)

## Approval record

- **Packet:** `.agent/task_packets/m07rb_immutable_representation_history.md`
- **Approval record:** `.agent/task_packets/m07rb_immutable_representation_history_approval.md`
- **Approved by:** user (BB thread `thr_pbj83f8yz2`)
- **Approved at:** 2026-08-08
- **Scope approved:** M07R-B packet as written (D-M07RB-1..7)
- **Authority effect:** `none` / shadow persistence only
- **Implementation authorized:** yes
- **Approval evidence:** plan workflow `wfr_969b5605`; user reply "Approved"

## Decision Log

- **D-M07RB-1 — Scope = immutable representation history;** scalar rename deferred to M07R-S.
- **D-M07RB-2 — Stop full document-core cascade delete on persist.** Removed `_delete_document_core_rows`; renamed rewrite path to `_append_document_core_rows`.
- **D-M07RB-3 — Evidence index scopes to latest document_processor run.** `_latest_document_processor_run_id` + `_build_word_region_index` filter.
- **D-M07RB-4 — No fingerprint dedupe; each persist appends.**
- **D-M07RB-5 — Delete NULL component_run_id orphan pages/regions before NOT NULL.**
- **D-M07RB-6 — Unique `(tenant_id, document_id, component_run_id, page_number)`.** Migration `q3r4s5t6u7v8`; ORM synced.
- **D-M07RB-7 — Replace rewrite tests with coexistence tests.**
- **Supersedes (persist path only):** M06b D-M06B-5; M06c D-M06C-4; M07b–M07p “zero changes to `_delete_document_core_rows`”.

## Surprises & Discoveries

- Branch cut from NEP tip `d3ff6a1` (approval docs) which includes packet base `f950be4`.
- `_delete_document_core_rows` had no remaining callers after append-only change; function removed with unused candidate imports from `document_core_persistence.py`.

## Validation

```text
.venv/bin/pytest tests/test_document_core_persistence.py tests/test_document_core_schema.py tests/test_candidate_persistence.py tests/test_stamp_alembic_head.py -v
# observed (Worker): 100 passed

.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
# observed (Worker): 1425 passed, 14 skipped
```

Skipped: live accuracy; PostgreSQL alembic upgrade/downgrade (no local PG); browser e2e (unrelated UI heading flake / not authorized for this packet).

## Rollback

1. Revert milestone branch commits (or `git revert` after NEP merge).
2. `alembic downgrade p2q3r4s5t6u7` (fails closed if duplicate `(document_id, page_number)` blocks restoring old unique).
3. Flags remain default `disabled`; accumulated shadow rows are inert.
4. Gemini baseline and canonical save untouched.

## Related

- Packet / approval under `.agent/task_packets/m07rb_*`
- Prior: M07R-A merged (PR #19); M06b/M06c rewrite decisions superseded for persist path
- Follow-on: M07R-C entity identity; M07R-S scalar rename; M08b after M07R P1 gate
