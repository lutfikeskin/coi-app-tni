# Notifications contract

| Field | Value |
|---|---|
| Contract ID | `PC-14` |
| Surface type | Shell bell and inbox page |
| Route or entry point | Bell in the top bar; `/notifications`, `/notifications/badge`, `/notifications/{id}/open`, `/notifications/read-all` |
| Roles | Every signed-in user sees their own notifications |
| Current state | Available |
| Backend sources | `web/routes/notifications.py`, `core/application/notifications.py`, `web/shell_cache.py` |

## Goal and boundaries

Tell staff about policy events that need their attention: a policy canceled or reinstated, a cancellation request letter generated, and a pending cancellation dismissed. Recipients are approved admins and the policy's Bitrix sales manager when that person is an app user (matched by email during the Bitrix sync); the person who made the change is never notified about it. Email delivery and per-user preferences are future work.

## Current behavior

- Notifications are written in the same transaction as the change that caused them, one per recipient, unique per recipient and event, so none are lost or doubled.
- The bell shows the unread count, rendered with each page (cached for 15 seconds like the rest of the shell). `static/js/notification-bell.js` refreshes it every `WEB_NOTIFICATION_POLL_SECONDS` (default 120, allowed 30 to 3600) only while the tab is visible; a hidden tab makes no requests and refreshes at once when it becomes visible again if a refresh came due. The refresh does not extend the session's idle timeout.
- The inbox lists notifications newest first with an Unread filter. Opening one marks it read and goes to its page, where that page's own authorization applies. "Mark all read" clears the count.

## Routes and interactions

| Trigger | Route | Result | Failure behavior |
|---|---|---|---|
| Bell refresh | `GET /notifications/badge` | Bell link with the current count | Signed-out requests get the standard 401 |
| Inbox | `GET /notifications` | Full page | — |
| Open | `POST /notifications/{id}/open` | Marked read, redirect to a local path | Another user's notification is 404; non-local links fall back to the inbox |
| Mark all read | `POST /notifications/read-all` | Count cleared | — |

## Data, security, and accessibility

Titles and bodies carry only what the recipient can already see (policy number, insured, reason, date), never cancellation comments, and are never logged. Links are constrained to local paths in the database and again when opened. Posts are CSRF-protected native forms. The bell link's accessible name includes the unread count; unread items are marked for screen readers as well as visually.

## Dependencies

Uses PC-01 (shell), PC-04 (policy and Pending cancellations pages), and the Bitrix sync (PC-06) for the sales manager link.
