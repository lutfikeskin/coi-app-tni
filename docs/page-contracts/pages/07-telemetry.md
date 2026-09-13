# Telemetry contract

| Field | Value |
|---|---|
| Contract ID | `PC-07` |
| Surface type | Admin observability page |
| Route or entry point | `GET /admin/telemetry` |
| Roles | Admin with `TELEMETRY_READ` |
| Current state | Available in the web application |
| Backend sources | `web/routes/telemetry.py`, `web/presenters/telemetry.py`, `core/application/telemetry_queries.py`, `core/telemetry.py` |

## Goal and boundaries

Show operational health and usage metrics for a selected supported range. Telemetry is operational data and remains separate from the immutable audit log in PC-08.

## Current behavior

- The page accepts one of the backend `RANGE_OPTIONS` values and defaults to `Last 30 days`.
- The server query returns health, summary metrics, extraction outcomes, COI outcomes, LLM usage, incidents, event summaries, and paginated event and usage rows. The template renders those sections and Previous/Next controls for each raw list.
- Invalid range values return application validation feedback. A partial HTMX request receives only `fragments/telemetry_content.html`; a normal request receives the shell and full page.
- Retention and cleanup are administered from PC-09. Telemetry does not mutate records.

## Data, security, and accessibility

Telemetry queries calculate metrics, health, retention, timestamps, costs, and pagination server-side. Admin capability checks protect the page; metadata is sanitized and raw policy documents, provider responses, credentials, and tokens are not exposed. Use headings, labeled range control, text summaries for every metric, paginated tables, and status text that does not rely on color. HTMX updates preserve the selected range in the URL.

## Dependencies

Uses PC-01 for the shell and the telemetry query service for the current snapshot. PC-08 owns attributable user/business events.
