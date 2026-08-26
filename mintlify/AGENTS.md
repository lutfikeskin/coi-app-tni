# Documentation project instructions

## About this project

- Mintlify docs for **Insurance Doc Intelligence** / TNI COI (`coi-app-tni`).
- **Production today:** Streamlit on `main` (SQLite, Streamlit Cloud).
- **Target product (document this):** FastAPI + Jinja + HTMX on `feat/htmx-jinja-migration` (same tip as `pipeline-migration`). In progress, not production. Do not describe it as live CCM.
- **Menus / UX:** Use the Streamlit **Documents** group (COI, No Loss Statement, Cancellation) as the target information architecture, even if the HTMX shell currently lists a flat **Create COI** item.
- **Compare Policies is cancelled.** Use [Policy history](/features/policy-history) instead. There is no standalone Compare page.
- HTML routes on the migration branch are canonical (full page and HTMX fragment share the same route). There is no public JSON REST API.
- Backend source of truth: `feat/htmx-jinja-migration` / `pipeline-migration` (`docs/ARCHITECTURE.md`, `AppRuntime`, `web/routes/`).

## Terminology

- Product name: **Insurance Doc Intelligence** (HTMX shell also says **TNI Ops Platform**)
- Certificate of Insurance: **COI** (ACORD 25)
- Extraction model: **Gemini 3.1 Flash-Lite**
- Customer anchor: **personal name**
- Coverage limits: integer `coverages[]` rows are authoritative when non-empty
- Reefer Breakdown is `CARGO_REEFER` — never merge into Motor Truck Cargo display limits
- Documents group: **COI**, **No Loss Statement**, **Cancellation**

## Style preferences

- Active voice, second person
- Sentence case headings
- Bold UI labels; backticks for paths, routes, and symbols
- Call out production vs migration when a behavior differs

## Content boundaries

- Do not revive Compare Policies as a feature.
- Do not document retired HTMX branches (`feat/htmx-parity`, `codex/htmx-ui-polish`, `coi-app-tni-htmx`).
- Do not document a React SPA as the next UI.
- Prefer `AppRuntime.unit_of_work()` examples from the migration backend over the Streamlit `session_scope()` facade when describing the target stack.
