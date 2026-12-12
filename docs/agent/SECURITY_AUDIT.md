# In-app assistant security audit

Audit of branch `feat/in-app-agent` at commit `2056a60`, against `main`.
Date: September 25, 2026. Status: findings recorded; **Phase 1 complete**: code fixes H1, H2, M1, M2, M4, M5,
M6, M10 (M4 also closes L14), decisions M3 and M7 recorded. **Phase 2 complete** (October 5, 2026,
branch `fix/assistant-phase2-security`): M8, M9, L4, L8, L12, L13 and I10 fixed, with L1 and I4 from
Phase 3. The rest of Phase 3 remains open.

The assistant is not ready for production as-is. There are 0 Critical, 2 High, 10 Medium,
16 Low and 10 informational findings. No way was found to bypass authorization or the
human confirmation step. The gaps are in data minimization, logging, budget accounting and
operational controls.

Scope: 83 files, about 12,900 added lines. That covers the assistant backend, three
migrations, web routes, the chat panel, and the Bitrix24 and Gmail integrations. The
assistant is disabled by default (`AGENT_ENABLED=false`), has never run in production,
and no live Gemini evaluation has been run.

"Verified" means a script, test or database probe showed the behavior. "Reasoned" means
it follows from the code but was not executed.

## High

### H1. Evaluation script can run against production data

- **Where:** `scripts/run_agent_evaluation.py:233`. It creates its database through
  `tests/agent_support.py` `make_engine`, which calls `init_db`, which reads
  `core/db_config.py:10`.
- **Problem:**
  - The script sets only `SQLITE_DB_PATH`, and `DATABASE_URL` takes priority over it.
  - `BITRIX_WEBHOOK_URL` and the Gmail settings are also left in place.
- **Scenario:** the "synthetic" live evaluation (Activation step 3) is run from a shell
  that holds production settings. The script then inserts test customers, policies and
  an `admin@example.com` user into production. Gemini reads real records and live
  Bitrix contacts.
- **Evidence:** verified. With `DATABASE_URL` set to PostgreSQL, `resolve_database_url`
  returned the PostgreSQL URL.
- **Fix:**
  - Refuse to start when `DATABASE_URL`, `BITRIX_WEBHOOK_URL` or any `GMAIL_*` is set.
  - Build the engine from an explicit `sqlite:///` URL in a temporary folder.
  - Add a test.
- **Status: fixed.** `main()` refuses a live run while any of those settings is set
  (`refused_live_settings`). `make_engine` now calls `init_sqlite_db`, which builds the
  engine for the given file and never consults `DATABASE_URL`; the same applies to every
  agent test that uses it. Tests: `test_live_runner_refuses_production_settings`,
  `test_synthetic_engine_ignores_database_url` in `tests/test_agent_eval_scenarios.py`.

### H2. Interrupted replies never release their token reservation

- **Where:** `core/application/agent/store.py:345` (`recover`) and `:889`
  (`purge_agent_data`).
- **Problem:** each reply reserves 8 × (24,000 + 2,000) = 208,000 tokens of the
  2,000,000 daily budget. A reply that ends normally settles its reservation. A reply
  marked *interrupted* never does.
- **Scenario:** about 10 replies are cut off by a redeploy, restart, out-of-memory kill
  or database blip. Every user then gets `agent.daily_limit` until midnight UTC. No
  attacker is needed.
- **Evidence:** verified on PostgreSQL. A run was admitted, its lease expired, and
  `recover()` ran. The run ended *interrupted* with 0 model requests, and the budget
  still held 208,384 tokens.
- **Fix:**
  - When a run is interrupted, charge what was recorded plus at most one request.
  - Do this under the budget lock (budget row before run rows), and only for the day
    the reservation was booked.
  - Add a test.
