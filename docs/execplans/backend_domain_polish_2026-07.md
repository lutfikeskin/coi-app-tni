# Backend Domain Polish (2026-07)

Living document per `.agent/PLANS.md`. Follows completion of `backend_domain_boundary_cleanup_2026-07-01.md`.

## Purpose

Finish deferred view-layer polish: isolate Process Policies extraction UI, route extraction through `AppRuntime`, and remove hidden runtime reconstruction in settings backup callbacks.

## Progress

- [x] Extract `views/process_policies_extraction.py` (upload, batch extract, telemetry side effects).
- [x] Add `AppRuntime.extraction(session)` and ban direct `ExtractionService()` in views.
- [x] Inject `app_runtime` into `settings_backup` export audit callback.
- [x] Extend runtime and architecture guardrail tests.
- [x] Full unit suite: 398 passed, 1 skipped (`--ignore=tests/test_accuracy.py`).
- [x] Streamlit smoke: HTTP 200 on port 8620.
- [ ] Extraction accuracy gate (`test_accuracy.py` with `GEMINI_API_KEY`) — skipped in CI shell (key not set); run locally before production deploy.
- [x] Promote branch to `main` — fast-forward `origin/main` to `4ac1b40+` (July 2026).

## Validation

```bash
.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py
.venv\Scripts\python.exe -m pytest tests/test_accuracy.py -v   # requires GEMINI_API_KEY
```
