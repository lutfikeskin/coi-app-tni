# Optimize the five-role workflow for Prime Agent

This ExecPlan is a living document. Maintain it according to `.agent/PLANS.md`, including `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` whenever work advances.

## Purpose / Big Picture

This work makes the repository's existing Explorer, Migration Planner, Worker, Tester, and Reviewer system efficient and unambiguous when Prime Agent executes it. A user will be able to approve one bounded packet and receive one evidence-forward implementation flow with a single writer, one full deterministic test run, an independent review, and no redundant agents or milestone-closeout bureaucracy. The change is governance-only: application behavior, extraction authority, data, migrations, deployment, and runtime configuration remain unchanged.

## Progress

- [x] (2026-08-09 06:56Z) Read `AGENTS.md`, `.agent/PLANS.md`, the canonical five-role instructions, handoff/task contracts, milestone playbook, docs indexes, `docs/DEVELOPMENT.md`, and `.pi/settings.json`.
- [x] (2026-08-09 06:56Z) Record the user's approval of the orchestration recommendations, exact model routes with parent fallback, and persistence choice B.
- [x] (2026-08-09 06:56Z) Create the approved task packet and this living ExecPlan; add this plan to the active-plan index once.
- [x] (2026-08-09 07:04Z) Implement the packet's bounded canonical governance edits, preserving `.pi/settings.json` and all product files.
- [x] (2026-08-09 07:04Z) Run focused documentation validation and inspect the complete scoped diff: `16 passed`; `git diff --check` clean; only allowed governance paths changed.
- [x] (2026-08-09 07:04Z) Update this plan and packet with evidence and the Worker fallback disclosure; the evidence update landed in `2536189` after implementation commit `329ac74`.
- [x] (2026-08-09 remediation) Complete the sole approved remediation cycle: remove every non-Worker writing exception, route accepted implementation/test/docs/repair edits to Worker, and correct rollback coverage for the full implementation change set. Focused documentation validation passed (`16 passed, 1 warning in 0.11s`); `git diff --check` passed; the scoped diff contains only packet-allowed governance files; `.pi/settings.json` remains unchanged.

## Surprises & Discoveries

- Observation: The desired model routes already appear in `.agent/agents/README.md` and Pi wrappers, but the canonical workflow does not map Prime Agent's built-in RLM execution or define fallback disclosure.
  Evidence: `.agent/agents/README.md` labels routes for Cursor and Pi; `.pi/settings.json` disables Pi built-ins only.
- Observation: The current task packet template asks both focused and deterministic suite verification without assigning ownership, while the milestone completion gate can cause repeated full-suite execution.
  Evidence: `.agent/agents/contracts/TASK_PACKET_TEMPLATE.md` lists both commands and `AGENTS.md` currently requires the deterministic suite before completion.
- Observation: The existing workflow already rejects a sixth orchestrator and folds specialist concerns into checklists, so the optimized design should clarify and streamline rather than replace the five-role system.
  Evidence: `AGENTS.md` and `.agent/agents/REVIEWER.md` define the five-role sequence and checklist coverage.
- Observation: The approved Worker route was unavailable in Prime model discovery during implementation.
  Evidence: Worker requested Luna/xhigh and actually ran on the parent model Sol; the fallback is disclosed in this plan and the packet handoff as required.
- Observation: Reviewer found writing exceptions that contradicted the nominal single-Worker contract and rollback prose that named only one of multiple implementation commits.
  Evidence: pre-remediation `AGENTS.md`, `MIGRATION_PLANNER.md`, `TESTER.md`, and specialist prose allowed later writing; branch history contains implementation `329ac74` and evidence `2536189`. The remediation removes those exceptions and defines reverse-order rollback over the complete history-derived implementation set.

## Decision Log

- Decision: Use Prime Agent's built-in RLM child mechanism as the execution mapping; do not create Prime-specific wrapper files.
  Rationale: The canonical role files already contain repository policy, and thin runtime duplication would add drift without improving product behavior.
  Date/Author: 2026-08-09 / user-approved recommendation recorded by Migration Planner.
- Decision: The parent coordinates; one Worker is the sole editing agent in one assigned worktree; all other roles are read-only.
  Rationale: A single writer prevents conflicts while preserving independent verification and review.
  Date/Author: 2026-08-09 / user-approved recommendation.
- Decision: Explorer evidence flows directly into Planner; Worker runs focused checks; Tester runs focused checks plus exactly one deterministic full suite; Reviewer consumes that evidence without repeating the suite.
  Rationale: This removes the largest duplicate discovery and validation costs while retaining independent evidence.
  Date/Author: 2026-08-09 / user-approved recommendation.
