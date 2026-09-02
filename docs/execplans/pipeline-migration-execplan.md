# Insurance Policy Platform — Architecture Refactor & Migration Plan

- **Baseline repository branch:** `feat/htmx-jinja-migration`
- **Accepted repository baseline SHA:** `e192565a830b3d3a20d9e9f572bd45e56206f5b0`
- **Target integration branch:** `pipeline-migration`
- **M0 child-branch starting point:** local `pipeline-migration` HEAD `201b2e9679e51d59f638a077d3b6ef24d3bfd87e`
- **M0 working branch:** `pipeline-migration-m00-architecture-baseline`
- **Primary architectural direction:** AI-first extraction + product modules + deterministic validation + targeted AI verification + immutable policy revisions.

Git cannot create nested `pipeline-migration/m00-*` refs while the integration branch `pipeline-migration` exists. Milestone 0 therefore uses `pipeline-migration-m00-architecture-baseline`. This plan is the accepted future architecture. It is not a description of current runtime behavior.

---

## Executive Summary

The current codebase should **not** be rewritten wholesale.

The correct migration is a controlled transformation of two architectural areas:

1. **Extraction architecture**
   - from a centralized Gemini-heavy extraction pipeline
   - to a small AI extraction runtime with product-specific modules, schemas, prompts, validators, and targeted verification.

2. **Policy persistence architecture**
   - from mutable current-state `Policy` rows plus diff/history/event tables
   - to an immutable `PolicyRevision` model, while retaining the existing current-state tables as operational projections during migration.

The existing FastAPI/Jinja/HTMX, application-service, durable-job, artifact-storage, extraction-run, review, provenance, Alembic, account/party, `PolicyMaster`, and `PolicyTerm` architecture should largely be preserved.

The strategic goal is:

> **Extraction becomes one input source into a source-neutral insurance policy platform.**

Execution must remain deliberately small: each milestone should normally contain only **1–2 meaningful implementation steps**, with identity/integration infrastructure deferred until a real use case requires it.

---

# 1. Current Architecture

## 1.1 Application Architecture

The branch already has a strong application boundary.

```mermaid
flowchart TD
    B[Browser] --> W[FastAPI / Jinja / HTMX]
    W --> A[AppRuntime + core/application services]
    A --> D[Domain utilities / integrations]
    D --> DB[(SQLAlchemy / PostgreSQL)]
    D --> P[External providers]

    J[Worker / Durable Job] --> A
```

### Preserve

- FastAPI routes
- HTMX/Jinja rendering
- `AppRuntime`
- `core/application/`
- durable jobs
- artifact storage
- authorization boundaries
- PostgreSQL/Alembic ownership
- review workflows

### Do not turn this migration into

- a frontend rewrite;
- a route rewrite;
- a worker rewrite;
- an authentication rewrite;
- a generic service-layer rewrite.

---

## 1.2 Current Extraction Flow

Conceptually, the current extraction flow is approximately:

```mermaid
flowchart TD
    PDF[PDF] --> PP[PdfProcessor]
    PP --> H[Hash / page count / native text / layout hints]
    H --> R[Routing hints]
    R --> C[Gemini classification when needed]
    C --> E[Gemini one-shot extraction]
    E --> S[Global response schema]
    S --> P[Global prompt factory]
    P --> N[Normalization]
    N --> O[Coverage ontology checks]
    O --> RP[Deterministic repairs / text candidates / backfills]
    RP --> EV[Post-hoc evidence]
    EV --> Q[Quality / audit metadata]
    Q --> RV[Human review]
```

The core issue is not that Gemini exists.

The problem is that product concerns, provider concerns, extraction orchestration, postprocessing, repairs, confidence, and validation are too centralized.

---

# 2. Main Architectural Problems

## 2.1 Product-specific logic is centralized

The current architecture still contains large centralized files for:

- prompts;
- schemas;
- routing conditionals;
- product-specific validation;
- product-specific extraction behavior.

The codebase already has an `ExtractionProductProfile` seam. That seam should become the real product boundary instead of creating a second plugin mechanism.

---

## 2.2 Provider details leak upward

Gemini-specific request types should be isolated behind a thin provider boundary.

The orchestration layer should conceptually perform one operation:

```text
generate structured output
```

The product layer should know:

- prompt;
- schema;
- ontology;
- validators.

The provider layer should know:

- Gemini SDK;
- uploads;
- context cache;
- retries;
- token accounting;
- cost;
- latency;
- provider-specific configuration.

---

## 2.3 Postprocessing mixes several responsibilities

Current extraction assembly contains multiple categories of logic:

```text
normalization
ontology enforcement
cross-field validation
derived fields
secondary local extraction
text-based repair
coverage synthesis
audits
```

These should be separated conceptually.

### Keep

- type normalization;
- canonical coverage normalization;
- VIN normalization;
- deterministic ontology checks;
- derived display fields;
- deterministic cross-field checks.

### Instrument and reconsider

- local text extraction used to repair AI output;
- coverage text candidates;
- memo repair logic;
- GL text-limit recovery;
- physical-damage text recovery;
- aggressive coverage backfill.

These should not be deleted blindly. They should be measured and retired only when the new validator/verifier pipeline proves equivalent or better accuracy.

---

# 3. Target Architecture

This section is the future architecture. Current extraction still uses the centralized Gemini pipeline. Current persistence still uses mutable Policy plus PolicyHistory.

