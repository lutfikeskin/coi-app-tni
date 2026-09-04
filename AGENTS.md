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

Active migration plan:

```text
docs/execplans/pipeline-migration-execplan.md
```

`main` is FastAPI / Jinja / HTMX, deployed on Railway. Pipeline-migration milestones 0–15 are implemented there. `legacy/streamlit` is the frozen Streamlit Cloud CCM app (hotfix only). Use GitHub Flow: short-lived branches and PRs into `main`. Do not add `dev` or `staging` git branches. Do not develop on `legacy/streamlit`.

This file contains **project-specific architectural and migration rules**.

Reusable subagents should remain role-specific and implementation-agnostic. They are expected to read this file, the active ExecPlan, the current task, and the repository before acting.

---

## Product Goal

Build a modular insurance policy data platform in which document extraction is one ingestion source into a source-neutral canonical policy domain.

The target direction is:

```text
document / API / manual / import
        ↓
CanonicalPolicyDraft
        ↓
validation / review
        ↓
CanonicalPolicyWriter
        ↓
PolicyRevision + current operational projection
```

For document ingestion:

```text
PDF
  ↓
light preflight
  ↓
product + document routing
  ↓
product module
  ↓
structured AI provider
  ↓
deterministic validation
  ↓
optional one-pass targeted verification
  ↓
CanonicalPolicyDraft
```

---

## Preserve Existing Investments

Do not turn this migration into a rewrite of unrelated application layers.

Preserve unless a milestone explicitly changes them:

- FastAPI / Jinja / HTMX presentation boundaries;
- `AppRuntime`;
- `core/application/`;
- durable jobs;
- artifact storage;
- authorization boundaries;
- extraction job lifecycle;
- extraction review workflow;
- duplicate / no-op handling;
- document provenance;
- `ExtractionRun`;
- `ExtractedField`;
- `PolicyMaster`;
- `PolicyTerm`;
- `Account`;
- `Party`;
- coverage canonicalization;
- coverage ontology;
- normalization utilities;
- PostgreSQL / Alembic ownership;
- regression comparison utilities;
- extraction correction analytics.

---

## Extraction Architecture Rules

The extraction system is not the product.

Keep the runtime small:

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
- Classifier disagreement should be recorded, not silently override the user.
- Route using the effective `(product_type, document_type)` combination.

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

Gemini remains the primary provider for this migration.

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

Maximum one targeted verifier pass per extraction run.

Flow:

```text
initial extraction
→ deterministic validation
→ optional targeted verification
→ deterministic validation
→ PASS / REVIEW / BLOCK
```

Do not create repeated verification loops.

### Extraction strategy

Initial strategies:

```text
ONE_SHOT
TARGETED
```

`ONE_SHOT` remains the default.

`TARGETED` should only be introduced or expanded when evaluation proves a measurable benefit.

### PDF preflight

Keep preflight minimal.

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
- extraction candidate graphs;
- evidence graphs;
- several PDF parsing frameworks;
- generalized candidate-resolution engines;
- custom extraction model training;
- a second AI provider merely for abstraction;
- repeated AI verifier loops.

Do not build a generic document-intelligence platform.

---

## Canonical Policy Domain

The canonical policy domain must be source-neutral.

Possible ingestion sources include:

```text
AI document extraction
carrier API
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

During migration:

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

The active target SQL is a design baseline, not a direct migration script. Reconcile it against the current ORM and Alembic head before implementation.

---

## Deferred Platform Work

Do not launch these migrations unless a concrete dependency or approved milestone requires them:

- broad Customer / Account / Party identity redesign;
- `AccountServiceAssignment` migration beyond current operational needs;
- carrier / AMS / CRM integration tables;
- external identity framework;
- large analytics/reporting schema expansion.

Architect for extension without implementing hypothetical infrastructure prematurely.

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

At minimum, implementation milestones should use focused tests and the project closure suite where applicable.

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

## Git / Migration Workflow

Each migration milestone should normally be:

```text
1–2 meaningful implementation steps
1 short-lived branch
1 bounded PR
```

Child branches should start from:

```text
main
```

Do not:

- start the next milestone automatically;
- push;
- create a PR;
- merge;
- change production authority;

without explicit authorization where required by the active workflow.

---

## Harness Workflow

Use the BB Harness plugin only when the operator explicitly starts a run. Ordinary threads remain ordinary.

Standard flow:

```text
Explore (parent)
    ↓
Plan / explicit DAG (parent)
    ↓
Worker (visible child, one node)
    ↓
Critic (visible child)
    ↓
Promote (visible child)
```

Rules:

- Read `bb harness status` before every transition.
- Treat DAG state as phase authority; do not use generic `advance` or `rewind`.
- Work one active node at a time.
- Child completion requires a meaningful summary or safe relative `artifacts/` reference.
- An idle, empty, failed, interrupted, or manually stopped child is not evidence of success.
- Critic must return `APPROVE`, structured `REWORK`, or `BLOCK` with a mandatory summary.
- Normal correction is Critic `REWORK`; do not use `plan reopen` as a shortcut.
- `plan reopen` and `set-phase` are recovery-only and require an explicit audit reason.
- If Harness reports stale state, refresh and inspect the current revision and attempt. Never retry blindly.
- Do not start the next node, push, create a PR, merge, or change production authority without the authorization required by the current task.

### Explore usage

Use Explore to reduce repository uncertainty before planning, especially for:

- cross-cutting refactors;
- database migrations;
- unfamiliar subsystems;
- authority/history changes;
- dependency-sensitive changes;
- legacy behavior rationalization.

Keep narrow, already-localized tasks bounded; do not invent discovery work merely to fill a phase.

### Exceptional specialist review

A separate specialist review is optional and should address one precise exceptional-risk question, such as:

- non-trivial database migration safety;
- tenant/security boundary;
- risky data backfill;
- dependency/runtime decision;
- production authority cutover.

It does not replace Critic and cannot approve its own implementation.

---

## Promote Report

After Critic approval, Promote should report:

1. **What changed**
2. **Why it matters**
3. **Architecture impact**
4. **Verification performed**
5. **Remaining risks / deferred work**
6. **Next milestone**

Then stop.
