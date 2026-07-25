# Make agent guidance concise and progressively disclosed

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept current in accordance with [`.agent/PLANS.md`](../../.agent/PLANS.md).

## Purpose / Big Picture

Agents currently receive a roughly 49 KB root guide that mixes mandatory policy with a documentation catalog, module inventory, verification runbook, and a 94-row change-impact table. After this work, an agent can scan the critical production, data-integrity, architecture, and security rules quickly, then open focused documentation only for the subsystem being changed. `AGENTS.md` and `CLAUDE.md` remain self-contained and synchronized while detailed navigation, impact guidance, and commands have clear owners under `docs/`.

## Progress

- [x] (2026-07-16) Audited `CLAUDE.md`, `AGENTS.md`, architecture tests, documentation references, and the active ExecPlan index.
- [x] (2026-07-16) Chose a proportional information architecture: one documentation index, one grouped change-impact guide, and one testing guide without generators or manifests.
- [x] (2026-07-23) Consolidated the active documentation surface into eight authoritative documents: navigation, architecture, roadmap, development, extraction, database, security, and operations.
- [x] (2026-07-16) Compacted and synchronized `AGENTS.md` and `CLAUDE.md` while preserving mandatory rules.
- [x] (2026-07-23) Rewired current documentation and plans to the consolidated owners and archived superseded authorities, handoffs, reports, and completed plans.
- [x] (2026-07-23) Strengthened documentation-contract tests; documentation links, archive separation, and plan indexes pass.
- [x] (2026-07-23) Completed the full verification gate: 937 passed and 8 skipped with `tests/test_accuracy.py` excluded; all 32 Chromium E2E tests pass.
- [x] (2026-07-23) Recorded final outcomes and verification evidence, then archived this plan.

## Surprises & Discoveries

- Observation: `CLAUDE.md` and `AGENTS.md` are effectively complete duplicates and differ only in their audience sentence.
  Evidence: both files have the same 259-line policy, index, module map, and change-impact content.
- Observation: the active ExecPlan index is incomplete.
  Evidence: `docs/execplans/README.md` names two plans while ten living plan files exist beside it.
- Observation: the root guide contained a user-specific absolute path, a literal shared development password, a malformed heading, and a stale ownership pointer for extraction model constants.
  Evidence: the old local-run block used a user path and literal password; the final heading was malformed; model constants are defined by `core/extraction_contract.py`, not `gemini_transport.py`.
- Observation: the exact deterministic suite exposed stale Create COI browser assertions after the compact selected-policy layout replaced the former summary card.
  Evidence: policy selection and server tests were correct; updating `tests/e2e/test_coi_create.py` to assert the current combobox/Clear controls and wait for the holder-search HTMX response produced 32 passing browser tests and a 937-passed full suite.

## Decision Log

- Decision: Keep mandatory policy inline in both root guides instead of making `CLAUDE.md` only redirect to `AGENTS.md`.
  Rationale: safety, production, extraction-integrity, and authorization rules must be available before an agent decides which linked document to read.
  Date/Author: 2026-07-16 / Claude
- Decision: Use one `docs/DEVELOPMENT.md` rather than a directory of subsystem files or a generated manifest.
  Rationale: progressive disclosure is needed, but independent ownership and scale do not yet justify more machinery or fragmentation.
  Date/Author: 2026-07-16 / Claude
- Decision: Validate browser tests against the current compact Create COI contract rather than restoring retired selected-policy markup.
  Rationale: the route and presenter correctly persisted policy selection; the obsolete E2E selectors, not product behavior, caused the closure failure.
  Date/Author: 2026-07-23 / Claude

## Outcomes & Retrospective

The root guides are now concise and differ only in their audience sentence. Mandatory production, data-integrity, extraction, architecture, security, lifecycle, verification, and ExecPlan rules remain inline. The active documentation surface is eight clearly owned documents: `docs/README.md`, `ARCHITECTURE.md`, `ROADMAP.md`, `DEVELOPMENT.md`, `EXTRACTION.md`, `DATABASE.md`, `SECURITY.md`, and `OPERATIONS.md`. Page contracts and living plans remain separate; superseded authorities, handoffs, reports, and completed plans are archived.

Documentation-contract tests pass (7 tests), related COI server tests pass (34 tests), the Chromium E2E suite passes (32 tests), and the full deterministic suite excluding provider-backed accuracy passes with 937 passed and 8 skipped. The stale Create COI tests now validate the compact policy combobox/Clear controls, responsive reflow, and keyboard selection only after the HTMX holder results settle.

## Context and Orientation

`AGENTS.md` is the established cross-tool guide referenced by `README.md` and domain documents. `CLAUDE.md` was added later for Claude-specific loading and mirrors the same substance. The root files currently contain four distinct kinds of information: rules that must always be visible, links that route readers to domain documents, a volatile file dependency matrix, and platform-specific commands. The first category remains inline. The other categories move to `docs/README.md` and `docs/DEVELOPMENT.md`.

