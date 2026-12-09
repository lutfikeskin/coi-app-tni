# AGENTS.md

Agency management system for insurance documents: policy extraction with
Gemini, policy records, and COI / No Loss / Cancellation documents. FastAPI,
Jinja and vendored HTMX 4; PostgreSQL + Alembic; Celery workers. Production
runs on Railway and will move to self-hosting, so keep deployment and
configuration host-neutral. Branch from `main` and open a PR into `main`.

## Checks

CI runs these on every PR; run the focused tests while working and these
before you finish:

```bash
python -m pytest tests/ -q --ignore=tests/test_accuracy.py --ignore=tests/e2e
python -m ruff check <changed files> && python -m ruff format --check <changed files>
```

Architecture, layering, HTMX, migration and lint rules are enforced by
`tests/test_repository_rules.py`, `tests/test_architecture_boundaries.py`,
`ruff.toml` and `.github/workflows/`. When one fails, fix the code; don't
widen an allowlist without saying why.

## What no check catches

- Never call a live AI provider or spend money without the maintainer's
  explicit go-ahead; tests stay provider-free.
- Never log policy numbers, VINs, names, addresses, raw documents or raw
  provider responses, and never commit customer PDFs or secrets.
- Keep provider and network calls outside open database transactions.
- Preserve authorization, CSRF, CSP and tenant isolation in every refactor.
- Report what you ran and what you skipped; never claim a check you did
  not run.
- Fix lint in files you touch; don't mass-fix untouched code.
