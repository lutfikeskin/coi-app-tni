# Summarize a working day in Bitrix chat

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds. It follows `docs/execplans/PLANS.md` (local, gitignored, like this file).


## Purpose / Big Picture

A manager opening Bitrix on a Tuesday morning wants to know what happened yesterday without clicking through pipelines: how many intakes came in, how many policies were sold and for how much premium, who was quoted, which policies were canceled or rejected, what customer service requests arrived, and which requests failed. After this change they type `/summary` to the TNI Assistant bot in Bitrix (or ask "summarize yesterday") and get one fixed-format message with those numbers, per person, and with clickable deal links. `/summary 2026-10-23` summarizes a given day. On a Monday, `/summary` covers Friday to Sunday.

Phase 1 (this plan) is the summary itself, as a text message. Phase 2 (later) adds a one-page PDF with charts, made on the worker and sent as a file, with a PNG preview in the chat. Phase 3 (later) posts it every weekday morning without being asked.


## Progress

- [x] (2026-10-25 01:00Z) Read-only live checks on the production Bitrix portal and on BigQuery (see Surprises).
- [x] (2026-10-25 01:30Z) ExecPlan written.
- [x] (2026-10-25 02:00Z) BigQuery reader `integrations/bigquery/client.py`, settings `LEAD_FUNNEL_BIGQUERY_*`, `AppRuntime.funnel_client()`; `google-auth` listed directly in `requirements.txt`.
- [x] (2026-10-25 03:00Z) Summary tool `daily_summary` in `core/application/agent/features/daily_summary.py`, registered.
- [x] (2026-10-25 03:10Z) Skill `core/application/agent/knowledge/daily-summary.md`.
- [x] (2026-10-25 03:30Z) Bot command `/summary [day [day]]` that runs the tool without the model; `linked_card` in `core/application/bitrix_bot/formatting.py`.
- [x] (2026-10-25 03:50Z) Tests `tests/test_daily_summary.py` (12) and two in `tests/test_bitrix_bot_dispatcher.py`; Ruff clean.
- [x] (2026-10-25 04:00Z) Local run for Oct 23: live Bitrix (read-only), BigQuery answers recorded through the connector and fed through the real client; one 2,930-character message.
- [x] (2026-10-25 04:00Z) Docs: `docs/IN_APP_AGENT.md`, `docs/CONFIGURATION.md`, `.env.example`.
- [x] (2026-10-25 05:00Z) Admins only: capability `daily_summary.read`, refusal in the bot, tests for the chat and operator roles.
- [x] (2026-10-25 06:00Z) Phase 1 committed (486b632) and draft PR #158 opened; the owner merges only after all three phases are reviewed.
- [x] (2026-10-25 08:00Z) Phase 2: `with_trend` (7-day window), `core/application/daily_summary_report.py` (PDF and PNG), `/summary` uploads both after the text; tests.
- [x] (2026-10-25 10:00Z) Every day US Eastern: stage-history events by Eastern day; tests for the offsets and the day of a time.
- [x] (2026-10-25 19:10Z) BigQuery views on US Eastern dates: tni-lead-funnel-analysis is a dbt project (PRs #1 and #2 merged); production `lead_funnel` has 14 views, none with UTC `CURRENT_DATE()`.
- [x] (2026-10-25) Phase 2 pushed (9b1934c); the assistant made optional first (docs/execplans/optional_agent.md), so the summary now lives in `core/application/agent/daily_summary/`.
- [x] (2026-10-25) Phase 3: summary profiles (Full, Agent manager, none) per linked person on the Bitrix chat page, migration `a8b9c0d1e2f3` (`summary_profile`, `summary_posted_on` on `bitrix_bot_links`), the data cut in `daily_summary/profiles.py`, `/summary` answered in the private chat, and the weekday morning post at `BITRIX_BOT_SUMMARY_HOUR` (8 ET); tests in `tests/test_bitrix_bot_summary_profiles.py`, `tests/test_daily_summary.py` and `tests/test_bitrix_bot_dispatcher.py`.
- [x] (2026-10-25) Requests closed per responsible, succeeded and failed (card, chart page tile and panel; not for Agent manager), and the summary hidden without a profile: the profile is the person's `daily_summary.read`, given and re-checked through `AgentService` `grants`.
- [x] (2026-10-26) The owner's picks from the follow-up ideas: requests open now and waiting 3+ working days, the median time to close (weekends left out), and renewals to do in 7 and 30 days from TNI Ops; a second chart page, "Requests and renewals".
- [x] (2026-10-26) Morning post switch for admins (`bitrix_bot_state.summary_post_enabled`, folded into the uncommitted migration `a8b9c0d1e2f3`), `/summary` part keywords and `week`, the tool's `part` argument, chart pages drawn per part, and `scripts/register_bitrix_bot.py --register-commands` for Bitrix's "/" list (not run on the portal yet).
- [x] (2026-10-26) Plain `/summary` shows buttons per profile (the owner's idea, so each person sees only what they get); `/summary all` is the full summary. The owner confirmed the Bitrix sales manager is the CCM, so there is one CCM report to come, not two.
- [x] (2026-10-26) CCM report (`part` `ccm`, `daily_summary/ccm.py`), the owner's 8 metrics, full summaries only, as a menu button. Oct 23 on live data: 280 intakes and 65 sales month to date (23%), 558 active open deals (251 idle 7+ days), 249 overdue follow-ups, 21 quotes not moved.
- [ ] Phase 3 committed and pushed to PR #158 (after the owner sees it).
- [ ] Production: a service account in `lead-funnel-tni` (BigQuery Data Viewer on `lead_funnel`, Job User on the project), its key as `LEAD_FUNNEL_BIGQUERY_CREDENTIALS_JSON` and `LEAD_FUNNEL_BIGQUERY_PROJECT` on web and bitrix-bot (owner or IT).


## Surprises & Discoveries

- Observation: Bitrix's Sold stage is not trustworthy for sales right now; the owner's daily sales sheet is.
  Evidence (2026-10-24, Bitrix deals closed in Sold policy by close date vs the sheet's sales): Oct 19 5 vs 3, Oct 20 8 vs 6, Oct 21 8 vs 8, Oct 22 10 vs 2, Oct 23 7 vs 1. A bulk update is moving sold deals to Expired & Archived and back, and agents sometimes never move a deal to Sold.

- Observation: Bitrix's close date (`closedate`) is the real day a deal closed, and agrees with stage history. Canceled policies agree three ways.
  Evidence: deals moved into Sold policy per stage history, Oct 19 to 23: 7, 8, 10, 10, 7 distinct deals against 5, 8, 8, 10, 7 by close date. Canceled policy by close date, by the "Cancelled [date]" field and by stage history: 1/2/2, 3/3/3, 1/1/1, 2/2/2, 5/5/5.

- Observation: "Quoted [data/time]" (`ufCrm_1718092556`) is a datetime field holding the portal's midnight, `2026-10-23T00:00:00+03:00`, and `crm.item.list` reads filter times in the webhook user's time zone (`profile` gives `America/New_York`), ignoring any offset. So the portal's Oct 23 is `>=2026-10-22T17:00:00` and `<2026-10-23T17:00:00`. Date-only filters (`>=2026-10-23`) and portal-time filters find nothing; the earlier per-day check that used `T00:00:00` was off by one day.
  Evidence (2026-10-25): `>= 22T16:30 & < 22T17:30` finds the 9 deals dated Oct 23; `>= 23T00` finds 0. The tool reads the webhook user's zone with `profile` and shifts the portal's day into it (`_portal_midnight`).

- Observation: date-type fields (Cancelled [date] `ufCrm_1674658090`, `closedate`) are stored at `03:00+03:00` and match date-only filters. `crm.stagehistory.list` honors an explicit offset: `+03:00` gives the portal's day (8 moves into Quoted on Oct 23), `-04:00` the Eastern day (4).

- Observation: BigQuery project `lead-funnel-tni`, dataset `lead_funnel` (location EU), holds the sheets. `sales`, `intakes_anwar_team` and `intakes_ayaz_team` are external tables on a Google Sheet and need Google Drive access to read. `sales_native`, `intakes_anwar_team_native` and `intakes_ayaz_team_native` are native copies rebuilt every hour by a scheduled query (`CREATE OR REPLACE TABLE ... AS SELECT * FROM <external table>`) that runs as ayaz@truckersnational.com. The views `v_sales_clean` and `v_intakes_clean` read the native copies and need only BigQuery permissions.

- Observation: the teams fill the sheets the same day. Thursday Oct 22 had all 16 intakes by the end of the day (time travel at 2026-10-23 03:00Z). Friday Oct 23 really had 3 (the owner checked the sheet: staff were off).


## Decision Log

- Decision: intakes and sales come from BigQuery (`v_intakes_clean`, `v_sales_clean`); quotes, cancellations, rejections and service requests come from Bitrix; certificates issued come from the application database.
  Rationale: the owner trusts the manually filled sheets for intakes and sales (Bitrix has no reliable intake count and its Sold stage is being rewritten by a bulk update). Bitrix is the only source for the rest.
  Date/Author: 2026-10-24, owner.

- Decision: count what the sheet has. Rows with no date, and days the sheet looks short, are not flagged.
  Rationale: owner rule; a gap means the sheet was not filled properly, not a fault to report.
  Date/Author: 2026-10-24, owner.

- Decision: one tool does all the reading, in code, instead of a skill that makes the model call eight tools.
  Rationale: `integrations/agent/pydantic_runtime.py` sets `parallel_tool_calls` to False and a turn allows at most 12 tool calls (`AGENT_MAX_TOOL_CALLS`). Eight sequential model round trips would be slow and close to the cap, and the format would differ from day to day. Inside the tool, Bitrix is read with `batch` (up to 50 commands per HTTP request) and BigQuery runs in a second thread at the same time.
  Date/Author: 2026-10-24, Claude.

- Decision: `/summary` runs the tool through `ToolExecutor` directly and formats the result in code; no model call.
  Rationale: same permission checks as the assistant (agent access plus `BITRIX_READ`), instant, free, and the same day always reads the same. Free-text questions ("summarize yesterday") still reach the tool through the assistant, whose skill says to answer with the tool's `card` text.
  Date/Author: 2026-10-24, Claude.

- Decision: a day is a plain calendar date. Bitrix date fields and stage history are read in the portal's day; the sheets use the date staff typed; certificates use the US Eastern day (the application's business day).
  Rationale: the Bitrix date fields cannot be shifted (they carry no time), and the sheets carry no time either. Mixing in Eastern boundaries for stage history alone would make quotes disagree with the date field.
  Date/Author: 2026-10-24, Claude.

- Decision: BigQuery is read through its REST API with `google-auth` and `requests`, both already locked; no `google-cloud-bigquery` package.
  Rationale: two read-only queries do not justify a new dependency tree. The client sends only aggregate queries; no customer names leave BigQuery.
  Date/Author: 2026-10-24, Claude.

- Decision: the summary is for admins only. A new capability `daily_summary.read` (`Capability.DAILY_SUMMARY_READ`) is required by the tool; admins hold every capability, the `chat` role (Bitrix-only bot members) and operators do not. `/summary` from anyone else answers "The daily summary is for admins." without reading Bitrix or BigQuery.
  Rationale: the summary shows agency-wide sales, premium per CCM and cancellations; Bitrix-only members include agents and CSRs. Roles are the only grant mechanism, so a manager-but-not-agent split would need a new role later.
  Date/Author: 2026-10-25, owner.

- Decision: every day is a US Eastern day (owner rule, 2026-10-25: everywhere, always Eastern). Bitrix events come from stage history by their Eastern day; only deals still in the stage count; a quote date (date only, the portal's) is used only for a deal never moved into Quoted. This replaces the earlier portal-day counting.
  Rationale: the portal is UTC+3, so its date fields and portal-day ranges put work done after 5 PM Eastern on the next day. Evidence, Oct 23: quoted 9 by portal day against 5 by Eastern day; Sat Oct 17 showed 5 quotes and 4 cancellations that were Friday evening Eastern.
  Date/Author: 2026-10-25, owner and Claude.

- Decision: the chart page is drawn in the bot process with PyMuPDF, not as a worker job.
  Rationale: it is a pure function of the summary's data (about 50 KB of PDF, a fraction of a second), touches no database or customer data, and the report-job path (artifact storage, waiting, size limits) adds nothing here. PyMuPDF is already a dependency; no chart library or browser is added.
  Date/Author: 2026-10-25, Claude.

- Decision: the charts cover the 7 days ending on the last day summarized, and the headline tiles compare a single day with the average of the window's other weekdays.
  Rationale: one day alone makes bars of 1 per CCM; weekends are near zero, so including them in the average would make every weekday look strong.
  Date/Author: 2026-10-25, Claude.

- Decision: the default day is the previous calendar day; on Monday it is Friday to Sunday. A range is at most 7 days.
  Rationale: the owner's example is "Tuesday morning, what happened yesterday"; on Monday "yesterday" is the weekend, and Friday is the last working day.
  Date/Author: 2026-10-24, Claude.


- Decision: the summary follows a profile per linked person (Full, Agent manager, none), stored on `bitrix_bot_links`, instead of a capability per role. With none set, admins get Full and everyone else nothing.
  Rationale: the owner wants an agent manager to see the agency's intake total but no team or CCM performance and no sales, while a general manager or coordinator sees everything; these people are not separated by TNI Ops role, and many are Bitrix-only.
  Date/Author: 2026-10-25, Claude.

- Decision: the data is cut in the tool, before the card, the chart page and the model, and the renderer draws only what is left.
  Rationale: one place to get right; the model cannot repeat a figure it never received.
  Date/Author: 2026-10-25, Claude.

- Decision: the morning post goes only to people whose profile is set explicitly, at 8 AM ET on weekdays, in private chats; `/summary` asked in a group is answered in private.
  Rationale: the owner asked for private chats; posting to every admin by default would surprise people who never asked for it. Each post is claimed by date before sending, so a restart or an overlapping second process never sends it twice.
  Date/Author: 2026-10-25, Claude.

- Decision: without a summary profile nothing mentions the summary: no tool, no skill, `/summary` answered like an unknown command, `/help` and the page leave it out.
  Rationale: the owner does not want anyone in another department to get a "not allowed" message. Hiding the tool (rather than refusing in it) also keeps the model from saying it; the profile became the person's `daily_summary.read` so the executor's capability checks, including the re-check at run time, decide it.
  Date/Author: 2026-10-25, Claude.

- Decision: requests closed per responsible are Full only; Agent manager keeps the succeeded and failed totals and the failed list without names.
  Rationale: the owner does not want agent managers to see individual TNI staff performance; the request responsibles are the service team.
  Date/Author: 2026-10-25, Claude.

- Decision: open requests and renewals are as of now, whatever days are summarized; the time to close is for the requests closed on the summarized days.
  Rationale: the past state of open requests and renewals cannot be read back cheaply; the morning post covers yesterday, so "now" is what a reader acts on.
  Date/Author: 2026-10-26, Claude.

- Decision: time to close is the median, with Saturdays and Sundays left out; waiting counts working days.
  Rationale: one forgotten request closed after weeks would swing an average, and a request opened Friday afternoon and closed Monday morning was not three days of work.
  Date/Author: 2026-10-26, Claude.

- Decision: renewals stay in the Agent manager profile, per agent too; open requests and time to close per responsible do not.
  Rationale: renewals are the agents' own work, like quotes by agent; request responsibles are the service team.
  Date/Author: 2026-10-26, Claude.

- Decision: the morning post switch lives on the Bitrix chat page beside the profiles, linked from Settings, stored on `bitrix_bot_state`; the hour stays in `BITRIX_BOT_SUMMARY_HOUR`.
  Rationale: the core Settings page must not import the optional assistant; a link checked through `runtime.agent` keeps it removable.
  Date/Author: 2026-10-26, Claude.

- Decision: a part reads only its own sources (renewals: no Bitrix or BigQuery at all).
  Rationale: faster answers and fewer Bitrix calls for the common focused question.
  Date/Author: 2026-10-26, Claude.

- Decision: plain `/summary` shows a card of `ACTION: SEND` buttons instead of sending the full summary; each press posts `/summary <part>` as the presser.
  Rationale: Bitrix's "/" list is the same for everyone in the bot's chats, while a card is built per person, so people see only the summaries their profile includes. SEND buttons are the kind proven on this portal (command buttons never deliver an event).
  Date/Author: 2026-10-26, Claude.

- Decision: the CCM report's pipeline is the open General deals outside the parked stages (Not interested for now, Expired & Archived).
  Rationale: the parked stages held about 23,600 of 24,150 open deals; counting them would bury the working pipeline, and reading them all would take dozens of requests.
  Date/Author: 2026-10-26, Claude.

- Decision: the sheet half and the Bitrix half of the CCM report are not joined per person.
  Rationale: the sheets name CCMs by first name and Bitrix by full name (and some Bitrix names are lower case); there is no shared key, and a name match would mis-assign people.
  Date/Author: 2026-10-26, Claude.

## Outcomes & Retrospective

2026-10-25: phase 1 works end to end locally. For Fri Oct 23 the card shows intakes 3 (Ayaz 2, Anwar 1), sales 1 for $6,841 (Jennie, Amwins), quoted 9, canceled 5, rejected 5, service requests 35 opened and 33 closed, and the sheets' copy time. Still open: the owner's review of the message, and BigQuery credentials in production. Phase 3: the Oct 23 data as an Agent manager shows Intakes 3 with no breakdown, no sales or premium, and no CCM chart. Lesson: test Bitrix date filters against stored values on the live portal; the stored offset, the filter zone and the stage-history zone all differ.


## Context and Orientation

The TNI Assistant is a chat assistant inside the TNI Ops web app (`web/`) that can also be reached from Bitrix24 chat through a bot. Bitrix24 is the agency's CRM: deals in the General pipeline (category 0) are policies and quotes, and deals in the Customer Service pipeline (category 6) are customer requests.

The assistant is assembled from features. A feature (`core/application/agent/contracts.py`, `FeatureSpec`) is a set of tools; a tool (`ToolSpec`) has a pydantic input model, a handler and the capabilities a user needs. The handler receives a `ToolCall` (database session, the user's `RequestContext`, and `runtime`, the `AppRuntime` from `core/platform/runtime.py`). A handler that must call an outside service returns a `RemoteStep`, whose `run()` the executor calls after the database transaction has closed. `core/application/agent/executor.py` (`ToolExecutor.execute`) validates arguments, checks capabilities, runs the handler and wraps the `ToolResult` (data, evidence, limitations). Evidence items like `Evidence("crm_deal", 12345)` let the Bitrix bot turn `#12345` in an answer into a link. Features are listed in `core/application/agent/registry.py` (`build_default_registry`).

The Bitrix tools live in `core/application/agent/features/bitrix.py`. Useful helpers there: `_remote(call, work)` wraps a function of a `BitrixClient` into a `RemoteStep`; `_deal_listing(filter, select)` makes one `batch` command; `_batch_all(client, commands)` sends commands 50 per request and returns `{"result", "next", "total", "failed"}`; `_count(found, key)` reads one command's match count; `_general_stages(client)` lists General stages with their semantics (`success` is Sold policy, `failure` is Rejected, `apology` is Canceled policy). `crm_service_request_summary(call, ServiceRequestSummaryInput(...))` already counts service requests by stage and subject for created or closed date ranges. Bitrix field ids are constants in `integrations/bitrix/client.py`: `QUOTED_AT_FIELD`, `CANCELED_DATE_FIELD`, `RESPONSIBLE_AGENT_FIELD`, `SALES_MANAGER_FIELD`. Stage ids on the production portal: Quoted is `18`, Sold policy `WON`, Rejected `LOSE`, Canceled policy `13`.

The Bitrix bot is `core/application/bitrix_bot/dispatcher.py`. It reads messages, handles slash commands (`COMMANDS`, `parse_command`, `HELP`), and sends questions to the assistant (`_turn`). `core/application/bitrix_bot/formatting.py` (`to_bitrix`) turns the assistant's Markdown subset into Bitrix BB-code and adds deal links for numbers it is given as sources.

Settings come from environment variables through `core/platform/config.py` (`RuntimeSettings.from_env`).

Skills are Markdown files in `core/application/agent/knowledge/` with front matter (`id`, `title`, `description`, `kind`); `tests/test_agent_features.py` fails when a skill names a tool or argument that does not exist.


## Plan of Work

First, add `integrations/bigquery/client.py` with a class `BigQueryClient(project_id, location, credentials)` and a method `query(sql, params) -> list[dict]` that posts to `https://bigquery.googleapis.com/bigquery/v2/projects/{project}/queries` with named parameters, polls `getQueryResults` until the job completes or a deadline passes, and converts the `f`/`v` rows to dicts with ints, floats and dates. Credentials come from `LEAD_FUNNEL_BIGQUERY_CREDENTIALS_JSON` (a service account key, the whole JSON text) or, when it is empty, from Google's application default credentials (local development after `gcloud auth application-default login`). Scope `https://www.googleapis.com/auth/bigquery.readonly`. Errors become `BigQueryError` with a safe message.

Add to `RuntimeSettings`: `lead_funnel_bigquery_project` (`LEAD_FUNNEL_BIGQUERY_PROJECT`, default empty meaning "not connected"), `lead_funnel_bigquery_dataset` (`LEAD_FUNNEL_BIGQUERY_DATASET`, default `lead_funnel`), `lead_funnel_bigquery_location` (`LEAD_FUNNEL_BIGQUERY_LOCATION`, default `EU`), `lead_funnel_bigquery_credentials_json`. Add `AppRuntime.funnel_client()` that builds the client or raises `ResourceNotFoundError("The sales sheets are not connected.", error_code="funnel.not_configured")`.

Then add `core/application/agent/features/daily_summary.py` with `DailySummaryInput(day_from, day_to)` and the handler `daily_summary`. The database phase counts certificates issued (`DocumentIssuance`, tenant-scoped, `issued_at` between the Eastern day boundaries). The remote phase runs two jobs at once in a `ThreadPoolExecutor(max_workers=2)`: the funnel job (two aggregate BigQuery queries: intakes by team, CCM, source group and repeat flag; sales by team, CCM, carrier, product group and canceled flag, with premium sums; plus the copies' last rebuild time from `__TABLES__`) and the Bitrix job (one `batch` with: deals with a quote date in the range, deals moved into Quoted per stage history, deals with a Cancelled date in the range, Rejected deals closed in the range; then the service request summaries for opened and for closed in the range). Each part that fails is reported as unavailable in the result instead of failing the whole summary. The result's data holds every section plus `card`, the formatted message. `format_card(data)` writes the Markdown subset the bot already converts.

Then the skill `daily-summary.md`, the registry entry, and in the dispatcher a `summary` command: parse an optional date, build the linked user's context (as `_agent` does), call `ToolExecutor.execute("daily_summary", ...)`, and send `to_bitrix(card, sources=...)` with the deal ids as links.


## Concrete Steps

Working directory: the repository root, `C:\Users\Lutfy\Projects\coi-app-tni`.

    .\.venv\Scripts\python.exe -m pytest tests/test_daily_summary.py -v
    .\.venv\Scripts\python.exe -m ruff check <changed files>
    .\.venv\Scripts\python.exe -m ruff format --check <changed files>
    .\.venv\Scripts\python.exe -m pytest tests/ --ignore=tests/test_accuracy.py -m "not e2e and not e2e_slow"

Local look at the real message (read-only against production Bitrix and BigQuery): `scripts/preview_daily_summary.py` is not added to the repository; the preview is run from a scratch script that builds `AppRuntime` from `.env` and prints `format_card`.


## Validation and Acceptance

`/summary 2026-10-23` in a one-on-one bot chat answers with a message whose first line names the day and whose sections show: intakes 3 (Anwar 1, Ayaz 2) with the three CCMs; sales 1 with its premium; quoted 9 deals with links; canceled 5 with links; rejected; service requests opened and closed with the failed ones listed. A user without `BITRIX_READ` gets "That information is not available to you." When BigQuery is not configured, the Bitrix sections still appear and the intake and sales sections say the sheets are not connected.


## Idempotence and Recovery

Everything is read-only. The tool can be run any number of times. No migrations.


## Artifacts and Notes

(Added as the work proceeds.)


## Interfaces and Dependencies

In `integrations/bigquery/client.py`:

    class BigQueryError(Exception): ...
    class BigQueryClient:
        def __init__(self, project_id: str, *, location: str, credentials, session=None, timeout: float = 20.0): ...
        def query(self, sql: str, params: dict[str, str | int] | None = None) -> list[dict[str, Any]]: ...

In `core/application/agent/features/daily_summary.py`:

    class DailySummaryInput(ToolInput): day_from: str | None; day_to: str | None
    def default_days(today: date) -> tuple[date, date]
    def daily_summary(call: ToolCall, args: DailySummaryInput) -> RemoteStep
    def format_card(data: dict) -> str
    FEATURE: FeatureSpec  # name "daily_summary", one tool "daily_summary", capabilities READ from bitrix.py


## Revision notes

- 2026-10-25: first version, after the owner chose BigQuery for intakes and sales.
- 2026-10-25: phase 3 done as profiles per person instead of admins only, at the owner's request.
