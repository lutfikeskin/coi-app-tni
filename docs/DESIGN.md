# DESIGN.md

UI design reference for the FastAPI / Jinja / HTMX web app. It describes what
the CSS in `web/static/css/` already does; when the two disagree, the CSS wins
and this file should be updated. Page behavior lives in
[`page-contracts/`](page-contracts/README.md), not here.

## Principles

- **Operational, not decorative.** Dense, quiet, tabular screens for agency
  staff working through policies, drafts, and certificates all day.
- **One accent.** Brand blue carries actions, links, focus, and the active
  navigation item. Everything else is neutral gray; color elsewhere means
  status.
- **Tokens first.** Use the variables in `tokens.css`; do not hard-code hex
  values in feature CSS. Some legacy rules still do, so fix them in files you
  touch rather than copying them.
- **Light theme only.** `color-scheme: light`; there is no dark mode.
- **Accessible by default.** Visible focus rings, `prefers-reduced-motion`
  and `forced-colors` are already handled globally. Keep them working.

## Files

| File | Role |
| --- | --- |
| `tokens.css` | Design tokens, reset, base typography, focus ring |
| `shell.css` | App shell: rail, topbar, primary nav, layout |
| `components.css` | Shared primitives: headings, buttons, tabs, badges, notices |
| `pages.css`, `database.css`, `admin.css`, `process-policies.css`, `create-coi*.css`, `agent.css`, `auth.css` | Feature-specific styles |

Load order is set in `web/templates/shell/base.html`. Stylesheets are
external and versioned with `?v={{ asset_version }}` (CSP forbids inline
styles and scripts).

## Color tokens

| Group | Tokens | Notes |
| --- | --- | --- |
| Canvas and surfaces | `--canvas #f8f9fa`, `--surface #fff`, `--surface-sunken #f3f5f8`, `--surface-hover #eef2f6`, `--surface-selected #e8f1fa` | Page background, cards, inset areas, hover, selection |
| Text | `--ink-strong #17222b`, `--ink #24303a`, `--ink-secondary #4a5963`, `--ink-muted #6b7782` | Headings, body, secondary, hints |
| Borders | `--border-soft #e8ecef`, `--border #dce2e7`, `--border-strong #b5c0c9` | Card edges, dividers, control outlines |
| Brand | `--brand #005aa9`, `--brand-dark #004887` (hover), `--brand-pressed #003866` (active), `--brand-soft #eef6fc` | Primary actions, links, active nav, focus |
| Success | `--success #17775d`, `--success-soft #e5f5ee` | Active, succeeded, saved |
| Warning | `--warning #a65a00`, `--warning-soft #fff2dd` | Review needed, expiring |
| Danger | `--signal #b42318`, `--signal-dark #8d1b12`, `--signal-soft #fff0ee` | Errors, blocked, destructive |
| Info | `--info #005aa9`, `--info-soft #eef6fc` | Neutral notices |

Compatibility aliases (`--navy`, `--paper`, `--line`, `--muted`, ...) exist for
older feature CSS. Do not use them in new code.

## Typography

- **Sans:** `--font-sans` is the system stack (`Segoe UI Variable`, `Segoe UI`,
  `system-ui`, ...). No web fonts are loaded.
- **Mono:** `--font-mono` for kickers, record codes, policy numbers and other
  identifiers. Numeric labels use `tabular-nums`.
- **Base:** 13.5px / 1.45, letter-spacing `-0.005em`.
- **Page title (`h1`):** 24px, weight 600, letter-spacing `-0.025em`, color
  `--ink-strong`.
- **Lede:** 13px, `--ink-secondary`.
- **Kicker / card label:** mono, ~11px (`.68rem`), weight 600, uppercase-style
  tracking `.08em`, `--brand-dark`.
- **Status badge:** `.58rem`, tracking `.035em`.

## Spacing, shape, elevation

- Radius: `--radius-sm 4px` (inputs, notices), `--radius-md 8px`,
  `--radius-lg 10px` (cards, panels). Badges and chips are pills (`999px`).
- Control height `--control-height 32px`; table rows `--compact-row 36px`.
- Page gutter `clamp(20px, 3vw, 28px)`; section gap `clamp(18px, 2.5vw, 28px)`.
- Shadows: `--shadow-quiet` for cards (almost flat), `--shadow-float` only for
  popovers and floating panels. Notices have no shadow.

## Layout

- **Shell:** left rail `--rail 236px` (`--rail-collapsed 68px` when collapsed)
  plus a `--topbar-height 56px` top bar. The active nav link uses
  `aria-current="page"` with a brand-colored marker.
- **Page header:** use the `page_header` / `admin_header` macros from
  `web/templates/macros/ui.html` (kicker, `h1`, description, breadcrumb).
- **Tabs:** `.workspace-tabs`, `.database-tabs`, `.coi-tabs`. Underline style;
  the active tab has a 3px `--brand` bottom border and `aria-current="page"`.
- **Breakpoints in use:** 1100px, 820px, 700px, 620px. Layouts collapse the
  rail and stack panels below 820px.

## Components

Shared macros in `web/templates/macros/ui.html`: `page_header`, `admin_header`,
`notice`, `loading_status`, `icon`, `empty_state`, `section_card`,
`disclosure`. Prefer them over hand-written markup.

- **Primary button** (`.primary-button`): `--brand` fill, white text, weight
  700; hover `--brand-dark`, active `--brand-pressed`. One per view.
- **Secondary button** (`.secondary-button`): outlined or tinted neutral.
- **Destructive:** add `.is-danger` to either button (`--signal` colors).
  Destructive actions need a confirm step.
- **Status badge** (`.status-badge` + modifier): pill, tinted background.
  Modifiers include `.status-active` and `.status-succeeded` (success),
  `.status-review` (warning), `.status-failed` / `.status-cancelled`
  (danger), and `.status-queued` / `.status-running` / `.status-processing`
  (info). Never rely on color alone; the badge always carries text.
- **Notice** (`.form-notice`, `.notice-success`, `.notice-error`): inline,
  4px radius, tinted by status. Use `role="status"` or `role="alert"` via the
  `notice` macro.
- **Cards and panels:** `--surface` background, `--border-soft` border,
  `--radius-lg`, `--shadow-quiet`.
- **Empty states:** `empty_state` macro with a short title and one sentence
  telling the user what to do next.

## HTMX and forms

- Expected validation errors update the form in place; unexpected failures
  must keep the user's input (see AGENTS.md, Frontend).
- Show progress with `loading_status`; do not swap content to a bare spinner.
- Keep native forms opted out of navigation boosting.

## Adding or changing UI

1. Reuse a token, macro, or shared class before writing new CSS.
2. Put page-specific rules in that page's stylesheet, not `components.css`.
3. No inline `style` or `<script>` (CSP). New JS goes in `web/static/js/`.
4. Check keyboard focus, narrow widths (820px and below), and failed requests
   in the existing browser suite.
5. Update this file when you add a token or shared component.

## Known gaps

- Some feature CSS (`create-coi.css`, `auth.css`) still hard-codes hex colors
  such as `#173a59` and `#d7e2ec` instead of tokens.
- Button and badge rules in `components.css` are long selector lists rather
  than one component class; consolidating them is a separate cleanup.
- There is no documented icon set or spacing scale beyond the tokens above.
