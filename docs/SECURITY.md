# Web security model

## Scope

This document defines the minimum production security controls for the FastAPI, Jinja2, and HTMX frontend. It supplements the mandatory data-integrity and extraction rules in [`AGENTS.md`](../AGENTS.md); it does not weaken them. Use [`CHANGE_IMPACT.md`](CHANGE_IMPACT.md) and [`TESTING.md`](TESTING.md) for affected surfaces and verification.

The new HTTP application is not production-ready until these controls are implemented and tested. Streamlit remains the production presentation until each workflow passes its security and page-contract gates.

## Security principles

1. Deny access by default. Hidden navigation is not authorization.
2. Keep business authorization and resource ownership on the server.
3. Keep secrets, tokens, provider URLs, document content, and storage paths out of the browser, logs, audit metadata, and errors.
4. Treat every state-changing request as CSRF-sensitive and every opaque identifier as discoverable.
5. Bound all user-controlled work by count, size, time, and concurrency.
6. Make external side effects idempotent and reconcile ambiguous outcomes before retry.
7. Keep Jinja autoescape enabled and do not mark dynamic content safe.
8. Fail closed in production when mandatory authentication, encryption, storage, scanning, or trusted-proxy settings are missing.
9. Record security-relevant outcomes without recording sensitive content.
10. Preserve production continuity: migration code and staging configuration must not alter the `main` deployment.

## Threat boundaries

The system processes customer identity data, policy details, vehicle identifiers, uploaded insurance PDFs, generated certificates, provider credentials, Gmail refresh tokens, and operational audit data. Protect against:

- anonymous or pending users reaching product data;
- operators reaching admin-only actions;
- insecure direct-object access to policies, jobs, artifacts, Gmail operations, backups, and provider previews;
- CSRF and session fixation;
- open redirects and OAuth state replay;
- reflected or stored XSS through extracted/customer/provider content;
- upload abuse, malformed PDFs, malware, decompression bombs, and memory exhaustion;
- spreadsheet formula injection;
- SSRF and secret leakage through Bitrix or future provider URLs;
- duplicate external side effects after retry or worker redelivery;
- stale writes and silent lost updates;
- log, telemetry, audit, or error-message disclosure;
- container images containing local databases, backups, tokens, logs, PDFs, or `.env` files;
- cross-tenant assumptions created by existing `tenant_id` placeholders.

The application remains single-tenant during this migration. Do not advertise multi-tenant isolation until every query, mutation, uniqueness rule, job, artifact, session, and provider mapping is tenant-scoped and tested.

## Authentication

Production application login uses Google OIDC through Authlib with authorization code flow and PKCE.

Required controls:

- exact configured redirect URIs;
- one-time, random, expiring authorization state bound to the initiating browser session and safe return path;
- issuer, audience, signature, nonce/state, expiry, and verified-email checks;
- safe internal return paths only; reject external schemes, hosts, protocol-relative URLs, and encoded bypasses;
- current `approved`, `pending`, and `denied` account semantics through `AuthWorkflowService`;
- session-token rotation after successful login;
- generic user-facing callback errors with a correlation ID;
- audit outcomes that exclude codes, tokens, claims, and raw provider responses.

The local shared-password path is development-only. Production startup fails if it is enabled. Development attempts use constant-time comparison, Redis-backed rate limits, generic failure responses, and no submitted value in logs or audit.

Gmail OAuth remains separate from application authentication. A connected Gmail identity must match the approved application identity according to the existing credential service. Bind OAuth state to actor and web session, retain PKCE, and keep refresh tokens encrypted. Access and ID tokens are not persisted.

## Sessions

Use a PostgreSQL `WebSession` record and an opaque random token.

Cookie requirements:

```text
Name: __Host-coi_session
Secure: true
HttpOnly: true
SameSite: Lax
Path: /
Domain: absent
```

Generate at least 256 bits of randomness. Store only a SHA-256 token hash. Rotate after login, reauthentication, role/approval changes, and suspected compromise. Revoke on logout, denial, administrator action, and absolute expiry.

