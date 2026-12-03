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
- `GET /` → local sign-in (requires `APP_PASSWORD` in non-production)
- `POST /auth/local-login` → sets `coi_session` (dev) / `__Host-coi_session` (prod cookie name)
- `GET /dashboard` → authenticated shell (CSS/JS/HTMX from `/static`)
- `POST /auth/logout`

Production startup uses `validate_web_settings` (fail closed). Sessions are **DB-backed** (`web_sessions` / `app_users`, Alembic schema). Local SQLite creates those tables on boot; Postgres expects Alembic-applied schema. In-memory sessions remain only when no DB pool is configured (test helpers).

Security middleware also enforces TrustedHost (`WEB_ALLOWED_HOSTS`), request body caps (`WEB_MAX_REQUEST_BYTES` + upload path overrides), and CSRF via `X-CSRF-Token` / urlencoded / multipart `_csrf`. Mutation/auth **rate limiting** remains on Python for now.

### Browser smoke (manual)

From repo root (PowerShell), with Cargo on `PATH`:

```powershell
$env:Path = "$env:USERPROFILE\.cargo\bin;$env:Path"
$env:APP_PASSWORD = "dev-secret"
# optional: $env:TNI_STATIC_DIR = (Resolve-Path .\web\static)
cargo run -p tni-web --manifest-path rust\Cargo.toml
```

Open http://127.0.0.1:8081/ → sign in locally → `/dashboard` should show the rail/nav and load `/static/css/shell.css` + HTMX.

Pointing existing Playwright at Rust (when ready): start `tni-web` as above, then run e2e with `BASE_URL=http://127.0.0.1:8081` (fixtures today assume Python login helpers / seed; full e2e parity is not claimed yet). Keep Python uvicorn on `:8080` during coexistence.