- **Status: fixed.** `interrupt_expired_runs` in `store.py` is shared by `recover()` and
  `purge_agent_data`. Per tenant it locks the budget row, then the expired run rows,
  charges `interrupted_charge` (recorded usage plus one request, capped at the
  reservation) and refunds the difference when the budget row is still on the booking
  day. Tests in `tests/test_agent_service.py`:
  `test_interrupted_run_releases_all_but_one_request_of_its_reservation`,
  `test_cleanup_task_releases_interrupted_reservations_too`,
  `test_interrupted_run_from_an_earlier_day_does_not_touch_todays_budget`. Verified on
  SQLite; the PostgreSQL probe was not re-run. A run that outlives midnight still keeps
  its reservation in the new day (L16).

## Medium

| ID | Where | Problem and scenario | Fix | Evidence |
| --- | --- | --- | --- | --- |
| M1 | `features/policy.py:213`, `policy_history_mapping.py:232` | For driver or vehicle changes, history returns the full old and new lists, including `license_number`. Asking "what changed on this policy?" sends license numbers to Gemini, where they are replayed for up to 12 later turns. `policy_get` omits them on purpose. | Filter history changes through the same allowlist as `policy_get`. Add a regression test. | Verified. **Fixed:** `policy_history` keeps only `full_name` and `is_excluded` per driver and drops `license_number` keys anywhere in a change value. Test: `test_policy_history_omits_license_numbers_from_driver_changes`. |
| M2 | `executor.py:148`; `service.py:302, 313, 334, 562, 588`; `core/db_config.py` | These places use `logger.exception`, which logs the exception text. Database error text includes bound query values: a searched name, VIN, policy number or message text. A slow search that hits the 5 s statement timeout logs them. This breaks the AGENTS.md rule against logging such data. | Set `hide_parameters=True` on the PostgreSQL engine. In assistant code, log the exception type and stack without the exception text. | Verified. **Fixed:** `engine_kwargs` sets `hide_parameters=True` for PostgreSQL; the six sites and `plugin.py` retention error handlers call `log_failure` (`core/application/agent/logs.py`), which logs the exception class and file/line/function frames only. Tests: `test_tool_failures_log_the_exception_type_but_not_its_text`, `test_retention_failures_log_exception_type_without_text`, `test_postgres_engines_hide_bound_parameters_in_errors`. |
| M3 | `core/platform/runtime.py:396`, `docs/CONFIGURATION.md:165`, `IN_APP_AGENT.md:72` (since removed; activation now in `docs/OPERATIONS.md`) | The flag is re-read from the process environment, which cannot change while the process runs. Turning the assistant off therefore needs a restart. The docs promise "within about two seconds, without a deploy". | Either move the switch into a database setting that admins can flip on `/admin/assistant`, or correct the docs. This needs a decision. | Verified (code). **Decided (September 26, 2026): correct the docs.** A restart-to-disable switch is enough for an admin-only beta; turning the assistant off is a variable change plus restart. `CONFIGURATION.md` and `IN_APP_AGENT.md` now say so. |
| M4 | `skills.py:212`, `features/skills.py` | A skill drafted by the assistant becomes active as soon as an admin presses Save. Every active skill's description is put in every user's system instructions. Injected email or CRM text can therefore become a standing instruction for all users. It cannot add tools or skip confirmations. The skill lint is easy to evade: `hxxps://`, `[at]`, look-alike letters. | Save drafted skills as disabled until an admin enables them. Keep descriptions out of the instructions. Require a recent sign-in for skill changes. | Verified (code). **Fixed:** `save_skill` creates the skill with status `disabled` (not loadable, not in the catalog) and the card says so; `skill_catalog_text` lists key, kind and an 80-character title only, and `skill_load` returns the description as data; titles are linted too; the four skill-changing admin routes use `require_recent_http_capability`. The lint remains a hint, not a boundary. Tests: `test_assistant_drafted_skill_is_saved_disabled_until_an_admin_enables_it`, `test_skill_titles_are_linted_like_the_rest`, `test_skill_changes_need_a_recent_sign_in`. |
| M5 | `web/static/css/agent.css:302`; `features/coi.py` description (1,500 chars); `features/bitrix.py` comment (1,000 chars) | Long model-written text is shown in a 220 px scrolling box. "Standard wording" at the top can hide broader coverage wording 300 blank lines below, and the certificate then misstates coverage (an E&O risk). A Bitrix comment can hide a BBCode image link that loads when staff open the deal. | Collapse blank lines. Show the full text, or enable the confirm button only after the user scrolls to the end. Highlight COI wording that differs from the default. Reject links and BBCode in comments. | Verified (input + CSS). **Fixed:** `collapse_lines` (`core/application/agent/text.py`) trims lines and keeps at most one blank line in COI descriptions and Bitrix comments before staging; the card shows long fields in full (no scroll box); the COI card adds a Wording field (Standard / Custom) and highlights a description that differs from the standard text; comments with web addresses or `[tags]` are refused as invalid arguments before the deal is even read. Tests: `test_card_collapses_blank_lines_that_could_hide_wording`, `test_card_shows_the_full_printed_description_and_flags_custom_wording`, `test_comments_with_links_or_bbcode_are_refused_before_staging`, `test_comment_blank_lines_are_collapsed_so_the_card_shows_everything`, browser `test_coi_card_enables_after_the_reply_and_generates_once`. |
| M6 | `store.py:480`, `:936` | A conversation's title is its first 64 characters, often a customer name or policy number. It is erased only after the whole conversation has been idle for 30 days, so a conversation that stays in use keeps it indefinitely. | Erase the auto-title when its source run passes the content cutoff. Treat renamed titles as content too. | Verified. **Fixed:** `agent_sessions.title_set_at` (migration `y0z1a2b3c4d5`) records when a title was set, by the first message or a rename; the cleanup erases any title older than the content cutoff whether or not the conversation is still in use. Test: `test_retention_erases_titles_from_when_they_were_set_even_in_active_chats`. |
| M7 | `integrations/agent/pydantic_runtime.py:212`, `core/platform/production.py` | The assistant calls the Gemini Developer API with the key it shares with extraction. Data use depends on the Google project's billing tier and terms, and nothing checks either. Any model name is accepted, including previews. | Record a decision: a paid project with Google's data-processing terms, or Vertex AI. Consider a separate key and an allowlist of approved models. | Reasoned. **Decided (September 26, 2026):** the Gemini project is on the paid tier, so customer data is covered by Google's paid-service data terms (not used for training). The shared key and the model name remain as configured; a separate key and a model allowlist are optional hardening. |
| M8 | `store.py:464` | There is only a deployment-wide daily budget. One account can use all of it (6 messages a minute, up to 208,000 tokens each). | Add a per-user daily cap. | Reasoned. **Fixed:** `AGENT_USER_DAILY_TOKENS` (default half of `AGENT_DAILY_TOKENS`, never below one reservation; an explicit value must lie between one reservation and the daily budget). Under the budget lock, admission sums the user's charged and reserved tokens since midnight US Eastern (`ix_agent_runs_user_created`, no migration) and refuses with `agent.user_daily_limit`. Tests: `test_one_user_cannot_use_another_users_share_of_the_daily_budget`, `test_user_daily_tokens_default_to_half_the_budget_and_are_bounded`. |
| M9 | `pydantic_runtime.py:124`, `store.py:760` | The per-request input limit is checked against reported usage after the request is sent. A failed reply's charge is also capped at its reservation. Actual spend can therefore exceed what is recorded. | Count tokens before each request, and remove the reservation cap on failed replies. | Verified (library source). **Fixed:** the runtime sets `count_tokens_before_request` whenever the model implements `count_tokens`; both production models do (Gemini `countTokens`, Anthropic `messages/count_tokens`), so an oversized request is refused with `agent.budget_exceeded` before it is sent. Cost: one extra round trip per model request. On the Gemini Developer API the count omits instructions and tool definitions, so the after-response check still applies there. `_charge` and `interrupted_charge` no longer cap at the reservation; `finalize` adds spend beyond it to the budget row. Tests: `test_an_oversized_request_is_refused_before_it_is_sent`, `test_oversized_input_fails_the_reply_before_the_model_is_called`, `test_reported_usage_beyond_the_reservation_is_charged_in_full`, `test_interrupted_charge_is_not_capped_at_the_reservation`. |
| M10 | `store.py:925` | The retention update has no "not already erased" condition, so every cleanup rewrites every run aged 30 to 180 days. The first large purge also builds an unbounded id list. | Only touch rows that are not yet erased. Delete in batches. Index `agent_runs(created_at)`. | Verified. **Fixed:** the content sweep selects only runs whose `request_digest` is still set (cleared by the sweep; JSON columns are set to SQL NULL), so a second sweep writes nothing. Deletes run in batches of 500 ids, at most 20 batches per call. `ix_agent_runs_created` added in `y0z1a2b3c4d5`. Tests: `test_retention_erases_old_content_and_keeps_recent`, `test_retention_deletes_in_bounded_batches`. Migration exercised down and up on SQLite; not yet on PostgreSQL. |

