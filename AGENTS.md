# Insurance Document Intelligence — Agent Guide

Operating rules for coding agents on the insurance document-intelligence migration.

Detailed architecture, milestone deliverables, schema designs, evaluation metrics, and ExecPlan mechanics live in linked documents. Read only what the current task needs. Verify behavior against code, migrations, configuration, and tests before treating prose as truth.

## Branch context

* **Production branch:** `main`
* **Active application migration branch:** `feat/htmx-jinja-migration`
* **Document intelligence integration branch:** `new-extraction-pipeline`
* **Milestone branches:** one short-lived child branch from `new-extraction-pipeline` per approved incremental milestone

If the pushed integration-branch slug differs, update this file before implementation.

`new-extraction-pipeline` is an integration line, not production. Do not deploy it as production merely because tests pass.

Merge direction:

```text
milestone branch
    ↓
new-extraction-pipeline
    ↓ after all promotion gates
feat/htmx-jinja-migration
    ↓ through normal application cutover
main
```

Do not retarget milestone PRs to `feat/htmx-jinja-migration` or `main`. Do not merge this work directly into `main`.

## Mission (summary)

Evolve the one-shot Gemini extraction path into an insurance-specific, provider-independent, evidence-backed document intelligence control plane that is measurable, auditable, cost-controlled, incrementally deployable, and reversible until promotion gates pass.

“Agnostic” means replaceable providers, carriers, document types, and product modules. It does **not** mean removing the insurance ontology or reducing the system to generic JSON extraction.

Target pipeline, contracts, and success criteria: [`docs/architecture/insurance_document_intelligence_architecture_roadmap.md`](docs/architecture/insurance_document_intelligence_architecture_roadmap.md) and [`docs/architecture/README.md`](docs/architecture/README.md).

## Current production baseline

The existing `GeminiExtractionPipeline` remains the extraction baseline and rollback path during migration.

Until an explicit promotion decision is documented and approved:

* do not remove or silently bypass the current Gemini pipeline;
* do not change existing canonical save behavior;
* do not make the new runtime authoritative;
* do not auto-accept new-runtime output into a policy revision;
* do not delete or rewrite existing extraction runs, extracted fields, evidence, or policy history;
* run new capabilities in shadow mode unless the task explicitly authorizes a later stage;
* preserve the current UI workflow and saved policy semantics;
* compare the new runtime with the baseline and record disagreements.

The baseline is an operational fallback, not a permanent architectural constraint.

## Authoritative documents

Consult only the task-relevant document. Do not treat file lists or plans as instructions to touch every named component.

| Work area | Required context |
| --- | --- |
| Repository and branch rules | this file |
| Docs index / evidence hierarchy | [`docs/README.md`](docs/README.md) |
| Target extraction architecture | [`docs/architecture/insurance_document_intelligence_architecture_roadmap.md`](docs/architecture/insurance_document_intelligence_architecture_roadmap.md) |
| Architecture index and ADRs | [`docs/architecture/README.md`](docs/architecture/README.md) |
| Program milestone sequence (M00–M11) | [`docs/architecture/insurance_document_intelligence_program_roadmap.md`](docs/architecture/insurance_document_intelligence_program_roadmap.md) |
| NEP vs M00 deviations | [`docs/architecture/insurance_document_intelligence_nep_deviation_record.md`](docs/architecture/insurance_document_intelligence_nep_deviation_record.md) |
| NEP vs original architecture map | [`docs/architecture/nep_architecture_alignment.md`](docs/architecture/nep_architecture_alignment.md) |
| Architecture boundaries | [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) |
| Existing extraction contracts and behavior | [`docs/EXTRACTION.md`](docs/EXTRACTION.md) |
| Database and migration invariants | [`docs/DATABASE.md`](docs/DATABASE.md) |
| Target schema design (design-only) | [`docs/database/coi_platform_core_31_tables.sql`](docs/database/coi_platform_core_31_tables.sql) |
| Current sequencing and gates | [`docs/ROADMAP.md`](docs/ROADMAP.md) |
| Tests and local verification | [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) |
| Workers, storage, recovery, deployment | [`docs/OPERATIONS.md`](docs/OPERATIONS.md) |
| Security, secrets, authorization | [`docs/SECURITY.md`](docs/SECURITY.md) |
| ExecPlan framework | [`.agent/PLANS.md`](.agent/PLANS.md) |
| Active ExecPlans | [`docs/execplans/README.md`](docs/execplans/README.md) |

