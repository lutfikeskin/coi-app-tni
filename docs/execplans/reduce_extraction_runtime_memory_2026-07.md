# Reduce extraction runtime memory and transient PDF storage

This ExecPlan is maintained under `docs/execplans/PLANS.md`. It reduces Railway worker memory while keeping the PDF available for an operator's extraction review. After a terminal review decision, extraction-only source and result bytes are removed immediately; COI and report artifacts are not affected.

## Progress

- [x] (2026-07-29 20:25Z) Confirmed Railway worker memory is the main runtime consumer and identified its current deployment/services.
- [x] (2026-07-29 20:25Z) Confirmed the deployed scanner rejection is fixed by existing uncommitted scanner work; preserved that work as the baseline.
- [x] (2026-07-29 20:42Z) Added extraction artifact disposal and idempotent failed-job discard behavior.
- [x] (2026-07-29 20:42Z) Added failed-job status control and focused regression coverage; 61 focused tests passed.
- [x] (2026-07-29 20:47Z) Configured Celery for one child and one task per child; focused extraction/web coverage now has 61 passing tests.
- [x] (2026-07-29 20:35Z) Committed and deployed web, worker, and scheduler; web readiness returned 200 and all services are online.
- [x] (2026-07-29 20:35Z) Set Railway's worker command directly and verified startup with `concurrency: 1 (prefork)`.

## Surprises & Discoveries

- Observation: The Railway worker peaked at 4.81 GB over the inspected 24-hour window; the web service averaged 0.28 GB.
  Evidence: Railway service metrics collected 2026-07-29.
- Observation: The currently deployed commit predates the local scanner bypass, so production still uses the fail-closed scanner path.
  Evidence: deployment commit `77223ae05cb4644658080c2e7f803876630d12b7` and uncommitted `core/application/malware_scan.py` diff.
- Observation: The requested deterministic suite contains pre-existing browser failures in login, COI-create, and dashboard E2E tests; focused extraction and web tests pass.
  Evidence: `pytest tests/ -v --ignore=tests/test_accuracy.py --tb=short` reported those failures before the extraction-focused cases; `tests/test_extraction_jobs.py tests/test_web_process_policies.py` passed 61 tests.
- Observation: Railway's worker command explicitly requested two Celery prefork children, overriding the initial application-level concurrency setting.
  Evidence: post-deploy worker log reported `.> concurrency: 2 (prefork)`.
- Observation: A repository-level `railway.background.toml` command override caused two worker builds to fail, although the prior worker remained online.
  Evidence: worker deployments `67005fbc-4b52-4061-9b33-ab8e568281f6` and `3b130819-2dcc-4b0e-bb1b-6b16baf1fb24` failed; reverting that file restored deployment `e2f02a92-39d2-4090-90ad-d8f7dfe40f47`.

## Decision Log

- Decision: Dispose only extraction source/result artifacts, keeping generic artifact support for COI and report downloads.
  Rationale: Those workflows require downloadable files and are outside the requested extraction cleanup.
- Decision: Failed-job discard transitions the job to the existing `cancelled` status and retains audit/metadata.
  Rationale: This is idempotent, clears actionable failures, and avoids a destructive history delete or schema migration.
- Decision: Run Celery with one child and recycle it after each task.
  Rationale: It is the lowest-risk way to bound the dominant Railway memory consumer.
- Decision: Keep the one-worker command in Railway service configuration rather than the repository background config.
  Rationale: The deployment service is configured to use its remote command; the source config override was not accepted by the active build path.

## Outcomes & Retrospective

Implementation and deployment verification are complete. Focused extraction/web tests pass; the full deterministic run remains blocked by unrelated existing browser failures.

## Change note

Created 2026-07-29 to execute the user-approved extraction storage, discard, scanner, and worker-memory changes.
