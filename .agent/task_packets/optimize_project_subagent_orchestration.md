# Task Packet — Optimize Project Subagent Orchestration

Status: **IMPLEMENTED (2026-08-09)**

## Task identity

- Milestone: Prime Agent orchestration optimization
- Task: Tighten the existing Explorer → Migration Planner → Worker → Tester → Reviewer protocol without changing product runtime
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline`
- Milestone branch: `chore/optimize-agent-orchestration`
- Authority effect: `none`
- Approval: the user approved the complete orchestration recommendation, model routing with parent-model fallback, and persistence choice B on 2026-08-09

## Objective

Document one lean Prime Agent execution path for the repository's existing five roles. Prime Agent must use its built-in RLM child-agent mechanism rather than new runtime wrappers; one Worker is the only editing agent in one worktree; evidence flows forward without repeated discovery or repeated full-suite runs; and at most one bounded remediation pass occurs before returning control to the user.

## Required reading

Read `AGENTS.md`, `.agent/PLANS.md`, `.agent/agents/README.md`, all five canonical role files, `.agent/agents/contracts/HANDOFF_CONTRACT.md`, `.agent/agents/contracts/TASK_PACKET_TEMPLATE.md`, `.agent/agents/templates/MILESTONE_PLAYBOOK.md`, `docs/DEVELOPMENT.md`, and the active ExecPlan at `docs/execplans/optimize_project_subagent_orchestration.md`.

## Implementation steps

1. Add a compact Prime Agent mapping to `AGENTS.md` and `.agent/agents/README.md`: the parent coordinates built-in RLM children for the five canonical roles, passes prior artifacts forward, and never creates an extra orchestrator, decision-only agent, or standing specialist.
2. Align the canonical role files and shared contracts so Explorer supplies a concise evidence bundle that Planner consumes without rescanning; Worker runs only packet-focused checks; Tester independently runs the focused checks plus exactly one deterministic full suite; Reviewer inspects that evidence and does not repeat the full suite.
3. State that schema, security, cost/latency, documentation, and merge-readiness specialists remain folded into Planner/Reviewer checklists. A specialist may be spawned only for a concrete blocker requiring expertise absent from the five roles and must remain strictly read-only; every accepted edit it recommends is routed to the Worker.
4. Define one remediation cycle: after Tester/Reviewer findings, the parent may return one bounded accepted fix set to the same Worker, then obtain targeted Tester verification and Reviewer reconsideration. Further unresolved findings go to the user rather than looping agents.
5. Replace milestone-by-milestone closeout/ledger pull-request expectations with periodic or batched status-ledger reconciliation based on verified Git ancestry. Keep implementation evidence in the living ExecPlan and concise handoffs between reconciliations.
6. Record the approved model routes and fallback reporting: Explorer Luna/medium, Migration Planner Sol/high, Worker Luna/xhigh, Tester Luna/high, Reviewer Terra/high. If a requested model or reasoning level is unavailable, use the parent model and identify the affected role, requested route, actual fallback, and reason in the next handoff/status report.
7. Preserve `.pi/settings.json` exactly. Explain in canonical prose that its `disableBuiltins: true` setting controls Pi only and does not disable or configure Prime Agent built-in RLM children.
8. Keep this packet and its living ExecPlan current, then run the documentation contract test and diff check.

## Scope

Only these repository files may change during implementation:

- `AGENTS.md`
- `.agent/agents/README.md`
- `.agent/agents/EXPLORER.md`
- `.agent/agents/MIGRATION_PLANNER.md`
- `.agent/agents/WORKER.md`
- `.agent/agents/TESTER.md`
- `.agent/agents/REVIEWER.md`
- `.agent/agents/contracts/HANDOFF_CONTRACT.md`
- `.agent/agents/contracts/TASK_PACKET_TEMPLATE.md`
- `.agent/agents/templates/MILESTONE_PLAYBOOK.md`
- `.agent/agents/templates/ROOT_AGENTS_ADDENDUM.md`
- `.agent/task_packets/optimize_project_subagent_orchestration.md`
- `docs/execplans/optimize_project_subagent_orchestration.md`

`docs/execplans/README.md` is already indexed by this planning commit and must not receive a duplicate entry. No application, test, migration, deployment, provider, or product documentation file is allowed.

## Required orchestration contract

The parent remains the coordinator and human-facing decision point. It spawns one fresh RLM child per role when separation is needed and passes each concise artifact to the next role. Only Worker receives write permission and only in the assigned worktree. Explorer, Planner, Tester, and Reviewer remain read-only. Explorer's verified paths, symbols, commands, contradictions, and unknowns are authoritative planning inputs, so Planner performs only gap checks rather than a repository rescan. No agent exists merely to make a decision; the parent or user makes approvals and merge decisions.

Worker runs only focused checks named by the packet. Tester runs those focused checks and one full deterministic suite, `pytest tests/ -v --ignore=tests/test_accuracy.py`, once per normal cycle. Reviewer uses the Tester's transcript and may run cheap read-only inspections or a narrowly missing check, but never duplicates the deterministic suite. The single remediation cycle permits targeted re-verification rather than a second automatic full suite unless the user explicitly authorizes it.

Handoffs stay concise: objective/status, material evidence, files or symbols, commands/outcomes, blockers/risks, fallback disclosure, and next action. They do not repeat role instructions, entire plans, or hidden reasoning.

## Checklist coverage

- Schema: none; no migrations, models, tables, or persistence code.
- Security: no secrets, customer data, source text, authorization, or provider-retention behavior changes.
- Cost/latency: no product provider calls; orchestration reduces repeated scans and tests.
- Docs/ExecPlan: update only the allowed governance files and living sections.
- Authority/flags: no extraction or product authority effect and no feature-flag change.
- Rollback: revert the full orchestration implementation change set in reverse chronological order; no runtime or data rollback. The recorded pre-remediation commits are `329ac74` (governance implementation) and `2536189` (implementation evidence), and the final set also includes the remediation commit identified from branch history rather than a prematurely hardcoded hash.
- Merge evidence: documentation contract test, `git diff --check`, scoped diff, and clean status after commit.

## Persistence choice B

The approved persistence choice is **B**: land and validate the repository-qualified orchestration contract first, then use global `/refine` only after repository validation to retain a project-qualified Prime Agent preference for this repository. The refinement must not be performed early, must not generalize these repository-specific roles to unrelated projects, and must record any model fallback. `/refine` is external agent state, not a repository file or product change.

## Acceptance criteria

- [x] Canonical docs describe Prime Agent built-in RLM mapping, exactly one editing Worker/worktree, artifact-forwarding, no Planner rescan, and concise handoffs.
- [x] Worker owns focused tests only; Tester owns one deterministic full suite; Reviewer does not duplicate it.
- [x] Checklist specialists, no decision-only agents, one remediation cycle, and periodic/batched ledger reconciliation are explicit.
- [x] All five approved model routes and the parent-model fallback/disclosure rule are exact.
- [x] `.pi/settings.json` is unchanged and canonical docs explain its Pi-only effect.
- [x] Persistence choice B and the post-validation-only global `/refine` gate are recorded.
- [x] `pytest tests/test_documentation_contracts.py -v` passes.
- [x] `git diff --check` passes and `git diff --name-only` contains only allowed files.
- [x] No product code, tests, migrations, runtime configuration, authority, or product behavior changes.

## Worker implementation handoff

- Status: implemented in the approved worktree; governance files only.
- Model fallback: affected role **Worker**; requested route **Luna/xhigh**; actual fallback **Sol** (parent model); reason: Luna/xhigh was unavailable to Prime model discovery.
- Verification: `pytest tests/test_documentation_contracts.py -v` passed (`16 passed`, one third-party deprecation warning); `git diff --check` passed; the scoped diff contains only packet-allowed governance files; `.pi/settings.json` has no Git diff.
- Product impact: no runtime, test, migration, configuration, authority, feature-flag, security, tenant, provider, cost, or latency behavior changed.
- Next action: independent Tester/Reviewer consume this concise artifact under the documented ownership contract; persistence choice B permits only a later repository-qualified global refinement after repository validation.

## Stop conditions

Stop if implementation requires a new agent runtime, a `.pi/settings.json` edit, product/test/migration changes, a second writer/worktree, broader model-policy decisions, per-milestone ledger closeout, or more than one remediation loop. Return any such conflict to the user.

## Rollback

Before merge, restore only the allowed governance files from the branch base. After commit or merge, identify every commit in the orchestration implementation change set that follows the planning commit, through branch tip and revert that set in reverse chronological order. The known pre-remediation implementation commits are `329ac74` (`docs: optimize Prime Agent role orchestration`) followed by `2536189` (`docs: record orchestration implementation evidence`); include this remediation commit and any later implementation-evidence commit shown by branch history, so the rollback record cannot become an incomplete hardcoded list. If a post-validation project-qualified global refinement was created, remove or supersede that refinement separately. No database, feature-flag, deployment, or product rollback is required.
