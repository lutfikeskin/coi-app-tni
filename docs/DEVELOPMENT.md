# Development

This is the canonical test-selection guide. Mandatory policy stays in [`AGENTS.md`](../AGENTS.md); domain-specific expectations remain in the linked architecture documents.

Run commands from the repository root. On Windows, prefer the project interpreter:

```powershell
.\.venv\Scripts\python.exe -m pytest ...
```

The shorter `pytest ...` examples below are equivalent when the virtual environment is active.

The maintained application is FastAPI/Jinja with vendored HTMX 4.0.0. It has no required JavaScript build step. Start the app through `web.app:create_app`; current pages and flows are documented in [`page-contracts/README.md`](page-contracts/README.md).

## Supported release environment

Docker and CI use Python 3.12 with the reviewed `requirements.lock` constraints.
Install with `python -m pip install -c requirements.lock -r requirements-dev.txt`
(use `requirements.txt` for runtime-only dependencies; it does not include the
test tools, so the production image ships without pytest). Both input manifests stay
human-maintained; the lock includes their transitive dependencies and platform
markers. It is generated from those manifests, not from a workstation freeze.

To refresh deliberately, use `./scripts/update-dependency-lock.ps1` from the repo
root (uv 0.11.21 generated the initial lock), or the equivalent command:
`uv pip compile requirements-dev.txt --python-version 3.12 --universal --output-file requirements.lock --no-header`.
Review the diff and test an isolated Python 3.12 environment before merging.
Do not use an unreviewed lock refresh as an incidental application fix.

CI builds the actual Dockerfile and starts its image against disposable SQLite
without provider calls. This verifies packaging/startup; PostgreSQL integration
and the production dependency exercise remain separate acceptance evidence.

`.github/workflows/extraction-quality.yml` also defines separate provider-free,
Chromium E2E, and PostgreSQL jobs. The PostgreSQL job upgrades an isolated database
and runs lifecycle, canonical writer, revision backfill, identity, and job
concurrency checks. Scheduled/manual live evaluation uses a separately configured
secret; local live-provider runs still require explicit authorization.
The evaluator also requires a positive `ACCURACY_MAX_PROVIDER_COST_USD`.
The checked-in live workflow does not currently supply that setting, so a
configured API key alone does not make its provider-backed run executable.

On Windows, use a fresh OS temporary directory for the full suite: private-corpus
tests intentionally reject `tmp_path` under this repository. The fixture-promotion
symlink policy test simulates link detection, so it needs no OS symlink privilege.
Do not weaken the production privacy checks to make an in-repository test temp
directory work. `policyextract/resources/carrier_hints.json` and its app copy
`data/carrier_hints.json` must stay byte-identical and keep LF endings: the
pipeline reads the packaged file and the frozen extraction fingerprint digests it,
and `.gitattributes` enforces LF. The `data/` copy is kept only until the
maintainer approves its removal. Edit both hints files together;
`tests/library/test_moved_knowledge.py` checks that they match.

## Baseline for every change

Before merging or closing work, run:

```bash
pytest tests/ -v --ignore=tests/test_accuracy.py
```

