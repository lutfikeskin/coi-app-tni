# COI app verification map

This directory is the maintained source for verifying what a user of the COI app can do. Read this index before driving the app, then use the matching feature file as the recipe. Launch, doctor, evidence and cleanup are in [../SKILL.md](../SKILL.md).

## Baseline preconditions

- An instance started by `coi_verify.py launch` in this checkout, and `coi_verify.py doctor` printing `READY <url>`.
- The seeded data `launch` lists: policies `E2E-COI-1` (Ada Lovelace) and `VERIFY-COI-1` (Verify Insured Example), holders `Baseline Holder Co` and `Verify Holder Example`, and the succeeded review job.
- Signed in through the sign-in page with the local password (the `Sign in locally` button). That makes you the local administrator; every page below is open to that role.
- No provider key, Google, Gmail, Bitrix, S3 or Redis settings in the server. `doctor`'s `environment` check proves it.

## Driving conventions

- Run a recipe with `coi_verify.py drive <journey>`. To drive by hand, use the same handles in the same order.
- Prefer roles and accessible names, then ids and `data-*` hooks the templates ship. Never use coordinates or tab order.
- Wait for the element or the response an action produces, never a fixed sleep. Most pages swap fragments with HTMX, so the URL alone doesn't mean the content arrived.
- Journeys mutate the instance. To start a recipe from the seeded state again, `launch` a new instance.

## Proof and skip reporting

- Capture the action and the resulting state: a screenshot and an ARIA snapshot before and after, which `drive` writes.
- Read the side effect back. The text of the downloaded PDF names the insured and holder, and the row the action wrote is in `db.json`.
- Record the journey and entry point with every artifact (`journal.txt` does).
- Report an entry point this instance cannot reach as unverified, with the route tried and the missing prerequisite. Never count it as verified through another entry point.

## Feature entry contract

Each feature file starts with an H1 title and a paragraph describing the user-visible behavior, then exactly four H2 sections in this order:

1. `Sub-features`: short IDs, one line each.
2. `How to get to it (user POV)`: every user entry point.
3. `Driving it with coi_verify.py`: starts with `Preconditions:`, then labeled bullets pairing each user action with its handles and the observable result.
4. `Gotchas`: traps that waste or invalidate a run.

## Features

- [Create a COI](./create-coi.md) covers choosing a policy and holder, the live preview, Download PDF and the issuance it records.
- [Dashboard lookup](./dashboard-lookup.md) covers finding a policy from the dashboard and jumping to Create COI.
- [Database records](./database.md) covers the Policies and Customers ledgers, report search, a policy record, and section editing.
- [No Loss and cancellation letters](./letters.md) covers preview on request and the No Loss download with its issuance.
- [Extraction review](./review.md) covers the review page of a finished extraction and Save to the Database.

## Not mapped yet

These features exist but have no recipe. Each needs either a recipe or a reason it stays out of reach:

- Bulk COI with Generate ZIP, and Verify Document (both provider-free: `tests/e2e/test_coi_create.py`).
- Pending cancellations, and cancel / reinstate from a policy (`tests/e2e/test_policy_cancellation.py`).
- The notification bell, and the admin pages: telemetry, audit log, evaluation corpus.
- Unreachable here:
  - Process Policies upload, which calls the extraction provider;
  - Gmail drafts, which need Google;
  - the agent panel, which needs a provider, though `tests/e2e/support/agent_server.py` fakes one;
  - Bitrix pages, which need the CRM.
