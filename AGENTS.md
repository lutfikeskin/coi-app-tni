# AGENTS.md

## Project

Default / production branch:

```text
main
```

Historical presentation baseline:

```text
feat/htmx-jinja-migration
```

`main` is FastAPI / Jinja / HTMX. Use GitHub Flow: short-lived branches and PRs into `main`. Do not add `dev` or `staging` git branches. `legacy/streamlit` is retired and unused; do not develop on it.

Production runs on the company's own Hetzner servers, which the company IT team deploys from a GitLab mirror of this repository. Changes go through GitHub as usual (branch, PR, merge into `main`); `main` is then synced to the mirror's `master`, and a push or merge there deploys to production: never do that without the maintainer's explicit go-ahead.

Railway is the maintainer's test environment, not production. Its services are usually stopped and are not connected to GitHub, so merges do not deploy there; start them only when the maintainer asks for a test.

Keep deployment and configuration host-neutral; current topology lives in `docs/OPERATIONS.md`.

### Working with these rules

These rules are defaults, written from what was known when each was added. They are not a reason to ship a worse solution. If a rule blocks a clearly better approach, say so, show the evidence (a measurement, a failing case, a simpler design), and propose changing the rule. Do not silently work around it, and do not silently comply. The Database and Security / Data Handling rules are the exception: never relax them without the maintainer's explicit approval.

Reusable subagents should remain role-specific and implementation-agnostic. They are expected to read this file, the active ExecPlan, the current task, and the repository before acting.

### Frontend

Use the vendored, pinned HTMX 4 runtime with Jinja and external JavaScript.
Declare attribute inheritance explicitly. Use HTMX 4 request contexts and
lifecycle events; receiving a response does not mean its swap has finished.
Keep native forms opted out of navigation boosting. Keep full-page/history
responses distinct from targeted fragments. Expected
validation may update forms; unexpected failures must preserve working input.
Preserve CSP, CSRF, authorization, draft versions, and generation idempotency.
Verify navigation, editing, previews, and failed requests in the existing browser
suite. Keep migration details and progress in `docs/execplans`, not this file.

---

## Product Goal

Building a modular AMS (Agency Management System) that can handle multiple insurance products and document types.

---

## Local setup and run commands

Python 3.12, project venv at `.\.venv`. Run from the repo root. On Windows
prefer `.\.venv\Scripts\python.exe -m ...`; env vars use PowerShell syntax
`$env:NAME = "value"` where the docs show bash `export`.

Install dependencies:

```powershell
.\.venv\Scripts\python.exe -m pip install -c requirements.lock -r requirements-dev.txt
```

Copy `.env.example` to `.env` and set `GEMINI_API_KEY` and `APP_PASSWORD`
(local login password).

### Web server, default dev loop (SQLite + inline jobs)

```powershell
.\.venv\Scripts\python.exe -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080 --env-file .env
```

- Log in at http://127.0.0.1:8080 with `APP_PASSWORD`.
- `WEB_EXTRACTION_JOBS_INLINE=true` in `.env` makes uploads call Gemini
  in-process. Development only; forced off in production.
- Upload PDFs through Process Policies (10-page cap). Use Force refresh on
  re-upload to bypass the local extraction cache.
- `WEB_REPORT_JOBS_INLINE=true` runs report jobs in-process; also dev-only.
- With no `DATABASE_URL` the app uses local SQLite (`SQLITE_DB_PATH`). SQLite is
  only for temporary local development and feature testing; it is never a
  production or data-migration source.

### Full local stack (PostgreSQL + Redis + MinIO)

```bash
docker compose -f deploy/docker-compose.yml up -d
python -m alembic upgrade head
```

Set `DATABASE_URL`, `REDIS_URL`, and `WEB_S3_*` (values in `.env.example`),
then run each service role in its own process:

```bash
python -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080   # web
python -m celery -A worker.celery_app worker --loglevel=INFO                # worker
python -m celery -A worker.celery_app beat --loglevel=INFO                  # scheduler, exactly one
```

Workers need their own `GEMINI_API_KEY` for extraction jobs outside inline
mode. Production topology and service-role rules: `docs/OPERATIONS.md`.

### Extraction evaluation

```bash
python scripts/run_extraction_evaluation.py                           # no-provider readiness + fixture inventory
ACCURACY_ALLOW_LIVE=1 python scripts/run_extraction_evaluation.py     # live metrics, needs GEMINI_API_KEY
pytest tests/test_accuracy.py -v                                      # live accuracy suite
```

- The private holdout corpus is not in this repository. It lives in the
  absolute directory named by `EXTRACTION_PRIVATE_ACCURACY_ROOT` (set in
  `.env`). Without it the admin corpus upload is disabled and private-tier
  evaluation is skipped. To enable corpus upload in the UI, set that
  variable before starting uvicorn. Never commit customer PDFs or copy
  corpus files into the repo.
