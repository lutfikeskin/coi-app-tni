# Insurance Document Intelligence — M07R-B Immutable Representation History

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: APPROVED_FOR_IMPLEMENTATION.** Authority effect: `none` (shadow persistence semantics only). Gemini remains the sole authoritative extraction baseline. No new-runtime authority.

## Purpose / Big Picture

Stop destructive document-core rewrite so multiple `document_processor` runs (and their pages/regions/candidates) can coexist for bake-off, audit, and evaluation. Scope evidence linking to the latest processor run. Supersedes M06b/M06c delete-then-insert decisions for the persist path.

## Progress

- [x] (2026-08-08) Explorer + Migration Planner (`wfr_969b5605`) produced packet `.agent/task_packets/m07rb_immutable_representation_history.md`
- [x] (2026-08-08) Explicit user approval recorded below
- [ ] Branch `extract/07rb-immutable-representation-history` from `new-extraction-pipeline` @ `f950be4`
- [ ] Alembic + append-only persist + latest-run evidence index (Worker)
- [ ] Focused tests + docs
- [ ] Independent Tester + Reviewer
- [ ] Human merge to NEP via GitHub PR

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
- **D-M07RB-2 — Stop full document-core cascade delete on persist.**
- **D-M07RB-3 — Evidence index scopes to latest document_processor run.**
- **D-M07RB-4 — No fingerprint dedupe; each persist appends.**
- **D-M07RB-5 — Delete NULL component_run_id orphan pages/regions before NOT NULL.**
- **D-M07RB-6 — Unique `(tenant_id, document_id, component_run_id, page_number)`.**
- **D-M07RB-7 — Replace rewrite tests with coexistence tests.**

## Validation

```text
pytest tests/test_document_core_persistence.py tests/test_document_core_schema.py tests/test_candidate_persistence.py tests/test_stamp_alembic_head.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py
```

## Rollback

Revert branch / downgrade new Alembic revision (fail-closed if duplicates block old unique). Flags default disabled. Gemini untouched.

## Related

- Packet / approval under `.agent/task_packets/m07rb_*`
- Prior: M07R-A merged (PR #19); M06b/M06c rewrite decisions superseded for persist path
- Follow-on: M07R-C entity identity; M07R-S scalar rename; M08b after M07R P1 gate
