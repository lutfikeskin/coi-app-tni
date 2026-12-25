# In-app agent TODO

Based on the September 16, 2026 design blueprint (kept outside the repository). Activation:
[`../OPERATIONS.md`](../OPERATIONS.md#turning-on-the-in-app-assistant). Work top to bottom. An item is done
only when its tests pass.

## 0. Setup

- [x] Decide runtime: rebuilt on `main` with Pydantic AI; Tau branch kept for reference only.
- [x] New migrations chained after main's `ab12cd34ef56` (`v7w8x9y0z1a2`, `w8x9y0z1a2b3`, `x9y0z1a2b3c4`, `y0z1a2b3c4d5`, `z1a2b3c4d5e6`).
- [x] Runtime spike with a fake model: tool calls, full-run streaming, history round-trip, limits, no auto-registered tools.
- [x] Pin `pydantic-ai-slim[google]==2.31.0`; no shared dependency changed.

## 1. Foundation (read-only)

- [x] `agent.use` capability; agent disabled by default.
- [x] Fail-closed access check (no `None` or SYSTEM context).
- [x] Static feature registry and one mandatory tool executor.
- [x] One short unit of work per tool call; none open during model calls; read-only on PostgreSQL.
- [x] Tools: `policy_search`, `policy_get`, `policy_history`.
- [x] Server-owned evidence links.
- [x] Missing values reported as not recorded / not retrieved.

## 2. Durable runs and conversations

- [x] Tables: sessions, runs, messages, tool calls, budgets, actions.
- [x] Atomic admission: idempotency key, request digest, one running run per session and user.
- [x] Lease, heartbeat, fencing.
- [x] Cross-process cancellation through the database.
- [x] Versioned native-history codec; incompatible history forces a new conversation.
- [x] Retention (30 / 180 days) in the scheduled cleanup task; delete cascades.
- [x] Reauthorize stored evidence before display and replay.

## 3. Panel and streaming

- [x] `/agent` routes with CSRF and strict bodies.
- [x] Panel outside `#main-content`; survives boosted navigation.
- [x] Fetch-based SSE parser.
- [x] Product event protocol.
- [x] Server-rendered Markdown subset; internal links only.
- [x] Page context for policy and customer pages.

## 4. More reads

- [x] Customer search and detail.
- [x] Business overview, expiring policies, filtered lists.
- [ ] Extraction review explanations (needs a field-level review DTO first).
- [x] Renewal comparison (`policy_compare`).

## 5. Confirmed actions

- [x] Actions table, fingerprint, expiry, single execution.
- [x] Prepare → card → confirm with CSRF → reauthorize → execute.
- [x] No model-callable confirm/execute tool.
- [x] Generate one COI (holder search/add, prepare, confirm).
- [x] Cancellation request and Statement of No Loss.
- [x] Reports through existing jobs.
- [x] Gmail draft for a generated COI (confirmed; recipients from records only).

## 5b. Bitrix CRM

- [x] Live deal read, search, timeline, contacts; premium sync summary.
- [x] Confirmed timeline comment (signed with the confirming user).
- [x] General and Customer Service pipelines kept apart; customer service requests per policy or customer (`crm_service_requests`).
- [x] Agency-wide service request counts by stage and subject, without request text (`crm_service_request_summary`).
- [x] General pipeline deal counts and paged lists by stage, status, person ("me" included), carrier, dates and inactivity (`crm_deal_counts`, `crm_deal_list`); leads labelled and searchable with `kind`.
- [x] A customer's latest activity across their deals, service requests, contacts and company (`crm_customer_activity`); open and overdue follow-ups (`crm_open_activities`, and an open-activities section on the deal timeline).
- [x] One `stage_status` on every deal view; `crm_deal_get` compares the linked policies' synced copies with the live deal; deal search through the sync's deal index, with linked policies; customer search by phone or email; service requests by policy number without a deal link, paged with a total; timeline cursors per section; people Bitrix did not name kept as ids.
- [ ] Tasks (`task` scope), stage/field updates, notifications, outbound events.

## 6. Skills and workflows

- [x] Built-in skills in `core/application/agent/knowledge/`.
- [x] Agency skills: admin page and assistant-drafted skills saved (disabled) on confirmation.
- [x] Workflows as step-list skills that still require confirmations.
- [x] Skill lint (no addresses or override phrases) and in-place editing.
- [ ] Unattended or scheduled workflows (postponed for security).
- [ ] Knowledge search over approved SOP documents.

## 7. Beta and evaluation

- [x] 28 synthetic scenarios and `scripts/run_agent_evaluation.py` (live runs are opt-in).
- [x] Run manifest (model, codec, registry versions, instruction hash, limits).
- [x] Answer feedback, admin quality view, browser test for the panel.
- [x] Run the live evaluation with the chosen model and review answers (28 of 28 on `gemini-3.5-flash`, September 27, 2026).
- [x] Provider data-processing approval (Gemini paid tier; audit M7).
- [ ] Admin beta in production.
- [x] Fix the Phase 1 code findings in [`SECURITY_AUDIT.md`](SECURITY_AUDIT.md) (H1, H2, M1, M2, M4, M5, M6, M10).
- [x] Decide M3 (restart to disable; docs corrected) and M7 (paid tier covers the data).
- [x] Phase 2 findings before operator rollout (M8, M9, L4, L8, L12, L13, I10; completed October 5, 2026).

## Later

- Incoming COI requests from the Sales mailbox (see roadmap).
- Operator rollout, proactive suggestions, MCP facade, more models only after evaluation shows value.

## Never

Arbitrary SQL, shell, filesystem, URL fetching, self-modifying tool registry,
model-approved actions, SYSTEM shortcuts for user actions.
