> Historical record, archived 2026-09-07. This is not an active implementation instruction. Paths, branch names, and status statements below describe the original work and may no longer exist. Current behavior and open gates are documented in [Architecture](../ARCHITECTURE.md), [Roadmap](../ROADMAP.md), and [Operations](../OPERATIONS.md).

# Frontend Audit Remediation Plan

## Context

Full audit of `web/` (Jinja + HTMX + vanilla CSS/JS) found ~16 findings across architecture, technical correctness, and UX. All are improvements — no rebuild. This plan sequences them so **no functionality breaks** and **every wave is testable before and after** using the existing suite (`pytest tests/ -v --ignore=tests/test_accuracy.py`) plus the Playwright E2E harness (`tests/e2e/`, markers `e2e`/`e2e_slow`).

Baseline audit findings (source: frontend audit 2026-09-03):
- P0: (1) `shell.css` 5,291 lines duplicates/overrides `components.css`/`pages.css`; (2) `app.js` 799-line god-file + duplicated `serializeForm`/dirty logic with `review-draft-autosave.js`; (3) review autosave full `#process-policies-review` outerHTML swap on every 700ms pause loses focus; (4) queue `aria-live=polite` on whole section spams screen readers.
- P1: 6 stylesheets render-blocking + `max-age=300` no fingerprint; CSP `sha256` hash fragility; multipart XHR bypasses HTMX + fake creep progress + no cancel; dual submit handlers; 409/422 `beforeSwap` override too broad + generic error text; combobox missing listbox/activedescendant + placeholder-as-value; dropzone double tab-stop; PDF viewer `defer` race + no DPR scaling + no text layer + eager iframe; native `popover` no fallback; `color-mix` no fallback + light-only; legacy `views/*.py` vs `web/presenters` confusion; no frontend contract tests.
- P2: hand-rolled page headers vs `macros/ui.html`; static stepper; `aria-current="true"`; column chooser no Escape; missing `data-label` risk; dashboard 5-col no tablet breakpoint; tiny uppercase labels near contrast floor; validation errors not linked; shared `.global-status` writer races; dead topbar space; macros underused.

Constraints (from AGENTS.md): preserve FastAPI/Jinja/HTMX boundaries, AppRuntime, jobs, auth, provenance; never edit Alembic migrations; 1–2 steps per branch, child branches from `pipeline-migration`, no push/PR/merge without authorization.

## Approach

Five sequential waves, each independently shippable and revertible. Rule for every wave:
1. **Freeze behavior first** — capture before-evidence (screenshots, DOM snapshots, E2E run).
2. **Change structure only, keep selectors/contracts stable** (same ids, classes, `hx-*` attrs, form names) unless the wave explicitly changes a contract — then update presenters, templates, and tests together.
3. **Verify after** — targeted E2E + full closure suite + manual checklist. Stop on red.

Scope agreed 2026-09-03: Waves 0–2 only (safety net + CSS layering + JS hygiene). Waves 3–4 deferred to a follow-up plan. Risk posture: balanced — narrow swaps with reload fallback where HTMX absent; no HTMX-required hard dependency.

Recommended order (lowest risk first):
- Wave 0 — Safety net: baseline evidence in `artifacts/frontend-baseline/` + contract tests (no prod code change).
- Wave 1 — CSS layering freeze + header-macro consistency (no behavior change).
- Wave 2 — JS hygiene: shared serialize module, split `app.js`, scoped error handling, CSP hardening (careful: script loading order).
- (Deferred) Wave 3 — Interaction correctness: autosave morph/small-swap, queue live-region scoping, combobox/dropzone/column-chooser a11y, upload cancel + no-reload success, PDF viewer fixes, popover fallback.
- (Deferred) Wave 4 — Responsive/polish: dashboard breakpoints, label contrast, validation links, status announcer split, topbar use.

## Files to modify

Critical paths (grouped; exact per-wave subset in Steps):
- `web/templates/shell/base.html`
- `web/templates/macros/ui.html`
- `web/templates/pages/*.html` (27 files — headers only in Wave 1)
- `web/templates/fragments/process_policies_queue.html`, `process_policies_queue_poll.html`, `process_policies_review*.html`, `create_coi_policy_search.html`, `database_tabs.html`
- `web/static/css/tokens.css`, `shell.css`, `components.css`, `pages.css`, `process-policies.css`, `create-coi.css`
- `web/static/js/app.js`, `review-draft-autosave.js`, `shell.js` (+1 new `web/static/js/form-serialize.js`)
- `web/app.py` (static cache-fingerprint query only), `web/middleware/security.py` (CSP nonce/hash only)
- `tests/e2e/support/assertions.py`, `tests/e2e/test_*.py` (new contract tests), `tests/test_web_*.py` (fragment contract asserts)

