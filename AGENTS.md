# Insurance Document Intelligence — Agent Guide

This file defines the operating rules for Codex and other coding agents working on the insurance document intelligence migration.

## Branch context

* **Production branch:** `main`
* **Active application migration branch:** `feat/htmx-jinja-migration`
* **Document intelligence integration branch:** `new-extraction-pipeline`
* **Milestone branches:** create one short-lived child branch from `new-extraction-pipeline` for each approved incremental milestone.

If the actual pushed integration-branch slug differs, replace `new-extraction-pipeline` in this file before beginning implementation.

The `new-extraction-pipeline` branch is an integration line for the new extraction architecture. It is not a production branch and must not be deployed as production merely because individual tests pass.

All milestone branches merge back into `new-extraction-pipeline`. The integration branch merges into `feat/htmx-jinja-migration` only after the documented architecture, accuracy, migration, security, operator, and rollback gates pass. Do not merge this work directly into `main`.

---

## Mission

Evolve the current one-shot Gemini extraction implementation into an insurance-specific document intelligence control plane that is:

* carrier-extensible;
* document-type-extensible;
* insurance-product-extensible;
* LLM-provider-independent;
* OCR/layout-provider-independent;
* evidence-backed;
* measurable;
* auditable;
* cost-controlled;
* incrementally deployable;
* reversible until promotion gates pass.

The platform remains deliberately insurance-specific. “Agnostic” means providers, carriers, document types, and product modules are replaceable or extensible. It does **not** mean removing the insurance ontology or reducing the system to generic JSON extraction.

The target architecture is:

```text
Immutable source document
    ↓
Preflight and document-quality assessment
    ↓
Provider-neutral pages, regions, tables, and geometry
    ↓
Document/page/product/form routing
    ↓
Extraction plan
    ↓
Multiple candidate producers
    ├── deterministic extractors
    ├── known-form/template extractors
    ├── table/key-value extractors
    ├── specialized models
    └── multimodal LLM extractors
    ↓
Candidate validation and evidence
    ↓
Candidate resolution
    ↓
Quality gate
    ├── auto-accept when explicitly authorized
    ├── focused human review
    └── targeted escalation
    ↓
Insurance ontology and canonicalization
    ↓
Immutable policy revision and system of record
    ↓
Offline evaluation and controlled learning
```

---

## Current production baseline

The existing `GeminiExtractionPipeline` remains the current extraction baseline and rollback path during the migration.

Until an explicit promotion decision is documented and approved:

* do not remove the current Gemini pipeline;
* do not silently bypass it;
* do not change existing canonical save behavior;
* do not make the new runtime authoritative;
* do not auto-accept new-runtime output into a policy revision;
* do not delete or rewrite existing extraction runs, extracted fields, evidence, or policy history;
* run new capabilities in shadow mode unless the task explicitly authorizes a later stage;
* preserve the current UI workflow and saved policy semantics;
* compare the new runtime with the baseline and record disagreements.

The existing baseline is protected as an operational fallback. It is **not** a permanent architectural constraint.

---

## Authoritative documents

Read only the task-relevant documents, but always read the applicable branch instructions before modifying code.

| Work area                                  | Required context                                            |
| ------------------------------------------ | ----------------------------------------------------------- |
| Repository and branch rules                | `AGENTS.md`                                                 |
| Target extraction architecture             | insurance document intelligence architecture roadmap        |
| Architecture boundaries                    | `docs/ARCHITECTURE.md`                                      |
| Existing extraction contracts and behavior | `docs/EXTRACTION.md`                                        |
| Database and migration invariants          | `docs/DATABASE.md`                                          |
| Current sequencing and gates               | `docs/ROADMAP.md`                                           |
| Tests and local verification               | `docs/DEVELOPMENT.md`                                       |
| Workers, storage, recovery, and deployment | `docs/OPERATIONS.md`                                        |
| Security, secrets, and authorization       | `docs/SECURITY.md`                                          |
| Significant work                           | `.agent/PLANS.md` and the active extraction ExecPlan        |
| Existing schema proposal                   | `coi_platform_core_31_tables.sql` or its accepted successor |

Documentation records intent. Current runtime behavior must be verified against code, migrations, configuration, and tests before implementation.

When documentation and code disagree:

1. stop expanding scope;
2. record the discrepancy in the active ExecPlan;
3. identify whether the issue is stale documentation, incomplete implementation, or an unresolved architectural decision;
4. make the smallest approved change that restores consistency.

