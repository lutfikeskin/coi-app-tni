# ADR-0001: Insurance document-intelligence control plane

- **Status:** Accepted for bounded M00 governance only
- **Date:** 2026-08-01
- **Scope:** Insurance document-intelligence architecture direction and M00 migration governance
- **Authority effect:** None; this ADR does not authorize production, M01, or later runtime work
- **Current milestone state:** `CHANGES_REQUIRED`/`BLOCKED`; bounded governance approval does not close the outstanding verification and review gates

## Approval evidence

This ADR records the real user/operator interactive approval of the submitted M00 ExecPlan at `docs/execplans/insurance_document_intelligence_m00_governance.md`:

- **Exact event result:** `{"approved":true,"savedPath":"/Users/lutfikeskin/.plannotator/plans/establish-the-m00-document-int-2026-08-01-approved.md","agentSwitch":"build"}`
- **savedPath:** `/Users/lutfikeskin/.plannotator/plans/establish-the-m00-document-int-2026-08-01-approved.md`
- **Date:** `2026-08-01`
- **Approval actor:** the user/operator performed the interactive approval; the event supplied no separate identity field.
- Decision owner: requesting repository operator (user-confirmed in this session).
- **Approval identifier:** none supplied; no identifier is invented.
- Filesystem ownership is not used as decision ownership.
- **Observed SHA-256 of the saved artifact:** `bb15d2cac8d103de5aa613c1d2a6212f68929f4701f4ca9891a45c0af0dc9689`.

The event result is the approval evidence. The saved Markdown artifact and its hash identify the archive but do not themselves prove that approval. No separately durable `/tmp` TASK PACKET was the approved artifact. Specifically, `/tmp/m00-task-packet.md` was a derived advisory packet, was not separately approved, and did not create separate approval authority. Later edits to the repository ExecPlan are living-plan updates made after that approval. This is approval for the submitted M00 plan and this bounded governance decision only; it is not a promotion decision, a production deployment approval, or authorization to begin M01 without its own approved packet.

## Decision

Build an insurance-owned document-intelligence control plane around immutable source documents, provider-neutral document representation, evidence-backed candidates, validation, resolution, review, evaluation, and canonical policy persistence. The control plane owns insurance orchestration, evidence and provenance, insurance ontology, candidate resolution, evaluation, and review semantics. It does not make an external provider response the canonical domain model.

PDF rendering, OCR, layout analysis, foundation models, and storage are replaceable adapters. Provider-specific responses must be translated into internal pages, regions, tables, candidates, evidence links, validation results, and resolutions before they can participate in domain workflows. Raw provider artifacts, if later retained for controlled debugging or replay, remain bounded operational artifacts rather than canonical policy truth.

## Context

The current `GeminiExtractionPipeline` is a useful one-shot baseline with existing review, provenance, canonicalization, and save behavior. It is not the long-term architectural owner of every document interpretation concern. The target must support heterogeneous carriers, document types, insurance products, and replaceable providers while preserving the current insurance ontology and legally meaningful evidence. Current behavior is determined by runtime configuration, code, tests, ORM declarations, and Alembic revisions; target roadmaps and design SQL are not proof of implementation.

The preserved canonical target roadmap has a `Proposed` header while its embedded `AD-01` through `AD-15` entries use source-document labels such as `Accepted`. Those labels are not independently accepted repository decisions. Only this ADR is accepted, and only for bounded M00 governance; no embedded source label authorizes implementation, M01, production, or promotion.

## Migration principles

Migration is incremental and additive. Each vertical slice introduces the smallest internal contract or persistence needed for one measurable outcome, validates it in isolation, runs disabled or shadow-only, records disagreements with the baseline, and keeps a path back to Gemini. No big-bang rewrite, speculative table family, provider-shaped canonical JSON, or automatic policy save is authorized by this ADR.

The migration is extensible by carrier, document type, insurance product, and provider. Carrier and form behavior belongs in versioned profiles, data, plugins, or bounded extractor modules, not uncontrolled branching throughout orchestration. Product modules may introduce typed subjects and relationships only when an approved milestone and measured requirements justify them.

## Authority and rollback

