> **HISTORICAL / SUPERSEDED (restored onto NEP 2026-08-07 for audit).**
> This monolithic program ExecPlan is **not** living authority on `new-extraction-pipeline`.
> Use per-milestone ExecPlans under `docs/execplans/`, [`AGENTS.md`](../../../AGENTS.md), the architecture/program roadmaps, and [`insurance_document_intelligence_nep_deviation_record.md`](../../architecture/insurance_document_intelligence_nep_deviation_record.md).
> Notable superseded preference: Firecrawl `pdf-inspector` as default native-text processor (deferred to an M08 bake-off; PyMuPDF is the current NEP adapter).

# Build the Evidence-First Insurance Document Intelligence Pipeline

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept current as work proceeds.

Maintain this document in accordance with `.agent/PLANS.md`. A contributor must be able to restart the entire migration using only the current repository and this file.

The integration branch is `new-extraction-pipeline`. Each implementation milestone must use a short-lived child branch and a separate pull request targeting `new-extraction-pipeline`. Do not merge a milestone pull request until the repository’s independent Test Engineer, Reviewer, required specialists, and the project owner’s external PR review have completed.

## Purpose / Big Picture

The existing application can extract and review insurance policies, but the extraction runtime is centered on one Gemini call that performs classification, document interpretation, field extraction, and semantic mapping before deterministic cleanup. The system has useful provenance, review, ontology, and immutable policy-history foundations, but it cannot yet represent the document itself as durable pages and source regions, retain competing extraction candidates, or resolve values using multiple provider-independent extractors.

After this plan is complete, an uploaded PDF will first become a provider-neutral document representation containing pages, positioned regions, quality signals, and source evidence. Multiple extractors will be able to produce candidates for the same insurance field. The system will validate and resolve those candidates, explain conflicts, and show exact supporting regions during review. The existing Gemini pipeline will remain available as a baseline and rollback path until explicitly retired through a controlled promotion decision.

A user will observe the completed behavior by uploading a supported policy document and seeing the same current review workflow, augmented with evidence highlighting and conflict reasons. During the migration, operators will see no canonical-save change because the new runtime initially runs in shadow mode. Engineers will be able to compare the baseline and new runtime using deterministic tests, sanitized fixtures, protected holdouts, stage-level cost and latency, and persisted disagreement records.

The architecture must remain insurance-specific while being extensible across carriers, document types, insurance products, LLM providers, OCR providers, and local PDF processors.

## Progress

- [x] (2026-08-02) Confirmed that `new-extraction-pipeline` is two commits ahead of `feat/htmx-jinja-migration` and currently contains agent/orchestration and branch-governance changes only.
- [x] (2026-08-02) Confirmed that no pull request currently targets or originates from `new-extraction-pipeline`.
- [ ] Milestone 0: finish governance, canonicalize source documents, and accept the architecture decision.
- [ ] Milestone 1: establish evaluation metrics and record the current baseline.
- [ ] Milestone 2: add provider-neutral contracts and wrap the current Gemini pipeline without changing its behavior.
- [ ] Milestone 3: add the document-core database schema.
- [ ] Milestone 4: implement and benchmark the native PDF document processor in shadow mode.
- [ ] Milestone 5: add candidate and evidence persistence.
- [ ] Milestone 6: implement the policy-number walking skeleton.
- [ ] Milestone 7: expand deterministic scalar extraction.
- [ ] Milestone 8: add the extraction planner, candidate resolver, quality gate, and targeted escalation.
- [ ] Milestone 9: integrate source-region evidence and conflict-focused review.
- [ ] Milestone 10: add structured schedule extraction, known-form specialization, and product-extension points.
- [ ] Milestone 11: run controlled promotion by bounded field and document cohorts.
- [ ] Final integration: merge the reviewed program into `feat/htmx-jinja-migration` only after all required promotion gates pass.

## Surprises & Discoveries

- Observation: The current branch does not yet contain the approved architecture roadmap or the 31-table SQL design at stable repository paths even though `AGENTS.md` refers to them.
  Evidence: the comparison from `feat/htmx-jinja-migration` to `new-extraction-pipeline` contains only `AGENTS.md`, `.agent/agents/**`, `.pi/agents/**`, and `.pi/settings.json`.

- Observation: The current extraction creates an `ExtractionRun` before cache lookup and records bounded pipeline steps, usage, retry count, cost, outcome, and eventual document/policy links. This durable run must be retained rather than replaced.
  Evidence: `modules/extraction/pipeline.py` and `core/application/extraction_runs.py`.

