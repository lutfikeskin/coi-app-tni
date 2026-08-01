# Project extraction subagents

The role files in this directory are the project source of truth for the
Pi subagent definitions under `.pi/agents/`. The Pi definitions are thin
runtime wrappers so that the role instructions, handoff contract, review
schema, and milestone templates remain aligned in one place.

## Shared materials

- `contracts/HANDOFF_CONTRACT.md` — evidence-based handoffs.
- `contracts/TASK_PACKET_TEMPLATE.md` — implementation packet required before
  a Worker starts.
- `contracts/REVIEW_FINDING_SCHEMA.md` — independent review findings.
- `templates/MILESTONE_PLAYBOOK.md` — milestone sequencing and gates.
- `templates/ROOT_AGENTS_ADDENDUM.md` — root instruction addendum.

The root `AGENTS.md` remains authoritative over every role file. Builtin Pi
subagents are disabled for this project in `.pi/settings.json`.

## Runtime names

Pi exposes the roles with these project-local names:

| Role file | Pi agent |
| --- | --- |
| `ORCHESTRATOR.md` | `orchestrator` |
| `SCOUT.md` | `scout` |
| `PLANNER.md` | `planner` |
| `WORKER.md` | `worker` |
| `TEST_ENGINEER.md` | `test-engineer` |
| `DATABASE_MIGRATION_SPECIALIST.md` | `database-migration-specialist` |
| `REVIEWER.md` | `reviewer` |
| `SECURITY_REVIEWER.md` | `security-reviewer` |
| `PERFORMANCE_COST_ANALYST.md` | `performance-cost-analyst` |
| `DOCUMENTATION_STEWARD.md` | `documentation-steward` |
| `INTEGRATION_RELEASE_MANAGER.md` | `integration-release-manager` |
