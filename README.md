# TNI COI App

Internal Streamlit app for Truckers National Insurance COI generation and policy-document extraction.

## Development branches

**Production branch:** `main` — the live Streamlit deployment continues to track this branch.

**Frontend migration branch:** `feat/htmx-jinja-migration` — the approved FastAPI, Jinja2, and HTMX replacement is developed here without changing the production deployment. Any hosted preview must use a separate staging service and hostname.

Former experimental HTMX branches and `codex/google-oauth-gmail-drafts-latest` are historical references only and must not be merged into the current migration.

For mandatory agent constraints, see [`AGENTS.md`](AGENTS.md). Use [`docs/README.md`](docs/README.md) for repository navigation, [`docs/CHANGE_IMPACT.md`](docs/CHANGE_IMPACT.md) for cross-module checks, and [`docs/TESTING.md`](docs/TESTING.md) for verification. The roadmap lives in [`docs/TODO.md`](docs/TODO.md); the frontend strategy and controls are documented in [`docs/FRONTEND_STRATEGY.md`](docs/FRONTEND_STRATEGY.md), [`docs/WEB_ARCHITECTURE.md`](docs/WEB_ARCHITECTURE.md), [`docs/SECURITY.md`](docs/SECURITY.md), and [`docs/RUNBOOK_WEB.md`](docs/RUNBOOK_WEB.md).

## Scope

- Streamlit app entrypoint: `app.py`
- COI workflow: `views/create_coi.py`, `views/coi/` (holder, preview, bulk, Gmail UI), `views/coi/policy_picker.py`, `modules/coi/`, `data/coi_holders.json`
- Policy search UI: `core/policy_search.py`, `views/policy_search_ui.py` (shared by Database and Create COI)
- Policy extraction: `modules/extraction/`
- Database and services: `core/`
- Tests: `tests/`

## Local Run

1. Check out `main` (see **Development branch** above).
2. Create and activate a Python environment.
3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
4. Set `GEMINI_API_KEY` in your shell or Streamlit secrets.
5. Start the app:
   ```bash
   streamlit run app.py
   ```

## Streamlit Cloud Deployment

Use `app.py` as the Streamlit entrypoint.

Required secrets:

```toml
GEMINI_API_KEY = "..."

ADMIN_EMAILS = "owner@example.com"
AUTO_APPROVED_DOMAINS = "trusted-domain.com,another-domain.com"
AUDIT_RETENTION_DAYS = "365"

GOOGLE_OAUTH_CLIENT_ID = "<google-oauth-client-id>.apps.googleusercontent.com"
GOOGLE_OAUTH_CLIENT_SECRET = "<google-oauth-client-secret>"
GOOGLE_OAUTH_REDIRECT_URI = "https://<your-streamlit-app>.streamlit.app"
GMAIL_TOKEN_ENCRYPTION_KEY = "<url-safe-fernet-key>"

BITRIX_WEBHOOK_URL = "https://<your-domain>.bitrix24.com/rest/<user>/<token>/"
BITRIX_AUTO_SYNC = "1"
BITRIX_SYNC_INTERVAL_HOURS = "6"

[auth]
redirect_uri = "https://<your-streamlit-app>.streamlit.app/oauth2callback"
cookie_secret = "<strong-random-cookie-secret>"
client_id = "<google-oauth-client-id>.apps.googleusercontent.com"
client_secret = "<google-oauth-client-secret>"
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"

[auth.client_kwargs]
scope = "openid profile email"
```

Register both exact redirect URIs on the same Google OAuth web client: the root `GOOGLE_OAUTH_REDIRECT_URI` for Gmail connection and `/oauth2callback` for native Streamlit login. Basic Google login uses only OIDC identity scopes and Streamlit's 30-day signed browser cookie. `ADMIN_EMAILS` are approved as admins automatically, `AUTO_APPROVED_DOMAINS` are approved as users automatically, and all other Google accounts wait in the Settings approval queue.