- Observation: The existing `ExtractionRun` represents the whole pipeline but stores one routing model and one extraction model. The target runtime needs child component executions for local parsing, OCR, layout, deterministic extraction, model extraction, validation, and resolution.
  Evidence: `core/application/extraction_runs.py` and the current `ExtractionRun` fields used by its DTOs.

- Observation: Current local PDF handling uses `pypdf` for hashing, dimensions, slicing, early-page text, and a basic layout fingerprint. It does not create durable positioned words, regions, table cells, or per-page OCR decisions.
  Evidence: `modules/extraction/pdf_ops.py`.

- Observation: Current evidence is reconstructed after extraction by exact local-text matching for a small scalar-field list plus selected deterministic repair records. It does not provide bounding boxes and does not cover the full policy graph.
  Evidence: `modules/extraction/extraction_evidence.py`.

- Observation: When a user selects a policy type and early text does not identify a document type, routing currently defaults the document type to `declarations_page`. This is unsafe for an unknown scanned document.
  Evidence: `modules/extraction/document_routing.py` in `resolve_routing()`.

- Observation: Routing and extraction model names and thinking budget are hardcoded in `core/extraction_contract.py`.
  Evidence: `ROUTING_MODEL`, `EXTRACTION_MODEL`, and `THINKING_BUDGET`.

- Observation: The current evidence and provenance model already distinguishes original model output from reviewed saved values, and human corrections are the verified learning signal.
  Evidence: `core/application/document_provenance.py`, `tests/test_extraction_runs.py`, and `docs/EXTRACTION.md`.

- Observation: The release corpus is not yet sufficient for promotion decisions.
  Evidence: `tests/accuracy_manifest.json` requires 40 sanitized fixtures and 25 private holdouts but currently lists five sanitized fixtures.

- Observation: PostgreSQL and Alembic foundations have already been implemented and heavily verified in prior repository work. New schema work must extend the current sole Alembic head rather than reproduce the earlier database migration program.
  Evidence: `docs/DATABASE.md`, `docs/ROADMAP.md`, and merged PR #18.

- Observation: `pdf-inspector` 'https://github.com/firecrawl/pdf-inspector' is a promising local processor for PDF classification, positioned native text, reading order, table signals, and per-page OCR routing, but its published general benchmark is not evidence of insurance-document performance. It must be evaluated against PyMuPDF and the current parser before adoption.
  Evidence: Firecrawl `pdf-inspector` documentation and its documented limitations around OCR and complex layouts.

## Decision Log

- Decision: Keep `GeminiExtractionPipeline` as the production baseline and rollback path until a field/document cohort passes an explicit promotion decision.
  Rationale: The current path is operational, tested, inexpensive, and integrated with review and persistence. Removing it before the new system is measured would create unnecessary operational risk.
  Date/Author: 2026-08-02 / Architecture decision.

- Decision: Use one living program ExecPlan with independently reviewable milestone branches and pull requests.
  Rationale: The work is one coordinated architecture migration, but no pull request should contain the whole rewrite. This document preserves full context while every milestone remains bounded and reversible.
  Date/Author: 2026-08-02 / Planning decision.

- Decision: Use `pipeline_component_runs` as the generic child-execution concept while preserving `extraction_runs` as the top-level attempt.
  Rationale: The target pipeline includes local parsers, OCR, templates, deterministic extractors, LLMs, validators, and resolvers. `document_processor_runs` would be too narrow, while replacing `extraction_runs` would discard useful existing provenance.
  Date/Author: 2026-08-02 / Schema decision.

- Decision: Keep `extracted_fields` as the resolved-field record and add separate candidate/evidence tables.
  Rationale: A separate authoritative resolution table would overlap with current persisted extracted fields. Candidate rows should preserve alternatives; selected/resolved metadata should extend `extracted_fields`.
  Date/Author: 2026-08-02 / Schema decision.

- Decision: Evaluate `pdf-inspector` as the preferred native-text processor, retain PyMuPDF for rendering/cropping/highlighting, and route deficient pages to an OCR adapter.
  Rationale: This combination fits the fast-path architecture without making one library responsible for rendering, OCR, and semantic interpretation. Adoption remains contingent on the insurance-specific benchmark in Milestone 4.
  Date/Author: 2026-08-02 / Processor decision.

- Decision: Do not require completion of all 40 sanitized and 25 private fixtures before foundational shadow-mode implementation, but require them before authority promotion.
  Rationale: Contracts, page representation, candidate persistence, and shadow comparison can be developed safely with the current corpus. Promotion cannot be justified without the complete evaluation gates.
  Date/Author: 2026-08-02 / Evaluation decision.