## Low

| ID | Finding | Where | Fix |
| --- | --- | --- | --- |
| L1 | The Markdown italic pattern is quadratic: 0.45 s at 12,000 characters and 4.9 s at the 40,000 cap. | `markdown.py:16` | Use a linear pattern, lower the cap, and render off the event loop. **Fixed:** an italic span no longer contains `*`, so the pattern is linear; the worst case at the cap renders in about a millisecond, so the cap and the event loop were left as they are. Tests: `tests/test_agent_markdown.py`. |
| L2 | Oversized record ids return 500 instead of 400. | `web/routes/agent.py:41`, `:186` | Add an upper bound. |
| L3 | The browser link filter accepts `/\evil.com`. Links are built by the server, so this filter is a backup layer only. | `agent.js:188` | Compare the resolved origin with the page origin. |
| L4 | Contacts and full VINs go to the model whenever the model asks for them (`include_contacts` is set by the model). Bitrix contacts always include email and phone. | `features/customer.py`, `features/bitrix.py`, `features/policy.py` | Mask by default. **Fixed** (decision: mask always): `core/application/agent/masking.py` keeps a VIN's last 6 characters (`…LH1234`), an email's first character and domain (`j…@example.com`) and a phone's last 4 digits (`…0100`). Applied to customer and policy contacts, vehicles, coverages, history (by field name, at any depth), renewal comparisons, Bitrix contacts, emails and VINs in CRM text, Gmail draft recipients and the issuance log; the executor also masks any email left in a tool result or in the model's copy of a confirmation card. Cards and confirmed actions use the full record values; searches run on what the person typed. Tests: `tests/test_agent_masking.py`, `test_tool_results_never_carry_full_vins_emails_or_phones`, `test_contacts_are_minimal_and_masked`, `test_gmail_draft_recipients_are_masked_for_the_model_but_not_for_the_draft`. |
| L5 | Retention settings are read on the worker, but the docs say to set them on the web service only. | `worker/tasks.py`, `IN_APP_AGENT.md` (since removed) | Document for all services. |
| L6 | Feedback comments are visible to all admins, together with the author's email. | `insights.py:80` | Document this, or show ratings only. |
| L7 | Bitrix throttling is per client object, and a new object is created per call, so bursts can exceed 2 requests a second. | `runtime.py` `crm_client` | Share one throttled client. |
| L8 | The budget row lock is held while history is replayed, with no lock or statement timeout. | `store.py` `admit` | Take the lock last and set `lock_timeout`. **Fixed:** admission locks the conversation, does the idempotency, version, page, replay and notes work, and only then takes the budget lock; `finalize` and the retention sweep use the same order (conversation, budget, runs). On PostgreSQL the admission transaction sets `lock_timeout` to 2 s, and a lock timeout or deadlock answers `agent.busy`. Tests: `test_admission_replays_history_before_taking_the_budget_lock`, `test_duplicate_and_refused_admissions_never_take_the_budget_lock`, `test_a_lock_wait_timeout_during_admission_answers_busy`, and on PostgreSQL `test_admission_behind_a_held_budget_lock_answers_busy` (run locally). |
| L9 | Final bookkeeping after a browser disconnect runs in an unreferenced task, and no test covers this. | `web/routes/agent.py:273`, `service.py:576` | Keep a reference to the task and add a test. |
| L10 | Heartbeats are duplicated during tool calls, so a reply uses about 3 database connections. | `service.py:398`, `:513` | Send heartbeats from one loop only. **Fixed:** removed `_TurnRunner._watch` so only `_events()` heartbeats during tool execution, and combined the pre-tool heartbeat (cancel check + lease renewal) with `store.tool_started` in one unit of work. Tests: `test_slow_tool_runs_only_one_heartbeat_loop_and_combines_start_heartbeat`, `test_cancel_during_a_slow_tool_call_stops_the_run`. |
| L11 | `agent_actions.run_id` has no foreign key. | migration `v7w8x9y0z1a2` | Add the key in a new migration. |
| L12 | A conversation can be deleted while an action's outcome is unknown. | `store.py:175` | Block the delete while an action is executing. **Fixed:** deleting refuses with `agent.action_unresolved` while any action is executing or failed with `agent.action_outcome_unknown`; retention still removes it later. A confirmed remote action is audited as `agent.<action type>` with outcome `success` or `unknown`, without content. Tests: `test_a_conversation_with_an_unresolved_action_is_kept`, `test_a_posted_comment_whose_result_cannot_be_saved_is_not_retried`. |
| L13 | During a reply only `agent.use` is re-checked. This is safe while every capability is admin-only. | `service.py:93` | Re-check each tool's own capabilities. **Fixed:** `check_active` returns the current role's capabilities; the executor requires each tool's capabilities from them, and a confirmation requires its action's at admission and before it executes (`auth.missing_capability`). Tests: `test_a_role_change_mid_reply_refuses_the_next_tool`, `test_tools_require_their_capabilities_from_the_current_role`, `test_confirming_after_the_role_lost_the_capability_is_refused`. |
| L14 | Skill changes do not require a recent sign-in. | `assistant_admin.py:23` | Use the recent-sign-in check. **Fixed with M4.** |
| L15 | Dependencies are not hash-pinned. This is existing repository practice; the branch adds 8 packages. | `requirements.lock`, `Dockerfile` | Generate hashes and install with `--require-hashes`. |
| L16 | A reply that spans midnight UTC keeps its reservation in the new day. | `store.py:464`, `:705` | Refund against the booking day. |

