# Pi extraction agents and workflows

Pi wrappers for the five extraction-migration roles, plus plan/implement workflows.

## Agents

| Agent | File | Model (Pi) |
| --- | --- | --- |
| `explorer` | [agents/explorer.md](agents/explorer.md) | `openai-codex/gpt-5.6-luna` (thinking: medium) |
| `migration-planner` | [agents/migration-planner.md](agents/migration-planner.md) | `openai-codex/gpt-5.6-sol` (thinking: high) |
| `worker` | [agents/worker.md](agents/worker.md) | `openai-codex/gpt-5.6-luna` (thinking: xhigh) |
| `tester` | [agents/tester.md](agents/tester.md) | `openai-codex/gpt-5.6-luna` (thinking: high) |
| `reviewer` | [agents/reviewer.md](agents/reviewer.md) | `openai-codex/gpt-5.6-terra` (thinking: high) |

Canonical instructions live under [`.agent/agents/`](../.agent/agents/).

## Workflows

```text
/extraction-milestone-plan <milestone>
/extraction-milestone-implement task_packet_path=<path> approval_record_path=<path>
```

Builtin Pi subagents are disabled in [settings.json](settings.json); use these
project agents only.

## Skills

Slash-friendly entry points under [skills/](skills/) mirror the agents and the
combined workflow skill.