Track created time, last-seen time, idle expiry, absolute expiry, recent-auth time, revocation, and rotation metadata. IP and user-agent values, if retained, must be privacy-reviewed and stored only as bounded hashes for anomaly investigation; they must not become brittle authorization factors.

Default absolute session lifetime is eight hours. Default recent-auth window is 15 minutes. Keep both configurable and document any change.

Do not place roles, capabilities, OAuth credentials, policy IDs, document bytes, or authoritative workflow state in the cookie.

## CSRF and request origin

Every `POST`, `PUT`, `PATCH`, and `DELETE` request requires a synchronizer CSRF token associated with the resolved session.

- Native forms submit `_csrf`.
- HTMX requests send `X-CSRF-Token`, added by the small same-origin support script.
- Compare tokens in constant time.
- Reject invalid or missing tokens before service invocation.
- Check `Origin` when present and reject cross-origin mutation requests.
- Use `Sec-Fetch-Site` and related Fetch Metadata as defense in depth.
- Accept only documented content types for each route.
- Logout is a protected POST.

Do not exempt a route merely because it is called by HTMX. Machine webhooks use separate provider authentication and replay protection, not browser CSRF.

## Authorization and object access

Define capabilities centrally and use the same definitions in route and application-service checks. Minimum capabilities are documented in `docs/WEB_ARCHITECTURE.md`.

Every protected object lookup verifies:

- authenticated approved actor;
- required capability;
- tenant context, even while single-tenant defaults to one;
- ownership or approved resource relationship;
- operation purpose;
- current status;
- expiry where relevant.

Return 404 for unauthorized object identifiers when revealing existence would leak information. Do not rely on UUID unpredictability.

Known boundaries that require hardening before HTTP exposure include COI draft operations looked up by UUID, backup presentation objects containing filesystem paths, jobs, artifacts, provider previews, restore operations, and exported reports.

Workers use an explicit system context linked to the claimed job. A worker cannot use browser-facing actor-less methods as a shortcut.

## Recent authentication and confirmations

Require recent authentication for:

- approving, denying, or changing user privileges;
- updating application secrets;
- disconnecting or replacing sensitive provider credentials where business impact is high;
- retention purge;
- portable backup download;
- restore confirmation;
- other operations added to the admin-danger capability set.

Destructive or externally visible operations use short-lived confirmation tokens bound to actor, operation type, resource IDs, current resource versions, and request hash. Regeneration or version change invalidates stale confirmation.

## Input validation and error handling

Parse all HTTP inputs through explicit Pydantic models. Distinguish absent, blank, and null values. Reject unknown security-sensitive fields. Set bounds on string length, list count, numeric range, date range, and pagination.

Keep domain validation in existing backend services:

- coverage ontology and limits;
- VIN, year, and weight;
- NAIC;
- policy recency and duplicate rules;
- COI required fields and payload construction;
- email recipient parsing;
- backup content and import rules.

Map application errors centrally. Client responses contain a safe message, stable error code, field errors where appropriate, and correlation ID. Never expose stack traces, SQL, provider response bodies, local paths, storage keys, cookies, OAuth data, CSRF values, Bitrix webhook paths, or document text.

Provider and internal exception strings must be sanitized before persistence, logging, telemetry, audit, or display.

## XSS, templates, and content security policy

Jinja autoescape remains enabled for HTML and XML templates. Do not use `safe`, `Markup`, inline f-string HTML, or custom unescaped renderers for user, extracted, customer, policy, provider, or error content.

Render structured display values through templates and existing formatting utilities. Sanitize filenames before `Content-Disposition`. Prevent CRLF injection in response headers.

Use a strict Content Security Policy. The initial policy should permit scripts, workers, styles, fonts, images, connections, and frames only where required by same-origin HTMX and PDF.js. Do not use `unsafe-inline` or `unsafe-eval`. Host HTMX, PDF.js, fonts, and icons locally with pinned versions and recorded licenses.

Also set:

