# Bitrix Premiums contract

| Field | Value |
|---|---|
| Contract ID | `PC-06` |
| Surface type | Admin integration workspace |
| Route or entry point | Conceptual `/admin/bitrix-premiums` |
| Roles | Admin |
| Migration wave | 2 |
| Status | Approved |
| Backend sources | `views/bitrix_premiums.py`, `views/bitrix_premiums_support.py`, `core/application/bitrix_sync.py`, `integrations/bitrix/*` |

## Goal and boundaries

Preview Bitrix premium matches, review eligibility/status, export the preview, apply confirmed premium updates, and inspect/run synchronization. The page does not implement Bitrix transport, matching, premium protection, or job ownership rules.

## Parity baseline

Support configured or admin-supplied webhook source, status filter, sold/AOR versus all-stage fetch, changed-only versus all-premium preview, configuration guidance, preview table, CSV export, confirmation-gated apply, latest auto-sync summary, scheduler configuration state, and manual Sync now. Protected manual/extraction premiums remain protected according to backend rules.

## Server-rendered UX improvements

Separate provider configuration status, preview criteria, match results, and sync history. Treat fetch/apply/sync as tracked operations with timestamps, counts, retryable failures, and explicit stale-preview invalidation before apply.

## Information architecture and visual elements

Admin header and provider health; preview criteria; primary fetch action; status summary; data table with match/update reason; export/apply action bar; auto-sync status/history. Reusable candidates: `IntegrationStatus`, `PreviewFilters`, `MatchTable`, `ConfirmationPanel`, `SyncRunSummary`, `JobStatus`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Fetch preview | Provider configured | Results and counts | Provider read plus persisted snapshot as backend defines | Preserve criteria; show provider/config error |
| Filter results | Preview loaded | Visible rows/count change | Server query or bounded client filter | No data mutation |
| Export preview | Results loaded | CSV download | Auditable export if service defines | Preserve preview on failure |
| Apply updates | Eligible preview + confirmation | Per-row applied/skipped results | Idempotent premium import/audit | No apply without confirmation; partial result explicit |
| Sync now | Admin + provider configured | Tracked sync run | Bitrix sync service/job record | Active-run/config/provider failures are explicit |

## User flows

Primary: verify provider → choose criteria → fetch preview → inspect changed/eligible rows → confirm apply → review result. Alternatives: export-only, protected rows skipped, duplicate/review match, provider unavailable, no sold stages, active sync, and partial import failure.

## State model

Unconfigured, ready, fetching, preview empty/loaded/stale/failed, confirmation required, applying, partially applied, complete, scheduler disabled, sync running/succeeded/failed/stale. Applying from a stale preview requires refresh or server revalidation.

## Data and validation

Display Bitrix deal/policy identifiers, stages, premium values, match status/reason, eligibility, source protection, and run summaries. Backend owns policy-number normalization, matching, premium source protection, transactionality, and job reconciliation. Paginate large previews.

## Backend and HTTP trace

- Services/adapters: Bitrix client, `AppRuntime.bitrix_premium_import()`, `AppRuntime.bitrix_sync()`.
- Capabilities: configuration/health; create/read preview; export; confirm/apply by stable preview id; latest/list/start sync run.
- Provider secrets remain server-side; admin-supplied transient configuration must never be logged or returned.

## Security, audit, telemetry, and performance

Admin authorization on every endpoint. Audit import/export/sync actions and affected/skipped counts without secrets. Telemetry records provider latency/errors and job outcomes. Bound provider page traversal, preview size, and concurrent sync; reject overlapping jobs according to service rules.

## Accessibility and responsive behavior

Table status is text plus color; filters and confirmations are labeled; progress and completion are announced. Provide row detail at narrow widths rather than dropping match rationale. Focus confirmation heading and restore focus after cancellation.

## Acceptance criteria and parity checklist

- [x] (2026-07-15) Configuration, preview modes, filters, export, apply confirmation, and sync are covered on web (session-scoped preview; no session webhook paste).
- [x] (2026-07-15) Sync status + Sync now on `/admin/bitrix-premiums` (`BITRIX_MANAGE`, CSRF, HTMX/full-page, active-run guard).
- [x] (2026-07-15) Preview fetch, filtered results, CSV export, and confirm-gated apply use backend matching/protection; client cannot bypass protected premiums.
- [x] (2026-07-15) Stale/missing preview token blocks apply and requires re-fetch (process-local TTL store).
- [x] (2026-07-15) Provider webhook secrets never enter rendered Bitrix HTML (configured boolean only).
- [ ] Large previews paginate and retain match rationale.
- [x] (2026-07-15) Import/sync apply through existing audited import/sync services; durable preview job model remains open.

## Dependencies, sources, and decisions

Depends on PC-01 and backend Bitrix adapters. Exact secret-management UI is outside this page contract; final table density awaits concept approval. Web omits session webhook paste and requires `BITRIX_WEBHOOK_URL` from secrets/env. Preview storage is process-local until durable PC-06 preview ids land.
