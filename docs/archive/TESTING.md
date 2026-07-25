# Testing and verification

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

This is the canonical test-selection guide. Mandatory policy stays in [`AGENTS.md`](../AGENTS.md) and [`CLAUDE.md`](../CLAUDE.md); domain-specific expectations remain in the linked architecture documents.

Run commands from the repository root. On Windows, prefer the project interpreter:

```powershell
.\.venv\Scripts\python.exe -m pytest ...
```

The shorter `pytest ...` examples below are equivalent when the virtual environment is active.

## Baseline for every change

Before merging or closing work, run:

```bash
pytest tests/ -v --ignore=tests/test_accuracy.py
```

The suite includes architecture guards in `tests/test_architecture_boundaries.py`, application-service tests, platform runtime tests, and web integration tests. If browser dependencies are not installed, use the runbook's explicit non-E2E command and report that browser E2E was not run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
```

Also run the smallest affected-domain tests while iterating; the full deterministic suite is the closure gate.

## Focused checks by change area

| Area | Minimum focused checks |
|---|---|
| Architecture/runtime composition | `pytest tests/test_architecture_boundaries.py tests/test_application_services.py tests/test_platform_runtime.py tests/test_web_app.py -v` |
| Extraction routing/invocation/PDF parsing | `pytest tests/test_document_routing.py tests/test_extraction_invoke.py tests/test_pdf_ops.py tests/test_pipeline_parse_error.py -v` |
| Extraction run, corrections, or no-op provenance | `pytest tests/test_extraction_runs.py tests/test_extraction_corrections.py tests/test_extracted_field_persistence.py -v` |
| Coverage, canonical limits, GL flat repair | `pytest tests/test_coverage_persistence.py tests/test_policy_limits.py tests/test_policy_limits_gl.py tests/test_extraction_canonical.py -v` |
| Policy review and update diff | `pytest tests/test_policy_update_diff.py tests/test_policy_update_diff_display.py tests/test_policy_persistence_finalize.py -v` |
| COI workflow and delivery | `pytest tests/test_application_services.py tests/test_coi_gmail_actions.py tests/test_bulk_logic.py -v` |
| FastAPI COI | `pytest tests/test_web_coi.py tests/test_web_coi_gmail.py tests/test_coi_holders.py tests/test_coi_coverage_overrides.py tests/test_web_shell.py tests/test_web_dashboard.py -v` |
| FastAPI Process Policies | `pytest tests/test_web_process_policies.py tests/test_extraction_jobs.py tests/test_prompt_routing.py tests/test_memo_coverage_repairs.py -v` |
| Web auth/security | `pytest tests/test_web_auth.py tests/test_web_sessions.py tests/test_web_rate_limit.py -v` |
| Database web workflows | `pytest tests/test_web_database.py tests/test_policy_collection_edits.py tests/test_customer_query.py -v` |
| Durable jobs/artifacts | `pytest tests/test_job_dispatch.py tests/test_job_maintenance.py tests/test_report_jobs.py tests/test_artifact_storage_fs.py tests/test_artifact_storage_s3.py -v` |
| Bitrix | `pytest tests/test_bitrix_sync.py tests/test_web_bitrix.py tests/test_bitrix_premium_import.py tests/test_policy_history_query.py tests/test_web_database.py -v` |
| Backfill scripts | `pytest tests/test_backfill_scripts.py -v` |
| Documentation contracts | `pytest tests/test_documentation_contracts.py -v` |

Use [`CHANGE_IMPACT.md`](CHANGE_IMPACT.md) to select additional tests for specific services and DTOs.

## Extraction accuracy

The live accuracy suite calls Gemini and requires `GEMINI_API_KEY`:

```bash
pytest tests/test_accuracy.py -v
```

When extraction prompts, schemas, assembly, canonicalization, vocabulary, or expected goldens change, record the pass count. Use a forced refresh only while deliberately authoring or re-baselining goldens:

```bash
ACCURACY_FORCE_REFRESH=1 pytest tests/test_accuracy.py -v
```

Do not treat the live suite as a substitute for deterministic tests. See [`EXTRACTION.md`](EXTRACTION.md) for fixture and cache contracts.

Run the no-provider readiness and fixture-inventory report with:

```bash
python scripts/run_extraction_evaluation.py
```

Set `ACCURACY_ALLOW_LIVE=1` plus `GEMINI_API_KEY` for provider-backed field/cohort metrics. Reports write latest JSON/Markdown plus fingerprint-keyed history under ignored `artifacts/`. Use `ACCURACY_OUTPUT_DIR` to redirect output and `ACCURACY_BASELINE_REPORT` to compare against a specifically approved prior report. Optional env: `ACCURACY_TIER` (`sanitized` | `private` | `release`), `ACCURACY_MAX_CASES`, and `EXTRACTION_PRIVATE_ACCURACY_ROOT` for private holdouts. Exit codes: `0` ok, `1` critical errors, `2` release blocked or incomplete. When touching the evaluation script, manifest, or harness, also run `pytest tests/test_extraction_evaluation_script.py tests/test_accuracy_harness.py tests/test_extraction_compare.py -v`.

## Streamlit runtime smoke

Start the production interface with a local password supplied through the environment or an ignored local secrets file. Never commit the value.

```powershell
$env:APP_PASSWORD = "<local-development-password>"
.\.venv\Scripts\python.exe -m streamlit run app.py
```

When relevant, click through upload/review, COI creation, database views, telemetry/audit, and backup export/import. Set `GEMINI_API_KEY` only when exercising live extraction.

## FastAPI and HTMX runtime smoke

Follow [`RUNBOOK_WEB.md`](RUNBOOK_WEB.md) for required environment variables and optional PostgreSQL/Redis services. A local app process can be started with:

```powershell
.\.venv\Scripts\python.exe -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080
```

Exercise the route or workflow changed and verify both full-page and HTMX behavior when the route supports both response modes. Mutations must be checked for authorization, CSRF, validation errors, conflicts/idempotency, and actor/resource ownership.

## Browser E2E

Install the dev extras (`requirements-dev.txt` provides `pytest-playwright` for the browser harness and `axe-playwright-python` for the automated accessibility checks) and a supported browser once, then run the suite. On Windows the documented default uses system Edge:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m playwright install msedge
.\.venv\Scripts\python.exe -m pytest tests/e2e -m e2e -v --browser chromium --browser-channel msedge
```