- `Strict-Transport-Security` in production;
- `X-Content-Type-Options: nosniff`;
- `Referrer-Policy: same-origin` (avoids Chromium `Origin: null` on same-origin form POSTs under `no-referrer`);
- a restrictive `Permissions-Policy`;
- `frame-ancestors 'none'` for application pages; authorized inline PDF responses use `frame-ancestors 'self'` so the same-origin review viewer can embed them;
- `base-uri 'none'`;
- `object-src 'none'`;
- trusted-host enforcement;
- explicit trusted-proxy configuration.

## Upload security

Stream uploads to quarantine storage and enforce limits before reading complete bodies into memory.

Default limits:

- 20 files per batch;
- 25 MiB per PDF;
- 100 MiB per request;
- 500 pages per PDF.

These values are configuration, not client hints. Reject violations with safe 413/422 responses.

For each file:

1. generate a server artifact ID and storage key;
2. sanitize the original name for display only;
3. calculate SHA-256 while streaming;
4. validate magic bytes and allowed MIME type;
5. parse with resource limits;
6. reject encrypted PDFs unless a later approved contract supports them;
7. enforce page and structural limits;
8. scan for malware before preview or extraction;
9. promote from quarantine only after all checks pass.

Production fails closed if mandatory scanning is unavailable. Content identity is artifact ID plus hash, never filename. Same-name files must not overwrite or reuse each other's result.

Malformed PDFs must always move associated runs/jobs to a terminal failed state.

## Artifact and download security

Artifacts live in private object storage. Browser routes authorize access before streaming. Do not return presigned public URLs unless a later security review explicitly approves short-lived, purpose-bound URLs; the default is application-proxied streaming.

Set `Cache-Control: private, no-store` for sensitive documents. Support byte ranges for PDF.js. Set `nosniff` and safe `Content-Disposition`. Validate requested ranges and bound concurrent streams.

Artifact records include owner/access scope, tenant, kind, linked resource, status, expiry, size, hash, and deletion state. Cleanup is idempotent. Never accept a storage key or filesystem path from a browser request.

## Jobs, idempotency, and external side effects

PostgreSQL is the durable source of job truth. Redis/Celery delivery is at least once, so every worker must be idempotent.

Use idempotency keys and request hashes for job creation, policy saves, deletion, Bitrix apply, COI generation, Gmail confirmation, reports, backup preparation, and restore confirmation. The same key and same content return the original operation. The same key with different content returns a conflict.

Workers atomically claim a job and lease. Duplicate delivery observes the current state and does not repeat completed work. A crash leaves an expiring lease for reconciliation.

External calls that can have ambiguous outcomes must record `ambiguous` and reconcile before retry. This is mandatory for Gmail delivery and should be adopted for future provider writes. Never retry a possibly successful external side effect blindly.

## Provider and outbound HTTP security

Production provider endpoints come from server-managed configuration. Browser-supplied production webhook URLs are prohibited.

For Bitrix and future configurable providers:

- require HTTPS;
- maintain exact hostname allowlists;
- reject user information, unexpected ports, query strings, and fragments where not required;
- resolve and reject loopback, private, link-local, metadata-service, and otherwise prohibited destinations;
- disable redirects unless an adapter explicitly validates every hop;
- use bounded connect/read/total timeouts and response-size limits;
- redact token-bearing paths from all logs and persisted errors;
- use HTTPX for new adapters with centralized safe transport policy.

Webhooks require provider authentication, replay protection, idempotent event records, and fast acknowledgement before background work.

The unused natural-language SQL method in `PolicyQueryService` must not be exposed as an endpoint. Any future natural-language data feature requires a separately approved read-only design with allowlisted views, AST validation, timeouts, row limits, and field authorization.

## Export security

Neutralize spreadsheet formulas in CSV and XLSX cells. Prefix or otherwise safely encode text beginning with `=`, `+`, `-`, `@`, tab, carriage return, or newline according to the exporter contract. Apply the rule to policy, customer, driver, coverage, audit, telemetry, and provider exports.

Export generation and download are separate auditable operations. Rerendering a status page must not create duplicate export audit events.

