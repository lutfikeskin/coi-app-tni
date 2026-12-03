# ExecPlan: Rust Backend Migration

Status: phase 3 Google OIDC JWS/JWKS + DB web_auth_attempts; Process Policies execute stub (no Gemini)  
Worktree: `C:\Users\Lutfy\.cursor\worktrees\coi-app-tni\rust-backend-migration`  
Branch: `feat/rust-backend-migration`  
Last updated: 2026-12-03

## Goals

- Migrate the **entire** TNI COI AMS backend from Python/FastAPI to Rust **without capability loss**.
- Preserve HTTP, Jinja/HTMX presentation contracts, auth/CSRF/CSP, tenant isolation, canonical policy domain, extraction pipeline, durable jobs, Postgres/Alembic authority, MinIO/S3, Redis, and the optional agent plugin boundary.
- Prefer a **strangler-fig** coexistence: Python stays intact while Rust takes over surface area behind the same contracts.
- Keep deployment **host-neutral** (Railway today, private self-host later).
- **No silent capability drop**: every Python route, job, validator reason code, and security rule must be tracked until parity is proven or an explicit, reviewed cut is recorded.

## Non-goals (this kickoff and early phases)

- Rewriting or deleting the Python backend in the original worktree.
- Big-bang cutover before parity evidence exists.
- Replacing Jinja templates / HTMX 4 / browser UX in the same effort.
- Retraining extraction models or adding a second AI provider “for abstraction.”
- Full OCR / generic document-platform expansion (same non-goals as `AGENTS.md`).
- Claiming parity that has not been verified by tests.

## Inventory snapshot (Python baseline, this worktree)

Counts are from the kickoff inventory; refresh when the Python side moves.

| Area | Count / notes |
|------|----------------|
| Route modules (`web/routes/*.py`) | 24 (incl. optional agent/assistant/bitrix_chat) |
| Route decorators | ~157 |
| Presenters | 17 |
| Templates | ~168 (33 pages, 126 fragments, + shell/macros/auth) |
| Security modules | 7 (`web/security`) + security middleware |
| Core Python modules | ~172 |
| Product modules | `extraction`, `coi`, `cancellation`, `no_loss`, + `pdf_form.py` (~60 files) |
| Celery tasks | 6 (`ops.operational_smoke`, `jobs.execute`, `jobs.reconcile`, `jobs.cleanup_artifacts`, `bitrix.sync_changed`, `bitrix.sync_full`) + optional `worker.bitrix_bot` process |
| Integrations | Bitrix, agent runtime, BigQuery |
| Alembic migrations | 54 |
| ORM models (core) | ~50+ tenant/operational tables |
| Pytest files | ~203 (`test_*.py`) |
| Web contract tests | 24 `test_web_*.py` |
| E2E browser tests | 17 under `tests/e2e/` |
| Page contracts | `docs/page-contracts/` (authoritative UX/HTTP expectations) |

### Critical acceptance surfaces

- App factory + middleware: `web/app.py`, `web/middleware/security.py` (CSP, CSRF, sessions, rate limits, trusted hosts).
- Health: `GET /health/live`, `GET /health/ready`.
- HTMX contracts: `tests/test_web_htmx_contracts.py`, `tests/test_web_htmx_requests.py`, Playwright `tests/e2e/`.
- Auth/sessions: `tests/test_web_auth.py`, `tests/test_web_sessions.py`, `tests/test_web_rate_limit.py`.
- Extraction pipeline + canonical writer: module tests + `tests/test_canonical_policy*.py`, accuracy suite (live gated).
- Jobs/outbox: `tests/test_job_*.py`, concurrency markers.
- Optional agent boundary: `tests/test_optional_agent.py`, `core/platform/plugins.py`.
- Production config: `tests/test_production_config.py`, `core/platform/production.py`.
- Page contracts under `docs/page-contracts/`.

### Extraction pipeline (must preserve)

```text
preflight → route → product module → AI provider → validate
→ optional verifier → canonicalize
```

Strategies: `ONE_SHOT` (default), `TARGETED`. Validation outcomes: `PASS` / `REVIEW` / `BLOCK` with reason codes. One targeted verifier pass max.

## Architecture mapping (Python → Rust)

