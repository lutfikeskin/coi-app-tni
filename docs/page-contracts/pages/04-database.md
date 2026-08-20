# Database contract

| Field | Value |
|---|---|
| Contract ID | `PC-04` |
| Surface type | Data workspace page |
| Route or entry point | Conceptual `/database` with policies/customers/needs-customer-assignment/reports subroutes |
| Roles | Operator, admin |
| Migration wave | 1 read-only, 2 mutations |
| Status | Approved |
| Backend sources | `views/database_page.py`, `views/database_reports_ui.py`, `views/edit_dialog.py`, `core/application/portfolio.py`, `core/application/database_reports.py` |

## Goal and boundaries

Search, inspect, export, and maintain policy/customer records. Entry is navigation or a deep link; exits include policy edit, Create COI, report download, or related record. Database browsing does not redefine canonical recency, coverage, identity, or deletion rules.

## Parity baseline

- Policies, Customers, Needs customer assignment, and Reports areas. Needs customer assignment is a work queue for policies with null `customer_id`; it uses no name, driver, VIN, address, or extracted-suggestion heuristic. Operators open a queued policy and assign a servicing person, optionally keeping or changing the commercial account.
- Policy search/filter, column selection, paginated table, selected-policy summary, related policies, endorsements, edit action, Create COI handoff, and confirmed deletion danger zone.
- Customer search/filter (active/all/orphans), paging, customer identity updates, alternate entity management, and clear empty states.
- Report selection, expiring-window choice, matching-policy export, size warning, generation, CSV/XLSX download, and export audit.
- When report jobs are enabled: Expiring Policies (sync when within limits, or tracked job), Customer directory, Full policy database, and All matching search results background generation via tracked jobs (estimate → create job → status/cancel/retry → private artifact download). Search-results jobs require a non-empty server-owned search term in the job payload.
- Edit details, coverages, vehicles, drivers, additional interests, and history timeline through controlled routes. Additional Interests remains an authorized direct edit/review contract but is hidden from the default policy-detail presentation as of the 2026-07-17 product decision.

## Server-rendered UX improvements

Use URL-backed tabs, filters, pagination, selected record, and detail routes. Separate read-only policy detail from the edit drawer/page, require optimistic-concurrency handling, and make destructive confirmation explicit. Generate large reports as tracked jobs when synchronous generation is unsafe.

## Information architecture and visual elements

Workspace header with search/filter/actions; primary policies/customers/needs-customer-assignment/reports navigation; data table/list; selected record detail; related records; action rail. Dashboard shows a compact assignment reminder only when the count is nonzero. Desktop preserves table density and configurable columns. Reusable candidates: `DataWorkspace`, `FilterBar`, `ColumnChooser`, `PaginatedTable`, `PolicyDetail`, `CustomerDetail`, `RelatedPolicies`, `ReportBuilder`, `ConfirmationDialog`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Search/filter/page | Authenticated | URL and results update | Read query | Preserve criteria and show retry/empty state |
| Select policy/customer | Result exists | Open stable detail context | Read detail | Deleted/stale item prompts refresh |
| Edit policy | Selected and authorized | Enter FC-02 | Mutation only on save | Preserve draft on recoverable failure |
| Open Create COI | Eligible policy | Navigate with policy id | None | PC-05 shows eligibility issues |
| Delete policy | Explicit typed/strong confirmation | Remove policy and report customer cleanup | Audited portfolio mutation | Conflict/dependency error leaves record intact |
| Generate/download report | Valid report parameters | Prepared download | Export generation and audit on download | Job/retry state; no duplicate audit from rerender |
| Update customer/entity | Valid identity input | Refresh detail/list | Identity service mutation | Inline conflict/validation response |
| Open Needs customer assignment | Authenticated; policy has null `customer_id` | Paginated work queue of unassigned policies | Read query only | Empty state says the queue is clear; `?assigned=1` confirms the last save |
| Save assignment | Authenticated with `POLICY_WRITE`; policy still unassigned | Policy leaves the queue; operator returns to the list | Identity assignment command | Validation or stale-version errors redisplay the assignment form |

## User flows

Primary: search policies → inspect detail → edit or open COI. Alternatives: browse customers and repair identity; inspect orphan profiles; generate report; delete with confirmation; follow related policy; work the Needs customer assignment queue; restore URL state after refresh.

## State model

Each subroute defines initial/loading/empty/error/stale states. Filters and pagination remain in URL. Detail has not-selected, loading, missing/deleted, and stale-version states. Mutations have dirty, validating, saving, conflict, success, and retry states. Report generation has estimate, warning, preparing, ready, expired, failed, cancelling, cancelled, and retryable-failed states. Background report jobs expose authorized cancel (queued/running) and retry (failed/cancelled only; never ambiguous) on the job status page.

## Data and validation

Display policy/customer summaries, coverages, collections, relationships, history, report estimates, and export files. Backend owns search normalization, policy recency, identity resolution, coverage display derivation, deletion cleanup, and report content. Paginate all large lists; never fetch full portfolio for client filtering.

## Backend and HTTP trace

- Services: `AppRuntime.portfolio()`, `AppRuntime.identity()`, database reports and policy export services, policy update port.
- Capabilities: policy/customer search and detail, relationships/history, update/delete, customer/entity update, report estimate/generate/download.
- Stable ids and version tokens are required for deep links and conflict-safe mutations.

## Security, audit, telemetry, and performance

Authorize reads and mutations server-side; downloads must be scoped and time-limited. Audit edits, deletes, identity changes, and exports via application services. Use server pagination/sorting/filtering, bounded selectable columns, cancellation, and virtualized rendering where needed. Avoid ORM/wire leakage.

## Accessibility and responsive behavior

Tables require headers, captions/accessible names, sort state, row/action keyboard access, and non-table alternative at narrow widths. Dialog/drawer focus is trapped and restored. Deletion warnings identify impact. Filters have persistent labels and results counts are announced politely.

## Acceptance criteria and parity checklist

- [ ] Policies, Customers, Needs customer assignment, and Reports behavior is accounted for.
- [ ] Search/filter/page/selection is deep-linkable and backend-paginated.
- [ ] Edit/history/delete behavior is delegated to FC-02.
- [ ] Customer identity and orphan states remain available.
- [ ] Report generation/download produces one auditable result.
- [ ] Canonical recency, coverage, and cleanup rules stay server-owned.

## Dependencies, sources, and decisions

Uses FC-01, FC-02, and PC-05. The approved Database visual system uses compact document-led records, policy-blue selected-row edges, tokenized filters/tables/statuses, and the existing responsive table-to-labeled-record behavior. Route nesting, detail drawer versus page, and report job threshold remain implementation decisions. Customer identity mutations (personal-name repair, alternate entity add) are available on the web customer detail page via conflict-safe forms (`customers.version`, CSRF, `POLICY_WRITE`). Bitrix premiums stay out of this contract’s scope — see PC-06.
