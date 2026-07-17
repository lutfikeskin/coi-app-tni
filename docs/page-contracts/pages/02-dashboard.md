# Dashboard contract

| Field | Value |
|---|---|
| Contract ID | `PC-02` |
| Surface type | Page |
| Route or entry point | Conceptual `/dashboard`; authenticated default |
| Roles | Operator, admin |
| Migration wave | 1 |
| Status | Approved |
| Backend sources | `views/dashboard.py`, `core/application/portfolio.py` |

## Goal and boundaries

Give staff an immediate view of portfolio health and fast access to a policy. Entry is the authenticated default or navigation; exits open Database edit/detail or Create COI with policy context. The dashboard does not mutate policy records.

## Parity baseline

Show total/active/expiring policy metrics, expiration groups (within 30 days and 31–60 days), portfolio analytics, recent activity, and policy quick lookup. Selected policies can open editing or Create COI. Empty data and query failures must be explicit.

## Server-rendered UX improvements

Use independently loading regions, direct links to filtered Database views, stable URL-backed quick lookup, and clearer urgency ordering. Do not turn dense policy lists into decorative metric cards or invent unsupported analytics.

## Information architecture and visual elements

Hierarchy: page title/summary → portfolio metrics → expiration work queue → analytics → recent activity → quick lookup. On wide screens analytics and activity may share a row; urgent expirations remain prominent. Reusable candidates: `MetricSummary`, `ExpirationTable`, `PortfolioBreakdown`, `ActivityList`, `PolicyCombobox`, `EmptyState`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Change expiration group | Data loaded | Show matching policies | None | Retain other regions and show section error |
| Select quick lookup policy | Matching policy | Show key summary/actions | None | No-results state with search guidance |
| Edit Policy | Policy selected | Enter FC-02 | None until save | Missing/deleted policy prompts refresh |
| Open in Create COI | Eligible policy selected | Navigate to PC-05 with stable policy id | None | Eligibility/data warnings appear in PC-05 |

## User flows

Primary: open Dashboard → review urgent expirations → open a policy. Alternate: search policy → edit or create COI; portfolio empty; individual panel fails; policy disappears between summary and navigation.

## State model

Use section skeletons for initial loading, section-level retries for recoverable failures, purpose-specific empty states, and a page-level forbidden state. Stale data displays last refreshed time and refresh action. Navigation actions disable while resolving the selected policy.

## Data and validation

Display aggregate counts, expiration buckets, analytics DTOs, recent activity, and policy suggestion summaries. Search matching, active status, and recency remain backend-defined. Lists must be bounded/paginated; dates show a consistent business timezone.

## Backend and HTTP trace

- Services: `AppRuntime.portfolio()` dashboard composition and policy lookup capabilities.
- Capabilities: dashboard summary, expiration list/filter, recent activity, policy suggestions, policy summary by stable id.
- No dashboard mutation endpoint is required.

## Security, audit, telemetry, and performance

Require authenticated access. Avoid exposing policy/customer data in client logs. Ordinary reads need operational latency/error telemetry but no user audit event. Load summary in one composed response or bounded parallel calls; do not issue per-row queries.

## Accessibility and responsive behavior

Metrics use text labels, not color alone. Expiration lists retain table semantics on desktop; mobile exposes equivalent labeled records and actions. Search is a labeled accessible combobox. Announce lookup results and panel errors without moving focus unexpectedly.

## Acceptance criteria and parity checklist

- [ ] Current metric, expiration, analytics, activity, and quick-lookup outcomes are represented.
- [ ] Edit and Create COI context uses stable policy ids.
- [ ] Each region has loading, empty, error, and stale behavior.
- [ ] Lists are bounded and accessible.
- [ ] No new business metric is inferred in the frontend.
- [ ] Dashboard remains read-only.

## Dependencies, sources, and decisions

Uses FC-01 for lookup, FC-02 for edit, and PC-05 for COI navigation. The approved composition uses compact document-surface metrics, explicit urgency states, sequential policy-blue magnitude displays, and the existing responsive column collapse; it does not add decorative client-rendered charts.