```mermaid
flowchart TD

    subgraph INGESTION[Ingestion Sources]
        DOC[Document Upload]
        API[Carrier / AMS / CRM API]
        MAN[Manual Entry / Import]
    end

    DOC --> PREFLIGHT[Light PDF Preflight]
    PREFLIGHT --> ROUTE[Product + Document Routing]
    ROUTE --> STRAT[Extraction Strategy]

    STRAT --> ONE[One-shot AI Extraction]
    STRAT --> TARGET[Targeted / Mapped Extraction]

    ONE --> PC[Product Contract]
    TARGET --> PC

    PC --> PROVIDER[Structured AI Provider]
    PROVIDER --> VAL[Deterministic Validators]

    VAL -->|clean| DRAFT[Normalized Policy Draft]
    VAL -->|suspicious| VERIFY[Targeted AI Verification]
    VERIFY --> VAL

    API --> DRAFT
    MAN --> DRAFT

    DRAFT --> REVIEW[Human Review When Required]
    REVIEW --> WRITE[Canonical Policy Writer]

    WRITE --> PM[PolicyMaster]
    PM --> PT[PolicyTerm]
    PT --> PR[Immutable PolicyRevision]
```

---

# 4. Extraction Runtime Target

## 4.1 Recommended package structure

```text
modules/extraction/

    pipeline.py
    document_routing.py
    strategy.py
    pdf_ops.py

    provider.py
    gemini_provider.py

    products/
        base.py

        commercial_auto/
            profile.py
            schema.py
            prompts.py
            validators.py

        personal_auto/
            profile.py
            schema.py
            prompts.py
            validators.py

        general_liability/
            profile.py
            schema.py
            prompts.py
            validators.py

        motor_truck_cargo/
            profile.py
            schema.py
            prompts.py
            validators.py

    validation/
        common.py
        result.py

    legacy_repairs/
        ...
```

The exact filenames can vary. The boundaries should not.

---

## 4.2 Pipeline responsibility

The pipeline should orchestrate only:

```mermaid
flowchart LR
    A[Preflight] --> B[Routing]
    B --> C[Strategy]
    C --> D[Product Contract]
    D --> E[Provider]
    E --> F[Validation]
    F --> G{Suspicious?}
    G -->|No| H[Normalized Result]
    G -->|Yes| I[Targeted Verification]
    I --> F
```

The pipeline should **not** contain every insurance product's business rules.

---

## 4.3 Product module responsibility

A product module should own:

- product code;
- supported document types;
- schema version;
- structured response schema;
- prompt version;
- prompt builder;
- critical fields;
- product validators;
- routing hints;
- ontology restrictions/extensions;
- evaluation configuration.

A product module should **not** import the Gemini SDK.

---

## 4.4 Shared ontology strategy

Do not duplicate the entire coverage registry into every product.

Initially:

```text
shared coverage ontology
        +
product-specific constraints
```

Later, split ontology modules only if real product complexity justifies it.

---

# 5. Provider Abstraction

## 5.1 Neutral request

Conceptually:

```text
StructuredGenerationRequest
    model
    document/file reference
    prompt
    response_schema
    generation_settings
    metadata
```

## 5.2 Neutral result

```text
StructuredGenerationResult
    structured_data
    usage
    provider_request_id
    model
    latency
```

## 5.3 Dependency direction

```mermaid
flowchart TD
    PIPE[Extraction Pipeline] --> IFACE[StructuredGenerationProvider]
    IFACE --> GEM[GeminiProvider]
    GEM --> SDK[google.genai]
```

Only the Gemini adapter depends on Gemini-specific types.

Do **not** add a second provider merely to prove that the abstraction exists.

---

# 6. Validation Architecture

Validators should return explicit structured findings rather than silently mutating values.

## 6.1 Validation result

Conceptually:

```text
ValidationResult

severity:
    info
    warning
    error
    critical

code:
    INVALID_VIN
    DUPLICATE_VIN
    INVALID_DATE_RANGE
    MISSING_POLICY_NUMBER
    INVALID_COVERAGE_CODE
    INVALID_LIMIT
    INVALID_NAIC
    BROKEN_VEHICLE_REFERENCE
    PRODUCT_MISMATCH
    ...

field_path
entity_key
message
```

## 6.2 Example Commercial Auto validations

- effective date must precede expiration date;
- VIN must be structurally valid;
- VIN must be unique within the policy;
- policy number must exist where required;
- NAIC must normalize correctly;
- coverage code must be allowed for Commercial Auto;
- limit keys must match the declared `limit_structure`;
- deductibles cannot be negative;
- vehicle-scoped coverages must reference an existing vehicle;
- duplicate coverage identities should be flagged;
- user-selected product and model-classified product disagreements must be recorded.

## 6.3 Core rule

Validators:

```text
detect
```

They do **not**:

```text
invent
guess
silently manufacture document facts
```

---

# 7. System Review Signals

Model confidence should stop being authoritative.

Use system-derived disposition:

```text
PASS
REVIEW
BLOCK
```

with reason codes.

Example:

```text
REVIEW

Reasons:
- USER_MODEL_PRODUCT_DISAGREEMENT
- DUPLICATE_VIN
- COVERAGE_VEHICLE_REFERENCE_INVALID
```

This produces an explainable review system without pretending that arbitrary confidence percentages are calibrated probabilities.

---

# 8. Targeted AI Verification

The verifier is not a second full extraction pass and must not become an agentic retry loop.

Use it only after deterministic validation detects a specific issue.

```mermaid
flowchart TD
    EX[Initial Extraction] --> V1[Deterministic Validation]
    V1 --> OK{Verifier needed?}
    OK -->|No| DONE[PASS / REVIEW / BLOCK]
    OK -->|Yes| TV[One Targeted AI Verification Pass]
    TV --> V2[Run Deterministic Validators Again]
    V2 --> FINAL[PASS / REVIEW / BLOCK]
```

