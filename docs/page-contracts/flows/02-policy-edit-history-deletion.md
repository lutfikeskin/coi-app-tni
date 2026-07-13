# Policy edit, history, and deletion flow contract

| Field | Value |
|---|---|
| Contract ID | `FC-02` |
| Surface type | Shared mutation flow |
| Route or entry point | Database detail/edit; Dashboard handoff |
| Roles | Operator/admin according to backend permission policy |
| Migration wave | 2 |
| Status | Baselined |
| Backend sources | `views/edit_dialog.py`, `views/policy_update_diff_display.py`, `core/application/portfolio.py`, `core/application/policy_review.py`, `core/history_service.py` |

## Goal and boundaries

Safely edit policy details and collections, inspect history, and delete a policy with understood impact. The presentation layer does not recalculate canonical coverage/limits, collection signatures, history diffs, recency, or customer cleanup.

## Parity baseline

Edit Details, Coverages, Vehicles, Drivers, Additional Interests, and Changes Timeline. Save through backend services with normalization and history. Show related data and user-visible diffs. Delete only through a danger-zone confirmation and return cleanup/result information.

## Server-rendered UX improvements

Separate read and edit modes, use conflict-safe version tokens, preserve a draft through recoverable failures, provide a review-changes step for material mutations, and use a dedicated history panel/page instead of nested expanders.

## Information architecture and visual elements

Policy context/header; section navigation; structured forms/editable tables; validation summary; change preview; save/cancel actions; history timeline; delete danger zone. Reusable candidates: `PolicyEditor`, `CollectionEditor`, `ChangePreview`, `HistoryTimeline`, `ConflictBanner`, `DeleteConfirmation`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Enter edit | Current detail loaded | Editable draft | None | Missing/forbidden policy blocks edit |
| Save section/all | Valid draft + current version | Updated detail/history | Policy persistence/history/audit mutation | Field errors or version conflict preserve draft |
| Cancel/leave | Dirty draft | Confirm discard or remain | None | Never silently discard |
| View history/version | Policy exists | Show event metadata and changes | Read history | Retained/missing history has clear state |
| Delete | Strong confirmation + permission | Remove policy and navigate | Audited delete/customer cleanup | Dependency/conflict leaves policy intact |

## User flows

Primary: inspect policy → edit section → validate → review changes → save → refreshed detail/history. Alternatives: no-op save, conflict with newer edit, invalid collection row, network retry, cancel dirty draft, inspect history, delete and clean orphan customer where backend decides.

## State model

Read loading/error/stale; edit clean/dirty/validating/invalid/saving/saved; no-op; conflict; history loading/empty; deletion confirming/deleting/deleted/failed. A conflict compares latest server version and user draft; never overwrite silently.

## Data and validation

Collect policy scalar fields and coverage/vehicle/driver/interest collections. Backend owns normalization, NAIC/VIN/year/GVW rules, coverage ontology, GL projections, diff computation, history, recency, identity/customer cleanup, and permissions. Use stable row ids where available.

## Backend and HTTP trace

- Services: portfolio update/delete capabilities, policy review/normalization, history and collection comparison.
- Capabilities: detail with version token; validate/update; computed change preview; paginated history; delete impact preview; confirmed delete.
- Mutations require idempotency/version preconditions and return canonical refreshed DTOs.

## Security, audit, telemetry, and performance

Authorize field/operation access server-side and prevent mass assignment. Audit material saves and deletes with changed-field names, not sensitive values. Do not treat unchanged save as verified ground truth. Paginate history and large collections; validate server-side in one bounded request.

## Accessibility and responsive behavior

Forms use semantic groups, row-level and summary errors, keyboard table editing, and predictable save focus. Change preview communicates additions/removals/modifications with text, not color. Delete confirmation describes policy/customer impact. Narrow screens use section pages/drawers without dropping fields.

## Acceptance criteria and parity checklist

- [ ] All six current edit/history sections are covered.
- [ ] Canonical normalization/diff/history rules remain backend-owned.
- [ ] Dirty leave, validation, no-op, conflict, retry, and delete states are testable.
- [ ] Saves and deletes are audited without sensitive values.
- [ ] Unchanged saves are not treated as human verification.
- [ ] Deletion impact is previewed and confirmed.

## Dependencies, sources, and decisions

Entered from PC-02/PC-04 and may use FC-01. Exact autosave policy defaults to none for authoritative policy mutations until explicitly approved.