## Informational

- **I1:** Evidence, hints and admin counts are not filtered by tenant. This is harmless
  while the app has a single tenant.
- **I2:** An id pattern is defined in `web/routes/agent.py` but not used; ids are checked
  only for length.
- **I3:** The open conversation id stays in browser storage after logout. It holds no
  content.
- **I4:** The Bitrix deal redirect ignores the assistant on/off flag. **Fixed:**
  `/agent/crm/deals/{id}` answers `agent.disabled` (403) when the assistant is off
  (`test_crm_deal_links_redirect_to_the_configured_portal`).
- **I5:** Two admin skill forms return raw JSON errors.
- **I6:** Unexpected internal errors are reported to users as "provider unavailable".
- **I7:** The COI action writes the PDF to storage inside a database transaction. The
  existing COI page does the same.
- **I8:** The Bitrix webhook is shared with the premium sync and has broad `crm` access.
  A dedicated least-privilege webhook user would be cleaner.
- **I9:** At DEBUG level the HTTP library logs the Bitrix URL, which contains the
  webhook token. This predates the branch; keep production at INFO or above.
- **I10:** Some cases have no test:
  - CSRF refusal on each individual route;
  - Markdown renderer unit tests;
  - a mid-reply stop when the flag is turned off;
  - refusal of the Bitrix comment tool without `bitrix.manage`.

  **Fixed:** `test_every_unsafe_agent_route_refuses_requests_without_csrf_proof` (each
  state-changing `/agent` route, for a missing or wrong token, a foreign Origin and a
  cross-site fetch; a guard test fails when a new unsafe route is not listed),
  `tests/test_agent_markdown.py`,
  `test_turning_the_assistant_off_mid_reply_stops_it_before_the_next_tool` and
  `test_comment_tool_without_bitrix_manage_is_unavailable_and_stages_nothing`.