- `ACCURACY_TIER` = sanitized | private | release; `ACCURACY_MAX_CASES`
  bounds a run; `ACCURACY_FORCE_REFRESH=1` re-baselines goldens
  (authoring only).
- Tracked baseline `tests/accuracy_baseline.json`; manifest
  `tests/accuracy_manifest.json`; reports land under ignored `artifacts/`
  and carry aggregate counts only.
- Promote a reviewed, deidentified fixture bundle:
  `python scripts/promote_evaluation_fixture.py --bundle <abs-path> --reviewer <id> --confirm-deidentified`
  (dry-run first, add `--apply` to write).

### Identifier protection

`main` uploads PDFs to Gemini unredacted. Current status and the requirements any redaction must meet are in `docs/IDENTIFIER_PROTECTION.md`.

### Operational checks

```bash
python -m core.platform.production                # startup validation, no network calls
python scripts/check_operational_dependencies.py  # read-only PG/Redis/bucket; --exercise adds one synthetic object + worker smoke
```

---

## Code map and quick commands

- `web/`: FastAPI app factory (`web.app:create_app`). `routes/` handle HTTP and return full pages or HTMX fragments; `presenters/` build template view models; `templates/pages` and `templates/fragments` hold Jinja templates; `security/` and `middleware/` handle auth, CSRF, and CSP; `static/` holds vendored HTMX 4, external JS, and CSS.
- `core/`: domain and application logic (DB/ORM, `canonical_policy/`, coverage ontology and normalization, COI payloads and drafts, customer resolution, audit).
- `modules/`: product/workflow modules (`extraction/`, `coi/`, `cancellation/`, `no_loss/`, PDF form filling).
- The in-app assistant (`core/application/agent/`, the Bitrix bot, the daily summary) is optional: the core reaches it only through `core/platform/plugins.py` and `runtime.agent`, never by import; `tests/test_optional_agent.py` boots the app without it. See `docs/IN_APP_AGENT.md`.
- `integrations/`: external systems (Bitrix, agent).
- `worker/`: Celery app and tasks for extraction and report jobs; the same jobs run in-process when the `*_JOBS_INLINE` dev flags are set.
- `alembic/`: migrations. `scripts/`: evaluation and ops tooling. `docs/`: runbooks and `docs/execplans`.
- Runtime/scratch dirs (`artifacts`, `backups`, `data`, `logs`, `output`, `work`) and local `*.db` files are not source.

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_x.py -v                  # one file
.\.venv\Scripts\python.exe -m pytest tests/test_x.py::test_name -v       # one test
.\.venv\Scripts\python.exe -m pytest -m "not e2e and not e2e_slow"        # skip browser tests
```

Markers are defined in `pytest.ini`. `e2e`/`e2e_slow` need Playwright and a live server.

`CLAUDE.md` contains only `@AGENTS.md` so Claude Code loads this file; do not add content there.

---

## Extraction Architecture Rules

We keep the runtime small and focused: We are very selective about what goes into the core pipeline and how it effects the overall system.

```text
preflight
→ route
→ product module
→ AI provider
→ validate
→ optional verifier
→ canonicalize
```

### Product routing

- User-selected product type is the strongest routing signal when present.
- Product type and document type are separate concepts.
- Classifier disagreement is recorded, but does not silently override the user.
- Route uses the effective `(product_type, document_type)` combination for now.

### Product modules

Product-specific concerns should live in product modules:

```text
schema
prompt / profile
validators
routing metadata
ontology constraints
evaluation configuration
```

The core extraction pipeline should not accumulate product-specific conditionals when they can live in a product module.

### Provider boundary

Gemini remains the primary provider for now, but the system should be designed to easily switch to another or multiple providers, including local models, pdf extraction libraries or direct API connections with insurance prodivers.

Keep provider abstraction thin.

Gemini-specific SDK types should remain inside the Gemini adapter and should not leak into product modules or higher-level orchestration.

Do not add another provider merely to prove abstraction.

### Validation

Validators detect invalid, inconsistent, or suspicious results.

Validators do not:

```text
invent
guess
silently manufacture document facts
```

System review authority should come from deterministic/system signals, not model self-confidence.

Use:

```text
PASS
REVIEW
BLOCK
```

with reason codes.

### Targeted verification

We currently allow only one targeted verifier pass per extraction run.

Flow:

```text
initial extraction
→ deterministic validation
→ optional targeted verification
→ deterministic validation
→ PASS / REVIEW / BLOCK
```

Do not create repeated verification loops unless it's highly justified and measured.

### Extraction strategy

Initial strategies:

```text
ONE_SHOT
TARGETED
```

`ONE_SHOT` remains the default.

`TARGETED` should only be introduced or expanded when evaluation proves a measurable benefit for bigger size documents.

### PDF preflight

Keep preflight minimal and focused on essential signals.

Acceptable signals include:

```text
file validity
file size
page count
basic native text availability
optional scanned/native/mixed hint
```

Prefer existing utilities unless one lightweight adapter materially improves a real routing decision.

---

## Explicit Extraction Non-Goals

Current extraction non-goals:

- full OCR infrastructure;
- generic document page/region graphs;
- several PDF parsing frameworks unless they are proven to be significantly better than the current implementation;
- generalized candidate-resolution engines;
- custom extraction model training;
- a second AI provider merely for abstraction;
- repeated AI verifier loops.

Do not build a generic document extraction platform.

These non-goals limit what we build by default, not what we may test. A bounded experiment measured against the evaluation baseline (for example, sending a PDF's native text instead of the file) is welcome; adopt it only if it measurably wins on accuracy, cost, latency, or data exposure.

---

## Canonical Policy Domain

The canonical policy domain must be source-neutral.

Possible ingestion sources include:

```text
AI document extraction
carrier API
Data Extraction libraries (not included in this version yet)
AMS / CRM
manual edit
import
endorsement
renewal
```

All should converge on a versioned canonical contract such as:

```text
CanonicalPolicyDraft
```

The canonical writer must not depend on Gemini.

---

## Policy Revision Rules

Long-term historical authority:

```text
PolicyMaster
    ↓