- Decision: Product agnosticism will be provided through generic policy subjects and coverage-to-subject relationships only when a milestone exercises the abstraction.
  Rationale: Vehicles and drivers are valid typed auto extensions. Adding every future product table now would be speculative; omitting the generic extension point permanently would lock the system to auto.
  Date/Author: 2026-08-02 / Product-model decision.

- Decision: Every milestone PR must stop before merge for independent repository review and external project-owner review.
  Rationale: The user explicitly requires PR review here, and the architecture affects policy truth, tenant data, provider calls, and schema history.
  Date/Author: 2026-08-02 / Governance decision.

## Outcomes & Retrospective

No runtime implementation has begun under this plan. The current branch contains the orchestration required to execute the work safely. Update this section after each merged milestone with the behavior delivered, measured results, defects found during review, and any change to the remaining sequence.

At full completion, compare the final state with the original purpose: provider-neutral document representation, source-region evidence, multiple candidates, deterministic and semantic resolution, controlled review, measurable quality, bounded cost, and stable canonical policy persistence.

## Context and Orientation

The repository has two application presentations sharing backend services. Streamlit on `main` remains production. FastAPI/Jinja/HTMX on `feat/htmx-jinja-migration` is the active application migration line. `new-extraction-pipeline` branches from that migration line and must eventually merge back there, not directly to `main`.

The current extraction entry point is `GeminiExtractionPipeline.run()` in `modules/extraction/pipeline.py`. It creates `PdfProcessor` from `modules/extraction/pdf_ops.py`, starts an `ExtractionRun` through `core/application/extraction_runs.py`, checks the local extraction cache, uploads the PDF to Gemini, optionally classifies it, invokes one schema-constrained extraction, parses and post-processes the response, assembles canonical output, creates limited evidence, caches the result, and returns the existing `(data, usage, error)` contract.

`modules/extraction/document_routing.py` owns deterministic early-text hints, optional Gemini classification, and mapping from document type to extraction goal. `core/extraction_contract.py` currently identifies the routing model, extraction model, thinking budget, contract version, and fingerprint. `modules/extraction/gemini_transport.py` owns upload, temporary context cache, retry, budget, provider call, and usage logging.

`modules/extraction/extraction_assembly.py`, `modules/extraction/extraction_postprocess.py`, `core/extraction_canonical.py`, `core/coverage_ontology.py`, `core/coverage_extraction_vocabulary.py`, and `core/policy_limits.py` form the existing canonicalization and insurance-ontology boundary. These modules are retained. The target architecture changes how evidence-backed candidates are produced and resolved before this boundary; it does not discard the ontology.

`core/application/document_provenance.py` currently creates or reuses a `Document`, links an `ExtractionRun`, and persists tracked scalar fields and coverages as `ExtractedField` rows. It stores raw versus normalized values, correction flags, confidence, and a provenance JSON object. `modules/extraction/extraction_evidence.py` currently produces page-number snippets for exact matches. The target architecture replaces snippet-only support as the authoritative evidence mechanism with normalized page-region relationships while preserving reviewer-facing summaries for compatibility.

Current schema truth is in ORM models under `core/database.py` and `core/models/`, with immutable Alembic revisions in `alembic/versions/`. PostgreSQL startup is Alembic-owned. Never edit an existing migration. Every new tenant-owned table must follow the repository’s tenant-consistent foreign-key and indexing conventions.

`tests/accuracy_manifest.json`, `tests/test_accuracy.py`, `tests/accuracy_config.py`, `scripts/run_extraction_evaluation.py`, `tests/test_extraction_evaluation_script.py`, `tests/test_accuracy_harness.py`, and `tests/test_extraction_compare.py` define current evaluation behavior. The live suite requires `GEMINI_API_KEY`; deterministic tests must never depend on live providers.

A “candidate” is one extractor’s proposed value for a canonical field path. An “evidence region” is a page-local source region containing text or table structure that supports or contextualizes a candidate. A “resolution” is the recorded selection, rejection, or deferral of candidates for one field/entity identity. “Shadow mode” means the new runtime runs and records output but cannot affect the review draft or canonical save. A “promotion decision” is an explicit, reviewed change that permits a bounded new-runtime cohort to influence review or become authoritative.

## Plan of Work

### Milestone 0 — Complete governance and canonical source placement

Create branch `extract/00-governance` from the latest `new-extraction-pipeline`.

Add the approved architecture roadmap at `docs/architecture/insurance_document_intelligence_architecture_roadmap.md`. Add the current reviewed database design at `docs/database/coi_platform_core_31_tables.sql` and a short `docs/database/coi_platform_core_31_tables_notes.md` explaining that the file is a design baseline, not the active Alembic schema.