## Controls verified sound

- **Access:** admin-only and deny-by-default. Pending, denied and system accounts are
  refused (tests).
- **Revocation:** revoking a user or session stops a running reply within about 2 s, and
  a pending confirmation is then refused (probe).
- **Isolation:** users cannot read or confirm each other's conversations or actions
  (probe; every store query filters by user and tenant).
- **No model-driven execution:** the model has no confirm or execute tool. The registry
  has 18 read tools and 7 prepare tools. Changes run only when a person presses the
  button.
- **Actions run once, for the exact proposal:**
  - a row lock and a pending→executing transition prevent a second run (the
    double-confirm probe was refused);
  - the stored fingerprint is re-checked;
  - COI, letters and Gmail recipients are rebuilt and compared at confirm time.
- **Remote actions:** a remote action whose result cannot be saved is never retried
  (test).
- **No built-in model tools:** no web search, code execution, URL fetch or MCP servers.
- **Tool arguments:** strict and bounded. Unknown or unauthorized tools are refused, and
  capabilities are re-checked on every call.
- **Read-only tools:** they run in `READ ONLY` transactions with a 5 s statement timeout
  on PostgreSQL.
- **No external calls inside transactions:** Gemini, Bitrix and Gmail are never called
  inside an open database transaction.
- **Output:** assistant output cannot inject HTML or script, and contains no links or
  images. A 20,023-case fuzz found no injection, and every browser sink was reviewed.
