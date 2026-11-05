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

- The page accepts one of the backend `RANGE_OPTIONS` values, chosen with the time range buttons in the header, and defaults to `Last 30 days`.
- The server query returns health, summary metrics, extraction outcomes, COI outcomes, LLM usage, incidents, event summaries, and paginated event and usage rows. The status card shows health, the four key metrics and four supporting metrics with their change against the previous period.
- Operational detail shows one table at a time, chosen by `?tab=summary|events|usage` (an unknown tab shows the summary): Event summary, Raw app events or Raw LLM usage, the raw lists with Previous/Next controls. Range, tab and page stay in the URL.
- Invalid range values return application validation feedback. A partial HTMX request receives `fragments/telemetry_content.html`, or only `fragments/telemetry_detail.html` when it targets the detail card (tabs and paging); both refresh the header's range and Refresh links out of band. A normal request receives the shell and full page.
- The retention note shows the configured retention period. Old events are removed by the cleanup in PC-09, not on a schedule, so All time covers events not yet cleared.
- Retention and cleanup are administered from PC-09. Telemetry does not mutate records.

## Data, security, and accessibility

Telemetry queries calculate metrics, health, retention, timestamps, costs, and pagination server-side. Admin capability checks protect the page; metadata is sanitized and raw policy documents, provider responses, credentials, and tokens are not exposed. Use headings, a labeled range control whose links carry the full range name for screen readers, text summaries for every metric, paginated tables, and status text that does not rely on color. HTMX updates preserve the selected range in the URL.

## Dependencies

Uses PC-01 for the shell and the telemetry query service for the current snapshot. PC-08 owns attributable user/business events.
