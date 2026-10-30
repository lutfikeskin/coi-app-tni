# Create No Loss Statement contract

| Field | Value |
|---|---|
| Contract ID | `PC-10` |
| Surface type | Document composition and PDF preview page |
| Route or entry point | `/no-loss/create` |
| Roles | Operator and admin with `NO_LOSS_COMPOSE` |
| Current state | Available in the web application |
| Backend sources | `web/routes/no_loss.py`, `web/presenters/no_loss.py`, `modules/no_loss/generator.py` |

## Goal and boundaries

Create a Statement of No Loss from a selected policy, optionally applying a cancellation date, preview the generated PDF, and download it. The server loads the policy and constructs the document; the browser does not build PDF data or retain the artifact.

## Current behavior

- Open the page with an optional `policy_id` or search policies with a bounded ten-result search.
- A selected policy supplies the insured, policy, carrier, and address values. The form can edit those displayed values before preview.
- Toggle removal and enter a cancellation date in `YYYY-MM-DD` format when applicable.
- Opening the page (or selecting a policy) only reads: the preview panel waits with a Preview button. Choosing Preview, or editing a field afterwards, posts the form with its CSRF token.
- Preview generates a private PDF artifact and displays it inline when PDF.js is available, with a browser download fallback.
- Download records `no_loss.downloaded` and a document issuance, then returns a private, no-store PDF response. Because that GET writes, a request another site started (`Sec-Fetch-Site` other than `same-origin`/`none`, or a foreign `Origin`/`Referer` when the header is absent) is refused with 403 `csrf.cross_site_navigation` before anything is recorded.

## Routes and interactions

| Trigger | Route | Result | Failure behavior |
|---|---|---|---|
| Open page | `GET /no-loss/create` | Workspace with policy/search and an empty preview panel; never generates | Missing policy shows an actionable notice |
| Search | `GET /no-loss/create/search` | HTMX result fragment with up to ten policies | Empty result state remains in the workspace |
| Select policy | `POST /no-loss/create/select-policy` | Redirect or HTMX workspace update with policy context | Invalid or missing policy is reported |
| Preview | `POST /no-loss/create/preview` (Preview button, then field edits) | Generated PDF preview panel | Missing required insured name/policy number, invalid date, or generator error preserves the form and shows errors |
| View artifact | `GET /no-loss/create/artifact/{key}` | Inline PDF | Expired or unknown key returns not found |
| Download | `GET /no-loss/create/artifact/{key}/download` | PDF attachment | Missing policy or artifact, or a cross-site start, returns an error without issuance |

## Data, security, and accessibility

Policy access and every mutation use server capability checks and request context. CSRF protects form posts; artifact responses are private and `no-store`. Audit metadata contains event type, policy association, correlation id, and byte count, never PDF bytes or provider secrets. Use labeled fields, field-level errors, status announcements, a semantic heading, and a download alternative to the inline preview. The form and preview stack without horizontal scrolling on narrow screens.

## Dependencies

Uses the shared policy search and the server-side COI policy context. The artifact store owns preview lifetime; the document issuance and audit services own durable records.
