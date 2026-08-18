# Restyle the policy detail workbench to the mockup layout

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

Maintain this document in accordance with `.agent/PLANS.md` at the repository root.

## Purpose / Big Picture

An operator opening a saved policy should see a single document-style workbench: identity and term facts in a quiet header, policy details and coverages as underline rows in the main column, and vehicles, drivers, and additional interests in a slim right rail. After this change they can still open the same policy URL, follow the same edit, history, create-COI, and delete links, and save the same HTMX editors. The only intended difference is layout and density. Colors stay the existing TNI tokens. The application rail (sidebar) is not restyled.

See it working by starting the FastAPI app, opening `/database/policies/{id}` for a policy that has coverages and at least one vehicle, and confirming the page matches the structure of `assets/code.html` while still using the live brand colors from `web/static/css/tokens.css`.

## Progress

- [x] (2026-08-18 23:50Z) Read `assets/code.html`, current policy templates, routes, and tests; author this plan.
- [x] (2026-08-19 00:20Z) Restyle read-mode policy workbench markup and CSS to the mockup structure without changing routes or editor contracts.
- [x] (2026-08-19 00:25Z) Keep HTMX editor fragments swapping on the same section ids and verify focused web tests.
- [x] (2026-08-19 00:25Z) Record validation evidence and close or update this plan.

## Surprises & Discoveries

- Observation: Global `web/static/css/shell.css` still owns a card-like `.detail-grid` with `min-height: 96px` and `.record-section { margin-top: 42px }`. Earlier compact rules in `web/static/css/pages.css` did not fully beat those defaults, which is why the live page still feels boxed.
  Evidence: `web/static/css/shell.css` around the `.detail-grid` and `.record-section` rules; `web/static/css/pages.css` policy-workspace block.
- Observation: The mockup is a static Tailwind file with a navy rail and Google font/icon CDNs. This repository must not adopt those dependencies or restyle the shared shell.
  Evidence: `assets/code.html` loads `cdn.tailwindcss.com` and Material Symbols; `web/templates/shell/base.html` already provides the live rail.
- Observation: `test_policies_list_shows_seeded_policy` can fail on an inline-script CSP console error from the shell nav bootstrap. That is not part of the policy workbench markup.
  Evidence: Playwright reported `Executing inline script violates ... default-src 'self'` while opening `/database/policies`, not `/database/policies/{id}`.

## Decision Log

- Decision: Presentation-only change. Do not add, remove, or rename HTTP routes. Do not change presenters, application services, authorization, CSRF, or persisted data.
  Rationale: AGENTS.md requires templates and page CSS to format DTOs only. The user asked to keep all routes, links, and functionality.
  Date/Author: 2026-08-18 / plan author
- Decision: Keep existing TNI colors from `web/static/css/tokens.css`. Do not apply the mockup navy rail, mockup primary `#0f172a`, or new typefaces.
  Rationale: The user asked for the exact look except colors.
  Date/Author: 2026-08-18 / plan author
- Decision: Do not copy `assets/code.html` into the served app, do not add Tailwind, and do not load Material Symbols or Google Fonts.
  Rationale: First-party CSS already exists. Vendor HTMX and PDF.js locally; do not add a second CSS authority.
  Date/Author: 2026-08-18 / plan author
- Decision: Do not mask driver license numbers or invent missing fields. Render the same values the current fragments already render.
  Rationale: Extract only what the source contains. The mockup's `****7374` is sample chrome, not a product rule.
  Date/Author: 2026-08-18 / plan author
- Decision: Scope visual change to the policy detail workbench (`web/templates/pages/policy_detail.html` and its fragments). Leave Database list tabs, customer pages, and the global rail alone.
  Rationale: The annotated page and mockup are the policy record, not the whole application.
  Date/Author: 2026-08-18 / plan author

## Outcomes & Retrospective

