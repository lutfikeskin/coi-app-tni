---
name: verify-coi-app
description: Drive the COI app (FastAPI, Jinja, HTMX 4) the way a user does - a disposable seeded instance, signed in locally, in headless Chromium - to prove Create COI, Database, letters, dashboard lookup or extraction review work. Use when verifying a page, HTMX or document change in the real app, or when asked to prove the app works.
---

# Verify the COI app

The user surface is the web app: an agency worker signs in, looks policies up, and issues COIs, No Loss and cancellation letters. This skill starts a throwaway copy of it, drives it in headless Chromium, and keeps the evidence.

Read [features/README.md](features/README.md), then the feature file for what you changed, and prove that feature. A change to shared code (the shell, HTMX helpers, CSRF, the session) proves every mapped feature.

Hard limits, whatever the task says:
- Never pass `--env-file`, and never point an instance at `.env`, `.env.local` (a copy of production settings), a `DATABASE_URL`, S3, Redis, Bitrix, Google or a provider key. `launch` builds an allowlisted environment, and `doctor` fails if the server carries any of them.
- Never call Gemini or any paid service without the maintainer's go-ahead. Uploading a PDF on Process Policies starts an extraction, so the instance has no key. Use the seeded review job instead (see [review](features/review.md)).
- Use only the seeded synthetic data. Never put real policy numbers, VINs, names or customer PDFs into an instance or the evidence.
- Don't drive an instance you didn't launch, such as the maintainer's `.claude/launch.json` servers.

## Launch

Use the repository virtualenv's Python. In a worktree, that is the main checkout's `.venv`, since the worktree has none.

Run every command from the checkout's root, so the server imports this checkout's code:

```bash
PY=<main checkout>/.venv/bin/python
$PY .claude/skills/verify-coi-app/scripts/coi_verify.py launch
```

Platforms:
- **macOS:** proven.
- **Linux:** should work, since it uses `/proc` where macOS uses `ps -E` and `lsof`, but it is unproven.
- **Windows:** unsupported. `doctor` and `stop` need `ps`, so use the browser suite there.

`launch` does this:
1. Creates `artifacts/verify-coi-app/<run>/` for evidence.
2. Creates a temporary scratch folder, `coi-verify-<run>-*`, under the OS temp directory.
3. Seeds a fresh SQLite database there with the browser suite's data (`tests/e2e/support/seed.py`), plus `VERIFY-COI-1` and `Verify Holder Example` (below).
4. Starts uvicorn detached, on a free port on 127.0.0.1.
5. Waits until the instance is usable. `/health/ready` must answer `ok`, and the sign-in page must show `Sign in locally`.

It takes about 5 s. The output looks like this:

```text
RUN <checkout>/artifacts/verify-coi-app/<run>
READY http://127.0.0.1:<port> pid=<pid> run=<run dir>
```

Exit 0 means ready. Exit 1 means it printed `FAIL launch` and the log tail, and has already cleaned up.

| Seeded | What it is |
| --- | --- |
| `E2E-COI-1` | Ada Lovelace / Analytical Engines LLC, auto liability, one vehicle; customer `Ada Lovelace` |
| `VERIFY-COI-1` | Verify Insured Example, revision-backed (it can be edited and issued) |
| `E2E-CANCEL-1`, `E2E-ASSIGN-SELECT`, `E2E-ASSIGN-CREATE` | cancellation and assignment fixtures |
| Holders | `Baseline Holder Co`, `Verify Holder Example` |
| Review job | a succeeded extraction of a blank 2-page PDF proposing `E2E-SAVE-1` |
| Sign-in | local password `development-secret`, which always signs in as the local administrator |

Instances don't share anything: each has its own port, database and artifact store, so two runs can be live at once. The commands below act on the newest live run, unless you pass `--run <run dir>`.

Jobs run in-process (`WEB_EXTRACTION_JOBS_INLINE`, `WEB_REPORT_JOBS_INLINE`): no Celery or Redis. The server doesn't reload. After you change application code, `stop` and `launch` again, and `doctor` tells you when you forgot.

## Doctor

Run it before the first drive, and again whenever a drive fails or anything looks off:

```bash
$PY .claude/skills/verify-coi-app/scripts/coi_verify.py doctor
```

It is read-only. It prints `ok`, `FAIL` or `skip` per check, then either `READY <url>` (exit 0), `NOT READY: <checks>` or `NOT RUNNING` (exit 1). The checks:
- **imports:** the application imports from this checkout, not an installed copy.
- **chromium:** Playwright's Chromium launches. If not, run `$PY -m playwright install chromium`, which downloads the build matching the installed Playwright: ask the human first.
- **process / checkout / port:** the run's pid is the uvicorn serving `web.app:create_app`, from this checkout, and it owns the port.
- **environment:** none of the forbidden settings is in the server's environment.
  - It reads the live process's environment: `/proc` on Linux, `ps -E` on macOS.
  - It reports `skip`, not `ok`, unless it can see `SQLITE_DB_PATH`, which `launch` sets. An empty read never passes.
- **ready / sign-in / database:** `/health/ready` answers, the sign-in page renders, and the seeded database file exists.
- **code:** the checkout's HEAD and uncommitted application files match what was launched. Edits under `.claude/`, `docs/` and `tests/` don't count.

## Drive

