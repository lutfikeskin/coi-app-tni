# Policy edit, history, and deletion flow contract

| Field | Value |
|---|---|
| Contract ID | `FC-02` |
| Surface type | Shared policy mutation and history flow |
| Route or entry point | Database policy detail/edit/history routes |
| Roles | Operator and admin with the relevant policy capability |
| Current state | Used by Database routes |
| Backend sources | `web/routes/database.py`, `web/presenters/database.py`, `web/presenters/history_display.py`, `core/application/portfolio.py`, `core/application/policy_review.py`, `core/history_service.py` |

## Goal and boundaries

Edit policy scalar and collection data, inspect historical changes, and delete a policy with explicit impact. Canonical normalization, validation, history, recency, and customer cleanup remain server-owned.

## Current behavior

- Policy detail is read at `GET /database/policies/{policy_id}`, which renders the editors for details, vehicles, drivers, coverages, and interests inline. Each section saves through its own POST route; delete confirmation has its own GET/POST pair.
- Editors submit CSRF and the current policy version. Successful changes return refreshed canonical detail/history; invalid values or version conflicts return the editor with submitted values.
- `GET /database/policies/{policy_id}/history` renders history timeline/change detail. An unchanged save does not create a new historical revision.
- `GET/POST /database/policies/{policy_id}/delete` shows and processes explicit confirmation. The backend reports whether an extraction-only customer profile is removed or a linked profile is retained.

## Interactions and states

| Trigger | Result | Failure behavior |
|---|---|---|
| Enter editor | Current values and version token | Missing/unauthorized policy is rejected |
| Submit valid edit | Canonical refreshed section/detail and history outcome | Validation/version conflict preserves entered values |
| View history | Timeline and sanitized changes | Missing policy/history returns clear state |
| Confirm delete | Policy removed and list notice explains cleanup | Missing confirmation or conflict leaves policy intact |

The flow covers read, edit, dirty/validation, conflict, no-op, saved, history-empty, delete-confirming, deleted, and failure states. The current routes do not implement autosave; authoritative edits occur on explicit POST.

## Data, security, and accessibility

Policy update/delete services own field and collection validation, diff/history creation, optimistic version checks, and cleanup. Capability and tenant checks happen server-side; forms use CSRF and reject mass-assignment fields. Audit records include action/outcome and sanitized changed-field metadata. Forms group fields semantically, link summary and row errors, communicate changes with text, and keep delete impact in the confirmation surface.

## Dependencies

Entered from PC-02 or PC-04 and uses FC-01 for policy context. Database detail owns the resulting current projection; history remains immutable backend data.