Create `docs/adr/ADR-00XX-insurance-document-intelligence-control-plane.md`, using the next repository ADR number if an ADR convention exists. The ADR must accept the evidence-first control-plane architecture, retain the current Gemini baseline, require provider-neutral adapters, preserve current policy truth and review boundaries, and establish the shadow/promotion rules.

Update `AGENTS.md` to replace unnamed references with exact canonical paths. Update `docs/execplans/README.md` to list this plan. Update `docs/ROADMAP.md` to distinguish the current extraction-hardening plan from this target migration. Do not change application code, requirements, ORM models, or migrations.

Open a draft PR targeting `new-extraction-pipeline`. Required reviewers are the Documentation Steward, Reviewer, Integration and Release Manager, and the project owner’s external review. Do not merge until the owner approves.

Acceptance is a documentation-only diff with valid links, no runtime or schema change, and passing documentation plus deterministic tests.

### Milestone 1 — Establish the evaluation baseline

Create branch `extract/01-evaluation-baseline`.

Extend the existing evaluation harness rather than creating a parallel framework. Define field criticality and metric categories in repository-owned configuration. Add deterministic metric computation for scalar exact match, normalized match, collection precision/recall, entity association, evidence-page support, unsupported values, document routing, latency, cost, and review/correction rate.

Add a result schema that records contract fingerprint, fixture cohort, provider/model versions, sample size, stage metrics, and comparison to an explicitly selected baseline. Do not store source text, customer identifiers, policy numbers, VINs, or expected/extracted values in telemetry reports.

Record a no-provider inventory report using the existing five fixtures. When credentials are available, record a current Gemini baseline without changing goldens. Continue building toward 40 sanitized fixtures and 25 protected holdouts. Private holdouts remain outside the repository and are accessed through `EXTRACTION_PRIVATE_ACCURACY_ROOT`.

This milestone does not change extraction output. Open a draft PR and stop for Test Engineer, Reviewer, Security Reviewer, Performance/Cost Analyst, Documentation Steward, and owner review.

### Milestone 2 — Introduce provider-neutral contracts and baseline adapter

Create branch `extract/02-provider-neutral-contracts`.

Create provider-neutral types under `core/document_intelligence_contracts.py` or an equivalent focused module approved during implementation. The contracts must include:

    SourceDocument
    ProcessingOptions
    DocumentRepresentation
    DocumentPage
    DocumentRegion
    ExtractionContext
    ExtractionPlan
    FieldCandidate
    CandidateValidation
    FieldResolution
    QualityDecision
    ProcessingBudget

Define protocols for:

    DocumentProcessor.process(...)
    DocumentExtractor.supports(...)
    DocumentExtractor.extract(...)
    CandidateValidator.validate(...)
    CandidateResolver.resolve(...)
    QualityGate.decide(...)

Create adapter modules under `modules/document_intelligence/` and wrap the existing `GeminiExtractionPipeline` as the baseline extractor without changing its public return contract or internal extraction semantics. Do not move all existing code in one PR. The adapter may delegate directly to the current pipeline.

Move model names, thinking budget, cache TTL, and new-runtime flags into the repository’s normal settings/configuration boundary while preserving current defaults. Add explicit flags whose meanings are:

    disabled: new runtime does not execute;
    shadow: new runtime executes and persists diagnostics but cannot affect the review draft;
    review_suggestion: selected results may be shown to the reviewer but cannot bypass review;
    authoritative: a separately promoted cohort may populate the draft or save path.

Fix the unsafe routing default: a user-selected policy type must not make an unknown scanned document a declarations page. Preserve quote non-extractability and existing application bound-evidence behavior.

Add stage-level timing around validation, cache, upload, routing, extraction, parsing, post-processing, assembly, evidence, and persistence.

Open a draft PR and stop for Reviewer, Test Engineer, Security Reviewer, Performance/Cost Analyst, Documentation Steward, and owner review.

### Milestone 3 — Add document-core persistence

Create branch `extract/03-document-core-schema`.

Create one new Alembic migration from the current sole head. Add:

    pipeline_component_runs
    document_pages
    document_regions

`extraction_runs` remains the top-level attempt. `pipeline_component_runs` records each parser, OCR, layout, extractor, validator, resolver, or model execution. It must contain tenant ownership, extraction-run link, optional document link/unit link, component type, provider code, implementation name/version, model name when applicable, configuration fingerprint, status, start/completion, latency, usage/cost fields, attempt number, bounded error class, and bounded result summary.

`document_pages` stores tenant/document/page identity, dimensions, rotation, native text, OCR text, searchable text, quality signals, page type and score, optional page-image artifact reference, and bounded metadata.

