# In-app assistant

The assistant is a chat panel for staff. It answers questions from the application's records and prepares documents that a person confirms. The delivery checklist is [`agent/TODO.md`](agent/TODO.md) and the security review is [`agent/SECURITY_AUDIT.md`](agent/SECURITY_AUDIT.md). This page describes what is implemented.

## Status

- Disabled unless `AGENT_ENABLED=true`. Admin-only: only the admin role has `agent.use`.
- Merged into `main` on September 28, 2026 (PR #80). Tested with a fake model; the live evaluation on synthetic data passed 28 of 28 scenarios on `gemini-3.5-flash` and, on September 30, 2026, in five of five runs on `gemini-3.1-flash-lite`, the recommended model: about $0.0034 a reply against about $0.019 on `gemini-3.5-flash`. `gemini-2.5-flash` and `gemini-2.5-flash-lite` are no longer offered to new Gemini API users. Production has not been enabled. Before enabling, see [Activation](#activation).

## What it can do

| Area | Tools | Effect |
|---|---|---|
| Policies | `policy_search`, `policy_get`, `policy_history`, `policy_compare` (renewal diff) | Read |
| Customers | `customer_search`, `customer_get` | Read |
| Book of business | `business_overview`, `policy_counts`, `policies_expiring`, `policy_list` | Read |
| Certificates | `coi_holder_search`, `coi_issuance_history`, `coi_holder_add`, `coi_prepare`, `coi_email_draft_prepare` | Read, prepare (new holder, COI, Gmail draft) |
| Letters | `letter_prepare` (cancellation request, Statement of No Loss) | Prepare |
| Reports | `report_prepare` (expiring, customer directory, full database, search results) | Prepare |
| Skills | `skill_load`, `skill_propose` | Read, prepare |
| Bitrix CRM | `crm_deal_get`, `crm_deal_search`, `crm_customer_search`, `crm_service_requests`, `crm_service_request_summary`, `crm_deal_timeline`, `crm_deal_contacts` (live), `crm_premium_status` (last sync), `crm_comment_prepare` | Read, prepare (timeline comment) |

"Prepare" means the tool stages an immutable proposal and the panel shows a card with a button (Add holder, Generate COI, Create Gmail draft, Create PDF, Create report, Save skill, Add comment). Cards are enabled once the reply that proposed them has finished. Nothing is generated, queued or saved until the person presses it. The model has no confirm or execute tool. A saved skill starts disabled; an admin enables it on `/admin/assistant`.

Around the chat:

- Page hints: on a policy or customer page, the panel shows up to four facts worth a look (expiring soon, expired, no customer linked, NAIC or responsible agent missing, missing email, name needing review). They come from records with no model call (`core/application/agent/hints.py`); clicking one asks a matching question.
- Feedback: each finished reply has thumbs up/down and an optional comment (500 characters), stored on the run. Copy puts the answer text on the clipboard.

The assistant reuses the page services: search and lists use the Database page queries, COI generation uses `CoiCompositionService`, letters use `LetterDocumentService`, and reports use the existing report jobs. Answers and pages agree because they share code.

## Policies and the book of business

- `policy_list` and `policy_counts` take the same filters, applied on top of the Database page search (`PolicyQueryService._filtered_policy_query`): free text (`query`), status, carrier, policy type, state, responsible agent, sales manager, customer, and inclusive date ranges on the effective date, the expiration date, the day the record was added (`created_*`, US Eastern) and the effective date of a cancellation (`canceled_*`). Text filters match part of the value, ignoring case. `policy_type` matches the recorded type (`POLICY_TYPES`; `unknown` also matches none recorded). Free text never matches the type, so "cargo" in `query` finds insureds named "… Cargo LLC" rather than cargo policies. `state` is the insured address state, or the policy's recorded state when the address has none.
- `policy_counts` returns a total and a USD premium sum, optionally per status, carrier, policy type, state, responsible agent, sales manager, effective month or expiration month (at most 50 groups listed, `groups_total` counts all). The premium sum adds the stored USD amount (`premium_amount`, read as the Database page's premium sort reads it); policies without one (older records, other currencies) are left out, and `policies_with_usd_premium` says how many had one. Names are grouped as recorded, so spelling variants are separate groups.
- Cancellation dates come from `policy_cancellation_events` (the cancellation workflow and the Bitrix cancellation import): a policy matches when it is canceled and its latest canceled or reinstated event is a cancellation in the range. A policy whose status says canceled without such an event (older imports) has no date, and no other status change is dated. The tool results say so.
- `policy_list` also sorts by effective date, created date and premium, and its rows carry `customer_id`. A masked VIN in `query` searches by its visible characters, as in `policy_search`.
- `policies_expiring` covers up to 365 days.
- `business_overview`: `total_all_statuses` and the status counts cover every policy; every `active_*` figure (expiring counts, the customer assignment queue, policy types, carriers, distinct VINs and vehicles without one, USD premium, expirations by month) covers active policies only. Its premium therefore differs from the Dashboard's total, which adds the premium text of every policy.
- Search: the Database search (`database_policy_search_clause`, shared by the Database page, `policy_search`, `policy_list` and `policy_counts`) also matches driver names, the insured's street, city and ZIP, and a whole two-letter state (insured address or the policy's recorded state, so "O" is not a state). Each assistant row carries `matched_on`, the fields that matched (`policy_search_matches`, kept next to the clause). When exactly one result has the searched number exactly, `policy_search` names it (`exact_policy_number_match_id`) instead of asking which one. DOT and MC numbers exist only inside the `extraction_extras` JSON and are not searchable; the tools say so.
- Renewals: a renewal is stored on the new policy only (`policy_relationships`, new → old; a rewrite or replacement also sets `replaced_by_policy_id` on the old one). `PolicyQueryService.renewal_links` reads both directions. `policy_get` returns `renewal.prior_policy_id` and `renewal.renewed_by_policy_id`. `policies_expiring` marks each row (`renewal_recorded`, `renewed_by_policy_id`, `prior_policy_id`), counts `renewal_recorded_total`, and can `exclude_renewed`. Without `other_policy_id`, `policy_compare` refuses a policy that has a successor (`policy.has_successor`) and names the renewal to compare instead; with no prior term it points to `policy_history`.
- `policy_get` summary: servicing customer id and name, street, city, state and ZIP as separate fields, the policy's recorded state, premium source, and the Bitrix deal premium as its own field. `contacts` lists emails in the order COI email drafts use them (Bitrix deal contact, then the servicing customer) and the servicing customer's phone, each masked and with its source.
- Customers: `customer_search` treats `%` and `_` literally. When nothing matches, it counts customers without policies and unlinked policies with that insured name, and points to `include_without_policies` and `policy_search`. `customer_get` returns policy counts by status, an optional status filter for its list, insured name and recorded premium per policy, certificate counts, and at most 20 entities and aliases with their totals.
- Missing values: the model reports a null or not-recorded value as not recorded and never guesses it. It looks in another tool only where a tool result names one (for example `customer_search` → `policy_search`, `policy_compare` → `policy_history`, `policy_get` contacts → `crm_deal_contacts`).

## Bitrix CRM

CRM tools call Bitrix live through `AppRuntime.crm_client()` (10 s timeout, one retry) and only after the database phase of the tool has closed (`RemoteStep`), so no transaction is open during a CRM call. They need `bitrix.read` (admins); posting a comment also needs `bitrix.manage`.

- Reads use the existing webhook (`crm` scope; `user_basic` for people's names). People's names come from one `batch` request; deal stage and carrier lists are cached in-process for 10 minutes to stay under Bitrix's 2 requests a second. A policy maps to a deal through `Policy.bitrix_deal_id`, set by the Bitrix premium sync; unlinked policies are found with `crm_deal_search`.
- Timeline comments, activity subjects and contact fields are customer-controllable text. They are truncated, labelled as data, and never choose a write target. Contact emails and phones are masked, and so are email addresses and VINs inside comments, subjects and service request text. Requisites are never read.
- Comments are plain text: web addresses and BBCode `[tags]` are refused, and blank-line padding is collapsed so the card shows the whole comment.
- Two pipelines. **General** (category 0) holds one deal per policy; **Customer Service** (category 6) holds one deal per customer request, with Subject, Request Description, Request Source and Result, the policy's New policy # and the same contact as the policy deal. The ids and field codes are constants in `integrations/bitrix/client.py`. Every deal the assistant reads is labelled `policy` or `service_request` by the server.
- `crm_deal_search` covers policy deals only, so a policy number never lands on a service request. `crm_service_requests` lists requests for a policy, a policy deal or all of a customer's linked policies in one Bitrix query: it matches on the policy deal's New policy #, falls back to its contact when that is empty, and filters open or closed by the stage's Bitrix semantics (in progress, success, failure). For customers that exist only in Bitrix it also takes a `bitrix_company_id` (requests matched through the company's 20 newest policy deals, or through the contacts on its General deals when none has a policy number; the result says when older deals were left out) or a `bitrix_contact_id` (requests carrying that contact). Passing a service request where a policy deal is expected is refused (`crm.wrong_pipeline`). The premium sync is unaffected: it only reads sold stages, and no Customer Service stage is a sold stage.
- `crm_service_request_summary` answers agency-wide questions such as "how many customer service requests are open?" without a customer reference. It takes `status` (`open` by default, `closed` or `all`, with the same stage semantics as `crm_service_requests`), an optional `created_since` date (YYYY-MM-DD) and `limit` (0 to 10, default 5). It returns the total, a count for each Customer Service stage (zero counts included) and for each subject that has requests (`subject: null` counts requests without a listed subject), and the newest `limit` requests with request id, subject, stage, policy number and opened date. Descriptions and results are left out, so customer-written text is not read in bulk. The counts are Bitrix's `total` for one `crm.item.list` command per count, selecting only ids, sent in one `batch` request (at most two, 100 commands, when Bitrix lists many subjects; any beyond that are left out with a limitation), plus the cached stage and field lists. A count Bitrix refused is `null` with a limitation; when every count is refused the tool fails with `crm.refused`. The model is told to use it for agency-wide counts and `crm_service_requests` for one customer's history.
- Before the comment card is shown, the deal is read from Bitrix: a missing deal is refused, and the card says whether the comment goes on the policy deal or on a service request (with its subject), and shows the linked policy numbers. A confirmed comment is posted with `crm.timeline.comment.add`. If Bitrix accepted it but saving the result failed, the confirmation reports an unknown outcome and is never retried. Bitrix attributes it to the webhook's owner, so the comment ends with "Added from TNI Ops by <user>".
- `crm_customer_search` finds customers that exist only in Bitrix: companies whose title contains the query and contacts whose first, last or full name does (3 to 120 characters after spaces are collapsed, at most 10 of each). A full name also matches with a middle name or last name first. Each customer comes with up to 5 of its newest policy deals (General pipeline, with a policy number; leads and service requests are left out) and `more_deals` when it has more; deals are listed per customer, so one large customer never hides another's. Older deals are dropped to keep the result within its size limit. It costs two `batch` requests: one for the names, one for their deals. When Bitrix refuses part of a batch, the rest is still returned with a limitation, and a customer whose deals could not be read has `policy_deals: null`; when every name query is refused the tool fails with `crm.refused`. Contact emails and phones are masked as in `crm_deal_contacts`. Companies and contacts come back with `bitrix_company_id` / `bitrix_contact_id`. The model is told to search the application's database first and use this for names it cannot find there.
- Deal links go through `/agent/crm/deals/{id}`, which redirects to the configured portal.
- Not yet: Bitrix Tasks (needs the `task` scope), stage or field updates (trigger Bitrix automation), notifications (`im` scope), and outbound events.

## Architecture

```text
agent.js panel (outside #main-content, survives boosted navigation)
  -> /agent routes (agent.use, CSRF, JSON bodies <= 16 KiB, SSE for a turn)
  -> AgentService: admission, lease heartbeat, cancellation, finalize
       -> PydanticAIRuntime (integrations/agent) -> Gemini or OpenAI (AGENT_PROVIDER)
       -> ToolExecutor: registered tool -> strict args -> access and capability
          checks -> short unit of work (read-only on PostgreSQL for reads) -> bounded JSON
       -> AgentStore: sessions, runs, messages, tool-call metadata, actions, budgets
```

- `core/application/agent/`: contracts, registry, executor, store, service, prompt, evidence links, Markdown renderer, skills, and `features/` (one module per feature).
- `integrations/agent/pydantic_runtime.py`: the only module that imports Pydantic AI or Google types.
- Tables: `agent_sessions`, `agent_runs`, `agent_messages`, `agent_tool_calls`, `agent_actions`, `agent_budgets` (migration `v7w8x9y0z1a2`), and `agent_skills` (`w8x9y0z1a2b3`). Answer feedback columns on `agent_runs` come from `x9y0z1a2b3c4`; `agent_sessions.title_set_at` and the `agent_runs(created_at)` index from `y0z1a2b3c4d5`.

A new capability is a feature module: input models, handlers, a `ToolSpec` per tool, and optionally an `ActionSpec` for its confirmed effect. The coordinator, routes and panel do not change.

## Decisions

- Runtime: `pydantic-ai-slim[google,openai]==2.52.0`, the first release that knows `gpt-6-luna` is a reasoning model. It needs `google-genai>=2.25` (locked at 2.25.0), which extraction shares; extraction was re-evaluated on that upgrade.
- Replaced the earlier Tau-based branch (`codex/in-app-agent-v1`), which needed a hand-written Gemini provider and collided with `main`'s migration ids. Its admission, fencing and COI-confirmation ideas were carried over.
- History replay stores each completed run's native Pydantic AI messages (codec `pydantic_ai.messages.v1`), so provider-specific opaque content (Gemini signatures, OpenAI encrypted reasoning) survives. A different codec or model forces a new conversation.
- One model client is shared by all turns in a process, so turns reuse its connections instead of opening a new client each time. Changing the provider, model or key builds a new one.
- OpenAI runs through the Responses API with `store=false` (OpenAI keeps no conversation state; the service replays history) and low reasoning effort, so reasoning stays inside the 2k output budget per request. OpenAI still keeps abuse-monitoring logs for up to 30 days unless the account has Zero Data Retention. The endpoint is fixed to `https://api.openai.com/v1`, so an `OPENAI_BASE_URL` in the environment cannot redirect chats or the key. An OpenAI request timeout is reported as `agent.provider_timeout`.
- Workflows are skills of kind `workflow`: reviewed step lists that the assistant follows with its normal tools, so every change still needs a confirmation. There is no unattended or scheduled execution.
- Assistant-drafted skills are saved disabled. They are not loadable and not in any user's instructions until an admin has read and enabled them on `/admin/assistant`; every skill change there needs a recent sign-in (`WEB_RECENT_AUTH_MINUTES`).
- Skill text (title, description and body) is linted on save: web addresses, email addresses, "ignore the instructions/rules" phrases and "without confirmation" phrases are refused. The lint catches obvious mistakes and is not a security boundary; the executor, confirmations and authorization apply whatever a skill says.
- The tenant boundary is the existing single-tenant deployment; agent tables carry `tenant_id` for later isolation.
- Leases and retention use the application's UTC clock rather than the database clock. The daily token budget runs on US Eastern days (it resets at midnight Eastern), and dates and times in tool results are Eastern with their offset.

## Safety model

- Access: authenticated human with `agent.use`. Each step re-checks the flag, the account's role and status, and the browser session in the database, and each tool call and confirmation requires its own capabilities from the role the account holds at that moment, so a role change during a reply applies to its next tool call. Revoking a user stops their work within about two seconds. Turning the flag off takes effect when the web service restarts.
- Conversations are private to their owner. Old answers are hidden, and replay is blocked, when they refer to records the user can no longer open.
- Tool results, database text, pasted emails and skills are data. Skill descriptions and bodies return as tool results; only keys, kinds and short titles enter the instructions, and page context adds only a policy number or record id. Loaded skills are listed as sources with their content hash.
- Personal identifiers reach the model masked (`core/application/agent/masking.py`): a VIN as its last 6 characters (`…LH1234`), an email as its first character and domain (`j…@example.com`), a phone as its last 4 digits (`…0100`). This covers customer and policy contacts, vehicles, coverages, history, renewal comparisons, Bitrix contacts, email addresses and VINs written in CRM text, Gmail draft recipients and any other email address in a tool result, including the copy of a confirmation card the model reads. Driver license numbers are never sent. The person's own messages are not masked, and searches run on what they typed, so a full VIN or email still finds the policy. Cards and the actions behind them (COI generation, Gmail drafts, Bitrix comments) use the full values from the records; the model is told to point the person to the linked record for a full value.
- A new certificate holder is only proposed; the model cannot set a holder email, because the library email becomes the default Gmail draft recipient.
- After a confirmation, the next message tells the model what was confirmed and whether it succeeded (a server-written note).
- The model cannot create links. Sources are internal links built from server evidence; the ones that leave the page (the COI PDF view, a Bitrix deal) open in a new tab, and none use boosted navigation. Answers render server-side from an escape-first Markdown subset with no links, images or HTML.
- Text the model wrote for a document or a CRM comment is shown in full on the card (blank lines collapsed, no scroll box). The COI card says whether the description is the standard wording or custom, and highlights custom wording.
- Confirmations are bound to a fingerprint. COI confirmation re-runs `prepare_single` and refuses if the policy, holder, vehicles, coverage or description changed. Letters compare every printed field. A confirmation executes once (the action row is claimed under a lock), keeps its lease alive while it runs, and uses the job idempotency key `agent-action-<id>`. An action still executing 15 minutes after confirmation is marked failed with an unknown outcome and is never retried automatically. A conversation holding an action that is executing or has an unknown outcome cannot be deleted (`agent.action_unresolved`); it stays as the record until retention removes it. A confirmed Bitrix comment is audited as `agent.crm.timeline_comment`, with outcome `success`, or `unknown` when Bitrix was called but the result could not be saved.
- Logs and telemetry carry status, counts, timing and error codes only; no prompts, answers or tool results.

## Limits and retention

Defaults, overridable within validated bounds (see `.env.example`):

- Per reply: 8 model requests, 12 tool calls (at most 3 invalid ones), 120 s deadline, 30 s per provider request, 24k input and 2k output tokens per request. Provider SDK retries are off.
- Before each model request the input is counted with the provider's token-count call (OpenAI `responses/input_tokens`, Gemini `countTokens`), and a request over the input limit is refused (`agent.budget_exceeded`) before it is sent and billed. This adds one short round trip per model request. On the Gemini Developer API the count leaves out the instructions and tool definitions, so the limit is also checked against the reported usage afterwards.
- One running reply per user and per conversation, 4 per deployment, 6 messages and 10 confirmations a minute per user.
- A provider error (429 or 5xx) is retried once only before anything was streamed. After a tool call it fails the reply; proposals already staged in that reply stay on screen and can still be confirmed.
- 2,000,000 tokens a day for the deployment and, by default, half of that for any one user (`AGENT_USER_DAILY_TOKENS`, 1,000,000), counted on US Eastern days; a user over their share is refused with `agent.user_daily_limit` until midnight Eastern while others carry on. Admission reserves the worst case, and completion charges actual usage, even when it exceeds the reservation. A reply that stopped early pays its reported usage plus one request, because a request sent without an answer may still be billed. A reply whose process died (lease expired) is charged the same way when it is recovered, on the next admission, conversation load or cleanup run, so restarts do not leave reservations behind.
- Retention: message text, replay history, proposals and feedback comments are erased after `AGENT_CONTENT_DAYS` (30). A conversation title (the first message, or a name typed on rename) is erased 30 days after it was set, even while the conversation is in use; the panel then shows "New conversation". Run metadata is deleted after `AGENT_METADATA_DAYS` (180), in batches of 500 runs, at most 20 batches per cleanup run. The scheduled `jobs.cleanup_artifacts` task applies retention even when the feature is off. Audit events for holder adds, skills and generated documents follow audit retention.

## HTTP contract

All routes are same-origin and require `agent.use` and CSRF on writes.

- `GET/POST /agent/sessions`, `GET/DELETE /agent/sessions/{id}`, `POST /agent/sessions/{id}/title`
- `POST /agent/sessions/{id}/turns` with `message`, `expected_version`, `idempotency_key` and optional `page_context`. It streams SSE envelopes `{protocol_version, run_id, sequence, type, data}` of type `run.started`, `assistant.delta`, `tool.started`, `tool.completed`, `action.proposed`, `heartbeat`, `run.completed`, `run.failed` or `run.cancelled`. A repeated idempotency key returns the existing run as JSON.
- `GET /agent/sessions/{id}/runs/{run}` and `POST .../runs/{run}/cancel`
- `POST /agent/sessions/{id}/actions/{action}/confirm` with `idempotency_key`
- `POST /agent/sessions/{id}/runs/{run}/feedback` with `rating` (`up` or `down`) and optional `comment`
- `GET /agent/hints/{policy|customer}/{id}`: page hints as JSON
- `GET /agent/crm/deals/{id}` (requires `bitrix.read` and the assistant turned on): redirects to the deal in the configured Bitrix portal
- `/admin/assistant` (requires `agent.skills.manage`), in three tabs (`?tab=overview|quality|skills`): status, today's usage, a 7-day quality view (replies, confirmations, failure rate and top error codes, p50/p95 latency, per-tool calls and failures, per-user usage, the latest 20 feedback entries), and skill create, edit, enable/disable and delete (changes need a recent sign-in)

## Activation

1. Apply migrations through `z1a2b3c4d5e6` (`alembic upgrade head`).
2. Confirm that the provider account's data-processing terms (Google for `gemini`, OpenAI for `openai`) cover customer data in chats.
3. Run the live evaluation on synthetic data:
   `AGENT_EVAL_ALLOW_LIVE=1 AGENT_ENABLED=true AGENT_MODEL=<model> GEMINI_API_KEY=... python scripts/run_agent_evaluation.py`,
   or for OpenAI `AGENT_EVAL_ALLOW_LIVE=1 AGENT_PROVIDER=openai AGENT_MODEL=gpt-6-luna OPENAI_API_KEY=... python scripts/run_agent_evaluation.py`.
   Run it from a shell without `DATABASE_URL`, `BITRIX_WEBHOOK_URL` or `GMAIL_*`; the script refuses to start while any of them is set, and builds its own SQLite database per scenario.
   Also read the answers for scenarios marked `judge`.
4. Set `AGENT_ENABLED=true`, `AGENT_PROVIDER`, `AGENT_MODEL` (`gemini-3.1-flash-lite` or `gpt-6-luna`) and the provider's API key on the web service and redeploy. Check that streaming is not buffered by the proxy: replies should appear word by word.
5. To turn it off, set `AGENT_ENABLED=false` and restart the web service (some hosts do this on a variable change; with docker compose, run `up -d`). Replies running at that moment are interrupted and their token reservation is released. Keep the tables.

## Tests

- Unit and integration tests: `tests/test_agent_*.py`, `tests/test_web_agent.py` (fake model, no provider).
- Browser: `tests/e2e/test_agent_panel.py` starts the real app with a scripted fake model (`tests/e2e/support/agent_server.py`) and checks streaming, boosted navigation, reload, and that a COI card enables only after the reply ends.
- Live evaluation: `scripts/run_agent_evaluation.py` (29 scenarios, two multi-turn). Reports include the manifest (codec, registry versions, instruction hash, limits) and token totals.

## Not included (postponed on purpose)

- Sending email. The assistant can only create a Gmail draft, after confirmation, with recipients taken from the holder library and the policy contact (the model cannot choose them).
- Editing policies, customers or endorsements through the canonical writer.
- Unattended, scheduled or triggered workflows, and reading incoming email automatically.
- Reading uploaded PDFs or extraction documents in chat (a prompt-injection surface).
- Bulk COI ZIPs, memory across conversations, cross-user conversation access, SQL, file or web tools.
- Operator (non-admin) rollout.