The suite includes architecture guards in `tests/test_architecture_boundaries.py`, application-service tests, platform runtime tests, and web integration tests. If browser dependencies are not installed, use the runbook's explicit non-E2E command and report that browser E2E was not run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
```

Also run the smallest affected-domain tests while iterating; the full deterministic suite is the closure gate.

## Running the CI jobs locally

`scripts/run_ci_locally.sh` runs the pull request CI jobs on this machine the way GitHub Actions runs them: `ruff`, `provider-free`, `chromium-e2e`, `postgresql`, `library`, `library-latest-dependencies`, and `image-smoke`. Name jobs to run only those (`scripts/run_ci_locally.sh ruff provider-free`). On Windows, run it from Git Bash.

It uses a Python 3.12 venv with `requirements.lock` installed, `.venv-ci` in the main checkout by default (`CI_VENV` to change it); `--sync` creates or updates it and installs Playwright's Chromium. `postgresql` needs a local PostgreSQL reachable as your user (`PG_ADMIN_URL`) and uses a throwaway `coi_ci_local` database; `image-smoke` needs Docker running. `library` runs `scripts/check_library_isolated.py` on the venv's Python only (CI runs it on 3.11, 3.12 and 3.13, on Linux and Windows) and needs the package index; `library-latest-dependencies` runs it with `--unconstrained` (CI: 3.13 on Linux). A job whose tool is missing is reported as SKIPPED, never as passed.

## Focused checks by change area

The commands below are starting points—adjust them after inspecting the affected code and behavior.

| Area | Minimum focused checks |
|---|---|
| Architecture/runtime composition | `pytest tests/test_architecture_boundaries.py tests/test_application_services.py tests/test_platform_runtime.py tests/test_web_app.py -v` |
| Extraction routing/invocation/PDF parsing | `pytest tests/test_document_routing.py tests/test_extraction_invoke.py tests/test_pdf_ops.py tests/test_pipeline_parse_error.py -v` |
| Extraction run, corrections, or no-op provenance | `pytest tests/test_extraction_runs.py tests/test_extraction_corrections.py tests/test_extracted_field_persistence.py -v` |
| Extraction library move and parity oracles | `pytest tests/library tests/catalog tests/test_product_profiles.py tests/test_cache_version.py -v` |
| Extraction product modules (scaffold, package contract, isolation); recipe in [`EXTRACTION.md`](EXTRACTION.md#adding-a-product-module) | `pytest tests/products tests/catalog -v`; boundary with `python -P -m pytest tests/library/test_import_boundary.py tests/products/test_product_boundaries.py -v` |
| Extraction library wheel (packaging, isolated install) | `pytest tests/test_library_packaging.py tests/library/test_isolation_markers.py -v`; then `python scripts/check_library_isolated.py`, which builds the wheel with `scripts/build_library.py` under `artifacts/`, installs it into a fresh venv, runs `tests/library` there (tests that need the app are skipped) and the no-key demo |
| Coverage, canonical limits, GL flat repair | `pytest tests/test_coverage_persistence.py tests/test_policy_limits.py tests/test_policy_limits_gl.py tests/test_extraction_canonical.py -v` |
| Policy review and update diff | `pytest tests/test_policy_update_diff.py tests/test_policy_persistence_finalize.py -v` |
| COI workflow and delivery | `pytest tests/test_application_services.py tests/test_bulk_logic.py tests/test_web_coi_gmail.py -v` |
| FastAPI COI | `pytest tests/test_web_coi.py tests/test_web_coi_gmail.py tests/test_coi_holders.py tests/test_coi_coverage_overrides.py tests/test_web_shell.py tests/test_web_dashboard.py -v` |
| No Loss and Cancellation generation | `pytest tests/test_web_coi.py tests/test_document_issuances.py -v`; browser coverage includes `tests/e2e/test_no_loss.py` |
| HTMX response negotiation, navigation, and form behavior | `pytest tests/test_web_htmx_requests.py tests/test_web_htmx_contracts.py -v`; browser coverage in `tests/e2e/test_htmx4.py` and `tests/e2e/test_htmx4_review.py` |
| FastAPI Process Policies | `pytest tests/test_web_process_policies.py tests/test_extraction_jobs.py tests/test_prompt_routing.py tests/test_memo_coverage_repairs.py -v` |
| Web auth/security | `pytest tests/test_web_auth.py tests/test_web_sessions.py tests/test_web_rate_limit.py -v` |
| Database web workflows | `pytest tests/test_web_database.py tests/test_policy_collection_edits.py tests/test_customer_query.py -v` |
| Durable jobs/artifacts | `pytest tests/test_job_dispatch.py tests/test_job_maintenance.py tests/test_report_jobs.py tests/test_artifact_storage_fs.py tests/test_artifact_storage_s3.py -v` |
| Bitrix | `pytest tests/test_bitrix_sync.py tests/test_bitrix_incremental_sync.py tests/test_web_bitrix.py tests/test_bitrix_premium_import.py tests/test_policy_history_query.py tests/test_web_database.py -v` |
| Revision backfill | `pytest tests/test_policy_revision_backfill.py tests/test_policy_revision_backfill_postgres.py -v` |
| PostgreSQL bootstrap | `pytest tests/test_stamp_alembic_head.py tests/test_postgres_integration.py tests/test_postgres_lifecycle.py -v` |
| Documentation contracts | `pytest tests/test_documentation_contracts.py -v` |

## Extraction library wheel

The library `policyextract/` ships as a wheel built from `packaging/policyextract/` (its `pyproject.toml`, `README.md` and `LICENSE`); how callers use it is in [`EXTRACTION.md`](EXTRACTION.md#using-the-library). Both scripts need `build` from `requirements-dev.txt` and the package index, because `build` installs the hatchling backend into an isolated environment. They write only under the ignored `artifacts/` and recreate their folders on each run.

Build the wheel and the sdist into `artifacts/library-build/dist/` (the script prints the wheel's path):

```powershell
.\.venv\Scripts\python.exe scripts\build_library.py
```

Check the wheel outside the repository:

```powershell
.\.venv\Scripts\python.exe scripts\check_library_isolated.py
```

It builds both, checks the wheel's file list (every file of `policyextract/`, nothing else, no bytecode, neither the scaffold nor the package contract), installs the wheel with the `gemini` extra and pytest into a fresh `artifacts/library-venv/` constrained by `requirements.lock`, and compares the installed copy's `CACHE_VERSION`, product digests, contract fingerprint and carrier hints digest with the source tree's, and the `to_dict()` of each of the three shipped fixtures run through the installed `Extractor`. It then runs a copy of `tests/library/` from `artifacts/library-tests/` with `-P` and no repository on the import path (tests that need the application are skipped; `tests/library/_isolation.py` lists them) and the no-key demo with sockets disabled. The skipped tests include the replay oracle (`test_pipeline_replay.py`), `test_public_api.py`, `test_runner_without_app.py` and `test_testing_helpers.py`, because they import the application's oracle and pricing table; in the isolated run the public API is covered by the fixture comparison and the demo, and the full oracles run only in the repository. A passing run ends with:

```text
disposition=PASS product=commercial_auto document_type=declarations_page coverages=3 provider_calls=1
library isolated check: OK
```

`--unconstrained` installs without `requirements.lock`, at the newest versions the wheel's lower bounds allow (what another project gets); other arguments after the script name go to the isolated pytest run, for example `--basetemp=<a folder outside the repository>`. The `library` job in `.github/workflows/extraction-quality.yml` runs the same script on Python 3.11, 3.12 and 3.13, on Linux and Windows, and the `library-latest-dependencies` job runs it with `--unconstrained` on Python 3.13 on Linux, so a new major version of `pypdf`, `filelock` or `google-genai` that breaks the library shows there; `scripts/run_ci_locally.sh library library-latest-dependencies` runs both on the CI venv's Python only. macOS is not covered, because the PDF reader's resource limits have not been checked there. When a change touches `packaging/`, the build scripts or what the wheel must ship, also run `pytest tests/test_library_packaging.py tests/library/test_isolation_markers.py -v`.

## Extraction accuracy

The live accuracy suite calls Gemini and requires `GEMINI_API_KEY`:

```bash
pytest tests/test_accuracy.py -v
```

When extraction prompts, schemas, assembly, canonicalization, vocabulary, or expected goldens change, record the pass count. Use a forced refresh only while deliberately authoring or re-baselining goldens:

```bash
ACCURACY_FORCE_REFRESH=1 pytest tests/test_accuracy.py -v
```

Do not treat the live suite as a substitute for deterministic tests. See [`EXTRACTION.md`](EXTRACTION.md) for fixture and cache contracts.

Run the no-provider readiness and fixture-inventory report with:

```bash
python scripts/run_extraction_evaluation.py
```

Set `ACCURACY_ALLOW_LIVE=1`, `GEMINI_API_KEY`, and an explicitly approved positive `ACCURACY_MAX_PROVIDER_COST_USD` for provider-backed field/cohort metrics. Reports record extraction contract identity plus `CACHE_VERSION`, and history identity changes when either the config fingerprint or cache version changes. Live metrics cover critical scalars, collections, coverage recall, coverage precision from exhaustive structured fixtures only, cost, p95 latency, and a golden-reference correction-burden proxy when reviewer corrections are unavailable. Mixed flat/structured cohorts do not publish an inflated coverage-precision aggregate. The fixture manifest is the live-evaluation cohort. Persisted and printed reports keep aggregate counts, field paths, statuses, timings, costs, and contract/config/manifest fingerprints; they omit fixture ids, source paths, and raw document values. Reports write latest JSON/Markdown plus identity-keyed history under ignored `artifacts/`. Do not treat ignored history as a frozen baseline. When `ACCURACY_BASELINE_REPORT` is unset, compare against the tracked aggregate at `tests/accuracy_baseline.json`. Use `ACCURACY_OUTPUT_DIR` to redirect output and `ACCURACY_BASELINE_REPORT` to compare against a specifically approved prior report. Optional env: `ACCURACY_TIER` (`sanitized` | `private` | `release`), `ACCURACY_MAX_CASES`, and `EXTRACTION_PRIVATE_ACCURACY_ROOT` for private holdouts. Exit codes: `0` ok, `1` critical errors, `2` release blocked or incomplete. When touching the evaluation script, manifest, or harness, also run `pytest tests/test_extraction_evaluation_script.py tests/test_accuracy_harness.py tests/test_extraction_compare.py -v`.

### Evaluation corpus authoring

The admin UI writes only to a private holdout root. Set
`EXTRACTION_PRIVATE_ACCURACY_ROOT` to an absolute directory outside this
repository; without it, upload is disabled. The web process never promotes
documents into `tests/data`.

To promote an independently reviewed, deidentified fixture, prepare an
external directory containing `metadata.json`, `fixture.pdf`,
`extracted.json`, and `expected.json`. Metadata uses
`schema_version: "sanitized-bundle/v1"`, sets `deidentified: true`, and
includes a safe `slug`, `policy_type`, `document_type`, `carrier`, `scanned`,
and `compare_mode`. Preview the exact targets and hashes first:

```bash
python scripts/promote_evaluation_fixture.py \
  --bundle /absolute/path/to/reviewed-bundle \
  --reviewer reviewer-id \
  --confirm-deidentified