Chromium can be installed instead where Edge is unavailable:

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
```

The E2E suite starts its own ephemeral Uvicorn server; do not point it at a manually started server. See [`RUNBOOK_WEB.md`](RUNBOOK_WEB.md) for current environment and troubleshooting details.

For a sanitized visual-parity review, capture both Streamlit and web surfaces with the deterministic E2E fixture:

```powershell
.\.venv\Scripts\python.exe scripts\capture_frontend_parity.py
```

Requires the same Playwright + msedge install as Browser E2E above. The capture script is msedge-only (no chromium fallback), auto-starts both Uvicorn and Streamlit on temporary ports, and must not be pointed at manually started servers. It uses a temporary database and temporary test-only secrets and writes ignored screenshots to `output/playwright/streamlit-parity/`. It never reads the repository's local secrets file or customer data.

When Create COI holder search, selected-policy layout, or keyboard combobox behavior changes, include `tests/e2e/test_coi_create.py` (bounded holder pick, 768×759 / 200% zoom clipping on `.coi-selected-policy`, ArrowDown/Enter selection). Pair with `pytest tests/test_web_coi.py tests/test_coi_holders.py -v` for the HTMX `GET /coi/create/holder-search` and 25-holder server guard. When Process Policies upload/queue/review presentation changes, include `tests/e2e/test_process_policies.py` with `tests/test_web_process_policies.py`.

## PostgreSQL, workers, and deployment checks

Schema, cutover, worker, object-storage, and recovery changes require the focused checks in [`POSTGRES.md`](POSTGRES.md) and [`RUNBOOK_WEB.md`](RUNBOOK_WEB.md). Typical local service commands include:

```bash
docker compose -f deploy/docker-compose.yml up -d postgres
```

```powershell
.\.venv\Scripts\python.exe -m celery -A worker.celery_app worker --loglevel=INFO
.\.venv\Scripts\python.exe -m celery -A worker.celery_app beat --loglevel=INFO
```

Do not claim these checks ran when optional services or credentials were unavailable; state exactly what was skipped.

## Documentation-only changes

Documentation-only work does not require an application launch unless it changes runtime commands or configuration. It still requires link validation, focused documentation tests, and the deterministic suite before merge or closure.
