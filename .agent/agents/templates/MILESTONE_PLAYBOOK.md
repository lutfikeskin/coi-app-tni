# Milestone Playbook

For Prime Agent, the parent coordinates fresh built-in RLM children for the five roles, forwards artifacts, and remains the human-facing decision point. Only Worker writes. Do not add an orchestrator, decision-only agent, or standing specialist. An exceptional specialist is strictly read-only and exists only for a concrete blocker requiring expertise absent from the five roles; any accepted edits it recommends are routed to the Worker.

## 1. Open milestone

- Update `new-extraction-pipeline`.
- Create milestone branch.
- Confirm branch-level `AGENTS.md`.
- Create or update ExecPlan.
- Record milestone state as `SCOUTING`.

## 2. Explore

Explorer returns one concise, planning-ready evidence bundle: verified paths and symbols, current behavior, test/schema inventory, commands, contradictions, and unknowns. The parent forwards it to Planner.

Gate: no material unknown blocks planning.

## 3. Plan

Migration Planner consumes the Explorer bundle, performs only packet-critical gap checks rather than a repository rescan, and creates one task packet.

Gate: objective fits one PR, rollback exists, tests are defined, authority effect is explicit, user approval recorded.

## 4. Implement

One Worker is the sole writer in one assigned worktree and implements only the approved packet. Worker runs only packet-focused checks.

Gate: code, focused tests, telemetry, docs, and migrations are complete within packet scope.

## 5. Verify

Tester independently repeats focused verification and runs exactly one deterministic full suite in the normal cycle.

Gate: failures are resolved or explicitly classified and the concise transcript is forwarded to Reviewer.

## 6. Review

Reviewer performs adversarial read-only review from the diff and forwarded evidence, including schema, security, cost/latency, docs, authority, and merge-readiness checklist items that apply. Reviewer does not duplicate the deterministic suite.

Gate: no unresolved BLOCKER or HIGH findings.

## 7. Fix

Human accepts or rejects findings. The parent routes one bounded accepted implementation, test, documentation, or repair set to the same Worker. Tester then performs targeted re-verification and Reviewer reconsiders the findings; do not automatically repeat the full suite.

This is the only remediation cycle. Further unresolved findings return to the user rather than looping agents.

## 8. Integration

Human decides merge into `new-extraction-pipeline` using Reviewer verdict plus focused/deterministic/migration evidence, flags, authority, docs, and rollback.

Gate: merge-ready into `new-extraction-pipeline`.

## 9. Shadow evaluation

Run the integrated capability on approved segments. Record accuracy, evidence, latency, cost, review, and conflict results.

## 10. Reconcile and close

Update ExecPlan outcomes, decision log, documentation, and next milestone. Keep concise handoffs between reconciliations. Periodically or in batches, reconcile the NEP status ledger from verified Git ancestry; do not require a separate closeout pull request for every milestone.

## Milestone completion record

```yaml
milestone:
  id:
  branch:
  merged_commit:
  objective:
  authority:
  feature_flags:
  schema_revision:
verification:
  deterministic:
  focused:
  migration:
  accuracy:
  browser:
  security:
  performance:
outcome:
  status:
  remaining_risks:
  rollback:
  next_milestone:
```
