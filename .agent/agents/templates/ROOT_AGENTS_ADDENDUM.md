# Root AGENTS.md Addendum — Sub-Agent Orchestration

Add this section to the branch-level `AGENTS.md`.

---

## Sub-agent orchestration

Agent role instructions live under `.agent/agents/`.
Cursor subagents live under `.cursor/agents/` (primary IDE runtime).
Pi agents/workflows live under `.pi/`. BB skills/spawn helper live under `.bb/`.

For every consequential milestone, use this sequence:

```text
Explorer
→ Migration Planner
→ explicit user approval
→ Worker
→ Tester
→ Reviewer
```

Role files:

- `.agent/agents/EXPLORER.md`
- `.agent/agents/MIGRATION_PLANNER.md`
- `.agent/agents/WORKER.md`
- `.agent/agents/TESTER.md`
- `.agent/agents/REVIEWER.md`

Shared contracts:

- `.agent/agents/contracts/HANDOFF_CONTRACT.md`
- `.agent/agents/contracts/TASK_PACKET_TEMPLATE.md`
- `.agent/agents/contracts/REVIEW_FINDING_SCHEMA.md`

Rules:

- The Worker and Reviewer must be separate agent instances.
- Schema, security, cost/latency, docs, and merge-readiness concerns are checklist items for Migration Planner and Reviewer, not separate specialist agents.
- No Worker begins before an approved task packet exists.
- No milestone merges before independent verification and review.
- Handoffs must use the shared handoff contract and contain evidence rather than hidden reasoning.
- Sub-agent instructions supplement this `AGENTS.md`; they never override it.