Do not silently choose whichever source is easiest to implement.

---

## Branch and pull-request workflow

### Integration branch

`new-extraction-pipeline` is the long-running integration branch for this architecture migration.

Direct commits to this branch should be limited to:

* conflict resolution;
* documentation-only corrections;
* explicitly approved integration fixes;
* changes that cannot reasonably be reviewed as a milestone PR.

Normal implementation work must occur on a milestone branch.

### Milestone branches

Create each milestone branch from the latest `new-extraction-pipeline`.

Recommended naming:

```text
extract/00-governance
extract/01-evaluation-baseline
extract/02-provider-neutral-contracts
extract/03-document-core-schema
extract/04-document-core-shadow
extract/05-candidate-evidence-schema
extract/06-policy-number-walking-skeleton
extract/07-scalar-extractors
extract/08-planner-resolver
extract/09-review-evidence
extract/10-table-form-extractors
extract/11-controlled-promotion
```

A milestone branch must:

* address one bounded architectural outcome;
* include its tests and documentation;
* remain reviewable as one pull request;
* merge back into `new-extraction-pipeline`;
* be deleted after merge unless an active incident requires retention.

Do not stack unrelated milestones in one branch. If a milestone becomes too large, split it before implementation rather than after review.

### Merge direction

```text
milestone branch
    ↓
new-extraction-pipeline
    ↓ after all promotion gates
feat/htmx-jinja-migration
    ↓ through normal application cutover
main
```

Do not retarget milestone PRs directly to `feat/htmx-jinja-migration` or `main`.

---

## Required migration strategy

This is an incremental migration, not a big-bang rewrite.

Use vertical slices:

```text
internal contract
    ↓
minimum additive persistence
    ↓
one bounded implementation
    ↓
shadow execution
    ↓
measurement
    ↓
promotion decision
```

Do not implement all future tables before validating the concepts.

Do not rewrite all extraction logic before introducing durable storage for pages, regions, candidates, and evidence.

Do not create temporary untyped dictionaries or provider-shaped JSON as substitutes for internal contracts merely to postpone schema work.

Every milestone must leave the repository in a coherent, testable state.

---

## Milestone order

The default sequencing is below. Do not skip forward without documenting why the dependency is unnecessary.

### Milestone 0 — Governance and instruction alignment

Deliver:

* accepted architecture decision record;
* this branch-specific `AGENTS.md`;
* active ExecPlan for the first bounded phases;
* explicit feature-flag strategy;
* rollback rules;
* terminology decisions;
* documentation consistency.

No runtime behavior change is required.

### Milestone 1 — Evaluation and baseline

Deliver:

* field criticality definitions;
* approved sanitized evaluation fixtures;
* protected holdout mechanism;
* field-level exact-match, precision, and recall metrics where applicable;
* collection identity and count metrics;
* evidence-location metrics;
* per-stage latency and cost metrics;
* recorded baseline for the current pipeline.

Release-readiness targets remain:

* at least 40 approved sanitized release fixtures;
* at least 25 protected holdout documents;
* at least two recorded live baselines before production promotion.

Implementation may begin before the complete corpus exists, but no replacement path may become authoritative before evaluation gates are satisfied.

### Milestone 2 — Provider-neutral contracts and immediate corrections

Deliver provider-neutral interfaces for:

* document processing;
* candidate extraction;
* candidate validation;
* candidate resolution;
* quality gating;
* cost/latency budgets.

Wrap the current one-shot Gemini implementation as the baseline adapter. Do not rewrite its semantics in this milestone.

Also address approved immediate issues such as:

* model configuration outside hardcoded module constants;
* routing of unknown and scanned documents;
* explicit cache policy;
* stage telemetry;
* feature flags.

### Milestone 3 — Document-core schema

Add only the minimum additive schema required for canonical document representation:

* `document_processor_runs` or the accepted generic component-run equivalent;
* `document_pages`;
* `document_regions`.

Do not add candidates, search chunks, embeddings, or training tables in this milestone unless an accepted migration plan explicitly requires them.

### Milestone 4 — Document representation in shadow mode

Implement a provider-neutral native PDF processor, initially using PyMuPDF or another approved adapter.

Persist or expose:

* page number and dimensions;
* native text;
* words/blocks/regions;
* normalized bounding boxes;
* reading order;
* text-quality indicators;
* processor name, version, and configuration fingerprint.

