# Documentation project instructions

## About this project

- Mintlify docs for **Insurance Doc Intelligence** / TNI COI (`coi-app-tni`).
- Write for **managers and coordinators** first. The product is the workspace they use every day.
- The app **is** the FastAPI + HTML workspace (Documents menu, policy history, Process Policies). Do not mention Streamlit, HTMX, or a migration dual-track on operator pages.
- Keep extraction, coverage, and `AppRuntime` details on Extraction and API pages.
- **Compare Policies is cancelled.** Use [Policy history](/features/policy-history). There is no standalone Compare page.
- There is no public JSON REST API. Pages are HTML routes.

## Terminology

- Product name: **Insurance Doc Intelligence**
- Certificate of Insurance: **COI** (ACORD 25)
- Extraction model: **Gemini 3.1 Flash-Lite**
- Customer anchor: **personal name**
- Coverage limits: integer `coverages[]` rows are authoritative when non-empty
- Reefer Breakdown is `CARGO_REEFER` — never merge into Motor Truck Cargo display limits
- Documents group: **COI**, **No Loss Statement**, **Cancellation**

## Style preferences

- Active voice, second person
- Sentence case headings
- High-level language on Get Started, Workspace, Documents, and Guides
- Bold UI labels
- Technical symbols and routes belong on Extraction and API pages
- Do not say “HTMX”, “Streamlit”, “migration branch”, or “target vs production”

## Content boundaries

- Do not revive Compare Policies as a feature.
- Do not document a React SPA as the next UI.
- API examples use `AppRuntime.unit_of_work()`.