`document_regions` stores tenant/page/component-run identity, parent region, region type, reading order, text and normalized text, normalized bounding box, table coordinates/spans, processor confidence, and bounded metadata.

Use composite tenant foreign keys or the repository’s established equivalent. Define `ON DELETE`, uniqueness, checks, and indexes explicitly. Do not add candidates in this migration. Do not backfill existing documents beyond safe nullable defaults.

Add ORM models, repositories/application services, DTOs, migration tests, tenant-mismatch tests, duplicate-page tests, and deletion-behavior tests.

Open a draft PR and stop for Database Migration Specialist, Reviewer, Test Engineer, Security Reviewer, Documentation Steward, and owner review.

### Milestone 4 — Implement the native document processor in shadow mode

Create branch `extract/04-document-core-shadow`.

Add a benchmark spike before selecting the default native parser. Compare:

    current pypdf behavior;
    pdf-inspector Python binding;
    PyMuPDF native words/blocks where applicable.

Use sanitized insurance fixtures and synthetic stress documents covering native declarations, memoranda, COIs, mixed native/scanned packets, multi-column endorsements, borderless and bordered schedules, rotated pages, broken font encodings, AcroForm fields, and large packets.

Measure:

    PDF classification;
    per-page OCR-routing recall;
    text completeness;
    reading order;
    table-row preservation;
    coordinate correctness;
    latency;
    memory;
    packaging/deployment behavior.

Promote `pdf-inspector` as the primary native-text processor only if the insurance benchmark passes. Retain PyMuPDF for page rendering, thumbnails, crop/highlight generation, and fallback. Keep `pypdf` temporarily for stable slicing/writing behavior until replacement tests pass.

Implement `PdfInspectorDocumentProcessor` behind `DocumentProcessor`. Map provider types into internal `DocumentPage` and `DocumentRegion`; never persist pdf-inspector result classes directly. Persist component runs, pages, and regions only when the document-core feature flag is enabled. Run in shadow mode.

Detect pages requiring OCR and record them. Do not implement full OCR in this PR. A parser failure must record a failed component run and leave the existing Gemini path usable.

Open a draft PR and stop for Reviewer, Test Engineer, Security Reviewer, Performance/Cost Analyst, Documentation Steward, and owner review.

### Milestone 5 — Add candidate and evidence persistence

Create branch `extract/05-candidate-evidence-schema`.

Add a new migration containing:

    extraction_candidates
    extraction_candidate_evidence

Extend `extracted_fields` with nullable:

    entity_type
    entity_key
    selected_candidate_id
    resolution_method
    resolver_name
    resolver_version
    system_confidence
    review_required
    reason_codes_json

Replace the current uniqueness assumption with an entity-aware resolved identity that permits repeated collection fields while preventing duplicates for the same run/path/entity.

Candidate rows must include extraction run, component run, canonical path, entity identity, raw label, raw/normalized JSON values, extraction method, base score, score components, status, rejection reasons, and creation time.

Evidence rows relate candidates to document regions and include evidence role, relevance score, and order. The candidate/evidence relationship is authoritative; existing page/snippet provenance remains a compatibility summary.

Add repositories and DTOs. Do not populate canonical review data from candidates yet.

Open a draft PR and stop for Database Migration Specialist, Reviewer, Test Engineer, Security Reviewer, Documentation Steward, and owner review.

### Milestone 6 — Implement the policy-number walking skeleton

Create branch `extract/06-policy-number-walking-skeleton`.

Implement a deterministic `PolicyNumberExtractor` that reads provider-neutral regions and produces zero or more `FieldCandidate` objects for `policy.policy_number`.

Candidate generation should combine:

    explicit key/value anchors;
    nearby positioned text;
    conservative policy-number patterns;
    repeated cross-page agreement;
    page-type context;
    exclusion of quote/example/form-number contexts.

Implement a candidate validator that rejects empty, malformed, unsupported, and contextually invalid candidates. Implement a simple deterministic resolver that selects a candidate only when evidence and agreement are unambiguous. Otherwise return an unresolved/conflict resolution requiring review.

Persist candidates, evidence, and the shadow resolution. Compare the result with the existing Gemini policy number and the reviewer-corrected value when available. Record only bounded disagreement categories in telemetry.

Do not change the review draft, canonical save, or current `ExtractedField` rows. Demonstrate that a sanitized fixture produces a region-backed candidate and that conflicting fixtures remain unresolved.

Open a draft PR and stop for Reviewer, Test Engineer, Performance/Cost Analyst, Documentation Steward, and owner review.

### Milestone 7 — Expand deterministic scalar extraction

