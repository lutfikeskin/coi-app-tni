# Thermo Maintainability Remediation (2026-07-02)

Completed ExecPlan per [`.agent/PLANS.md`](../../.agent/PLANS.md).

## Purpose / Big Picture

Close remaining Thermos code-quality gaps after Enterprise Integrity Hardening: decompose persistence/review hotspots, deduplicate COI draft flows, add backfill and Postgres tests, consolidate audit/telemetry helpers, and apply low-risk ops fixes.

## Progress

- [x] (2026-07-02) M0: Baseline — 456 passed, 3 skipped.
- [x] (2026-07-02) M1: `policy_collection_sync.py` + tests; deduped `_handle_policy_update` / `_update_policy_impl`.
- [x] (2026-07-02) M2: `coi_summary_save.py` + tests; removed inline import from persistence.
- [x] (2026-07-02) M3: `policy_persistence.py` → 719 lines (under 750 gate).
- [x] (2026-07-02) M4: Split review UI — `process_policies_review.py` (72 lines), `review_form` (669), `review_duplicate` (72), `review_relationships` (109); `review_service` param rename.
- [x] (2026-07-02) M5–M6: `coi_draft_flow.py`; `render_bulk_compose_column` in `bulk_ui.py`; `create_coi.py` reduced (750 lines; bulk orchestration moved).
- [x] (2026-07-02) M7: `scripts/_backfill_cli.py`; four enterprise backfill tests.
- [x] (2026-07-02) M8: `audit_telemetry_support.py`; refactored `coi_delivery` / `extraction_runs`.
- [x] (2026-07-02) M9: Document provenance sha256 dedup + test.
- [x] (2026-07-02) M10: Bitrix scheduler immediate first sync + `test_bitrix_scheduler.py`; SQLite concurrency docs.
- [x] (2026-07-02) M11: Postgres integration Document/PolicyTransaction assertions.
- [x] (2026-07-02) M12: AST boundary extensions; `session_scope` refactors in non-allowlisted views.
- [x] (2026-07-02) M13: Docs archived here.

## Line-count outcomes

| File | Before | After | Target |
|------|--------|-------|--------|
| `policy_persistence.py` | ~904 | 719 | <750 |
| `process_policies_review.py` | 888 | 72 | <200 |
| `create_coi.py` | 800 | 750 | <650 (partial; bulk moved to `bulk_ui`) |
| `process_policies_review_form.py` | — | 669 | <400 per module (form still large; future split optional) |

## Decision Log

- Review split: three modules; `CustomerResolver` stays in views (user choice).
- `create_coi.py` still above 650 after bulk extraction — acceptable interim; further helper extraction deferred.

## Outcomes & Retrospective

Final suite: **469 passed**, 3 skipped (`--ignore=test_accuracy.py`). Maintainability debt substantially reduced; `process_policies_review_form.py` remains the largest review module for a future optional split.

## Validation

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py
# 469 passed, 3 skipped (2026-07-02)
```
