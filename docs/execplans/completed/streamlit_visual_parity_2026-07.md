# Align the web frontend with the Streamlit visual language

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept current as work proceeds. Maintain it in accordance with `.agent/PLANS.md`.

## Purpose / Big Picture

Operators moving from the production Streamlit application to FastAPI/Jinja/HTMX should recognize the same TNI-blue, white-surface, compact operational interface. The web application keeps its accessible responsive shell, durable URLs, server-owned validation, and HTML-over-the-wire behavior; this work changes presentation rather than insurance rules, routes, persistence, or provider behavior.

## Progress

- [x] (2026-07-20) Compared the Streamlit stylesheet and page compositions with the web token, shell, component, page, and authentication layers.
- [x] (2026-07-20) Confirmed that `htmx-extraction-improvement` descends from `feat/htmx-jinja-migration` and recorded the pre-existing dirty Process Policies files as user-owned baseline work.
- [x] (2026-07-20) Consolidated duplicated color variables into `tokens.css` and established the Streamlit-inspired shared palette, spacing, radius, shadow, typography, rail, headings, tabs, tables, controls, alerts, and disclosure treatments.
- [x] (2026-07-20) Aligned authentication and every authenticated workflow through the shared tokens, shell, components, page layer, and reusable autoescaped heading/status/disclosure macros without changing route or fragment contracts.
- [x] (2026-07-20) Added token-source and 1440px/375px shell regressions; retained and passed the existing compact, zoom, keyboard, HTMX, and axe coverage.
- [x] (2026-07-20) Captured sanitized local parity evidence for both frontends and completed focused, deterministic, browser, and runtime verification.
- [x] (2026-07-20) Reworked Create COI into the Streamlit composition order with a policy-first mode header, compact white editor sections, sticky desktop preview, responsive stacking, and state-specific capture waits.

## Surprises & Discoveries

- `web/static/css/shell.css` redeclared variables already owned by `tokens.css`, so browser results depended on stylesheet order rather than the documented semantic-token contract.
- Existing Process Policies upload/queue/status/job-page restructuring (later committed via `process_policies_ux_overhaul.md` on 2026-07-20) must be integrated, not reverted or reformatted away.
- The web frontend already has canonical full-page/HTMX routes, loading indicators, polling, focus restoration, live announcements, responsive layouts, and locally vendored browser dependencies. Visual parity does not require a JavaScript or backend rewrite.
- Migration-era selectors in `shell.css` outranked some low-specificity shared `:where(...)` rules. The final page layer therefore uses narrow explicit selectors for tabs, tables, section headings, and the Dashboard hero.
- The local repository secrets file can override `APP_PASSWORD`. The parity capture runs Streamlit from a temporary working directory with a temporary test-only secrets file so evidence is deterministic and never reads developer credentials.
- The first Streamlit Create COI reference captured stale Database content because the option-menu click returned before the Streamlit rerun settled. Create COI capture now waits for its exact heading and for the Database heading to disappear.

## Decision Log

- Decision: target Streamlit-inspired familiarity rather than pixel replication. Reason: native HTML must retain responsive and accessible behavior that Streamlit cannot express directly.
- Decision: keep the existing semantic token names and update their values. Reason: all pages inherit the new direction without route, presenter, or template API churn.
- Decision: use exact sRGB TNI blue `#005aa9` and remove the OKLCH override. Reason: the brand color must not vary by browser color-function support.
- Decision: preserve then-current Process Policies changes as the baseline. Reason: they were user-owned work already improving the active workflow (committed 2026-07-20 via `process_policies_ux_overhaul.md`).
- Decision: use native `details`, forms, tables, and links as the no-JavaScript baseline; HTMX only enhances targeted regions. Reason: this preserves the repository's progressive-enhancement boundary.
- Decision: preserve every Create COI form name, endpoint, fragment target, and validation boundary while changing visual order with section classes. Reason: the parity pass must not create a second client-side composition model.

## Page Comparison Matrix

| Surface | Streamlit cue to preserve | Web treatment |
|---|---|---|
| Authentication | Simple sign-in, explicit setup/error feedback | Centered white panel, blue primary action, neutral background |
| Shell | White sidebar, centered identity, blue selected destination | White responsive rail, blue active edge, compact utility cards |
| Dashboard | Metrics, expiration alerts, analytics, recent activity, quick lookup | Compact white cards and clearly separated operational sections |
| Process Policies | Upload/manual choice, extraction decisions, side-by-side review | Existing durable queue and polling plus familiar upload and sticky review composition |
| Database | Search/filter controls, tabs, records, detail and edit disclosures | Underlined tabs, compact filters, neutral tables, server-rendered editors |
| Create COI | Selected policy, grouped fields, coverage/vehicle choices, preview | White grouped panels with two-column desktop and stacked narrow layout |
| Bitrix | Status, preview criteria/results, guarded actions | Shared admin heading, forms, tables, notices, and confirmation hierarchy |
| Telemetry | Filters, metrics, status tables | Shared heading, compact controls, white metric/table surfaces |
| Audit Log | Dense filters and attributable event table | Shared heading, compact filter grid, readable neutral table |
| Settings | Usage, credentials, user access, backup/restore status | Shared sections, alerts, disclosures, and guarded action styling |