Detect text-poor pages. Do not automatically add full-document OCR unless explicitly in scope.

The current Gemini pipeline remains authoritative.

### Milestone 5 — Candidate and evidence schema

Add:

* `extraction_candidates`;
* `extraction_candidate_evidence`;
* accepted extensions to `extracted_fields` for resolution metadata.

Do not duplicate final-value ownership. `extracted_fields` should evolve into the resolved-field record rather than competing with a second authoritative resolution table unless an accepted ADR says otherwise.

### Milestone 6 — First walking skeleton

Implement one field end to end, normally `policy.policy_number`:

```text
document regions
    ↓
deterministic extractor
    ↓
zero or more candidates
    ↓
candidate validation
    ↓
evidence links
    ↓
simple resolver
    ↓
shadow comparison with baseline
```

Requirements:

* preserve competing candidates;
* attach exact source evidence;
* make no canonical save changes;
* record disagreement telemetry;
* handle duplicates and retries idempotently;
* support feature-flag disabled behavior;
* provide a rollback path.

This milestone proves the architecture. Do not add unrelated fields until it passes review.

### Milestone 7 — Scalar extractors

Add fields individually, with focused fixtures:

* effective date;
* expiration date;
* named insured;
* business name;
* carrier;
* underwriting company;
* NAIC;
* form numbers;
* VIN candidates;
* other approved low-ambiguity fields.

Do not broaden one scalar-field task into coverage, table, or product-model redesign.

### Milestone 8 — Planner, resolver, and quality gate

Add:

* fast versus enriched extraction plans;
* component selection;
* candidate validation;
* agreement and conflict logic;
* system confidence;
* reason codes;
* review requirements;
* cost and latency budgets;
* targeted model escalation.

The planner must select only applicable components. It must not run all extractors sequentially on every document.

### Milestone 9 — Review and evidence integration

Add:

* page and bounding-box navigation;
* candidate comparison;
* focused conflict review;
* resolver reason display;
* restoration to original candidate values;
* reviewer decision reason codes.

Presentation layers render application-service results. They do not own extraction logic, resolver rules, authorization, or transactions.

### Milestone 10 — Structured schedules and known forms

Add only after the candidate architecture is stable:

* page classifiers;
* form-family recognition;
* coverage-table extractors;
* vehicle schedules;
* driver schedules;
* known-form templates;
* renewal and endorsement comparisons;
* specialized trained models where measured data justifies them.

Carrier-specific behavior must be implemented as versioned data, plugins, profiles, or extractor modules—not as uncontrolled branching throughout core orchestration.

### Milestone 11 — Controlled promotion

Promotion requires:

* evaluation gates;
* security review;
* migration verification;
* operator review evidence;
* cost and latency SLO evidence;
* documented rollback;
* staged feature-flag rollout;
* explicit decision on which fields or document classes become authoritative.

Do not promote the entire runtime at once. Promotion may occur by field, document type, product profile, carrier/form family, tenant cohort, or workflow.

---

## Architecture contracts

Internal contracts must be provider-neutral and versioned.

Illustrative interfaces:

```python
class DocumentProcessor(Protocol):
    name: str
    version: str

    def process(
        self,
        document: SourceDocument,
        options: ProcessingOptions,
    ) -> DocumentRepresentation:
        ...


class DocumentExtractor(Protocol):
    name: str
    version: str

    def supports(
        self,
        context: ExtractionContext,
    ) -> SupportLevel:
        ...

    def extract(
        self,
        document: DocumentRepresentation,
        plan: ExtractionPlan,
    ) -> list[FieldCandidate]:
        ...


class CandidateValidator(Protocol):
    name: str
    version: str

    def validate(
        self,
        candidate: FieldCandidate,
        context: ValidationContext,
    ) -> CandidateValidation:
        ...


class CandidateResolver(Protocol):
    name: str
    version: str

    def resolve(
        self,
        field_path: str,
        candidates: list[FieldCandidate],
        context: ResolutionContext,
    ) -> FieldResolution:
        ...


class QualityGate(Protocol):
    name: str
    version: str

    def decide(
        self,
        resolution: FieldResolution,
        context: QualityContext,
    ) -> QualityDecision:
        ...
```

These examples establish boundaries, not mandatory naming. Reuse existing project conventions where they already express the same concepts.

Every component execution must be attributable through:

* component type;
* provider, when applicable;
* implementation name;
* implementation version;
* model name, when applicable;
* configuration fingerprint;
* start and completion timestamps;
* status and error classification;
* retries;
* latency;
* token usage, when applicable;
* estimated or actual cost.