### Hard rule

At most **one targeted verification pass** per extraction run.

Do not allow:

```text
verify
→ validate
→ verify
→ validate
→ ...
```

Provide the verifier only:

- suspicious fields;
- current extracted values;
- validation findings;
- product contract context;
- bounded document context/pages when practical.

Ask it to:

```text
verify or correct these specific fields
```

not:

```text
re-extract the entire document
```

If the post-verification result still fails critical validation, route it to human review or block it.

# 9. Extraction Strategy

Keep routing intentionally small.

Initial strategy enum:

```text
ONE_SHOT
TARGETED
```

### Light preflight only

Preflight may provide:

```text
file validity
file size
page count
basic native-text availability
optional scanned/native/mixed hint
```

Use the current PDF utility if it is sufficient. Add one lightweight adapter such as `pdf-inspector` only if it improves an actual routing decision.

Do not create a PDF-processing subsystem merely to support strategy selection.

### Decision inputs

Possible routing inputs:

- page count;
- user-selected product;
- resolved product;
- document type;
- known/unknown form;
- native text availability;
- schedule/table indicators;
- measured historical performance.

Preserve `ONE_SHOT` as the default.

For larger or measurably difficult packets:

```mermaid
flowchart TD
    PDF[Complex PDF] --> MAP[Cheap AI Mapping Pass]
    MAP --> SEC[Relevant Pages / Sections]
    SEC --> EXT[Product-specific Targeted Extraction]
    EXT --> VAL[Validation]
```

Do not introduce targeted routing before the evaluation baseline and validators can prove that it improves accuracy, cost, or latency.

Do not add:

- document-region graphs;
- candidate-resolution engines;
- generalized OCR pipelines;
- several PDF frameworks;
- evidence graphs.

# 10. Canonical Policy Domain

The most important persistence change is the move to immutable revisions.

## 10.1 Current conceptual model

```mermaid
flowchart TD
    A[Account / Party] --> PM[PolicyMaster]
    PM --> PT[PolicyTerm]
    PT --> P[Mutable Policy]
    P --> V[Vehicles]
    P --> D[Drivers]
    P --> C[Coverages]
    P --> I[Additional Interests]

    P --> H[PolicyHistory Diff Log]
    P --> T[PolicyTransaction]
    P --> E[PolicyEndorsement]
```

This creates several competing ways to understand history.

---

## 10.2 Target model

```mermaid
flowchart TD
    A[Account] --> APR[AccountPartyRole]
    APR --> PARTY[Party]

    A --> PM[PolicyMaster]
    PM --> PT[PolicyTerm]
    PT --> PR[PolicyRevision]

    PR --> PPR[PolicyPartyRole]
    PPR --> PARTY

    PR --> SNAP[Canonical Snapshot]
    PR --> CHG[PolicyRevisionChange]

    DOC[Document] --> DL[DocumentLink]
    DL --> PR

    DOC --> RUN[ExtractionRun]
    RUN --> EF[ExtractedField]
    EF --> RD[ReviewDecision]
```

---

# 11. Canonical Authority Table

| Concept | Canonical Authority |
|---|---|
| Servicing/customer relationship | `accounts` |
| Person/company/carrier/agency identity | `parties` |
| Account ↔ identity role | `account_party_roles` |
| CCM/Agent ownership | `account_service_assignments` |
| Stable insurance contract | `policy_masters` |
| Renewal/effective period | `policy_terms` |
| Historical policy truth | `policy_revisions` |
| Semantic change history | `policy_revision_changes` |
| Named insured / carrier / interest role | `policy_party_roles` |
| Current operational state | existing `policies` + child tables during migration |
| Source document | existing `documents` |
| AI extraction execution | existing `extraction_runs` |
| Field-level extraction | existing `extracted_fields` |
| Human field decision | `review_decisions` |
| Document ↔ domain provenance | `document_links` |
| External provider identity | `external_identities` |
| Integration configuration | `integration_connections` |
| Integration execution | `integration_sync_runs` |

---

# 12. New Database Tables

## 12.1 `policy_revisions`

Recommended conceptual schema:

```text
policy_revisions
----------------
id
tenant_id
policy_term_id
revision_number
previous_revision_id

snapshot_schema_version
canonical_snapshot
content_hash

change_kind
effective_at
recorded_at

source_kind
source_document_id
source_extraction_run_id
actor_user_id / actor_membership_id
```

Important constraints:

```text
UNIQUE(policy_term_id, revision_number)
UNIQUE(policy_term_id, content_hash)

previous_revision_id must belong to the same policy term
current_revision_id must reference a revision from the same policy term
canonical no-op => no new revision
```

---

## 12.2 `policy_revision_changes`

```text
policy_revision_changes
-----------------------
id
policy_term_id
from_revision_id
to_revision_id

changed_paths
change_summary_json

created_at
```

Keep v1 deliberately simple. The canonical snapshots already allow full reconstruction. Rich semantic diffs or JSON Patch can be added later if reporting needs justify them.

This becomes the long-term policy-history authority.

---

## 12.3 `policy_party_roles`

```text
policy_party_roles
------------------
policy_revision_id
party_id
role_code
```

Role examples:

```text
named_insured
additional_named_insured
additional_insured
carrier
producer
loss_payee
lienholder
certificate_holder
```

---

## 12.4 `document_links`

A document may link to:

