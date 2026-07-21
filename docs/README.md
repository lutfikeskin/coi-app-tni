# Documentation index

This directory contains the durable architecture, operations, roadmap, and execution-plan documentation for the Insurance Document Platform. Mandatory agent safety and boundary rules remain in [`AGENTS.md`](../AGENTS.md) and [`CLAUDE.md`](../CLAUDE.md); use this index for detail that does not need to be loaded for every task.

## Start here by task

| Task | Read first |
|---|---|
| Local setup, Streamlit Cloud, Gmail/OAuth | [`../README.md`](../README.md) |
| Test selection and runtime verification | [`TESTING.md`](TESTING.md) |
| Likely downstream files and focused tests | [`CHANGE_IMPACT.md`](CHANGE_IMPACT.md) |
| Extraction, caching, canonical limits, evaluation | [`EXTRACTION.md`](EXTRACTION.md) |
| Schema, persistence, audit, coverage, provenance, backfills | [`DATABASE.md`](DATABASE.md) |
| PostgreSQL development and cutover | [`POSTGRES.md`](POSTGRES.md) |
| FastAPI/Jinja/HTMX strategy and production continuity | [`FRONTEND_STRATEGY.md`](FRONTEND_STRATEGY.md) |
| Web request, DTO, job, artifact, and presentation architecture | [`WEB_ARCHITECTURE.md`](WEB_ARCHITECTURE.md) |
| Authentication, authorization, CSRF, secrets, safe errors | [`SECURITY.md`](SECURITY.md) |
| Web deployment, workers, rollback, and recovery | [`RUNBOOK_WEB.md`](RUNBOOK_WEB.md) |
| Current roadmap and sequencing gates | [`TODO.md`](TODO.md) |
| Page and flow behavior contracts | [`page-contracts/README.md`](page-contracts/README.md) |
| Active implementation plans | [`execplans/README.md`](execplans/README.md) |
| ExecPlan authoring rules | [`.agent/PLANS.md`](../.agent/PLANS.md) |

## Architecture map

| Area | Stable entry points | Authority |
|---|---|---|
| Production Streamlit shell | `app.py`, `views/`, `core/platform/streamlit_adapter.py` | [`../README.md`](../README.md) |
| Application services | `core/application/` | [`execplans/completed/backend_domain_platform.md`](execplans/completed/backend_domain_platform.md) |
| Runtime composition | `core/platform/runtime.py`, `core/platform/config.py` | [`execplans/completed/backend_domain_platform.md`](execplans/completed/backend_domain_platform.md) |
| Extraction | `core/extraction_service.py`, `modules/extraction/`, `core/extraction_contract.py` | [`EXTRACTION.md`](EXTRACTION.md) |
| ORM and migrations | `core/database.py`, `core/db_config.py`, `alembic/` | [`DATABASE.md`](DATABASE.md), [`POSTGRES.md`](POSTGRES.md) |
| Coverage and COI data | `core/coverage_*`, `core/coi_payload.py`, `core/policy_limits.py`, `modules/coi/` | [`DATABASE.md`](DATABASE.md), [`EXTRACTION.md`](EXTRACTION.md) |
| FastAPI/Jinja/HTMX | `web/app.py`, `web/routes/`, `web/presenters/`, `web/templates/`, `web/static/` | [`WEB_ARCHITECTURE.md`](WEB_ARCHITECTURE.md) |
| Web auth and sessions | `web/routes/auth.py`, `web/security/`, `web/middleware/security.py`, `core/application/web_*` | [`SECURITY.md`](SECURITY.md) |
| Durable jobs and artifacts | `core/application/*_jobs.py`, `core/application/job_*`, `core/application/artifact_storage*`, `worker/` | [`DATABASE.md`](DATABASE.md), [`RUNBOOK_WEB.md`](RUNBOOK_WEB.md) |
| External integrations | `integrations/`, `core/application/*_sync.py`, `core/platform/*_config.py` | Relevant active plan and [`TODO.md`](TODO.md) |
| Audit, telemetry, backup | `core/audit.py`, `core/telemetry.py`, `core/application/telemetry_queries.py`, `core/backup_bundle.py` | [`DATABASE.md`](DATABASE.md), [`SECURITY.md`](SECURITY.md) |

Use code search and language-server references after choosing an entry point. The architecture map intentionally avoids exhaustive leaf-file inventories because those age faster than subsystem boundaries.

## Plans and historical material

- [`execplans/README.md`](execplans/README.md) is the authoritative list of living plans.
- [`execplans/completed/README.md`](execplans/completed/README.md) indexes completed plans.
- [`HANDOFF_HTMX_JINJA_MIGRATION_2026-07-14.md`](HANDOFF_HTMX_JINJA_MIGRATION_2026-07-14.md) is the current migration handoff. Focused work may land on reviewed child branches (currently `htmx-extraction-improvement`) that merge back into `feat/htmx-jinja-migration`.
- [`HANDOFF_2026-06.md`](HANDOFF_2026-06.md) is historical and superseded; do not merge its retired web implementation.
- Other `HANDOFF_*.md`, dated reports, and completed ExecPlans are historical evidence rather than current policy.

## Documentation ownership

Keep mandatory cross-cutting rules in the root agent guides. Keep domain contracts in the named architecture document, current sequencing in [`TODO.md`](TODO.md), operational commands in [`TESTING.md`](TESTING.md) or [`RUNBOOK_WEB.md`](RUNBOOK_WEB.md), and chronological implementation notes in living ExecPlans or handoffs. When a change reveals a non-obvious cross-module dependency, update [`CHANGE_IMPACT.md`](CHANGE_IMPACT.md) rather than expanding the root guides.