### Stack choice (pragmatic)

| Concern | Choice | Why |
|---------|--------|-----|
| HTTP | **Axum** + Tower | Mature async, middleware composition close to Starlette patterns |
| Async runtime | **Tokio** | Ecosystem default |
| DB | **SQLx** (Postgres primary; SQLite for local-dev parity) | Compile-time checked queries optional later; no ORM lock-in; Alembic remains schema authority initially |
| Templates | **minijinja** (phase: HTTP parity) | Closest Jinja2 semantics among Rust engines; keep template files shared or mirrored |
| Jobs | Tokio workers + Redis broker (phase: jobs); Celery remains until cutover | Strangler: Python Celery can execute jobs while Rust owns HTTP, or vice versa |
| S3/MinIO | AWS SDK for Rust / compatible S3 client | Host-neutral object storage |
| Config | Env-based structs (mirrors `WebSettings` / `RuntimeSettings`) | Same `.env` / Railway variables |
| Tracing | `tracing` + `tracing-subscriber` | Structured logs without PII |

Alembic/Postgres remain authoritative for schema through early phases. Do **not** invent a parallel schema. Later: either keep Alembic (Python) for migrations or introduce a reviewed sqlx/refinery migration bridge that applies the **same** SQL.

### Crate map (`rust/`)

```text
rust/
  Cargo.toml                 # workspace
  README.md                  # build/run (tracked)
  crates/
    tni-core/                # ← core/ (domain, platform config, canonical policy, AppRuntime)
    tni-modules/             # ← modules/ (extraction, coi, cancellation, no_loss, pdf)
    tni-integrations/        # ← integrations/ (bitrix, agent, bigquery); optional agent via feature/plugin
    tni-worker/              # ← worker/ (job consumer + beat-equivalent scheduler)
    tni-web/                 # ← web/ (axum routes, middleware, presenters, template wiring)
```

Config loading lives in `tni-core::platform::config::WebSettings` (env-compatible with Python `.env` keys).

Module layout inside crates should keep Python names discoverable (`platform`, `canonical_policy`, `extraction`, …).

### Strangler approach

1. Rust serves `/health/*` and expands route-by-route (or mount-by-mount).
2. Reverse proxy / process choice can dual-run: Python on `:8080`, Rust on `:8081`, then flip.
3. Shared Postgres, Redis, MinIO; no dual-write of domain truth.
4. Delete Python modules only after checklist rows are **verified** and a cutover note is recorded.

## Phased plan

### Phase 0 — Kickoff (this document + scaffold)

- [x] Reuse worktree/branch `feat/rust-backend-migration`
- [x] Inventory Python backend
- [x] ExecPlan
- [x] Rust workspace stubs + health vertical (`cargo test --workspace`)
- [ ] Baseline commit of `rust/` scaffold (optional but recommended)

### Phase 1 — Platform

- [x] Config parity with `WebSettings` critical env keys + production validation matrix (`tni-core::platform::{config,production}`)
- [ ] Full `RuntimeSettings` surface (retention, Bitrix interval, COI holders path, …) beyond keys already on `WebSettings`
- [~] DB pool (Postgres + SQLite local for ready probe + auth tables); unit-of-work pattern still deferred
- [ ] Artifact store (FS + S3), malware scanner **runtime** (URL validation only today)
- [x] Security middleware MVP: request IDs, CSP/COOP/CORP/Referrer/Permissions-Policy, CSRF (header + urlencoded `_csrf`), cookie names
- [x] DB-backed `web_sessions` + `app_users` local-login persistence (Alembic-aligned; SQLite `CREATE IF NOT EXISTS` for local only)
- [x] TrustedHost (`WEB_ALLOWED_HOSTS`), body limits (`WEB_MAX_REQUEST_BYTES` + upload path caps), multipart CSRF `_csrf` fallback
- [x] Redis/memory mutation+auth rate limiting (`tni-web` memory + Redis when `REDIS_URL` set; HTTP 429 + X-RateLimit-* tests)
- [ ] Plugin boundary for optional agent (feature flag / dynamic load policy mirroring `plugins.py`)

### Phase 2 — Domain

- Canonical policy contract + writer (provider-neutral)
- Policy revision / projection rules
- Customer / party / tenant isolation invariants
- Coverage ontology + normalization ports
- COI / cancellation / no-loss generators behind module crates