## Context and Orientation

The authoritative Streamlit references are `app.py`, `views/`, and `assets/style.css`. The web presentation lives in `web/templates/` and `web/static/`; `web/static/css/tokens.css` is the single token source loaded before `shell.css`, `components.css`, and `pages.css`. Full-page and HTMX requests must continue using the same canonical route and backend service. Templates and presenters must not gain insurance, authorization, transaction, provider, artifact-path, or secret authority.

## Plan of Work

First, normalize the shared token and shell layers so all current templates receive the palette, typography, density, and focus behavior. Second, standardize common headings, cards, controls, tabs, tables, alerts, statuses, disclosures, empty states, and HTMX indicators. Third, inspect each surface in the matrix and add only page-composition CSS or small semantic template changes needed for parity. Fourth, extend HTTP and Playwright assertions around stable landmarks, HTMX targets, focus/live feedback, responsive reflow, zoom, and accessibility. Finally, run both applications with fixture data, capture sanitized comparison screenshots outside tracked customer/runtime paths, and record outcomes here.

## Concrete Steps

Run from the repository root on `htmx-extraction-improvement`:

    .\.venv\Scripts\python.exe -m pytest tests/test_web_shell.py tests/test_web_auth.py tests/test_web_dashboard.py tests/test_web_database.py tests/test_web_process_policies.py tests/test_web_coi.py tests/test_web_bitrix.py tests/test_web_telemetry.py tests/test_web_audit.py -v
    .\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
    .\.venv\Scripts\python.exe -m pytest tests/e2e -m e2e -v --browser chromium --browser-channel msedge

For local comparison, start Streamlit with `python -m streamlit run app.py` and the web app with `python -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080`. Use fixture-only data and operator/admin roles.

## Validation and Acceptance

At 1440px, 768px, 375px, and 200% zoom, all surfaces in the matrix must share the white/gray/TNI-blue visual language, retain visible labels and focus, avoid viewport-level horizontal scrolling, and preserve required actions. Navigation remains role-aware. HTMX requests retain indicators, disabled-action protection, server-rendered errors, stable targets, URL history where already implemented, focus restoration, and live announcements. Every form remains usable through native submission with HTMX unavailable. No route, DTO, database schema, authorization rule, or business outcome changes.

## Idempotence and Recovery

CSS and template changes are repeatable. Before editing an already-dirty file, inspect its working-tree diff and make a narrow additive patch. Do not reset or replace user-owned changes. If a visual rule causes a regression, revert only that new selector or token value; do not revert the Process Policies baseline. Screenshot evidence must use sanitized fixtures and remain outside tracked runtime/customer artifact paths unless explicitly curated.

## Artifacts and Notes

No customer screenshots, local databases, credentials, generated PDFs, extraction caches, or logs may be committed. Record test totals and any unavailable browser/runtime dependencies in `Outcomes & Retrospective`.

## Outcomes & Retrospective

The complete web presentation now uses one exact TNI-blue, white/gray, compact Streamlit-inspired system. The Dashboard has the recognizable blue hero and white metric rhythm; navigation uses a white rail and blue selected destination; operational tables, forms, alerts, disclosures, upload/review panels, COI composition, and administration screens share the same lighter hierarchy. Existing HTMX routes, server-owned validation, polling, focus/live behavior, authorization, and responsive layouts were preserved.

Verification completed on 2026-07-20:

- Focused web suites: 126 passed.
- Deterministic suite excluding accuracy and browser E2E: 901 passed, 8 skipped.
- Complete Edge/Playwright E2E suite: 30 passed, including axe scans and viewport/zoom regressions.
- `scripts/capture_frontend_parity.py`: succeeded and wrote ignored Streamlit/web reference screenshots under `output/playwright/streamlit-parity/` using one temporary synthetic database.
- Both Streamlit and Uvicorn started successfully during the parity capture. No live extraction accuracy run was required because extraction behavior did not change.

Revision note (2026-07-20): Created the focused visual-parity plan and recorded the initial comparison, constraints, decisions, and shared-foundation progress.

Revision note (2026-07-20): Completed the visual implementation, documented cascade and local-secret discoveries, recorded browser evidence, and closed verification with final test totals.

Revision note (2026-07-20): Added the focused Create COI near-parity pass and corrected stale Streamlit navigation capture. Final focused verification results are recorded after execution below.

Create COI continuation verification on 2026-07-20:

- Focused Create COI, holder, and architecture suites: 43 passed.
- Create COI Edge/Playwright suite: 8 passed, including visual section order and 375px overflow coverage.
- Deterministic suite excluding accuracy and browser E2E: 901 passed, 8 skipped.
- Corrected dual-frontend parity capture: succeeded with selected-policy desktop evidence plus Create COI 768px, 375px, and 200%-zoom references.
