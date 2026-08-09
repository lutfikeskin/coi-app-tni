# Agent Handoff Contract

Every agent handoff must be structured, evidence-based, and usable without access to the prior agent’s hidden reasoning.

## Required envelope

```yaml
handoff:
  id: "<milestone>-<role>-<sequence>"
  milestone: "<milestone id>"
  repository: "lutfikeskin/coi-app-tni"
  branch: "<current branch>"
  base_branch: "new-extraction-pipeline"
  role: "explorer|migration_planner|worker|tester|reviewer"
  status: "complete|changes_required|blocked"
  timestamp: "<ISO-8601>"
  artifact_from: "<prior handoff id or none>"
objective:
  requested:
  achieved:
authority:
  before: "baseline|shadow|review_suggestion|authoritative"
  after: "baseline|shadow|review_suggestion|authoritative"
evidence:
  files: []
  symbols: []
  migrations: []
  tests: []
  commands: []
findings: []
changes:
  files_changed: []
  schema_changes: []
  feature_flags: []
verification:
  passed: []
  failed: []
  skipped: []
risks: []
blockers: []
model_fallback:
  affected_role: "<role or none>"
  requested_route: "<model/reasoning or none>"
  actual_fallback: "<model/reasoning or none>"
  reason: "<unavailable route explanation or none>"
rollback:
next_recommended_action:
```

The envelope is a concise artifact, not a form that must retain empty fields irrelevant to the task. Keep objective/status, material evidence, commands/outcomes, blockers/risks, fallback disclosure, and next action. The parent forwards it to the next role. Do not repeat role instructions or entire plans.

## Evidence requirements

A factual claim about current code should identify a file, symbol, migration, test, command, or observed result.

Use labels:

- `VERIFIED`: directly supported.
- `INFERRED`: reasoned from supporting evidence.
- `UNKNOWN`: not established.
- `CONFLICT`: sources disagree.

## Forbidden handoff content

Do not hand off:

- private chain-of-thought;
- unsupported claims that tests passed;
- raw credentials;
- customer PDF text;
- full prompts/responses containing PII;
- vague statements such as “everything looks good”;
- recommendations without a concrete next action;
- repeated role instructions or copies of entire task packets and ExecPlans.
