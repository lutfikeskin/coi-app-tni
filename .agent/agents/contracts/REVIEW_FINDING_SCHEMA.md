# Review Finding Schema

Use one record per independent finding.

```yaml
finding:
  id: "REV-001"
  severity: "BLOCKER|HIGH|MEDIUM|LOW|QUESTION"
  title:
  category: "correctness|architecture|database|security|testing|performance|documentation|operations"
  status: "open|accepted|rejected|fixed|deferred"
  evidence:
    files:
      - path:
        lines:
    commands: []
    tests: []
  violated_requirement:
  impact:
  scenario:
  recommendation:
  blocks_merge: true
  owner: "worker|planner|database|security|documentation|orchestrator"
```

## Quality rules

A valid finding:

- identifies concrete evidence;
- connects evidence to a requirement;
- explains impact;
- proposes a bounded correction;
- distinguishes confirmed defect from question.

An invalid finding:

- is only a stylistic preference;
- assumes undocumented requirements;
- has no reproduction or code evidence;
- restates the task packet without showing a violation;
- inflates severity without impact.
