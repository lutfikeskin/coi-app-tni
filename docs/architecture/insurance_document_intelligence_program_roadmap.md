# Insurance Document Intelligence Program Roadmap

This is the program-level migration map for the insurance document intelligence control plane. It is a governance and dependency document, not a claim that the target runtime or target database has been implemented. Detailed implementation belongs in a just-in-time ExecPlan for one approved milestone.

**M00 approval evidence:** The user/operator performed the interactive approval of the submitted M00 ExecPlan at `docs/execplans/insurance_document_intelligence_m00_governance.md`. The exact result was `{"approved":true,"savedPath":"/Users/lutfikeskin/.plannotator/plans/establish-the-m00-document-int-2026-08-01-approved.md","agentSwitch":"build"}` on `2026-08-01`. Decision owner: requesting repository operator (user-confirmed in this session). The event supplied no separate identity field or approval identifier; filesystem ownership is not used as decision ownership. The event result is the approval evidence; the saved archive at `savedPath` does not itself prove approval. Its observed SHA-256 is `bb15d2cac8d103de5aa613c1d2a6212f68929f4701f4ca9891a45c0af0dc9689`.

**Artifact identity:** The approved repository artifact is the M00 ExecPlan named above. `/tmp/m00-task-packet.md` was a derived advisory packet, was not separately approved, and did not create separate approval authority.

## Purpose and non-goals

The program will move the application from a one-shot, Gemini-centered extraction path toward an insurance-owned control plane for document representation, routing, candidate extraction, evidence, validation, resolution, review, evaluation, and canonical policy persistence. External PDF, OCR, layout, model, and storage systems remain replaceable adapters.

The program does not authorize a big-bang rewrite, automatic policy saves, speculative tables, a general-purpose OCR engine, a universal insurance model, broad auto-accept, or promotion of target behavior without protected evaluation and an explicit release decision. The target architecture roadmap and the 31-table SQL are design inputs; current code, configuration, tests, ORM metadata, and Alembic revisions remain the authority for current behavior.

## Source and status hierarchy

The canonical detailed architecture source is [`insurance_document_intelligence_architecture_roadmap.md`](insurance_document_intelligence_architecture_roadmap.md). The canonical target database-design source is [`../database/coi_platform_core_31_tables.sql`](../database/coi_platform_core_31_tables.sql). The SQL is a target design and must not be executed or described as the current schema. The current implemented schema is established by `core/database.py` and the Alembic history.

The current-state contracts are [`../EXTRACTION.md`](../EXTRACTION.md), [`../ARCHITECTURE.md`](../ARCHITECTURE.md), [`../DATABASE.md`](../DATABASE.md), [`../ROADMAP.md`](../ROADMAP.md), [`../OPERATIONS.md`](../OPERATIONS.md), and [`../SECURITY.md`](../SECURITY.md). The existing extraction hardening plan is historical/current-baseline work and is not the M00–M11 migration plan: [`../execplans/extraction_enterprise_hardening.md`](../execplans/extraction_enterprise_hardening.md).

The root-level duplicate `insurance_document_intelligence_architecture_roadmap.md` is noncanonical and is not linked or staged by this program. Its disposition is deferred rather than silently changed.

## Current production baseline and rollback

`GeminiExtractionPipeline` and its existing review-to-save workflow remain the authoritative production behavior and the rollback path throughout the migration. M00 has authority effect `none`. Until an explicit promotion decision passes the required gates, new behavior is disabled, shadow-only, or a review suggestion; it cannot auto-accept values, overwrite canonical saves, or mutate prior extraction runs, evidence, reviews, or policy history.

Current implementation truth includes the one-shot extraction entry points in `modules/extraction/pipeline.py` and `modules/extraction/extraction_invoke.py`, Gemini transport in `modules/extraction/gemini_transport.py`, current provenance and run services under `core/application/`, current ORM definitions in `core/database.py`, and the existing Alembic revisions. The repository presently has only the existing web job flags; the document-intelligence controls named below are future logical controls, not current settings.

## Branch, pull request, and milestone lifecycle

`new-extraction-pipeline` is the integration line. Each milestone is developed on a short-lived branch based on the latest integration branch and merges back only to that branch. The integration line may merge into `feat/htmx-jinja-migration` only after promotion gates are documented; neither milestone branches nor this program target `main` directly.

The recommended branches are:

- `extract/00-governance`
- `extract/01-evaluation-baseline`
- `extract/02-provider-neutral-contracts`
- `extract/03-document-core-schema`
- `extract/04-document-core-shadow`
- `extract/05-candidate-evidence-schema`
- `extract/06-policy-number-walking-skeleton`
- `extract/07-scalar-extractors`
- `extract/08-planner-resolver`
- `extract/09-review-evidence`
- `extract/10-table-form-extractors`
- `extract/11-controlled-promotion`