PolicyTerm
    ↓
PolicyRevision
```

In this version:

```text
PolicyRevision
    = historical authority

Policy / Vehicle / Driver / Coverage / AdditionalInterest
    = current operational projection
```

Rules:

- canonical no-op must not create a new revision;
- revision creation must be deterministic;
- revision provenance must identify source / actor / time where available;
- backfill is a representation migration, not a data-cleaning project;
- do not reinterpret legacy values during backfill;
- renewal normally creates a new `PolicyTerm`;
- current projection and immutable revision should remain transactionally consistent.

---

## Database Rules

PostgreSQL + Alembic are authoritative.

- Never edit an existing Alembic migration.
- Add schema changes through new migrations.
- Preserve tenant isolation on every tenant-owned relationship.
- Define uniqueness, indexes, checks, and `ON DELETE` behavior explicitly.
- Keep provider calls outside open database transactions.
- Avoid unnecessary JSON when a stable relational identity is required.
- Do not claim migration verification that was not actually run.

---

## Security / Data Handling

- Preserve tenant isolation.
- Do not log raw policy documents.
- Do not log policy numbers, VINs, names, addresses, or raw provider responses unless an approved secure diagnostic path explicitly requires it.
- Keep secrets out of source control and logs.
- Preserve authorization boundaries during refactors.

---

## Linting and Formatting

Ruff is the only Python linter and formatter. Its configuration is
`ruff.toml` at the repo root. The project has no `pyproject.toml`; do not
add one for tooling. Do not use Black, isort, flake8, or pylint
(`.pylintrc` is legacy).

```powershell
.\.venv\Scripts\python.exe -m ruff check .            # lint
.\.venv\Scripts\python.exe -m ruff check --fix .      # lint + safe autofixes
.\.venv\Scripts\python.exe -m ruff format .           # format
.\.venv\Scripts\python.exe -m ruff format --check .   # format check
.\.venv\Scripts\python.exe -m pre_commit install      # once per clone
```

- `pre-commit` runs `ruff check --fix` and `ruff format` on staged files.
- CI runs `ruff check` and `ruff format --check` on the `.py` files a PR
  changes.
- Most existing code predates Ruff. Fix issues in files you touch; do not
  mass-fix untouched code in unrelated changes.
- Never use a bare `# noqa`; always name the rule code.

---

## Testing / Verification

Use the repository’s existing testing conventions.

At minimum, use focused tests and the project closure suite where applicable.

Current closure command:

```bash
pytest tests/ -v --ignore=tests/test_accuracy.py
```

For schema work:

- run relevant Alembic upgrade tests;
- verify current-head → new-head migration;
- verify clean DB upgrade where supported;
- test tenant and uniqueness invariants;
- test idempotent/no-op behavior.

For extraction work:

- compare against the frozen evaluation baseline;
- report critical-field results;
- report cost / latency where relevant;
- do not claim universal accuracy from a finite fixture corpus.

Live provider tests require explicit authorization and suitable credentials/fixtures.

---

## Future Work

Current priorities live in the local-only file `docs/ROADMAP.md`. The prioritized
handoff backlog lives in the local-only file `docs/ROADMAP.local.md`
(gitignored, not present in fresh clones; ask the repository owner for the
current copy). Work top to bottom within each tier; externally owned
operational work may run alongside application fixes. The backlog is not
authorization to start every item.