The policy record now uses the mockup workbench: flush identity header, four-stat strip, two-column underline details, stacked coverage rows, and a slim vehicles/drivers/interests rail. Routes, HTMX targets, CSRF, version fields, and editor field names are unchanged. Colors stay on TNI tokens. `pytest tests/test_web_database.py` passed, including detail and all collection editor tests. `test_policy_detail_opens_seeded_policy` passed. One unrelated E2E list-page CSP console assertion failed (`test_policies_list_shows_seeded_policy`); it is the existing inline nav script under CSP and was not introduced by this restyle.

## Context and Orientation

The live policy page is the FastAPI/Jinja record at `GET /database/policies/{policy_id}`. `web/routes/database.py` renders `web/templates/pages/policy_detail.html`. That page includes read or edit fragments depending on query flags and HTMX targets.

Read fragments live under `web/templates/fragments/`:

- `policy_details_read.html` is the scalar summary. Its root is `<section id="policy-details">`. The edit control is an anchor to `/database/policies/{id}/edit` with `hx-target="#policy-details"`.
- `policy_coverages_read.html` is `<section id="policy-coverages">`. Edit goes to `/database/policies/{id}/coverages/edit` and swaps `#policy-coverages`.
- `policy_vehicles_read.html`, `policy_drivers_read.html`, and `policy_interests_read.html` use the same pattern for `/vehicles/edit`, `/drivers/edit`, and `/interests/edit`.
- Matching `*_editor.html` fragments replace those sections on GET and POST. They must keep the same root ids, CSRF field, version field, POST actions, cancel `hx-select`, and field names.

History is `GET /database/policies/{id}/history`. Create COI is `/coi/create?policy_id={id}`. Delete remains the existing guarded fragments at the bottom of `policy_detail.html`.

The visual reference is `assets/code.html`. Treat it as a layout sketch only. Translate its structure into first-party classes in `web/static/css/pages.css`, scoped under `.policy-workspace` so shell defaults cannot re-expand the cells.

Terms used here: HTMX means the already-vendored library that swaps HTML fragments without a full page load. A workbench means the two-column policy body under the identity header. A DTO is the already-presented view object; templates must not compute insurance rules.

## Plan of Work

Keep `web/templates/pages/policy_detail.html` as the page shell. Preserve the breadcrumb back link, hero identity block, View history and Create COI anchors, the two-column `policy-grid`, and the delete plus footer blocks. Do not move collection editors to new URLs.

Rewrite the read-mode inner markup so it can look like the mockup without becoming a second component system. In `policy_details_read.html`, keep `#policy-details`, the notice, and the edit anchor. Change the field grid from padded mini-cards into two columns of underline rows: label on the left, value on the right. Keep the same eight fields in the same order. Do not add hero fields that are already shown in the header unless they already exist in this fragment.

In `policy_coverages_read.html`, keep `#policy-coverages`, the count, and the Edit coverages link. Replace `.coverage-grid article` cards with a stacked list. Each coverage row shows the name and code on the left and only the limit fields that the fragment already emits on the right. Empty coverages still use the existing empty sentence.

In the three side read fragments, keep section ids and edit hrefs. Restyle headings as compact uppercase labels with the existing numeric count. The edit control may look like a pencil, but the visible or screen-reader text must remain the current phrases (`Edit vehicles`, `Edit drivers`, `Edit interests`) so tests and operators still find them. List items stay the current name plus secondary line. Do not change license formatting.

Leave editor fragments functionally intact. They may pick up the same heading and spacing classes so an in-place edit does not jump back to the old 1.6rem card look, but field names, version, CSRF, and save/cancel targets must not change.

In `web/static/css/pages.css`, replace the current policy-workspace compact experiments with one scoped block that implements the mockup geometry using existing tokens: `--ink-strong`, `--ink-secondary`, `--ink-muted`, `--border`, `--border-soft`, `--surface`, `--brand`, `--brand-dark`. Required visual rules: no `min-height: 96px` on detail cells; no `margin-top: 42px` on workbench sections; hairline row dividers instead of raised cards; coverages as rows, not tiles; a right rail that is a quiet column rather than three separate floating cards. Header stats should read as label-over-value text, not four inset tiles, matching the mockup stats strip. Do not restyle `.rail`, `.shell`, or Database list pages.

