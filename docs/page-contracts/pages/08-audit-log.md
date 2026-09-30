# Audit Log contract

| Field | Value |
|---|---|
| Contract ID | `PC-08` |
| Surface type | Admin audit page |
| Route or entry point | `/admin/audit-log`, `/admin/audit-log/export` |
| Roles | Admin with `AUDIT_READ`; export also requires `AUDIT_EXPORT` |
| Current state | Available in the web application |
| Backend sources | `web/routes/audit.py`, `web/presenters/audit.py`, `core/audit.py` |

## Goal and boundaries

Find attributable user and business events, filter them, and export a sanitized CSV. The page reads the audit service and does not alter audit records; telemetry remains separate in PC-07.

## Current behavior

- `GET /admin/audit-log` accepts start/end dates, actor email, action, category, outcome, object type, and page. The server validates filter options and returns up to 100 rows per page.
- A normal request renders the full page and shell. An HTMX request returns the results fragment and updates the URL with the filter/page state; the fragment also refreshes the header's export link out of band so it keeps the current filters.
- Each row opens a detail panel with everything the event stores: the time to the second, actor role, correlation id, event id, object type and id, changed field names, and the sanitized metadata as labelled values. Policy rows link to the policy and, in the panel, to its History, which holds the before and after values. The audit log does not record IP addresses or field values.
- `GET /admin/audit-log/export` applies the same filters, requires `AUDIT_EXPORT`, returns a sanitized CSV with private no-store headers, and records one export event after successful generation.
- Invalid dates, unsupported filters, unavailable pages, and service errors return validation/error feedback without exposing raw metadata.

## Data, security, and accessibility

The audit service owns filtering, deterministic ordering, retention, metadata sanitization, and export content. Server-side capability checks protect both page and export. Credentials, tokens, document bodies, and unsanitized metadata never reach the template or logs. Use labeled filters, date format guidance, table headers, result counts, text outcomes, keyboard-operable pagination and detail toggles (a button with `aria-expanded`), and a table that scrolls sideways on narrow screens.

## Dependencies

Uses PC-01 for the shell. Audit retention actions are in PC-09; operational metrics are in PC-07.
