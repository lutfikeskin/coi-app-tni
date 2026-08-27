export const meta = {
  name: "pi-agents-model-test",
  description: "Runtime smoke test for the BB model assignments used by project workflow roles",
  phases: [{ title: "Probe", detail: "Spawn each role with its configured runtime model" }],
};

const schema = {
  type: "object",
  required: ["role", "ok", "model"],
  properties: {
    role: { type: "string" }, ok: { type: "boolean" }, model: { type: "string" }, note: { type: "string" },
  },
};
phase("Probe");
const results = await parallel([
  () => agent("You are the Scout. Return a runtime smoke-test result; do not modify files.", { label: "scout:luna", phase: "Probe", provider: "pi", model: "openai-codex/gpt-5.6-luna", reasoningLevel: "xhigh", schema }),
  () => agent("You are the Planner. Return a runtime smoke-test result; do not modify files.", { label: "planner:sol", phase: "Probe", provider: "pi", model: "openai-codex/gpt-5.6-sol", reasoningLevel: "high", schema }),
  () => agent("You are the Reviewer. Return a runtime smoke-test result; do not modify files.", { label: "reviewer:sol", phase: "Probe", provider: "pi", model: "openai-codex/gpt-5.6-sol", reasoningLevel: "high", schema }),
  () => agent("You are the Worker + Tester. Return a runtime smoke-test result; do not modify files.", { label: "worker:luna", phase: "Probe", provider: "pi", model: "openai-codex/gpt-5.6-luna", reasoningLevel: "xhigh", schema }),
  () => agent("You are the Specialist. Return a runtime smoke-test result; do not modify files.", { label: "specialist:sol", phase: "Probe", provider: "pi", model: "openai-codex/gpt-5.6-sol", reasoningLevel: "high", schema }),
]);
return { status: results.every(Boolean) ? "ok" : "failed", results };