Do not identify extraction behavior only by prompt text or model name.

---

## Provider independence

External providers are adapters, not domain authorities.

Allowed adapters may include:

* Gemini;
* OpenAI;
* Docling;
* PyMuPDF;
* Textract;
* Google Document AI;
* Azure Document Intelligence;
* Tesseract;
* specialized internal models.

Provider outputs must be translated into internal:

* pages;
* regions;
* tables;
* candidates;
* evidence links;
* validation results;
* resolutions.

Do not persist a Gemini JSON response, Textract block graph, Docling document, or another provider schema as the canonical domain model.

Raw provider responses may be retained only as controlled artifacts when required for debugging, audit, or replay. Their retention, access, and deletion must follow security and operations policy.

---

## Insurance-domain invariants

The insurance ontology and canonical policy model remain authoritative.

* Extract only what source evidence supports.
* Missing values remain null or absent.
* Never invent limits, dates, identifiers, relationships, or coverage applicability.
* Structured coverage rows and integer-backed amount fields remain authoritative.
* Flat policy limit fields are projections, not competing truth.
* Preserve legally distinct coverage rows.
* Preserve limit structure and scope.
* Policy, vehicle, driver, location, subject, and coverage relationships require explicit evidence or an approved deterministic rule.
* A COI is a projection and is not automatically authoritative policy evidence.
* Quotes remain non-bound evidence unless product policy explicitly changes.
* Application documents require the existing bound-evidence confirmation semantics.
* Reviewer corrections, not model self-confidence, establish verified quality data.
* An unchanged save is not automatically verified ground truth.
* Deterministic repairs must be conservative, attributable, and evidence-backed.
* LLM output must not override stronger explicit evidence without a recorded resolution reason.

---

## Product extensibility

The current policy model is auto-oriented. New architecture must not hardcode all future insurance products into vehicles, drivers, or auto-specific coverage scope.

Long-term product extensibility should use:

* versioned product profiles;
* generic policy subjects;
* subject relationships;
* coverage-to-subject relationships;
* product-specific extension tables or modules only where structured querying and constraints justify them.

Vehicles and drivers may remain typed product extensions. They must not be treated as the only possible insured subjects.

Potential future subject types include:

* vehicle;
* driver;
* location;
* building;
* equipment;
* scheduled property;
* commodity;
* warehouse;
* operation;
* class code;
* project;
* contract;
* vessel;
* aircraft;
* cyber system;
* professional service.

Do not add all future subject types in advance. Add the generic extension point, then introduce product modules based on accepted requirements and evaluation data.

---

## Database evolution

### Existing business core

Retain the accepted policy and operations foundation:

* tenants and memberships;
* accounts and parties;
* policy masters;
* policy terms;
* immutable policy revisions;
* coverages and amounts;
* vehicles and drivers;
* documents;
* extraction runs and extracted fields;
* reviews;
* jobs;
* artifacts;
* integrations;
* audit records.

The previous 31-table design is a foundation, not a permanent table-count constraint.

### Additive migration rules

* Existing Alembic migrations are immutable.
* Every schema change requires a new migration.
* Application runtime must never use ORM `create_all` as migration logic.
* Use PostgreSQL as the target enterprise database.
* Preserve tenant-consistent composite foreign keys where established.
* Add tenant indexes and uniqueness constraints deliberately.
* Define `ON DELETE` behavior explicitly.
* Verify empty bootstrap and upgrade from the previous head.
* Test rollback or downgrade behavior where project policy requires it.
* Do not hold database transactions open during external provider calls.
* Do not store original PDF bytes in ordinary database rows.
* Binary artifacts belong in private object storage with authorized retrieval.
* Do not store search indexes or embeddings as authoritative policy truth.
* Do not create all planned document-intelligence tables in one migration.

### Planned schema slices

Document ingestion and logical-unit concepts may be added when their milestone is approved:

```text
document_ingestions
document_units
pipeline_component_runs
document_pages
document_regions
extraction_candidates
extraction_candidate_evidence
policy_subjects
policy_subject_relations
coverage_subjects
```

Add each table only when an implementation milestone exercises it.

### Resolved field ownership

`extracted_fields` should become or remain the durable resolved-field record.

Expected future attributes may include:

```text
entity_type
entity_key
selected_candidate_id
resolution_method
resolver_name
resolver_version
system_confidence
review_required
reason_codes_json
```

