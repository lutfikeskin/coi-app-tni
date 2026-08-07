---
name: extraction-milestone-workflow
description: Run the controlled insurance document-intelligence milestone workflow. Use when the user asks to continue the extraction migration, continue the next extraction milestone, advance the extraction ExecPlan, or approve an extraction task packet for implementation.
---

# Extraction Milestone Workflow

Cursor is the primary IDE runtime. Project subagents live under `.cursor/agents/`.
Canonical role docs live under `.agent/agents/`.

Other runtimes for the same five roles:

- Pi: `.pi/agents/` + `/extraction-milestone-plan` / `/extraction-milestone-implement`
- BB: `.bb/skills/` + `.bb/scripts/spawn-extraction-role.sh`

## Plan phase (read-only)

1. Invoke `explorer` for the milestone or bounded question.
2. Invoke `migration-planner` with the Explorer handoff.
3. Present the task packet to the user and **stop**.
4. Record the packet and explicit approval in the active ExecPlan before any implementation.

## Implement phase (only after approval)

1. Invoke `worker` with `task_packet_path` and `approval_record_path`.
2. Invoke `tester` with the Worker handoff.
3. Invoke `reviewer` with Worker handoff + Tester report.
4. Stop. Do not merge, promote authority, or start the next milestone.

Never use the implement phase as a substitute for explicit approval.
