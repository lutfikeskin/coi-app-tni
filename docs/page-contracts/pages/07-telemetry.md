# Telemetry contract

| Field | Value |
|---|---|
| Contract ID | `PC-07` |
| Surface type | Admin observability page |
| Route or entry point | Conceptual `/admin/telemetry` |
| Roles | Admin |
| Migration wave | 1 |
| Status | Approved |
| Backend sources | `views/telemetry.py`, `core/application/telemetry_queries.py`, `core/telemetry.py` |

## Goal and boundaries

Help administrators understand application health, extraction outcomes, COI production, LLM usage, incidents, and recent operational events over a selected range. This is operational telemetry, not the immutable user audit trail in PC-08.

## Parity baseline

Provide range selection; health label/note; core success/failure/volume/latency metrics; extraction outcomes; COI production; LLM usage by type; recent incidents; event summary; and expandable raw recent events/usage. Use clear empty states and 90-day retention semantics.

## Server-rendered UX improvements

Use shareable range/filter URLs, independent chart/table states, last-refreshed information, and drill-down from metrics to filtered incidents/events. Do not invent metrics or imply model confidence is verified quality.

## Information architecture and visual elements

Header with range/refresh; health summary; metric strip; extraction and COI regions; LLM usage; incident table; event summary; raw-data disclosure. Reusable candidates: `DateRangeSelect`, `HealthBanner`, `MetricSummary`, `OutcomeChart`, `IncidentTable`, `EventTable`, `DataFreshness`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Change range | Admin | All regions refresh | Read query | Section/page error with retained selection |
| Refresh | Range valid | Latest snapshot/time | Read query | Keep previous data marked stale |
| Select metric/drill-down | Supporting dimension exists | Filter incident/event detail | Read query | Empty explanation if no underlying rows |
| Expand raw data | Summary loaded | Paginated recent rows | Read query | Never fetch unbounded history |

## User flows

Primary: choose range → assess health → inspect anomalies → drill into incidents/events. Alternatives: no activity; one panel fails; stale snapshot; retention means older data is unavailable.

## State model

Initial/loading, healthy/warning/error, empty, section error, stale snapshot, forbidden, and retention-limited states. Range changes cancel obsolete requests. Raw tables paginate and do not block summary rendering.

## Data and validation

Display only metrics and DTOs defined by telemetry queries. Backend owns calculation, retention, timestamps, costs, and health classification. Validate allowed ranges server-side; render consistent timezone and units.

## Backend and HTTP trace

- Services: `AppRuntime.telemetry_queries()` and usage query capabilities.
- Capabilities: telemetry dashboard summary by range; extraction/COI/LLM breakdowns; incidents; event and usage pages.
- No mutation is required from this page; retention mutation belongs to PC-09.

## Security, audit, telemetry, and performance

Admin authorization; sanitize metadata and never expose secrets/document content. Viewing telemetry does not create user audit noise. Monitor telemetry-query latency/failure separately to avoid recursive event storms. Aggregate server-side and paginate raw rows.

## Accessibility and responsive behavior

Charts require equivalent tables/text summaries and non-color cues. Metric labels include units and period. Tables are keyboard navigable; health changes are announced on explicit refresh. Mobile stacks summaries and uses horizontal-safe detail patterns.

## Acceptance criteria and parity checklist

- [ ] Health, metrics, extraction, COI, LLM, incidents, summary, and raw rows are represented.
- [ ] Empty, stale, error, and retention-limited states are distinct.
- [ ] Calculations and health classifications remain backend-owned.
- [ ] Raw datasets are paginated.
- [ ] Charts have accessible equivalents.
- [ ] Audit Log remains a separate concept.

## Dependencies, sources, and decisions

Depends on PC-01 and PC-09 for retention actions. Telemetry uses the approved compact document-surface layout, text-backed status states, and sequential policy-blue magnitude styling. It continues to avoid new client-rendered chart types.