```text
Account
Party
PolicyMaster
PolicyTerm
PolicyRevision
```

An endorsement therefore becomes:

```text
Endorsement Document
        ↓
PolicyRevision
```

rather than a competing policy-state aggregate.

---

## 12.5 `review_decisions`

Suggested logical model:

```text
review_decisions
----------------
id
extracted_field_id
decision

accepted
corrected
rejected
deferred

corrected_value
actor_user_id
created_at

promoted_policy_revision_id
```

This is more useful than treating `human_corrected = true/false` as the only durable review signal.

---

## 12.6 Deferred platform tables

The following concepts remain valid long-term architecture, but they are **not required for this extraction/revision refactor unless an active use case needs them**:

```text
account_service_assignments
integration_connections
external_identities
integration_sync_runs
```

Do not launch an identity/CRM/integration redesign simply because the future platform may need it.

When the first real carrier/AMS/CRM integration is implemented, use source-neutral external identities rather than adding provider-specific IDs across domain tables.

---

# 13. Current Projection Strategy

Do not immediately make every operational query read revision JSON.

Use:

```mermaid
flowchart TD
    WRITE[Canonical Policy Writer] --> REV[Immutable PolicyRevision]
    WRITE --> PROJ[Current Operational Projection]

    PROJ --> P[Policy]
    P --> V[Vehicle]
    P --> D[Driver]
    P --> C[Coverage]
    P --> I[AdditionalInterest]

    REV --> HIST[Historical Reconstruction]
```

During migration:

```text
PolicyRevision
    = historical authority

Policy / Vehicle / Driver / Coverage / AdditionalInterest
    = current operational projection
```

This keeps:

- search;
- dashboard;
- COI generation;
- current-policy screens;
- reporting;

fast and stable while history migrates safely.

---

# 14. Source-Neutral Policy Draft

Define one versioned canonical write contract:

```text
CanonicalPolicyDraft
```

Conceptually:

```text
identity
term
parties
coverages
vehicles
drivers
additional_interests
product_extensions
source_provenance
```

Every source must converge on this contract.

```mermaid
flowchart LR
    G[Gemini PDF Extraction] --> D[Canonical Policy Draft]
    C[Carrier API] --> D
    B[Bitrix / AMS] --> D
    M[Manual Edit] --> D
    I[Import] --> D
    E[Endorsement] --> D
    R[Renewal] --> D

    D --> V[Validation / Review]
    V --> W[Canonical Policy Writer]
    W --> PR[PolicyRevision]
```

---

# 15. Revision Semantics

Explicitly define:

| Event | Target |
|---|---|
| New issuance | new revision |
| Manual edit | new revision |
| Human review correction | new revision |
| Endorsement | new revision |
| Carrier/API change | new revision |
| Cancellation | new revision |
| Reinstatement | new revision |
| Renewal | new `PolicyTerm` + initial revision |
| Rewrite | new `PolicyMaster` + policy relationship/link |
| Canonically identical payload | no new revision |

---

# 16. Exact Migration Milestones

Each milestone should normally contain **one or two meaningful implementation steps** and one bounded PR.

Do not begin the next milestone automatically.

---

## Milestone 0 — Architecture Baseline

**Branch**

```text
pipeline-migration-m00-architecture-baseline
```

The nested name `pipeline-migration/m00-architecture-baseline` cannot be created while `pipeline-migration` exists as a Git branch.

### Steps

1. Record the accepted `feat/htmx-jinja-migration` baseline SHA `e192565a830b3d3a20d9e9f572bd45e56206f5b0` and the M0 starting point `201b2e9679e51d59f638a077d3b6ef24d3bfd87e` (local `pipeline-migration` HEAD).
2. Reconcile architecture docs around the AI-first target, product modules, immutable revisions, deterministic validation, and explicit non-goals. Do not imply that this target is already implemented.

### Exit Gate

No runtime behavior changes. Documentation describes one consistent future target.

---

## Milestone 1 — Minimal Evaluation Baseline

**Branch**

```text
pipeline-migration/m01-extraction-baseline
```

### Steps

1. Freeze the current extraction contract and define the minimum regression metrics for critical fields, collections, cost, latency, and human correction.
2. Capture a reproducible baseline using the currently available sanitized fixtures.

### Important Rule

Do **not** block modularization on completing the full long-term fixture corpus.

Expand sanitized fixtures and protected holdouts continuously. Require the full promotion-grade corpus before any future authority/autonomy increase.

### Exit Gate

Future extraction changes can be compared against a known baseline.

---

## Milestone 2 — Canonical Policy Contract

**Branch**

```text
pipeline-migration/m02-policy-domain-contract
```

### Steps

1. Define versioned `CanonicalPolicyDraft v1` and `CanonicalPolicySnapshot v1`, including source provenance.
2. Define canonical hashing/no-op semantics and compatibility mapping to the current `Policy` projection.

### Exit Gate

Document, API, import, and manual sources can converge on one canonical contract.

---

## Milestone 3 — Policy Revision Core

**Branch**

```text
pipeline-migration/m03-policy-revision-core
```

### Steps

1. Add `policy_revisions` through Alembic, including revision number, previous revision, snapshot version, canonical snapshot, content hash, source metadata, and required constraints.
2. Add the smallest application service needed to create/read revisions and reject canonical no-ops.

### Exit Gate

Revision creation is deterministic, tenant-safe, and tested. Current production writes are not cut over yet.

---

## Milestone 4 — Revision Provenance

**Branch**

```text
pipeline-migration/m04-revision-provenance
```

### Steps

