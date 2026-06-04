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

Required secret:

```toml
GEMINI_API_KEY = "..."
```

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
