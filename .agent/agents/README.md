# Project extraction subagents

Canonical role instructions for the insurance document-intelligence migration.
Cursor subagents under `.cursor/agents/` are the primary runtime interface.
Thin Pi wrappers under `.pi/agents/` keep Codex/Pi aligned to the same five roles.

## Roles

| Role file | Cursor / Pi name | Cursor model |
| --- | --- | --- |
| `EXPLORER.md` | `explorer` | `composer-2.5` (regular) |
| `MIGRATION_PLANNER.md` | `migration-planner` | `claude-fable-5` (regular) |
| `WORKER.md` | `worker` | `grok-4.5` (regular) |
| `TESTER.md` | `tester` | `composer-2.5` (regular) |
| `REVIEWER.md` | `reviewer` | `grok-4.5` (regular, effort high) |

## Workflow

```text
Explorer
  → Migration Planner
  → explicit user approval
  → Worker
  → Tester
  → Reviewer
```

Root `AGENTS.md` remains authoritative. Role files supplement it and may not
override repository, architecture, database, security, testing, or branch rules.

Builtin Pi subagents are disabled for this project in `.pi/settings.json`.

## Shared materials

- `contracts/HANDOFF_CONTRACT.md` — evidence-based handoffs
- `contracts/TASK_PACKET_TEMPLATE.md` — required before Worker starts
- `contracts/REVIEW_FINDING_SCHEMA.md` — independent review findings
- `templates/MILESTONE_PLAYBOOK.md` — milestone sequencing and gates
- `templates/ROOT_AGENTS_ADDENDUM.md` — short addendum for root instructions
