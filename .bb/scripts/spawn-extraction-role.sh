#!/usr/bin/env bash
# Spawn one extraction-migration role as a BB child thread.
# Usage:
#   .bb/scripts/spawn-extraction-role.sh <role> --task <text>
#   .bb/scripts/spawn-extraction-role.sh <role> --task-file <path>
# Options:
#   --worktree          Create a managed worktree environment (Worker default)
#   --environment <id>  Reuse an existing environment ID
#   --provider <id>     Override provider (acp-cursor|pi|codex|claude-code)
#   --model <id>        Override model
#   --reasoning-level <level>
#   --title <title>
#   --no-parent         Do not parent to BB_THREAD_ID
#   --permission-mode <mode>  accept-edits|auto|full (default: full)
#   --lite              Short role prompt only (no full agent-file dump; for demos)
set -euo pipefail

role="${1:-}"
shift || true

if [[ -z "${role}" ]]; then
  echo "usage: spawn-extraction-role.sh <explorer|migration-planner|worker|tester|reviewer> --task <text>" >&2
  exit 2
fi

task=""
task_file=""
worktree=0
environment=""
provider=""
model=""
reasoning_level=""
title=""
parent_self=1
permission_mode="full"
lite=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --task) task="${2:-}"; shift 2 ;;
    --task-file) task_file="${2:-}"; shift 2 ;;
    --worktree) worktree=1; shift ;;
    --environment) environment="${2:-}"; shift 2 ;;
    --provider) provider="${2:-}"; shift 2 ;;
    --model) model="${2:-}"; shift 2 ;;
    --reasoning-level) reasoning_level="${2:-}"; shift 2 ;;
    --title) title="${2:-}"; shift 2 ;;
    --no-parent) parent_self=0; shift ;;
    --permission-mode) permission_mode="${2:-}"; shift 2 ;;
    --lite) lite=1; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

if [[ -n "${task_file}" ]]; then
  task="$(cat "${task_file}")"
fi
if [[ -z "${task}" ]]; then
  echo "error: --task or --task-file is required" >&2
  exit 2
fi

repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
cursor_agent="${repo_root}/.cursor/agents/${role}.md"
pi_agent="${repo_root}/.pi/agents/${role}.md"
canonical=""
case "${role}" in
  explorer) canonical=".agent/agents/EXPLORER.md" ;;
  migration-planner) canonical=".agent/agents/MIGRATION_PLANNER.md" ;;
  worker) canonical=".agent/agents/WORKER.md" ;;
  tester) canonical=".agent/agents/TESTER.md" ;;
  reviewer) canonical=".agent/agents/REVIEWER.md" ;;
  *) echo "error: unknown role '${role}'" >&2; exit 2 ;;
esac

if [[ ! -f "${cursor_agent}" ]]; then
  echo "error: missing Cursor agent wrapper: ${cursor_agent}" >&2
  exit 2
fi

# Preferred models by provider. Cursor-shaped defaults match .cursor/agents/.
# Pi/Codex defaults match .pi/agents/.
preferred_provider="${provider:-${BB_EXTRACTION_PROVIDER:-acp-cursor}}"
case "${preferred_provider}" in
  acp-cursor)
    case "${role}" in
      # ACP: Grok 4.5 High NORMAL = cursor-grok-4.5-medium + reasoning high (never *-high-fast).
      explorer) preferred_model="composer-2.5"; preferred_reasoning="medium" ;;
      migration-planner) preferred_model="cursor-grok-4.5-medium"; preferred_reasoning="high" ;;
      worker) preferred_model="cursor-grok-4.5-medium"; preferred_reasoning="high" ;;
      tester) preferred_model="composer-2.5"; preferred_reasoning="medium" ;;
      reviewer) preferred_model="cursor-grok-4.5-medium"; preferred_reasoning="high" ;;
    esac
    ;;
  pi)
    case "${role}" in
      explorer) preferred_model="openai-codex/gpt-5.6-luna"; preferred_reasoning="medium" ;;
      migration-planner) preferred_model="openai-codex/gpt-5.6-sol"; preferred_reasoning="high" ;;
      worker) preferred_model="openai-codex/gpt-5.6-luna"; preferred_reasoning="xhigh" ;;
      tester) preferred_model="openai-codex/gpt-5.6-luna"; preferred_reasoning="high" ;;
      reviewer) preferred_model="openai-codex/gpt-5.6-terra"; preferred_reasoning="high" ;;
    esac
    ;;
  codex)
    case "${role}" in
      explorer) preferred_model="gpt-5.6-luna"; preferred_reasoning="medium" ;;
      migration-planner) preferred_model="gpt-5.6-sol"; preferred_reasoning="high" ;;
      worker) preferred_model="gpt-5.6-luna"; preferred_reasoning="xhigh" ;;
      tester) preferred_model="gpt-5.6-luna"; preferred_reasoning="high" ;;
      reviewer) preferred_model="gpt-5.6-terra"; preferred_reasoning="high" ;;
    esac
    ;;
  *)
    preferred_model=""
    preferred_reasoning="high"
    ;;
