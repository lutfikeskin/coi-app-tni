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

[auth]
redirect_uri = "https://<your-streamlit-app>.streamlit.app/oauth2callback"
cookie_secret = "<strong-random-secret>"
client_id = "<google-oauth-client-id>"
client_secret = "<google-oauth-client-secret>"
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"

# Gmail API draft creation uses a separate OAuth redirect back to the app root.
# The same Google OAuth client can be reused if this redirect URI is authorized.
GMAIL_OAUTH_REDIRECT_URI = "https://<your-streamlit-app>.streamlit.app"
# Optional if different from [auth].
# GMAIL_OAUTH_CLIENT_ID = "<gmail-oauth-client-id>"
# GMAIL_OAUTH_CLIENT_SECRET = "<gmail-oauth-client-secret>"
```

Google login controls app access. `ADMIN_EMAILS` are approved as admins automatically, `AUTO_APPROVED_DOMAINS` are approved as users automatically, and all other Google accounts wait in the Settings approval queue. Gmail draft creation requests per-session Gmail authorization and does not persist refresh tokens.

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
