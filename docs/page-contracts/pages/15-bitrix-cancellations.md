# Bitrix Cancellations contract

| Field | Value |
|---|---|
| Contract ID | `PC-15` |
| Surface type | Admin integration workspace |
| Route or entry point | `/admin/bitrix-cancellations`, `/admin/bitrix-cancellations/preview`, `/admin/bitrix-cancellations/apply` |
| Roles | Admin with `BITRIX_MANAGE` |
| Current state | Available when server Bitrix configuration is present |
| Backend sources | `web/routes/bitrix_cancellations.py`, `web/presenters/bitrix_cancellations.py`, `integrations/bitrix/cancellation_import.py`, `core/application/bitrix_preview_store.py` |

## Goal and boundaries

Bring in policies canceled in Bitrix. Preview reads every deal in Bitrix's canceled stages (stages with Bitrix meaning "apology" named canceled), matches each to a policy here by the premium sync's normalized policy number rule or the policy's deal link, and writes nothing. Reasons come only from Bitrix's "Canceled Reason" dropdown or from the admin; the Bitrix free text is shown and becomes the comment, never parsed into a reason. Bitrix is never written to.

This page is one tab of the admin **Bitrix** area (one sidebar entry, `/admin/bitrix` opens the first tab): *Sync & premiums* (PC-06), *Contacts* (PC-13), and *Cancellations* (PC-15). Every tab shares one header with the Bitrix connection status, the last sync run, and **Sync now**, because Contacts and Cancellations read the deal links the sync writes. The sidebar entry stays current on every tab.

## Current behavior

- Rows are grouped: Ready (dropdown reason set), Needs a reason (admin picks; rows left without one are skipped), Needs review with a plain reason (several local policies share the number, the policy is linked to another deal, no cancellation date, or the date is outside the policy's term), and Already canceled.
- Apply requires the confirmation checkbox and the current preview token; each policy is canceled through the same service as a manual cancellation, with source Bitrix, the Bitrix date, the Bitrix deal id and text, and a deterministic key, so a second apply changes nothing. A policy that changed after the preview is skipped and listed. Admins and the sales manager are notified.

## Routes and interactions

| Trigger | Route | Result | Failure behavior |
|---|---|---|---|
| Open page | `GET /admin/bitrix-cancellations` | Full page with the stored preview, if any | Missing configuration disables Preview |
| Preview | `POST /admin/bitrix-cancellations/preview` | Stored preview and workspace fragment | Provider error returns 500 with the form intact; an incomplete listing is flagged |
| Apply | `POST /admin/bitrix-cancellations/apply` | Summary with skipped policies | Missing confirmation returns 422 keeping chosen reasons and comments; stale or expired token returns 409 |

## Data, security, and accessibility

All routes require `BITRIX_MANAGE`; CSRF protects posts. The webhook URL is never rendered. Audit metadata carries codes and dates only; comments stay on the policy. Native forms opted out of boosting; each reason select and comment box has a label naming its policy.

## Dependencies

Uses PC-01, PC-04 (policy cancellation), PC-06 (premium sync rule), and PC-14 (notifications).
