# Root AGENTS.md Addendum — Sub-Agent Orchestration

Add this section to the branch-level `AGENTS.md`.

---

## Sub-agent orchestration

Agent role instructions live under `.agent/agents/`.
Cursor subagents live under `.cursor/agents/` (primary IDE runtime).
Pi agents/workflows live under `.pi/`. BB skills/spawn helper live under `.bb/`. Prime Agent uses parent-coordinated built-in RLM children; no repository wrapper is added. Pi's `.pi/settings.json` `disableBuiltins: true` is Pi-only and does not configure Prime RLM.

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

- The parent forwards concise artifacts between fresh role children; it does not create an orchestrator or decision-only agent.
- Explorer, Planner, Tester, and Reviewer are strictly read-only and never receive writing exceptions. One Worker is the sole writer in one worktree, all accepted repository edits are routed to that Worker, and Worker and Reviewer must be separate instances.
- Explorer supplies verified planning evidence; Planner gap-checks it instead of rescanning.
- Schema, security, cost/latency, docs, and merge-readiness concerns are Planner/Reviewer checklist items, not standing specialists. A specialist is exceptional and strictly read-only; any accepted edits it recommends are routed to the Worker.
- Worker runs packet-focused checks. Tester owns one deterministic suite. Reviewer uses its transcript and never duplicates that suite.
- Permit one bounded remediation cycle only; further unresolved findings return to the user.
- Reconcile the status ledger periodically or in batches from verified Git ancestry, not through per-milestone closeout pull requests.
- No Worker begins before an approved task packet exists.
- No milestone merges before independent verification and review.
- Handoffs must be concise, forward evidence rather than hidden reasoning, and disclose affected role, requested route, actual fallback, and reason when model routing falls back.
- Prime routes are Explorer Luna/medium, Planner Sol/high, Worker Luna/xhigh, Tester Luna/high, and Reviewer Terra/high; an unavailable route falls back to the parent model.
- Sub-agent instructions supplement this `AGENTS.md`; they never override it.
