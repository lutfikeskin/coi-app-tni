# Milestone Playbook

## 1. Open milestone

- Update `new-extraction-pipeline`.
- Create milestone branch.
- Confirm branch-level `AGENTS.md`.
- Create or update ExecPlan.
- Record milestone state as `SCOUTING`.

## 2. Explore

Explorer returns repository map, current behavior, test inventory, schema inventory, contradictions, and unknowns.

Gate: no material unknown blocks planning.

## 3. Plan

Migration Planner creates one task packet.

Gate: objective fits one PR, rollback exists, tests are defined, authority effect is explicit, user approval recorded.

## 4. Implement

Worker implements only the approved packet.

Gate: code, tests, telemetry, docs, and migrations are complete within packet scope.

## 5. Verify

Tester independently runs focused and deterministic verification.

Gate: failures are resolved or explicitly classified.

## 6. Review

Reviewer performs adversarial read-only review, including schema, security, cost/latency, docs, authority, and merge-readiness checklist items that apply.

Gate: no unresolved BLOCKER or HIGH findings.

## 7. Fix

Human accepts or rejects findings. Worker fixes only accepted findings after further direction.

Repeat verification and review as required.

## 8. Integration

Human decides merge into `new-extraction-pipeline` using Reviewer verdict plus focused/deterministic/migration evidence, flags, authority, docs, and rollback.

Gate: merge-ready into `new-extraction-pipeline`.

## 9. Shadow evaluation

Run the integrated capability on approved segments. Record accuracy, evidence, latency, cost, review, and conflict results.

## 10. Close

Update ExecPlan outcomes, decision log, documentation, and next milestone.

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