1. Add `policy_revision_changes` and `document_links` with minimal `changed_paths` + `change_summary_json`.
2. Persist source document/extraction provenance for newly created revisions.

### Exit Gate

A revision can explain its predecessor, source, and changed paths without introducing a complex diff framework.

---

## Milestone 5 — Revision Backfill

**Branch**

```text
pipeline-migration/m05-revision-backfill
```

### Steps

1. Build an idempotent backfill from the current `Policy` + child tables into `PolicyRevision #1`.
2. Verify counts, hashes, tenant isolation, and no reinterpretation of legacy values.

### Important Rule

This is a representation migration, not a data-cleaning project.

### Exit Gate

Every existing policy has a baseline immutable revision.

---

## Milestone 6 — Canonical Writer + Dual Write

**Branch**

```text
pipeline-migration/m06-canonical-writer
```

### Steps

1. Introduce `CanonicalPolicyWriter` (or equivalent) to create a revision and update the current operational projection.
2. Route one existing policy persistence path through it transactionally and verify projection/revision equivalence.

### Exit Gate

A successful write produces one immutable revision plus the matching current projection in the same transaction.

---

## Milestone 7 — Commercial Auto Product Module

**Branch**

```text
pipeline-migration/m07-commercial-auto-module
```

### Steps

1. Move Commercial Auto schema, prompt/profile, routing metadata, and ontology constraints behind the existing product-profile seam.
2. Update routing/pipeline lookup so Commercial Auto is resolved through the module without changing extraction behavior.

### Exit Gate

Commercial Auto is the reference product module and matches or beats the frozen baseline.

---

## Milestone 8 — Thin AI Provider Boundary

**Branch**

```text
pipeline-migration/m08-ai-provider-boundary
```

### Steps

1. Define neutral structured-generation request/result types.
2. Adapt the existing Gemini transport behind that boundary while preserving retries, caching, usage, budgets, cost, and latency telemetry.

### Exit Gate

Only the Gemini adapter imports Gemini-specific SDK request types. No second provider is added.

---

## Milestone 9 — Validation Runtime

**Branch**

```text
pipeline-migration/m09-validation-runtime
```

### Steps

1. Introduce structured validation findings (`severity`, `code`, `field_path`, `entity_key`, `message`) and shared validators.
2. Add Commercial Auto deterministic validators and persist a bounded validation summary.

### Exit Gate

Every Commercial Auto extraction has deterministic, reproducible validation results and validators never fabricate source facts.

---

## Milestone 10 — Review Disposition

**Branch**

```text
pipeline-migration/m10-review-disposition
```

### Steps

1. Derive `PASS`, `REVIEW`, or `BLOCK` from system signals and validation findings.
2. Surface reason codes in review DTOs/presenters while retaining model confidence only as historical metadata.

### Exit Gate

Review priority is reproducible without treating LLM self-confidence as authority.

---

## Milestone 11 — Targeted AI Verification

**Branch**

```text
pipeline-migration/m11-targeted-verification
```

### Steps

1. Define verifier-eligible validation failures and implement one bounded verification call for suspicious fields only.
2. Re-run deterministic validation once and record verification usage, additional cost/latency, and final disposition.

### Hard Rule

Maximum one verifier pass per extraction run.

### Exit Gate

Verification demonstrates measurable value on the evaluation corpus.

---

## Milestone 12 — Simple vs Targeted Extraction Strategy

**Branch**

```text
pipeline-migration/m12-extraction-strategy
```

### Steps

1. Introduce `ONE_SHOT` and `TARGETED`, with `ONE_SHOT` remaining the default and only minimal preflight signals.
2. Add a cheap AI mapping pass for only the large/complex cohort where evaluation shows a measurable advantage.

### Exit Gate

Targeted mode improves accuracy, cost, or latency for the documents routed into it.

---

## Milestone 13 — Legacy Repair Rationalization

**Branch**

```text
pipeline-migration/m13-repair-rationalization
```

### Steps

1. Classify existing postprocessing/repair logic into normalization, validation, safe derivation, or secondary extraction/repair.
2. Measure category-D repairs and choose `keep`, `restrict`, `replace with verifier`, or `retire`.

### Exit Gate

Extraction assembly is primarily normalize → validate → derive → assemble, rather than a hidden second extraction engine.

---

## Milestone 14 — Source-Neutral Policy Draft

**Branch**

```text
pipeline-migration/m14-source-neutral-draft
```

### Steps

1. Define `ApplyPolicyDraft(draft, source_type, source_identifier, actor, effective_at, provenance)`.
2. Route the reviewed extraction save path through this source-neutral use case.

### Exit Gate

The canonical policy writer has zero Gemini dependency.

---

## Milestone 15 — History Cutover

**Branch**

```text
pipeline-migration/m15-history-cutover
```

### Steps

1. Make new policy history read from `PolicyRevision` / `PolicyRevisionChange`.
2. Stop creating new canonical history through legacy history mechanisms while retaining legacy tables for compatibility.

### Exit Gate

Every new policy-state mutation is reconstructable from immutable revisions.

---

## Pre-M16 Cleanup — Readiness Reconciliation

**Branch**

```text
pipeline-migration-pre-m16-cleanup
```

### Steps

1. Reconcile the repository's documentation contracts and record the completed M0–M15 state.
2. Run provider-free deterministic and local browser verification, and report unavailable PostgreSQL evidence without weakening its gate.

### Non-Goals

Do not add a product, activate `TARGETED`, call a live provider, run a production backfill, change schema/Alembic, remove legacy history tables, or reopen M15 history authority.

