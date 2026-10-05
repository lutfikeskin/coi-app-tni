# Bitrix Premiums contract

| Field | Value |
|---|---|
| Contract ID | `PC-06` |
| Surface type | Admin integration workspace |
| Route or entry point | `/admin/bitrix` (redirects here), `/admin/bitrix-premiums`, `/admin/bitrix-premiums/sync`, `/admin/bitrix-premiums/preview`, `/admin/bitrix-premiums/export.csv`, `/admin/bitrix-premiums/apply` |
| Roles | Admin with `BITRIX_MANAGE` |
| Current state | Available when server Bitrix configuration is present |
| Backend sources | `web/routes/bitrix.py`, `web/presenters/bitrix.py`, `core/application/bitrix_sync.py`, `core/application/bitrix_preview_store.py`, `integrations/bitrix/preview_support.py` |

## Goal and boundaries

Fetch Bitrix premium matches, inspect eligibility and changed rows, export the current preview, apply confirmed updates, and run or inspect synchronization. Bitrix transport, matching, premium protection, and transaction rules remain backend-owned.

This page is one tab of the admin **Bitrix** area (one sidebar entry, `/admin/bitrix` opens the first tab): *Sync & premiums* (PC-06), *Contacts* (PC-13), and *Cancellations* (PC-15). Every tab shares one header with the Bitrix connection status, the last sync run, and **Sync now**, because Contacts and Cancellations read the deal links the sync writes. The sidebar entry stays current on every tab.

## Current behavior

- The page reports configuration and latest sync status and accepts bounded criteria: deals (sold or all stages), premium (has amount or include blank), record limit, all pages, and the status to show first.
- Deals whose policy number field cannot be read, or carries a note, are listed above the criteria in an always-open panel, with links to the deals in Bitrix and to matched policies.
- Preview fetch stores a session-scoped server preview. The result tiles (Fetched, Matched, Review, No match) filter the table by match status through the URL; Ready counts the rows the import would update. Changed only filters to rows whose Bitrix amount differs. Each row reads Ready, Kept (premium entered here, left alone), Matched, Review or No match, with its reason, and links to the policy and the Bitrix deal. Protected or ineligible premiums cannot be applied through client edits.
- CSV export uses the current preview. Apply requires explicit confirmation and rejects missing or stale preview data. A policy edited since the preview (its version moved) is skipped, for premium and link-only deals alike. Before writing, apply reads the previewed deals from Bitrix again, outside any database transaction: a deal whose number, premium, stage, contact, sales manager or responsible agent changed (or that is gone) is skipped and counted in the notice as changed in Bitrix since the preview. If Bitrix cannot answer in full, nothing is applied and the preview is kept for a retry.
- Sync Now runs the existing Bitrix sync service. An active run is rejected and the UI preserves the running state.

## Routes and interactions

| Trigger | Route | Result | Failure behavior |
|---|---|---|---|
| Open/filter page | `GET /admin/bitrix-premiums` | Full page or result fragment | Invalid criteria return validation feedback |
| Fetch preview | `POST /admin/bitrix-premiums/preview` | Stored preview and result fragment | Missing config/provider error leaves criteria visible |
| Export | `GET /admin/bitrix-premiums/export.csv` | Private CSV download | Missing/stale preview returns an actionable error |
| Apply | `POST /admin/bitrix-premiums/apply` | Applied/skipped result notice, including deals changed in Bitrix since the preview | No confirmation, stale preview, Bitrix unreachable at apply (409, nothing applied), or provider conflict prevents apply |
| Sync now | `POST /admin/bitrix-premiums/sync` | Updated sync status | Concurrent, missing-config, or provider error is explicit |

## Data, security, and accessibility

The backend owns Bitrix matching, normalization, protected premium rules, and sync status. All routes require `BITRIX_MANAGE`; CSRF protects posts. Webhook URL and provider secrets are never rendered; only configuration status is shown. Preview export and apply outcomes are audited without raw secrets. Use labeled criteria, text status plus non-color cues, keyboard-operable confirmation, and readable table row details on narrow screens.

## Dependencies

Uses PC-01 and the Bitrix sync/import adapters. Preview storage is server-side and session scoped.