Architecture boundaries are partially enforced in `tests/test_architecture_boundaries.py`, but there is no current check that the root guides stay synchronized or that every living ExecPlan is indexed. A new `tests/test_documentation_contracts.py` will cover those objective contracts without duplicating architecture tests.

The working tree already contains unrelated migration changes, including edits to both root guides and current web documentation. Every edit must preserve those changes; file-scoped diffs are required before and after modification.

## Plan of Work

First create the three destination documents and this living plan so information has a durable home before it is removed from root context. Build `docs/README.md` as the task-oriented documentation and architecture index. Build `docs/DEVELOPMENT.md` by grouping and pruning the current change matrix while retaining non-obvious semantic dependencies and the newly added COI coverage-override relationships. Build `docs/DEVELOPMENT.md` from commands already documented in the root guide, `README.md`, `docs/EXTRACTION.md`, and `docs/OPERATIONS.md`, replacing machine-specific paths and literal credentials with placeholders.

Then replace `AGENTS.md` and `CLAUDE.md` with concise, substantively identical guides. Preserve branch and deployment safety, secrets, immutable migrations, the backfill gate, extraction truth and canonical limits, service and presentation boundaries, minimal JavaScript, mutation security, integration boundaries, no-op re-extraction, application promotion, verification obligations, and the ExecPlan trigger. Route detailed reading through a small task-based table.

Update `docs/execplans/README.md` to list every living plan, including this plan. Rewire only current authoritative documents and living plans that refer to the old root module map, blast-radius table, or verification section. Historical handoffs and completed plans remain historical unless a link is genuinely broken.

Finally add documentation-contract tests, validate links and root-guide parity, run architecture-focused tests, and run the full non-live suite. Update this plan after each milestone and include concise test evidence in the retrospective.

## Concrete Steps

Work from the repository root `C:\Users\Lutfy\Projects\coi-app-tni`.

1. Inspect file-scoped diffs for every existing file before editing it.
2. Create `docs/README.md` and `docs/DEVELOPMENT.md`.
3. Rewrite `AGENTS.md`, then mirror its substance into `CLAUDE.md` with only the audience sentence changed.
4. Update `docs/execplans/README.md` and current references in `README.md`, domain docs, and living ExecPlans.
5. Add `tests/test_documentation_contracts.py`.
6. Run:

       .\.venv\Scripts\python.exe -m pytest tests/test_documentation_contracts.py -v
       .\.venv\Scripts\python.exe -m pytest tests/test_architecture_boundaries.py tests/test_application_services.py tests/test_platform_runtime.py -v
       .\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py

7. Validate Markdown links in the two root guides, the three new documentation files, and the ExecPlan index. Review final file-scoped diffs and update this plan.

## Validation and Acceptance

The change is accepted when both root guides are short enough to scan, contain every mandatory rule named in this plan, and differ only in the intended audience sentence. The documentation index must route readers by task, the change-impact guide must preserve non-obvious cross-module knowledge without claiming every listed file always needs editing, and the testing guide must contain the existing supported verification workflows without literal credentials or user-specific paths.

`tests/test_documentation_contracts.py` must pass, architecture guards must remain green, and the full deterministic suite excluding live accuracy must pass. All links from the changed index and policy documents must resolve. The final diff must contain no unrelated source changes.

## Idempotence and Recovery

All work is documentation and tests. Re-running tests and link validation is safe. If a rewritten root guide loses a rule, recover it from the current Git diff or `docs/DEVELOPMENT.md`; do not reset the working tree because unrelated changes are present. If full tests expose failures unrelated to this refactor, record the exact failures and verify the focused documentation and architecture checks independently rather than hiding the result.

## Artifacts and Notes

The initial audit found approximately 94 change-impact rows and 33 documentation-index rows in each root guide. The target is roughly 80–120 root-guide lines, but acceptance depends on clarity and policy preservation rather than an exact count.

## Interfaces and Dependencies

This change does not alter application interfaces. Its documentation contracts are:

- `AGENTS.md` and `CLAUDE.md` contain the same substantive mandatory policy.
- `docs/README.md` owns repository documentation and architecture navigation.
- `docs/DEVELOPMENT.md` owns cross-module inspection guidance, test selection, and local verification commands.
- `docs/execplans/README.md` owns the living-plan index.
- `tests/test_documentation_contracts.py` enforces objective synchronization and indexing rules.

Revision note (2026-07-16): Created the plan after auditing the root guides and approved a concise progressive-disclosure structure without generation machinery.

Revision note (2026-07-16): Updated the living sections after implementation. The initial progressive-disclosure refactor was complete, with an outstanding browser-suite closure gate.

Revision note (2026-07-23): Reconciled the plan with the eight-document consolidation, updated stale Create COI E2E assertions to the current compact layout, recorded the fully passing deterministic suite, and archived the plan.
