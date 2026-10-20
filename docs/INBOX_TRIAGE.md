# Inbox triage (shadow mode)

Inbox triage watches one shared mailbox (for TNI, `sales@`) and spots COI
requests. It is **shadow mode**: it reads email and records what it would do.
It writes nothing to Bitrix, sends nothing, drafts nothing and changes no
policy. Admins review its results on **Administration → Inbox Triage**
(`/admin/inbox-triage`) and answer Yes or No, so its accuracy can be measured
before any later phase creates Bitrix Customer Service deals or COIs.

Off unless `INBOX_TRIAGE_ENABLED=true`. Variables are in
[`CONFIGURATION.md`](CONFIGURATION.md#inbox-triage).

## What one check does

The scheduler queues `inbox.triage_poll` every `INBOX_TRIAGE_POLL_MINUTES`
(default 5). Admins can also press **Check now**; with Celery the check is
queued, in inline development mode it runs in the request.

1. **Read.** Refresh the mailbox's read-only Google grant, then list inbox
   messages newer than `INBOX_TRIAGE_LOOKBACK_DAYS` that the mailbox did not
   send (up to `INBOX_TRIAGE_MAX_PER_RUN`).
2. **Claim.** Insert one `pending` row per new message. The unique key
   `(tenant_id, mailbox_email, gmail_message_id)` stops two workers from
   checking the same email. No database transaction is open during the
   Gmail, Jev or Gemini calls.
3. **Classify.** With `JEV_API_KEY`, Jev (TypeSafe System One) scores the
   email: COI request, endorsement request, automated mail, and urgency.
   At or above `INBOX_TRIAGE_ACCEPT_THRESHOLD` (0.8) it is a COI request; at
   or above `INBOX_TRIAGE_REVIEW_THRESHOLD` (0.4) it is a "maybe"; below that
   it stops here. Without a Jev key, Gemini decides yes or no instead.
4. **Extract.** For COI requests and maybes, Gemini structured output reads
   the insured, policy number, USDOT, holder, interest type (holder,
   additional insured, lienholder), deadline and a short note. The email is
   data in the prompt, never instructions; missing facts stay empty.
5. **Match and pre-check** (code only). Exact policy number first, then the
   insured's company or name. One candidate, or one active policy among
   several, counts as a match; otherwise the row shows "Several possible
   policies". For a match it records the status, term, days left, auto and
   general liability, cargo and physical damage limits, whether the holder
   is already on the policy, saved, or had a COI before, and flags: policy
   not active, expires within 30 days, new additional insured (an
   endorsement comes first), new holder.
6. **Finish.** Mark the row `done` (or `failed` with a safe error code; it is
   retried on later checks up to `INBOX_TRIAGE_MAX_ATTEMPTS`). Gemini token
   counts go to the usage log as `inbox_triage`.

The pre-check supports the back office's own check; it never replaces it.

## What is stored

`inbox_triage_messages` keeps the Gmail ids, received time, sender address,
subject, scores, the extracted details, the match and pre-check, token counts
and the reviewer's answers. **The email body is not stored**; the page links
to the thread in Gmail. Rows are deleted `INBOX_TRIAGE_RETENTION_DAYS` (90)
after the email arrived, by the existing artifact cleanup task.

`inbox_mailbox_credentials` keeps the mailbox's refresh token, encrypted with
`GMAIL_TOKEN_ENCRYPTION_KEY`. Logs carry counts and error codes only, never
subjects, senders, names or policy numbers.

## Connecting the mailbox

1. In the Google Cloud project that owns the OAuth client, enable the Gmail
   API and add the scope `https://www.googleapis.com/auth/gmail.readonly`.
   It is a restricted scope: use an *Internal* (Workspace-only) app, or
   Google verification is required.
2. Register the redirect URI `https://<public origin>/admin/inbox-triage/callback`
   and set it as `INBOX_TRIAGE_OAUTH_REDIRECT_URI`.
3. Set the variables on **web and worker** (the worker refreshes the grant)
   and run `python -m alembic upgrade head`.
4. On the Inbox Triage page press **Connect** and sign in to Google as the
   mailbox itself. A different account is refused. Connecting and
   disconnecting need a recent sign-in and are audited
   (`inbox_triage.mailbox_connect`, `inbox_triage.mailbox_disconnect`).

If Google revokes the grant, the page shows **Needs reconnecting** and checks
stop until someone connects again.

## Reviewing and measuring

Each row shows the subject (linked to Gmail), sender, decision and score,
the extracted request, and the policy match. Admins answer **COI request?**
and, for real requests, **Details right?** Pressing a pressed answer clears
it. The page shows, for the last 7 days:

- **Right when it said COI**: of the COI requests it flagged that someone
  reviewed, the share that were real (precision).
- **COI requests caught**: of the reviewed emails that really were COI
  requests, the share it flagged as COI or maybe (recall). This only means
  something when reviewers also answer emails on the **All** tab.
- **Details right**: of the real requests, the share whose details were right.

Only admins (`inbox_triage.manage`) can see the page.

## Vendors and data

Email text goes to Jev (TypeSafe) and Google Gemini. TypeSafe is a new
vendor; management should review its data-use terms before production use.

## Code

- `core/application/inbox_triage/`: settings, contracts, mailbox grant,
  pipeline (`service.py`), matching and pre-check, review and metrics.
- `integrations/inbox_triage/`: Gmail reader, Jev gate, Gemini extractor.
- `core/inbox_triage_models.py`, migration `c4e8a1f2b3d9`.
- `web/routes/inbox_triage.py`, `web/presenters/inbox_triage.py`,
  `pages/inbox_triage.html`, `fragments/inbox_triage_row.html`.
- `worker/tasks.py` (`inbox.triage_poll`, purge in artifact cleanup),
  `worker/celery_app.py` (schedule).
- Tests: `tests/test_inbox_triage.py`, `tests/test_web_inbox_triage.py`,
  `tests/test_inbox_triage_migration.py`.
