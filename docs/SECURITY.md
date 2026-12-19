# Web Security Model

This document describes the security controls implemented by the FastAPI,
Jinja, and HTMX application in this repository. It covers browser requests,
sessions, authorization, uploads, artifacts, jobs, providers, secrets, and
operational data. [`OPERATIONS.md`](OPERATIONS.md) contains deployment and
incident procedures.

## Security principles

1. Authorization is decided on the server; hidden navigation and opaque IDs do
   not grant access.
2. State-changing requests are authenticated, CSRF-protected, rate-limited,
   validated, and recorded with safe audit metadata.
3. Provider calls and durable side effects use explicit idempotency and
   reconcile ambiguous outcomes before retry.
4. Jinja autoescaping and the response security headers remain enabled for all
   HTML responses.
5. Customer data, documents, credentials, and provider responses stay out of
   logs, error bodies, audit metadata, and browser storage.

The current application uses a default tenant context and must be treated as a
single-tenant deployment. Do not advertise tenant isolation until all affected
queries, mutations, jobs, artifacts, sessions, and provider mappings are
tenant-scoped and tested.

## Authentication and sessions

The production login flow is Google OpenID Connect authorization code flow with
PKCE. The implementation stores a one-time hashed state, code verifier, nonce,
browser binding, safe return path, creation time, and expiry in the database.
The callback consumes the state and browser binding before exchanging the code,
validates the Google identity token issuer, signature, nonce, expiry, audience,
and verified email, then applies the user `approved`, `pending`, or `denied`
status. Callback errors are generic and do not expose provider responses.

The local shared-password login is for development and tests only. Production
settings reject `APP_PASSWORD`, and the local-login route is unavailable in
production.

Authenticated browser sessions are database rows with a SHA-256 hash of the
opaque token. The raw token is stored only in the cookie. Sessions carry their
own CSRF token, idle expiry, absolute expiry, recent-auth timestamp, and
revocation state. Defaults are an eight-hour absolute lifetime, a 60-minute
idle lifetime, and a 15-minute recent-auth window; `WEB_SESSION_*` settings
bound these values.

Settings actions that change user access, reset usage, or purge retained data
require a sign-in within the recent-auth window. An older session is sent
through sign-in again (Google in production, the local password form in
development) and a new session is issued. Google does not support forcing a
password prompt, so this step-up only proves a current Google session unless
Google reports when the person actually signed in: the re-sign-in requests the
`auth_time` claim, and when Google returns it the new session's recent-auth
time is that sign-in time, and a re-sign-in whose Google sign-in is older than
the window is refused. Google returns `auth_time` only after "Session age
claims" is enabled under Settings > Advanced Settings in Google Auth Platform,
which requires the OAuth app to be in production and verified. Until then,
someone at an unlocked browser with a signed-in Google account can pass the
step-up by choosing the account. Set `WEB_REQUIRE_GOOGLE_AUTH_TIME=true` once
the claim is enabled: a sign-in without it then starts outside the recent-auth
window and a step-up re-sign-in without it is refused, so the step-up can no
longer be passed by account selection alone.

A verified Google identity binds to an account by subject. An account already
bound to one subject is never re-bound to another by email match; that sign-in
is refused and recorded as a failed login, so an address reissued to a new
person does not inherit the previous holder's approval or role.

Anonymous sign-in starts and callbacks are rate limited per client address
(`WEB_AUTH_RATE_LIMIT`), and the scheduled cleanup task deletes sign-in
attempts an hour after they expire.

Responses rendered for a signed-in browser carry `Cache-Control: private,
no-store`, and logout sends `Clear-Site-Data: "cache"`, so policy and customer
pages do not survive in a shared browser's cache after sign-out.

Production uses the `__Host-coi_session` cookie with `Secure`, `HttpOnly`,
`SameSite=Lax`, path `/`, and no domain. Development uses `coi_session` so the
local HTTP server can run. Logout revokes the database session and clears the
cookie. Expired, revoked, or no-longer-approved sessions are rejected.

Gmail authorization does not grant application access. When Gmail is
configured, Google sign-in also requests the Gmail compose scope so one consent
screen covers both. The grant is stored for approved and pending users,
because Google issues the refresh token only on first consent, and never for a
denied user. A declined scope or storage failure never blocks sign-in. The separate
`/gmail/connect` flow remains for reconnecting. Its OAuth state is bound to the
actor and web session. Refresh tokens are encrypted before being stored, and
access or ID tokens are not persisted as application credentials.

## Authorization and request handling

HTTP routes declare a capability dependency before loading protected resources.
Capabilities cover policy read/write/delete, database export, COI and document
composition, Gmail, Bitrix, telemetry, evaluation corpus, audit, and admin
operations. Operators and administrators receive different capability sets.
Application services accept the actor and request context so ownership checks,
audit records, and provider operations remain attached to the authenticated
user. New HTTP and worker entry points must preserve that context and must not
use actor-less shortcuts for user data. Service-level capability checks
(`require_capability`) refuse a missing context; background work that needs one
passes `RequestContext.system()`.