Authoritative evidence must resolve through candidate-to-region relationships. Denormalized page numbers and snippets may remain for review performance, but they must not replace normalized evidence.

### Taxonomy codes

Stable lifecycle states may use database checks.

Evolving insurance and document taxonomy should use versioned codes and registries rather than hardcoded database enums that require migrations for every new carrier, document type, product, coverage, form, or subject type.

Examples:

```text
document_type_code
target_contract_code
product_profile_code
coverage_code
limit_structure_code
party_role_code
subject_type_code
```

---

## Feature flags and authority

New behavior must be independently controllable.

Use project settings conventions. Logical controls should cover at least:

* document-core processing;
* document-core persistence;
* candidate generation;
* candidate persistence;
* shadow comparison;
* OCR fallback;
* targeted escalation;
* review evidence UI;
* new-runtime authority.

The authority flag must default to disabled until promotion.

Feature-flag behavior must be tested in both states.

A disabled flag must preserve the established baseline behavior without requiring the new tables or providers to be available, except where an accepted migration explicitly makes shared schema mandatory.

---

## Cost and latency policy

Accuracy, latency, and cost are coequal architectural concerns.

The planner should choose the cheapest sufficient path for each document.

Default policy:

```text
native parsing first
    ↓
known deterministic/template extraction when applicable
    ↓
low-cost multimodal LLM when useful
    ↓
selective OCR/layout for deficient pages
    ↓
stronger model only for unresolved critical conflicts
```

Do not run OCR, table reconstruction, all templates, all extractors, and multiple LLMs on every document.

Every stage must expose measurable:

* invocation count;
* success/failure status;
* latency;
* retries;
* token usage;
* cost;
* page count;
* selected extraction path;
* escalation reason.

Cost estimates must be based on versioned provider pricing configuration and clearly distinguished from invoiced cost.

---

## Confidence and review

Do not use LLM self-reported confidence as system confidence.

System confidence may combine:

* native/OCR text quality;
* evidence-region quality;
* extractor agreement;
* candidate validation;
* form/layout familiarity;
* ontology consistency;
* cross-field consistency;
* historical correction rates;
* resolver method;
* presence of conflicting candidates.

Every auto-accept or review decision must include machine-readable reason codes.

Until controlled promotion authorizes auto-accept, new-runtime fields remain shadow results or review suggestions.

Human review should be risk-focused:

* conflicting critical fields;
* missing evidence;
* new carrier/form families;
* low-quality OCR;
* unsupported collections;
* high historical correction rates;
* LLM-only critical fields;
* policy revision differences.

---

## Evaluation and learning

The evaluation system is an architectural dependency, not a reporting afterthought.

Required evaluation dimensions include:

* field exact match;
* precision and recall where fields may be absent;
* normalized-value correctness;
* collection count;
* collection identity;
* coverage-code correctness;
* limit-structure correctness;
* evidence page recall;
* evidence bounding-region recall;
* critical-field false positive rate;
* critical-field false negative rate;
* document routing accuracy;
* page classification accuracy;
* latency distribution;
* cost distribution;
* review rate;
* escalation rate;
* correction rate.

Metrics must be segmented by:

* carrier;
* document type;
* policy/product type;
* form or layout family;
* scanned versus text-native;
* page-count band;
* extractor and version;
* resolver and version;
* contract version.

Reviewer corrections enter an offline learning loop:

```text
reviewed correction
    ↓
quality dataset
    ↓
analysis
    ↓
proposed rule/template/model change
    ↓
release and protected holdout evaluation
    ↓
versioned promotion
```

Do not automatically modify prompts, templates, routing rules, or models from unreviewed output.

---

## Application boundaries

Preserve the existing dependency direction:

```text
Browser / worker
    ↓
application services
    ↓
domain and provider-neutral contracts
    ↓
persistence and external adapters
```

* Business logic belongs in `core/application/` and domain services.
* Streamlit, FastAPI routes, Jinja presenters, templates, and browser code must not own extraction rules.
* Presentation layers must not call providers directly.
* Presentation layers must not commit extraction transactions independently.
* Workers execute long-running or retryable document processing.
* Job state is durable and idempotent.
* Provider calls occur outside open database transactions.
* Provider adapters must be injectable and testable.
* Application services return detached DTOs or accepted domain types.

Do not regrow monolithic service modules.

---

## Security and operational requirements

