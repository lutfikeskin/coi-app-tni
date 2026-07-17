# Make agent guidance concise and progressively disclosed

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept current in accordance with [`.agent/PLANS.md`](../../.agent/PLANS.md).

## Purpose / Big Picture

Agents currently receive a roughly 49 KB root guide that mixes mandatory policy with a documentation catalog, module inventory, verification runbook, and a 94-row change-impact table. After this work, an agent can scan the critical production, data-integrity, architecture, and security rules quickly, then open focused documentation only for the subsystem being changed. `AGENTS.md` and `CLAUDE.md` remain self-contained and synchronized while detailed navigation, impact guidance, and commands have clear owners under `docs/`.

## Progress

- [x] (2026-07-16) Audited `CLAUDE.md`, `AGENTS.md`, architecture tests, documentation references, and the active ExecPlan index.
- [x] (2026-07-16) Chose a proportional information architecture: one documentation index, one grouped change-impact guide, and one testing guide without generators or manifests.
- [x] (2026-07-16) Created `docs/README.md`, `docs/CHANGE_IMPACT.md`, and `docs/TESTING.md` and reconciled the root content into focused owners.
- [x] (2026-07-16) Compacted and synchronized `AGENTS.md` and `CLAUDE.md` while preserving mandatory rules.
- [x] (2026-07-16) Rewired current authoritative documentation and active plans away from the old root sections while leaving historical records intact.
- [x] (2026-07-16) Added documentation-contract tests; documentation and architecture-focused checks pass.
- [ ] Complete the full verification gate (completed: 861 non-E2E deterministic tests pass; remaining: the full command still fails in the pre-existing Create COI browser preview test).
- [x] (2026-07-16) Recorded outcomes, remaining verification gap, and test evidence.

## Surprises & Discoveries

- Observation: `CLAUDE.md` and `AGENTS.md` are effectively complete duplicates and differ only in their audience sentence.
  Evidence: both files have the same 259-line policy, index, module map, and change-impact content.
- Observation: the active ExecPlan index is incomplete.
  Evidence: `docs/execplans/README.md` names two plans while ten living plan files exist beside it.
- Observation: the root guide contained a user-specific absolute path, a literal shared development password, a malformed heading, and a stale ownership pointer for extraction model constants.
  Evidence: the old local-run block used a user path and literal password; the final heading was malformed; model constants are defined by `core/extraction_contract.py`, not `gemini_transport.py`.
- Observation: the full deterministic command currently reaches browser E2E in this environment and fails in an existing Create COI preview test unrelated to the documentation refactor.
  Evidence: `tests/e2e/test_coi_create.py::test_preview_generates_after_policy_and_holder_selected[chromium]` cannot find `.coi-ready-banner`; the non-E2E suite passes 861 tests with 8 skips. A rate-limiter failure from the same full run passed immediately when rerun alone, indicating a flaky interaction rather than a documentation regression.

## Decision Log

- Decision: Keep mandatory policy inline in both root guides instead of making `CLAUDE.md` only redirect to `AGENTS.md`.
  Rationale: safety, production, extraction-integrity, and authorization rules must be available before an agent decides which linked document to read.
  Date/Author: 2026-07-16 / Claude
- Decision: Use one `docs/CHANGE_IMPACT.md` rather than a directory of subsystem files or a generated manifest.
  Rationale: progressive disclosure is needed, but independent ownership and scale do not yet justify more machinery or fragmentation.
  Date/Author: 2026-07-16 / Claude
- Decision: Add narrow documentation-contract tests rather than testing every impact relationship.
  Rationale: parity, required links, plan indexing, and unsafe root content are objective; semantic dependency completeness still requires code search and human judgment.
  Date/Author: 2026-07-16 / Claude

## Outcomes & Retrospective

The root guides were reduced from 259 lines to 79 lines each and now differ only in their audience sentence. Mandatory production, data-integrity, extraction, architecture, security, lifecycle, verification, and ExecPlan rules remain inline. Detailed navigation now belongs to `docs/README.md`, cross-module guidance to `docs/CHANGE_IMPACT.md`, test selection to `docs/TESTING.md`, and living-plan discovery to `docs/execplans/README.md`.

