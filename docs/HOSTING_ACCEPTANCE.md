# Hosting acceptance and rollout

This checklist records external acceptance separately from repository changes.
Unchecked items are not claims about the current Railway environment. Never
copy secrets, document contents, customer identifiers or signed URLs into evidence.

## Release sequence

1. Review the code diff and run CI against the exact release commit. Keep the
   currently deployed image/commit available for application rollback.
2. In each Railway service, check `APP_ENV=production`, the correct explicit
   `SERVICE_ROLE`, PostgreSQL, Redis, S3, and web proxy settings. Run
   `python -m core.platform.production` there. Correct configuration before
   deploying; changing `APP_ENV` to development is not a remediation.
3. Confirm `WEB_EXTRACTION_JOBS_CELERY` / `WEB_REPORT_JOBS_CELERY` for the enabled
   workflows, matching bucket/prefix in web and workers, and one scheduler.
4. Deploy compatible workers and web from the tested image, with one scheduler.
   The web predeploy remains the migration owner. This change adds no schema
   migration and does not change extraction prompts or strategy.
5. Verify HTTP readiness and run the operational read checks, then explicitly
   run `python scripts/check_operational_dependencies.py --exercise`. A failed
   synthetic check blocks acceptance; inspect protected platform diagnostics.
6. Exercise login and the primary policy/COI workflow using approved test data.
   Do not call a live AI provider as part of an automated deployment test.
7. If the application regresses, restore the previous image/commit and correct
   settings. Do not restore an old database merely to undo this code release.

## Evidence and ownership

| Acceptance item | Owner to assign | Evidence required | Status |
|---|---|---|---|
| Company-controlled hosting, repository, OAuth/provider and billing accounts | Company + partner IT | Access/ownership inventory in the approved private system | Open |
| Service configuration, private ingress and private/encrypted storage | Partner IT | Per-service startup validation; proxy boundary and bucket policy review | Open |
| CI enforced before merge | Repository owner | Required deterministic, browser, PostgreSQL and image checks on main | Blocked: protection API returned HTTP 403 for the current private-repo plan on 2026-09-08 |
| Dependency monitoring and notification | Partner IT | Scheduled synthetic check, induced failure, received alert and recovery notification | Open |
| Database plus object recovery | Partner IT + application owner | Isolated restore record with measured recovery time and verified application invariants | Open |
| Malware scanner and failure handling | Partner IT + application owner | Selected private service, adapter tests, rollout and outage behavior | Open |
| Operator acceptance | Business owner | Login, review, update/duplicate and COI workflow sign-off | Open |

The GitHub API response requests a plan upgrade or repository visibility change.
Do not change visibility to obtain protection. The account owner must resolve
eligibility; manual review is an interim procedure, not equivalent enforcement.

## Recovery rehearsal

- Agree recovery-time and acceptable-data-loss targets before the rehearsal.
  Record the responsible owner, backup age, retention and credential custody.
- Restore a managed PostgreSQL snapshot and the corresponding retained object
  data into a separate approved environment. Never overwrite production to test
  recovery. Application portable exports are not a full infrastructure backup.
- Keep external delivery/provider integrations disabled. Verify schema revision,
  aggregate policy/revision counts, tenant relationships, and representative
  authorized artifact retrieval; avoid publishing row values as evidence.
- Run the dependency exercise there with explicit rehearsal settings. Record
  elapsed recovery time, achieved restore point, gaps and operator sign-off.
- Dispose of the rehearsal environment only after the owner confirms evidence
  and retention requirements; do not automate production snapshot deletion.

## Scanner acceptance (separate integration)

The existing allow-all scanner is still active. This release does not silently
block current uploads before a replacement exists. The partner must select the
private scanner service and its network/credential contract before adapter work.
Use the existing `MalwareScanner` interface, scan quarantined bytes before
promotion, reject detections, and fail closed on timeout/unavailability. Test
clean, detected, malformed-response and outage cases without real customer
documents. Do not forward documents to a public scanning service. Deploy and
verify the service before enabling fail-closed production promotion.

Do not mark P1 operational acceptance complete until these external checks have
actual evidence. Source tests and a successful page load are insufficient.

## Additional storage follow-up

The existing S3 adapter checks for a key before writing it; this is not an atomic
conditional create under concurrent writers. Review conditional-write support
on the selected object-storage service before claiming overwrite protection
under contention. This release centralizes store construction but does not change
that pre-existing write protocol.

## Local implementation verification — 2026-09-08

- Clean Python 3.12.13 environment installed with `requirements.lock` constraints:
  51 focused configuration, operations, fixture-promotion and documentation tests passed.
- After removing four low-value tests and separating fixture validation from
  OS symlink creation, the full non-provider, non-browser suite passed:
  **1,462 passed, 25 skipped, zero failures**. Symlink rejection is tested through
  simulated link detection before any destination write; malformed-input tests
  run independently. No production validation was weakened.
- Workflow YAML and deployment shell syntax were checked. No extraction model,
  prompt, schema or Alembic migration changed. LF checkout rules restore the
  committed extraction fingerprint on Windows.
- Docker is unavailable on this workstation. PR CI for the initial implementation
  (`8592d7d`) passed the image, PostgreSQL, browser and provider-free jobs; latest
  check status remains attached to the PR. No local image build, live provider
  run, production restore, alert delivery or scanner deployment is claimed.