### Phase 3 — HTTP parity

- [~] Shared `web/static` + shell/auth smoke templates (local login → dashboard with CSS/JS/HTMX)
- [~] Process Policies page + queue poll + durable job list/create (`jobs`/`artifacts`/`job_outbox`; FS store via `WEB_ARTIFACT_DIR`)
- Route inventory checklist → implement full page vs HTMX fragment responses
- Presenter view-models + minijinja templates (reuse `web/templates` where possible; `url_for`/macros still Python)
- Auth (local done; Google OIDC in progress on branch), Gmail OAuth flows
- Preserve draft versions, generation idempotency, error envelopes

### Phase 4 — Extraction + jobs

- [x] Durable job create + outbox row + claim/execute stub (honest `provider.not_ported`; optional `TNI_EXTRACTION_FAKE_PROVIDER`)
- [~] Inline dispatch when `WEB_EXTRACTION_JOBS_INLINE` (web upload → execute); worker one-shot outbox drain
- Pipeline port with same reason codes and verifier cap
- Gemini adapter isolation (SDK types do not leak)
- Durable jobs / outbox / leases; cancel/retry/discard HTTP still deferred
- Worker binary + scheduled reconcile/cleanup/Bitrix sync (loop/beat still deferred)

### Phase 5 — Cutover

- Proxy flip / single process
- Run full web + e2e suites against Rust
- Production config validation + ops docs update
- Retire Python server/worker only after signed checklist

## Capability / parity checklist (living)

Mark each: `todo` → `rust-stub` → `implemented` → `parity-tested`.

- [x] Health live/ready (scaffold + tests; expand production validation later)
- [x] Security headers / CSP / COOP / CORP (MVP; HSTS in production) — `parity-tested` for header presence via `cargo test -p tni-web`
- [x] CSRF + origin checks (header + urlencoded + multipart `_csrf`)
- [x] TrustedHost + body size limits (Content-Length reject + CSRF buffer cap; upload path map ready)
- [x] Sessions (cookie names, idle/absolute timeouts, token hash, revoke; DB `web_sessions` — memory only if no pool)
- [~] Auth local + Google OIDC (PKCE/S256, nonce, RS256 JWS vs JWKS, admin/auto-approve/pending/denied; DB `web_auth_attempts`) — Gmail OAuth deferred
- [~] Shell smoke (`/dashboard` + shared `web/static` + HTMX/CSS/JS) — full page/fragment parity + icon macros + notification bell deferred
- [~] Process policies (`GET /policies/process`, queue HTMX, `POST /uploads` → create + inline execute stub) — Gemini, S3, review/save, cancel/retry/discard, manual entry deferred
- [ ] Database / customers / reports
- [ ] COI compose / preview / delivery / Gmail
- [ ] Cancellation + no-loss letters
- [ ] Notifications
- [ ] Policy cancellations
- [ ] Document verification
- [ ] Evaluation corpus (admin)
- [ ] Bitrix premiums / contacts / cancellations
- [ ] Audit + telemetry
- [ ] Settings
- [ ] Optional agent + assistant admin + bitrix chat
- [ ] Extraction pipeline end-to-end
- [ ] Celery-equivalent tasks + beat schedule
- [ ] Alembic schema compatibility
- [ ] Tenant isolation on all tenant-owned paths
- [ ] Identifier / PII logging rules

## Risk register

| Risk | Impact | Mitigation |
|------|--------|------------|
| Gemini provider SDK / transport differences | Extraction drift | Thin adapter; golden/fixture parity; accuracy baseline comparison |
| PDF preflight / fill / sandbox | Document defects | Port existing pdf ops carefully; keep Python PDF path longer if needed |
| Jinja → minijinja gaps | HTMX fragment mismatches | Shared templates where possible; contract tests per fragment |
| Celery semantics (leases, time limits, beat TZ) | Lost/duplicate jobs | Keep Python workers during HTTP migration; port with concurrency tests |
| SQLite local vs Postgres prod | False-green local | Explicit dialect tests; never treat SQLite as migration source |
| SQLAlchemy lazy patterns → SQLx | N+1 / txn boundary bugs | Port unit-of-work; provider calls outside DB txns |
| Optional agent plugin boundary | Hard dependency creep | Feature flags + boot-without-agent test |
| Dual-running write races | Data corruption | Single writer per aggregate; feature flags per route group |
| Scope underestimation | Silent drops | Checklist + “no silent capability drop” rule |