### Exit Gate

Repository-local documentation and provider-free suites are green, executed checks and unavailable external gates are reported exactly, and the diff remains outside product, provider, production-data, and schema behavior.

---

## Post-M15 structural ownership cleanup

Start from `pipeline-migration` after Pre-M16 Cleanup lands. Do **not** mix this with M16 product expansion, schema/Alembic, live providers, `TARGETED` activation, or M5 production backfill.

One short-lived branch and one PR per SOC node. Do not start the next node without authorization.

```mermaid
flowchart TD
  reviewSave[PolicyReview.save]
  jobSave[ExtractionJobService.save_review]
  persistApply[PolicyPersistence.flush_and_revise]
  writer[CanonicalPolicyWriter.write]
  revision[PolicyRevisionService.create_revision]
  pipeline[ExtractionPipeline.run]
  verify[one_verifier_pass]
  profile[ProductProfile.validate]

  reviewSave --> persistApply
  jobSave -->|"merge artifact + stamp"| reviewSave
  persistApply --> writer
  writer --> revision
  pipeline --> profile
  pipeline --> verify
```

Non-goals for all three PRs: no new product, no second AI provider, no OCR/page graphs, no `PolicyHistory` table drop, no silent reinterpret of legacy values, no Streamlit-to-HTMX rewrite.

### SOC-1 — One write owner

**Branch:** `pipeline-migration-write-owner`

1. Break the `PolicyReview.save` ↔ `ExtractionJobService` cycle. Job-backed HTTP/Streamlit save calls `ExtractionJobService` for artifact merge, idempotency, related-policy, and terminal stamp only. `PolicyReview.save` accepts a payload command only.
2. `PolicyPersistenceService` is the only `persist_projection` implementer. All `save_reviewed` forks go through the same `_apply_canonical_write` path. Fold `PolicyDraftApplicationService` into `apply_policy_draft`. Production no-op uses `is_canonical_noop` / `stored_snapshot_is_canonical_noop`. Delete dead `HistoryService.compare_and_record` and `_persist_reviewed_extraction`.

**Exit:** reviewed create/update/endorsement/no-op still behave the same; provider-free closure suite plus focused revision/writer/review/job tests. No Alembic.

### SOC-2 — Small extraction runtime

**Branch:** `pipeline-migration-extraction-runtime`

1. Rename `GeminiExtractionPipeline` to `ExtractionPipeline`. Keep Gemini inside `gemini_transport.py`; orchestrator talks `StructuredGenerationProvider`. Move `_run_targeted_verification` out of the class. Move `process_pdf` to a tiny entry module. Required Protocol methods with no-op defaults on `AutoProductProfile`.
2. Persist preflight signals + `extraction_strategy: one_shot` as today. Delete unused `TARGETED` selector path and `enforce_one_shot_only` as a museum guard. Do **not** activate `TARGETED`.

**Exit:** provider-free extraction/strategy/verification/disposition tests green. No live Gemini. Commercial Auto validators stay in the product module.

### SOC-3 — Decomposition without new behavior

**Branch:** `pipeline-migration-file-decomposition`

Only split files that this migration pushed over or through 1k. Do not “fix” tests by copying fixtures.

- `core/canonical_policy.py` → package `canonical_policy/contract.py`, `serialize.py`, `adapters.py`. Keep `_PRODUCT_EXTENSION_KEY`; no product `if`s.
- Evaluation script and tests → `modules/extraction/evaluation/` (`contract`, `live_runner`, `m07_gate`, `report`, `privacy`); script stays a thin CLI.
- History UI mapping out of `PolicyQueryService.list_policy_history` into a helper that maps `PolicyRevisionDetail` → existing `PolicyHistoryEntry`. Zero-revision terms still use `PolicyHistory`.
- Extract review-draft/autosave from `web/static/js/app.js`. Freeze `views/process_policies_review_form.py`: HTMX is the product path; Streamlit calls the same application helpers, no new review logic.

**Exit:** imports/tests updated; no behavior change; closure suite green.

---

## Milestone 16+ — Product Expansion

Pre-M16 Cleanup precedes Product Expansion. M16 starts only after separate authorization and selection of one product.

One product per branch, for example:

```text
pipeline-migration/m16-general-liability
pipeline-migration/m17-motor-truck-cargo
pipeline-migration/m18-bop
pipeline-migration/m19-umbrella
```

Each product milestone should contain only:

1. schema + prompt/profile + ontology constraints;
2. validators + routing + regression fixtures.

Adding a new product should not require widespread core-pipeline changes.

---

## Future Platform Work — Not Part of This Refactor by Default

Defer until there is a real use case:

```text
Account/Customer identity redesign
AccountServiceAssignment migration
Carrier/AMS/CRM integration tables
External identity framework
Large analytics/reporting schema expansion
```

The architecture should leave room for these capabilities without implementing them prematurely.

# 17. Identity Migration

This remains a valid long-term direction, but it is **deferred from the core refactor unless the current database migration directly requires it**.

Long-term authority may converge toward:

```mermaid
flowchart TD
    A[Account] --> APR[AccountPartyRole]
    APR --> P[Party]
    P --> PA[PartyAlias]

    A --> ASA[AccountServiceAssignment]
```

Meaning:

```text
Account = servicing relationship
Party = real identity
AccountPartyRole = relationship between account and identity
PolicyPartyRole = role on a specific policy revision
```

Do not remove `Customer` or launch a broad identity migration during the AI extraction/revision refactor unless a concrete schema dependency forces the work.

# 18. Integration Identity

This is future platform architecture, not a default milestone in the current refactor.

