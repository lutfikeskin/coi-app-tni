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

`scripts/run_ci_locally.sh` runs the CI jobs on this machine (`ruff`,
`provider-free`, `chromium-e2e`, `postgresql`, `library`,
`library-latest-dependencies`, `image-smoke`); on Windows run it from Git Bash.
On GitHub, `library` runs only for pull requests that touch the library, and
`library-latest-dependencies` only weekly and on demand.

## Dependency lock

Both input manifests are human-maintained; `requirements.lock` is generated from
them, never from a workstation freeze. Refresh deliberately with
`./scripts/update-dependency-lock.ps1`, or
`uv pip compile requirements-dev.txt --python-version 3.12 --universal --output-file requirements.lock --no-header`,
review the diff, and test a clean Python 3.12 environment before merging.

`.github/workflows/dependency-audit.yml` runs `pip-audit` on every pin in
`requirements.lock`: on pull requests that change a dependency file, and weekly,
because advisories are published for packages that have not changed. Run the
same check locally with
`python -m pip_audit --requirement requirements.lock --no-deps --disable-pip --strict`.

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
python scripts/run_extraction_evaluation.py --product commercial_auto  # one product vs tests/accuracy_baselines/<product>.json
ACCURACY_ALLOW_LIVE=1 python scripts/run_extraction_evaluation.py  # live; needs GEMINI_API_KEY and ACCURACY_MAX_PROVIDER_COST_USD
```

Private holdouts live outside the repository in the absolute directory named by
`EXTRACTION_PRIVATE_ACCURACY_ROOT`; without it the admin corpus upload is off.

In **Evaluation Corpus** (`/admin/evaluation-corpus`), upload PDFs grouped by
product, document type and carrier. Open a ready case and label it from the PDF
in **My label**. The form starts blank on purpose: a golden copied from the
pipeline hides the pipeline's mistakes. Type the policy details, vehicles and
coverages the document shows, say for each section that everything is listed or
that the document has none, and choose the expected outcome. An unfinished form
is refused. **Pipeline result** shows the extraction next to the label; opening
it before the first save is recorded as `_meta.labelled_blind: false`.

Keep the golden faithful to the PDF. For example, if a two-vehicle memorandum
lists one comprehensive deductible without identifying the vehicle, leave the
vehicle unspecified and choose **REVIEW**. A customer confirmation belongs in
the operational workflow.

**Save golden & next** writes the PDF, original `.extracted.json`, golden
`.json`, and `.manifest-stub.json` under the private root. It leaves policies
and the evaluation manifest untouched. Use **View golden** to reopen a case.
Updating a saved case requires confirmation and only replaces the golden.

A golden has `_meta.schema_version: 2` and `_meta.sections`, the sections a
person checked. A checked section is complete, so in scoring a blank value, a
missing VIN or an extra coverage is a difference, and vehicle coverages must be
on the right vehicle (or on none, when the PDF does not say). A different year,
make or model is only a warning. Sections that are
not listed there are not scored. Goldens without a schema version keep their
earlier, looser scoring. The expected outcome is reported as
`expected_dispositions` and is not part of the quality gate.

Keep documents from the same customer or policy together when separating
development fixtures from unseen holdouts.

To promote a reviewed, deidentified fixture, prepare an external bundle
(`metadata.json` with `schema_version: "sanitized-bundle/v1"` and
`deidentified: true`, `fixture.pdf`, `extracted.json`, `expected.json`), dry-run
`python scripts/promote_evaluation_fixture.py --bundle <abs-path> --reviewer <id> --confirm-deidentified`,
then add `--apply` (and `--replace` for an existing fixture). Never commit
customer PDFs.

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

`--unconstrained` installs without `requirements.lock`, at the newest versions the wheel's lower bounds allow (what another project gets); other arguments after the script name go to the isolated pytest run, for example `--basetemp=<a folder outside the repository>`. `.github/workflows/library.yml` runs the same script. A pull request runs it only when `policyextract/`, `packaging/`, `tests/library/`, the two wheel scripts or `requirements.lock` change, and then on Python 3.12 on Linux and Windows. The weekly and manual runs cover Python 3.11, 3.12 and 3.13 on both, and run the `library-latest-dependencies` job (`--unconstrained` on Python 3.13 on Linux), so a new major version of `pypdf`, `filelock` or `google-genai` that breaks the library shows there within a week; `scripts/run_ci_locally.sh library library-latest-dependencies` runs both on the CI venv's Python only. macOS is not covered, because the PDF reader's resource limits have not been checked there. When a change touches `packaging/`, the build scripts or what the wheel must ship, also run `pytest tests/test_library_packaging.py tests/library/test_isolation_markers.py -v`.
