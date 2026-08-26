# Documentation project instructions

## About this project

- This is the Mintlify documentation site for **Insurance Doc Intelligence**, the internal Truckers National Insurance (TNI) Streamlit app in [`coi-app-tni`](https://github.com/lutfikeskin/coi-app-tni).
- Pages are MDX files with YAML frontmatter.
- Configuration lives in `docs.json`.
- Document the **current Streamlit production app** on `main`. Do not describe retired HTMX/Flask UI, standalone Renewals or Compare sidebar pages, or a public HTTP REST API.
- Source of truth for product behavior: the `coi-app-tni` repo (`README.md`, `AGENTS.md`, `docs/EXTRACTION.md`, `docs/DATABASE.md`).

## Terminology

- Product name in the UI: **Insurance Doc Intelligence**
- Internal repo name: `coi-app-tni`
- Certificate of Insurance: **COI** (ACORD 25)
- Extraction model: **Gemini 3.1 Flash-Lite** (`gemini-3.1-flash-lite`)
- Customer anchor: **personal name**, not business name
- Coverage limits: when `coverages[]` is non-empty, integer coverage rows are authoritative; flat `policy.*` limit strings are derived
- Reefer Breakdown is `CARGO_REEFER` — never merge it into Motor Truck Cargo display limits

## Style preferences

- Use active voice and second person ("you")
- Keep sentences concise — one idea per sentence
- Use sentence case for headings
- Bold for UI elements: Click **Settings**
- Code formatting for file names, commands, paths, and code references
- No marketing language, filler, or emoji in new copy except UI labels that actually appear in the app

## Content boundaries

- Document Streamlit screens that exist in the sidebar: Dashboard, Process Policies, Database, Create Documents (COI, No Loss Statement, Cancellation), and admin pages (Bitrix Premiums, Telemetry, Audit Log).
- Do not document a standalone Renewals page or Compare Policies page — those are not in the current sidebar. Expiration alerts live on the Dashboard; field diffs live on Process Policies review.
- Do not document a REST API. The API tab describes the in-process Python service layer (`AppRuntime` factories in `core/application/`).
- `core.services.PolicyService` is a compatibility facade. Prefer `AppRuntime` factories in examples.
