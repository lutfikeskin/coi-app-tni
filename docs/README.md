# Documentation index

This is the sole router for current documentation. Mandatory safety and boundary rules remain in root [`AGENTS.md`](../AGENTS.md), the sole agent guide.

## Evidence and intent

These documents explain intent, decisions, and operating context. Current runtime behavior and deployed configuration are the strongest evidence of the running system, followed by code, migrations, and tests. When prose differs, verify the implementation and update the owning document rather than coding to stale text.

## Read by task

| Task | Authority |
|---|---|
| Repository navigation and ownership | This document |
| Historical implementation records | [`history/README.md`](history/README.md) |
| System boundaries, runtime composition, migration architecture | [`ARCHITECTURE.md`](ARCHITECTURE.md) |
| Current state, sequencing, gates, deferred work | [`ROADMAP.md`](ROADMAP.md) |
| Focused tests, local runs, closure gates | [`DEVELOPMENT.md`](DEVELOPMENT.md) |
| Extraction, cache, canonical limits, accuracy | [`EXTRACTION.md`](EXTRACTION.md) |
| Identifier protection experiment (separate branch; not on main) | [`IDENTIFIER_PROTECTION.md`](IDENTIFIER_PROTECTION.md) |
| Schema, persistence, audit, provenance, backfills | [`DATABASE.md`](DATABASE.md) |
| Authentication, authorization, CSRF, secrets, safe errors | [`SECURITY.md`](SECURITY.md) |
| Local services, workers, storage, deployment, cutover, recovery | [`OPERATIONS.md`](OPERATIONS.md) |
| Observable workflow and parity contracts | [`page-contracts/README.md`](page-contracts/README.md) |
| Living implementation plans | [`execplans/README.md`](execplans/README.md) |
| ExecPlan lifecycle and authoring | [`docs/execplans/PLANS.md`](execplans/PLANS.md) |

## Ownership rules

The eight active authorities are this router plus [`ARCHITECTURE.md`](ARCHITECTURE.md), [`ROADMAP.md`](ROADMAP.md), [`DEVELOPMENT.md`](DEVELOPMENT.md), [`EXTRACTION.md`](EXTRACTION.md), [`DATABASE.md`](DATABASE.md), [`SECURITY.md`](SECURITY.md), and [`OPERATIONS.md`](OPERATIONS.md). `ARCHITECTURE.md` owns technical boundaries; page contracts own observable behavior and cutover evidence. `ROADMAP.md` owns current work and gates; living ExecPlans own implementation detail. `OPERATIONS.md` owns executable deployment and recovery procedure.

Use code search and language-server references after choosing an entry point.
