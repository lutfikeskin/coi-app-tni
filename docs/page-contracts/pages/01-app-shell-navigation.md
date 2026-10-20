# Application shell and navigation contract

| Field | Value |
|---|---|
| Contract ID | `PC-01` |
| Surface type | Authenticated shell |
| Route or entry point | Wraps authenticated product routes |
| Roles | Operator and admin |
| Current state | Shared shell rendered by `shell/base.html` |
| Backend sources | `web/routes/shell.py`, `web/routes/gmail.py`, `web/presenters/gmail.py`, `core/application/usage_service.py` |

## Goal and boundaries

Provide persistent identity, capability-filtered navigation, Gmail and Gemini status, usage summary, settings access, and logout around each authenticated page. The shell does not own page business state.

## Current behavior

- Operators with the relevant capabilities see Dashboard, Process Policies, Database, and the Create Documents group containing Create COI, Create No Loss Statement, and Create Cancellation.
- Admin capabilities add Bitrix Premiums, Telemetry, Evaluation Corpus, Audit Log, Assistant (`/admin/assistant`), and Inbox Triage (`/admin/inbox-triage`). Settings appears when any administrative settings capability is present.
- When `AGENT_ENABLED=true` and the user has `agent.use` (admins), the shell also includes the assistant chat panel outside `#main-content`; its behavior is documented in [`IN_APP_AGENT.md`](../../IN_APP_AGENT.md).
- The shell displays the signed-in email/initials, role, Gmail status, Gemini configuration status, daily usage when available, and a logout action. A cache miss or status-service failure does not prevent page rendering.
- `GET /dashboard` is the authenticated landing page. Active path and page title are derived from the request path. Navigation actions are ordinary links; native forms opt out of boosting.

## Presentation behavior

The base template supplies skip/navigation/main landmarks, active navigation, identity and utility areas, global notices, and responsive shell chrome. The navigation group is capability-filtered in `build_shell_context`; direct requests still pass route capability guards. Mobile navigation is a collapsible drawer with visible focus and restored focus after close.

## Interactions and results

| Trigger | Preconditions | Result | Failure behavior |
|---|---|---|---|
| Select destination | Destination capability present | Navigate to route | Server rejects direct unauthorized request |
| Open Gmail status/connect | Authenticated | Status fragment or provider redirect | Unconfigured/disconnected state explains next action |
| Inspect usage | Usage service available | Daily cost/calls summary | Shows `Usage unavailable` and keeps navigation usable |
| Open settings | Any admin settings capability | Navigate to `/admin/settings` | Capability guard returns forbidden |
| Log out | Active session | Clear session and return to sign-in | Local session is cleared even if provider logout fails |

## Security, audit, and accessibility

Session and CSRF values are server-issued. Gmail credentials and provider tokens never enter shell context. Capability filtering is a presentation convenience; every destination enforces authorization. Logout and authentication outcomes are audited by their services. Use one main landmark, a skip link, semantic navigation, visible focus, keyboard-operable drawer controls, and announced global status messages.

## Dependencies

PC-00 supplies the authenticated session. FC-05 supplies Gmail status and authorization. Page contracts own the content and mutations rendered inside this shell.
