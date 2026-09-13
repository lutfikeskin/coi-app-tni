# Dashboard contract

| Field | Value |
|---|---|
| Contract ID | `PC-02` |
| Surface type | Read-only portfolio page |
| Route or entry point | `GET /dashboard` |
| Roles | Operator and admin with `POLICY_READ` |
| Current state | Available in the web application |
| Backend sources | `web/routes/shell.py`, `web/presenters/dashboard.py`, `core/application/portfolio.py`, `web/templates/pages/dashboard.html` |

## Goal and boundaries

Give staff a current portfolio summary and direct access to policy records and document creation. The page reads through the portfolio service and does not mutate policy data.

## Current behavior

- The page renders total and active policy counts, expiration/renewal sections, portfolio breakdown, recent activity, and a bounded policy lookup.
- Dashboard links open `/database/policies` with status or sort query state, open policy details through presenter-provided links, and hand a selected policy to Create COI.
- The policy lookup submits `query` to `/dashboard`; empty input renders the normal dashboard, and a non-empty query renders bounded matching policies with policy detail and Create COI links.
- A nonzero unassigned-customer count links to the Database assignment queue. Empty sections render explicit empty states.

## States and failures

Initial data, empty collections, invalid/missing deep-linked policy, and read-service failure use the application error handling and preserve the surrounding shell. The dashboard does not accept policy mutation input. Lookup criteria remain in the request URL and can be refreshed safely.

## Security, audit, and accessibility

`POLICY_READ` is enforced server-side. Policy links use stable IDs and are reauthorized at the destination. The page contains labeled metrics, headings, table/list headers, text equivalents for status, keyboard-operable links, visible focus, and responsive sections without horizontal scrolling. The dashboard does not expose raw provider responses or secrets.

## Dependencies

Uses PC-01 for shell and FC-01 for lookup semantics. Database and Create COI own the linked detail and mutation workflows.
