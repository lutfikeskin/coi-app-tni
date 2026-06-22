# TNI COI App

Internal Streamlit app for Truckers National Insurance COI generation and policy-document extraction.

This repository is the stable deployment copy of the larger InsuranceProject codebase. Keep it focused on the working Streamlit app used by the company today. Feature development, batch-upload redesign, and the future HTMX/Jinja frontend continue in the main `InsuranceProject` repository.

## Scope

- Streamlit app entrypoint: `app.py`
- COI workflow: `views/create_coi.py`, `modules/coi/`, `data/coi_holders.json`
- Policy extraction: `modules/extraction/`
- Database and services: `core/`
- Tests: `tests/`

## Local Run

1. Create and activate a Python environment.
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Set `GEMINI_API_KEY` in your shell or Streamlit secrets.
4. Start the app:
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
```

The Google OAuth client must allow the exact `GOOGLE_OAUTH_REDIRECT_URI` above. Google login controls app access and asks for Gmail draft permission in the same consent flow. `ADMIN_EMAILS` are approved as admins automatically, `AUTO_APPROVED_DOMAINS` are approved as users automatically, and all other Google accounts wait in the Settings approval queue. Gmail uses offline OAuth so the app can refresh Google credentials during the browser session. Returning users see the account picker without a forced consent screen; first-time users or users missing a refresh token may need to sign in with Google again if Gmail email stops working.

COI delivery creates Gmail drafts; it never sends messages directly. Draft operations are persisted and resumable, use deterministic message IDs to prevent duplicates after interrupted responses, and process bulk work sequentially. PDF bytes are retained for `COI_DRAFT_PDF_RETENTION_DAYS` (default 30); operation metadata is retained for `COI_DRAFT_OPERATION_RETENTION_DAYS` (default 365). Invalid recipients are blocked, while a blank-recipient draft requires explicit confirmation.

Critical authenticated actions are recorded in the separate `audit_events` table and are visible only to admins on the Audit Log page. The default retention is 365 days. Audit records contain user identity, action/result, safe object references, and redacted metadata; they never contain OAuth tokens, API keys, PDFs, email bodies, recipient addresses, complete policy payloads, policy numbers, VINs, or license numbers. Gmail activity records draft creation only because the final send occurs in Gmail.

Do not commit `.streamlit/secrets.toml`, local SQLite files, extraction cache, logs, or generated COI PDFs.

## Runtime Files

The app creates local runtime files when used outside Streamlit Cloud:

- `insurance_data.db`
- `.cache/extraction_cache/`
- `logs/app.log`
- generated COI PDFs

These are intentionally ignored by git.

## Maintenance Policy

This repo should receive only production-safe fixes needed by the internal COI app. Larger product work should happen in `InsuranceProject`, then be selectively cherry-picked or manually ported here only when the internal app needs it.
