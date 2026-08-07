---
name: extraction-milestone-workflow
description: Run the controlled insurance document-intelligence milestone workflow. Use when the user asks to continue the extraction migration, continue the next extraction milestone, advance the extraction ExecPlan, plan M0x work, or approve/execute an extraction task packet — including Explorer, Migration Planner, Worker, Tester, or Reviewer sequences.
---

# Extraction Milestone Workflow (Pi)

Project-owned Pi agents: `.pi/agents/{explorer,migration-planner,worker,tester,reviewer}.md`

Project-owned Pi workflows:

- `.pi/workflows/extraction-milestone-plan.yaml`
- `.pi/workflows/extraction-milestone-implement.yaml`

## Natural commands

Plan (read-only Explorer → Migration Planner, then stop):

```text
/extraction-milestone-plan <milestone>
```

Implement (only after explicit approval is recorded):

```text
/extraction-milestone-implement task_packet_path=<path> approval_record_path=<path>
```

Single-role skills also exist: `/explorer`, `/migration-planner`, `/worker`,
`/tester`, `/reviewer`. Prefer the workflows when the full sequence is needed.

## Rules

- Never use the implementation workflow as a substitute for explicit approval.
- Never merge, promote authority, or begin the next milestone from either workflow.
- Canonical role docs under `.agent/agents/` remain authoritative over wrappers.
- BB equivalent: `.bb/workflows/extraction-milestone-*.js` via
  `bb workflows run --name extraction-milestone-plan|implement`, plus
  `.bb/skills/extraction-milestone-workflow`. Plan-phase approval uses the
  `ask-user-question` plugin (`AskUserQuestion` clickable form) before implement.
