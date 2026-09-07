# Hosting handoff review — 2026-09-07

> This is the original review snapshot. Follow-up implementation on 2026-09-08
> added shared production configuration validation, unified artifact storage and
> an operational-check CLI. Read [Operations](OPERATIONS.md) for current behavior
> and [Hosting acceptance](HOSTING_ACCEPTANCE.md) for unverified external gates.
> The original findings below describe the state reviewed on 2026-09-07.

## Assessment and scope

This is a bounded source review for the partner IT handoff, not a penetration
test or certification of the live Railway environment. Production settings,
backups, branch protection, provider contracts and access controls in hosting
accounts were not inspected. No live provider calls or deployments were made.

The application has a credible maintainable foundation: FastAPI/Jinja/HTMX,
application services, a separated extraction provider adapter, deterministic
validation, immutable policy revisions, Alembic history, server-side capability
checks, CSRF protection, and CI covering deterministic, browser and PostgreSQL
tests. AI-assisted authorship is not itself a defect. Operational evidence and
reviewable change control matter more than how the code was initially written.

The main handoff risks found are configuration safety and unfinished operational
controls. A rewrite is not justified by this review. Do not interpret the existing
test inventory as proof that all production scenarios have been verified.

## Findings and decisions

| Priority | Evidence and practical impact | Next action |
|---|---|---|
| High — fixed here | `Dockerfile` copies the entire build context; `.dockerignore` previously did not exclude `.env` files, general SQLite files or ZIP backups. A local build could embed secrets or business data. This does not establish that a past image contained them. | Added exclusions for local secrets, database files, backups and scratch outputs. Build from a clean checkout; review past build provenance if local builds were distributed. |
| High — open | `core/application/malware_scan.py:build_malware_scanner` returns allow-all for every environment. Structural PDF validation is not malware scanning. | Partner team must choose and wire a private scanner, define outage behavior and verify quarantine/promotion before broader document intake. No surprise upload-blocking change was made for the meeting. |
| High — open | `core/db_config.py:resolve_database_url` falls back to SQLite; `web/app.py:_build_artifact_store` falls back to process memory without durable storage configuration. These paths do not reject production mode. | Add explicit production PostgreSQL/object-storage startup validation with configuration tests in a deployment hardening change. Verify actual web/worker settings now; missing settings must not silently create disposable state. |
| Medium — open | `web/routes/health.py:ready` checks the database only. It cannot establish broker, storage or worker health. PostgreSQL schema verification does exist during database initialization. | Keep liveness distinct from dependency monitoring; add bounded dependency checks/alerts and one synthetic background-job check. |
| Medium — open | `scripts/railway-start.sh` defaults to web and trusts all forwarded headers. `railway.background.toml` relies on externally supplied service roles. | Verify web/worker/scheduler roles, exactly one scheduler, dispatch flags and private ingress. Wildcard proxy trust is safe only with a verified trusted ingress boundary; make trust configuration portable when moving hosts. |
| Medium — open | Docker uses Python 3.11; CI uses 3.12. `requirements.txt` includes unpinned and broadly ranged dependencies, and CI does not build the production image. | Standardize the supported runtime, generate a reviewed dependency lock/constraints file and test the actual image. Do not freeze this workstation's incidental package set as the release baseline. |
| Medium — evidence needed | Restore/soak and scanner work are explicitly open in `ROADMAP.md`. Source review cannot establish backup reliability or alert delivery. | Assign an operations owner and demonstrate PostgreSQL plus object-storage restoration in isolation. Agree recovery targets, retention, incident escalation and credential rotation. |

`OPERATIONS.md` previously described the whole production checklist as enforced
at startup, including an unimplemented scanner flag. That wording is corrected;
the checklist now distinguishes operator obligations from implemented validation.

## Repository cleanup completed

- Archived the architecture and presentation migration records under `history/`
  with an explicit historical banner. Open gates remain in the current Roadmap.
- Moved the reusable plan guide from `.agent/` to `execplans/PLANS.md` and repaired
  active links. Archived the old harness instructions and frontend audit record.
- Removed 17 local assistant/browser outputs from Git tracking, keeping their
  local copies. Added ignore rules for recurring temporary test directories.
- Preserved Alembic migrations, migration regression tests and recovery/import
  utilities. Their migration terminology is legitimate maintained functionality.
- Moved the obsolete local `views/` bytecode-only directory into ignored
  artifacts after confirming it contained no source files; its presence was
  failing the existing architecture guard.

Some historical records reference removed files; their banners explicitly mark
these references as historical. Other plans with uncertain completion status
remain active rather than being silently declared finished. Ignored local data
is not a distributable handoff: share a reviewed Git checkout, not a workstation
directory ZIP. Removing files from tracking does not remove them from Git history.

## Meeting agenda and ownership

1. Demonstrate extraction, human review, policy history and document creation.
2. Walk through [Architecture](ARCHITECTURE.md) and the service topology in
   [Operations](OPERATIONS.md). Confirm whether the partner owns hosting only or
   also application maintenance, security updates and incident response.
3. Assign owners for company-controlled repository, domain, cloud billing,
   Google OAuth, Gemini, Bitrix, database and storage credentials.
4. Agree data location, access, retention and external AI document processing
   requirements with the company's responsible owners.
5. Agree acceptance evidence: production configuration review, private storage,
   scanner, restore drill, CI enforcement and a monitored pilot workload.

Suggested framing: “The working application and its core controls are in place.
We want your team to review deployment configuration and own the remaining
operational acceptance checks before extending daily business reliance.”

## Verification

Focused documentation and architecture guards passed: **17 tests**. Both staged
and unstaged `git diff --check` checks passed. No application code, schema or dependency versions were changed.
The full closure suite, browser tests, Docker build, PostgreSQL migrations and
live infrastructure checks are outside this deliberately bounded review; run
the normal CI/release gates before merging or deploying.
