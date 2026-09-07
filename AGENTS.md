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

`main` is FastAPI / Jinja / HTMX, deployed on Railway. Use GitHub Flow: short-lived branches and PRs into `main`. Do not add `dev` or `staging` git branches. Do not develop on `legacy/streamlit`.

Reusable subagents should remain role-specific and implementation-agnostic. They are expected to read this file, the active ExecPlan, the current task, and the repository before acting.

---

## Product Goal

Building a modular AMS (Agency Management System) that can handle multiple insurance products and document types.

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

Do not introduce during this migration:

- full OCR infrastructure;
- generic document page/region graphs;
- several PDF parsing frameworks unless they are proven to be significantly better than the current implementation;
- generalized candidate-resolution engines;
- custom extraction model training;
- a second AI provider merely for abstraction;
- repeated AI verifier loops.

Do not build a generic document extraction platform.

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

The active SQL is a design baseline, not a direct migration script. Reconcile it against the current ORM and Alembic head before implementation.

---

## Security / Data Handling

- Preserve tenant isolation.
- Do not log raw policy documents.
- Do not log policy numbers, VINs, names, addresses, or raw provider responses unless an approved secure diagnostic path explicitly requires it.
- Keep secrets out of source control and logs.
- Preserve authorization boundaries during refactors.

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

- [ ] Migrate to ACORD standards for policy management, database schema, and API design
- [ ] Connect to external APIs for policy data retrieval
- [ ] Implement and update comprehensive testing suite
- [ ] Set up CI/CD pipeline
- [ ] Document API endpoints and usage
- [ ] Create user guides and documentation
- [ ] Audit monitoring and logging setup
- [ ] Plan for production deployment  (currently the project is deployed on Railway)
- [ ] Consider adding data extraction library for better extraction
- [ ] Promote Personal Auto from the thin shared AutoProductProfile to a first-class product module under modules/extraction/products/ (same shape as commercial_auto: schema, prompts, routing, ontology, validators, verification), registered via the ExtractionProductProfile seam — without growing shared global conditionals. Commercial Auto remains the reference module.
- [ ] Group document generators `coi`, `cancellation`, and `no_loss` under `modules/documents/` (or `modules/issuance/`), keep `modules/extraction/` separate; migrate via thin re-exports at the old import paths first (avoid big-bang), then clean call sites in a follow-up. Defer until after the IT/hosting meeting — pure organizational refactor, no behavior change.
- [ ] Post-migration repo hygiene: remove or untrack leftover agent/tooling and scratch artifacts (e.g. `.agent/`, `.devin/`, `HARNESS.md`, tracked `artifacts/` worksheets, `.playwright-cli/`, `output/playwright/` screenshots, and similar leftovers), archive completed migration execplans/plans under something like `docs/history/`, simplify the repo root, and refresh README/GitHub description to FastAPI (not Streamlit). Sweep for other migration-era clutter while doing this — examples are not exhaustive. Keep Alembic history and durable `tests/test_*_migration.py` / SQLite→Postgres ops scripts. No behavior change; defer until after the IT/hosting meeting.
- [ ] Adding in app AI agent with tool call based workflow for policy management document creation.