When the first real carrier/AMS/CRM integration is implemented, avoid provider-specific columns such as:

```text
account.bitrix_contact_id
party.ezlynx_id
policy.carrier_customer_id
```

Prefer a source-neutral external identity model tied to an integration connection.

Do not create `integration_connections`, `external_identities`, or `integration_sync_runs` merely to prepare for hypothetical integrations.

# 19. Extraction Persistence

Do not introduce the old evidence-first schema during this refactor:

```text
document_pages
document_regions
extraction_candidates
extraction_candidate_evidence
extraction_resolutions
```

Use the existing provenance spine and extend it:

```mermaid
flowchart TD
    D[Document] --> R[ExtractionRun]
    R --> F[ExtractedField]
    F --> RD[ReviewDecision]

    D --> DL[DocumentLink]
    DL --> PR[PolicyRevision]
```

Extend `ExtractionRun` with architecture identity such as:

```text
requested_product
resolved_product
document_type

strategy
provider
model

prompt_version
schema_version
ontology_version
validator_version
contract_fingerprint

tokens
cost
latency

validation_summary
verification_used
final_disposition
```

---

# 20. Final Database Spine

```mermaid
flowchart TD

    T[Tenant]

    T --> U[AppUser / Membership]
    T --> A[Account]
    T --> P[Party]

    A --> APR[AccountPartyRole]
    APR --> P

    A --> ASA[AccountServiceAssignment]
    ASA --> U

    A --> PM[PolicyMaster]
    PM --> PT[PolicyTerm]
    PT --> PR[PolicyRevision]
    PR --> PRC[PolicyRevisionChange]
    PR --> PPR[PolicyPartyRole]
    PPR --> P

    T --> D[Document]
    D --> ER[ExtractionRun]
    ER --> EF[ExtractedField]
    EF --> RD[ReviewDecision]

    D --> DL[DocumentLink]
    DL --> PR

    T --> IC[IntegrationConnection]
    IC --> EI[ExternalIdentity]
    IC --> ISR[IntegrationSyncRun]

    T --> J[Job]
    T --> AR[Artifact]
    T --> AU[AuditEvent]
```

---

# 21. Operational Projection

```mermaid
flowchart TD
    PR[PolicyRevision Historical Authority] --> HISTORY[Historical Reconstruction]

    CPW[Canonical Policy Writer] --> PR
    CPW --> P[Policy Current Projection]

    P --> V[Vehicle]
    P --> D[Driver]
    P --> C[Coverage]
    P --> I[AdditionalInterest]

    P --> SEARCH[Search / Dashboard]
    P --> COI[COI Generation]
    P --> REPORT[Reporting]
```

---

# 22. Agent Workflow

Use a simple execution model.

```mermaid
flowchart TD
    PLAN[Planner] --> WT[Worker + Tester]
    WT --> REV[Reviewer]
    REV -->|Pass| DONE[Milestone Complete]
    REV -->|One corrective cycle| WT2[Worker + Tester Correction]
    WT2 --> REV2[Reviewer Final]
    REV2 -->|Pass| DONE
    REV2 -->|Blocked| BLOCK[Milestone Blocked]
```

## Planner

Owns:

- scope;
- affected contracts;
- dependencies;
- migration order;
- acceptance gates;
- non-goals;
- rollback plan.

Does not implement.

## Worker + Tester

Owns implementation and directly associated tests.

## Reviewer

Reviews:

- architectural compliance;
- regressions;
- migration safety;
- test sufficiency;
- unplanned scope;
- tenant/security impact.

## Specialist

Use selectively for:

- policy revision migrations;
- PostgreSQL constraints;
- tenant/security authority;
- production data migration;
- major provider decisions.

---

# 23. Milestone Completion Report

Every milestone should report:

1. **What changed**
2. **Why it matters**
3. **Architecture impact**
4. **Verification**
5. **Remaining risks / deferred work**
6. **Next milestone**

---

# 24. Priority Order

If resources become constrained:

```text
1. Minimal evaluation baseline
2. Canonical policy contract
3. Policy revision core
4. Revision provenance + backfill
5. Canonical writer + dual write
6. Commercial Auto product module
7. Thin Gemini provider boundary
8. Deterministic validation
9. PASS / REVIEW / BLOCK disposition
10. Targeted verifier
11. Complex-document strategy
12. Legacy repair cleanup
13. Source-neutral policy draft
14. History cutover
15. Pre-M16 readiness cleanup
SOC. Structural ownership cleanup (SOC-1 / SOC-2 / SOC-3)
16. Additional products
```

Identity migration and integration infrastructure are deferred until a real product requirement needs them.

The database/revision architecture comes before sophisticated extraction routing because the actual product is the insurance policy platform, not the extraction engine.

# 25. Explicit Non-Goals

Do **not** do these during this migration:

- introduce `document_pages`;
- introduce `document_regions`;
- introduce evidence graphs;
- introduce extraction candidate tables;
- add Docling;
- add LiteParse;
- add full OCR infrastructure;
- add several PDF parsing systems;
- replace Gemini as part of the refactor;
- add OpenAI merely to demonstrate provider abstraction;
- train a custom extraction model;
- build a generic planning framework;
- create fake probabilistic confidence scores;
- rewrite the HTMX review interface;
- rewrite the job infrastructure;
- replace the existing application-service layer;
- apply a greenfield 31-table schema wholesale without reconciling it to the current Alembic/ORM state;
- drop legacy history tables before the revision cutover is proven;
- migrate every product at once;
- combine this refactor with unrelated frontend cleanup;
- launch a broad Customer/Account/Party identity migration without a concrete dependency;
- add integration tables before the first real carrier/AMS/CRM integration needs them;
- allow repeated AI verifier loops.

