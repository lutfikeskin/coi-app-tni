# Frontend strategy — React + TypeScript + Vite

**Status (2026-07-12):** HTMX/Flask UI migration is **retired**. New product UI work happens in a separate **React + TypeScript + Vite** frontend. This repository (`coi-app-tni`) remains the **production Streamlit app** for CCM teams on `main`.

---

## Two-repo model

| Layer | Repo / path | Role |
|-------|-------------|------|
| **Production (CCMs)** | This repo, branch `main` | Streamlit + SQLite on Streamlit Cloud — daily operations, no disruption |
| **Next UI** | Separate React + TS + Vite project (TBD repo name) | New workflows, modern UX, consumes backend APIs |
| **Shared backend** | This repo, `core/application/*` + `AppRuntime` | Business logic, persistence, extraction, COI, integrations — shared by Streamlit now and API later |

**One-line strategy:** *CCMs stay on Streamlit Cloud; build React + API in parallel; cut over workflows when parity and hosting are ready.*

---

## What stays in this repo

- Streamlit views (`views/*`, `app.py`) — production UI until each workflow is replaced
- Domain services (`core/application/*`) — the stable boundary for any future API
- Extraction pipeline, database models, Alembic, integrations (Bitrix, etc.)
- Postgres prep (`core/db_config.py`, `docs/POSTGRES.md`) — independent of UI choice

## What does **not** continue here

- Flask + Jinja + HTMX (`webapp/`) — abandoned; local branches may still exist but are not maintained
- HTMX parity checklists, partial-page Jinja fragments, or `scripts/run_webapp.py`
- Planning that assumes server-rendered HTMX as the next UI

---

## Backend API direction (for the React app)

The React frontend should call **HTTP APIs backed by existing application services**, not duplicate business logic.

Recommended shape (implement incrementally):

1. **API layer** — FastAPI or Flask-RESTX (or similar) in this repo or a thin `api/` package, wired through `AppRuntime` factories
2. **Auth** — session/JWT aligned with current Google OAuth or password dev flow; Gmail OAuth remains server-side
3. **First vertical slices** (read-only first):
   - Policy search / portfolio list
   - Policy detail + coverages
   - Audit / telemetry (admin)
4. **Then write flows:** review queue, COI generation, settings/backup (admin)

Each slice should:

- Call the same `core/application/*` services Streamlit uses today
- Include pytest coverage for API handlers + existing service tests
- Leave Streamlit paths unchanged until that workflow is explicitly cut over

---

## Postgres and hosting

- **Streamlit Cloud:** SQLite until an explicit production cutover decision
- **React app hosting:** separate deploy (Vite static + API server, or SSR if added later)
- **Postgres:** dev/staging for API/React work; do not block CCM Streamlit on Postgres migration

See [`docs/POSTGRES.md`](POSTGRES.md) and [`docs/TODO.md`](TODO.md) §5–7.

---

## Local development (this repo — Streamlit production path)

Unchanged for CCM parity work:

```powershell
cd C:\Users\Lutfy\Projects\coi-app-tni
$env:APP_PASSWORD = "123"
.\.venv\Scripts\python.exe -m streamlit run app.py
```

React app: follow the separate frontend repo README when it exists.

---

## Deprecated HTMX branches (do not merge)

These branches contain experimental HTMX work and are **not** part of the roadmap:

- `feat/htmx-parity`
- `codex/htmx-ui-polish`
- `coi-app-tni-htmx`
- `feat/pre-api-platform-roadmap` (partial scaffold; Postgres/deploy pieces may still be useful — HTMX `webapp/` is not)

Safe to delete locally when no longer needed: `git branch -D feat/htmx-parity codex/htmx-ui-polish coi-app-tni-htmx`

Historical June 2026 HTMX planning is archived in [`docs/HANDOFF_2026-06.md`](HANDOFF_2026-06.md) (marked superseded).

---

## Agent guardrails

- Do **not** add or revive `webapp/`, HTMX templates, or Flask page routes for product UI
- Do **not** put business logic in React or Streamlit views — keep it in `core/application/*`
- Prefer small API endpoints + existing services over rewriting workflows in the frontend repo
- Keep Streamlit production-stable on every merge to `main`