- **CSRF:** every write checks the token, the Origin allow-list and `Sec-Fetch-Site`.
  Probes with a missing token and a foreign origin got 403.
- **CSP:** unchanged, and no CSP violations were seen in the browser tests.
- **Streaming:** event types are set by the server and data is JSON-escaped, so model
  text cannot forge events.
- **Gmail:** drafts use only the signed-in user's token and are never sent. Recipients
  come from records only.
- **Secrets:**
  - The Bitrix webhook token never reaches errors, the model, the browser or the admin
    page.
  - No secret is shown anywhere; the admin page only shows whether a key is set.
- **Retention:** content is erased after 30 days and metadata deleted after 180, even
  when the assistant is off. M6 is the one gap.
- **Schema:** it matches the ORM (0 differences on fresh PostgreSQL), and the migrations
  downgrade and upgrade cleanly. Partial unique indexes enforce one running reply per
  user and per conversation.

## Data inventory

| Data | Stored in | Kept for | Sent to Gemini | Sent to Bitrix / Gmail |
| --- | --- | --- | --- | --- |
| User messages, pasted emails | `agent_messages`, conversation history | 30 days | Yes, each turn plus replay | No |
| Conversation title | `agent_sessions.title` | Unbounded while active (M6) | No | No |
| Assistant answers | `agent_messages`, history | 30 days | Yes, as history | No |
| Policy data (insured, address, VIN, drivers, coverages, premium) | History | 30 days | Yes, when read; VINs masked to their last 6 characters, license numbers never (M1, L4) | No |
| Customer email and phone | History | 30 days | Masked, on the model's request (L4) | No |
| Bitrix deal, timeline, contacts | History | 30 days | Yes; contact emails and phones, and emails and VINs in CRM text, masked (L4) | Read from Bitrix |
| Proposed actions | `agent_actions` | Payload cleared on execution or expiry; everything after 30 days | Summary only | Comment to Bitrix; COI PDF to the user's own Gmail draft |
| Feedback comments | `agent_runs.feedback_comment` | 30 days; admins can see them (L6) | No | No |
| Tool-call and run metadata | `agent_tool_calls`, `agent_runs` | 180 days | No | No |
| Agency skills | `agent_skills` | Until deleted | Descriptions every turn, body on load | No |
| Secrets (Gemini key, Bitrix webhook, Gmail tokens) | Environment; Gmail tokens encrypted in the database | n/a | No | Used only to authenticate |

