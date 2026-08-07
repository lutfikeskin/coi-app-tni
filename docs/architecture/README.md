# Document-intelligence architecture index

This directory is the canonical home for the insurance document-intelligence target architecture, its accepted decisions, program sequencing, and diagrams. These materials describe intent and gates; current runtime behavior remains established by code, configuration, tests, and migrations.

## Sources and status

- **Target architecture source:** [`insurance_document_intelligence_architecture_roadmap.md`](insurance_document_intelligence_architecture_roadmap.md) is the canonical detailed target roadmap. Bytes are restored from `extract/00-governance` (not rewritten). The roadmap header may remain `Proposed`; embedded `AD-01` through `AD-15` labels are source-document labels, not independently accepted repository decisions that authorize promotion.
- **Program sequence:** [`insurance_document_intelligence_program_roadmap.md`](insurance_document_intelligence_program_roadmap.md) defines the gated M00–M11 sequence without replacing per-milestone ExecPlans.
- **Architecture diagrams:** [`assets/current-vs-target.png`](assets/current-vs-target.png), [`assets/gated-roadmap.png`](assets/gated-roadmap.png), and [`assets/target-runtime-architecture.png`](assets/target-runtime-architecture.png) are explanatory assets, not executable specifications.
- **Decision index:** [`decisions/README.md`](decisions/README.md) lists control-plane and related decision records under `decisions/`.
- **NEP deviation record:** [`insurance_document_intelligence_nep_deviation_record.md`](insurance_document_intelligence_nep_deviation_record.md) records where integration-branch implementation diverged from M00 staples (architecture, database design, missed/future work).
- **NEP shipped DI schema map:** [`nep_shipped_di_schema_map.md`](nep_shipped_di_schema_map.md) dual-maps roadmap §8 / design-intent names to Alembic-shipped DI tables (docs only; not a migration).
- **NEP architecture alignment map:** [`nep_architecture_alignment.md`](nep_architecture_alignment.md) maps original diagram/program phases to NEP shipped status and the post-cleanup next sequence (M07d → M01 → M08–M11).
- **Sol cleanup / replan briefing:** [`SOL_CLEANUP_AND_ROADMAP_REPLAN_BRIEF.md`](SOL_CLEANUP_AND_ROADMAP_REPLAN_BRIEF.md) is the planner entrypoint for Keep/Fix/Defer/Revisit triage (historical). Living cleanup ExecPlan (Packets 1–4 complete): [`../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md`](../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md).

### Two different ADR-0001 artifacts (do not conflate)

| Artifact | Path | Meaning |
|---|---|---|
| M00 control-plane ADR | [`decisions/ADR-0001-insurance-document-intelligence-control-plane.md`](decisions/ADR-0001-insurance-document-intelligence-control-plane.md) | Insurance document-intelligence control-plane ownership, provider boundaries, incremental migration, authority protection, evaluation, and rollback. Accepted for bounded M00 governance only; not production or promotion authority. |
| M06b save-time identity ADR | [`adr-0001-document-identity-at-save-time.md`](adr-0001-document-identity-at-save-time.md) | Document identity is established at save time for document-core / candidate persistence. Accepted with M06b; unchanged by this docs restore. |

These are different decisions that happen to share the `ADR-0001` label in their titles/filenames. Do not delete, overwrite, or rename the M06b file as part of roadmap restore. Renumbering M06b to ADR-0002 (or similar) is deferred.

## Integration-branch progress note (`new-extraction-pipeline`)

On the integration branch tip that this restore targets, later milestones have already landed behind disabled-by-default / shadow flags (Gemini remains the sole authoritative extraction baseline and rollback path):

- M02 provider-neutral contracts and Gemini baseline adapter (unused as authority)
- M03 document-core schema; M04 document-core shadow observation
- M05 candidate/evidence schema
- M06a in-memory `policy.policy_number` walking skeleton
- M06b save-time document-core persistence (shadow)
- M06c save-time candidate and evidence persistence for `policy.policy_number` (shadow)
- M07a–c effective/expiration date shadow (and related persistence slices where merged)

This index does not reopen M00 as an implementation milestone. Per-milestone ExecPlans under [`../execplans/`](../execplans/) remain the living records for those slices. New runtime authority remains disabled until an explicit promotion decision. See the [deviation record](insurance_document_intelligence_nep_deviation_record.md) for gaps (M02 routing/config debt, OCR, M08+, pdf-inspector bake-off).

## Current versus target

The current one-shot `GeminiExtractionPipeline` remains authoritative and is the operational rollback path. Current extraction, review, provenance, and canonical-save behavior is documented in [`../EXTRACTION.md`](../EXTRACTION.md) and verified in the runtime, tests, and current persistence code. The target control plane owns insurance orchestration, evidence, ontology, candidate resolution, evaluation, and review while keeping OCR, layout, model, and storage services replaceable behind adapters. Future target output must map into provider-neutral domain contracts rather than make a provider response the canonical model.

Protected holdout evaluation, security, cost/latency, operator review, migration, and rollback gates remain mandatory before any authoritative promotion.

## Canonical-path rule

The canonical architecture roadmap is the file in this directory. Do not restore a root-level duplicate `insurance_document_intelligence_architecture_roadmap.md` onto this branch. The target **core platform** database design is indexed at [`../database/README.md`](../database/README.md) (`coi_platform_core_31_tables.sql`); it is design-only and not current ORM/Alembic truth. Document-intelligence extension naming that appears in roadmap §8 is dual-mapped to NEP shipped tables in [`nep_shipped_di_schema_map.md`](nep_shipped_di_schema_map.md). Current schema operating policy remains [`../DATABASE.md`](../DATABASE.md).

## Navigation

- Current system boundaries: [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- Current extraction behavior and provenance: [`../EXTRACTION.md`](../EXTRACTION.md)
- Current schema and migration policy: [`../DATABASE.md`](../DATABASE.md)
- Target schema design (do not execute): [`../database/README.md`](../database/README.md)
- NEP vs M00 deviations: [`insurance_document_intelligence_nep_deviation_record.md`](insurance_document_intelligence_nep_deviation_record.md)
- NEP shipped DI schema map: [`nep_shipped_di_schema_map.md`](nep_shipped_di_schema_map.md)
- NEP architecture alignment map: [`nep_architecture_alignment.md`](nep_architecture_alignment.md)
- Sol cleanup / roadmap replan briefing: [`SOL_CLEANUP_AND_ROADMAP_REPLAN_BRIEF.md`](SOL_CLEANUP_AND_ROADMAP_REPLAN_BRIEF.md)
- Cleanup ExecPlan: [`../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md`](../execplans/insurance_document_intelligence_nep_cleanup_and_replan.md)
- M01 evaluation ExecPlan (PROPOSED): [`../execplans/insurance_document_intelligence_m01_evaluation_baseline.md`](../execplans/insurance_document_intelligence_m01_evaluation_baseline.md)
- Current sequencing and release gates: [`../ROADMAP.md`](../ROADMAP.md)
- Active ExecPlans index: [`../execplans/README.md`](../execplans/README.md)
