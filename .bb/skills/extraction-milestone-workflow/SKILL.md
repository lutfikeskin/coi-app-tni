---
name: extraction-milestone-workflow
description: Run the controlled insurance document-intelligence milestone workflow in BB. Use when the user asks to continue the extraction migration, continue the next extraction milestone, advance the extraction ExecPlan, plan M0x work, or approve/execute an extraction task packet.
---

# Extraction Milestone Workflow (BB)

Canonical roles: `.agent/agents/`.
Preferred orchestration: BB Workflows (enabled plugin).

| Workflow | Path | Command |
| --- | --- | --- |
| Plan | `.bb/workflows/extraction-milestone-plan.js` | `bb workflows run --name extraction-milestone-plan --args '{"milestone":"<id>"}'` |
| Implement | `.bb/workflows/extraction-milestone-implement.js` | `bb workflows run --name extraction-milestone-implement --args '{"task_packet_path":"<path>","approval_record_path":"<path>"}'` |

Fallback spawn helper (manual / single-role): `.bb/scripts/spawn-extraction-role.sh`.
Pi equivalents: `.pi/workflows/extraction-milestone-*.yaml`.

Root `AGENTS.md` is authoritative. Do not merge, promote new-runtime authority, or begin the next milestone from this skill.

Requires:

- `workflows` plugin enabled
- `ask-user-question` plugin enabled (clickable packet approval)

## Plan phase (read-only)

1. Run the plan workflow (prefer named workflow over manual spawns):

```bash
bb workflows validate --name extraction-milestone-plan
out="$(bb workflows run --name extraction-milestone-plan --args "$(python3 -c 'import json,sys; print(json.dumps({"milestone": sys.argv[1]}))' "<milestone>")" --json)"
run_id="$(printf '%s' "$out" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("runId") or json.load(sys.stdin).get("id"))')"
# Copy any previewDirective from the tool/CLI result into the user-visible reply exactly once.
bb workflows status "$run_id"
```

For demos only, pass `"lite": true` in args.

2. When the run completes, present `task_packet` (and Explorer evidence) from the workflow result/completion notification.
3. **AskUserQuestion** — do not start implement yet:

   - `Approve packet (Recommended)`
   - `Request changes`
   - `Block`

4. Branch:
   - **Approve:** ensure `task_packet_path` + `approval_record_path` are recorded, then implement.
   - **Request changes:** re-run plan (or Migration Planner) with feedback.
   - **Block:** stop.

## Implement phase — only after approval is recorded

```bash
bb workflows validate --name extraction-milestone-implement
bb workflows run --name extraction-milestone-implement --args '{"task_packet_path":"<path>","approval_record_path":"<path>"}'
```

Phases inside the workflow: Worker → Tester → Reviewer (separate agent calls / threads).

After Reviewer, if the verdict is ambiguous, AskUserQuestion again:

- `Accept review verdict`
- `Send bounded fix to Worker`
- `Stop`

Do not silently re-run Worker on `changes_required` / `blocked`.

## Manual / single-role fallback

```bash
.bb/scripts/spawn-extraction-role.sh <role> --task "<bounded task>"
bb thread wait <child-id> --status idle
bb thread output <child-id>
```

Use `/explorer`, `/migration-planner`, `/worker`, `/tester`, `/reviewer` for in-thread role work.

## Hard rules

- Never use implement as a substitute for approval.
- Worker and Reviewer must remain separate agent instances (the implement workflow does this).
- `--lite` / `"lite": true` is for plumbing demos only.
- Provider override for manual spawns: `BB_EXTRACTION_PROVIDER=pi`.
