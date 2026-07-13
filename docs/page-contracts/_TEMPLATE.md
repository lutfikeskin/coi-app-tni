# [Surface name] contract

| Field | Value |
|---|---|
| Contract ID | `PC-[ID]` |
| Surface type | Page / shell / dialog / cross-page flow |
| Route or entry point | `[route or trigger]` |
| Roles | Operator / Admin / Pending user |
| Migration wave | 0-5 |
| Status | Draft / Baselined / Approved / Implemented |
| Backend sources | `coi-app-tni/...` |

## Goal and boundaries

State the user outcome, prerequisites, entry points, successful exits, alternate exits, and explicit non-goals. Identify whether an API key, provider connection, or admin role is required.

## Parity baseline

List behavior that current Streamlit users depend on. Preserve business outcomes, validation, permissions, audit effects, and navigation—not Streamlit-specific layout limitations.

## Server-rendered UX improvements

List intentional improvements separately. An improvement may not weaken validation, authorization, audit, or data-integrity behavior.

## Information architecture and visual elements

Describe hierarchy, regions, visible data, controls, reusable component candidates, density, responsive reflow, and which details must remain code-native. Do not set final colors, typography, imagery, or pixel measurements before visual concept approval.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
|  |  |  |  |  |

## User flows

Document the primary flow plus permission, validation, provider-unavailable, retry, cancellation, and cross-page continuation flows.

## State model

Define initial, loading, empty, validation, success, recoverable error, terminal error, stale data, unauthorized/forbidden, and destructive-confirmation states. State whether user input survives refresh, retry, navigation, or provider redirects.

## Data and validation

List displayed and collected concepts, validation rules, canonical ownership, sensitive fields, sorting/filtering/pagination, and freshness expectations. Do not duplicate backend domain logic in the frontend.

## Backend and HTTP trace

- Current application services and runtime factories.
- Proposed full-page routes, HTMX fragments, form actions, jobs, artifacts, and machine APIs stated by purpose, not exact wire shape.
- Mutations, authorization, idempotency needs, long-running job behavior, downloads, and provider boundaries.

## Security, audit, telemetry, and performance

Define role enforcement, sensitive-data treatment, audit-worthy actions, operational telemetry, performance budgets, pagination/virtualization, cancellation, and retry rules. Authorization must be enforced server-side.

## Accessibility and responsive behavior

Define heading order, landmark structure, labels, keyboard operation, focus placement/restoration, announcements, error association, contrast expectations, reduced motion, mobile/tablet reflow, and minimum usable viewport.

## Acceptance criteria and parity checklist

- [ ] Goal and main flow are testable.
- [ ] Every interaction has success and failure behavior.
- [ ] Required states are specified.
- [ ] Roles and server-side authorization are explicit.
- [ ] Backend service ownership and HTTP/job/artifact capabilities are traced.
- [ ] Audit/telemetry effects match backend behavior.
- [ ] Accessibility and responsive behavior are testable.
- [ ] Streamlit parity behavior is preserved or an improvement is explicitly approved.

## Dependencies, sources, and decisions

Link dependent contracts and exact backend source files. Record unresolved product decisions here; do not hide them in implementation notes.
