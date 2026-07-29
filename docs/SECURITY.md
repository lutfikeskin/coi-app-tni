# Web Security Model

Mandatory agent constraints: [`AGENTS.md`](../AGENTS.md). Incident response and recovery procedures: [`OPERATIONS.md`](OPERATIONS.md). Affected surfaces and verification: [`DEVELOPMENT.md`](DEVELOPMENT.md).

This document defines minimum production security controls for the FastAPI/Jinja/HTMX application. It supplements data-integrity and extraction rules; it does not weaken them. The HTTP application is not production-ready until these controls are implemented and tested. Streamlit remains production until each workflow passes security and page-contract gates.

## Security principles

1. Deny access by default. Hidden navigation is not authorization.
2. Keep business authorization and resource ownership on the server.
3. Keep secrets, tokens, provider URLs, document content, and storage paths out of the browser, logs, audit metadata, and errors.
4. Treat every state-changing request as CSRF-sensitive and every opaque identifier as discoverable.
5. Bound user-controlled work by count, size, time, and concurrency.
6. Make external side effects idempotent and reconcile ambiguous outcomes before retry.
7. Keep Jinja autoescape enabled; do not mark dynamic content safe.
8. Fail closed in production when mandatory authentication, encryption, storage, scanning, or trusted-proxy settings are missing.
9. Record security-relevant outcomes without recording sensitive content.
10. Preserve production continuity: migration code and staging configuration must not alter the `main` deployment.

## Threat boundaries

The system processes customer identity, policy details, vehicle identifiers, uploaded PDFs, generated certificates, provider credentials, Gmail refresh tokens, and audit data. Protect against unauthorized access, insecure direct-object reference, CSRF and session fixation, open redirects and OAuth replay, XSS through extracted or customer content, upload abuse and malware, spreadsheet formula injection, SSRF and secret leakage through provider URLs, duplicate external side effects, stale writes, and disclosure through logs, telemetry, audit, or error messages.

The application remains single-tenant during migration. Do not advertise multi-tenant isolation until every query, mutation, job, artifact, session, and provider mapping is tenant-scoped and tested.

## Authentication and sessions

Production application login uses Google OIDC with authorization code flow and PKCE. Required controls: exact redirect URIs; one-time expiring state bound to initiating session and safe return path; issuer/audience/signature/nonce/expiry and verified-email checks; safe internal return paths only; `approved` / `pending` / `denied` semantics; session-token rotation after login; generic callback errors with correlation ID; audit outcomes without codes, tokens, or raw provider responses.

The local shared-password path is development-only; production startup fails if enabled.

Gmail OAuth remains separate from application login. Bind OAuth state to actor and web session; retain PKCE; encrypt refresh tokens at rest. Access and ID tokens are not persisted. A connected Gmail identity must match the approved application identity.

Use opaque server-side sessions with hashed tokens—not roles, capabilities, OAuth credentials, policy IDs, or workflow state in cookies. Cookie requirements: `__Host-` prefix pattern, `Secure`, `HttpOnly`, `SameSite=Lax`, path `/`, no domain. Rotate after login, reauthentication, role changes, and suspected compromise; revoke on logout, denial, admin action, and absolute expiry. Session lifetime and recent-auth windows are configuration-owned—verify current settings rather than this document.

## CSRF and request origin

Every `POST`, `PUT`, `PATCH`, and `DELETE` requires a synchronizer token associated with the resolved session. Native forms submit `_csrf`; HTMX sends `X-CSRF-Token`. Compare in constant time; reject before service invocation. Check `Origin` when present; use Fetch Metadata as defense in depth. Accept only documented content types. Logout is a protected POST. Machine webhooks use separate provider authentication—not browser CSRF.

## Authorization

Define capabilities centrally and enforce the same definitions in routes and application services. See [`ARCHITECTURE.md`](ARCHITECTURE.md) for capability boundaries.

Every protected object lookup verifies authenticated approved actor, required capability, tenant context (even while single-tenant defaults to one), ownership or approved relationship, operation purpose, current status, and expiry where relevant. Return 404 when revealing existence would leak information. UUID secrecy is not authorization.

Workers use an explicit system context linked to the claimed job—not browser-facing actor-less shortcuts.

Require recent authentication for privileged admin actions, portable backup download, restore confirmation, and other operations in the admin-danger capability set. Destructive or externally visible operations use short-lived confirmation tokens bound to actor, operation type, resource IDs, current versions, and request hash.

## Input validation and safe errors

Parse HTTP inputs through explicit Pydantic models. Keep domain validation in existing backend services (coverage ontology, VIN/year/weight, NAIC, policy rules, COI payload, email parsing, backup import rules).