Each milestone follows `Scout → Planner → Plannotator approval → APPROVED_FOR_IMPLEMENTATION → Worker → Test Engineer → Reviewer → required specialists → Integration and Release Manager`. The Orchestrator must record `APPROVED_FOR_IMPLEMENTATION` only after approval of the exact submitted artifact. The Worker cannot begin from a draft packet or unaccepted ADR. Record the exact approval event, submitted artifact, saved path, and date, plus any identity or decision-owner field actually supplied; do not infer missing ownership from filesystem metadata and do not invent an approval identifier. The milestone is complete only when its ExecPlan, validation evidence, rollback, and required reviews are updated.

## Dependency graph

The minimum dependency chain is:

    M00 governance and source alignment
      ↓
    M01 evaluation corpus and current baseline
      ↓
    M02 provider-neutral contracts and immediate corrections
      ↓
    M03 document-core additive schema
      ↓
    M04 provider-neutral document representation in shadow mode
      ↓
    M05 candidate and evidence persistence
      ↓
    M06 policy-number walking skeleton
      ↓
    M07 individually measured scalar extractors
      ↓
    M08 planner, resolver, and quality gate
      ↓
    M09 review and evidence integration
      ↓
    M10 schedules and known-form specialization
      ↓
    M11 controlled, segmented promotion

M01 is the measurement dependency for every later authority decision. M02 is the contract dependency for provider replacement. M03 and M04 are the source-evidence dependency for M05–M10. M06 is the architecture proof before broadening fields. M08 and M09 are required before any review-suggestion or auto-accept decision. M10 is volume- and evaluation-driven, not a prerequisite for the first shadow slices.

## Milestone map

### M00 — Governance and instruction alignment

M00 establishes the canonical source paths, accepted control-plane ADR, program map, M00 ExecPlan, branch and review rules, terminology, promotion gates, and agent dispatch conventions. Inputs are the current repository instructions, current runtime/docs, the canonical architecture roadmap, and the canonical target SQL. Outputs are documentation-only governance artifacts and validated links. No database slice or runtime flag is introduced. Authority remains the Gemini baseline with effect `none`. Documentation Steward, Reviewer, and Integration Manager gates apply; no application-code Worker is needed before planning approval.

### M01 — Evaluation and current baseline

M01 makes evaluation measurable before replacement: field criticality, null semantics, approved sanitized fixtures, protected holdout handling, field and collection metrics, evidence-location metrics, and stage-level latency/cost accounting. It consumes the M00 vocabulary and current baseline path and outputs a reproducible baseline report and evaluation protocol. It adds no authority and no target document-intelligence schema. Any evaluation settings or fixtures must follow repository security policy. Security, Performance and Cost, Documentation, Test Engineering, and Integration reviews apply. The release readiness target is at least 40 approved sanitized fixtures, 25 protected holdout documents, and two provider-backed live baselines before promotion.

### M02 — Provider-neutral contracts and immediate corrections

M02 introduces versioned internal boundaries for document processing, candidate extraction, validation, resolution, quality gating, and cost/latency budgets, while wrapping the existing Gemini behavior without changing its semantics. It may correct approved configuration, unknown/scanned routing, cache policy, stage telemetry, and feature-flag plumbing. It outputs injectable contracts and a baseline adapter. No candidate/page/region tables are added. The new path remains disabled or shadow-only. Provider, Performance and Cost, Security, Documentation, Test Engineering, and Reviewer gates apply.

### M03 — Document-core schema

M03 adds only the minimum additive PostgreSQL/Alembic slice needed for processor runs, pages, and regions, using tenant-consistent relationships, deliberate indexes, explicit deletion behavior, and immutable old migrations. It does not add candidates, embeddings, search chunks, or training data. The output is a migration verified from the preceding head and a persistence contract; the runtime remains baseline-only until M04. Database Migration, Security, Documentation, Test Engineering, Reviewer, and Integration gates apply.

### M04 — Document representation in shadow mode

M04 produces provider-neutral page and region representations from native PDFs, initially with an approved adapter such as PyMuPDF. It exposes page dimensions, text, words/blocks/regions, reading order, normalized geometry, and text-quality indicators, and detects text-poor pages without silently enabling full-document OCR. It persists or exposes processor attribution and configuration fingerprints. The Gemini baseline remains authoritative. PDF/provider, Security, Performance and Cost, Database, Documentation, Test Engineering, and Reviewer gates apply.

