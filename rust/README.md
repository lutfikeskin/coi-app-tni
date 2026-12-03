# Rust backend workspace (migration)

Strangler-fig port of the Python FastAPI backend. Python remains production authority until ExecPlan cutover gates pass.

See [`docs/execplans/rust-backend-migration.md`](../docs/execplans/rust-backend-migration.md).

## Crates

| Crate | Mirrors |
|---|---|
| `tni-web` | `web/` |
| `tni-core` | `core/` (includes `platform::config` settings) |
| `tni-modules` | `modules/` |
| `tni-worker` | `worker/` |
| `tni-integrations` | `integrations/` |

## Build / run

From `rust/` (ensure Cargo is on `PATH`):

```powershell
$env:Path = "$env:USERPROFILE\.cargo\bin;$env:Path"
cargo test
cargo run -p tni-web
```

Default bind: `127.0.0.1:8081` (`TNI_HTTP_HOST` / `TNI_HTTP_PORT`, or `WEB_HOST` / `WEB_PORT`).

Routes currently on Rust:

- `GET /health/live` → `{"status":"ok"}`
- `GET /health/ready` → DB probe (`DATABASE_URL` or local `SQLITE_DB_PATH`)
- `GET /static/*` → shared Python `web/static` (set `TNI_STATIC_DIR` to override discovery)
- `GET /` → sign-in (Google when `GOOGLE_OAUTH_*` set; local when `APP_PASSWORD` in non-production)
- `GET /auth/login` → Google OIDC authorize redirect (PKCE S256 + nonce; `coi_auth_attempt` cookie)
- `GET /auth/callback` → Google OIDC callback → session / pending / denied
- `POST /auth/local-login` → sets `coi_session` (dev) / `__Host-coi_session` (prod cookie name)
- `GET /dashboard` → authenticated shell (CSS/JS/HTMX from `/static`)
- `GET /policies/process` → Process Policies (queue from DB jobs; upload when FS store configured)
- `GET /policies/process/queue/status` → HTMX queue fragments from DB state
- `POST /policies/process/uploads` → multipart PDF → durable `queued` job + quarantined artifact (CSRF); fails closed without storage (`artifact.storage_unavailable` / `artifact.s3_not_ported`)
- `GET /policies/process/manual` → honest stub (manual entry not ported)
- `POST /auth/logout`

Production startup uses `validate_web_settings` (fail closed). Sessions are **DB-backed** (`web_sessions` / `app_users`, Alembic schema). Local SQLite creates those tables on boot; Postgres expects Alembic-applied schema. In-memory sessions remain only when no DB pool is configured (test helpers).

Security middleware also enforces TrustedHost (`WEB_ALLOWED_HOSTS`), request body caps (`WEB_MAX_REQUEST_BYTES` + upload path overrides), CSRF via `X-CSRF-Token` / urlencoded / multipart `_csrf`, and in-process rate limiting (Redis when `REDIS_URL` is set). Client IP for rate-limit keys uses `ConnectInfo` plus `WEB_FORWARDED_ALLOW_IPS` (X-Forwarded-For trusted only from allowlisted peers).

### Browser smoke (manual)

From repo root (PowerShell), with Cargo on `PATH`:

```powershell
$env:Path = "$env:USERPROFILE\.cargo\bin;$env:Path"
$env:APP_PASSWORD = "dev-secret"
$env:WEB_EXTRACTION_JOBS_INLINE = "1"
$env:WEB_ARTIFACT_DIR = (Join-Path $PWD "data\artifacts")
# optional: $env:TNI_STATIC_DIR = (Resolve-Path .\web\static)
cargo run -p tni-web --manifest-path rust\Cargo.toml
```

1. Open http://127.0.0.1:8081/ → sign in locally.
2. `/dashboard` should show the rail/nav and load `/static/css/shell.css` + HTMX.
3. **Process Policies**: with the env above, upload is enabled. Drop a PDF → redirect with `uploaded=1` and a **Queued** row (job stays queued; Gemini is not run).
4. Without `WEB_ARTIFACT_DIR`, upload stays disabled / create returns `artifact.storage_unavailable`. S3-only → `artifact.s3_not_ported`.
5. Review/save and extraction execution still require Python on `:8080` (or a later Rust worker slice).

Keep Python uvicorn on `:8080` during coexistence.

## Playwright smoke (Rust strangler)

Python E2E (`pytest -m e2e`) still boots **uvicorn** on a free port. For Rust coexistence, run a dedicated smoke that starts `tni-web` (prefers `:8081`, falls back if busy). Keep a normal Python app on `:8080` if you are developing side-by-side.

```powershell
$env:Path = "$env:USERPROFILE\.cargo\bin;$env:Path"
# Prefer bundled Chromium when Edge channel is unavailable:
$env:PLAYWRIGHT_BROWSER_CHANNEL = "none"
# Project venv (adjust path if your venv lives in this worktree):
& "C:\Users\Lutfy\Projects\coi-app-tni\.venv\Scripts\python.exe" -m pytest tests/e2e/test_rust_strangler_smoke.py -m "e2e and e2e_rust" -v
```

Env the helper sets: `APP_PASSWORD` (= e2e `LOCAL_PASSWORD` / `development-secret`), `TNI_HTTP_PORT` (8081 preferred), `SQLITE_DB_PATH` (temp), `TNI_STATIC_DIR` → `web/static`, high rate-limit caps for smoke. Override port with `E2E_RUST_PORT`.

Covers local login → dashboard + `/static`, and Process Policies empty/degraded markers. Full Python e2e upload/review flows remain uvicorn-only.

