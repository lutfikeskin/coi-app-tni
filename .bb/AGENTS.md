# BB workspace instructions — extraction agents

This repository uses a fixed five-role extraction-migration workflow.

Canonical role docs: `.agent/agents/`
Cursor wrappers: `.cursor/agents/`
Pi wrappers + workflows: `.pi/agents/`, `.pi/workflows/`
BB skills: `.bb/skills/`
BB workflows: `.bb/workflows/`

## Roles

| Role | BB skill | Default provider/model (Cursor ACP) |
| --- | --- | --- |
| Explorer | `/explorer` | `acp-cursor` / `composer-2.5` (medium; not fast) |
| Migration Planner | `/migration-planner` | `acp-cursor` / `cursor-grok-4.5-medium` (high; not fast) |
| Worker | `/worker` | `acp-cursor` / `cursor-grok-4.5-medium` (high; worktree; not fast) |
| Tester | `/tester` | `acp-cursor` / `composer-2.5` (medium; not fast) |
| Reviewer | `/reviewer` | `acp-cursor` / `cursor-grok-4.5-medium` (high; not fast) |

## Natural workflow

Prefer BB Workflows (plugin `workflows` must be enabled):

```bash
bb workflows run --name extraction-milestone-plan --args '{"milestone":"<id-or-question>"}'
# then AskUserQuestion: Approve / Request changes / Block
bb workflows run --name extraction-milestone-implement --args '{"task_packet_path":"<path>","approval_record_path":"<path>"}'
```

Workflow sources:

- `.bb/workflows/extraction-milestone-plan.js` — Explorer → Migration Planner
- `.bb/workflows/extraction-milestone-implement.js` — Worker → Tester → Reviewer

Skill entrypoint: `/extraction-milestone-workflow`.

Do not start Worker until approval is chosen and recorded
(`task_packet_path` + `approval_record_path`).

Requires plugins: `workflows`, `ask-user-question`.

Manual fallback:

```bash
.bb/scripts/spawn-extraction-role.sh <role> --task "<bounded task>"
bb thread wait <child-id> --status idle
bb thread output <child-id>
```

Do not merge, promote new-runtime authority, or start the next milestone from
these roles. Root `AGENTS.md` remains authoritative.
