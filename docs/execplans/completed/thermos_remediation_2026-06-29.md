# Thermos Remediation (2026-06-29)

Living document for remediation of Thermos review findings on commits `9cd87d9` through `af52c1f` (includes canonical limits alignment in the final commit). Extends [backend_domain_platform.md](backend_domain_platform.md). Follow `.agent/PLANS.md` for format expectations.

## Purpose / Big Picture

Thermos flagged accidental repo artifacts, a backup-export audit session bug, portfolio pass-through bloat, duplicated helpers, and an oversized `policy_services.py`. After this remediation, Streamlit + SQLite production behavior is preserved while `AppRuntime` boundaries are tighter for future HTMX/API callers.

## Progress

- [x] M1 — Repo hygiene: `.gitignore` for MSI/playwright artifacts; `git rm --cached` tracked logs/playwright files.
- [x] M2 — **CRITICAL** backup export audit: `settings_backup` `on_click` uses `app_runtime.session_scope()` via `_record_backup_export`.
- [x] M3 — Review preview fallback in `process_policies.py`; bulk summary separator ` • `.
- [x] M4 — `resolve_event_retention_days()` (`EVENT_RETENTION_DAYS` → `APP_EVENT_RETENTION_DAYS`); `policy_normalization.py` dedup helpers; `DATABASE.md` telemetry retention section.
- [x] M5 — `modules/coi/constants.py`; `_generate_pdf_core` in `coi_workflow.py`; `create_coi.py` imports shared constants.
- [x] M6 — Slim `PortfolioService` to `dashboard()`; `get_policy_relationships` on `PolicyQueryService`; views use `policy_queries` / `policy_persistence`; `protocols.py`; dashboard actor + API spend metrics.
- [x] M7 — `PolicyReviewService` review-only API; UI button labels in `process_policies.py`; `EXISTING_POLICY_STATUSES` in `policy_normalization.py`.
- [x] M8 — `admin_operations.record_admin_operation`; `BackupService` refactor; dead `settings_backup` legacy sections removed; `AdminService` admin-email guard on approve/deny.
- [x] M9 — Split policy services into `policy_query.py`, `policy_persistence.py`, `policy_factory.py`, `policy_service_support.py`, `usage_service.py`; thin `policy_services.py` re-export shim.
- [x] M10 — `session_scope()` commit documentation; architecture test includes `core/services.py`; telemetry page already uses `TelemetryQueryService` (no dead imports).
- [x] Living doc + handoff cross-link.

## Surprises & Discoveries

- `policy_review.py` briefly self-imported `PolicyPersistenceService`; fixed during M9 split.
- `PortfolioService` pass-through methods were reintroduced during automated M9 work and removed again in M6 completion.
- `record_holder_reload` records telemetry/log only (no audit row), preserved when consolidating admin side effects.

## Decision Log

- Decision: Skip optional `git filter-repo` for 33MB MSI blob unless operator opts in.
  Rationale: Branch may already be pulled; history bloat accepted.
  Date/Author: 2026-06-29 / Agent.
- Decision: Keep `PolicyBatchSaveResult.summary_message` on the dataclass (markdown formatting for bulk save toasts).
  Rationale: View-layer bulk UI still consumes it; duplicate-preview labels moved to view per M7.
  Date/Author: 2026-06-29 / Agent.
- Decision: `PolicyService` in `core/services.py` remains explicit-forward compat facade after M9.
  Rationale: Tests and legacy imports; no `__getattr__` magic.

## Outcomes & Retrospective

Remediation closes Thermos blockers (export audit, repo hygiene) and structural debt (policy service decomposition, portfolio boundary, shared normalization/constants). Extraction prompts/schemas, coverage ontology validation, and Alembic history were not touched. Full validation: `pytest tests/ -v --ignore=tests/test_accuracy.py`.

## Validation

```powershell
python -m pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py -q
python -m pytest tests/ -v --ignore=tests/test_accuracy.py
streamlit run app.py
```

Manual: Settings backup download → audit log shows `admin.backup_exported`; process-policies duplicate preview survives forced preview error recovery.

Playwright CLI smoke (2026-06-29): Streamlit on `:8620` returned HTTP 200; Chromium rendered Sign in screen (`Insurance Doc Intelligence` title); screenshot saved to `output/playwright/thermos-remediation-sign-in.png`; console 0 errors / 0 warnings (1 verbose DOM note). Smoke also surfaced a circular import (`pipeline.py` → `core.services` → `policy_persistence`); fixed by importing `UsageService` from `core.application.usage_service` in `pipeline.py` and `gemini_transport.py`.