**Implemented NEP posture:** the merged M04 slice is narrower than the full target Phase‑2 box (page-count shadow observation first; save-time geometry persistence arrived in M06b). Selective OCR and enriched-path processing remain later work. An earlier governance ExecPlan preferred evaluating [Firecrawl pdf-inspector](https://github.com/firecrawl/pdf-inspector) as a native-text processor; that bake-off was **not** run in M04 and is deferred to **M08** (see below), not treated as the current default.

### M05 — Candidate and evidence schema

M05 adds the minimum additive persistence for competing extraction candidates and candidate-to-region evidence links, plus only the accepted resolved-field metadata extensions. It preserves final-value ownership in `extracted_fields` unless a later ADR explicitly changes that decision. It must enforce tenant consistency and evidence integrity. All output remains shadow-only. Database Migration, Security, Documentation, Test Engineering, Reviewer, and Integration gates apply.

### M06 — Policy-number walking skeleton

M06 proves one bounded field end to end: document regions produce deterministic policy-number candidates, candidates are validated, exact evidence is retained, a simple resolver records a shadow resolution, and disagreement with Gemini is measured. It must preserve competing values, be retry-safe and idempotent, support disabled behavior, and leave canonical saves unchanged. Authority remains baseline. Security, Performance and Cost, Database, Documentation, Test Engineering, Reviewer, and Integration gates apply.

### M07 — Deterministic scalar extractors

M07 adds individually measured low-ambiguity fields such as dates, named insured, carrier/underwriter, NAIC, form numbers, and VIN candidates. Each field is a bounded vertical slice with focused fixtures, validation, evidence, disagreement metrics, and a fallback. It does not redesign collections, coverage tables, products, or canonical save behavior. The new fields remain shadow or review suggestions only. Specialist reviews are selected by the actual provider, persistence, security, and cost changes in each packet.

### M08 — Planner, resolver, and quality gate

M08 chooses the cheapest sufficient path from document quality, form/layout signals, field criticality, measured performance, and budgets. It adds candidate agreement/conflict logic, validation, system confidence, reason codes, targeted escalation, and review requirements without relying on model self-confidence. The planner must select applicable components rather than run every extractor. All M08 behavior remains disabled, shadow-only, or a `review_suggestion` until the M11 controlled-promotion decision, or a separately approved M11 promotion packet, authorizes a narrowly defined scope; M08 cannot request or grant new-runtime authority. Performance and Cost, Security, Database, Documentation, Test Engineering, Reviewer, and Integration gates apply.

**Deferred processor evaluation (M08 planning input):** when M08 introduces fast versus enriched routing and document-quality signals, include a **bounded insurance-fixture bake-off** of [Firecrawl pdf-inspector](https://github.com/firecrawl/pdf-inspector) against the current PyMuPDF document-core adapter (and any approved OCR path under `ocr_fallback`). Treat pdf-inspector as a **candidate adapter** for classification / native-text density / reading-order / table signals—not an automatic replacement. Promote it behind `DocumentProcessor` only if holdout metrics justify it; keep PyMuPDF available for rendering, crops, and fallback. Do not persist pdf-inspector provider types as the domain model.

### M09 — Review and evidence integration

M09 supplies focused review of pages, regions, competing candidates, resolver reasons, evidence, and reviewer decisions. Presentation layers render application-service results and do not own extraction or transactions. It must support restoration to original candidate values and immutable auditability. M09 remains disabled, shadow-only, or a `review_suggestion`; it does not authorize a separate pre-M11 promotion and cannot request or grant new-runtime authority. Security, UI/workflow, Documentation, Test Engineering, Reviewer, and Integration gates apply.

### M10 — Structured schedules and known forms

M10 adds measured form-family recognition, coverage/vehicle/driver/location schedule extraction, known-form templates, and renewal/endorsement comparison only where volume and protected evaluation justify specialization. Carrier behavior is versioned data, profiles, plugins, or extractor modules, not uncontrolled branches. A general fallback remains mandatory. Provider, Security, Performance and Cost, Database, Documentation, Test Engineering, Reviewer, and Integration gates apply.

### M11 — Controlled promotion

M11 is the only roadmap milestone that can request new-runtime authority for a narrowly defined slice. It consumes evaluation evidence, security review, migration verification, operator review evidence, cost/latency SLOs, rollback evidence, and staged canary results. A separately approved M11 promotion packet and an explicit recorded decision are required; M08 and M09 cannot request, grant, or imply authority. Promotion may be segmented by field, document type, product, form family, tenant cohort, or workflow; whole-runtime promotion is not assumed. The Integration and Release Manager records the explicit decision and rollback window. The current Gemini path remains available until a later approved retirement decision.

## Future logical controls and authority vocabulary

The following names describe future control dimensions only: `document_core_processing`, `document_core_persistence`, `candidate_generation`, `candidate_persistence`, `shadow_comparison`, `ocr_fallback`, `targeted_escalation`, `review_evidence_ui`, and `new_runtime_authority`. M00 does not implement these settings and M02 or a later packet must map them to project configuration conventions.

`disabled` means the new component is not invoked and baseline behavior is preserved. `shadow` means it may execute and record comparable output but cannot affect canonical saves or policy truth. `review_suggestion` means a human may inspect and explicitly act on the result, but it is not authoritative by itself. `authoritative` means a separately approved promotion scope permits the result to drive the designated workflow. `new_runtime_authority` defaults disabled and is prohibited in M00–M10.

## Cross-program release gates

Every milestone must report architecture scope, exact commands, changed files, skipped checks, authority effect, flags, rollback, and residual risks. Schema milestones additionally require PostgreSQL/Alembic upgrade, constraint, tenant, index, and downgrade evidence. PDF/provider/storage/PII changes require Security review. Provider/routing/OCR/cache/concurrency/cost changes require Performance and Cost review. Architecture, terminology, source-status, or milestone-state changes require Documentation Steward review. Any merge or promotion requires Integration and Release Manager review.

No promotion may proceed without field-level accuracy and collection metrics, evidence support and location metrics, critical false-positive/false-negative analysis, document routing segmentation, review/correction data, latency distributions, cost distributions, and a documented rollback. The initial release corpus gate is 40 sanitized fixtures, 25 protected holdouts, and two live baselines; thresholds must be calibrated by field criticality and may not be presented as current performance before measurement.

## Just-in-time ExecPlan lifecycle

M00 owns this program map and the self-contained [`M00 governance ExecPlan`](../execplans/insurance_document_intelligence_m00_governance.md). Future milestone ExecPlans belong in `docs/execplans/` using the naming pattern `insurance_document_intelligence_mNN_<short-name>.md`. Task packets and handoffs remain under `.agent/agents/contracts/` and must follow their checked-in templates.

Only create the next detailed plan after the preceding milestone has recorded its observed repository evidence, decisions, test outcomes, and blockers. Future milestone paragraphs in this map intentionally describe dependencies and gates rather than frozen file-by-file instructions. The next Planner must revise the next plan from actual code, migrations, configuration, tests, and approved decisions, not from assumptions in this roadmap. A failed gate pauses the program and produces a bounded corrective decision; it does not authorize skipping to a later milestone.

## Open decisions carried forward

M00 records but does not resolve the final generic execution-run concept (`ExtractionRun`, `extraction_attempts`, `pipeline_component_runs`, or an accepted successor), the final durable ownership details for resolved fields beyond the current recommendation, implementation-specific flag names, event/metric schemas, target-schema reconciliation with current ORM/Alembic state, provider/OCR selection, thresholds, and promotion scope. Each must be addressed by the smallest later investigation and recorded in the relevant ExecPlan or ADR before implementation.

## M00 status

M00 governance artifacts were approved by the interactive event recorded above and are restored as staples on `new-extraction-pipeline` (`docs/database/`, this program map, control-plane ADR, M00 ExecPlan). **Do not reopen M00 as an implementation Worker milestone.**

Integration-branch reality (shadow / disabled-by-default; Gemini remains authoritative): M02–M07c have already merged. The earlier `CHANGES_REQUIRED`/`BLOCKED` wording reflected incomplete documentation gates on the governance branch and must not be read as freezing NEP foundation work that already shipped.

- **M01** (evaluation corpus and promotion baselines) remains a **promotion gate**, not a hard ban on further shadow foundation slices. Living ExecPlan opened PROPOSED: [`../execplans/insurance_document_intelligence_m01_evaluation_baseline.md`](../execplans/insurance_document_intelligence_m01_evaluation_baseline.md). M01 still needs approved packets before claiming release readiness.
- **Phase-1 / M02 leftovers** (unsafe routing default, model env config, stage `duration_ms`, schema/roadmap annotation) were closed by cleanup Packets 1–4 on NEP (2026-08-07). See [`nep_architecture_alignment.md`](nep_architecture_alignment.md) and [`../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md`](../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md).
- Remaining deviation posture (M04 thinner than Phase 2; Path B / geometry-only KEEP; pdf-inspector bake-off deferred to M08; M07d next scalar persistence) is recorded in [`insurance_document_intelligence_nep_deviation_record.md`](insurance_document_intelligence_nep_deviation_record.md) and the alignment map.

M00 retains authority effect `none` and does not change the Gemini baseline, canonical save behavior, runtime, schema, flags, providers, OCR, persistence, UI, telemetry, tenant/authorization, or policy history.