Insurance documents may contain sensitive personal and commercial information.

Required controls:

* private object storage;
* tenant- and purpose-authorized document access;
* malware scan status;
* encryption in transit and at rest;
* secrets through environment or approved secret management;
* no credentials or customer documents in the repository;
* no sensitive source text in general telemetry;
* controlled raw-provider-payload retention;
* retention and deletion propagation to derived pages, images, OCR, and indexes;
* legal-hold compatibility;
* idempotent retry behavior;
* dead-letter/reconciliation handling;
* audit records for processing, escalation, review, promotion, and reprocessing;
* tested backup and recovery;
* safe reprocessing without mutation of prior results.

UUID secrecy is not authorization.

Do not commit local policy PDFs, extraction caches, databases, generated COIs, provider logs, access tokens, API keys, or credentials.

---

## Testing requirements

### Focused verification

Every milestone must add focused tests for:

* normal success;
* empty or missing input;
* invalid input;
* duplicate/idempotent execution;
* retry behavior;
* failure and rollback;
* feature flag disabled;
* provider unavailable;
* tenant isolation where persistence is involved;
* baseline behavior unchanged;
* serialization and contract versioning;
* evidence integrity where applicable.

Use synthetic, sanitized, or approved protected fixtures only.

### Deterministic suite

Before closing a milestone:

```text
pytest tests/ -v --ignore=tests/test_accuracy.py
```

Also run the relevant focused tests and any repository lint/type checks documented in `docs/DEVELOPMENT.md`.

### Extraction accuracy

When extraction behavior changes and approved credentials/fixtures are available:

```text
pytest tests/test_accuracy.py -v
```

Record:

* model/provider versions;
* contract fingerprint;
* fixture count;
* passed/failed/skipped counts;
* cost;
* latency;
* material metric changes.

Use force-refresh only when intentionally re-baselining.

Do not claim live tests passed when they were skipped.

### Migration verification

Schema milestones must verify:

* migration syntax;
* upgrade from the preceding head;
* empty PostgreSQL bootstrap;
* expected indexes and constraints;
* tenant-consistent relationships;
* no undefined references;
* no mutation of old migrations;
* application startup at the new revision;
* rollback or downgrade where required.

### Browser and workflow verification

When review, upload, save, or evidence presentation changes:

* exercise the relevant Streamlit or FastAPI/HTMX workflow;
* preserve current authorization and CSRF behavior;
* test full-page and HTMX paths;
* record any skipped browser verification.

---

## Coding rules

* Prefer typed internal contracts.
* Prefer small pure functions for validation and normalization.
* Preserve provenance at every transformation.
* Make idempotency explicit.
* Use configuration fingerprints.
* Keep provider-specific imports inside adapters.
* Avoid global mutable registries unless existing project conventions safely own them.
* Avoid hidden fallback behavior.
* Return explicit outcomes and reason codes.
* Preserve null semantics.
* Do not swallow provider or parsing failures without telemetry.
* Do not log source documents, extracted PII, or full provider prompts/responses.
* Do not weaken tests to accommodate a change.
* Do not refactor unrelated files.
* Do not add speculative abstractions without a current milestone use.
* Do not introduce custom trained models before sufficient verified data exists.
* Do not build a custom OCR engine or general-purpose foundation model.
* Do not add vector search merely because embeddings are available.
* Do not use carrier-specific database columns.
* Do not hardcode a new carrier throughout orchestration.
* Do not make provider costs or model names domain invariants.

---

## ExecPlans

Use an ExecPlan for:

* every milestone listed above;
* cross-subsystem changes;
* schema migrations;
* extraction authority changes;
* provider integrations;
* resolver or planner changes;
* production promotion.

Maintain:

* `Progress`;
* `Surprises & Discoveries`;
* `Decision Log`;
* `Validation`;
* `Rollback`;
* `Outcomes & Retrospective`.

Update the ExecPlan while working, not only after completion.

A task prompt is not a substitute for an ExecPlan.

---

## Agent execution protocol

Before editing:

1. Confirm the current branch.
2. Confirm it is a milestone branch based on `new-extraction-pipeline`.
3. Read this file and task-relevant documentation.
4. Inspect current runtime code and tests.
5. Restate the bounded objective internally.
6. Identify non-goals and stop conditions.
7. Confirm whether a migration or live provider call is required.

During implementation:

1. Make the smallest coherent change.
2. Add tests with the behavior.
3. Keep the baseline path available.
4. Keep new authority disabled.
5. Record discovered contradictions in the ExecPlan.
6. Avoid scope expansion.
7. Preserve reviewable commits.

Before completion:

1. Run focused tests.
2. Run the deterministic suite.
3. Run migration checks when applicable.
4. Run live accuracy only when authorized and available.
5. Exercise affected workflows.
6. Review the diff for provider leakage, tenant hazards, accidental authority changes, and missing rollback behavior.
7. Update documentation and the ExecPlan.

---

## Stop conditions

Stop and report rather than improvising when:

* the current branch is not a milestone branch or approved integration branch;
* the requested task conflicts with this file or an accepted ADR;
* implementation would require editing an existing Alembic migration;
* a schema concept already exists under a different name and duplication is likely;
* the change would silently alter canonical save behavior;
* the change would make the new runtime authoritative without a promotion decision;
* required tenant relationships cannot be enforced;
* private fixtures or credentials are required but unavailable;
* a test failure indicates an unrelated production regression;
* provider terms, retention, or privacy requirements are unresolved;
* the task cannot be completed without materially broadening its scope;
* rollback cannot be described.

Provide the exact blocker, evidence, and the smallest decision needed to continue.

---

## Completion report

Every completed task must report:

1. Objective achieved
2. Branch and base branch
3. Files changed
4. Architecture contracts added or modified
5. Database and migration impact
6. Feature-flag and authority behavior
7. Tests added
8. Commands run and exact outcomes
9. Live/provider checks run or skipped
10. Accuracy, latency, and cost impact
11. Security and tenant-isolation considerations
12. Remaining risks
13. Rollback procedure
14. Recommended next bounded milestone

Do not describe work as complete when required verification is failing or unavailable without clearly stating the limitation.

---

## Sub-agent orchestration

Role-specific instructions for the extraction architecture migration live under:

```text
.agent/agents/
```

The branch-level `AGENTS.md` remains authoritative. Sub-agent files supplement these rules and may not override repository, architecture, database, security, testing, or branch requirements.

### Required workflow

For every consequential implementation milestone, use the following sequence:

```text
Scout
    ↓
Planner
    ↓
Worker
    ↓
Test Engineer
    ↓
Reviewer
    ↓
Conditional specialists
    ↓
Integration and Release Manager
```

The Orchestrator owns task sequencing, dispatch, state transitions, and gate enforcement.

### Role instructions

* `.agent/agents/ORCHESTRATOR.md`
* `.agent/agents/SCOUT.md`
* `.agent/agents/PLANNER.md`
* `.agent/agents/WORKER.md`
* `.agent/agents/TEST_ENGINEER.md`
* `.agent/agents/DATABASE_MIGRATION_SPECIALIST.md`
* `.agent/agents/REVIEWER.md`
* `.agent/agents/SECURITY_REVIEWER.md`
* `.agent/agents/PERFORMANCE_COST_ANALYST.md`
* `.agent/agents/DOCUMENTATION_STEWARD.md`
* `.agent/agents/INTEGRATION_RELEASE_MANAGER.md`

Shared contracts:

* `.agent/agents/contracts/HANDOFF_CONTRACT.md`
* `.agent/agents/contracts/TASK_PACKET_TEMPLATE.md`
* `.agent/agents/contracts/REVIEW_FINDING_SCHEMA.md`
* `.agent/agents/templates/MILESTONE_PLAYBOOK.md`

### Model allocation

Recommended model profiles:

* **Worker:** GPT-5.6 Luna with XHigh or maximum reasoning.
* **Test Engineer:** GPT-5.6 Luna with XHigh or maximum reasoning.
* **Reviewer:** Sol with high or maximum reasoning.
* **Planner:** Sol with high or maximum reasoning.
* **Scout:** Luna with high reasoning.
* **Orchestrator and Integration Manager:** Sol with high reasoning.

Model allocation is an execution preference, not an application-domain invariant. Model names must not be encoded into domain contracts, canonical schemas, or insurance rules.

### Separation of duties

* The Worker and Reviewer must be separate agent instances.
* A Worker may not approve its own work.
* The Reviewer begins read-only and must not modify code until findings are accepted and issued as a separate implementation task.
* The Test Engineer independently verifies commands and outcomes rather than accepting the Worker’s report.
* Schema-changing work requires Database Migration Specialist review.
* Document, PII, provider, storage, retention, or authorization changes require Security Reviewer review.
* Provider routing, OCR, caching, concurrency, latency, or cost changes require Performance and Cost Analyst review.
* Significant behavior, schema, or milestone changes require Documentation Steward review.