- Decision: Keep specialist concerns inside Planner and Reviewer checklists unless a concrete blocker requires a temporary specialist; prohibit agents whose only job is to make a decision.
  Rationale: Decisions remain with the user/parent, and routine specialists would duplicate the five roles.
  Date/Author: 2026-08-09 / user-approved recommendation.
- Decision: Allow one bounded remediation cycle, then escalate unresolved findings to the user.
  Rationale: One loop handles ordinary defects without unbounded agent churn.
  Date/Author: 2026-08-09 / user-approved recommendation.
- Decision: Reconcile the NEP status ledger periodically or in batches from verified ancestry rather than creating a closeout pull request at every milestone.
  Rationale: The ledger remains accurate without turning every milestone boundary into duplicated administrative work.
  Date/Author: 2026-08-09 / user-approved recommendation.
- Decision: Route Explorer to Luna/medium, Planner to Sol/high, Worker to Luna/xhigh, Tester to Luna/high, and Reviewer to Terra/high. If unavailable, use the parent model and disclose requested route, actual route, affected role, and reason.
  Rationale: This is the approved cost/capability balance and makes degradation observable.
  Date/Author: 2026-08-09 / user-approved recommendation.
- Decision: Persistence choice B means repository validation precedes any project-qualified global `/refine` persistence.
  Rationale: Repository evidence must establish correctness before external continual-harness state is changed, and the refinement must not leak project-specific policy into unrelated repositories.
  Date/Author: 2026-08-09 / user-approved recommendation.

## Outcomes & Retrospective

The approved lean five-role Prime Agent contract is implemented across the canonical governance files. It now makes native RLM coordination, exact model routes and fallback reporting, one-writer isolation, artifact forwarding, validation ownership, one remediation cycle, exceptional read-only specialists, batched ancestry reconciliation, and concise handoffs explicit. Worker fallback was Luna/xhigh → Sol because the requested route was unavailable to Prime model discovery.

Initial focused validation passed with `16 passed` and one unrelated third-party deprecation warning. Remediation validation separately passed with `16 passed, 1 warning in 0.11s`; `git diff --check` passed, the diff stayed inside the packet allowlist, and `.pi/settings.json` remained untouched. No product behavior, runtime configuration, tests, migrations, authority, flags, schema, provider calls, security boundaries, or data changed. Rollback reverts the full orchestration implementation change set in reverse chronological order, including governance, evidence, and remediation commits discovered from branch history. Persistence choice B permits a later project-qualified global refinement only after this repository validation; no global refinement was performed by this Worker.

## Context and Orientation

`AGENTS.md` is the repository's authoritative agent guide. `.agent/agents/` holds canonical supplemental instructions for the five roles. Explorer performs read-only reconnaissance; Migration Planner turns that evidence into an approved bounded packet; Worker is the only role that edits; Tester independently validates; Reviewer performs a final read-only adversarial assessment. `.agent/agents/contracts/HANDOFF_CONTRACT.md` defines evidence passed between roles, and `.agent/agents/contracts/TASK_PACKET_TEMPLATE.md` defines work before editing. `.agent/agents/templates/MILESTONE_PLAYBOOK.md` describes sequencing.

Prime Agent's built-in RLM mechanism means the parent agent creates and coordinates child agent sessions natively. It does not mean Pi's project subagent facility. `.pi/settings.json` contains `disableBuiltins: true`, which applies only to Pi and must remain unchanged; it neither disables nor configures Prime Agent RLM children.

The NEP status ledger at `docs/architecture/nep_status_ledger.md` remains the sole authority for integration status. This plan changes only how often verified status is reconciled: periodically or in a batch, not automatically through a separate closeout pull request for every milestone. Living ExecPlans and concise handoffs retain evidence between reconciliations.

## Plan of Work

Implement only `.agent/task_packets/optimize_project_subagent_orchestration.md`. In `AGENTS.md` and `.agent/agents/README.md`, add the Prime RLM mapping, model table, fallback disclosure, single-writer rule, and lean sequence. Align each role file with its unique responsibility: Explorer returns a planning-ready evidence bundle; Planner trusts it and only gap-checks; Worker edits and runs focused tests; Tester owns the one full suite; Reviewer relies on Tester evidence. Update the handoff contract to require concise artifact and fallback fields without copying whole plans. Update the task packet template to assign focused checks to Worker and the deterministic suite to Tester. Update the milestone playbook and root addendum template with one remediation limit and batched ledger reconciliation.

The exact allowed paths are `AGENTS.md`, `.agent/agents/README.md`, the five canonical role files, `.agent/agents/contracts/HANDOFF_CONTRACT.md`, `.agent/agents/contracts/TASK_PACKET_TEMPLATE.md`, `.agent/agents/templates/MILESTONE_PLAYBOOK.md`, `.agent/agents/templates/ROOT_AGENTS_ADDENDUM.md`, this ExecPlan, and its task packet. `docs/execplans/README.md` already contains the only index entry and is not part of the implementation edit. All product code, tests, Alembic migrations, product documentation, runtime configuration, and runtime wrappers are out of scope. In particular, do not edit `.pi/settings.json`.

