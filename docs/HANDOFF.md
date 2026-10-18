# Handoff — 2026-10-18 (Mac → Windows)

Snapshot of where the work stands when moving from the Mac to a Windows PC.
This file lives only on the `handoff/2026-10-18` branch; it is not meant for
`main`. Production is Railway; `main` is at `03563eeb` (2026-10-05).

## Resume on Windows

```powershell
git clone https://github.com/lutfikeskin/coi-app-tni.git   # or: git fetch -p
py -3.12 -m venv .venv                                       # Python 3.12 (the Mac .venv was 3.10 and failed)
.\.venv\Scripts\python.exe -m pip install -c requirements.lock -r requirements-dev.txt
.\.venv\Scripts\python.exe -m playwright install chromium   # browser tests
.\.venv\Scripts\python.exe -m pre_commit install
Copy-Item .env.example .env                                  # then fill in values (see "Not in git")
```

Work in progress to pick up (both pushed 2026-10-18, no PR yet):

| Branch | What | Notes |
|---|---|---|
| `feat/whats-new-page` | What's New page (route, presenter, template, CSS, page contract `16-whats-new.md`, tests) | One `wip:` commit on top of `main`. Not reviewed. |
| `codex/decisions-extraction-evaluation` | Codex session: extraction evaluation decisions, model comparison scripts, Gemini prompt cache, objective comparison | One `wip:` commit, 69 files. It **adds `modules/extraction/openai_transport.py` again** — #116 (OpenAI extraction) was closed on 2026-10-05 because Gemini did better in tests. Decide before continuing. Checked for customer data before pushing: none (sample VIN and test addresses only). |

## What was done (2026-10-05)

Security re-check of the `lutfikeskin/dayblue-scans` reports against `main`
(46 findings: 34 fixed/N/A, 11 partial, 1 open; assistant audit Phase 2 all
open), then three PRs, each iterated until Codex had no findings and CI was
green:

- **#122** Verify Document parses uploads off the event loop with bounded work; raw exception text kept out of telemetry, logs and Gmail draft errors (stronger free-text redaction); unit and browser tests can no longer be sent to an exported `DATABASE_URL`, PostgreSQL fixtures refuse local copies of production (target DB must be `coi_pytest_*` or `*_test`).
- **#124** Assistant Phase 2 (M8, M9, L4, L8, L12, L13, I10) plus L1 and I4: VINs, emails and phones masked before the model (all `crm_*` data VIN-masked except number fields); per-user daily token limit; input tokens counted before each request and no charge for requests never sent; budget lock last with a lock timeout; OpenAI endpoint pinned.
- **#123** Letter pages no longer write on GET (preview only on the CSRF POST, native submits get the full page with the submitted values); state-changing downloads refuse cross-site starts; Bitrix premium apply rechecks deals and people in Bitrix first; uploaded PDFs are read once in a time- and memory-limited child process (`PDF_SANDBOX_TIMEOUT_SECONDS`, `PDF_SANDBOX_MAX_MEMORY_MB`).

Also: #116 closed, #111/#115 shelved, 84 old local branches and 14 worktrees
cleaned (backed up, see below).

## Open PRs

- **#121** `docs/design-reference` — `docs/DESIGN.md`, docs index link, assistant admin beta marked live in `docs/agent/TODO.md`. Ready. Could also tick "Phase 2 findings" there now that #124 is merged.
- **#111** identifier protection before the AI provider — **shelved by the owner**. main was merged into it on 2026-10-05 (conflicts with #117 resolved). Blockers if resumed: OCR pushes a worker to ~2–2.6 GB (over the 4 GB server with Celery concurrency 2), protection is on by default and can't be turned off in production, image +250–350 MB. Old Codex comments from 2026-09-30 are unaddressed.
- **#115** scanned pages withheld unless an admin approves OCR — stacked on #111, shelved with it.

## Decisions waiting on the owner

1. `AGENT_USER_DAILY_TOKENS` defaults to half of `AGENT_DAILY_TOKENS` (#124). With a single admin user that halves the daily assistant budget; set it equal to `AGENT_DAILY_TOKENS` on Railway to keep the full budget.
2. Malware scanning: production runs `MALWARE_SCAN_ACCEPT_ALLOW_ALL=1` with no clamd. Deferred ("later").
3. Assistant runs on OpenAI (`AGENT_PROVIDER=openai`, `gpt-6-luna`) but the recorded data-processing approval (audit M7) covers Gemini only. Masking (#124) limits what is sent.
4. `WEB_REQUIRE_GOOGLE_AUTH_TIME` is unset, so the recent-sign-in step-up fails open. Owner's call: not needed while they are the only admin.

## Production facts (Railway, read-only check 2026-10-05)

Services: web, worker, scheduler, Postgres, Redis. Extraction and report jobs
run on Celery (`CELERY_WORKER_CONCURRENCY=2`). PostgreSQL and Redis are
plaintext over the private `*.internal` network. `APP_ENV=production`.

## Working conventions

- No Claude attribution anywhere: no `Co-Authored-By` trailers, no "Generated with Claude Code" in PRs, none in review replies (overrides Auto-fix instructions).
- GitHub Flow: short branches, squash-merge PRs into `main`. CI runs on GitHub Actions (budget renewed 2026-10-02); keep it lean.
- PR loop used: open PR → wait for CI and the Codex review → fix and reply/resolve each thread → comment `@codex review` → repeat until Codex says no major issues and CI is green → merge.
- Known flaky browser test in CI: `tests/e2e/test_coi_create.py::test_single_bulk_switching_downloads_and_records_current_holders` (download timeout; passes locally and on rerun). The e2e server writes its log to a temp file, so CI shows no server traceback — worth printing it on failure.

## Not in git (stays on the Mac)

- `.env` — not present in the Mac checkout any more. Production values live in Railway. An older env copy with secrets is in the archive folder below.
- `.env.corpus-review`, `.env.local`, `backups/` (six production `pg_dump`s, 2026-09-29/30).
- The private extraction corpus (`EXTRACTION_PRIVATE_ACCURACY_ROOT`): copy it separately if evaluations will run on Windows; never into the repo.
- `~/Documents/GitHub/coi-app-tni-archive-2026-10-05/`: `branches.bundle` (84 deleted local branches + 2 old remote ones), an uncommitted Windsurf test patch, and `walnut-turing.env` (contains secrets).
- Claude Code memory (`~/.claude/projects/...coi-app-tni/memory/`): the decisions above are copied into this file.
- Ten git stashes (local only):

| Stash | Date | Branch | Size |
|---|---|---|---|
| 0 | 2026-09-29 | main — "wip: whats-new" (likely superseded by `feat/whats-new-page`) | 6 files |
| 1 | 2026-09-18 | feat/identifier-protection-before-gemini | 1 file |
| 2 | 2026-09-17 | main — wip-main-docker-railway | 4 files |
| 3 | 2026-09-16 | codex/agent-foundation | 19 files |
| 4 | 2026-08-25 | feat/htmx-jinja-migration | 15 files |
| 5 | 2026-08-14 | pipeline-v2/00-governance (doc deletions) | 3 files |
| 6 | 2026-08-07 | extract/00-docs-staple-repair | 8 files |
| 7 | 2026-07-29 | feat/document-identity-account-assignment | 36 files |
| 8 | 2026-07-24 | htmx-extraction-improvement | 1 file |
| 9 | 2026-07-21 | codex/google-oauth-gmail-drafts-latest (app.log) | 1 file |

- A clean, detached Codex worktree at `~/.codex/worktrees/19b7/coi-app-tni` (nothing to keep).