## Verification strategy

1. **Unit parity**: port critical pure functions with same fixtures (canonical serialize, validators, ontology).
2. **HTTP contract tests**: reuse/adapt `tests/test_web_*.py` ideas as Rust tests and/or keep Python tests pointed at Rust via `BASE_URL`.
3. **Playwright e2e**: existing `tests/e2e/` against Rust server once auth + shell + target flows work.
4. **Job/concurrency**: port `concurrency` marked tests against Rust worker + Postgres.
5. **Extraction**: frozen baseline `tests/accuracy_baseline.json`; no universal accuracy claims.
6. **Production**: `validate_production_environment` equivalent before enabling prod traffic.

Never mark a checklist row `parity-tested` without a recorded command + result.

## Rule: no silent capability drop

If a Python behavior will not be ported in the current slice:

1. Name it in this ExecPlan (or a dated addendum).
2. State temporary owner (Python still serves it).
3. Do not delete the Python path until a replacement is `parity-tested` **or** an explicit product decision retires it.

## Phase progress notes (2026-12-03)

- Rust `WebSettings::from_map` / `validate_production_environment` cover the critical Python fail-closed matrix (SERVICE_ROLE, Postgres TLS, Redis, S3, telemetry salt, malware URL or allow-all, forwarded IPs, APP_PASSWORD ban in prod, inline jobs forced off in prod).
- DB sessions: `tni_core::WebSessionService` + `AppUserService` persist to existing `web_sessions` / `app_users` (no new Alembic migration). Local SQLite ensures those tables via `platform::schema::ensure_sqlite_auth_tables`. Postgres remains Alembic-authoritative.
- Smoke path: `GET /` → `POST /auth/local-login` (upserts AppUser, inserts hashed session) → `GET /dashboard` → logout revokes row. CSRF still bound to session `csrf_token`.
- Shared static: `ServeDir` mounts the Python `web/static` tree (override with `TNI_STATIC_DIR`). Auth + dashboard templates load tokens/shell CSS, app/shell/navigation JS, HTMX 4, csrf meta (`public, max-age=3600`).
- Shell smoke template is a thin minijinja port (literal `/static/...` paths; no Jinja `url_for` / `macros/ui.html` yet). Notification bell / gmail / agent panels omitted to avoid unported HTMX targets. Admin nav subset only.
- Process Policies (Rust): lists actor `extraction.process_pdf` jobs from DB; upload enabled when `WEB_EXTRACTION_JOBS_*` + `WEB_ARTIFACT_DIR`; create writes `jobs` + `job_outbox` + quarantined `artifacts`. With inline flag, upload then `dispatch_job` (actor-scoped claim → running → failed/`provider.not_ported` or fake succeeded). No Gemini. S3-only configs fail closed (`artifact.s3_not_ported`). Missing storage → `artifact.storage_unavailable`.
- Fake provider: `TNI_EXTRACTION_FAKE_PROVIDER` forced off in production `from_map`; `validate_web_settings` rejects if somehow still set. Synthetic summary only (no PASS/canonical invent).
- `tni-worker`: one-shot drain of pending `job.execute` outbox via same executor (system claim, no actor filter).
- Intentional gaps vs Python: Gemini/real provider, continuous worker loop/beat, S3 adapter, review/save/skip, cancel/retry/discard HTTP, manual persist, run detail, malware scan, Gmail OAuth, capability-filtered POLICY_WRITE.
- Verify: `cargo test --workspace` from `rust/`. Smoke: `APP_PASSWORD` + `WEB_EXTRACTION_JOBS_INLINE=1` + `WEB_ARTIFACT_DIR` → upload → Failed/`provider.not_ported` (or Ready to review with `TNI_EXTRACTION_FAKE_PROVIDER=1`).

## Recommended next implementation slices (ordered)