## Reuse

- E2E harness: `tests/e2e/conftest.py` (`e2e_env`, `admin_page`, `operator_page`, `base_url`), `tests/e2e/support/auth.py`, `support/seed.py`, `support/assertions.py` (`assert_no_console_errors`, `assert_no_csrf_json_error`, `assert_no_forbidden_markers`, `attach_console_collector`).
- Existing coverage to extend, not replace: `tests/e2e/test_shell_nav.py`, `test_process_policies.py`, `test_coi_create.py`, `test_database.py`, `test_accessibility.py`, `test_dashboard.py`.
- Backend fragment tests: `tests/test_web_coi.py`, `tests/test_web_app.py`-style presenter asserts for `hx-target` ids.
- Static middleware: `web/app.py::_StaticAssetRevalidateMiddleware` (extend for version query, don't rewrite).
- Upload contract: `fragments/process_policies_upload.html` `data-upload-*` attrs consumed by `app.js` — keep attr names stable.
- Autosave contract: `review-draft-autosave.js` `data-review-draft-autosave`, `data-dirty-leave`, `REVIEW_SAVE_ONLY_FIELDS` — keep field set stable.

## Steps

### Wave 0 — Safety net (no prod change)
- [ ] 0.1 Capture before-evidence: full-page screenshots (1440/820/390px) for dashboard, process, review, create-coi, database; save under `artifacts/frontend-baseline/<date>/` (gitignored or docs-only).
- [ ] 0.2 Add fragment-contract tests: assert every `hx-target="#id"` in `web/templates/**` resolves to an existing `id=` in some fragment; assert no duplicate `id=` per rendered page (new `tests/test_web_htmx_contracts.py`).
- [ ] 0.3 Add E2E smoke (extend `tests/e2e/`): nav collapse persist, upload dropzone visible, review editors visible, COI search returns results, queue count announces (follow existing `attach_console_collector` pattern).
- [ ] 0.4 Record baselines: `pytest tests/ -v --ignore=tests/test_accuracy.py` + `pytest tests/e2e -m e2e` results committed to plan appendix.

### Wave 1 — CSS layering + header consistency (no visual change intended)
- [ ] 1.1 Freeze: comment-header in `shell.css` (`/* FROZEN — new rules go in pages/components css */`); move obvious page blocks (policy-table, dashboard, reports, detail-grid) to matching file, deleting the losing duplicate (keep `components.css` light-theme winner for `th`).
- [ ] 1.2 Add version query to stylesheet links in `base.html` (`?v={{ app_version_or_git_sha }}`); keep `max-age=300` behavior unchanged.
- [ ] 1.3 Replace hand-rolled headers in `process_policies.html` + any other non-`ui.page_header` pages with the macro; add `color-mix` hex fallbacks + `metric-grid` 1100px breakpoint + label size bump (`.62rem`→`.68rem`) as the only intentional visual deltas, each screenshotted.
- [ ] 1.4 Verify: contract tests + E2E + pixel-diff of before/after screenshots (only approved deltas).

### Wave 2 — JS hygiene + error/CSP safety
- [ ] 2.1 Extract `web/static/js/form-serialize.js` (single `serializeForm` with encoding + checkbox awareness); import/share from both `app.js` and `review-draft-autosave.js`; delete duplicates. Keep `REVIEW_SAVE_ONLY_FIELDS` set identical.
- [ ] 2.2 Split `app.js` into modules (`upload.js`, `combobox.js`, `dirty-leave.js`, `pdf-viewer.js`) behind one `app.js` loader preserving global load order + `defer`; no handler logic changes in this step.
- [ ] 2.3 Scope `htmx:beforeSwap` 409/422 override to `form[data-allow-error-swap]`; add per-form `data-error-message`; keep global fallback text.
- [ ] 2.4 CSP: move inline nav-collapse snippet from `base.html` into `shell.js` (runs before first paint via `defer` + existing `nav-ready` gate) OR add nonce plumbing; remove `sha256` hash. Verify no CSP violations in E2E console collector.
- [ ] 2.5 Merge dual extraction-submit handlers into one; preserve XHR progress behavior exactly.
- [ ] 2.6 Verify: E2E console-error asserts + upload/review/COI flows + closure suite.

### Wave 3 — DEFERRED (not in scope; summarized for follow-up)
- [ ] 3.1 Autosave: narrow swap from `#process-policies-review outerHTML` to fields-only container (or morph ext); preserve focus/caret; keep `expected_draft_version` + retry delays `[700,1400,2800]` unchanged. Add E2E: type in review field → autosave fires → focus retained.
- [ ] 3.2 Queue live-region: move `aria-live=polite` from section to count badge only.
- [ ] 3.3 Combobox: add `listbox/option` roles + `aria-activedescendant`, keep focus in input; replace placeholder-as-value with real chip/value display. Column chooser: add Escape/outside-click close.
- [ ] 3.4 Dropzone: wrapper `tabindex=-1`, input is the control (`:focus-within` styling).
- [ ] 3.5 Upload: add Cancel (`xhr.abort()`), honest “Waiting for server…” post-upload text; on success use `htmx.ajax` queue-fragment refresh instead of `location.assign` (fallback to reload if HTMX absent).
- [ ] 3.6 PDF viewer: gate on load, DPR-scale canvas, `loading=lazy` iframe, DOM-built toolbar; `togglePopover` detect + `<dialog>` fallback with focus return.
- [ ] 3.7 Split `.global-status` into error vs per-form status; validation errors link to fields via `aria-describedby`/anchors.
- [ ] 3.8 Verify: full E2E incl. keyboard-only runs (Tab/Arrow/Escape), SR spot-check, closure suite.

### Wave 4 — DEFERRED (not in scope; summarized for follow-up)
- [ ] 4.1 Dashboard/tablet breakpoints, expiration-columns stacking, topbar content decision (breadcrumb or remove on mobile).
- [ ] 4.2 Stepper driven by queue state (or demote to hint); fix `aria-current` values; `views/*.py` LEGACY headers; macro adoption sweep (`notice`, `empty_state`, `loading_status`); kill last inline style.
- [ ] 4.3 Final full verification + deferred-risk log.

## Verification

Every wave (before → after):
- **Automated:** `pytest tests/ -v --ignore=tests/test_accuracy.py` (closure); new `tests/test_web_htmx_contracts.py`; `pytest tests/e2e -m e2e` (plus `e2e_slow` for review/autosave/upload waves). Zero console errors via `attach_console_collector` / `assert_no_console_errors`.
- **Manual:** keyboard-only pass (Tab/Shift-Tab/Enter/Escape/Arrows on combobox, dropzone, chooser, popover); 1440/820/390px screenshots diffed; beforeunload/dirty-leave spot check; upload cancel; review focus-retention; CSP console clean.
- **No-break gates:** same element ids/classes/`hx-*`/form field names unless wave notes otherwise; presenters unchanged unless templates change; each wave reverts cleanly (`git diff --stat` review before proceeding).
- **Branching (agreed):** one short-lived branch per wave from `pipeline-migration`; no push/PR/merge without explicit authorization.
- **Evidence (agreed):** before/after screenshots + baseline logs in `artifacts/frontend-baseline/` (working dir, not committed as docs).

## Appendix A — Wave 0 baselines (2026-09-03, before any prod change)

- Screenshots: `artifacts/frontend-baseline/20260903/` (15 PNGs: dashboard/process/review/create-coi/database × 1440/820/390 + `seed.json`). `artifacts/` is gitignored.
- New safety net: `tests/test_web_htmx_contracts.py` (3 passed), `tests/e2e/test_frontend_baseline.py` (2 passed).
- Closure suite `pytest tests/ --ignore=tests/test_accuracy.py`: **1512 passed, 25 skipped, 4 failed** — failures pre-existing on clean tree (no prod code changed yet):
  - `tests/test_coi_gmail_actions.py::test_create_coi_gmail_draft_persists_interest_only_after_success`
  - `tests/test_extraction_strategy.py::test_semantic_extraction_fingerprint_is_unchanged`
  - `tests/test_web_bitrix.py::test_admin_bitrix_page_shows_status_without_webhook_secret`
  - `tests/test_web_database.py::test_dashboard_and_database_assignment_queue_have_full_page_and_htmx_parity`
- E2E `pytest tests/e2e -m e2e`: **44 passed**.

## Appendix B — Wave 1 + Wave 2 record (2026-09-03, branch wave2-js-hygiene stacked on wave1)

Wave 1 (branch `wave1-css-layering`, commit `55686c4`):
- 1.1 `shell.css` FROZEN header; removed dead `color/background` in `.policy-table th`
  (pages.css light theme already wins — verified light in baseline screenshot) and
  dead `tbody tr:hover`. Full block-move deferred: pages.css already owns these
  systems with equal-specificity later rules — moving shell's copies would flip
  winners. Reconciliation is follow-up work, not this wave.
- 1.2 `asset_version` (?v=short-sha, `dev` fallback) on all shell css/js links;
  static middleware `max-age=300` untouched. All pages render via
  `build_shell_context`, so no `?v=`-less links remain in shell base.
- 1.3 `process_policies.html` header via `ui.page_header` (pixel-identical per
 Plannotator before/after compare). Other 14 hand-rolled headers are bespoke
  heroes (avatars, badges, back-links) the macro cannot express — left as-is.
  Focus-outline `var(--focus)` fallbacks (tokens/shell); `.metric-grid` +
  `.expiration-columns` 1100px breakpoint; filter labels `.62rem`→`.68rem`.
  Remaining 38 color-mix sites degrade gracefully (borders/backgrounds) — deferred.
- 1.4 Verified: contract tests pass, 20/20 E2E (process/dashboard/shell/baseline),
  before/after screenshots identical except timestamps.

Wave 2 (branch `wave2-js-hygiene`):
- 2.1 New `web/static/js/form-serialize.js` (encoded, checkbox-aware incl.
  explicit `!unchecked`, file name+size); `app.js` + `review-draft-autosave.js`
  delegate with local fallbacks. Baselines recomputed at load in both files.
- 2.2 `app.js` (799 lines) split by byte-exact move: `upload.js`, `combobox.js`,
  `dirty-leave.js` (exposes `window.TNIDirtyLeave`), `pdf-viewer.js`, thin `app.js`
  (CSRF, htmx globals, editors, slider, auto-download, COI reset, dirty-guard via
  `window.TNIDirtyLeave` with submit-allowing fallback). Listener inventory 31→30
  after 2.5 merge; `node --check` clean on all assets.
- 2.3 `htmx:beforeSwap` 409/422 override scoped to `[data-allow-error-swap]`
  (38/38 hx-post triggers tagged, enforced by new contract test);
  `htmx:responseError` reads per-form `data-error-message` (7 key forms tagged),
  global fallback preserved.
- 2.4 Inline nav-collapse snippet → sync `nav-prepaint.js` (head-first, pre-paint
  preserved); CSP drops `sha256` hash entirely; zero inline `<script>` remain in
  templates. `tests/test_web_app.py` + `tests/test_web_shell.py` asserts updated
  to the new contract (one Wave 2 regression caught and fixed here).
- 2.5 Dual extraction-submit handlers merged into one (XHR path + native busy
  fallback); progress behavior preserved.
- 2.6 Verified: closure `1513 passed, 25 skipped, 4 failed` (identical 4
  pre-existing failures as Wave 0 baseline); E2E `44 passed` incl. console-error
  and CSRF asserts across upload/review/COI/database flows.

## Appendix C — Wave 3 record (2026-09-04, branch wave3-interactions)

- 3.1 Autosave form-only swap (`htmx.ajax` target+select
  `#process-policies-review-form`): PDF viewer no longer reloads per keystroke.
  Focus/caret captured at send and restored after swap; section-level draft
  notice mirrored from the response via an always-rendered
  `#process-policies-draft-notice` slot (hidden when empty). `isConnected`
  guards block detach-blur resends. Draft form carries
  `data-allow-error-swap` so 409/422 swap as content. Retry delays and
  `expected_draft_version` semantics unchanged. E2E: focus retention + PDF
  stability, persistent-409 notice sync, conflict recovery on next keystroke
  with exact post counts (3). Debug findings (no prod impact): htmx 2.0.9
  preserves focus across swaps itself; a form-level `beforeSwap` cancel +
  manual `htmx.swap` fallback caused a resend storm (reverted); blocking
  inside Playwright route handlers breaks interception (tests avoid it);
  perpetual frozen-409 fixtures loop by construction — production converges
  via version bumps (verified: 1 post, saved).
- 3.2 Queue section `aria-live` removed; count badge/empty states
  (`role=status`) announce. E2E contract updated.
- 3.3 Combobox APG pattern (focus in input, `aria-activedescendant` virtual
  cursor, re-anchor after HTMX swaps); selected values as real chip text in
  COI/no-loss/cancellation pickers (generic placeholders); holder overlay
  kept. Column chooser: Escape + outside-click dismissal. E2E updated to the
  new contracts (keyboard, chip, dismissal).
- 3.4 Dropzone wrapper unfocusable; file input is the control with
  `:focus-within` styling; dead keydown forwarder removed. E2E tab-stop test.
- 3.5 Upload Cancel (aborts XHR, restores form); honest progress copy
  ("Waiting for server…"); success refreshes `/policies/process/queue/status`
  in place via htmx.ajax + replaceState (HX page route returns the run-list
  fragment, so it is never the refresh target); location.assign fallback.
  E2E: no-reload refresh (load-event detector — framenavigated also fires on
  replaceState), cancel-abort flow.
- 3.6 PDF viewer: DPR-scaled canvas, DOM-built toolbar, load hook; review
  viewers wired via `data-pdf-viewer` (was dormant); lazy iframes. Generic
  Popover API fallback (class + Escape + focus return) with
  `[popover]` hidden-until-open CSS. E2E: dual-path evidence jump, synthetic
  fallback test. Incidental find (deferred): inline `onclick=` on relationship
  buttons is dead under CSP `script-src 'self'` — Wave 4 item.
- 3.7 `.global-errors` role=alert region; failures routed there, status kept
  for transient updates (`window.TNIAnnounce` shared); `aria-invalid` +
  `aria-describedby` on review fields and all policy editors. COI summary
  strings lack field refs — linking them needs presenter work (deferred).
- 3.8 Verified: E2E 53 passed (44 baseline + 9 new); closure suite 1522
  passed with only the 4 pre-existing Wave-0 failures. Two stale asserts on
  intended contracts updated (holder placeholder, dropzone label).

## Appendix D — Wave 4 record (2026-09-04, branch wave4-polish)

- 4.1 Topbar: hidden entirely on mobile (was an empty 56px bar); desktop
  unchanged. Verified via 390px screenshots (no dead bar, no breakage).
- 4.2 Stepper driven by live state (`saved`/`manual_saved` query, `uploaded`
  query, queue waiting/active/decision rows) with `aria-current="step"`;
  mode toggle `aria-current="true"`→`"page"` (timeline `"true"` kept: valid
  for a current item in a set). 30 `views/*.py` files marked as Streamlit
  pre-migration UI (new work goes in `web/`). Two plain process notices via
  `ui.notice` (rich linked ones stay hand-rolled: macro takes plain text).
  Last inline `style=` removed; CSP-dead `hx-on:` toggle replaced with
  `data-enable-target` + disabled state (`:has()` dimming, server already
  ignores the date unless Removal is on). Last inline `onclick` (relationship
  buttons, silently submitting empty ids under CSP) replaced with
  `data-set-related-policy` + delegated staging. Contract test bans inline
  handlers/styles. E2E: no-loss toggle, synthetic staging test.
- Verification: E2E 55 passed (53 + no-loss + staging); closure 1525 passed
  with only the 4 pre-existing Wave-0 failures. One stale backend assert on
  the intended aria-current change updated along the way.

## Deferred / follow-up (not in agreed scope)

- Full page-block move out of `shell.css` (needs rule-by-rule reconciliation;
  pages.css already owns those systems).
- Remaining 38 `color-mix` fallbacks beyond focus outlines.
- Autosave: disposition badges/match summaries/tables don't refresh on
  409/422 (form + notice do); stale-409 goes quiet until fresh input (same
  as pre-migration semantics, now with exact-count E2E locking it in).
- `#policy-results` section-level `aria-live` (same SR-spam pattern as the
  queue had); run-list/run-detail live regions.
- COI validation-error strings lack field refs — summary-to-field links need
  presenter work.
- `views/*.py` Streamlit code itself untouched (headers only).
