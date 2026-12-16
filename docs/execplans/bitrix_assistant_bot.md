# Answer staff questions in Bitrix chat with the in-app assistant

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds. It follows `docs/execplans/PLANS.md` (local, not checked in) and must be maintained in accordance with it.

Branch: `feat/bitrix-assistant-bot`, cut from `main` at `03563ee` on 2026-10-20.


## Purpose / Big Picture

TNI staff already live in Bitrix24, the agency's CRM and messenger. The application has an in-app assistant (a chat panel inside TNI Ops) that answers questions from the policy database and from Bitrix deals, but a person has to open TNI Ops in a browser to use it. After this change a staff member can open a one-on-one chat with a bot called "TNI Assistant" inside the Bitrix messenger, type "Which policies expire in the next 30 days?", and get the same answer the in-app panel would give, computed with the same tools and the same permissions, as that staff member.

Scope for this version, decided with the repository owner on 2026-10-20:

- Staff only, in the internal Bitrix messenger, in one-on-one chats. Customers in Bitrix Open Channels (the website chat widget, WhatsApp and similar) are out of scope; a customer-facing bot would need a different, much narrower tool set and is a separate project.
- Admins only. The assistant's existing rule stands: only roles that hold the `agent.use` capability may use it, and today that is only the admin role. Nothing in this plan widens access.
- Reading questions are answered in chat. Anything that changes data (generate a COI, a letter, a report, a Gmail draft, a Bitrix comment, a new holder or skill) is still only prepared; the bot replies with a link that opens the conversation in TNI Ops, where the person confirms with the existing button.

How to see it working at the end: run the bot process locally against the real Bitrix portal (or the fake used in tests), link your Bitrix account from TNI Ops, send the bot a question in Bitrix, and watch a reply arrive within a few seconds of the model finishing.


## Progress

- [x] (2026-10-20) Branch created; assistant, Bitrix integration and Bitrix chatbot API researched; scope decided (staff, admins only, one-on-one).
- [x] (2026-10-20) Milestone 1 code: `integrations/bitrix/bot_client.py`, `scripts/register_bitrix_bot.py` (dry run, `--apply`, `--smoke`, `--env-file`), `BitrixClient.call(..., retry_refused_only=True)` for sends, `tests/test_bitrix_bot_client.py` (28 passed); existing Bitrix and assistant tests unchanged (238 passed).
- [x] (2026-10-20) Live registration on the production portal: `--apply` returned bot id 676 (`BITRIX_BOT_ID=676`).
- [x] (2026-10-20) Milestone 1 live check passed: after fixing the staff filter (see Surprises), `--smoke` read the owner's one-on-one message and the bot answered "Connected." in Bitrix. Bot client tests: 34 passed.
- [x] (done, kept for the record) Milestone 1 live check steps (owner): create the `imbot` webhook, set `BITRIX_BOT_WEBHOOK_URL` and `BITRIX_BOT_TOKEN`, run `--apply`, set `BITRIX_BOT_ID`, message the bot, run `--smoke`, see "Connected." in Bitrix. Record the redacted event shape below.
- [x] (2026-10-20) Milestone 2: `core/bitrix_bot_models.py` (links, inbox, poller state), `agent_sessions.channel`, migration `f7a8b9c0d1e2`, `core/application/bitrix_bot/links.py`, the `/bitrix-chat` page and its Service status entry. Tests: links 10 passed, migration 1 passed (SQLite only; the PostgreSQL upgrade has not been run yet).
- [x] (2026-10-20) Milestone 3: `core/application/bitrix_bot/` (`inbox.py`, `dispatcher.py`, `bot.py`, `formatting.py`, `settings.py`), `worker/bitrix_bot.py`, `scripts/run_bitrix_bot.py`, inbox purge in `jobs.cleanup_artifacts`. Tests: dispatcher 16 passed, formatting 6 passed. Related existing suites: 485 passed; the only failures were 6 in `tests/test_agent_runtime.py` caused by `openai` missing from the local venv.
- [ ] Milestone 3 live check (owner): with the local web server and `scripts/run_bitrix_bot.py --env-file .env.local` running, get a link code at `/bitrix-chat`, send `/link XXXX-XXXX` to TNI Assistant, ask a question, see the answer with its "Checked:" line.
- [x] (2026-10-20) Milestone 4, partly: reply formatting (`formatting.py`), the prepared-action note and the `/link`, `/new` and `/help` commands are built and tested.
- [x] Milestone 4, remaining: dropped (2026-10-21); answers no longer link into TNI Ops, see the Decision Log.
- [x] (2026-10-20) Milestone 6 built: role `chat` and the Bitrix-only list on `/bitrix-chat` (add by Bitrix user ID, checked with `user.get`); `bitrix_bot_conversations` (one conversation per person and chat); group answers to mentions as replies; COI cards with a `confirm` button, confirmation through `AgentService.confirm_action`, PDF upload with `imbot.v2.File.upload` (holder add is also confirmable). Bot tests: 87 passed. Still to do: live check on the portal (group mention, button press, PDF upload), and the payload of a real button press, which the docs leave open.
- [x] (2026-10-20) Live: group welcome, group mention answer and the COI card worked on the portal. Command buttons did not: pressing one delivered no event to the fetch-mode bot, even with the `confirm` command registered (id 22), without `BLOCK`, and with `BOT_ID` on the keyboard and the button. The card button is now `ACTION: SEND`: it posts "Generate COI #4821" (or "Add holder #4821") as the person pressing it, with the bot mention in a group. The four digits come from the action id and also show on the card, so two waiting cards never confirm each other's certificate. A first "confirm <hex>" version worked in tests but the owner found the code ugly in chat. Bot tests: 91 passed. A typed `/confirm 1234` arrived as an ordinary message, not `ONIMBOTV2COMMANDADD`, so command events never reach this bot: the command registration, the command event parsing and the `command` inbox kind were removed (the hidden `/confirm` command, id 22, is still registered on the portal).
- [x] (2026-10-20) Live: holder add and Generate COI confirmed from Bitrix, PDF arrived in the chat. Owner asked for plainer chat text: the "Checked:" line is gone, cards show only Policy, Holder and Type (Name and Address for a holder) plus any highlighted field, the PDF arrives with "Here is your COI.", help and group texts are shorter, and Bitrix runs get a context line (`BITRIX_CONTEXT` in `core/application/agent/prompt.py`, from `agent_sessions.channel`) asking for short answers that do not repeat the card. Locally the holder library is empty, so every COI needed a holder add first; real data fixes that.
- Milestone 6 (owner request, 2026-10-20): Bitrix-only users, COI from chat, group mentions. Owner decisions: people without a TNI Ops account may use the bot; they can read everything the assistant reads and generate COIs; an admin adds each person; generated PDFs are uploaded into the Bitrix chat. Plan:
  - Access: new role `chat` (`policy.read`, `bitrix.read`, `agent.use`, `coi.compose`). An admin adds a Bitrix user on `/bitrix-chat`; that creates an approved `AppUser` with role `chat` and a reserved address `bitrix-<id>@bitrix.invalid` (no Google login can match it, and web sessions already refuse roles other than operator and admin) plus an active `BitrixBotLink`. Removing the person denies the user and clears the link.
  - COI: when a run prepares `Generate COI`, the bot sends a card (policy, holder, type, vehicles) with a button (planned as a registered command button; it is a `SEND` button now, see the progress entry above). A press from the linked asker confirms the action with `AgentService.confirm_action` (idempotency key from the event id), then uploads the PDF with `imbot.v2.File.upload`. Same path later for letters and reports.
  - Groups: a `bot`-type bot only receives group messages that mention it. Answer a mention from a linked, allowed person in the group; refuse others with one line. Conversations are kept per person and chat (new table instead of `bitrix_bot_links.agent_session_id`); the unmerged migration `f7a8b9c0d1e2` is amended since it never reached production.
