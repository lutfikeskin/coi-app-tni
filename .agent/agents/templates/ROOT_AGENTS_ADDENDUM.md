# Root AGENTS.md Addendum — Sub-Agent Orchestration

Add this section to the branch-level `AGENTS.md`.

---

## Sub-agent orchestration

Agent role instructions live under `.agent/agents/`.

For every consequential milestone, use this sequence:

```text
Scout
→ Planner
→ Worker
→ Test Engineer
→ Reviewer
→ conditional specialists
→ Integration and Release Manager
```

Role files:

- `.agent/agents/ORCHESTRATOR.md`
- `.agent/agents/SCOUT.md`
- `.agent/agents/PLANNER.md`
- `.agent/agents/WORKER.md`
- `.agent/agents/TEST_ENGINEER.md`
- `.agent/agents/DATABASE_MIGRATION_SPECIALIST.md`
- `.agent/agents/REVIEWER.md`
- `.agent/agents/SECURITY_REVIEWER.md`
- `.agent/agents/PERFORMANCE_COST_ANALYST.md`
- `.agent/agents/DOCUMENTATION_STEWARD.md`
- `.agent/agents/INTEGRATION_RELEASE_MANAGER.md`

Shared contracts:

- `.agent/agents/contracts/HANDOFF_CONTRACT.md`
- `.agent/agents/contracts/TASK_PACKET_TEMPLATE.md`
- `.agent/agents/contracts/REVIEW_FINDING_SCHEMA.md`

Rules:

- The Worker and Reviewer must be separate agent instances.
- The Worker should use Luna XHigh/maximum reasoning for implementation.
- The independent Reviewer should use Sol high or maximum reasoning.
- Schema-changing work requires the Database Migration Specialist.
- Security-sensitive work requires the Security Reviewer.
- Provider/routing/caching changes require the Performance and Cost Analyst.
- Significant behavior changes require the Documentation Steward.
- No Worker begins before an approved task packet exists.
- No milestone merges before independent verification and review.
- Handoffs must use the shared handoff contract and contain evidence rather than hidden reasoning.
- Sub-agent instructions supplement this `AGENTS.md`; they never override it.