Do not add Tailwind, new icon fonts, or a new JavaScript file. If a pencil glyph is needed, keep the existing CSS `::before` content or the `ui.icon` helper already used by the shell.

Add or extend a focused assertion in `tests/test_web_database.py` only if markup class names change enough that existing string checks would miss a broken edit link. Existing checks that must still pass include `test_policy_detail_is_detached_and_exposes_controlled_edit` (policy number, coverage name, `$1,000,000`, vehicle line, driver name, `/edit` href) and the HTMX editor tests that look for `#policy-details`, `name="version"`, and `_csrf`.

## Concrete Steps

Work from the repository root `C:/Users/Lutfy/Projects/coi-app-tni` on branch `feat/htmx-jinja-migration`. Do not push this presentation work to `main`.

Open `assets/code.html` in a browser only as a layout reference. Do not serve that file from FastAPI.

Edit the read fragments listed above so the DOM ids and anchors stay stable. Then replace the `.policy-workspace` rules in `web/static/css/pages.css` so they win over `web/static/css/shell.css` by using the `.policy-workspace` prefix on every colliding selector (`.detail-grid`, `.record-section`, `.section-heading h2`, `.coverage-grid`, `.record-list`, `.read-only-note`).

Run the focused suite:

    .\.venv\Scripts\python.exe -m pytest tests/test_web_database.py tests/e2e/test_database.py -v --tb=short

Expect the existing policy detail, editor, collection, delete, and history tests to pass. If browser E2E cannot run, say so and still run `tests/test_web_database.py`.

Hard-refresh `http://127.0.0.1:8080/database/policies/{id}` and compare to the mockup: two-column details, stacked coverages, uppercase side headings, working Edit details (HTMX form), View history, and Create COI.

If a CSS rule still shows 96px cells, the selector is not specific enough. Prefix it with `.policy-workspace` rather than editing global shell rules used by other pages.

## Validation and Acceptance

An operator can open a policy detail page and see the mockup structure in TNI colors. Clicking Edit details replaces only `#policy-details` with the existing editor and Cancel restores the read section. Edit coverages, vehicles, drivers, and interests still POST to the same collection routes and return the same section ids. View history still goes to `/database/policies/{id}/history`. Create COI still goes to `/coi/create?policy_id={id}`. Missing values still render as the current empty wording, never invented data.

`pytest tests/test_web_database.py -v` passes, including `test_policy_detail_is_detached_and_exposes_controlled_edit` and the HTMX edit/save tests. `pytest tests/e2e/test_database.py::test_policy_detail_opens_seeded_policy -v` still finds the policy number heading and insured name when browsers are available.

## Idempotence and Recovery

Template and CSS edits are repeatable. There is no migration and no data rewrite. To undo, restore the listed templates and the policy-workspace block in `pages.css` from git. `assets/code.html` is reference only and must remain unserved.

## Artifacts and Notes

Stable contracts that must still appear in HTML after the restyle:

    id="policy-details"
    id="policy-coverages"
    id="policy-vehicles"
    id="policy-drivers"
    id="policy-interests"
    href="/database/policies/{id}/edit"
    hx-target="#policy-details"
    name="_csrf"
    name="version"

Mockup structure to reproduce with first-party CSS, not Tailwind class names: identity header, four-stat strip, main column of underline pairs plus coverage rows, right rail of vehicles/drivers/interests.

## Interfaces and Dependencies

No new Python types, routes, or packages. Continue using `web/presenters/database.py` output as-is. Continue using Jinja templates under `web/templates/pages/policy_detail.html` and `web/templates/fragments/policy_*.html`. Continue using tokens from `web/static/css/tokens.css`. Do not import `assets/code.html` into the template loader.

## Revision note

Created 2026-08-18 to specify a presentation-only restyle of the policy detail workbench from `assets/code.html`, keeping current colors and every existing route and HTMX editor contract.

Updated 2026-08-19 after implementation: read fragments and `.policy-workspace` CSS now follow the mockup geometry; editor contracts were left intact; focused tests passed except an unrelated list-page CSP console check.