- [x] (2026-10-21) Milestone 5, code: role `bitrix-bot` in `validate_production_environment` (needs the `BITRIX_BOT_*` settings, an HTTPS webhook and `WEB_PUBLIC_ORIGIN`; with `BITRIX_BOT_ENABLED=true` also `AGENT_ENABLED=true` and the provider key), `scripts/start.sh` and `scripts/migrate.sh`, a `bitrix-bot` compose service behind `--profile bitrix-bot`, the bot's logs split into stdout and stderr like the other roles, and the docs (`CONFIGURATION.md`, `OPERATIONS.md` with Railway steps, `IN_APP_AGENT.md`, both env examples). Also: a link code seen in a group message is cancelled (`codes_in`, `cancel_codes`); COIs sent in Bitrix are recorded as `bitrix_upload`; `scripts/register_bitrix_bot.py --avatar FILE` sets the profile picture. Main (#126 to #132) merged into the branch. PostgreSQL 17 (scratch cluster): `alembic upgrade head` from empty, `downgrade -1` and back, `verify_postgres_schema` passed, PostgreSQL suites 23 passed.
- [ ] Milestone 5, remaining: last successful poll time and pending inbox count on `/admin/assistant` (not built; Railway logs show polling for now); live smoke on Railway after the owner adds the service.


## Surprises & Discoveries

- Observation: the assistant is tied to a browser login today. `AgentService.check_active` (`core/application/agent/service.py`) re-reads the browser `WebSession` row on every step when `web_session_id` is set, and skips that check when it is `None`. A chat channel therefore needs its own revocation check or unlinking would not stop a running reply.
  Evidence: `service.py` lines 104-118 on `main` at `03563ee`.
- Observation: `app_users.bitrix_user_id` already exists but is filled by a best-effort email match of deal sales managers during the Bitrix sync (`core/application/notifications.py::link_app_users_to_bitrix`, called from `core/application/bitrix_sync.py::_link_staff`). It is good enough for notifications but not for deciding who is asking a question, because it trusts the email address on the Bitrix profile and covers only sales managers.
- Observation: Bitrix deprecated the first chatbot API (`imbot.register`, event `ONIMBOTMESSAGEADD`). New bots use Chatbots 2.0 (`imbot.v2.*`, event `ONIMBOTV2MESSAGEADD`). Its default event mode is `fetch`, where the bot polls for events instead of Bitrix calling a public URL, and the Bitrix docs recommend it because pushed events are not reliably retried.
- Observation: Bitrix BB-code has `[send=...]` and `[put=...]` tags that render as clickable buttons which post or insert text as whoever clicks them. Model text can repeat customer-written CRM comments, so any tag in model text must be neutralized, not just links.
  Evidence: `imbot.v2/messages/message-formatting.html`, read 2026-10-20.
- Observation: unacknowledged bot events have no documented retention, and inbound webhooks can carry an expiry date. A long outage of the bot process could lose messages, and an expired webhook stops the bot silently.
  Evidence: `imbot.v2/events/event-get.html` and `local-integrations/local-webhooks.html`, read 2026-10-20. Mitigation: the owner creates the webhook without an expiry; the bot process logs and exposes its last successful poll time (Milestone 5).
- Observation: on the real portal, opening a one-on-one chat with the bot produced an `ONIMBOTV2JOINCHAT` event as well as the message event, so join events are not only for groups. The first live smoke read the message but did not accept it as a one-on-one message from an employee, so the real payload differs from the documented one in a field the filter checks. `--inspect` was added to `scripts/register_bitrix_bot.py` to show the labels (never text, names or ids) and the exact refusal reasons.
  Evidence: owner's smoke run, 2026-10-20: "Read 2 event(s): 1 message, 1 join, 0 other".
- Observation: the production portal labels staff `user.type = "user"`, not the documented `"employee"`, and sends two undocumented booleans, `user.intranetUser` and `user.internalAccount`, both true for the owner. The owner's `externalAuthId` is `socservices` (social sign-in), so that field cannot identify staff. The staff filter now accepts type `user` or `employee` and requires `intranetUser` true, failing closed if Bitrix stops sending it. Real payloads also carry snake_case duplicates (`message.chat_id`, `message.author_id`), `message.params` as an empty list rather than an object, and `data.additionalMessages`.
  Evidence: `--inspect` on 2026-10-20: "refused because: user type is not employee", then `"type": "user"`, `"intranetUser": true`, `"internalAccount": true`; after the fix "accepted=True", and `--smoke` answered.
