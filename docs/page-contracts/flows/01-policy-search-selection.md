# Policy search and selection flow contract

| Field | Value |
|---|---|
| Contract ID | `FC-01` |
| Surface type | Shared cross-page flow |
| Route or entry point | Embedded combobox/search or `/database` search state |
| Roles | Operator, admin |
| Migration wave | 1 |
| Status | Baselined |
| Backend sources | `views/policy_search_ui.py`, `core/policy_search.py`, `core/application/policy_query.py` |

## Goal and boundaries

Find the correct policy efficiently and return a stable selection to Dashboard, Database, Create COI, or review relationship flows. The flow does not duplicate policy recency, status, search normalization, or duplicate-number disambiguation.

## Parity baseline

Support normalized search by policy/customer/carrier context, bounded suggestions, active/recency ordering, duplicate policy-number disambiguation using stable ids and supporting labels, result counts/captions, initial selected policy, and no-result behavior.

## Server-rendered UX improvements

Use a debounced accessible combobox for compact selection and a URL-backed server search for full Database results. Show enough context—policy number, customer, carrier, term/status—to distinguish records without overloading each option.

## Information architecture and visual elements

Labeled search input, optional scope/status filters, suggestion list, count/freshness note, selected-policy summary, and clear action. Reusable candidates: `PolicySearchInput`, `PolicyCombobox`, `PolicyOption`, `SelectedPolicy`, `SearchCount`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Type search | Minimum useful query or explicit browse | Debounced results | Read query | Retain input; retry message |
| Change filter | Valid value | Results reset/reload | Read query | Preserve query and explain invalid combination |
| Select result | Result available | Stable policy id returned | Optional detail read | Missing/stale policy prompts refresh |
| Clear selection | Selection optional | Return to unselected state | None | Confirm only when parent has dependent dirty state |

## User flows

Primary: focus → type → review contextual options → select → parent loads policy. Alternatives: keyboard-only selection, duplicate number, no matches, initial deep-linked id, record expired/deleted, and parent rejects an ineligible policy.

## State model

Idle, typing/debouncing, loading, results, empty, error, selected, and stale selection. Ignore/cancel out-of-order responses. Parent controls whether selection is required and whether changing it can discard dependent edits.

## Data and validation

Display stable id only as non-prominent disambiguation when necessary plus normalized policy number, customer, carrier/underwriter, type, term, and status. Backend owns matching, recency, eligibility, and sorting. Page size is bounded; no full portfolio client download.

## Backend and HTTP trace

- Services: policy search/query/portfolio capabilities.
- Capabilities: paginated policy search with scope/status and stable suggestions; summary/detail by id.
- Response DTOs must be framework-neutral and must not expose ORM models.

## Security, audit, telemetry, and performance

Authenticated, scoped reads; no sensitive values in query telemetry. Debounce, cancel obsolete requests, index server queries, and cap results. Ordinary search is not user-audited; operational latency/error telemetry is appropriate.

## Accessibility and responsive behavior

Follow ARIA combobox/listbox behavior, announce result count, support arrows/Enter/Escape, maintain visible focus, and preserve the typed query. On mobile suggestions use available viewport without covering the input or trapping the user.

## Acceptance criteria and parity checklist

- [ ] Duplicate policy numbers are safely disambiguated by stable id/context.
- [ ] Search, filters, initial selection, clear, empty, error, and stale states are defined.
- [ ] Out-of-order requests cannot replace newer results.
- [ ] Backend owns normalization, recency, eligibility, and ordering.
- [ ] Keyboard and screen-reader selection is testable.
- [ ] Results are bounded and paginated.

## Dependencies, sources, and decisions

Used by PC-02, PC-04, PC-05, and FC-03. Exact minimum query length and debounce duration are implementation performance decisions informed by backend benchmarks.
