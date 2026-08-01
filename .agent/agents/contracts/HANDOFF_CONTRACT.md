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
  role: "scout|planner|worker|test_engineer|reviewer|specialist|integrator"
  status: "complete|changes_required|blocked"
  timestamp: "<ISO-8601>"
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
rollback:
next_recommended_action:
```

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
- recommendations without a concrete next action.
