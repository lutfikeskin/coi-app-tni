# Audit Log contract

| Field | Value |
|---|---|
| Contract ID | `PC-08` |
| Surface type | Admin compliance page |
| Route or entry point | Conceptual `/admin/audit` |
| Roles | Admin |
| Migration wave | 1 |
| Status | Baselined |
| Backend sources | `views/audit_log.py`, `core/audit.py`, `core/application/audit_telemetry_support.py` |

## Goal and boundaries

Allow administrators to find and export attributable user/business actions with outcome and object context. The audit log is distinct from operational telemetry and follows the backend audit retention policy.

## Parity baseline

Admin-only access; filters for user, action, outcome, and object type; date/time context; 100-row pagination; table results; Previous/Next; and export with an audit event. Query/export failures must not expose sensitive metadata.

## Server-rendered UX improvements

Use URL-backed filters/page, a date-range control, stable event detail disclosure, direct object links when authorized, and server-generated export jobs for large ranges. Keep the table dense and do not convert it to decorative cards.

## Information architecture and visual elements

Header and retention note; filter bar; result count; audit table; pagination; export action; optional event detail drawer. Reusable candidates: `AuditFilters`, `AuditTable`, `Pagination`, `EventDetail`, `ExportAction`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Change filter/page | Admin | URL/results update | Audit query | Retain filters and show retry |
| Open event | Event visible | Sanitized metadata detail | Read query | Missing/retained-out event shows clear state |
| Export | Valid filters | Download/export job | Record export audit once | No duplicate audit on retry/render; failure is retryable |
| Open object | Authorized resolvable object | Navigate to detail | Read | Hide/disable when object unavailable or unauthorized |

## User flows

Primary: filter by actor/action/outcome → inspect event → export evidence. Alternatives: no matches; retention removed older rows; event object deleted; export too large; forbidden direct link.

## State model

Loading, empty, results, query error, stale page after deletion/retention, export preparing/ready/expired/failed, and forbidden. Changing filters resets page. Sanitized event detail never shows arbitrary raw secret-bearing values.

## Data and validation

Display timestamp, actor, action, outcome, object type/id, and allowlisted metadata. Backend owns filtering, sanitization, retention, and export content. Validate filters against available options and paginate/sort server-side with deterministic ordering.

## Backend and HTTP trace

- Services: `AppRuntime.audit()` query/filter/export recording.
- Capabilities: filter options; paginated audit query; sanitized event detail; prepared export/download.
- Export audit is emitted once through the application service after a successful user-visible export action.

## Security, audit, telemetry, and performance

Admin-only endpoints and scoped object links. Never expose credentials, tokens, document bodies, or unsanitized metadata. Audit exports; ordinary reads need not self-audit. Query indexed columns, cap export ranges, and prepare large downloads asynchronously.

## Accessibility and responsive behavior

Filters have labels and an accessible applied-filter summary. Table headers identify columns; outcome is text plus color. Pagination announces current page/result count. Event drawer traps/restores focus. Narrow layouts preserve all fields through row detail, not omission.

## Acceptance criteria and parity checklist

- [ ] Admin guard, four filter families, pagination, results, and export are covered.
- [ ] Filters/page are deep-linkable and deterministic.
- [ ] Metadata is sanitized server-side.
- [ ] Export creates exactly one audit record per completed action.
- [ ] Retention and deleted-object states are clear.
- [ ] Dense table information remains accessible on mobile.

## Dependencies, sources, and decisions

Depends on PC-01 and PC-09 retention controls. Exact export threshold and event-detail link policy await API design.
