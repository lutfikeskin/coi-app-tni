# In-app agent TODO

Source: [`BLUEPRINT.md`](BLUEPRINT.md) (September 16, 2026). Work top to bottom.
Every item must keep the blueprint's security, persistence and evidence
boundaries. An item is done only when its tests pass.

## 0. Setup

- [ ] Decide: revive `codex/in-app-agent-v1` (Tau) or rebuild on main with Pydantic AI. Record an ADR.
- [ ] Give the old branch's migrations new ids chained after main's head `u6v7w8x9y0z1`.
- [ ] Runtime spike with a fake provider: tool calls, full-run streaming, history round-trip, cancel, budgets, no auto-registered tools.
- [ ] Pin the runtime and check it does not break `google-genai` / Pydantic used by extraction.

## 1. Foundation (read-only)

- [ ] `agent.use` capability; agent disabled by default.
- [ ] Context-required, fail-closed read entrypoints (no `None` or SYSTEM context).
- [ ] Static feature registry and one mandatory tool executor (validate → authorize → budget → short UoW → bounded DTO).
- [ ] Sync SQLAlchemy work in one thread per tool call; no DB session open during model calls.
- [ ] Tools: `policy_search`, `policy_get`, `policy_history`.
- [ ] Server-owned evidence references; the model never writes URLs.
- [ ] Explicit missingness: recorded / not_recorded / not_retrieved / not_applicable / unverified.

## 2. Durable runs and conversations

- [ ] Tables: sessions, runs, messages, tool calls (plus budgets if needed).
- [ ] Atomic admission: idempotency key, request hash, one active run per session (partial unique index).
- [ ] Lease, heartbeat, fencing; stale workers cannot finalize.
- [ ] Cross-process cancellation through PostgreSQL.
- [ ] Versioned native-history codec; unknown codecs fail safely.
- [ ] Retention (proposed 30 days) and session delete cascade.
- [ ] Reauthorize old context before replay; block the conversation if access was lost.

## 3. Drawer UI and streaming

- [ ] `/agent` routes with CSRF, origin and rate limits.
- [ ] Drawer in the existing shell; HTMX 4 lifecycle safe; works with the agent off.
- [ ] Fetch-based SSE parser (chunk boundaries, UTF-8, multiline).
- [ ] Product event protocol: run.started, assistant.delta, tool.started, tool.completed, run.completed, run.failed, run.cancelled.
- [ ] Sanitized Markdown, internal source links only, no remote images or HTML.
- [ ] Page context: the current policy/customer is pinned per run.

## 4. More reads

- [ ] Customer search and detail.
- [ ] Business overview: counts, expiring policies (shared date window and timezone), recent activity.
- [ ] Extraction review explanations (needs a field-level review DTO first).
- [ ] Renewal comparison (deterministic application use case).
- [ ] Read-only COI context (no auto-selected policy, form defaults are not facts).

## 5. Confirmed actions

- [ ] Actions table: immutable proposal, hash, expiry, preconditions.
- [ ] Prepare tool → UI shows exact change → user confirms with CSRF → app reauthorizes and executes.
- [ ] No model-callable confirm/execute tool.
- [ ] First action: generate one COI (holder search/add, prepare, confirm).
- [ ] Other documents: cancellation, no-loss, reports through existing jobs.
- [ ] External effects (Gmail drafts, email) through jobs/outbox with idempotency keys.

## 6. Skills and workflows

- [ ] Source-controlled `DOMAIN_MAP.md` and reviewed skills loaded by ID.
- [ ] User-created skills: versioned, admin-reviewed instruction text; cannot grant permissions or add tools.
- [ ] Workflows: code-defined steps over existing tools with required human approval.
- [ ] Knowledge search over approved SOPs (Postgres full text first).

## 7. Beta and evaluation

- [ ] 20–30 synthetic evaluation scenarios; deterministic security and concurrency tests.
- [ ] Run manifest (commit, model, prompt hash, tool versions).
- [ ] Metrics: task success, unsupported claims, denials, latency, tokens, cost.
- [ ] Admin-only beta; provider data-processing approval; retention approval.

## Later

- Incoming COI requests from email (see roadmap).
- Proactive suggestions, MCP facade, more models or agents only after evaluation shows value.

## Never

Arbitrary SQL, shell, filesystem, URL fetching, self-modifying tool registry,
model-approved actions, SYSTEM shortcuts for user actions.
