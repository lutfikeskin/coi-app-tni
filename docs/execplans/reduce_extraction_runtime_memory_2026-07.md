# Reduce extraction runtime memory and transient PDF storage

This ExecPlan is maintained under `.agent/PLANS.md`. It reduces Railway worker memory while keeping the PDF available for an operator's extraction review. After a terminal review decision, extraction-only source and result bytes are removed immediately; COI and report artifacts are not affected.

## Progress

- [x] (2026-07-29 20:25Z) Confirmed Railway worker memory is the main runtime consumer and identified its current deployment/services.
- [x] (2026-07-29 20:25Z) Confirmed the deployed scanner rejection is fixed by existing uncommitted scanner work; preserved that work as the baseline.
- [x] (2026-07-29 20:42Z) Added extraction artifact disposal and idempotent failed-job discard behavior.
- [x] (2026-07-29 20:42Z) Added failed-job status control and focused regression coverage; 61 focused tests passed.
- [x] (2026-07-29 20:47Z) Configured Celery for one child and one task per child; focused extraction/web coverage now has 61 passing tests.
- [ ] Commit and deploy web/worker/scheduler, then verify readiness, upload/review behavior, and Railway memory metrics.

## Surprises & Discoveries

- Observation: The Railway worker peaked at 4.81 GB over the inspected 24-hour window; the web service averaged 0.28 GB.
  Evidence: Railway service metrics collected 2026-07-29.
- Observation: The currently deployed commit predates the local scanner bypass, so production still uses the fail-closed scanner path.
  Evidence: deployment commit `77223ae05cb4644658080c2e7f803876630d12b7` and uncommitted `core/application/malware_scan.py` diff.
- Observation: The requested deterministic suite contains pre-existing browser failures in login, COI-create, and dashboard E2E tests; focused extraction and web tests pass.
  Evidence: `pytest tests/ -v --ignore=tests/test_accuracy.py --tb=short` reported those failures before the extraction-focused cases; `tests/test_extraction_jobs.py tests/test_web_process_policies.py` passed 61 tests.
- Observation: Railway's worker command explicitly requested two Celery prefork children, overriding the initial application-level concurrency setting.
  Evidence: post-deploy worker log reported `.> concurrency: 2 (prefork)`.

## Decision Log

- Decision: Dispose only extraction source/result artifacts, keeping generic artifact support for COI and report downloads.
  Rationale: Those workflows require downloadable files and are outside the requested extraction cleanup.
- Decision: Failed-job discard transitions the job to the existing `cancelled` status and retains audit/metadata.
  Rationale: This is idempotent, clears actionable failures, and avoids a destructive history delete or schema migration.
- Decision: Run Celery with one child and recycle it after each task.
  Rationale: It is the lowest-risk way to bound the dominant Railway memory consumer.
- Decision: Declare the worker command in `railway.background.toml` as well as Celery configuration.
  Rationale: Railway command-line arguments override Celery application defaults.

## Outcomes & Retrospective

Implementation is complete pending full-suite validation and Railway deployment verification.

## Change note

Created 2026-07-29 to execute the user-approved extraction storage, discard, scanner, and worker-memory changes.
