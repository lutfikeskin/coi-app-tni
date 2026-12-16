# Make the in-app assistant an optional, removable module

This ExecPlan is a living document; keep `Progress`, `Surprises & Discoveries`, `Decision Log` and `Outcomes & Retrospective` current. It follows `docs/execplans/PLANS.md` (local).


## Purpose / Big Picture

The owner wants every part of TNI Ops modular, and the assistant above all: turning it off must break nothing (already true: `AGENT_ENABLED=false`), and deleting its files must leave the rest of the application working, so it can be removed or replaced later. Today deleting the assistant's files stops the application from starting: `core/database.py`, `core/platform/runtime.py` and `web/app.py` import it, and the shell, the retention task and the production checks call it. After this change, the rest of the application reaches the assistant only through `core/platform/plugins.py`, by module name, and a test boots the application with every assistant module hidden.


## Progress

- [x] (2026-10-25) Touchpoints mapped by deleting the assistant in a scratch copy: `core/database.py` (model registration), `core/platform/runtime.py` (settings imports and ten methods), `web/app.py` (three routers), `web/routes/shell.py` (panel, Assistant nav item, Bitrix chat link), `core/platform/production.py` (two validators), `worker/tasks.py` (two retention purges).
- [x] (2026-10-25) Loader `core/platform/plugins.py`; `core/application/agent/host.py` (`runtime.agent`) and `plugin.py` (startup checks, retention); 17 files renamed from `runtime.agent_*` to `runtime.agent.*` (commit aa53927).
- [x] (2026-10-25) Core touchpoints through the loader or `runtime.agent`: database models, web routers, shell, production checks, worker retention.
- [x] (2026-10-25) Daily summary package `core/application/agent/daily_summary/` (feature, report, settings); LEAD_FUNNEL_* left the core config; the registry and `/summary` treat it as optional.
- [x] (2026-10-25) `tests/test_optional_agent.py` (fresh interpreter, assistant modules blocked).
- [x] (2026-10-25) Assistant tests moved out of core test files and named `test_agent_*` (d687c8c, a68a80f, 9ccb17c); removal list in `docs/IN_APP_AGENT.md`; one line in `AGENTS.md`.


## Surprises & Discoveries

- Observation: blocking imports was not enough; deleting the files for real found tests coupled to the assistant: an assistant retention test in `test_job_maintenance.py`, a tool-time test in `test_business_time.py`, three startup-setting tests in `test_production_config.py`, and `test_web_agent.py` outside the naming rule.
  Evidence: real deletion in a scratch worktree first gave 4 failures and 1 collection error; after moving them, 2,099 passed, 0 failed.


## Decision Log

- Decision: one runtime attribute, `runtime.agent`, holds every assistant method (`settings`, `current_settings()`, `registry()`, `actions()`, `service()`, `model_runtime()`, `crm_client()`, `bot_settings`, `runtime_factory`); it is `None` when the assistant is absent.
  Rationale: the alternative, keeping the methods on `AppRuntime`, is what makes the core import the assistant. An explicit attribute makes "is the assistant here?" one check, and the assistant's own code reads `runtime.agent.*`.
  Date/Author: 2026-10-25, Claude.
- Decision: the loader treats a missing module as absent only when the missing name is one of the assistant's own modules; a missing third-party package inside a present module is still an error.
  Rationale: a half-deleted assistant then still starts, while a broken install is not hidden.
  Date/Author: 2026-10-25, Claude.
- Decision: leave the assistant's capability names, the `chat` role, the provider API key settings, the audit labels and the Alembic migrations in the core.
  Rationale: they are names and strings that import nothing; removing them is optional cleanup. The tables stay in the database until a migration drops them, which is the normal way to remove tables.
  Date/Author: 2026-10-25, Claude.


## Outcomes & Retrospective

2026-10-25: done. With the assistant's files deleted, the remaining 2,099 tests pass; with it, 2,694 pass. Lesson: prove removability by deleting, not only by blocking imports, because tests couple too.


## Context and Orientation

The assistant is `core/application/agent/` (tools, service, registry, skills), `integrations/agent/` (model runtime), `core/agent_models.py` (tables), the Bitrix bot `core/application/bitrix_bot/`, `core/bitrix_bot_models.py`, `worker/bitrix_bot.py` (the `bitrix-bot` service), web routes `web/routes/agent.py`, `web/routes/assistant_admin.py`, `web/routes/bitrix_chat.py`, templates `web/templates/fragments/agent_panel.html`, `web/templates/pages/assistant_admin.html`, `web/templates/pages/bitrix_chat.html`, static `web/static/js/agent.js`, `web/static/css/agent.css`, scripts `scripts/run_bitrix_bot.py`, `scripts/register_bitrix_bot.py`, `scripts/run_agent_evaluation.py`, and the daily summary (`integrations/bigquery/` is used only by it).


## Validation and Acceptance

`tests/test_optional_agent.py` passes: with every assistant module hidden, `create_app()` starts, `/dashboard` renders for an admin without the panel or the Assistant link, `/agent/sessions` is 404, the database has no assistant tables, and the worker's cleanup task runs. The full suite passes unchanged in behavior.
