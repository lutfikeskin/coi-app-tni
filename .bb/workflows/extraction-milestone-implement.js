export const meta = {
  name: "extraction-milestone-implement",
  description:
    "Worker then Tester then Reviewer for one explicitly approved extraction task packet.",
  phases: [
    { title: "Implement", detail: "Worker applies the approved packet" },
    { title: "Verify", detail: "Independent Tester verification" },
    { title: "Review", detail: "Independent Reviewer verdict" },
  ],
  inputSchema: {
    type: "object",
    required: ["task_packet_path", "approval_record_path"],
    additionalProperties: false,
    properties: {
      task_packet_path: {
        type: "string",
        description: "Repository-relative path to the approved task packet",
      },
      approval_record_path: {
        type: "string",
        description:
          "Repository-relative path or location recording explicit user approval",
      },
      lite: {
        type: "boolean",
        description:
          "When true, stub handoffs only — no file edits (demos)",
      },
    },
  },
  outputSchema: {
    type: "object",
    required: [
      "task_packet_path",
      "approval_record_path",
      "worker_handoff",
      "tester_report",
      "reviewer_verdict",
    ],
    additionalProperties: false,
    properties: {
      task_packet_path: { type: "string" },
      approval_record_path: { type: "string" },
      worker_handoff: { type: "string" },
      tester_report: { type: "string" },
      reviewer_verdict: { type: "string" },
      lite: { type: "boolean" },
    },
  },
};

const task_packet_path = String(args?.task_packet_path ?? "").trim();
const approval_record_path = String(args?.approval_record_path ?? "").trim();
if (!task_packet_path || !approval_record_path) {
  throw new Error(
    "args.task_packet_path and args.approval_record_path are required",
  );
}
const lite = Boolean(args?.lite);

log(
  lite
    ? `Lite implement workflow for packet ${task_packet_path}`
    : `Implement workflow for packet ${task_packet_path}`,
);

const workerPrompt = lite
  ? `LITE DEMO. You are Worker. Do not edit files or use tools beyond answering.
Packet: ${task_packet_path}
Approval: ${approval_record_path}
Return a short stub Worker handoff: files_changed=[], status=ok-demo, next=tester.`
  : `You are the project Worker for the insurance document-intelligence migration and the sole writer for this packet.

Before editing, read AGENTS.md, .agent/agents/WORKER.md, the approved task packet, the approval record, and .agent/agents/contracts/HANDOFF_CONTRACT.md.
Follow .cursor/agents/worker.md constraints.

Implement only the exact task packet at: ${task_packet_path}
The explicit approval is recorded at: ${approval_record_path}

Verify both records before editing. If either is missing, ambiguous, or does not authorize this exact packet, make no changes and report the smallest blocker.
Keep the Gemini baseline available; keep new runtime shadow-only unless the packet authorizes later authority.
Return the required Worker handoff with focused validation evidence. Do not self-approve.`;

phase("Implement");
const worker_handoff = await agent(workerPrompt, {
  label: "worker",
  phase: "Implement",
  provider: "acp-cursor",
  model: "cursor-grok-4.5-medium",
  reasoningLevel: "high",
});

const testerPrompt = lite
  ? `LITE DEMO. You are Tester. Do not edit files or run real suites.
Packet: ${task_packet_path}
Worker stub:
${worker_handoff}
Return a short stub Tester report: outcome=skipped-demo, assessment=pass-demo, next=reviewer.`
  : `You are the project Tester for the insurance document-intelligence migration.

Before acting, read AGENTS.md, .agent/agents/TESTER.md, the approved task packet, Worker handoff, docs/DEVELOPMENT.md, and .agent/agents/contracts/HANDOFF_CONTRACT.md.
Follow .cursor/agents/tester.md constraints.

Independently validate the exact approved task packet at: ${task_packet_path}
The explicit approval is recorded at: ${approval_record_path}

Worker handoff:
${worker_handoff}

Begin read-only and make no repair. Do not trust Worker claims without observed output.
Return the required Tester report.`;

phase("Verify");
const tester_report = await agent(testerPrompt, {
  label: "tester",
  phase: "Verify",
  provider: "acp-cursor",
  model: "composer-2.5",
  reasoningLevel: "medium",
});

const reviewerPrompt = lite
  ? `LITE DEMO. You are Reviewer. Do not edit files.
Packet: ${task_packet_path}
Worker:
${worker_handoff}
Tester:
${tester_report}
Return a short stub Reviewer verdict: ready (demo), findings=[].`
  : `You are the project Reviewer for the insurance document-intelligence migration.

Before acting, read AGENTS.md, .agent/agents/REVIEWER.md, the approved task packet, approval record, Worker handoff, Tester report, .agent/agents/contracts/REVIEW_FINDING_SCHEMA.md, and .agent/agents/contracts/HANDOFF_CONTRACT.md.
Follow .cursor/agents/reviewer.md constraints.

Perform the final independent read-only review of the exact approved task packet at: ${task_packet_path}
Verify the approval record at: ${approval_record_path}

Worker handoff:
${worker_handoff}

Tester report:
${tester_report}

Do not fix, merge, promote authority, or begin another milestone.
Return the required Reviewer verdict (ready / changes_required / blocked) with findings.`;

phase("Review");
const reviewer_verdict = await agent(reviewerPrompt, {
  label: "reviewer",
  phase: "Review",
  provider: "acp-cursor",
  model: "cursor-grok-4.5-medium",
  reasoningLevel: "high",
});

return {
  task_packet_path,
  approval_record_path,
  worker_handoff,
  tester_report,
  reviewer_verdict,
  lite,
};