After edits, update the living sections with actual evidence and run the documentation contract test. Inspect `git diff --check`, `git diff --name-only`, and the substantive diff. If all repository checks pass, the user-approved project-qualified global `/refine` action may occur outside Git. It must be scoped to `lutfikeskin/coi-app-tni` and preserve the model-fallback disclosure rule.

## Concrete Steps

Work from the repository root on `chore/optimize-agent-orchestration`, whose approved base is `new-extraction-pipeline`.

    git status --short --branch
    git merge-base --is-ancestor new-extraction-pipeline HEAD

Read the packet and allowed canonical files, make the bounded prose changes, then run:

    pytest tests/test_documentation_contracts.py -v
    git diff --check
    git diff --name-only

The test command must exit zero. The diff check must print nothing. The name-only output must be a subset of the exact allowed paths in the packet, with no `.pi/settings.json`, application, test, migration, or deployment file. Update this plan with the observed test count and commit identifier before closeout.

## Validation and Acceptance

Acceptance is observable in the canonical documents: they name Prime Agent RLM as the role-spawning mechanism; list the five exact model/reasoning routes and fallback report; enforce one editing Worker/worktree; require Explorer artifact reuse by Planner; allocate focused tests to Worker and one deterministic suite to Tester; prohibit Reviewer duplication of that suite; fold ordinary specialists into checklists; prohibit decision-only agents; cap remediation at one cycle; and use periodic/batched ledger reconciliation. `.pi/settings.json` must be byte-for-byte unchanged and its Pi-only scope must be explained.

Run `pytest tests/test_documentation_contracts.py -v` and expect all documentation contract tests to pass. Run `git diff --check` and expect no output. Verify `git diff --name-only` against the packet's allowlist. Because this changes governance prose only, do not run application workflows, provider-backed accuracy, migrations, or the full deterministic product suite during planning. The later Tester owns the single deterministic full-suite run specified by the optimized protocol if closure policy requires it; the packet's focused documentation test is the required implementation check.

## Idempotence and Recovery

The edits are documentation-only and safe to repeat. If a prose edit conflicts with repository evidence, stop and record the conflict here rather than expanding scope. Before merge, restore allowed files from the branch base. After commit or merge, identify the full orchestration implementation change set that follows the planning commit, through branch tip and revert every commit in reverse chronological order. No product, data, schema, flag, or deployment rollback exists. If a post-validation global refinement is later found incorrect, remove or supersede it separately; reverting Git does not automatically remove continual-harness state.

## Artifacts and Notes

The approved implementation packet is `.agent/task_packets/optimize_project_subagent_orchestration.md`. The current planning baseline is commit `c80f3acd56aaee463c3635adea47806e297b9eb5`. Planning validation on 2026-08-09 observed `16 passed` from `pytest tests/test_documentation_contracts.py -v`; `git diff --check` passed. Implementation validation at 2026-08-09 07:04Z separately observed `16 passed, 1 warning in 0.11s`; `git diff --check` produced no output; scoped names were limited to the packet allowlist; and `.pi/settings.json` had no diff. Worker routing fell back from requested Luna/xhigh to actual Sol because Luna/xhigh was unavailable to Prime model discovery. The known pre-remediation implementation change set is `329ac74` (`docs: optimize Prime Agent role orchestration`) followed by `2536189` (`docs: record orchestration implementation evidence`). The remediation commit is part of the same change set and is identified from branch history after creation, avoiding a self-referential or incomplete hardcoded future hash.

## Interfaces and Dependencies

No application interface, Python API, database schema, feature flag, provider, dependency, or runtime configuration changes. The only operational interface is prose consumed by the parent and five child roles. Prime Agent uses native RLM child creation and messaging supplied by its host; the repository adds no wrapper or dependency. Pi continues to use its existing wrappers and `.pi/settings.json` behavior independently.

Revision note (2026-08-09): Initial approved planning version created to capture the complete Prime Agent orchestration recommendation, exact allowlist, validation, rollback, model fallback, and post-validation persistence choice B before implementation.

Revision note (2026-08-09 07:04Z): Worker implementation completed in `329ac74` with focused validation and explicit Luna/xhigh-to-Sol fallback disclosure; no product or runtime files changed.

Revision note (2026-08-09 remediation): The sole approved remediation cycle makes Explorer, Planner, Tester, Reviewer, and exceptional specialists strictly read-only, routes every accepted repository edit to Worker, and corrects rollback to cover the complete implementation change set in reverse chronological order. Worker again used approved fallback Sol because requested Luna/xhigh was unavailable.