esac

provider="${provider:-$preferred_provider}"
title="${title:-extraction:${role}}"

# Lite demos force a cheap/fast model unless --model was passed.
if [[ "${lite}" -eq 1 ]]; then
  if [[ -z "${model}" && "${preferred_provider}" == "acp-cursor" ]]; then
    model="composer-2.5"
  else
    model="${model:-$preferred_model}"
  fi
  reasoning_level="${reasoning_level:-low}"
else
  model="${model:-$preferred_model}"
  reasoning_level="${reasoning_level:-$preferred_reasoning}"
fi

# Worker gets an isolated worktree by default; other roles reuse the current env.
# Lite demos keep Worker on the current environment unless --worktree is set.
if [[ "${role}" == "worker" && "${worktree}" -eq 0 && -z "${environment}" && "${lite}" -eq 0 ]]; then
  worktree=1
fi

tmpdir="$(mktemp -d)"
prompt_file="${tmpdir}/prompt.md"
{
  if [[ "${lite}" -eq 1 ]]; then
    echo "LITE DEMO MODE. Do not explore the repository. Do not read large docs."
    echo "You are role \`${role}\`. Reply with a short stub handoff only (max ~15 lines)."
    echo "No file edits. No tool loops beyond what is required to answer."
    echo
    printf '%s\n' "${task}"
  else
    echo "You are the project \`${role}\` for the insurance document-intelligence migration."
    echo
    echo "Before acting, read \`AGENTS.md\`, \`${canonical}\`, and \`.agent/agents/contracts/HANDOFF_CONTRACT.md\`."
    if [[ "${role}" == "migration-planner" || "${role}" == "worker" || "${role}" == "tester" || "${role}" == "reviewer" ]]; then
      echo "Also read \`.agent/agents/contracts/TASK_PACKET_TEMPLATE.md\` when a packet is in scope."
    fi
    if [[ "${role}" == "reviewer" ]]; then
      echo "Also read \`.agent/agents/contracts/REVIEW_FINDING_SCHEMA.md\`."
    fi
    echo
    echo "Role wrapper (follow its constraints):"
    echo
    cat "${cursor_agent}"
    if [[ -f "${pi_agent}" ]]; then
      echo
      echo "Pi wrapper (additional constraints; do not invent tools that are unavailable):"
      echo
      cat "${pi_agent}"
    fi
    echo
    echo "## Assigned task"
    echo
    printf '%s\n' "${task}"
  fi
} > "${prompt_file}"

if [[ -z "${BB_PROJECT_ID:-}" ]]; then
  echo "error: BB_PROJECT_ID is unset; run from a BB project thread or export it" >&2
  exit 2
fi

cmd=(
  bb thread spawn
  --json
  --project "${BB_PROJECT_ID}"
  --title "${title}"
  --permission-mode "${permission_mode}"
  --provider "${provider}"
  --prompt "$(cat "${prompt_file}")"
)
if [[ -n "${model}" ]]; then
  cmd+=(--model "${model}")
fi
if [[ -n "${reasoning_level}" ]]; then
  cmd+=(--reasoning-level "${reasoning_level}")
fi
if [[ "${parent_self}" -eq 1 ]]; then
  if [[ -z "${BB_THREAD_ID:-}" ]]; then
    echo "error: BB_THREAD_ID is unset; pass --no-parent or run from a BB thread" >&2
    exit 2
  fi
  cmd+=(--parent-self)
fi
if [[ "${worktree}" -eq 1 ]]; then
  cmd+=(--new-environment worktree)
elif [[ -n "${environment}" ]]; then
  cmd+=(--environment "${environment}")
elif [[ -n "${BB_ENVIRONMENT_ID:-}" ]]; then
  cmd+=(--environment "${BB_ENVIRONMENT_ID}")
fi

"${cmd[@]}"
rm -rf "${tmpdir}"
