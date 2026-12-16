# Future work backlog

Local-only prioritized backlog for the company handoff, reviewed 2026-09-24.
This file is gitignored and is not present in fresh clones. Work top to bottom
within each tier; externally owned operational work may run alongside application
fixes. This is a backlog, not authorization to start every item. Detailed evidence
and existing open gates remain in [Roadmap](ROADMAP.md).

## P1 — Production safety and operational ownership

- [ ] Plan the move from Railway to the company's own private servers: company-controlled accounts and access, PostgreSQL, Redis and S3-compatible storage there, incident response, data retention/location, and external AI processing requirements. Keep the app host-neutral until then.
- [ ] Verify production persistence settings on Railway. Startup validation already rejects missing PostgreSQL, Redis, S3 and proxy settings. Checked 2026-09-24: jobs run on Celery, one scheduler, object storage works. Still open: bucket privacy and ingress/proxy review.
- [x] Implement shared production startup validation and shared web/worker artifact-store construction; keep deployment configuration, bucket privacy and scheduler/ingress verification open until checked in the actual service environment.
- [ ] Demonstrate PostgreSQL and object-storage backup restoration in an isolated environment; record recovery time/data-loss targets, retention, recovery steps, and an accountable owner.
- [ ] Integrate a real private malware scanner for document uploads, including quarantine and tested outage behavior. The current allow-all implementation is not scanning.
- [ ] Verify monitoring and safe logging: actionable alerts for database, Redis, storage and worker failures, a background-job smoke check, and a tested incident notification destination. Do not log raw policy data or secrets.
- [x] Add a bounded operational-check CLI with read-only checks by default and explicit synthetic S3/worker exercises; external scheduling and alarm delivery remain open.

## P2 — Reliable releases and operator confidence

- [x] CI runs on every PR: Ruff, tests, browser tests, PostgreSQL migrations and a Docker image smoke check, all on Python 3.12 with `requirements.lock`.
- [ ] Branch protection: blocked. GitHub requires Pro (or a public repo) for protection rules on a private repo. Decide whether to upgrade.
- [ ] Extend the existing test suite only for demonstrated gaps: production configuration failures, recovery/storage behavior, authorization/tenant boundaries, and critical policy/COI workflows. Complete the isolated PostgreSQL and operator evidence gates in the Roadmap; do not rebuild the test suite from scratch.
- [ ] Strengthen extraction evaluation with reviewed sanitized fixtures and protected holdouts; measure critical-field accuracy, correction burden, cost and latency before changing extraction strategy. Live provider runs require explicit authorization.
- [ ] Create concise operator guides for upload, review, duplicate/update handling and document issuance; record user acceptance of the primary workflows. Existing technical documentation is not a substitute for operator instructions.
- [ ] Document integration endpoints (Bitrix, Gmail/Google OAuth, health checks), their auth and limits. Configuration is already covered by `docs/CONFIGURATION.md`.

## P3 — Product improvements justified by business demand

- [ ] Incoming COI Requests: forward the Sales mailbox to an inbound webhook, parse and match requests to policies, and list them on a role-gated page with one-click COI and Gmail draft. Drafts only, never auto-send. Verify additional insured claims against the policy.
- [ ] Promote Personal Auto from the thin shared AutoProductProfile to a first-class product module under `modules/extraction/products/` when its usage or maintenance needs justify it. Follow the Commercial Auto reference through the ExtractionProductProfile seam without growing shared global conditionals.
- [ ] Connect to external APIs for policy data retrieval after selecting a concrete carrier/CRM use case, securing access, and defining source ownership and conflict handling.
- [ ] Evaluate a data extraction library only against a measured accuracy, cost or latency gap using the frozen evaluation baseline; do not add another parsing framework speculatively.
- [ ] Assess ACORD mapping requirements for the selected integration use case before migrating policy management, schema or API contracts. Keep broad schema conversion deferred until scope and compatibility are established.

## P4 — Deferred organization and exploratory features

- [ ] Group document generators `coi`, `cancellation`, and `no_loss` under `modules/documents/` (or `modules/issuance/`), keeping `modules/extraction/` separate. Start with thin re-exports, then update callers in a follow-up. Pure organizational refactor with no behavior change; defer until after the hosting review and higher-priority operational work.
- [ ] In-app co-pilot: a domain-specific AI agent that helps with policy lookup, COIs and documents. Start after the core workflows are reliable; the user confirms every consequential action.

## Completed preparation

- [x] Repository handoff hygiene prepared on the working branch: archived historical plans, relocated the plan authoring guide, removed tracked local tooling outputs, and excluded local secrets/test artifacts from container builds. Focused documentation/architecture checks passed. This does not mean merged or deployed.
- [x] Prepared a bounded hosting review checklist; corrected misleading production-enforcement documentation. Live infrastructure validation and the P1 acceptance work above remain open.
