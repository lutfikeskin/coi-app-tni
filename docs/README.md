# Documentation index

This is the sole router for current documentation. Mandatory safety and boundary rules remain in root [`AGENTS.md`](../AGENTS.md), the sole agent guide.

## Evidence and intent

These documents explain intent, decisions, and operating context. Current runtime behavior and deployed configuration are the strongest evidence of the running system, followed by code, migrations, and tests. When prose differs, verify the implementation and update the owning document rather than coding to stale text.

## Read by task

| Task | Authority |
|---|---|
| Repository navigation and ownership | This document |
| System boundaries and runtime composition | [`ARCHITECTURE.md`](ARCHITECTURE.md) |
| Focused tests, local runs, closure gates | [`DEVELOPMENT.md`](DEVELOPMENT.md) |
| Extraction, cache, canonical limits, accuracy | [`EXTRACTION.md`](EXTRACTION.md) |
| Current identifier-protection status | [`IDENTIFIER_PROTECTION.md`](IDENTIFIER_PROTECTION.md) |
| Schema, persistence, audit, provenance, backfills | [`DATABASE.md`](DATABASE.md) |
| Authentication, authorization, CSRF, secrets, safe errors | [`SECURITY.md`](SECURITY.md) |
| Local services, workers, storage, deployment, cutover, recovery | [`OPERATIONS.md`](OPERATIONS.md) |
| Environment variables and Google OAuth setup for hosting | [`CONFIGURATION.md`](CONFIGURATION.md) |
| Current pages and workflow behavior | [`page-contracts/README.md`](page-contracts/README.md) |
| Inbox triage (shadow-mode COI request detection) | [`INBOX_TRIAGE.md`](INBOX_TRIAGE.md) |
| In-app assistant: behavior, limits, activation | [`IN_APP_AGENT.md`](IN_APP_AGENT.md) (checklist in [`agent/TODO.md`](agent/TODO.md)) |

## Ownership rules

The domain authorities are [`ARCHITECTURE.md`](ARCHITECTURE.md), [`DEVELOPMENT.md`](DEVELOPMENT.md), [`EXTRACTION.md`](EXTRACTION.md), [`DATABASE.md`](DATABASE.md), [`SECURITY.md`](SECURITY.md), and [`OPERATIONS.md`](OPERATIONS.md). `ARCHITECTURE.md` owns technical boundaries; page contracts own observable behavior. `OPERATIONS.md` owns executable deployment and recovery procedure, and [`CONFIGURATION.md`](CONFIGURATION.md) owns the environment variable reference. [`INBOX_TRIAGE.md`](INBOX_TRIAGE.md) owns inbox triage. [`IN_APP_AGENT.md`](IN_APP_AGENT.md) owns the assistant; the `agent/` folder holds its checklist and security audit.

Roadmaps, implementation plans, and task prompts are local-only planning material and are not included in fresh clones.

Use code search and language-server references after choosing an entry point.
