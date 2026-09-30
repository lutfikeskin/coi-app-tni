# Bitrix Contacts contract

| Field | Value |
|---|---|
| Contract ID | `PC-13` |
| Surface type | Admin integration workspace |
| Route or entry point | `/admin/bitrix-contacts`, `/admin/bitrix-contacts/preview`, `/admin/bitrix-contacts/apply` |
| Roles | Admin with `BITRIX_MANAGE` |
| Current state | Available when server Bitrix configuration is present |
| Backend sources | `web/routes/bitrix_contacts.py`, `web/presenters/bitrix_contacts.py`, `integrations/bitrix/contact_import.py`, `core/application/bitrix_preview_store.py` |

## Goal and boundaries

Bring the contact person on each policy's linked Bitrix deal in as the policy's servicing contact, with that contact's phones and emails. The page previews what would happen for every policy, then applies ready rows after explicit confirmation. Identity is chosen by Bitrix contact ID only; names never select an existing person. Deal links come from the Bitrix premium sync (PC-06).

This page is one tab of the admin **Bitrix** area (one sidebar entry, `/admin/bitrix` opens the first tab): *Sync & premiums* (PC-06), *Contacts* (PC-13), and *Cancellations* (PC-15). Every tab shares one header with the Bitrix connection status, the last sync run, and **Sync now**, because Contacts and Cancellations read the deal links the sync writes. The sidebar entry stays current on every tab.

## Current behavior

- Preview reads local policies, closes the database transaction, then reads the linked deals' contacts from Bitrix. It writes nothing and stores a session-scoped preview for 30 minutes.
- Rows are grouped: new contact, existing contact, refresh details, attach to current contact (opt-in per row or all), conflict, needs review with a plain reason, and no Bitrix deal (shown in a shorter panel that scrolls, since it can be long).
- Apply requires the confirmation checkbox and the current preview token. It never reassigns a policy that already has a servicing contact and never changes phones or emails from other sources. A policy that changed after the preview is skipped and listed.
- Unassigned policies that were not applied stay in the Needs assignment queue (PC-04).

## Routes and interactions

| Trigger | Route | Result | Failure behavior |
|---|---|---|---|
| Open page | `GET /admin/bitrix-contacts` | Full page with the stored preview, if any | Missing configuration disables Preview and says so |
| Preview | `POST /admin/bitrix-contacts/preview` | Stored preview and workspace fragment | Provider error returns 500 with the form intact; partial reads mark affected rows `lookup_failed` |
| Apply | `POST /admin/bitrix-contacts/apply` | Applied summary with skipped policies | Missing confirmation returns 422 keeping the preview and ticked rows; stale or expired token returns 409 |

## Data, security, and accessibility

All routes require `BITRIX_MANAGE`; CSRF protects posts. The webhook URL is never rendered. Audit events and telemetry carry a hashed Bitrix contact reference and counts only, never names, phones, or emails. Forms are native, opted out of boosting, and swap only the workspace fragment for HTMX requests. Tables have captions, rows keep data labels for narrow screens, and every checkbox has a text label.

## Dependencies

Uses PC-01, PC-06 for deal links, and PC-04 for the Needs assignment queue. Preview storage is server-side and session scoped (Redis when configured).