```

Add `--apply` only after reviewing the dry-run. Existing complete fixtures
also require `--replace`. Promotion rejects repository-local or symlinked
bundles, malformed content, and internal/provider-response fields. It writes
a content-free privacy receipt but does not modify `tests/accuracy_manifest.json`.

## FastAPI and HTMX runtime smoke

Follow [`OPERATIONS.md`](OPERATIONS.md) for required environment variables and optional PostgreSQL/Redis services. Local login uses `APP_PASSWORD` from the environment. A local app process can be started with:

```powershell
.\.venv\Scripts\python.exe -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080 --env-file .env
```

For a local extraction that actually calls Gemini, set `WEB_EXTRACTION_JOBS_INLINE=true` and `GEMINI_API_KEY` in `.env`. Live provider runs require explicit authorization. The current pipeline does not redact identifiers before uploading documents; see [`IDENTIFIER_PROTECTION.md`](IDENTIFIER_PROTECTION.md).

Exercise the route or workflow changed and verify both full-page and HTMX behavior when the route supports both response modes. Mutations must be checked for authorization, CSRF, validation errors, conflicts/idempotency, and actor/resource ownership.

## Browser E2E

Install dev extras and a supported browser once:

```powershell
.\.venv\Scripts\python.exe -m pip install -c requirements.lock -r requirements-dev.txt
.\.venv\Scripts\python.exe -m playwright install msedge
```

On machines without Edge, use bundled Chromium: `playwright install chromium` and set `$env:PLAYWRIGHT_BROWSER_CHANNEL = "none"`.

Then run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/e2e -m e2e -v --browser chromium --browser-channel msedge
```