## Secret management

Production secrets live in Railway or the approved secret manager, never source control, images, logs, browser responses, templates, or portable backups.

At minimum protect:

- Google OIDC client credentials;
- Gmail token encryption key;
- Gemini API key;
- Bitrix/provider credentials;
- session-token hashing/pepper configuration if used;
- CSRF/session cryptographic material;
- PostgreSQL, Redis, object-storage, malware-scanner, and OpenTelemetry credentials.

If the UI supports Gemini key rotation, store ciphertext and metadata in PostgreSQL and keep the root encryption key outside the database. Display only configured status, changed time, and actor. Do not return a submitted secret after processing.

Never commit credential files, Gemini-key-shaped filenames, or path-pointer stubs at the repository root. Dev keys belong in environment variables or ignored `.streamlit/secrets.toml` only. If a credential-shaped artifact is committed: revoke/rotate the provider key if it may have been a real secret, delete the file from the tree, add an ignore pattern, audit who pulled the commit, and purge history before any public exposure.

## Logging, audit, and telemetry

Use structured JSON logs with request ID, correlation ID, route name, status, duration, job ID, and a safe stable user identifier. Prefer internal user ID or a keyed hash over email.

Redact:

- cookies and authorization headers;
- OAuth codes, tokens, state, and claims;
- CSRF tokens;
- provider URLs containing credentials;
- query strings that may contain secrets;
- form bodies and upload content;
- document text and generated document bytes;
- customer and policy identifiers except approved hashed/allowlisted metadata.

Application audit and telemetry remain separate from infrastructure logs/traces. Continue using allowlisted audit metadata and telemetry redaction. Security events include login outcome, session revocation, authorization denial, CSRF failure, rate-limit action, upload rejection, malware detection, recent-auth failure, secret change, retention action, backup/restore, and provider configuration rejection.

## Container and dependency security

Production containers run as non-root, use minimal service-specific dependencies, and use a read-only root filesystem where supported. Writable temporary storage is bounded and contains no durable truth.

Harden `.dockerignore` against `.env`, secrets, Git metadata, virtual environments, caches, SQLite files, logs, uploaded/generated PDFs, backup bundles, OAuth material, and protected fixtures.

Pin direct production dependencies and vendored browser assets. CI runs dependency auditing, static security analysis, and container scanning. A high-severity finding requires remediation or a documented owner-approved exception before production promotion.

## Security testing gates

Before a workflow cutover, tests must cover:

- anonymous, pending, denied, operator, admin, and revoked access;
- session fixation, rotation, idle/absolute expiry, logout, and revocation;
- OAuth state replay and open redirects;
- missing/incorrect CSRF for native and HTMX requests;
- capability and ownership matrices, including cross-user object identifiers;
- recent authentication and confirmation-token binding;
- stored/reflected extracted-content XSS attempts;
- security headers and hostile hosts/proxies;
- rate limits;
- upload size/count/type/page/encryption/malformed/malware cases;
- artifact expiry, byte ranges, and unauthorized access;
- stale-version conflicts and idempotency conflicts;
- duplicate worker delivery and ambiguous provider reconciliation;
- CSV/XLSX formula injection;
- Bitrix SSRF and token redaction;
- backup traversal, symlink, checksum, compression-ratio, and rollback cases;
- log/error/audit redaction.

Run a dedicated security review before the first public staging exposure, before the first production write workflow, and before restore is enabled.

## Incident and recovery expectations

On suspected session or credential compromise, revoke affected sessions, rotate relevant secrets, disable affected provider operations, preserve sanitized evidence, and audit the response. Do not delete audit/job records needed for investigation.

On malicious upload, quarantine and deny access, record a safe security outcome, and follow the retention policy without exposing the file to templates or processors.

On ambiguous external side effect, stop automatic retry and reconcile using provider identifiers.

On authorization bypass or sensitive-data disclosure, disable the affected feature flag and return the workflow to Streamlit while remediation proceeds. Both presentations must share PostgreSQL before this rollback model is used for writes.