### Task packet requirement

No Worker begins implementation until the Planner produces an approved task packet using:

```text
.agent/agents/contracts/TASK_PACKET_TEMPLATE.md
```

Each task packet must define:

* one measurable objective;
* allowed scope;
* explicit non-goals;
* architectural invariants;
* feature flags and authority impact;
* schema impact;
* tests;
* verification commands;
* acceptance criteria;
* stop conditions;
* rollback.

Broad instructions such as “implement the roadmap,” “rewrite extraction,” or “finish the architecture” are not valid Worker tasks.

### Handoff requirement

All agent handoffs must follow:

```text
.agent/agents/contracts/HANDOFF_CONTRACT.md
```

Handoffs must include evidence such as:

* file paths and symbols;
* migrations;
* tests;
* commands and outcomes;
* feature flags;
* authority state;
* risks;
* blockers;
* rollback;
* next action.

Agents must not pass private reasoning or unsupported conclusions as evidence.

### Milestone state

Use these milestone states:

```text
PROPOSED
SCOUTING
PLANNED
APPROVED_FOR_IMPLEMENTATION
IMPLEMENTING
IMPLEMENTED
VERIFYING
REVIEWING
CHANGES_REQUIRED
BLOCKED
APPROVED
INTEGRATION_READY
MERGED_TO_NEW_EXTRACTION_PIPELINE
SHADOW_EVALUATION
PROMOTION_DECISION
```

Required stages may not be skipped because a change appears simple or mechanical.

### Authority protection

Until an explicit promotion decision passes all required gates:

* the existing Gemini extraction pipeline remains the production baseline and rollback path;
* new extraction behavior remains disabled, shadow-only, or a review suggestion;
* sub-agents must not change canonical policy save behavior;
* sub-agents must not auto-accept new-runtime values;
* previous extraction runs, evidence, and policy revisions remain immutable;
* no agent may independently promote the new runtime.

### Branch requirements

Each implementation milestone must use a short-lived branch created from `new-extraction-pipeline`.

```text
milestone branch
    ↓
new-extraction-pipeline
    ↓ after full promotion gates
feat/htmx-jinja-migration
    ↓ normal production cutover
main
```

Milestone branches must not merge directly into `feat/htmx-jinja-migration` or `main`.

### Specialist activation

The Orchestrator must activate specialists based on the change, not merely when requested by the Worker.

| Change type                                                        | Required specialist             |
| ------------------------------------------------------------------ | ------------------------------- |
| ORM, Alembic, constraints, indexes, persistence                    | Database Migration Specialist   |
| PDFs, OCR, providers, PII, storage, authorization, retention       | Security Reviewer               |
| Models, OCR routing, caching, concurrency, latency, provider costs | Performance and Cost Analyst    |
| Architecture contracts, schema behavior, milestone status          | Documentation Steward           |
| Merge or promotion decision                                        | Integration and Release Manager |

### Completion gate

A milestone cannot be marked complete or integration-ready until:

* focused tests pass;
* the deterministic suite passes;
* migration verification passes when applicable;
* the independent Reviewer has no unresolved blocker or high finding;
* required specialist reviews are complete;
* feature-flag and authority behavior are verified;
* rollback is documented;
* the active ExecPlan and documentation are updated;
* skipped checks and remaining risks are reported accurately.

### Small-task exception

Scout and Planner duties may be combined for a very small documentation-only task.

The following separations remain mandatory:

* Worker and Reviewer;
* schema implementation and independent schema review;
* authority changes and release approval;
* security-sensitive implementation and security review.

---

## Definition of architectural success

The migration is successful when:

* no single LLM provider is the architectural center;
* source documents are represented through provider-neutral pages and regions;
* every critical extracted value can be traced to evidence;
* competing candidates can be retained and resolved;
* known forms can use deterministic or specialized extraction;
* unfamiliar forms retain a multimodal LLM path;
* OCR and stronger models run selectively;
* routing decisions are measurable;
* reviewer corrections improve offline evaluation;
* canonical policy truth remains stable across provider changes;
* new carriers, document types, and insurance products can be added without rewriting orchestration or policy persistence;
* cost, latency, accuracy, and review rate are governed through explicit release gates;
* previous extraction contracts remain reproducible and auditable;
* the current production baseline can be rolled back to until formally retired.