Protected object lookups verify the authenticated approved user, capability,
resource ownership or allowed relationship, current status, and operation
purpose. Return a not-found result when revealing an identifier would disclose
resource existence. Every policy, job, artifact, export, and provider
operation must keep these checks at its service boundary.

## CSRF, origin, and rate limits

The middleware applies to every `POST`, `PUT`, `PATCH`, and `DELETE`. It checks
the mutation rate limit first, rejects unauthenticated requests, validates the
request origin when an `Origin` header is present, rejects browser
`Sec-Fetch-Site: cross-site` requests, and then compares the session CSRF token
in constant time. URL-encoded and multipart forms supply `_csrf`; HTMX requests
may supply `X-CSRF-Token`. The local login endpoint has its own double-submit
CSRF cookie because it runs before an authenticated web session exists. Logout
is a protected POST.

GETs must not write. The few that do record something (the first download of a
cancellation request or Statement of No Loss is its issuance) also depend on
`require_same_origin_navigation` (`web/security/origins.py`): a SameSite=Lax
cookie still rides on a cross-site top-level GET, so they accept only
`Sec-Fetch-Site: same-origin` or `none`. Without that header (an old browser or
a script) they refuse an `Origin` or `Referer` naming another origin and allow a
request carrying neither; every supported browser sends Fetch Metadata.

Production accepts the configured public origin only. Development also allows
the local `localhost` and `127.0.0.1` aliases for the configured origin. Machine
integrations must use their own provider authentication and must not bypass
browser CSRF checks by masquerading as an HTMX request.

The default mutation limit is 60 requests per key per 60 seconds. Production
uses Redis when `REDIS_URL` is configured; development and tests otherwise use
the in-process limiter.

## Input validation and errors

Parse forms and query parameters through explicit route models or bounded
parsers, then apply business validation in application services. Request bodies
other than PDF uploads are capped by `WEB_MAX_REQUEST_BYTES` (1 MiB by default)
and refused before they are read. Enforce upload count and byte limits, report
row and byte limits, idempotency keys, optimistic versions, and exact
confirmation values for destructive policy deletion.

Central error handlers return a safe message, stable error code, correlation
ID, and field errors where appropriate. Do not return stack traces, SQL,
provider bodies, local paths, object-storage keys, cookies, OAuth material,
CSRF values, or document text. Redact provider and internal exception text
before persisting it in logs, audit events, or telemetry.

## Templates, JavaScript, and response headers

Jinja autoescaping is enabled. Do not mark dynamic content safe or render
unescaped policy, customer, extracted, provider, filename, or error content.
Sanitize filenames before placing them in `Content-Disposition` headers.

Every response receives request and correlation IDs plus these headers:

```text
Content-Security-Policy: default-src 'self'; script-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; form-action 'self' https://accounts.google.com
X-Content-Type-Options: nosniff
Referrer-Policy: same-origin
Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=()
Cross-Origin-Opener-Policy: same-origin-allow-popups
Cross-Origin-Resource-Policy: same-origin
```

`form-action` lists `https://accounts.google.com` because Chromium applies it
to the redirect target of a form submission and `POST /gmail/connect` answers
with a 303 to Google's consent page. Authorized inline PDF responses use a
same-origin `frame-ancestors` policy. Production responses add HSTS with
subdomains. Trusted hosts are enforced from
`WEB_ALLOWED_HOSTS`; production proxy forwarding requires the explicit
`WEB_FORWARDED_ALLOW_IPS` setting.

The frontend uses the vendored HTMX 4 runtime, vendored PDF.js, and first-party
JavaScript. The policy contains no `unsafe-inline` or `unsafe-eval`; keep new
scripts and styles in the existing static assets and preserve the HTMX request
and lifecycle behavior.

## Uploads and artifacts

Upload handling reads the body in bounded chunks, enforces the configured
maximum (25 MiB by default, 100 MiB maximum setting), checks PDF magic bytes
and content type, computes SHA-256, and stores the file under a generated
artifact key. Source uploads begin quarantined and are available only to the
authorized extraction workflow.

The artifact store rejects unsafe relative keys and overwrites. S3 reads
verify the stored SHA-256 metadata. Browser routes resolve the job and actor
before reading bytes; they do not accept arbitrary storage keys and do not
return presigned URLs. Sensitive downloads use `Cache-Control: private,
no-store`.

Extraction source, result, and review-draft artifacts expire after 24 hours by
default and are deleted after successful save or discard. COI preview and
generated artifacts expire after 10 minutes. Report artifacts expire after one
hour. The scheduled cleanup task is idempotent and records storage deletion
failures. Cancellation request and Statement of No Loss previews are recorded in
`letter_previews`, bound to the person who generated them, and expire after
one hour; their preview and download routes refuse other people's previews
and expired ones, take the issuance details from the stored row rather than
the URL, and record at most one document issuance per preview.