- Observation: the Celery worker runs two concurrent tasks by default (`CELERY_WORKER_CONCURRENCY=2`) and also runs ten-minute extraction jobs, so a chat reply queued behind extraction could wait minutes.


## Decision Log

- Decision: build the staff bot first, one-on-one chats only; no Open Channels bot.
  Rationale: the assistant can read every policy, customer, deal and contact. In an Open Channel anyone on the agency website could ask for another customer's policy. In a group chat every member would see an answer computed with the asker's access.
  Date/Author: 2026-10-20, repository owner and Claude.
- Decision: keep the assistant admin-only (`agent.use` unchanged).
  Rationale: owner's choice; trial with a few people before widening.
  Date/Author: 2026-10-20, repository owner.
- Decision: identify the person by an explicit one-time link code, not by email.
  Rationale: a code generated in TNI Ops (after a recent sign-in) and sent to the bot from Bitrix proves the same person controls both accounts. Email matching would let anyone who can change the email on their Bitrix profile, or any Bitrix administrator, speak as another TNI Ops user.
  Date/Author: 2026-10-20, Claude.
- Decision: receive events in `fetch` mode with one poller process, new service role `bitrix-bot`; do not add an inbound HTTP endpoint and do not use Celery for replies.
  Rationale: polling uses only outbound HTTPS, which keeps the application host-neutral (the company plans to move to private servers that Bitrix may not be able to reach), needs no signature verification of inbound calls, and is what Bitrix recommends for reliability. A dedicated asyncio process runs `AgentService`, which is asynchronous, directly and never waits behind extraction jobs. The cost is one more small always-on process.
  Date/Author: 2026-10-20, Claude.
