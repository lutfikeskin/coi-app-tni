# Documentation index

This is the sole router for current documentation. Mandatory safety and boundary rules remain in [`AGENTS.md`](../AGENTS.md) and [`CLAUDE.md`](../CLAUDE.md).

## Evidence and intent

These documents explain intent, decisions, and operating context. Current runtime behavior and deployed configuration are the strongest evidence of the running system, followed by code, migrations, and tests. When prose differs, verify the implementation and update the owning document rather than coding to stale text.

## Read by task

| Task | Authority |
|---|---|
| Repository navigation and ownership | This document |
| System boundaries, runtime composition, migration architecture | [`ARCHITECTURE.md`](ARCHITECTURE.md) |
| Current product state, sequencing, gates, deferred work | [`ROADMAP.md`](ROADMAP.md) |
| NEP integration and milestone merge status | [`architecture/nep_status_ledger.md`](architecture/nep_status_ledger.md) |
| Focused tests, local runs, closure gates | [`DEVELOPMENT.md`](DEVELOPMENT.md) |
| Extraction, cache, canonical limits, accuracy | [`EXTRACTION.md`](EXTRACTION.md) |
| Schema, persistence, audit, provenance, backfills | [`DATABASE.md`](DATABASE.md) |
| Authentication, authorization, CSRF, secrets, safe errors | [`SECURITY.md`](SECURITY.md) |
| Local services, workers, storage, deployment, cutover, recovery | [`OPERATIONS.md`](OPERATIONS.md) |
| Observable workflow and parity contracts | [`page-contracts/README.md`](page-contracts/README.md) |
| Living implementation plans | [`execplans/README.md`](execplans/README.md) |
| Document-intelligence target architecture | [`architecture/README.md`](architecture/README.md) |
| Target schema design (do not execute) | [`database/README.md`](database/README.md) |
| NEP vs M00 plan deviations | [`architecture/insurance_document_intelligence_nep_deviation_record.md`](architecture/insurance_document_intelligence_nep_deviation_record.md) |
| DI cleanup / roadmap replan (planner entry) | [`architecture/SOL_CLEANUP_AND_ROADMAP_REPLAN_BRIEF.md`](architecture/SOL_CLEANUP_AND_ROADMAP_REPLAN_BRIEF.md) |
| ExecPlan lifecycle and authoring | [`.agent/PLANS.md`](../.agent/PLANS.md) |

Root guides (`ARCHITECTURE.md`, `EXTRACTION.md`, `DATABASE.md`, …) describe the **current** system. `architecture/` and `database/` hold document-intelligence **target** intent and design-only SQL. Prefer living ExecPlans over agent snapshot notes under [`handoffs/`](handoffs/) — those are non-authoritative turn records and are not required reading for NEP / DI migration.

## Ownership rules

The eight active authorities are this router plus [`ARCHITECTURE.md`](ARCHITECTURE.md), [`ROADMAP.md`](ROADMAP.md), [`DEVELOPMENT.md`](DEVELOPMENT.md), [`EXTRACTION.md`](EXTRACTION.md), [`DATABASE.md`](DATABASE.md), [`SECURITY.md`](SECURITY.md), and [`OPERATIONS.md`](OPERATIONS.md). `ARCHITECTURE.md` owns technical boundaries; page contracts own observable behavior and cutover evidence. `ROADMAP.md` owns current work and gates; the [NEP status ledger](architecture/nep_status_ledger.md) alone owns NEP integration/milestone merge status; living ExecPlans own implementation detail. `OPERATIONS.md` owns executable deployment and recovery procedure.

Use code search and language-server references after choosing an entry point.