```bash
$PY .claude/skills/verify-coi-app/scripts/coi_verify.py journeys            # list them
$PY .claude/skills/verify-coi-app/scripts/coi_verify.py drive create-coi    # add --headed to watch
```

Each journey works the same way:
1. It signs in through the real form: `#password`, then the `Sign in locally` button.
2. It drives the feature with the roles, labels and ids named in its feature file.
3. It checks the visible state, then the file or row the action should have produced.

It ends with `PASS <journey>` (exit 0), or `FAIL <journey>: <reason>` (exit 1) and a `failure` screenshot.

| Journey | Feature file | Proves | Time |
| --- | --- | --- | --- |
| `create-coi` | [create-coi](features/create-coi.md) | policy and holder chosen, preview PDF, Download PDF, additional interest and issuance rows | ~10 s |
| `dashboard-lookup` | [dashboard-lookup](features/dashboard-lookup.md) | lookup finds the policy; Open Create COI arrives with it chosen | ~5 s |
| `database` | [database](features/database.md) | Policies and Customers tabs, report search, ledger search, open a record, edit and save the premium, read it back | ~10 s |
| `letters` | [letters](features/letters.md) | No Loss and cancellation preview on request; No Loss download and its issuance row | ~10 s |
| `review` | [review](features/review.md) | the seeded extraction review renders and Save to the Database creates the policy | ~10 s |

Journeys change the instance's data: they save a premium, issue documents and save a policy. Run them in any order on one instance, but `launch` a new one to repeat a journey from the seeded state.

For a path no journey covers, drive the instance yourself. Read its URL from `doctor`, sign in the same way, and take handles from the feature file and `tests/e2e/`. The built-in browser pane works too: `preview_start` with the instance's URL. Prefer roles, labels and ids to coordinates, and wait on an element or a response, never a sleep.

In your own Playwright code, take screenshots with `caret="initial"`. Playwright's default screenshot injects a `<style>` that hides the caret. The app's CSP blocks it, and the next HTMX swap logs about 19 `Applying inline style violates ... Content Security Policy` errors from `htmx-4.0.0.min.js`. Those errors come from the harness, not the app.

## Evidence

Everything stays in `artifacts/verify-coi-app/<run>/`, which is git-ignored, and outlives `stop`:
- **Per journey,** a `<journey>/` folder holds:
  - `NN-<step>.png`, a screenshot of the viewport at each step;
  - `NN-<step>.aria.yml`, the whole page's ARIA snapshot at that step (the app scrolls inside its own pane, so the screenshot doesn't show everything);
  - `journal.txt`, the steps, URLs, every check and the outcome;
  - what the action produced: the downloaded PDF, its text, and `db.json` with the rows read back.
- **Run-wide,** `summary.txt` has one `<journey> exit=<code>` line per drive, `state.json` holds the run's pid, port, commit and seed ids, and `stop` copies the server log to `server.log`.

Proof standards:
- **The user's path.** Sign in through the form and click the controls a user clicks. Don't call internal routes, set fields in the database, or inject a session cookie to make a journey pass.
- **Action and result.** Screenshot the state before and after the action. Read the side effect back: the PDF's text, and the issuance, interest or policy row.
- **PDFs by their text.** Headless Chromium draws a PDF iframe as an empty grey box. The preview's and the download's extracted text are the proof, not the picture.
- **Gaps are failures.** Report a feature this instance can't reach as unverified, naming the prerequisite (Google sign-in, Gmail, Bitrix, a provider key). Don't report it as verified through a different path.
- **Name the surface.** This is a local stand-in for production. See "What a local run does not prove" below.

## Cleanup

```bash
$PY .claude/skills/verify-coi-app/scripts/coi_verify.py stop
```

`stop` first confirms the run's pid is still this run's uvicorn. Only then does it:
1. send that pid SIGTERM;
2. copy the server log into the run folder;
3. delete the scratch folder (database, artifact store);
4. mark `state.json` stopped;
5. confirm the port is free.

It prints `STOPPED <run>; evidence kept: ...`. Run it after every failed attempt too, then check that the run folder still holds the evidence.

Never kill by name or by port, because other sessions run their own instances. If `stop` says the pid is no longer this run's server, leave that process alone.

## Helpers

[`scripts/coi_verify.py`](scripts/coi_verify.py) is the only helper. Its subcommands are `launch`, `doctor`, `drive <journey>`, `stop` and `journeys`, invoked as shown above.

To add a journey:
1. Write a `journey_<name>(page, journal, state, folder)` function.
2. Register it in `JOURNEYS`.
3. Map it in a feature file.

## What a local run does not prove

The instance stands in for production, so a pass here leaves these untested:
- PostgreSQL and Alembic migrations (it runs SQLite);
- the S3 artifact store (it uses the filesystem);
- Celery workers (jobs run inline);
- Google sign-in, and roles other than the local administrator;
- Gmail, Bitrix and the AI provider.

This helper runs SQLite only. The browser suite in `tests/e2e/` can run on PostgreSQL (`E2E_DATABASE_URL`, in `docs/DEVELOPMENT.md`). A change to any of these needs its own tests, or a run on Railway with the maintainer's go-ahead.

## Upkeep

When a change alters what a mapped feature does, update its feature file and journey in the same PR. A full audit of the map against the code and the live app is `/maintain-verification-skill`.