Create branch `extract/07-scalar-extractors`.

Add one independently tested extractor at a time for:

    effective date;
    expiration date;
    named insured;
    business name;
    carrier;
    underwriting company;
    NAIC;
    form numbers;
    VIN candidates.

Reuse shared anchor, normalization, date, identifier, and region utilities without creating a monolithic extractor. Preserve field-specific validation and evidence.

Add a page-level OCR adapter interface and one approved implementation only when a fixture proves native text is insufficient. OCR must run only for deficient pages selected by the processing plan. Persist OCR component runs and regions with processor/version/config identity.

Run every field in shadow mode. Report per-field agreement, unsupported candidate rate, evidence support, latency, and cost against the baseline.

Open a draft PR and stop for Reviewer, Test Engineer, Security Reviewer, Performance/Cost Analyst, Documentation Steward, and owner review.

### Milestone 8 — Add planner, resolver, quality gate, and escalation

Create branch `extract/08-planner-resolver`.

Implement an extraction planner application service. It receives document quality, page types, document/policy classification, form familiarity, requested fields, historical verified performance, and a `ProcessingBudget`. It returns an `ExtractionPlan` selecting only applicable processors, pages, and extractors.

Implement candidate-level validation before resolution. Implement field-specific resolution using evidence strength, extractor agreement, ontology validity, cross-field consistency, form familiarity, document quality, novelty, and historical verified accuracy.

System confidence must be calculated from explainable score components. It must not be copied from LLM self-confidence.

Implement quality outcomes:

    shadow_accept;
    review_required;
    full_review_required;
    escalation_required;
    unresolved.

Implement targeted escalation for critical unresolved fields or selected pages/regions. The existing Gemini extractor may serve as the initial semantic resolver, but it must receive bounded evidence and candidates when operating in resolver mode. Do not re-run the whole document unless the plan explicitly proves that targeted context is insufficient.

Add cost and latency budgets and reason codes. Keep the new runtime in shadow or review-suggestion mode.

Open a draft PR and stop for Reviewer, Test Engineer, Security Reviewer, Performance/Cost Analyst, Documentation Steward, and owner review.

### Milestone 9 — Integrate evidence and conflicts into review

Create branch `extract/09-review-evidence`.

Extend the existing Process Policies application services and DTOs, not route-owned business logic, to return:

    selected resolution;
    competing candidates;
    source page and normalized bounding boxes;
    evidence text summary;
    resolution method;
    reason codes;
    review requirement;
    system confidence components.

Use the existing same-origin document stream. Render page highlights using PyMuPDF-generated coordinates/crops or the existing PDF viewer’s supported overlay boundary. Do not expose storage paths or provider payloads.

Add conflict-focused reviewer controls: select a competing candidate, enter a manual override, restore the original candidate, and record a reason code. Preserve existing draft version concurrency, idempotency, save confirmation, and canonical policy persistence.

The new runtime remains unable to bypass human review unless a later promotion decision explicitly permits a field cohort.

Verify both Jinja/HTMX and any current API/React Process Policies surface that exists on the branch at implementation time. Preserve rollback to the established review path.

Open a draft PR and stop for Reviewer, Test Engineer, Security Reviewer, Documentation Steward, Integration and Release Manager, and owner review.

### Milestone 10 — Add schedules, known forms, and product extension points

Create branch `extract/10-table-form-extractors`.

Add page classification, form-family recognition, and versioned known-form strategies based on measured fixture volume. Implement structured extraction for:

    coverage schedules;
    vehicle schedules;
    driver schedules;
    location schedules when a real product fixture exists;
    endorsement/form identity;
    multi-page continuation tables.

Known-form strategies must remain plugins or registry entries. Do not add carrier-specific columns or branch throughout core orchestration. Every strategy must retain a general fallback and novelty detection.

Introduce generic `policy_subjects`, `policy_subject_relations`, and `coverage_subjects` only when the first non-auto or generalized-scope fixture exercises them. Vehicles and drivers remain typed extensions and compatibility projections.

Train or add a specialized model only if verified labeled volume demonstrates that it beats deterministic/template and general semantic paths on a protected holdout. Model training is not a default requirement.

Open one or more bounded PRs if this milestone becomes too large. Each PR must target `new-extraction-pipeline` and stop for the full applicable review wave.

### Milestone 11 — Controlled promotion

Create branch `extract/11-controlled-promotion`.

Do not promote the entire runtime. Define the first bounded cohort, such as policy number on text-native known declarations, with:

    required fixture and protected-holdout segment;
    exact accuracy threshold;
    evidence support threshold;
    unsupported-value threshold;
    auto-accept defect threshold;
    latency and cost SLO;
    reviewer sampling rate;
    rollback flag;
    monitoring window.

