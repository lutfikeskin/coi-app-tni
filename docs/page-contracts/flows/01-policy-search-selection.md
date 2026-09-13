# Policy search and selection flow contract

| Field | Value |
|---|---|
| Contract ID | `FC-01` |
| Surface type | Shared policy search and selection |
| Route or entry point | Dashboard lookup, Database policy search, and document creation search fragments |
| Roles | Operator and admin with the parent page capability |
| Current state | Used by current web routes |
| Backend sources | `web/routes/shell.py`, `web/routes/database.py`, `web/routes/coi.py`, `web/routes/no_loss.py`, `web/routes/cancellation.py`, `core/application/portfolio.py`, `core/application/dto/policies.py` |

## Goal and boundaries

Find a policy and return a stable ID and context to the parent page. Search normalization, status, recency, eligibility, and ordering remain in the portfolio/query services.

## Current behavior

- Dashboard `GET /dashboard?query=...` searches policy number, insured, carrier, or customer and renders bounded results.
- Database `GET /database/policies` accepts query, status, sort, page, and selected columns and renders 25 server-paginated results.
- Create COI, No Loss, and Cancellation expose bounded policy search fragments and selection posts. A selected policy is reflected in the URL and parent workspace.
- Result labels include policy number and enough insured/carrier/term/status context to distinguish duplicates. Empty and missing-policy states are explicit.

## Interactions and states

| Trigger | Result | Failure behavior |
|---|---|---|
| Submit search/filter | Server query and updated result table/fragment | Invalid query/filter/page returns validation feedback while retaining criteria |
| Select policy | Parent workspace loads stable policy ID/context | Missing or unauthorized record shows not found/selection error |
| Clear selection | Parent returns to unselected state | Parent preserves any independent state |

The flow covers initial, loading, results, empty, error, selected, and stale/deleted states. Search results are server bounded; the browser never downloads the portfolio for client filtering.

## Data, security, and accessibility

Parent capability checks and tenant scoping protect reads. Search criteria are URL-backed where the page supports deep links; ordinary search is not user-audited. Inputs have visible labels, result counts/status text, keyboard-operable links and controls, and responsive result rows.

## Dependencies

Used by PC-02, PC-04, PC-05, PC-10, PC-11, and FC-03. The parent page decides whether a selected policy is eligible for its operation.