When documentation and code disagree:

1. stop expanding scope;
2. record the discrepancy in the active ExecPlan;
3. identify stale docs, incomplete implementation, or an unresolved decision;
4. make the smallest approved change that restores consistency.

Do not silently choose whichever source is easiest to implement.

## Branch and pull-request workflow

### Integration branch

`new-extraction-pipeline` accepts direct commits only for conflict resolution, documentation-only corrections, explicitly approved integration fixes, or changes that cannot reasonably be reviewed as a milestone PR. Normal implementation work uses a milestone branch.

### Milestone branches

Create each branch from the latest `new-extraction-pipeline`. Naming and sequence live in the [program roadmap](docs/architecture/insurance_document_intelligence_program_roadmap.md). Living per-milestone detail lives under [`docs/execplans/`](docs/execplans/README.md).

A milestone branch must:

* address one bounded architectural outcome;
* include its tests and documentation;
* remain reviewable as one pull request;
* merge back into `new-extraction-pipeline`;
* be deleted after merge unless an active incident requires retention.

Do not stack unrelated milestones. Split oversized milestones before implementation.

## Required migration strategy

Incremental vertical slices, not a big-bang rewrite:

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

Do not implement all future tables before validating concepts. Do not rewrite all extraction logic before durable pages, regions, candidates, and evidence. Do not substitute untyped dictionaries or provider-shaped JSON for internal contracts merely to postpone schema work. Every milestone must leave the repository coherent and testable.

Full sequencing and gates: [program roadmap](docs/architecture/insurance_document_intelligence_program_roadmap.md), [architecture roadmap](docs/architecture/insurance_document_intelligence_architecture_roadmap.md), [`docs/ROADMAP.md`](docs/ROADMAP.md).

## Non-negotiable rules

### Authority and feature flags

New behavior must be independently flag-controllable (document-core processing/persistence, candidate generation/persistence, shadow comparison, OCR fallback, escalation, review evidence UI, new-runtime authority). The authority flag defaults to disabled until promotion. Test both flag states. A disabled flag must preserve baseline behavior without requiring new tables or providers, except where an accepted migration makes shared schema mandatory.

### Insurance and extraction truth

* Extract only what source evidence supports. Missing values stay null/absent; never invent data.
* Structured coverage rows and integer-backed amounts are authoritative; flat policy limit fields are projections.
* Preserve legally distinct coverage rows, limit structure, and scope.
* A COI is a projection, not automatically authoritative policy evidence. Quotes remain non-bound unless product policy says otherwise.
* Reviewer corrections, not model self-confidence, establish verified quality data.
* LLM output must not override stronger explicit evidence without a recorded resolution reason.
* Do not use LLM self-reported confidence as system confidence.
* Provider adapters are not domain authorities; persist provider-neutral pages, regions, candidates, and evidence—not raw provider schemas as canonical truth.

### Database and persistence

* Existing Alembic migrations are immutable; schema changes need a new migration.
* Application runtime must never use ORM `create_all` as migration logic.
* Do not hold database transactions open during external provider calls.
* Do not store original PDF bytes in ordinary database rows; binary artifacts belong in private object storage.
* Add planned document-intelligence tables only when a milestone exercises them.
* Prefer versioned taxonomy codes over hardcoded DB enums for evolving insurance/document types.

Details: [`docs/DATABASE.md`](docs/DATABASE.md), architecture roadmap data sections, design-only [`docs/database/coi_platform_core_31_tables.sql`](docs/database/coi_platform_core_31_tables.sql).