- Decision: store each incoming message in a durable inbox table in the same transaction that advances the poll offset; process inbox rows separately; use `bitrix-event-<event id>` as the assistant's idempotency key.
  Rationale: a crash at any point neither loses a message (the offset only moves together with the inbox insert) nor runs the model twice for one message (the assistant's admission refuses a repeated idempotency key and returns the existing run, whose stored answer is re-sent).
  Date/Author: 2026-10-20, Claude.
- Decision: the bot uses its own Bitrix inbound webhook (`BITRIX_BOT_WEBHOOK_URL`, scope `imbot` only), separate from `BITRIX_WEBHOOK_URL` (scopes `crm`, `user_basic`).
  Rationale: each credential holds only the access it needs; the CRM tools keep using the existing webhook.
  Date/Author: 2026-10-20, Claude.


- Decision: `bitrix_bot_links.agent_session_id` is a single-column foreign key to `agent_sessions` with `ON DELETE SET NULL`; tenant and owner are enforced when the dispatcher reuses the conversation, through `AgentStore.owned`.
  Rationale: `agent_sessions` has a string primary key and no `(tenant_id, id)` unique key to point a composite key at. The link only remembers which conversation to continue; every read of it goes through the store's ownership check, and a deleted conversation simply starts a new one.
  Date/Author: 2026-10-20, Claude.
- Decision: purge old inbox rows both in the bot process (hourly) and in `jobs.cleanup_artifacts`.
  Rationale: question text is erased once a row is finished, and finished rows are deleted after seven days. The bot loop keeps that working where no scheduler runs (local testing); the scheduled job keeps it working while the bot process is stopped.
  Date/Author: 2026-10-20, Claude.
- Decision: test locally with a separate gitignored `.env.local`, not `.env`.
  Rationale: the owner's `.env` holds production settings (`APP_ENV=production`, and a Railway `${{Postgres.DATABASE_URL}}` reference that only Railway resolves), so the app cannot start locally from it. `.env.local` uses SQLite, inline jobs and the Gemini assistant, and copies only the keys the test needs.
  Date/Author: 2026-10-20, Claude.

- Decision: chat commands need a slash (`/help`, `/new`, `/link CODE`); someone not linked yet may also send `link CODE`.
  Rationale: the owner pointed out that bare words collide with questions. `help` and `new` only matched a whole message, but any message starting with "link" was read as a link code, so "link the COI to this deal" got "invalid code" and counted toward the five-wrong-codes lock. Before linking nothing reaches the assistant, so accepting `link CODE` there costs nothing.
  Date/Author: 2026-10-20, repository owner and Claude.
- Decision: point local testing at a copy, `insurance_data.local.db`, whose assistant tables were rebuilt with the current schema; leave `insurance_data.db` untouched.
  Rationale: the owner's `insurance_data.db` has assistant tables from an earlier version (`agent_turns`, `agent_messages.display_text`, no `agent_sessions.codec`), and SQLite `create_all` never alters existing tables, so creating any conversation failed with `OperationalError`. Dropping tables in the original file needs the owner's consent.
  Date/Author: 2026-10-20, Claude.
- Decision: bot answers carry no links into TNI Ops (record sources, the conversation link); only Bitrix CRM records stay linked. A prepared action that needs TNI Ops says so in plain text. The `#assistant=<id>` deep link in `agent.js` is no longer needed.
  Rationale: the owner noted that Bitrix-only people get links they cannot open. A group chat shows every answer to everyone in it, so the earlier per-asker rule still put staff links in front of Bitrix-only members.
  Date/Author: 2026-10-21, repository owner and Claude.

## Outcomes & Retrospective

Nothing yet.


## Context and Orientation

This repository is TNI Ops, an agency management system for TNI, an insurance agency focused on commercial auto. It is a FastAPI web application rendered with Jinja templates and HTMX, deployed on Railway, with PostgreSQL (schema managed by Alembic), Redis and Celery for background jobs. Production runs one container image in three roles chosen by the `SERVICE_ROLE` environment variable and dispatched in `scripts/start.sh`: `web` (uvicorn), `worker` (Celery worker) and `scheduler` (Celery beat, exactly one). `core/platform/production.py::validate_production_environment` refuses to start in production unless `SERVICE_ROLE` is one of those three.

The in-app assistant. Its user-facing description is `docs/IN_APP_AGENT.md`; read it first. In short:

- HTTP routes are in `web/routes/agent.py` under `/agent`. The turn endpoint `POST /agent/sessions/{id}/turns` validates a body (`message`, `expected_version`, `idempotency_key`, optional page context), builds a `TurnCommand`, calls `AgentService.admit`, then streams `AgentService.stream` to the browser as server-sent events.
- `core/application/agent/service.py::AgentService` is created per request by `core/platform/runtime.py::AppRuntime.agent_service(context, web_session_id=...)`. `admit` records the turn and reserves budget; `stream` yields event dictionaries: `run.started`, `assistant.delta` (text pieces), `tool.started`, `tool.completed`, `action.proposed` (a prepared change awaiting confirmation), `heartbeat` (every 2 seconds while work runs), then one of `run.completed` (with `text`, `html`, `sources`), `run.failed` (with `code`) or `run.cancelled`.
- `core/application/agent/store.py::AgentStore` owns the tables in `core/agent_models.py`: `agent_sessions` (a conversation, owned by `tenant_id` and `user_id`, with a `version` that increments on each turn), `agent_runs` (one turn; `idempotency_key` is unique per conversation and stored hashed), `agent_messages`, `agent_tool_calls`, `agent_actions`, `agent_budgets`, `agent_skills`. Admission refuses with `ConflictError` codes the dispatcher must handle: `agent.stale_version` (the conversation changed since the caller read its version), `agent.config_changed` and `agent.history_incompatible` (model or codec changed; start a new conversation), `agent.history_withheld` (history refers to records the user can no longer open), `agent.closed`, `agent.busy` (the user already has a reply running, or the deployment-wide limit of 4 is reached), `agent.rate_limit` (6 messages a minute), `agent.daily_limit`, `agent.user_daily_limit`, `agent.session_limit` (100 conversations per user). A repeated idempotency key with the same message returns an `Admission` with `duplicate=True` and the earlier run's id and status.
- Access: `core/application/context.py::RequestContext` is the caller snapshot (`user_id`, `role`, `capabilities`, `tenant_id`, which is 1 in this single-tenant deployment). `RequestContext.from_actor(AuditActor(user_id, email, role), role=role)` builds one, as `tests/agent_support.py::context_for` shows. `core/application/authorization.py` maps roles to capabilities; only `admin` has `agent.use`. `AgentService.check_active` re-checks on every step that the feature flag is on, the user is approved and still holds `agent.use`, and, for browser callers, that the browser session is alive.
- Tools are in `core/application/agent/features/`. "Prepare" tools stage an `agent_actions` row valid for 600 seconds; only the confirm endpoint in the web app executes it. Model output is a small Markdown subset (`core/application/agent/markdown.py`): paragraphs, `#` headings, `**bold**`, `*italic*`, inline code, bullet and numbered lists, pipe tables and fenced code; the model never produces links. Sources are server-built links from evidence (`core/application/agent/evidence.py::links`), each `{"label", "href", ...}` with `href` relative to the application.
- Tests run the assistant with a scripted fake model; see how `tests/test_agent_features.py` sets `runtime.agent_runtime_factory`.

The Bitrix integration. `integrations/bitrix/client.py::BitrixClient(webhook_url, timeout=..., retry_delays=...)` posts JSON to `{webhook_url}/{method}.json` through `call(method, payload)`, enforces HTTPS, spaces requests 0.5 seconds apart, retries on 429/5xx and `QUERY_LIMIT_EXCEEDED`, and caps responses at 10 MB. An inbound webhook is a secret URL of the form `https://<portal>.bitrix24.com/rest/<user id>/<code>/` that a Bitrix administrator creates under Developer resources, Other, Inbound webhook, choosing scopes. Today only `BITRIX_WEBHOOK_URL` exists (scopes `crm`, `user_basic`); nothing in the application receives calls from Bitrix.

The Bitrix chatbot API (Chatbots 2.0), as this plan uses it. Facts below come from the official pages under `https://apidocs.bitrix24.com/api-reference/chat-bots/chat-bots-v2/` (overview, quick start, `bot-register`, `event-get`, `events`, `entities`, `chat-message-send`, `message-formatting`, `chat-input-action-notify`, `chat-leave`) and `https://apidocs.bitrix24.com/limits.html`, read on 2026-10-20. They are restated here so this plan stands alone.

- A bot is a chat participant that people can message. Every `imbot.v2` method needs the `imbot` webhook scope. A webhook acts on behalf of the Bitrix employee who created it (the number after `/rest/` in its URL), within that employee's permissions, and a webhook can be given an expiry date.
- Registration: `imbot.v2.Bot.register` with `{"fields": {"code": "tni_assistant", "botToken": "<secret, at most 40 characters>", "type": "bot", "eventMode": "fetch", "properties": {"name": "TNI Assistant", "workPosition": "Assistant"}}}`. The bot id is in `result.bot.id`. Calling again with the same code and token returns the existing bot unchanged; the same code with a different token fails with `BOT_CODE_ALREADY_TAKEN`. A `bot`-type bot receives one-on-one messages and messages that mention it in groups.
- Every later call over a webhook passes `botId` and `botToken` as top-level parameters (`BOT_TOKEN_NOT_SPECIFIED` if the token is missing, `BOT_OWNERSHIP_ERROR` if it is wrong).
- Receiving: `imbot.v2.Event.get` with `botId`, `botToken`, `offset` (left out on the very first call) and `limit` (1 to 1000, default 100). The result is `{"events": [{"eventId", "type", "date", "data"}], "nextOffset", "hasMore"}`. Reading does not acknowledge anything; passing `offset` on the next call acknowledges every event with an id below it, and without it the same events come back. An empty queue answers `nextOffset: 0`. Bitrix recommends polling every 5 to 30 seconds when idle, at least 2 seconds apart when `hasMore` is true, and exponential backoff on errors. How long unacknowledged bot events are kept is not documented (user events are kept 24 hours).
- A message event, type `ONIMBOTV2MESSAGEADD`, has `data.message` (`id`, `chatId`, `authorId` which is 0 for system messages, `text` up to 20,000 characters, `isSystem`, `params`), `data.chat` (`id`, `dialogId`, `type`, `messageType` which is `P` for a private one-on-one chat, `entityType` which is `LINES` for Open Channels, `extranet`), and `data.user`, the author (`id`, `active`, `extranet`, `bot`, `connector`, and `type`, one of `employee`, `extranet`, `email`, `collaber`, `bot`). For a one-on-one chat `dialogId` is the other person's user id as a string; for a group it is `chat<number>`. In fetch mode values keep their JSON types (ids are numbers).
- `ONIMBOTV2JOINCHAT` fires when someone adds the bot to a chat; its `data` has `dialogId`, `chat` and `user` (who added it).
- Replying: `imbot.v2.Chat.Message.send` with `botId`, `botToken`, `dialogId` and `fields` (`message`, `urlPreview` which defaults to true, plus `attach`, `keyboard` and others this plan does not use). The result is `{"id": <message id>}`. A message holds at most 20,000 characters; longer text is cut and ends in "(...)". Formatting is Bitrix BB-code only, Markdown is not supported: `[b]`, `[i]`, `[u]`, `[s]`, `[url=...]text[/url]`, `[user=id]`, `[code]`, `>>` quote lines, line breaks as `\n`, and also `[send=...]` and `[put=...]`, which render as buttons that send or insert text when clicked. There is no client-supplied id that would let Bitrix drop a repeated send.
- "Typing": `imbot.v2.Chat.InputAction.notify` with `botId`, `botToken`, `dialogId`, optional `statusMessageCode` (`IMBOT_AGENT_ACTION_THINKING` shows a "thinking" status) and `duration` from 1 to 600 seconds.
- Leaving: `imbot.v2.Chat.leave` with `botId`, `botToken` and a group `dialogId`. There is no setting that stops people adding a `bot`-type bot to groups.
- Limits: 2 requests a second per application (HTTP 429 when exceeded); the portal-wide limit drains 2 requests a second with a burst of 50 on non-Enterprise plans and answers 503 `QUERY_LIMIT_EXCEEDED`; each request must finish within 60 seconds.

Terms used below. "Link": the record that a given Bitrix user is a given TNI Ops user. "Link code": a short one-time code shown in TNI Ops that the person sends to the bot to create a link. "Inbox": a table of received Bitrix messages waiting to be answered. "Poller": the loop that fetches events and fills the inbox. "Dispatcher": the part that takes inbox rows and answers them. "Lease": a row-level claim with an expiry time, so a crashed process's work can be picked up again.


## Plan of Work

### Milestone 1: talk to Bitrix as a bot

Goal: prove against the real portal that we can register the bot, receive a message, and reply, before building anything on top. At the end there is a client class, a registration script, and a throwaway smoke command.

Create `integrations/bitrix/bot_client.py` with `class BitrixBotClient`. It wraps a `BitrixClient` built from `BITRIX_BOT_WEBHOOK_URL` and adds `botId` and `botToken` to every call except registration. Methods: `register(code, name, work_position) -> int` (bot id), `events(offset, limit) -> EventBatch`, `send(dialog_id, text) -> int` (always with `urlPreview: false`), `thinking(dialog_id, seconds) -> None` (`InputAction.notify` with `IMBOT_AGENT_ACTION_THINKING`), `leave(dialog_id) -> None`. `events`, `thinking` and `leave` may use the normal retries. `send` posts a message nobody can take back, so it retries only when Bitrix explicitly refused the request (HTTP 429, or 503 with `QUERY_LIMIT_EXCEEDED`) and never after a timeout or a dropped connection, where the message may already be posted. Parse the event JSON into frozen dataclasses in this module (see Interfaces) so Bitrix field names never leak further in; a message whose `data.user.type` is not `employee`, or whose author is a bot, extranet, connector or inactive user, or whose chat has `entityType` `LINES`, is parsed with `accepted=False` and never reaches the assistant. When `nextOffset` is 0 (empty queue), keep the previously stored offset.

Create `scripts/register_bitrix_bot.py`: dry-run by default (prints what it would register), `--apply` registers code `tni_assistant`, name "TNI Assistant", position "Assistant", type `bot`, event mode `fetch`, and prints the bot id for `BITRIX_BOT_ID`. It refuses to run without `BITRIX_BOT_WEBHOOK_URL` and `BITRIX_BOT_TOKEN`, and never prints either.

Add `--smoke` to the same script: fetch events once, print only event types and counts, and if a one-on-one message is present reply "Connected." to that dialog. This is the live check; it needs the repository owner to create the webhook (scope `imbot`) and run it, because credentials are theirs to create.

Acceptance: unit tests with a fake HTTP session check request methods and payload shapes and that `send` is not retried; the owner runs the smoke and sees "Connected." in Bitrix. Record the real event JSON shape (with personal values removed) in `Surprises & Discoveries`.

### Milestone 2: schema and account linking

Goal: a TNI Ops admin can link their Bitrix account to their TNI Ops account and unlink it again.

Add to `core/agent_models.py`, with one new Alembic migration whose `down_revision` is the head at the time (it is `e6f7a8b9c0d1` on 2026-10-20; run `python -m alembic heads` to confirm, and never edit an existing migration):

- `agent_sessions.channel`: `String(16)`, not null, server default `'web'`, check `channel IN ('web', 'bitrix')`. `AgentStore.create` gains a `channel: str = "web"` parameter.
- `bitrix_bot_links`: `id`; `tenant_id` not null; `user_id` not null, foreign key `app_users.id` `ON DELETE CASCADE`; `bitrix_user_id` `String(32)` nullable; `code_hash` `String(64)` nullable; `code_expires_at` nullable; `agent_session_id` `String(36)` nullable, foreign key `agent_sessions.id` `ON DELETE SET NULL`; `linked_at`, `last_message_at`, `created_at`, `updated_at`. Unique `(tenant_id, user_id)`. Partial unique `(tenant_id, bitrix_user_id) WHERE bitrix_user_id IS NOT NULL`. Partial unique `code_hash WHERE code_hash IS NOT NULL`.
- `bitrix_bot_inbox`: `id`; `tenant_id`; `bitrix_event_id` `String(32)` not null; `kind` with check `IN ('message', 'join')`; `bitrix_message_id` `String(32)` nullable; `dialog_id` `String(32)`; `bitrix_user_id` `String(32)`; `is_private` boolean; `text` `Text` nullable (erased when finished); `status` with check `IN ('pending', 'processing', 'answered', 'ignored', 'failed')`; `attempts` integer default 0; `lease_expires_at` nullable; `run_id` `String(36)` nullable; `error_code` `String(80)` nullable; `received_at`, `finished_at`. Unique `(tenant_id, bitrix_event_id)`. Index `(status, received_at)` and `(tenant_id, bitrix_user_id, received_at)`.
- `bitrix_bot_state`: `tenant_id` primary key; `bot_id` integer; `next_offset` `String(64)` nullable; `lease_owner` `String(64)` nullable; `lease_expires_at` nullable; `updated_at`.

Create `core/application/bitrix_bot/links.py` with `create_link_code(session, context) -> str`, `link_by_code(session, bitrix_user_id, code) -> LinkResult`, `unlink(session, context)`, and `active_link(session, bitrix_user_id)`. A code is 8 characters from the alphabet `23456789ABCDEFGHJKMNPQRSTVWXYZ` shown as `XXXX-XXXX`, valid for 10 minutes, stored only as a SHA-256 hash, single use, and replaced when a new one is created. Linking refuses a Bitrix user already linked to a different TNI Ops user. Each create, link and unlink writes an audit event (`agent.bitrix_link_code`, `agent.bitrix_linked`, `agent.bitrix_unlinked`) through `core.application.audit_telemetry_support.record_audit` with no code values in metadata.

Add `web/routes/bitrix_chat.py`: `GET /bitrix-chat/status` (fragment), `POST /bitrix-chat/link-code` (requires `require_recent_http_capability(Capability.AGENT_USE)` and CSRF; returns a fragment showing the code and the exact text to send, "/link XXXX-XXXX"), `POST /bitrix-chat/unlink`. Add `web/templates/fragments/bitrix_chat_status.html` and include it as a "Bitrix chat" row in the Service status panel of `web/templates/shell/base.html`, next to the Gmail row, shown only when the user holds `agent.use` and the bot is configured. These are targeted HTMX fragments; keep CSP (no inline script), CSRF and explicit attribute inheritance as the rest of the shell does.

Acceptance: migration upgrades from the current head and on a clean database; tests prove code expiry, single use, hash-only storage, the conflict rule, recent-auth and CSRF enforcement, and that a non-admin cannot create a code.

### Milestone 3: the poller and dispatcher

Goal: a process that answers linked admins.

Create `core/application/bitrix_bot/settings.py::BitrixBotSettings.from_env()` reading `BITRIX_BOT_ENABLED` (default false), `BITRIX_BOT_WEBHOOK_URL`, `BITRIX_BOT_TOKEN`, `BITRIX_BOT_ID`, `BITRIX_BOT_POLL_SECONDS` (default 5, bounds 2 to 30), `BITRIX_BOT_IDLE_HOURS` (default 8, bounds 1 to 72), and `WEB_PUBLIC_ORIGIN` for links back to TNI Ops.

Change `AgentService` minimally: add an optional constructor argument `access_check: Callable[[Session], None] | None`, called at the end of `check_active`, and thread it through `AppRuntime.agent_service(context, *, web_session_id, access_check=None)`. The bot passes a check that raises `ForbiddenError(error_code="agent.access_revoked")` unless the link row still binds this Bitrix user to this TNI Ops user, so unlinking stops a running reply within about two seconds, exactly as revoking a browser session does today.

Create `core/application/bitrix_bot/poller.py`. One loop: take or renew the lease on `bitrix_bot_state` (30 seconds, owner is host name plus process id; if another live owner holds it, sleep and retry, which makes a second copy of the process harmless); call `events(offset)` with the stored offset; in one transaction insert an inbox row for each accepted `ONIMBOTV2MESSAGEADD` (kind `message`) and each `ONIMBOTV2JOINCHAT` (kind `join`), skipping system messages, the bot's own messages and event ids already present, and store the new offset; commit; wake the dispatcher; sleep 2 seconds if `hasMore`, otherwise `BITRIX_BOT_POLL_SECONDS`; on errors back off exponentially up to 60 seconds. Because Bitrix acknowledges events only when the next call passes the offset, an event is acknowledged only after its inbox row is committed. With `BITRIX_BOT_ENABLED=false` the loop only sleeps.

Create `core/application/bitrix_bot/dispatcher.py`. It claims pending rows oldest first, runs at most `AgentSettings.tenant_concurrency` at once, and never two rows for the same Bitrix user at the same time (that user's rows run in order). Claiming sets `processing`, `attempts + 1` and a 180-second lease (longer than the assistant's 120-second deadline). Rows whose lease expired go back to `pending`, or to `failed` after 3 attempts with an apology sent once. A row older than 30 minutes when claimed gets "I was offline and missed this. Please ask again." and no model call. For each row, in order:

1. A `join` row for a one-on-one chat: send a short welcome with the linking instructions (or "You're linked; ask me anything." when already linked). Status `answered`. A `join` row for a group, or a message in anything but a one-on-one chat: reply "I only answer in one-on-one chats." and leave the group. Status `ignored`.
2. Text is `/link <code>` (or `link <code>` from someone not linked yet): try to link; reply with the result. More than 5 failed link attempts from one Bitrix user in an hour are refused without checking the code (count recent inbox rows with `error_code = 'bitrix_bot.link_invalid'`).
3. No active link: reply with how to link ("In TNI Ops open Service status, Bitrix chat, Link, then send me: /link XXXX-XXXX"). Status `answered`.
4. `/help` or `/new`: reply with the command list, or start a fresh conversation (`/new <question>` also asks the question). Another slash word gets "I don't know /word". Without a slash these words are part of a question.
5. Otherwise run a turn as the linked user: build the `RequestContext` from the `AppUser` row; pick the link's conversation, or create one with `channel='bitrix'` when there is none, it was deleted, or `last_message_at` is older than `BITRIX_BOT_IDLE_HOURS`; if creating hits `agent.session_limit`, delete that user's oldest `bitrix` conversation that `AgentStore.delete` allows and retry once. Admit with idempotency key `bitrix-<message id>` and the conversation's current version. On `agent.stale_version` re-read and retry once; on `agent.config_changed`, `agent.history_incompatible`, `agent.history_withheld` or `agent.closed` start a new conversation and retry once. On a duplicate admission, wait for that run to finish if it is running and re-send its stored answer (add `AgentStore.run_reply(session_id, run_id)` returning the final assistant text and source links). Consume the stream: show "thinking" for 30 seconds at the start and renew it every 25 seconds while heartbeats arrive; remember `action.proposed` events; on `run.completed` format and send the reply (Milestone 4); on `run.failed` send a short message for the code. Then set `answered`, `run_id`, `finished_at`, `text = NULL`, and the link's `last_message_at`.

Create `worker/bitrix_bot.py` with `main()` that builds `AppRuntime`, validates settings, and runs the poller and dispatcher on one asyncio loop, stopping cleanly on SIGTERM (finish or release claimed rows). Add `scripts/run_bitrix_bot.py` as the local entry point.

Retention: the existing scheduled cleanup (`jobs.cleanup_artifacts`) deletes finished inbox rows older than 7 days and erases `text` of any row older than 1 day.

Acceptance: dispatcher tests with a fake bot client and the scripted fake model cover every numbered case above, a crash between "reply sent" and "row answered" (the reply may be re-sent once, the model is not called again), and unlinking during a run.

### Milestone 4: replies people can read

Create `core/application/bitrix_bot/formatting.py::to_bitrix(text, sources, actions, session_link) -> list[str]`. Rules: first replace every `[` with `(` and every `]` with `)` in model text, so the model can never produce a Bitrix tag (this matters beyond looks: `[send=...]` and `[put=...]` render as buttons that post text as the person who clicks, and `[url=...]` makes links; model text can echo CRM comments written by customers), and turn lines starting with `>>` into plain lines; rewrite `http://`, `https://` and `www.` in model text to `hxxp://`, `hxxps://` and `www(.)` so nothing the model wrote becomes a clickable link; then convert the Markdown subset to Bitrix markup (`**x**` to `[b]x[/b]`, `*x*` to `[i]x[/i]`, headings to a bold line, bullets to "• ", inline and fenced code to plain text, table rows kept as `a | b | c`). Sources become `[url=<WEB_PUBLIC_ORIGIN><href>]<label>[/url]` lines under "Sources:"; only these server-built links are clickable. If actions were proposed, add "I prepared: <label>. Review and confirm it in TNI Ops within 10 minutes: <link>" where the link is `<WEB_PUBLIC_ORIGIN>/#assistant=<conversation id>`. Split at paragraph boundaries into messages of at most 4,000 characters (Bitrix allows 20,000; shorter messages read better in chat), and send them in order.

In `web/static/js/agent.js`, on load, if `location.hash` is `#assistant=<uuid>`, open the panel on that conversation and clear the hash. The conversation belongs to the signed-in user, so another user's id simply fails to load.

Acceptance: formatting unit tests (brackets, defanging, every Markdown construct, splitting); a browser test in `tests/e2e/test_agent_panel.py` that opening `/#assistant=<id>` shows that conversation.

### Milestone 5: production, docs, and the live check

Allow `bitrix-bot` in `validate_production_environment` and `scripts/start.sh` (`exec python -m worker.bitrix_bot`); when `BITRIX_BOT_ENABLED=true` on that role, require `AGENT_ENABLED=true`, the provider key, `BITRIX_BOT_WEBHOOK_URL`, `BITRIX_BOT_TOKEN`, `BITRIX_BOT_ID` and an HTTPS `WEB_PUBLIC_ORIGIN`. Add the service to `deploy/docker-compose.production.yml` with `replicas: 1`. Document the variables in `.env.example` and `docs/CONFIGURATION.md`, the new role in `docs/OPERATIONS.md`, and the feature in `docs/IN_APP_AGENT.md` (including that answers are stored in Bitrix chat history and that the Bitrix webhook owner is shown as the creator of the bot). On Railway, the owner adds a service from the same repository with `SERVICE_ROLE=bitrix-bot` and the same assistant variables as `web`. The bot webhook should be created without an expiry date. Record the last successful poll time in `bitrix_bot_state.updated_at` and show it, with the count of pending inbox rows, on the overview tab of `/admin/assistant`, so a stopped bot is visible.

Acceptance: closure suite green; live smoke on the real portal (link, ask, receive; unlink, ask, get the linking instructions).


## Concrete Steps

All commands run from the repository root, `C:\Users\Lutfy\Projects\coi-app-tni`, in PowerShell.

    .\.venv\Scripts\python.exe -m alembic heads
    .\.venv\Scripts\python.exe -m pytest tests/test_bitrix_bot_*.py -v
    .\.venv\Scripts\python.exe -m pytest -m "not e2e and not e2e_slow"
    .\.venv\Scripts\python.exe -m ruff check .
    .\.venv\Scripts\python.exe -m ruff format --check .

Live steps, run by the owner with their credentials in `.env`:

    .\.venv\Scripts\python.exe scripts/register_bitrix_bot.py            # dry run
    .\.venv\Scripts\python.exe scripts/register_bitrix_bot.py --apply    # prints BITRIX_BOT_ID
    .\.venv\Scripts\python.exe scripts/register_bitrix_bot.py --smoke
    .\.venv\Scripts\python.exe scripts/run_bitrix_bot.py

Update this section with real transcripts as milestones complete.


## Validation and Acceptance

Behavior a person can check after Milestone 5, with the web server and `scripts/run_bitrix_bot.py` running locally, `AGENT_ENABLED=true` and `BITRIX_BOT_ENABLED=true`:

1. Message "TNI Assistant" in Bitrix before linking: the reply explains how to link and nothing is sent to the model (no new `agent_runs` row).
2. In TNI Ops as an admin, Service status, Bitrix chat, Link: a code appears. Send "/link XXXX-XXXX" to the bot: it replies that the account is linked. Sending the same code again fails.
3. Ask "How many active policies expire in the next 30 days?": a typing indicator appears, then an answer matching the in-app panel, with source links that open TNI Ops.
4. Ask it to prepare a COI: the reply says what was prepared and links to the conversation; the link opens the panel on that conversation with the confirm button.
5. Add the bot to a group chat: it says it only answers one-on-one and leaves.
6. Unlink in TNI Ops and ask again: the reply is the linking instructions.
7. A non-admin user who somehow obtains a link cannot get answers (`agent.access_revoked`).

Automated: all new tests pass; the closure suite `pytest tests/ -v --ignore=tests/test_accuracy.py` passes; Ruff is clean on changed files.


## Idempotence and Recovery

The registration script is safe to repeat; Bitrix returns the existing bot for the same code. The migration is additive; its downgrade drops the three new tables and the `channel` column. Turning the feature off is `BITRIX_BOT_ENABLED=false` (the poller idles) or stopping the `bitrix-bot` service; nothing in `web` or `worker` depends on it. If the poll offset is ever lost or invalid, delete the `bitrix_bot_state` row; the poller restarts from what Bitrix returns for no offset, and inbox uniqueness plus admission idempotency prevent double answers for anything already handled.


## Artifacts and Notes

Live one-on-one `ONIMBOTV2MESSAGEADD` from the production portal, 2026-10-20, from `scripts/register_bitrix_bot.py --inspect` (values other than labels and flags replaced by their type; long lists of keys abbreviated):

    message: id <int>, chatId <int>, chat_id <int>, authorId <int>, author_id <int>, date <str>,
             text <str>, isSystem false, uuid <str>, forward null, params [], viewedByOthers <bool>, block null
    chat:    id <int>, dialogId <str>, type "private", messageType "P", entityType "", extranet false,
             owner <int>, name <str>, permissions {...}, entityLink {type "", url, id}, ...
    user:    id <int>, active true, type "user", extranet false, bot false, connector false,
             externalAuthId "socservices", intranetUser true, internalAccount true,
             name/firstName/lastName/email <str>, departments [<int>], ...
    bot:     id <int>, code <str>, type "bot", eventMode "fetch", ...
    language <str>, additionalMessages []


## Interfaces and Dependencies

No new third-party dependencies: HTTP through the existing `BitrixClient` (requests), asyncio from the standard library, the assistant through `AppRuntime.agent_service`.

In `integrations/bitrix/bot_client.py`:

    @dataclass(frozen=True)
    class BotEvent:
        event_id: str
        kind: Literal["message", "join", "other"]
        dialog_id: str
        author_id: str          # message author, or who added the bot for "join"
        message_id: str | None
        text: str
        is_system: bool
        is_private: bool        # chat.messageType == "P"
        accepted: bool          # employee, active, not bot/extranet/connector, not Open Channels

    @dataclass(frozen=True)
    class EventBatch:
        events: list[BotEvent]
        next_offset: int | None  # None when Bitrix answered 0 (empty queue)
        has_more: bool

    class BitrixBotClient:
        def __init__(self, webhook_url: str, *, bot_id: int | None, bot_token: str, http_session=None): ...
        def register(self, *, code: str, name: str, work_position: str) -> int: ...
        def events(self, offset: int | None, *, limit: int = 50) -> EventBatch: ...
        def send(self, dialog_id: str, text: str) -> int: ...
        def thinking(self, dialog_id: str, *, seconds: int = 30) -> None: ...
        def leave(self, dialog_id: str) -> None: ...

In `core/application/bitrix_bot/links.py`:

    def create_link_code(session, context: RequestContext) -> str
    def link_by_code(session, *, bitrix_user_id: str, code: str) -> LinkResult
    def unlink(session, context: RequestContext) -> bool
    def active_link(session, *, bitrix_user_id: str) -> BitrixBotLink | None

In `core/application/bitrix_bot/formatting.py`:

    def to_bitrix(text: str, *, sources: list[dict], actions: list[dict], conversation_url: str | None, limit: int) -> list[str]

In `core/application/agent/service.py`, `AgentService.__init__` gains `access_check: Callable[[Session], None] | None = None`; in `core/platform/runtime.py`, `AppRuntime.agent_service(context, *, web_session_id, access_check=None)`.


## Revision notes

- 2026-10-20: first version, written after reading the assistant and Bitrix code on `main` at `03563ee`; then updated with the official Chatbots 2.0 details (parameter names, acknowledgement by offset, sender flags, BB-code `[send]`/`[put]` buttons, 20,000-character limit, rate limits, webhook expiry), which added the `kind` and `bitrix_event_id` inbox columns, the employee-only filter, refusal-only retries for sends, and poll-health visibility.
- 2026-10-20: Milestones 2 and 3 recorded as built; idempotency key corrected to `bitrix-event-<event id>`; decisions on the link foreign key, inbox purge and `.env.local` added.

## Later: topic chats (owner request 2026-10-21, not started)

`/new` keeps resetting the conversation in the same one-on-one window. A new command, `/new <topic>`
(for example `/new Rebber COI`), opens a group chat named "TNI Assistant – <topic>" with only the
bot and the asker, and that group's conversation stays about the topic. Needed:
- In a group whose only members are the bot and one linked person, answer without a mention;
  once anyone else joins, fall back to the mention-only group rule, so no one speaks as that person.
- Check on the live portal that the bot's `imbot` webhook can create the group and add the user.
- Do it after #134 is merged and the bot runs on Railway, so it can be tried live.