Map errors centrally. Client responses contain safe message, stable error code, field errors where appropriate, and correlation ID. Never expose stack traces, SQL, provider bodies, local paths, storage keys, cookies, OAuth data, CSRF values, webhook paths, or document text. Sanitize provider and internal exception strings before persistence, logging, telemetry, audit, or display.

## XSS, templates, and CSP

Jinja autoescape remains enabled. Do not use `safe`, `Markup`, or unescaped renderers for user, extracted, customer, policy, provider, or error content. Sanitize filenames before `Content-Disposition`; prevent CRLF injection in headers.

Use a strict Content Security Policy: same-origin HTMX and locally hosted PDF.js only; no `unsafe-inline` or `unsafe-eval`. Also set HSTS in production, `nosniff`, restrictive referrer and permissions policies, `frame-ancestors 'none'` for app pages (inline PDF viewer may use `'self'`), `base-uri 'none'`, `object-src 'none'`, trusted-host enforcement, and explicit trusted-proxy configuration.

## Upload and artifact security

Stream uploads to quarantine; enforce configured limits before reading complete bodies. For each file: server artifact ID, display-only sanitized name, SHA-256 while streaming, magic-byte and MIME validation, resource-bounded parsing, malware scan before preview/extraction, promote only after checks pass. A real malware scanner is not wired yet, so uploads currently use allow-all in every environment; restore production fail-closed when a scanner service is configured. Content identity is artifact ID plus hash—not filename. Malformed PDFs must reach a terminal failed state for associated runs/jobs.

Artifacts live in private storage; browser routes authorize before streaming. Default is application-proxied streaming, not public presigned URLs. Set `Cache-Control: private, no-store` for sensitive documents. Never accept a storage key or filesystem path from a browser request.

## Jobs, idempotency, and providers

PostgreSQL is durable job truth; Redis/Celery delivery is at-least-once. Use idempotency keys and request hashes for job creation, saves, deletion, provider apply, COI generation, Gmail confirmation, reports, and restore. Workers atomically claim jobs with expiring leases. Ambiguous external outcomes record `ambiguous` and reconcile before retry—mandatory for Gmail delivery.

Production provider endpoints come from server configuration; browser-supplied webhook URLs are prohibited. Outbound HTTP requires HTTPS, hostname allowlists, SSRF protections, bounded timeouts and sizes, and redacted token-bearing paths in logs and persisted errors. Webhooks require provider authentication, replay protection, and idempotent event records.

The unused natural-language SQL method in `PolicyQueryService` must not be exposed as an endpoint.

## Exports and secrets

Neutralize spreadsheet formula injection in CSV and XLSX exports. Export generation and download are separate auditable operations.

Production secrets live in the approved secret manager—never source control, images, logs, browser responses, templates, or portable backups. Protect OIDC credentials, Gmail encryption key, Gemini API key, provider credentials, session/CSRF material, and database/storage/scanner credentials. Never commit credential files or Gemini-key-shaped artifacts at the repository root; dev keys belong in environment variables or ignored `.streamlit/secrets.toml` only.

## Logging, audit, and telemetry

Structured logs use request/correlation ID, route, status, duration, job ID, and safe user identifier. Redact cookies, authorization headers, OAuth material, CSRF tokens, credential-bearing URLs, form bodies, upload content, document bytes, and customer/policy identifiers except approved hashed or allowlisted metadata. Application audit and telemetry remain separate from infrastructure logs; continue allowlisted audit metadata and telemetry redaction.

## Container and dependency security

Production containers run non-root with minimal dependencies and read-only root filesystem where supported. Harden `.dockerignore` against secrets, databases, logs, PDFs, backups, and OAuth material. Pin production dependencies and vendored browser assets; CI runs dependency auditing, static analysis, and container scanning.

## Production acceptance criteria

Before workflow cutover, tests must cover authentication and session lifecycle, OAuth replay and open redirects, CSRF for native and HTMX requests, capability and ownership matrices, recent-auth and confirmation binding, XSS attempts, security headers, rate limits, upload and malware cases, artifact authorization, stale-version and idempotency conflicts, duplicate worker delivery, provider reconciliation, export formula injection, SSRF protections, backup safety cases, and log/error/audit redaction.

Run dedicated security review before first public staging exposure, before first production write workflow, and before restore is enabled.

## Incident expectations

On suspected session or credential compromise: revoke affected sessions, rotate relevant secrets, disable affected provider operations, preserve sanitized evidence, audit the response. On malicious upload: quarantine, record safe outcome, follow retention policy without exposing content to templates or processors. On ambiguous external side effect: stop automatic retry and reconcile using provider identifiers. On authorization bypass or sensitive-data disclosure: disable affected feature and return workflow to Streamlit while remediation proceeds. Detailed runbooks: [`OPERATIONS.md`](OPERATIONS.md).