The existing one-shot `GeminiExtractionPipeline` and its current review-to-save workflow remain authoritative, available, and the rollback path throughout M00 and later migration work until a separate promotion decision retires that role. M00 does not change canonical saves, policy revisions, extraction runs, evidence, reviews, tenant boundaries, authorization, or telemetry.

Future logical authority states are:

- `disabled`: the new component is not invoked and baseline behavior is preserved;
- `shadow`: the component may execute and record comparison output but cannot affect canonical policy truth;
- `review_suggestion`: a human may inspect and explicitly act on output, but it is not authoritative by itself;
- `authoritative`: a separately approved, narrowly scoped promotion permits the result to drive the designated workflow.

These are terminology decisions, not concrete setting names. M00 adds no flags. Future logical controls must be independently controllable, with `new_runtime_authority` disabled by default until promotion. The final runtime flag names remain open.

Promotion requires protected holdout and approved sanitized evaluation evidence, field and collection accuracy, evidence support and location metrics, critical false-positive/false-negative analysis, routing segmentation, review/correction data, security review, migration verification where applicable, operator evidence, cost/latency SLOs, staged rollout, explicit scope, and a documented rollback window. Promotion may be by field, document class, product profile, form family, workflow, or tenant cohort; whole-runtime promotion is not assumed.

## Database position

PostgreSQL is the target enterprise database for the future control plane. [`../database/coi_platform_core_31_tables.sql`](../../database/coi_platform_core_31_tables.sql) is a design-only target source and is not current ORM/Alembic truth, a migration, or executable M00 input. Current schema truth remains [`../../../core/database.py`](../../../core/database.py) and [`../../../alembic/versions/`](../../../alembic/versions/). Existing Alembic revisions are immutable; future slices require additive, reviewed migrations with tenant-consistent relationships and explicit deletion behavior.

The current `extracted_fields` record should remain the durable resolved-field record in future work, extended only through an accepted additive design. It should not compete with a second authoritative final-value table. The generic execution-run concept remains deferred: names such as `ExtractionRun`, `extraction_attempts`, and `pipeline_component_runs` must not be selected in M00.

## Scope of M00

M00 establishes this ADR, canonical source navigation, the M00–M11 program roadmap, the self-contained M00 ExecPlan, and reconciled agent/documentation governance. It preserves the canonical architecture roadmap, target SQL, and three diagrams at their required paths without rewriting their bytes. Authority effect is none.

## Non-goals

M00 does not change runtime modules, ORM models, Alembic revisions, migrations, providers, models, OCR/PyMuPDF, persistence, review UI, templates, tests or fixtures, configuration, telemetry, tenant or authorization behavior, storage, canonical save behavior, feature flags, or policy history. It does not execute target SQL, call a provider, add a page/region/candidate/resolver implementation, create a new product model, or promote any new runtime output. It does not edit the protected root roadmap duplicate or pre-existing deleted paths.

## Consequences

The repository now has a durable source hierarchy and approval gate that prevents target prose or design SQL from silently becoming current behavior. Contributors can add later vertical slices without losing Gemini rollback, provenance, evidence, tenant safety, or canonical policy ownership. The cost is that later work must produce explicit plans, measurements, specialist reviews, and promotion evidence rather than skipping directly from architecture prose to authority.

Open decisions remain intentionally visible: generic execution-run naming, concrete runtime flag names, event and metric schemas, provider/OCR selections, target-schema reconciliation with current ORM/Alembic state, confidence thresholds, product/profile details, and promotion scope. Each belongs to the smallest later approved packet.

## References

- [`../README.md`](../README.md) — architecture and source-status index.
- [`../insurance_document_intelligence_architecture_roadmap.md`](../insurance_document_intelligence_architecture_roadmap.md) — canonical detailed target source.
- [`../insurance_document_intelligence_program_roadmap.md`](../insurance_document_intelligence_program_roadmap.md) — gated M00–M11 sequence.
- [`../../execplans/insurance_document_intelligence_m00_governance.md`](../../execplans/insurance_document_intelligence_m00_governance.md) — self-contained M00 execution plan.
- [`../../EXTRACTION.md`](../../EXTRACTION.md) — current extraction behavior and provenance.
