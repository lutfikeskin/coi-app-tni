# AGENTS.md

Agency management system for insurance documents: policy extraction with
Gemini, policy records, and COI / No Loss / Cancellation documents. FastAPI,
Jinja and vendored HTMX 4; PostgreSQL + Alembic; Celery workers. The
extraction library is `policyextract/` (see `docs/EXTRACTION.md`).

## Hosting and branches

Production runs on the company's Hetzner servers, deployed by the company IT
team from a GitLab mirror of this repository. Branch from `main` and open a PR
into `main` on GitHub; `main` is later synced to the mirror, and a push or
merge there deploys to production: never do that without the maintainer's
explicit go-ahead. Railway is the maintainer's test environment, usually
stopped; start it only when asked. Keep deployment and configuration
host-neutral.

The IT team receives environment variables from the maintainer by hand. When a
change adds or changes one, update `deploy/env.production.example`,
`.env.example` and "Variables to hand over" in `docs/OPERATIONS.md`, and
remind the maintainer to send IT an updated env file with the release. IT's
compose file lists variables one by one, so a new one needs a line there too.

## Checks

CI runs these on every PR; run the focused tests while working and these
before you finish:

```bash
python -m pytest tests/ -q --ignore=tests/test_accuracy.py --ignore=tests/e2e
python -m ruff check <changed files> && python -m ruff format --check <changed files>
```

Architecture, layering, HTMX, migration and lint rules are enforced by
`tests/test_repository_rules.py`, `tests/test_architecture_boundaries.py`,
`tests/library/test_import_boundary.py`, `ruff.toml` and
`.github/workflows/`. When one fails, fix the code; don't widen an allowlist
without saying why.

## What no check catches

- Never call a live AI provider or spend money without the maintainer's
  explicit go-ahead; tests stay provider-free.
- Never log policy numbers, VINs, names, addresses, raw documents or raw
  provider responses, and never commit customer PDFs or secrets.
- Extraction, validation and repairs flag missing or conflicting policy facts
  for review; they never invent or guess a value that reaches a certificate.
- Extraction review (PASS / REVIEW / BLOCK with reason codes) is decided by
  deterministic checks, never by a model's own confidence. At most one
  targeted verifier pass per run; no repeated verification loops, OCR
  infrastructure or generic document-extraction platform.
- Keep provider and network calls outside open database transactions.
- Preserve authorization, CSRF, CSP and tenant isolation in every refactor.
- Do not add another provider merely to prove abstraction. A provider is added
  when a customer requirement needs it and the evaluation shows it meets the
  release gate on the customer's routes.
- Report what you ran and what you skipped; never claim a check you did
  not run.
- Fix lint in files you touch; don't mass-fix untouched code.

## When a rule is in the way

Rules and checks are defaults written from what was known at the time. If one
blocks a clearly better approach, say so, show the evidence (a measurement, a
failing case, a simpler design) and propose the change; don't silently work
around it or silently comply. Never relax database or data-handling rules
without the maintainer's explicit approval. A bounded experiment measured
against the evaluation baseline is welcome; adopt it only if it measurably
wins on accuracy, cost, latency or data exposure.
