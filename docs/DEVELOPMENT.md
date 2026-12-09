# Development setup

Workstation procedures that no test or script states on its own. Rules for
changing the code live in the tests (`tests/test_repository_rules.py`,
`tests/test_architecture_boundaries.py`) and `ruff.toml`; the checks to run are
in [`AGENTS.md`](../AGENTS.md). Deployment is in [`OPERATIONS.md`](OPERATIONS.md)
and settings in [`CONFIGURATION.md`](CONFIGURATION.md).

## Install and run

Python 3.12 with the reviewed lock:

```bash
python -m pip install -c requirements.lock -r requirements-dev.txt
python -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080 --env-file .env
```

Copy `.env.example` to `.env` and set `APP_PASSWORD` (local sign-in). With no
`DATABASE_URL` the app uses a local SQLite file; `WEB_EXTRACTION_JOBS_INLINE=true`
and `GEMINI_API_KEY` make uploads call Gemini in-process. Live provider calls
need the maintainer's go-ahead. On Windows use `.\.venv\Scripts\python.exe`
for `python`, and run the full suite from a fresh OS temporary directory:
private-corpus tests reject a `tmp_path` inside the repository.

`scripts/run_ci_locally.sh` runs the pull-request CI jobs on this machine
(`ruff`, `provider-free`, `chromium-e2e`, `postgresql`, `image-smoke`); on
Windows run it from Git Bash.

## Dependency lock

Both input manifests are human-maintained; `requirements.lock` is generated from
them, never from a workstation freeze. Refresh deliberately with
`./scripts/update-dependency-lock.ps1`, or
`uv pip compile requirements-dev.txt --python-version 3.12 --universal --output-file requirements.lock --no-header`,
review the diff, and test a clean Python 3.12 environment before merging.

## Browser tests

```bash
python -m playwright install chromium
PLAYWRIGHT_BROWSER_CHANNEL=none python -m pytest tests/e2e -m e2e -v --browser chromium
```

With Edge installed, `playwright install msedge` and `--browser-channel msedge`
work too. The suite starts its own server; don't point it at one you started.

## PostgreSQL tests

Point `DATABASE_URL` at an Alembic-current database whose name starts with
`coi_pytest_` or ends with `_test` (the fixtures refuse others), and
`POSTGRES_ADMIN_URL` at an administration database for the lifecycle tests:

```bash
DATABASE_URL="postgresql+psycopg2://coi_app@127.0.0.1:5432/coi_app_test" \
POSTGRES_ADMIN_URL="postgresql+psycopg2:///postgres" \
python -m pytest -m postgres tests/test_postgres_lifecycle.py tests/test_postgres_integration.py -v
```

For the browser suite on PostgreSQL, create a fresh empty database, run
`alembic upgrade head`, and set `E2E_DATABASE_URL` for the test process.

## Extraction evaluation corpus

```bash
python scripts/run_extraction_evaluation.py                        # provider-free readiness
ACCURACY_ALLOW_LIVE=1 python scripts/run_extraction_evaluation.py  # live; needs GEMINI_API_KEY and ACCURACY_MAX_PROVIDER_COST_USD
```

Private holdouts live outside the repository in the absolute directory named by
`EXTRACTION_PRIVATE_ACCURACY_ROOT`; without it the admin corpus upload is off.
To promote a reviewed, deidentified fixture, prepare an external bundle
(`metadata.json` with `schema_version: "sanitized-bundle/v1"` and
`deidentified: true`, `fixture.pdf`, `extracted.json`, `expected.json`), dry-run
`python scripts/promote_evaluation_fixture.py --bundle <abs-path> --reviewer <id> --confirm-deidentified`,
then add `--apply` (and `--replace` for an existing fixture). Never commit
customer PDFs.
