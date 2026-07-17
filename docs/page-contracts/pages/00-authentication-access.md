# Authentication and access contract

| Field | Value |
|---|---|
| Contract ID | `PC-00` |
| Surface type | Public gate and access-status page |
| Route or entry point | Application root before an authenticated session |
| Roles | Anonymous, pending, denied, operator, admin |
| Migration wave | 0 |
| Status | Approved |
| Backend sources | `app.py`, `core/application/auth_workflow.py`, `core/app_auth.py` |

## Goal and boundaries

Authenticate a user, resolve their application account and role, and route them to the product or a clear pending/denied state. Google OIDC is the production identity path; password-only local development remains a backend-controlled fallback. Gmail authorization is not application sign-in and is covered by FC-05.

Entry is an unauthenticated request or OAuth return. Success exits to the authenticated shell; pending and denied users remain outside product data. This contract does not define identity-provider administration.

## Parity baseline

- Resolve Google subject/email changes through `AuthWorkflowService`, auto-approve configured admins/domains, and preserve explicit denial.
- Record successful and failed authentication outcomes without exposing secrets.
- Local password development grants the configured local administrative behavior only when the backend enables that mode.
- Clear application session state on logout and invoke provider logout when applicable.

## Server-rendered UX improvements

- Use dedicated sign-in, pending-review, denied, and recoverable-error views instead of transient rerun messages.
- Preserve the attempted destination and return there after successful authorization when allowed.
- Explain the difference between application access and optional Gmail connection.

## Information architecture and visual elements

A centered authentication surface contains brand identity, one primary Google sign-in action, concise access policy, and support guidance. Pending and denied variants replace the action with status, signed-in identity, and logout/retry controls. No product navigation or operational data renders before authorization.

Reusable candidates: `AuthLayout`, `IdentityButton`, `AccessStatus`, `InlineAlert`, `SupportLink`. Authentication uses the approved same-origin PolicyParse visual system: cool document surfaces, a restrained policy-blue folio edge, system typography, explicit status surfaces, and visible focus. Mobile retains the same single-column hierarchy.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Sign in with Google | OIDC configured | Redirect to provider | Create protected auth state | Preserve safe return target; show retry on callback failure |
| OAuth callback | Valid state and identity | Operator/admin session; route to shell | Resolve/link user and record auth event | Invalid, expired, or denied callback shows terminal access state |
| Local password submit | Backend fallback enabled | Local admin session | Validate server-side secret | Generic invalid-credential message; never reveal expected value |
| Log out | Active or pending identity | Return to sign-in | Record logout and clear session | Local session still clears if provider logout fails |

## User flows

Primary: open app → choose Google → return with valid callback → account resolves → enter Dashboard. Alternatives: approved-domain auto-approval; external user enters pending state; denied user sees denial; callback fails and retries; authenticated user logs out.

## State model

Initial checks session and auth configuration. Loading blocks duplicate submits. Pending and denied are durable server-derived states. Recoverable failures include provider/network errors; invalid state is terminal for that attempt. Unauthorized API responses clear privileged client state and return to sign-in. No operational form data is persisted across logout.

## Data and validation

Collect only provider identity response or local password. Display email and access state. Validate OAuth state, issuer/client configuration, subject, and backend account decision server-side. Treat identity tokens and passwords as secrets; do not store them in browser persistence.

## Backend and HTTP trace

- Services: `AppRuntime.auth_workflow()`, account resolution in `core/app_auth.py`, audit actor construction.
- Capabilities: begin login, complete login, read current session/role, local-development login when enabled, logout.
- All session issuance, role resolution, and authorization remain backend-owned.

## Security, audit, telemetry, and performance

Use secure HTTP-only cookies and CSRF protections appropriate to the chosen session model. Rate-limit local password attempts. Audit sign-in outcome, logout, denial, and role/account resolution changes without token contents. Authentication endpoints should respond quickly except for provider redirects and degrade without leaking configuration.

## Accessibility and responsive behavior

Use one `main` landmark and H1, explicit button names, status headings, keyboard submit, visible focus, and announced errors. Focus the error summary after failure and the status heading after callback. The surface must work at 320 CSS pixels without horizontal scrolling.

## Acceptance criteria and parity checklist

- [ ] Google, pending, denied, local-development, callback-error, and logout flows are covered.
- [ ] Product data never renders before server authorization.
- [ ] Return destinations cannot become open redirects.
- [ ] Auth events are recorded without secrets.
- [ ] Keyboard and screen-reader status behavior is testable.
- [ ] Current approval/denial semantics are unchanged.

## Dependencies, sources, and decisions

Depends on PC-01 after authentication. FC-05 is a separate provider authorization. Exact cookie/session format and route paths are deferred to the Wave 0 FastAPI security design.
