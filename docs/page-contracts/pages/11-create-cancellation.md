# Create Cancellation contract

| Field | Value |
|---|---|
| Contract ID | `PC-11` |
| Surface type | Document composition and PDF preview page |
| Route or entry point | `/cancellation/create` |
| Roles | Operator and admin with `CANCELLATION_COMPOSE` |
| Current state | Available in the web application |
| Backend sources | `web/routes/cancellation.py`, `web/presenters/cancellation.py`, `modules/cancellation/generator.py` |

## Goal and boundaries

Create a Cancellation Request from a selected policy, review the generated PDF, and download it. The server owns policy lookup, default account and agency values, PDF generation, audit, and issuance.

## Current behavior

- Open with an optional `policy_id`; the page also supports bounded policy search and selection.
- The selected policy supplies insured and policy context. The form collects cancellation date and the available cancellation/account fields exposed by the presenter.
- Preview validates the policy and date, stores a private PDF artifact, and renders inline preview/download actions.
- Download records the cancellation document event and issuance and returns a private, no-store PDF attachment.

## Routes and interactions

| Trigger | Route | Result | Failure behavior |
|---|---|---|---|
| Open page | `GET /cancellation/create` | Workspace with selection and preview | Missing policy shows a notice |
| Search | `GET /cancellation/create/search` | HTMX policy results | Empty result state remains visible |
| Select policy | `POST /cancellation/create/select-policy` | Redirect or HTMX workspace update | Invalid or missing policy is reported |
| Preview | `POST /cancellation/create/preview` | Generated PDF preview | Invalid date, missing required data, or generator error preserves input and shows errors |
| View artifact | `GET /cancellation/create/artifact/{key}` | Inline PDF | Expired or unknown key returns not found |
| Download | `GET /cancellation/create/artifact/{key}/download` | PDF attachment | Missing policy or artifact returns an error without issuance |

## Data, security, and accessibility

Capability checks and tenant-scoped policy access are server-side. CSRF protects form posts. Artifact responses use private cache headers and `nosniff`; audit records contain sanitized metadata and no PDF contents. Label date and account fields, associate errors with controls, announce preview failures, and keep the download path available when inline PDF support is unavailable. The workspace remains usable at narrow widths.

## Dependencies

Uses shared policy search and policy context services. Artifact lifetime, audit, and document issuance remain server-owned.