Complete the 40 sanitized fixtures, 25 private holdouts, and two live baselines before authority promotion. Run the candidate cohort in shadow, then review-suggestion, then authoritative mode only after each gate passes.

Persist the promotion decision, contract versions, cohort definition, approver, date, evidence report, and rollback procedure. Promotion should be reversible without schema rollback.

Open a draft PR and stop for all specialists, Integration and Release Manager, project-owner review, and explicit approval. Do not merge or enable authoritative mode automatically.

## Concrete Steps

Run all commands from the repository root.

Before each milestone:

    git switch new-extraction-pipeline
    git pull --ff-only
    git status --short
    git switch -c <milestone-branch>

Confirm that the branch is clean and based on the latest integration branch. Never create milestone work directly on `new-extraction-pipeline`.

At the start of each milestone, update this plan’s `Progress`, `Surprises & Discoveries`, and `Decision Log`. Read `AGENTS.md`, `.agent/PLANS.md`, the applicable sub-agent role files, this ExecPlan, and the task-relevant documentation.

Use the configured orchestration:

    parallel scoped Scouts
        → one synthesis Planner and approved task packet
        → Luna 5.6 XHigh Worker
        → independent Test Engineer
        → Sol Reviewer
        → required database/security/performance/documentation specialists
        → Integration and Release Manager

Use separate Git worktrees for parallel agents. Read-only agents may use detached worktrees at the same commit. A Worker uses the milestone branch worktree. Reviewers inspect the stable PR head SHA.

For every code milestone, run focused tests while iterating and then run:

    pytest tests/ -v --ignore=tests/test_accuracy.py

When browser dependencies are unavailable, run:

    pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e

and report that browser E2E was not run.

For extraction routing, invocation, or PDF work, begin with:

    pytest tests/test_document_routing.py tests/test_extraction_invoke.py tests/test_pdf_ops.py tests/test_pipeline_parse_error.py -v

For run, provenance, candidate, correction, or no-op work, include:

    pytest tests/test_extraction_runs.py tests/test_extraction_corrections.py tests/test_extracted_field_persistence.py -v

For the evaluation harness, include:

    pytest tests/test_extraction_evaluation_script.py tests/test_accuracy_harness.py tests/test_extraction_compare.py -v
    python scripts/run_extraction_evaluation.py

For schema milestones, use an isolated PostgreSQL database and run the repository’s migration checks. At minimum:

    python -m alembic heads
    python -m alembic upgrade head
    pytest tests/test_legacy_postgres_migration.py tests/test_stamp_alembic_head.py tests/test_postgres_integration.py -v

Also test a fresh empty PostgreSQL bootstrap and upgrade from the preceding head. Never claim PostgreSQL verification ran without the required database.

For live accuracy, only when approved fixtures and credentials are available:

    ACCURACY_ALLOW_LIVE=1 pytest tests/test_accuracy.py -v

Use `ACCURACY_FORCE_REFRESH=1` only during an explicitly approved re-baseline. Record fixture count, contract fingerprint, provider/model versions, pass/fail/skip totals, latency, and cost.

For each milestone PR:

    git diff --check
    git status --short
    git diff --stat new-extraction-pipeline...HEAD

Stage only confirmed milestone files. Commit in coherent units. Push and create a draft PR only when explicitly authorized by the project owner.

The PR body must include:

    objective;
    branch and base;
    architecture effect;
    authority state before and after;
    files and migrations;
    feature flags;
    tests and exact outcomes;
    live/provider checks or skips;
    accuracy, latency, and cost impact;
    security/tenant considerations;
    rollback;
    unresolved risks.

Do not merge. Provide the PR for independent review. Resolve only validated findings, rerun affected checks, and wait for explicit approval.

## Validation and Acceptance

The migration is acceptable only when all of the following observable behaviors hold.

With all new-runtime flags disabled, the current upload, extraction, review, no-op duplicate handling, and canonical save behavior remain unchanged. Existing deterministic tests pass.

In shadow mode, a text-native sanitized PDF produces a top-level extraction run plus versioned component runs, pages, and positioned regions. A failure in the new processor does not prevent the current Gemini result from reaching the current review flow.

For the policy-number walking skeleton, a known declaration produces at least one evidence-backed candidate with exact page and bounding region. A deliberately ambiguous fixture produces an unresolved conflict rather than an invented selection. Neither case changes the current draft in shadow mode.

Candidate and evidence rows are tenant-consistent, idempotent for retries, and reproducible from processor/extractor versions and configuration fingerprints. A candidate cannot reference another tenant’s region. A selected resolved field cannot reference another run or tenant.