Current authoritative references were rewired without rewriting historical handoffs or completed plan records. New documentation-contract tests pass (4 tests), architecture/application/runtime focused checks pass (50 tests), and the non-E2E deterministic suite passes (861 passed, 8 skipped). The exact full command still fails in the existing Create COI browser preview test; that failure is outside this documentation-only change and remains the only unresolved closure gate.

## Context and Orientation

`AGENTS.md` is the established cross-tool guide referenced by `README.md` and domain documents. `CLAUDE.md` was added later for Claude-specific loading and mirrors the same substance. The root files currently contain four distinct kinds of information: rules that must always be visible, links that route readers to domain documents, a volatile file dependency matrix, and platform-specific commands. The first category remains inline. The other categories move to `docs/README.md`, `docs/CHANGE_IMPACT.md`, and `docs/TESTING.md`.

Architecture boundaries are partially enforced in `tests/test_architecture_boundaries.py`, but there is no current check that the root guides stay synchronized or that every living ExecPlan is indexed. A new `tests/test_documentation_contracts.py` will cover those objective contracts without duplicating architecture tests.

The working tree already contains unrelated migration changes, including edits to both root guides and current web documentation. Every edit must preserve those changes; file-scoped diffs are required before and after modification.

## Plan of Work

First create the three destination documents and this living plan so information has a durable home before it is removed from root context. Build `docs/README.md` as the task-oriented documentation and architecture index. Build `docs/CHANGE_IMPACT.md` by grouping and pruning the current change matrix while retaining non-obvious semantic dependencies and the newly added COI coverage-override relationships. Build `docs/TESTING.md` from commands already documented in the root guide, `README.md`, `docs/EXTRACTION.md`, and `docs/RUNBOOK_WEB.md`, replacing machine-specific paths and literal credentials with placeholders.

Then replace `AGENTS.md` and `CLAUDE.md` with concise, substantively identical guides. Preserve branch and deployment safety, secrets, immutable migrations, the backfill gate, extraction truth and canonical limits, service and presentation boundaries, minimal JavaScript, mutation security, integration boundaries, no-op re-extraction, application promotion, verification obligations, and the ExecPlan trigger. Route detailed reading through a small task-based table.

Update `docs/execplans/README.md` to list every living plan, including this plan. Rewire only current authoritative documents and living plans that refer to the old root module map, blast-radius table, or verification section. Historical handoffs and completed plans remain historical unless a link is genuinely broken.

Finally add documentation-contract tests, validate links and root-guide parity, run architecture-focused tests, and run the full non-live suite. Update this plan after each milestone and include concise test evidence in the retrospective.

## Concrete Steps

Work from the repository root `C:\Users\Lutfy\Projects\coi-app-tni`.

1. Inspect file-scoped diffs for every existing file before editing it.
2. Create `docs/README.md`, `docs/CHANGE_IMPACT.md`, and `docs/TESTING.md`.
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

All work is documentation and tests. Re-running tests and link validation is safe. If a rewritten root guide loses a rule, recover it from the current Git diff or `docs/CHANGE_IMPACT.md`; do not reset the working tree because unrelated changes are present. If full tests expose failures unrelated to this refactor, record the exact failures and verify the focused documentation and architecture checks independently rather than hiding the result.

## Artifacts and Notes

The initial audit found approximately 94 change-impact rows and 33 documentation-index rows in each root guide. The target is roughly 80–120 root-guide lines, but acceptance depends on clarity and policy preservation rather than an exact count.

## Interfaces and Dependencies

This change does not alter application interfaces. Its documentation contracts are:

- `AGENTS.md` and `CLAUDE.md` contain the same substantive mandatory policy.
- `docs/README.md` owns repository documentation and architecture navigation.
- `docs/CHANGE_IMPACT.md` owns detailed cross-module inspection guidance.
- `docs/TESTING.md` owns test selection and local verification commands.
- `docs/execplans/README.md` owns the living-plan index.
- `tests/test_documentation_contracts.py` enforces objective synchronization and indexing rules.

Revision note (2026-07-16): Created the plan after auditing the root guides and approved a concise progressive-disclosure structure without generation machinery.

Revision note (2026-07-16): Updated the living sections after implementation. The documentation refactor and focused verification are complete; the full-suite browser failure is recorded explicitly rather than hidden.
