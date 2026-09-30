# Database contract

| Field | Value |
|---|---|
| Contract ID | `PC-04` |
| Surface type | Policy, customer, assignment, and report workspace |
| Route or entry point | `/database`, `/database/policies*`, `/database/customers*`, `/database/needs-customer-assignment*`, `/database/pending-cancellations*`, `/database/reports*`, `/database/report-jobs*` |
| Roles | Operator and admin with the relevant policy/report capability |
| Current state | Available in the web application |
| Backend sources | `web/routes/database.py`, `web/routes/database_customers.py`, `web/routes/database_reports.py`, `web/presenters/database.py`, `web/presenters/history_display.py`, `core/application/portfolio.py`, `core/application/database_reports.py` |

## Goal and boundaries

Search, inspect, edit, assign, export, and remove policy/customer records through server-owned application services. The presentation does not recalculate policy recency, coverage, identity, relationship, history, or deletion rules.

## Current behavior

- `/database` is the workspace entry. Policy lists, customer lists, assignment queues, and reports have URL-backed filters, paging, and full-page or HTMX responses.
- Policy pages sit under the Database header and tabs and expose details, related policy context, history, Create COI handoff, and controlled editors for details, vehicles, drivers, coverages, and additional interests. Sections read by default; Edit (write access only) swaps one section for its editor, loaded at the current policy version, and only one section is open at a time. Collections (coverages, vehicles, drivers, interests) edit in place in their table rows; fields without a column open from the row's More, which marks when they hold values. The editor counts changed fields, Cancel asks before discarding them, and a rejected save keeps the draft under the leave-page warning. Delete has a separate confirmation route and post action.
- A policy linked to a Bitrix deal shows a Bitrix card with the deal contact's email, the sales manager, and the responsible agent, all filled by Bitrix sync. When `BITRIX_WEBHOOK_URL` is set, a "Go to Deal on Bitrix" link opens the deal in a new tab. The link uses the portal origin only; the webhook path and token are never rendered.
- The policy ledger links rows with a Bitrix deal (Bitrix ↗) and shows the deal's customer email, sales manager, and responsible agent in the row preview. Search also matches the Bitrix email and people names. Premium sorts by the recorded USD amount; policies without one are listed last in both directions.
- Customer pages support query/filter/paging, customer detail, personal-name repair, and alternate entity creation. Customer mutations carry the expected customer version and keep the form on conflict or validation failure. Customer detail sits under the Database tabs and summarizes the portfolio read-only: active policies, active premium (stored or parsed USD amounts only; the rest are counted as not included), next expiration, certificates issued in the last 12 months on the customer's current policies, and the latest five certificates. Active policy rows link to Create COI for people who may compose certificates.
- Needs customer assignment lists policies without a customer, opens individual or grouped assignment forms, and requires a valid servicing person and explicit assignment action before removing the item from the queue.
- Policy detail has a Cancellation card: staff with write access cancel with a reason grouped by who canceled (insured or carrier), an effective date, and a required comment, and reinstate a canceled policy with a date and a required comment. Every step is an append-only event with history; validation keeps input (422) and a stale version reloads (409).
- Pending cancellations lists policies with a cancellation request letter that are not canceled, with Cancel policy and Not canceling (required comment) actions. It is a watch list, not a status.
- Reports show available export choices and estimates. Expiring policies and additional-interest reports can return directly; customer directory, full policy database, and search-results reports create tracked jobs. Job pages expose status, cancel, retry for failed/cancelled work, and private artifact download.

## Routes and interactions

| Trigger | Route group | Result | Failure behavior |
|---|---|---|---|
| Browse/filter policies | `GET /database/policies` | Paginated policy table | Invalid filter/page returns validation feedback |
| Open policy | `GET /database/policies/{policy_id}` | Detail page | Missing or unauthorized policy returns not found/forbidden |
| Edit a section | `GET /database/policies/{policy_id}/{section}/edit`, then `POST /database/policies/{policy_id}` (details) or `/{section}` | Editor, then the section's read view (details also refresh the page hero) | Field errors (422) and stale-version conflicts (409) keep the editor with the submitted values |
| Close a section editor | `GET /database/policies/{policy_id}/{section}` | The section's read view; without HTMX, a redirect to the detail page | Missing policy returns not found |
| View history | `GET /database/policies/{policy_id}/history` | Timeline and change detail | Missing policy returns not found |
| Delete policy | `GET/POST /database/policies/{policy_id}/delete` | Confirm then audited delete | Missing confirmation or dependency/conflict leaves record intact |
| Browse customers | `GET /database/customers*` | Paginated filtered results/detail | Invalid page or missing customer is reported |
| Repair customer identity | `POST /database/customers/{customer_id}/personal-name` or `/entities` | Updated detail fragment | Version conflict/validation preserves the form |
| Resolve assignment | `GET/POST /database/needs-customer-assignment*` | Queue item/group resolved | Invalid person/account or stale assignment keeps item visible |
| Cancel or reinstate | `POST /database/policies/{id}/cancel`, `/reinstate` | Status and history updated; admins and the sales manager notified | Missing reason, date, or comment returns 422 with input kept; stale version returns 409 |
| Pending cancellations | `GET /database/pending-cancellations`, `POST .../{id}/dismiss` | Watch list; dismissal needs a comment | Missing comment returns 422 with the text kept |
| Estimate/export report | `GET/POST /database/reports/*` | Immediate file or tracked job | Size, input, or provider errors show an actionable result |
| Manage report job | `GET/POST /database/report-jobs/{job_uuid}*` | Status, cancel, retry, or download | Unauthorized/expired artifact returns not found |

## Data, validation, and security

Portfolio, customer, history, report, and policy update services own canonical values and tenant scoping. Every route enforces capability server-side; mutations use CSRF and expected version/idempotency controls where provided. Exports are private and audited. Policy numbers, names, addresses, and document data are not logged as raw values. Large lists and audit/report results are server-paginated; current templates render tables with labeled mobile cells and do not use client-side virtualization.

The workspace uses labeled filters, table headers and result counts, visible focus, keyboard-operable actions, linked validation errors, and confirmation text that describes deletion impact. Responsive tables retain every required field through labeled row cells.

## Dependencies

Uses FC-01 for shared policy search and FC-02 for edit/history/delete. Create COI is the policy handoff documented by PC-05. Report job status and artifact access remain actor-scoped and server-authoritative.