OCR is invoked only for pages selected as deficient. Native pages do not pay OCR cost by default. Provider failures are bounded, recorded, and recoverable.

Reviewers can navigate from a critical field to source evidence, compare alternatives, select or override a candidate, and save through the existing unit-of-work and concurrency rules. Audit and telemetry do not contain source document text, policy numbers, VINs, names, addresses, or raw provider responses.

The planner does not run every extractor on every document. Stage telemetry demonstrates the selected route, latency, retries, tokens, cost, and escalation reason.

Known-form extraction has a tested general fallback. A new carrier or layout does not require database columns or changes to the orchestration engine.

No new field becomes authoritative until its cohort meets the complete evaluation and promotion gates. Disabling the authority flag immediately restores the prior baseline behavior without rolling back schema.

## Idempotence and Recovery

All new schema changes are additive until a later explicitly approved cleanup. Existing migrations are immutable.

Re-running a component for the same extraction attempt must either reuse an idempotency identity or create a separately versioned attempt without overwriting prior evidence. Reprocessing a document creates a new extraction run; it does not rewrite historical runs.

Pages, regions, candidates, and derived artifacts may be rebuilt from the immutable source document when retention permits. Canonical policy revisions and review decisions must never depend on disposable provider caches.

If a milestone fails, disable its feature flag and continue using the existing Gemini path. Database rollback should normally mean leaving additive nullable tables unused rather than destructively downgrading production data. Migration downgrades are for verified development recovery unless the deployment runbook explicitly authorizes them.

If a provider or local parser cannot process a PDF, record the component failure and route according to the approved fallback. Do not silently produce an empty successful representation.

If a PR review finds a blocker, leave the PR open as draft, update this plan, fix only accepted findings, and repeat verification. Do not merge around an unresolved blocker or high-severity finding.

## Artifacts and Notes

Repository snapshot reviewed for this plan:

    Integration branch: new-extraction-pipeline
    Base branch: feat/htmx-jinja-migration
    Branch comparison: ahead by 2 commits, behind by 0
    Current branch changes: AGENTS.md, .agent/agents/**, .pi/agents/**, .pi/settings.json
    Current PRs targeting/originating from integration branch: none

Current extraction flow:

    PdfProcessor
        → ExtractionRun start
        → local cache
        → Gemini upload/cache
        → deterministic/LLM routing
        → one schema-constrained extraction
        → parse/post-process
        → canonical assembly
        → exact-text evidence
        → cache/save/review

Target flow:

    immutable source
        → preflight
        → provider-neutral pages and regions
        → selective OCR/layout enrichment
        → extraction plan
        → multiple candidate producers
        → validation
        → resolution
        → quality gate
        → existing ontology/canonicalization
        → review
        → immutable policy revision

The existing extraction hardening ExecPlan remains evidence of the current baseline and its unfinished evaluation corpus. This plan supersedes it only for the target architecture migration; it does not rewrite its completed history.

## Interfaces and Dependencies

At the end of Milestone 2, stable provider-neutral contracts must exist. Exact module placement may be adjusted during implementation to match repository conventions, but provider libraries must not appear in the contract module.

The required conceptual signatures are:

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

        def supports(self, context: ExtractionContext) -> SupportLevel:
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

`DocumentRepresentation` must use internal page and region types. It may expose derived Markdown for semantic extraction, but Markdown is not the canonical evidence model.

The preferred local dependencies, subject to Milestone 4 evaluation, are:

    pdf-inspector:
        fast PDF classification, positioned native text, reading order,
        table/column signals, encoding problems, pages requiring OCR;

    PyMuPDF:
        rendering, thumbnails, crops, overlays, and fallback geometry;

    pypdf:
        temporary compatibility for slicing/writing until replacement tests pass;

    OCR adapter:
        only selected deficient pages;

    Gemini baseline adapter:
        current extraction and semantic fallback;

    PostgreSQL/Alembic:
        durable runs, pages, regions, candidates, evidence, and resolved fields.

Provider pricing, model names, processor versions, prompt versions, ontology versions, and routing policies must be configuration or versioned run metadata. They must not become fixed insurance-domain schema.

Revision note, 2026-08-02: Initial plan created after reviewing the current `new-extraction-pipeline` branch, repository documentation, extraction runtime, persistence/provenance code, evaluation manifest, agent orchestration, and pull-request history. The plan selects `pipeline_component_runs`, keeps `extracted_fields` as the resolved-field record, introduces an insurance-specific `pdf-inspector` evaluation before adoption, and requires one reviewed PR per milestone.