## Dependencies and outbound hosts

- **New packages:** one direct dependency, `pydantic-ai-slim[google]==2.31.0` (MIT), and
  7 packages it pulls in:
  - pydantic-graph (MIT)
  - genai-prices (MIT)
  - griffelib (ISC)
  - httpx2 and httpcore2 (BSD-3-Clause)
  - truststore (MIT)
  - logfire-api (MIT, a no-op shim)
- **Licenses and vulnerabilities:** no copyleft licenses. `pip-audit` found no known
  vulnerabilities in the 115 locked packages.
- **Telemetry:** none is sent by default. `logfire` is not installed, and
  `opentelemetry-api` has no exporter.
- **Outbound hosts:** neither users nor the model can choose a host.
  - `generativelanguage.googleapis.com`
  - `api.anthropic.com` with `AGENT_PROVIDER=anthropic` (added after the audit; the base
    URL is fixed, so `ANTHROPIC_BASE_URL` cannot redirect it)
  - the configured Bitrix portal
  - `gmail.googleapis.com`
  - `genai-prices` can refresh prices from GitHub, but nothing calls that.

## Remediation plan

| Phase | Findings | Gate |
| --- | --- | --- |
| 1. Code fixes before an admin pilot | H1, H2, M1, M2, M4, M5, M6, M10 | Fixed, tested, re-reviewed |
| 1. Decisions before an admin pilot | M3 (database kill switch or corrected docs), M7 (Gemini data terms) | Decision recorded |
| 2. Before operator rollout | M8, M9, L4, L8, L12, L13, L14, I10 | Fixed, tested (October 5, 2026) |
| 3. Hardening backlog | Remaining Low and informational items | Tracked |

Open questions for IT:

- Is Google Gemini approved to process customer PII, including CRM contacts, under a
  paid project, or must the assistant use Vertex AI?
- Are 30 days for conversation content and 180 days for metadata acceptable?
- Should Bitrix writes use a dedicated least-privilege webhook user?
- Should admins see each other's feedback comments?

## Method and limitations

- **Method:** six independent reviews ran in parallel: authorization, LLM safety, web
  security, privacy and integrations, database and reliability, and supply chain and
  configuration. Every finding was then checked against the code, and the High and main
  Medium findings were re-verified separately.
- **Evidence:**
  - the full test suite: 1,758 passed, 27 skipped, browser tests excluded;
  - PostgreSQL tests and 2 browser tests;
  - `ruff`;
  - `pip-audit`;
  - a fresh PostgreSQL migrate, compare and roll-back;
  - targeted probes;
  - a renderer fuzz.
- **Not covered:**
  - a live Gemini model (tests use a scripted fake);
  - a real Bitrix portal or Gmail account;
  - production configuration, network and secrets;
  - load testing;
  - code outside this branch except where the assistant calls it.
- **Nature of the audit:** this is an AI-assisted code audit, not a penetration test of
  a deployed system.
