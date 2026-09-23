# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

@AGENTS.md

AGENTS.md (imported above) is the single source of truth for setup, run commands, Ruff policy, and the extraction, canonical-policy, database, and security rules. Update it there, not here. This file only adds orientation notes.

## Quick commands (Windows, from repo root)

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py   # closure suite
.\.venv\Scripts\python.exe -m pytest tests/test_web_database_alt.py -v           # one file
.\.venv\Scripts\python.exe -m pytest tests/test_x.py::test_name -v               # one test
.\.venv\Scripts\python.exe -m pytest -m "not e2e and not e2e_slow"                # skip browser tests
.\.venv\Scripts\python.exe -m ruff check --fix <files>; .\.venv\Scripts\python.exe -m ruff format <files>
```

Pytest markers are defined in `pytest.ini`. `e2e`/`e2e_slow` need Playwright and a live server; the `*_accuracy` markers and `tests/test_accuracy.py` call Gemini and need explicit authorization.

## Code map

- `web/`: FastAPI app factory (`web.app:create_app`). `routes/` handle HTTP and return full pages or HTMX fragments. `presenters/` build the view models for templates. `templates/pages` and `templates/fragments` hold the Jinja templates. `security/` and `middleware/` handle auth, CSRF, and CSP. `static/` holds vendored HTMX 4, external JS, and CSS.
- `core/`: domain and application logic (DB/ORM, `canonical_policy/`, coverage ontology and normalization, COI payloads and drafts, customer resolution, audit).
- `modules/`: product/workflow modules (`extraction/`, `coi/`, `cancellation/`, `no_loss/`, PDF form filling). Product-specific extraction logic belongs here, not in the core pipeline.
- `integrations/`: external systems (Bitrix, agent).
- `worker/`: Celery app and tasks for extraction and report jobs. The same jobs run in-process when the `*_JOBS_INLINE` dev flags are set.
- `alembic/`: migrations (never edit existing ones). `scripts/`: evaluation and ops tooling. `docs/`: runbooks and `docs/execplans` (active migration plans).
- Runtime/scratch dirs (`artifacts`, `backups`, `data`, `logs`, `output`, `work`) and the local `*.db` files are not source.

## Git

Branch off `main` with `feat/` / `fix/` names and open PRs into `main`. Never work on `legacy/streamlit`.
