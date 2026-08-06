---
name: extraction-milestone-workflow
description: Run the controlled insurance document-intelligence milestone workflow. Use when the user asks to continue the extraction migration, continue the next extraction milestone, advance the extraction ExecPlan, or approve an extraction task packet for implementation.
---

# Extraction Milestone Workflow

Project-owned Pi workflows:

- `.pi/workflows/extraction-milestone-plan.yaml`
- `.pi/workflows/extraction-milestone-implement.yaml`

Use `/extraction-milestone-plan <milestone>` for the read-only Explorer →
Migration Planner phase. Present its task packet and stop. After explicit user
approval is recorded in the active ExecPlan, use
`/extraction-milestone-implement task_packet_path=<path> approval_record_path=<path>`
for the Worker → Tester → Reviewer phase.

Never use the implementation workflow as a substitute for explicit approval,
and never merge, promote authority, or begin the next milestone from either
workflow.