Malware scanning is a clamd INSTREAM adapter selected by
`MALWARE_SCANNER_URL`. Uploads leave quarantine only on an explicit `OK`;
`FOUND`, timeouts, connection failures, and unexpected replies fail closed and
reject the upload. In production the factory refuses to fall back to the
allow-all scanner: startup fails unless a scanner URL is set or
`MALWARE_SCAN_ACCEPT_ALLOW_ALL=1` records the decision to promote uploads
unscanned. Development and test use `allow_all`. Structural, MIME, hash,
authorization, and quarantine checks run in every environment; still treat
uploaded content as untrusted, and keep any allow-all acceptance visible in
deployment decisions.

## Jobs and external providers

PostgreSQL is the durable source of job truth. Redis/Celery delivery is
at-least-once and carries only a job UUID. Workers claim jobs through an
expiring lease, check cancellation, and write terminal state and safe error
codes. Use idempotency keys and request fingerprints for job creation, policy
saves, deletes, COI generation, reports, Gmail operations, and restore.

Ambiguous provider outcomes must be recorded and reconciled before retrying.
Bitrix endpoints must use HTTPS. Provider URLs and credentials are supplied by
server configuration; do not accept browser-supplied callback or webhook URLs.
Bound provider timeouts and response sizes, and redact credential-bearing URLs
and provider response text from logs and persisted errors.

Vehicle model and body-class backfill sends full VINs to the public NHTSA vPIC
API (`vpic.nhtsa.dot.gov`) over HTTPS whenever `VIN_DECODE_ENABLED` is on (the
default). No other field travels with the VIN, results are cached in process,
and decode failures log only the exception class. Set `VIN_DECODE_ENABLED=false`
to keep VINs inside the deployment.

## In-app assistant

The assistant is another interface to the same services, not a second
authorization system. It requires `agent.use` (admins only), re-checks the
account, browser session and feature flag at every step, and runs each tool
through `ToolExecutor` with the tool's capabilities and a short transaction.
Model-visible text (records, emails, skills, tool results) is data, not
instructions. Effects are only prepared by the model; a person confirms them
through a CSRF-protected endpoint that re-validates a stored fingerprint.
Conversations are private and expire. Turning it on:
[`OPERATIONS.md`](OPERATIONS.md#turning-on-the-in-app-assistant).

## Secrets, exports, and data movement

Keep production secrets in the hosting secret store. Never put them in source
control, Docker layers, build arguments, templates, HTML responses, logs,
portable backups, or browser storage. This includes OIDC credentials, Gmail
encryption keys and refresh tokens, Gemini keys, Bitrix webhooks, session and
CSRF material, database, Redis, and S3 credentials.

The web application has no backup or restore actions; database and bucket
backups are handled by the hosting environment. Sanitize exported CSV and XLSX
cell values to prevent spreadsheet formula injection.

## Logging, audit, and telemetry

Application logs and durable audit/telemetry rows use request or correlation
IDs and safe status metadata. Redact cookies, authorization headers, OAuth
codes and tokens, CSRF tokens, passwords, API keys, credential-bearing URLs,
form bodies, document bytes, policy numbers, VINs, names, addresses, phone
numbers, and email addresses. Preserve only approved hashes, field names,
counts, statuses, timings, and stable correlation identifiers.

Audit and telemetry are separate data sets with configurable retention; an
admin removes expired records from Settings > Retention. Keep
the user-facing audit export sanitized and restrict it to the audit capability.
Never use raw provider responses as an audit or telemetry payload.

## Containers and dependencies

The production Dockerfile starts from a digest-pinned Python image, installs the
pinned runtime requirements, runs as a non-root `app` user, and starts one of
the explicit web, worker, or scheduler commands. GitLab CI publishes the
application under an immutable commit tag, records its digest, and blocks the
self-hosted release on critical Trivy findings. The deploy helper accepts only
the scanned digest. Keep `.env` files, databases, artifacts, backups, PDFs,
logs, keys, and OAuth material out of build contexts, images, and CI artifacts.
Review base-image and dependency-lock changes and run the repository's secret,
security, and deterministic test checks before deployment.

## Verification and incidents

Security-sensitive changes require focused tests for authentication and session
expiry, OIDC state and return paths, CSRF and origin rejection, capability and
ownership checks, error redaction, security headers, rate limits, upload and
artifact authorization, idempotency and stale versions, duplicate worker
delivery, provider reconciliation, exports, and backup handling. Use the
existing deterministic suite and affected-domain checks in
[`DEVELOPMENT.md`](DEVELOPMENT.md).

For a suspected session or credential compromise, revoke sessions, rotate
secrets, disable affected provider actions, reconcile external operations, and
preserve sanitized evidence. Keep malicious uploads quarantined. For an
authorization bypass or sensitive-data disclosure, disable the affected
workflow while remediation proceeds and record the incident without retaining
raw customer content.