---

# 26. Preserve These Existing Investments

Treat these as architectural assets:

- FastAPI/Jinja/HTMX presentation boundaries;
- `AppRuntime`;
- `core/application/`;
- durable jobs;
- artifact storage;
- extraction job lifecycle;
- extraction review workflow;
- duplicate/no-op handling;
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
- Alembic ownership;
- regression comparison utilities;
- extraction correction analytics.

---

# 27. Refactor These Areas

Major refactor targets:

```text
ExtractionPipeline
document routing
product profiles
schemas.py
prompts.py
extraction_invoke.py
extraction assembly
confidence/review signals
policy persistence
policy history
endorsement persistence
integration identity
```

---

# 28. Eventually Retire

After successful migration evidence:

```text
model-reported confidence as review authority

global product conditionals in prompts.py

global product conditionals in schemas.py

PolicyHistory as canonical history

PolicyTransaction as ordinary state-change history

PolicyEndorsement as a competing policy state aggregate

document-text repair extractors that no longer demonstrate measurable value
```

---

# 29. Migration Dependency Graph

```mermaid
flowchart TD
    M0[M0 Architecture Baseline]
    M1[M1 Minimal Evaluation Baseline]
    M2[M2 Canonical Policy Contract]
    M3[M3 Policy Revision Core]
    M4[M4 Revision Provenance]
    M5[M5 Revision Backfill]
    M6[M6 Canonical Writer + Dual Write]
    M7[M7 Commercial Auto Module]
    M8[M8 AI Provider Boundary]
    M9[M9 Validation Runtime]
    M10[M10 Review Disposition]
    M11[M11 Targeted Verification]
    M12[M12 Extraction Strategy]
    M13[M13 Legacy Repair Cleanup]
    M14[M14 Source-Neutral Draft]
    M15[M15 History Cutover]
    PREM16[Pre-M16 Cleanup]
    SOC1[SOC-1 Write Owner]
    SOC2[SOC-2 Extraction Runtime]
    SOC3[SOC-3 File Decomposition]
    M16[M16+ Product Expansion]

    M0 --> M1
    M1 --> M2
    M2 --> M3
    M3 --> M4
    M4 --> M5
    M5 --> M6
    M6 --> M7
    M7 --> M8
    M8 --> M9
    M9 --> M10
    M10 --> M11
    M11 --> M12
    M12 --> M13
    M13 --> M14
    M14 --> M15
    M15 --> PREM16
    PREM16 --> SOC1
    SOC1 --> SOC2
    SOC2 --> SOC3
    SOC3 --> M16
```

Each node is intentionally small enough for the project workflow:

```text
Planner
→ Worker + Tester
→ Reviewer
→ at most one correction cycle
```

# 30. Final Architecture Decision

The migration is not:

```text
old application
    ↓
new application
```

It is:

```mermaid
flowchart LR
    OLDX[Centralized Gemini Extraction] --> NEWX[Small AI Extraction Runtime]
    NEWX --> PMOD[Product Modules]
    PMOD --> VAL[Deterministic Validation]
    VAL --> VER[Targeted Verification]

    OLDP[Mutable Policy + Diff History] --> NEWP[Immutable Policy Revision Authority]
    NEWP --> PROJ[Current Operational Projection]
```

And all ingestion sources converge here:

```mermaid
flowchart TD
    G[Gemini PDF Extraction]
    CA[Carrier API]
    CRM[CRM / AMS]
    M[Manual Edit]
    I[Import]
    E[Endorsement]
    R[Renewal]

    G --> D[Canonical Policy Draft]
    CA --> D
    CRM --> D
    M --> D
    I --> D
    E --> D
    R --> D

    D --> V[Validation / Review]
    V --> W[Canonical Policy Writer]
    W --> PR[Immutable PolicyRevision]
    W --> CP[Current Projection]
```

The desired result is an insurance policy platform in which extraction is one source of trusted structured policy data, rather than the architecture being organized around PDF extraction itself.

---

# Repository References

- Baseline branch:  
  `https://github.com/lutfikeskin/coi-app-tni/tree/feat/htmx-jinja-migration`

- Intended integration branch:  
  `https://github.com/lutfikeskin/coi-app-tni/tree/pipeline-migration`

## Key repository files reviewed

- `AGENTS.md`
- `docs/ARCHITECTURE.md`
- `docs/DATABASE.md`
- `core/database.py`
- `core/application/policy_persistence.py`
- `core/application/policy_review.py`
- `core/application/document_provenance.py`
- `core/application/extraction_quality.py`
- `web/routes/process_policies.py`
- `modules/extraction/pdf_ops.py`
- `modules/extraction/extraction_assembly.py`
- `modules/extraction/extraction_postprocess.py`
- `modules/extraction/extraction_evidence.py`
- `modules/extraction/gemini_transport.py`
- `core/coverage_ontology.py`
- `core/coverage_normalization.py`
- `core/extraction_contract.py`
- `tests/accuracy_harness.py`
- `tests/accuracy_manifest.json`
- `tests/test_accuracy.py`

---

# Source Notes

This plan is repository-aware and was derived from inspection of the `feat/htmx-jinja-migration` branch and the architectural handoff provided for the refactor. It intentionally preserves current application and workflow boundaries where they already align with the target and concentrates migration risk in extraction contracts, deterministic validation, source-neutral persistence, and immutable policy history.
