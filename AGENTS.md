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
→ protect identifiers
→ route
→ product module
→ AI provider
→ validate
→ optional verifier
→ canonicalize
```

### Identifier protection

Nine identifier kinds — POL, VIN, DL, SSN, EIN, DOB, PHONE, EMAIL and
fallback ID — are replaced with tokens (`POL-01H`, `VIN-02Q`, `DL-03X`,
`SSN-04E`, `EIN-06T`, `DOB-07R`, `PHONE-08K`, `EMAIL-09N`, `ID-05M`) in the
PDF and in every prompt before anything reaches the provider; responses are
restored from a per-run in-memory vault. See `docs/IDENTIFIER_PROTECTION.md`.

- Modules: `identifier_detection` (pure text detection),
  `identifier_vault` (tokens/restore), `identifier_ocr` (optional RapidOCR),
  `identifier_redaction` (PDF plan/redact/withhold/verify),
  `identifier_protection` (orchestration + `ProtectedProvider`).
- Protection runs before upload, classification, extraction and the verifier.
  Every provider call goes through `ProtectedProvider`.
- It fails closed: unreadable PDFs, document-level leaks, or mostly-withheld
  documents block the run (`PROTECTION_*` reason codes). A page that cannot
  be protected or verified is withheld individually rather than blocking.
- A page whose text layer cannot be trusted (unmapped glyph runs, Type3
  fonts, outlined vector text) is OCR'd in the first pass, or withheld as
  `untrusted_text` when OCR is unavailable.
- Scanned pages use local CPU OCR (`rapidocr-onnxruntime`) only to locate
  identifiers; OCR-located values are restored but flagged for review.
- Detection is deterministic (labels, patterns, sweep of known values,
  recall-favoring heuristics). Do not add provider calls to detection.
- The `identifier_*` modules are in the extraction cache-version hash list;
  changes invalidate cached results.
- `IDENTIFIER_PROTECTION=enforce` is required in production.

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
- Do not send unprotected policy numbers, VINs, driver license numbers or SSNs
  to the AI provider; route document bytes and prompts through identifier
  protection. Never log vault contents or token-to-value mappings.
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

Priority order for the company handoff, reviewed 2026-09-07. Work top to bottom
within each tier; partner-owned operational work may run alongside application
fixes. This is a backlog, not authorization to start every item. Detailed evidence
and existing open gates remain in [Roadmap](docs/ROADMAP.md).

### P1 — Production safety and operational ownership

- [ ] Agree hosting and maintenance ownership with the partner IT team: company-controlled accounts, access, incident response, data retention/location, and external AI processing requirements. Railway deployment already exists; the remaining task is operational acceptance, not a new deployment from scratch.
- [ ] Reject missing or unsafe production persistence configuration: require PostgreSQL and durable private object storage for web and workers; prevent silent SQLite/in-memory fallback. Verify actual service roles, dispatch flags, one scheduler, and trusted proxy/ingress boundaries.
- [x] Implement shared production startup validation and shared web/worker artifact-store construction; keep deployment configuration, bucket privacy and scheduler/ingress verification open until checked in the actual service environment.
- [ ] Demonstrate PostgreSQL and object-storage backup restoration in an isolated environment; record recovery time/data-loss targets, retention, recovery steps, and an accountable owner.
- [ ] Integrate a real private malware scanner for document uploads, including quarantine and tested outage behavior. The current allow-all implementation is not scanning.
- [ ] Verify monitoring and safe logging: actionable alerts for database, Redis, storage and worker failures, a background-job smoke check, and a tested incident notification destination. Do not log raw policy data or secrets.
- [x] Add a bounded operational-check CLI with read-only checks by default and explicit synthetic S3/worker exercises; external scheduling and alarm delivery remain open.

### P2 — Reliable releases and operator confidence

- [ ] Confirm required CI checks and branch protection; align Docker/CI Python versions, adopt reviewed dependency pins/constraints, and add a production-image build/smoke check. Existing CI does not establish these controls are enforced.
- [x] Prepare Python 3.12 Docker/CI alignment, a shared resolved dependency lock, and an image build/startup CI job. Branch-protection eligibility and a successful remote image run remain separate acceptance evidence.
- [ ] Extend the existing test suite only for demonstrated gaps: production configuration failures, recovery/storage behavior, authorization/tenant boundaries, and critical policy/COI workflows. Complete the isolated PostgreSQL and operator evidence gates in the Roadmap; do not rebuild the test suite from scratch.
- [ ] Strengthen extraction evaluation with reviewed sanitized fixtures and protected holdouts; measure critical-field accuracy, correction burden, cost and latency before changing extraction strategy. Live provider runs require explicit authorization.
- [ ] Create concise operator guides for upload, review, duplicate/update handling and document issuance; record user acceptance of the primary workflows. Existing technical documentation is not a substitute for operator instructions.
- [ ] Document supported HTTP/integration endpoints, authentication, errors and operational limits before handing integration maintenance to the partner. Do not imply a public API exists for every internal HTMX route.

### P3 — Product improvements justified by business demand

- [ ] Promote Personal Auto from the thin shared AutoProductProfile to a first-class product module under `modules/extraction/products/` when its usage or maintenance needs justify it. Follow the Commercial Auto reference through the ExtractionProductProfile seam without growing shared global conditionals.
- [ ] Connect to external APIs for policy data retrieval after selecting a concrete carrier/CRM use case, securing access, and defining source ownership and conflict handling.
- [ ] Evaluate a data extraction library only against a measured accuracy, cost or latency gap using the frozen evaluation baseline; do not add another parsing framework speculatively.
- [ ] Assess ACORD mapping requirements for the selected integration use case before migrating policy management, schema or API contracts. Keep broad schema conversion deferred until scope and compatibility are established.

### P4 — Deferred organization and exploratory features

- [ ] Group document generators `coi`, `cancellation`, and `no_loss` under `modules/documents/` (or `modules/issuance/`), keeping `modules/extraction/` separate. Start with thin re-exports, then update callers in a follow-up. Pure organizational refactor with no behavior change; defer until after the IT/hosting meeting and higher-priority operational work.
- [ ] Explore an in-app AI agent for policy management and document creation only after the underlying workflows are reliable; define tool authorization, human confirmation for consequential actions, auditability, evaluation and cost limits first.

### Completed preparation

- [x] Repository handoff hygiene prepared on the working branch: archived historical plans, relocated the plan authoring guide, removed tracked local tooling outputs, and excluded local secrets/test artifacts from container builds. Focused documentation/architecture checks passed. This does not mean merged or deployed.
- [x] Prepared a bounded hosting review and meeting checklist; corrected misleading production-enforcement documentation. Live infrastructure validation and the P1 acceptance work above remain open.

