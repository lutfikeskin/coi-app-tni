export const meta = {
  name: "milestone-pipeline",
  description: "Safe ExecPlan pipeline: Scout, Planner, Worker+Tester, Reviewer, and one bounded correction pass",
  inputSchema: {
    type: "object",
    required: ["task"],
    properties: {
      task: { type: "string" },
      branch: { type: "string" },
      reviewOnly: { type: "boolean" },
      planOnly: { type: "boolean" },
      runScout: { type: "boolean" },
      specialistQuestion: { type: "string" },
      protectedPaths: { type: "array", items: { type: "string" } },
    },
  },
  phases: [
    { title: "Scout", detail: "Read-only repository discovery" },
    { title: "Specialist", detail: "Optional narrow risk analysis" },
    { title: "Plan", detail: "Smallest safe implementation plan" },
    { title: "Implement", detail: "Bounded implementation and tests" },
    { title: "Review", detail: "Independent review verdict" },
    { title: "Correct", detail: "Exactly one bounded correction pass" },
  ],
};

const protectedPaths = (args.protectedPaths || []).join(", ") || "none recorded";
const common = [
  "Operate in the current repository. Read AGENTS.md and the active ExecPlan before acting.",
  "Never invent repository facts or test results. Do not push, merge, or change production authority.",
  `Branch: ${args.branch || "current"}.`,
  `Pre-existing protected workspace paths: ${protectedPaths}.`,
  "WORKSPACE SAFETY (hard rule): never delete, move, rename, clean, reset, restore, checkout, stash, or otherwise alter files outside the explicit approved scope. Never run git clean, git reset, git restore, git checkout, rm -rf, find -delete, or cleanup commands. Never remove .bb, .env files, artifacts, caches, or pre-existing untracked paths. Record git status before and after work; leave every pre-existing untracked path untouched.",
  `TASK:\n${args.task}`,
].join("\n");

const scoutSchema = {
  type: "object", required: ["summary"], properties: {
    summary: { type: "string" }, keyFiles: { type: "array", items: { type: "string" } },
    contracts: { type: "array", items: { type: "string" } }, risks: { type: "array", items: { type: "string" } },
  },
};
const planSchema = {
  type: "object", required: ["objective", "steps", "testPlan"], properties: {
    objective: { type: "string" }, steps: { type: "array", items: { type: "string" }, maxItems: 6 },
    testPlan: { type: "string" }, rollback: { type: "string" }, stopConditions: { type: "string" },
  },
};
const workSchema = {
  type: "object", required: ["summary", "filesChanged", "commands", "results", "workspaceSafety"], properties: {
    summary: { type: "string" }, filesChanged: { type: "array", items: { type: "string" } },
    commands: { type: "array", items: { type: "string" } }, results: { type: "string" }, workspaceSafety: { type: "string" },
  },
};
const reviewSchema = {
  type: "object", required: ["verdict", "scopeMatch", "criticalFindings", "workspaceSafety", "mergeReadiness"], properties: {
    verdict: { enum: ["APPROVE", "CORRECTION_REQUIRED", "BLOCKED"] }, scopeMatch: { type: "string" },
    criticalFindings: { type: "array", items: { type: "object", required: ["severity", "issue"], properties: { severity: { enum: ["critical", "major", "minor"] }, issue: { type: "string" } } } },
    correctionPacket: { type: "string" }, verifiedEvidence: { type: "string" }, unverifiedItems: { type: "string" },
    remainingRisks: { type: "string" }, workspaceSafety: { type: "string" }, mergeReadiness: { type: "string" },
  },
};

let scout = null;
let specialist = null;
if (!args.reviewOnly && args.runScout) {
  phase("Scout");
  scout = await agent(`You are the Scout. Read only; do not design or modify. Map relevant implementation, contracts, tests, dependencies, and risks.\n\n${common}`, {
    label: "scout", provider: "pi", model: "openai-codex/gpt-5.6-luna", reasoningLevel: "xhigh", schema: scoutSchema,
  });
}
if (!args.reviewOnly && args.specialistQuestion) {
  phase("Specialist");
  specialist = await agent(`You are the Specialist. Answer only this narrow exceptional-risk question; do not modify files or broaden scope.\nQUESTION: ${args.specialistQuestion}\n\n${common}`, {
    label: "specialist", provider: "pi", model: "openai-codex/gpt-5.6-sol", reasoningLevel: "high", schema: scoutSchema,
  });
}

let plan = null;
let work = null;
if (!args.reviewOnly) {
  phase("Plan");
  plan = await agent(`You are the Planner. Produce the smallest safe plan. Do not modify files. Prefer 1-2 meaningful steps; define tests, rollback, and stop conditions.\n\n${common}\n\nSCOUT:\n${JSON.stringify(scout)}\n\nSPECIALIST:\n${JSON.stringify(specialist)}`, {
    label: "planner", provider: "pi", model: "openai-codex/gpt-5.6-sol", reasoningLevel: "high", schema: planSchema,
  });
  if (args.planOnly) return { status: "PLANNED", mode: "plan-only", scout, specialist, plan };

  phase("Implement");
  work = await agent(`You are the Worker + Tester. Implement exactly this approved plan and nothing else. Before work run git status --short; after tests run it again. Do not clean or alter any pre-existing path. If unexpected workspace changes exist, preserve them and report them.\n\n${common}\n\nAPPROVED PLAN:\n${JSON.stringify(plan)}`, {
    label: "worker-tester", provider: "pi", model: "openai-codex/gpt-5.6-luna", reasoningLevel: "xhigh", schema: workSchema,
  });
}

phase("Review");
let review = await agent(`You are the independent Reviewer. Inspect the actual diff, tests, and workspace state; do not trust reports. Verify every protected path listed in the task still exists and has not been touched. If a worker deleted or modified any pre-existing untracked/protected path, return BLOCKED. Review scope, correctness, security, tenancy, lifecycle, no hidden provider calls, tests, and verification claims. CORRECTION_REQUIRED is allowed only for one bounded correction; a major issue after that is BLOCKED.\n\n${common}\n\nWORK REPORT:\n${JSON.stringify(work)}`, {
  label: "reviewer", phase: "Review", provider: "pi", model: "openai-codex/gpt-5.6-sol", reasoningLevel: "high", schema: reviewSchema,
});

let correction = null;
let finalReview = null;
if (review.verdict === "CORRECTION_REQUIRED" && !args.reviewOnly) {
  phase("Correct");
  correction = await agent(`You are the Worker + Tester performing the ONE allowed correction pass. Fix only the reviewer packet. Preserve all protected workspace paths. Run focused verification.\n\n${common}\n\nCORRECTION PACKET:\n${review.correctionPacket}\n\nFINDINGS:\n${JSON.stringify(review.criticalFindings)}`, {
    label: "worker-correction", phase: "Correct", provider: "pi", model: "openai-codex/gpt-5.6-luna", reasoningLevel: "xhigh", schema: workSchema,
  });
  finalReview = await agent(`You are the final independent Reviewer after the one allowed correction pass. Inspect the actual workspace. Any remaining major issue or any protected-path loss is BLOCKED.\n\n${common}\n\nPRIOR FINDINGS:\n${JSON.stringify(review.criticalFindings)}\n\nCORRECTION REPORT:\n${JSON.stringify(correction)}`, {
    label: "final-review", phase: "Review", provider: "pi", model: "openai-codex/gpt-5.6-sol", reasoningLevel: "high", schema: reviewSchema,
  });
  review = finalReview;
}
return { status: review.verdict, scout, specialist, plan, work, correction, review };