The E2E suite starts its own ephemeral Uvicorn server; do not point it at a manually started server.

For HTMX changes, verify full-page navigation, targeted fragments, history
restoration, preserved inputs after failed requests, and draft/preview updates.
Tests that inspect swapped content must wait for the updated DOM rather than only
the response. The runtime uses HTMX 4 request contexts and lifecycle events, with
explicit attribute inheritance and native forms opted out of navigation boosting.

When Create COI policy/holder search, responsive selection controls, or keyboard combobox behavior changes, include `tests/e2e/test_coi_create.py` (bounded holder pick, 768×759 / 200% zoom reflow for `.coi-policy-search-row`, and ArrowDown/Enter selection after the HTMX results settle). Pair with `pytest tests/test_web_coi.py tests/test_coi_holders.py -v` for the HTMX `GET /coi/create/holder-search` and 25-holder server guard. When Process Policies upload/queue/review presentation changes, include `tests/e2e/test_process_policies.py` with `tests/test_web_process_policies.py`.

## PostgreSQL, workers, and deployment checks

Schema, cutover, worker, object-storage, and recovery changes require the focused checks and local service commands in [`OPERATIONS.md`](OPERATIONS.md). Do not claim these checks ran when optional services or credentials were unavailable; state exactly what was skipped.