1. Durable job execute / provider path toward extraction parity (fake/stub already may exist — land Gemini adapter or expand fake ONE_SHOT preflight with measured contracts).
2. Gmail OAuth / consent-on-login parity (still Python-owned).
3. Job cancel/retry/discard + review/save fragments; S3 artifact adapter.
4. Live Redis CI + Postgres session/auth-attempt verification.
5. Broader Playwright page contracts on `:8081`.

## Slice progress log

| Date | Slice | Result |
|------|-------|--------|
| 2026-12-03 | Config + production validation | WebSettings expanded toward Python env keys; validate_production_environment / validate_web_settings with unit matrix (cargo test -p tni-core) |
| 2026-12-03 | Security middleware MVP | CSP/COOP/CORP/Referrer/Permissions-Policy (+ HSTS prod); CSRF header + urlencoded + multipart fallback; in-memory→DB sessions (app_users/web_sessions); TrustedHost + BodyLimit; local login + dashboard stub |
| 2026-12-03 | Shared static + shell smoke | ServeDir on `web/static`; auth/shell templates load CSS/JS/HTMX; csrf meta; `tests/static_shell.rs`; cargo test --workspace green |
| 2026-12-03 | Verification | cargo test --workspace green (core config/production + web auth_security + middleware_guards + static_shell + health) |
| 2026-12-03 | Playwright rust smoke | `tests/e2e/test_rust_strangler_smoke.py` + `support/rust_server.py` (prefer :8081); documents coexistence with Python :8080 |
| 2026-12-03 | Redis/memory rate limiting | `security/rate_limit.rs` wired into middleware; memory unit + HTTP 429 tests; Redis when `REDIS_URL` set |
| 2026-12-03 | Process Policies page/queue | `GET /policies/process` + queue status HTMX empty/degraded; upload POST honest 404; `tests/process_policies.rs`; cargo test --workspace green |
| 2026-12-03 | Google OIDC + client IP | `/auth/login`+`/auth/callback` PKCE/nonce; Fake exchanger HTTP tests; `WEB_FORWARDED_ALLOW_IPS` + ConnectInfo; spoof-rejection rate-limit tests; cargo test --workspace green |
| 2026-12-03 | Google ID-token JWS + DB auth attempts | RS256 verify vs JWKS (local keypair fixture); `WebAuthAttemptService` + SQLite `web_auth_attempts`; Fake exchanger retained; cargo test --workspace green |
| 2026-12-03 | Durable job list/create | `ExtractionJobService` list+create; FS `WEB_ARTIFACT_DIR`; SQLite job tables helper; queue renders DB rows; multipart upload → queued; `artifact.storage_unavailable` / `artifact.s3_not_ported`; cargo test --workspace green |
| 2026-12-03 | Inline/worker execute stub | `ExtractionJobExecutor` claim+fail/`provider.not_ported` or `TNI_EXTRACTION_FAKE_PROVIDER` synthetic success; upload inline dispatch; worker outbox drain; prod rejects fake; cargo test --workspace |

## Explicit gaps vs Python (still Python-owned / deferred)

- Gmail OAuth / consent-on-login during Google sign-in (access/refresh token persistence).
- Live Redis integration test in CI (unit/memory + optional REDIS_URL path implemented; CI may not run Redis).
- Full Starlette session resolve/audit touch commits against Postgres in production topology (SQLite auth tables are local-dev only; Postgres path exists in WebSessionService / WebAuthAttemptService but needs live PG verification).
- Upload malware scanner wiring at request edge.
- Optional agent plugin validate_environment beyond fail-closed bitrix-bot role.
- Full shell/nav/templates parity with `web/templates` (auth + shell base + dashboard + Process Policies smoke via minijinja; no `url_for`/`macros/ui.html`, no notification bell/gmail/agent panels).
- Gemini extraction execute, S3 artifact IO, review editors/save/skip, manual entry persist, run detail, job cancel/retry/discard HTTP (Python-owned). Rust can queue jobs + FS quarantine; fake/stub execute may land separately.


## References

- `AGENTS.md` — product/architecture rules
- `docs/page-contracts/` — page/flow contracts
- `docs/OPERATIONS.md`, `docs/SECURITY.md`, `docs/EXTRACTION.md`, `docs/DATABASE.md`
- `rust/README.md` — build/run for the Rust workspace
