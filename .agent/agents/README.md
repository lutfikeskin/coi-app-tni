# Project extraction subagents

Canonical role instructions for the insurance document-intelligence migration. Root `AGENTS.md` remains authoritative; these files supplement it and may not override repository, architecture, database, security, testing, or branch rules.

## Runtime mapping

| Runtime | Location |
| --- | --- |
| Prime Agent | built-in RLM children coordinated by the parent; no repository wrapper |
| Cursor | `.cursor/agents/` + `.cursor/skills/extraction-milestone-workflow` |
| Pi | `.pi/agents/` + `.pi/workflows/` + `.pi/skills/` |
| BB | `.bb/skills/` + `.bb/scripts/spawn-extraction-role.sh` + `.bb/AGENTS.md` |

`.pi/settings.json` is Pi-only configuration. Its `disableBuiltins: true` setting disables Pi built-ins and does not disable or configure Prime Agent built-in RLM children.

## Roles and approved Prime routes

| Role file | Runtime name | Prime route | Cursor ACP model | Pi model |
| --- | --- | --- | --- | --- |
| `EXPLORER.md` | `explorer` | Luna / medium | `composer-2.5` (medium; not fast) | `openai-codex/gpt-5.6-luna` (medium) |
| `MIGRATION_PLANNER.md` | `migration-planner` | Sol / high | `cursor-grok-4.5-medium` (high; not fast) | `openai-codex/gpt-5.6-sol` (high) |
| `WORKER.md` | `worker` | Luna / xhigh | `cursor-grok-4.5-medium` (high; not fast) | `openai-codex/gpt-5.6-luna` (xhigh) |
| `TESTER.md` | `tester` | Luna / high | `composer-2.5` (medium; not fast) | `openai-codex/gpt-5.6-luna` (high) |
| `REVIEWER.md` | `reviewer` | Terra / high | `cursor-grok-4.5-medium` (high; not fast) | `openai-codex/gpt-5.6-terra` (high) |

If a requested Prime model or reasoning level is unavailable, use the parent model. The next handoff or status report must name the affected role, requested route, actual fallback, and reason.

## Lean workflow

```text
Explorer → Migration Planner → explicit user approval → Worker → Tester → Reviewer
```

The Prime parent is the human-facing coordinator and spawns one fresh built-in RLM child per role when separation is required. It passes each concise artifact forward and never creates an extra orchestrator, a decision-only agent, or a standing specialist. Explorer, Planner, Tester, and Reviewer are strictly read-only and may never receive a writing exception. One Worker is the sole writer in one assigned worktree; all accepted implementation, test, documentation, and repair edits are routed to that Worker.

Explorer returns verified paths, symbols, commands, contradictions, and unknowns as a planning-ready evidence bundle. Planner treats that bundle as authoritative and performs only gap checks, not a repository rescan. Worker runs the packet's focused checks. Tester independently repeats the focused checks and owns exactly one deterministic full suite per normal cycle. Reviewer uses the Tester transcript and does not duplicate the full suite.

Schema, security, cost/latency, documentation, and merge-readiness remain Planner/Reviewer checklist concerns. A specialist is exceptional: only a concrete blocker requiring expertise absent from the five roles justifies one, and it remains strictly read-only. Any accepted edits it recommends are routed to the Worker.

After findings, the parent may return one bounded accepted fix set to the same Worker, followed by targeted Tester verification and Reviewer reconsideration. Further unresolved findings return to the user; there is no second remediation loop or automatic second full suite.

Keep evidence in the living ExecPlan and concise handoffs. Reconcile the NEP status ledger periodically or in batches from verified Git ancestry instead of requiring a closeout pull request for every milestone.

## Shared materials

- `contracts/HANDOFF_CONTRACT.md` — concise evidence and artifact forwarding
- `contracts/TASK_PACKET_TEMPLATE.md` — required before Worker starts
- `contracts/REVIEW_FINDING_SCHEMA.md` — independent review findings
- `templates/MILESTONE_PLAYBOOK.md` — milestone sequencing and gates
- `templates/ROOT_AGENTS_ADDENDUM.md` — short addendum for root instructions