Set `DATABASE_URL` to an isolated, Alembic-current PostgreSQL test database before running the integration and contention suite. Set `POSTGRES_ADMIN_URL` to a PostgreSQL administration database when running lifecycle tests; those tests create UUID-named databases owned by the application role and force-drop only those generated databases during fixture cleanup. Omit the admin URL to skip lifecycle creation explicitly.

The fixtures refuse a `DATABASE_URL` whose database name does not start with `coi_pytest_` or end with `_test` (a local host alone is not enough, since a local copy of production also lives there); set `COI_POSTGRES_TESTS_ALLOW_ANY=1` only to override that on purpose. Tests without the `postgres` marker never see `DATABASE_URL` or `SQLITE_DB_PATH`, so an exported value cannot send them to a real database.

```bash
DATABASE_URL="postgresql+psycopg2://coi_app@127.0.0.1:5432/coi_app_test" \
POSTGRES_ADMIN_URL="postgresql+psycopg2:///postgres" \
pytest -m postgres tests/test_postgres_lifecycle.py tests/test_postgres_integration.py tests/test_identity_assignment_postgres.py tests/test_job_concurrency_postgres.py -v
```

The browser suite remains SQLite by default. To exercise the same FastAPI/Jinja/HTMX workflows on PostgreSQL, create a fresh empty test database, run `alembic upgrade head`, and set `E2E_DATABASE_URL` for the test process. The E2E seed owns that disposable database and expects no pre-existing business rows:

```bash
PLAYWRIGHT_BROWSER_CHANNEL=none \
E2E_DATABASE_URL="postgresql+psycopg2://coi_app@127.0.0.1:5432/<fresh_e2e_db>" \
pytest -m e2e tests/e2e -v --browser chromium
```

## Documentation-only changes

Documentation-only work does not require an application launch unless it changes runtime commands or configuration. It still requires link validation, focused documentation tests, and the deterministic suite before merge or closure.

## Determining change impact

Inspect the changed symbols, imports, callers, routes, templates, migrations, and tests in the current tree. Use the focused commands above as starting points, then add checks for the behavior actually affected. Domain documents explain invariants and rationale; they are not file synchronization lists.
