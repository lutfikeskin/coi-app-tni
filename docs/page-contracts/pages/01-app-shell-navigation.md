# Application shell and navigation contract

| Field | Value |
|---|---|
| Contract ID | `PC-01` |
| Surface type | Authenticated shell |
| Route or entry point | Wraps all product routes |
| Roles | Operator, admin |
| Migration wave | 0 |
| Status | Approved |
| Backend sources | `app.py`, `views/coi/gmail_draft_ui.py`, `core/application/usage_service.py` |

## Goal and boundaries

Provide persistent identity, role-aware navigation, service status, Gmail connection access, usage visibility, settings, and logout while preserving page content space. Entry follows PC-00; exits are navigation, logout, or provider connection. The shell does not own page business state.

## Parity baseline

- Operators see Dashboard, Process Policies, Database, and Create COI.
- Admins additionally see Bitrix Premiums, Telemetry, and Audit Log.
- Settings is admin-protected even if triggered directly.
- Show signed-in email, Gmail connection controls, Gemini availability, daily spend/calls/tokens, budget warning, recent usage, and logout.
- Programmatic navigation from Dashboard/Database to edit or Create COI preserves the selected policy context.

## Server-rendered UX improvements

- Use URL-backed routes, active navigation, breadcrumbs where useful, and a responsive drawer instead of session-state navigation requests.
- Move detailed usage into a compact status popover while keeping warnings persistent and perceivable.
- Provide a global error boundary and expired-session recovery without discarding safe page state.

## Information architecture and visual elements

Desktop: branded side rail, primary navigation, utility region, identity menu, and main content. Admin destinations are grouped but not visually overwhelming. Mobile/tablet: compact top bar and modal navigation drawer with focus trapping. Reusable candidates: `AppShell`, `SideNav`, `MobileNav`, `IdentityMenu`, `ServiceStatus`, `UsageSummary`, `GlobalAlert`, `RouteGuard`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Select destination | Route allowed for role | Update URL and content | None | Forbidden response shows access page, not blank content |
| Open Settings | Admin | Open PC-09 surface | Load admin capabilities | Non-admin receives forbidden state |
| Connect/disconnect Gmail | Authenticated | Run FC-05 | OAuth/credential mutation | Status remains explicit and retryable |
| Inspect usage | Extraction API configured | Show current daily summary | Query usage service | Show unavailable status without breaking navigation |
| Log out | Authenticated | Return to PC-00 | Audit and clear session | Client state clears even on provider error |

## User flows

Primary: enter shell → scan service state → choose route → complete work → navigate elsewhere. Alternate flows include deep-link restoration, admin-only navigation, expired session, API missing/daily limit reached, Gmail connect return, and logout.

## State model

Skeleton only while session/role loads. Navigation remains usable when noncritical usage/Gmail status fails. Forbidden destinations never flash before role resolution. Global stale/offline indicators do not claim data was saved. Drawer state resets on route change; page form state is page-owned.

## Data and validation

Display identity email, admin flag, destination list, Gmail status, Gemini configured state, usage totals/budget, and recent usage summary. Backend is authoritative for roles and usage. Never persist secrets, OAuth tokens, or API keys client-side.

## Backend and HTTP trace

- Services: current-session/auth workflow, `AppRuntime.usage()`, Gmail credential/auth workflow services.
- Capabilities: current user/role, usage summary, Gmail status, logout; page capabilities live in their contracts.
- Route guards must pair client affordance hiding with server authorization.

## Security, audit, telemetry, and performance

Do not expose admin links or data to unauthorized users. Audit logout and provider account actions; do not audit ordinary client navigation unless product analytics is later approved. Cache shell summaries briefly but refresh on mutations. Shell failure must not multiply API calls across route changes.

## Accessibility and responsive behavior

Provide skip link, semantic `nav`/`main`, current-page indication, keyboard drawer, visible focus, logical tab order, and announced global alerts. On mobile, close navigation and restore focus after selection. Main content must not be clipped by fixed chrome.

## Acceptance criteria and parity checklist

- [ ] Four operator and three admin destinations match backend roles.
- [ ] Deep links, active route, logout, settings, Gmail, and usage states work.
- [ ] Noncritical status failures do not block page navigation.
- [ ] Unauthorized destinations are rejected server-side.
- [ ] Desktop rail and mobile drawer are keyboard accessible.
- [ ] Cross-page selected-policy navigation is preserved through explicit URL/state contracts.

## Dependencies, sources, and decisions

Depends on PC-00 and FC-05; wraps PC-02 through PC-09. The approved shell uses cool document surfaces, compact data-oriented navigation, a policy-blue folio edge for the active route, and the existing 820px drawer breakpoint. Usage remains a server-rendered disclosure rather than a new client popover.