### Application boundaries

```text
Browser / worker
    ↓
application services
    ↓
domain and provider-neutral contracts
    ↓
persistence and external adapters
```

Business logic belongs in `core/application/` and domain services. Presentation layers must not own extraction rules, call providers directly, or commit extraction transactions independently. Provider calls occur outside open DB transactions. Do not regrow monolithic service modules. See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

### Security

* No credentials, customer documents, local policy PDFs, extraction caches, databases, generated COIs, provider logs, or tokens in the repository.
* No sensitive source text in general telemetry.
* UUID secrecy is not authorization.
* Tenant- and purpose-authorized document access; private object storage; secrets via environment or approved secret management.

Full controls: [`docs/SECURITY.md`](docs/SECURITY.md), [`docs/OPERATIONS.md`](docs/OPERATIONS.md).

### Cost and latency (summary)

Accuracy, latency, and cost are coequal. Prefer native parsing → deterministic/template extraction → low-cost multimodal LLM → selective OCR → stronger models only for unresolved critical conflicts. Do not run every extractor/OCR/LLM on every document. Stage telemetry and versioned cost estimates are required. Detail: architecture roadmap performance/cost sections.

## Coding rules

* Prefer typed internal contracts and small pure validation/normalization functions.
* Preserve provenance; make idempotency explicit; use configuration fingerprints.
* Keep provider-specific imports inside adapters.
* Avoid hidden fallbacks and global mutable registries unless project conventions safely own them.
* Return explicit outcomes and reason codes; preserve null semantics.
* Do not swallow provider/parsing failures without telemetry.
* Do not log source documents, extracted PII, or full provider prompts/responses.
* Do not weaken tests to accommodate a change; do not refactor unrelated files.
* Do not add speculative abstractions without a current milestone use.
* Do not introduce custom trained models, custom OCR engines, or vector search merely because embeddings exist.
* Do not use carrier-specific database columns or hardcode a new carrier throughout orchestration.
* Do not make provider costs or model names domain invariants.

## Testing and verification

Every milestone needs focused tests for success, empty/missing/invalid input, idempotent/retry/failure paths, feature-flag disabled, provider unavailable, tenant isolation where persistence is involved, unchanged baseline behavior, contract versioning, and evidence integrity where applicable. Use synthetic, sanitized, or approved protected fixtures only.

Before closing a milestone:

```text
pytest tests/ -v --ignore=tests/test_accuracy.py
```

Also run focused tests and any lint/type checks in [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md).

When extraction behavior changes and credentials/fixtures are available:

```text
pytest tests/test_accuracy.py -v
```

Record model/provider versions, contract fingerprint, fixture counts, pass/fail/skip, cost, latency, and material metric changes. Do not claim live tests passed when skipped. Use force-refresh only when intentionally re-baselining.

Schema milestones must verify migration syntax, upgrade from the previous head, empty PostgreSQL bootstrap, indexes/constraints, tenant-consistent relationships, no mutation of old migrations, app startup at the new revision, and rollback/downgrade where required.

When review/upload/save/evidence UI changes: exercise Streamlit or FastAPI/HTMX paths, preserve auth/CSRF, and record skipped browser verification.

## ExecPlans

Use an ExecPlan for milestones, cross-subsystem changes, schema migrations, extraction authority changes, provider integrations, resolver/planner work, and production promotion.

Follow [`.agent/PLANS.md`](.agent/PLANS.md). Keep `Progress`, `Surprises & Discoveries`, `Decision Log`, `Validation`, `Rollback`, and `Outcomes & Retrospective` current while working. A task prompt is not a substitute for an ExecPlan. Active plans: [`docs/execplans/README.md`](docs/execplans/README.md).

## Agent execution protocol

Before editing:

1. Confirm the current branch.
2. Confirm it is a milestone branch based on `new-extraction-pipeline` (or an approved integration exception).
3. Read this file and task-relevant documentation.
4. Inspect current runtime code and tests.
5. Restate the bounded objective; identify non-goals and stop conditions.
6. Confirm whether a migration or live provider call is required.

During implementation:

1. Make the smallest coherent change.
2. Add tests with the behavior.
3. Keep the baseline path available and new authority disabled.
4. Record contradictions in the ExecPlan; avoid scope expansion.
5. Preserve reviewable commits.

Before completion:

1. Run focused tests, the deterministic suite, and migration checks when applicable.
2. Run live accuracy only when authorized and available.
3. Exercise affected workflows.
4. Review the diff for provider leakage, tenant hazards, accidental authority changes, and missing rollback.
5. Update documentation and the ExecPlan.

## Stop conditions

Stop and report rather than improvising when:

* the branch is not a milestone branch or approved integration branch;
* the task conflicts with this file or an accepted ADR;
* implementation would edit an existing Alembic migration;
* a schema concept already exists under another name and duplication is likely;
* the change would silently alter canonical save behavior or make the new runtime authoritative without promotion;
* required tenant relationships cannot be enforced;
* private fixtures or credentials are required but unavailable;
* a test failure indicates an unrelated production regression;
* provider terms, retention, or privacy requirements are unresolved;
* the task cannot finish without materially broadening scope;
* rollback cannot be described.

Provide the exact blocker, evidence, and the smallest decision needed to continue.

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

Do not call work complete when required verification is failing or unavailable without stating the limitation.

## Sub-agent orchestration

Canonical role instructions: `.agent/agents/`

Cursor is the primary IDE runtime: `.cursor/agents/`

Thin Pi wrappers under `.pi/agents/` (plus `.pi/workflows/` and `.pi/skills/`) stay aligned to the same five roles.

BB project skills under `.bb/skills/` and `.bb/scripts/spawn-extraction-role.sh` expose the same roles for BB threads.

This file remains authoritative. Sub-agent files may not override repository, architecture, database, security, testing, or branch requirements.

### Required workflow

For every consequential implementation milestone:

```text
Explorer
    ↓
Migration Planner
    ↓
explicit user approval
    ↓
Worker
    ↓
Tester
    ↓
Reviewer
```

Human owns sequencing, approval, and merge decisions. There is no separate Orchestrator, decision-only agent, or standing specialist role.

### Prime Agent execution contract

For Prime Agent, the parent coordinates the workflow by spawning one fresh built-in RLM child for each canonical role when separation is needed. The parent forwards each role's concise artifact to the next child; it does not add repository wrappers or a sixth coordinating agent. Explorer, Migration Planner, Tester, and Reviewer are read-only. One Worker is the sole writer in one assigned worktree, and no parallel writer or second implementation worktree is permitted for the packet.

Use these approved Prime routes: Explorer **Luna/medium**, Migration Planner **Sol/high**, Worker **Luna/xhigh**, Tester **Luna/high**, and Reviewer **Terra/high**. If a requested model or reasoning level is unavailable, use the parent model and disclose the affected role, requested route, actual fallback, and reason in the next handoff or status report.

`.pi/settings.json` is Pi configuration only. Its `disableBuiltins: true` setting disables Pi built-ins; it neither disables nor configures Prime Agent's built-in RLM children.

### Role instructions

* `.agent/agents/EXPLORER.md` → Cursor/Pi `explorer`
* `.agent/agents/MIGRATION_PLANNER.md` → Cursor/Pi `migration-planner`
* `.agent/agents/WORKER.md` → Cursor/Pi `worker`
* `.agent/agents/TESTER.md` → Cursor/Pi `tester`
* `.agent/agents/REVIEWER.md` → Cursor/Pi `reviewer`

Shared contracts:

* `.agent/agents/contracts/HANDOFF_CONTRACT.md`
* `.agent/agents/contracts/TASK_PACKET_TEMPLATE.md`
* `.agent/agents/contracts/REVIEW_FINDING_SCHEMA.md`
* `.agent/agents/templates/MILESTONE_PLAYBOOK.md`

