# Sol briefing: cleanup + roadmap replan

Authority effect: `none`. Documentation briefing only. **Do not implement** until the user explicitly approves your packets.

## Glossary

**NEP** = **`new-extraction-pipeline`** — the long-running integration branch for the insurance document-intelligence migration. It is not production `main` and must not be treated as deployable production merely because individual tests pass.

## Mission

You are planning cleanup and future sequencing for NEP. Your job is to **think**, not to rubber-stamp prior choices.

1. Identify real mistakes or incomplete work from prior milestones (especially unfinished Phase‑1 / M02 items and docs that conflict with shipped schema).
2. Independently decide whether NEP foundations should **remain**, **adjust**, or be **revisited** toward the original architecture diagrams and 31-table design **intent**.
3. Replan future ExecPlans (M01, remaining M07, M08–M11) so missing target phases (preflight, enriched path, planner, OCR, quality gate, promotion) can be recovered coherently.
4. Account for the local gold labeler as an accuracy-fixture aid, not DI authority.

Then **stop for user approval**. No Worker implementation, schema unwind, 31-table SQL execution, or new-runtime authority from this brief alone.

## Open foundation revisit

Treat the Keep / Fix / Defer / Revisit seed in the [NEP deviation record §8](insurance_document_intelligence_nep_deviation_record.md) as **provisional hypotheses**. You may confirm or replace them.

In-scope for your recommendation (with evidence and blast radius):

- Path B save-time document identity
- Geometry-only pages/regions (no source text at rest)
- PyMuPDF as default native processor vs deferred pdf-inspector bake-off
- Shipped naming (`pipeline_component_runs`, `extraction_runs`, candidate `field_name`) vs design-SQL / roadmap names

Any Revisit must cite concrete evidence (ExecPlans, ADRs, code paths, security/PII, cost, migration risk) and list blast radius. Prefer small reviewable packets and additive Alembic migrations over rewriting immutable migration history or a single “rewrite M03–M07” PR.

## Safety rails (not architecture verdicts)

These constrain reckless execution, not your recommendation space:

1. Gemini remains the production extraction baseline and rollback path until an explicit M11-style promotion decision (`AGENTS.md`).
2. Do not treat [`../database/coi_platform_core_31_tables.sql`](../database/coi_platform_core_31_tables.sql) as executable or current Alembic truth.
3. Prefer small packets over big-bang rewrites.
4. Prefer additive migrations over editing old Alembic revisions.
5. Gold labeler ([`../../tools/gold_labeler/`](../../tools/gold_labeler/README.md)) may need doc or golden-contract updates if you change taxonomy; it is not production review UI and does not grant DI authority.

## Read order

1. This brief
2. [`insurance_document_intelligence_nep_deviation_record.md`](insurance_document_intelligence_nep_deviation_record.md) (especially §8–§10)
3. [`../../AGENTS.md`](../../AGENTS.md)
4. Diagrams under [`assets/`](assets/) plus [`insurance_document_intelligence_architecture_roadmap.md`](insurance_document_intelligence_architecture_roadmap.md) and [`insurance_document_intelligence_program_roadmap.md`](insurance_document_intelligence_program_roadmap.md)
5. [`../database/README.md`](../database/README.md) and the design SQL (design-only)
6. Living ExecPlans M02–M07* under [`../execplans/`](../execplans/)
7. [`adr-0001-document-identity-at-save-time.md`](adr-0001-document-identity-at-save-time.md) and [`decisions/ADR-0001-insurance-document-intelligence-control-plane.md`](decisions/ADR-0001-insurance-document-intelligence-control-plane.md)
8. Gold labeler: [`../../tools/gold_labeler/README.md`](../../tools/gold_labeler/README.md); labeling notes in [`../DEVELOPMENT.md`](../DEVELOPMENT.md) and [`../EXTRACTION.md`](../EXTRACTION.md)
9. Historical monolithic plan (audit only): [`../execplans/historical/new_extraction_pipeline_execplan.md`](../execplans/historical/new_extraction_pipeline_execplan.md)

Code, Alembic, and tests remain the strongest evidence of current runtime and schema when docs disagree.

## Required output shape

Produce all of the following, then **explicitly ask the user for approval** before any implementation:

1. Your Keep / Fix / Defer / **Revisit** table (may differ from the deviation-record seed).
2. For each Revisit: options, evidence, blast radius, recommended sequence.
3. Ordered cleanup / adjustment task packets (smallest coherent units), each with objective, non-goals, verification commands, and stop conditions.
4. Replanned future ExecPlan roadmap for M01, remaining M07, and M08–M11 mapped to original diagram phases.
5. Gold-labeler impact: none / docs only / small UI or golden-contract change.
6. Confirmation that you are stopping for approval (no Worker start).

## Decision flow

```text
Read staples + deviation seed
        ↓
Triage: Keep / Fix / Defer / Revisit
        ↓
Draft packets + future roadmap
        ↓
STOP for user approval
        ↓
Worker implements only approved packets (milestone branches from NEP)
```
