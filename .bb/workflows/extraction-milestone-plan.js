export const meta = {
  name: "extraction-milestone-plan",
  description:
    "Read-only Explorer then Migration Planner for one extraction milestone; returns a task packet and stops for approval.",
  phases: [
    { title: "Explore", detail: "Read-only reconnaissance for the milestone" },
    { title: "Plan", detail: "Produce one bounded task packet" },
  ],
  inputSchema: {
    type: "object",
    required: ["milestone"],
    additionalProperties: false,
    properties: {
      milestone: {
        type: "string",
        description:
          "Next eligible milestone id or a bounded migration question",
      },
      lite: {
        type: "boolean",
        description:
          "When true, stub handoffs only — no repository exploration (demos)",
      },
    },
  },
  outputSchema: {
    type: "object",
    required: ["milestone", "explorer_report", "task_packet", "approval_gate"],
    additionalProperties: false,
    properties: {
      milestone: { type: "string" },
      explorer_report: { type: "string" },
      task_packet: { type: "string" },
      approval_gate: { type: "string" },
      lite: { type: "boolean" },
    },
  },
};

const milestone = String(args?.milestone ?? "").trim();
if (!milestone) {
  throw new Error("args.milestone is required");
}
const lite = Boolean(args?.lite);

log(
  lite
    ? `Lite plan workflow for: ${milestone}`
    : `Plan workflow for: ${milestone}`,
);

const explorerPrompt = lite
  ? `LITE DEMO. You are Explorer. Do not explore the repo or use tools.
Milestone: ${milestone}
Return a short stub Explorer handoff (max 15 lines): status=ok, finding=lite-demo-ready, next=migration-planner.`
  : `You are the project Explorer for the insurance document-intelligence migration.

Before acting, read AGENTS.md, .agent/agents/EXPLORER.md, and .agent/agents/contracts/HANDOFF_CONTRACT.md.
Follow .cursor/agents/explorer.md constraints.

Investigate this bounded milestone or question:
${milestone}

Determine current closure status, blockers, the smallest implementation surface, relevant tests, risks, and documentation/code contradictions.
Remain read-only. Do not plan or implement work.
Return the required Explorer handoff for the Migration Planner.`;

phase("Explore");
const explorer_report = await agent(explorerPrompt, {
  label: "explorer",
  phase: "Explore",
  provider: "acp-cursor",
  model: "composer-2.5",
  reasoningLevel: "medium",
});

const plannerPrompt = lite
  ? `LITE DEMO. You are Migration Planner. Do not explore the repo or use tools.
Milestone: ${milestone}
Explorer stub:
${explorer_report}

Return a short stub task packet (max 15 lines) with objective, scope=none, non-goals, and approval_gate=required. Do not authorize implementation.`
  : `You are the project Migration Planner for the insurance document-intelligence migration.

Before acting, read AGENTS.md, .agent/agents/MIGRATION_PLANNER.md, .agent/agents/contracts/TASK_PACKET_TEMPLATE.md, and .agent/agents/contracts/HANDOFF_CONTRACT.md.
Follow .cursor/agents/migration-planner.md constraints.

Create exactly one small, Luna-ready, implementation-ready task packet for:
${milestone}

Use this Explorer evidence as input:
${explorer_report}

The Worker runs on Luna: prefer one thin vertical slice, named files, ordered implementation steps, and explicit checkable acceptance criteria. If the milestone is large, packet only the smallest safe first slice and note follow-ons.

If blocked, report only the smallest blocker and do not plan a later milestone.
The packet must state its explicit approval gate and must not authorize implementation.
End with the complete task packet for the parent to present to the user.`;

phase("Plan");
const task_packet = await agent(plannerPrompt, {
  label: "migration-planner",
  phase: "Plan",
  provider: "acp-cursor",
  // Grok 4.5 High NORMAL — never *-high-fast.
  model: "cursor-grok-4.5-medium",
  reasoningLevel: "high",
});

return {
  milestone,
  explorer_report,
  task_packet,
  approval_gate:
    "Required — use AskUserQuestion (Approve / Request changes / Block) before extraction-milestone-implement",
  lite,
};