Gmail compose permission is requested separately and only when the user selects **Connect Gmail**. The refresh token is encrypted with `GMAIL_TOKEN_ENCRYPTION_KEY` and restored across browser sessions and app restarts. Generate a Fernet key with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`; keep it stable and outside source control. Normal logout preserves Gmail authorization, while **Disconnect Gmail** revokes and removes it. Move the OAuth consent configuration from Testing to Production to avoid Google's seven-day refresh-token expiration for external test apps; an unverified production app still shows Google's warning and remains subject to its user cap.

Bitrix premium sync uses `BITRIX_WEBHOOK_URL` (inbound REST webhook). Set `BITRIX_AUTO_SYNC=1` to run scheduled sync in a background thread while the app is running; the first sync runs immediately on startup, then `BITRIX_SYNC_INTERVAL_HOURS` (default `6`) between cycles. Each cycle fetches Bitrix deals, matches exact policy numbers, and **applies auto-matched premiums** automatically (protected extraction/manual premiums are skipped). On SQLite, the scheduler and Streamlit pages share one database file with a single writer lock—sync cycles use a dedicated short-lived session per run. Extraction- and manual-sourced display premiums are never overwritten; Bitrix still caches CRM premium in `bitrix_premium*` and `external_premium_snapshots` for comparison. Bitrix fills empty display premiums and updates `bitrix_deal_id` metadata on matches. Use Admin → Bitrix Premiums for manual preview/review of non-auto matches and **Sync now**. One-shot CLI: `python scripts/run_bitrix_sync.py`. Legacy rows with premium but no source: `python scripts/backfill_premium_source.py --apply`.

COI delivery creates Gmail drafts; it never sends messages directly. Draft operations are persisted and resumable, use deterministic message IDs to prevent duplicates after interrupted responses, and process bulk work sequentially. PDF bytes are retained for `COI_DRAFT_PDF_RETENTION_DAYS` (default 30); operation metadata is retained for `COI_DRAFT_OPERATION_RETENTION_DAYS` (default 365). Invalid recipients are blocked, while a blank-recipient draft requires explicit confirmation.

Critical authenticated actions are recorded in the separate `audit_events` table and are visible only to admins on the Audit Log page. The default retention is 365 days. Audit records contain user identity, action/result, safe object references, and redacted metadata; they never contain OAuth tokens, API keys, PDFs, email bodies, recipient addresses, complete policy payloads, policy numbers, VINs, or license numbers. Gmail credentials are excluded from downloadable backups. Gmail activity records draft creation only because the final send occurs in Gmail.

Do not commit `.streamlit/secrets.toml`, local SQLite files, extraction cache, logs, or generated COI PDFs.

## Runtime Files

The app creates local runtime files when used outside Streamlit Cloud:

- `insurance_data.db`
- `.cache/extraction_cache/`
- `logs/app.log`
- generated COI PDFs

These are intentionally ignored by git.

## Adding Extractable Coverage Types

Coverage extraction is ontology-driven. Add new coverage support in this order:

1. Add or update the canonical code in `core/coverage_ontology.py`, including family, line of business, limit structure, allowed limit fields, and policy-type constraints.
2. Add wording metadata in `core/coverage_extraction_vocabulary.py`: short `prompt_aliases`, deterministic `audit_patterns`, relevant `policy_types`, and whether the signal should have a limit.
3. Update normalization, display, COI payload, or persistence only when the new coverage changes behavior outside extraction.
4. Add unit tests for vocabulary filtering, prompt aliases, audit warnings, and any normalization/display behavior.
5. Add or update an accuracy fixture when a representative PDF is available. Run `pytest tests/ -v --ignore=tests/test_accuracy.py`; when `GEMINI_API_KEY` is available, run `ACCURACY_FORCE_REFRESH=1 pytest tests/test_accuracy.py -v`.

Do not add long carrier-specific wording lists directly to `modules/extraction/prompts.py`. Keep wording in the vocabulary or in the existing capped carrier-hint mechanism.

## Maintenance Policy

Active development lives on `main`. Production fixes and new features land here first; `codex/google-oauth-gmail-drafts-latest` is archived reference only.

The larger `InsuranceProject` repository may still feed ideas or shared patterns, but this repo is the working COI app—keep changes production-safe and update linked docs when behavior changes. Follow [`AGENTS.md`](AGENTS.md) for mandatory policy and [`docs/TESTING.md`](docs/TESTING.md) for verification.
