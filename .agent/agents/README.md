# Project extraction subagents

Canonical role instructions for the insurance document-intelligence migration.

Runtime wrappers (same five roles):

| Runtime | Location |
| --- | --- |
| Cursor | `.cursor/agents/` + `.cursor/skills/extraction-milestone-workflow` |
| Pi | `.pi/agents/` + `.pi/workflows/` + `.pi/skills/` |
| BB | `.bb/skills/` + `.bb/scripts/spawn-extraction-role.sh` + `.bb/AGENTS.md` |

## Roles

| Role file | Runtime name | Cursor ACP model | Pi model |
| --- | --- | --- | --- |
| `EXPLORER.md` | `explorer` | `composer-2.5` (medium; not fast) | `openai-codex/gpt-5.6-luna` (medium) |
| `MIGRATION_PLANNER.md` | `migration-planner` | `cursor-grok-4.5-medium` (high; not fast) | `openai-codex/gpt-5.6-sol` (high) |
| `WORKER.md` | `worker` | `cursor-grok-4.5-medium` (high; not fast) | `openai-codex/gpt-5.6-luna` (xhigh) |
| `TESTER.md` | `tester` | `composer-2.5` (medium; not fast) | `openai-codex/gpt-5.6-luna` (high) |
| `REVIEWER.md` | `reviewer` | `cursor-grok-4.5-medium` (high; not fast) | `openai-codex/gpt-5.6-terra` (high) |

## Workflow

```text
Explorer
  → Migration Planner
  → explicit user approval
  → Worker
  → Tester
  → Reviewer
```

| Runtime | Plan | Implement |
| --- | --- | --- |
| Cursor | Task `explorer` then `migration-planner` | Task `worker` → `tester` → `reviewer` |
| Pi | `/extraction-milestone-plan <milestone>` | `/extraction-milestone-implement …` |
| BB | `bb workflows run --name extraction-milestone-plan` then AskUserQuestion | `bb workflows run --name extraction-milestone-implement` |

Root `AGENTS.md` remains authoritative. Role files supplement it and may not
override repository, architecture, database, security, testing, or branch rules.

Builtin Pi subagents are disabled for this project in `.pi/settings.json`.

## Shared materials

- `contracts/HANDOFF_CONTRACT.md` — evidence-based handoffs
- `contracts/TASK_PACKET_TEMPLATE.md` — required before Worker starts
- `contracts/REVIEW_FINDING_SCHEMA.md` — independent review findings
- `templates/MILESTONE_PLAYBOOK.md` — milestone sequencing and gates
- `templates/ROOT_AGENTS_ADDENDUM.md` — short addendum for root instructions