### Separation of duties

* Worker and Reviewer must be separate agent instances; a Worker may not approve its own work.
* Reviewer is strictly read-only and never modifies code or documentation. All accepted findings become a bounded Worker task.
* Tester independently verifies commands and outcomes.
* Schema, security, cost/latency, documentation, and merge-readiness are checklist items for Migration Planner and Reviewer—not standing specialist agents.
* Only a concrete blocker requiring expertise absent from the five roles may justify an exceptional specialist child. It remains strictly read-only; any accepted implementation or documentation change is routed to the Worker.
* Reviewer must block on unresolved schema, security, or authority gaps.

### Task packet and handoff

No Worker begins until the Migration Planner produces a task packet and the user records explicit approval ([`TASK_PACKET_TEMPLATE.md`](.agent/agents/contracts/TASK_PACKET_TEMPLATE.md)).

Packets need one measurable objective, allowed scope, non-goals, invariants, feature-flag/authority impact, schema impact, security/cost/docs checklist coverage, tests, verification commands, acceptance criteria, stop conditions, and rollback. Broad instructions such as “implement the roadmap” are not valid Worker tasks.

Handoffs follow [`.agent/agents/contracts/HANDOFF_CONTRACT.md`](.agent/agents/contracts/HANDOFF_CONTRACT.md). They stay concise and forward reusable artifacts: objective/status, material paths or symbols, commands/outcomes, blockers/risks, model fallback disclosure, rollback, and next action—not private reasoning, repeated role instructions, or whole plans. Explorer's verified evidence bundle is the Planner's authoritative input; Planner performs gap checks instead of rescanning the repository.

Worker runs only the focused checks named by the approved packet. Tester independently runs those focused checks plus exactly one deterministic suite (`pytest tests/ -v --ignore=tests/test_accuracy.py`) in the normal cycle. Reviewer consumes the Tester transcript and may perform cheap read-only inspection or a narrowly missing check, but does not repeat the deterministic suite.

After Tester or Reviewer findings, the parent may send one bounded, accepted implementation, test, documentation, or repair set back to the same Worker, followed by targeted read-only Tester verification and Reviewer reconsideration. Do not automatically run a second deterministic suite. Any further unresolved finding returns to the user; agents must not loop again.

### Milestone state

```text
PROPOSED → SCOUTING → PLANNED → APPROVED_FOR_IMPLEMENTATION
→ IMPLEMENTING → IMPLEMENTED → VERIFYING → REVIEWING
→ CHANGES_REQUIRED | BLOCKED | APPROVED → INTEGRATION_READY
→ MERGED_TO_NEW_EXTRACTION_PIPELINE → SHADOW_EVALUATION
→ PROMOTION_DECISION
```

Do not skip required stages because a change looks simple.

### Authority protection (sub-agents)

Until promotion gates pass:

* Gemini remains the production baseline and rollback path;
* new extraction stays disabled, shadow-only, or a review suggestion;
* sub-agents must not change canonical policy save behavior or auto-accept new-runtime values;
* previous extraction runs, evidence, and policy revisions remain immutable;
* no agent may independently promote the new runtime.

### Status-ledger reconciliation

Keep implementation evidence in the living ExecPlan and concise handoffs. Reconcile the NEP status ledger periodically or in batches using verified Git ancestry; do not require a separate milestone-by-milestone closeout pull request.

### Completion gate

A milestone is not complete or integration-ready until focused tests and the deterministic suite pass; migration verification passes when applicable; Reviewer has no unresolved blocker/high finding; feature-flag and authority behavior are verified; rollback is documented; ExecPlan and docs are updated; skipped checks and risks are reported accurately; and a human decides merge into `new-extraction-pipeline`.

### Small-task exception

Explorer and Migration Planner duties may be combined for a very small documentation-only task. Worker/Reviewer separation, plan/approval before implementation, and human approval for authority changes remain mandatory.
