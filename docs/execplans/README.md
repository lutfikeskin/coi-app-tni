# ExecPlans

Living execution plans follow [`docs/execplans/PLANS.md`](PLANS.md). Keep each plan's `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` current. New living plans belong directly in this directory; list completed plans under Completed and preserve unresolved gates in `docs/ROADMAP.md`.

## Active plans

| Plan | Purpose |
|---|---|
| [`extraction_library.md`](extraction_library.md) | Turn the extraction pipeline into an internal library (`policyextract`) with hard boundaries and one module per product, for reuse across the company's insurance projects. Milestone 1 is PR #166, Milestone 2 is in progress, and Milestone 3d designs the product and coverage modules. |
| [`personal_auto_product_module.md`](personal_auto_product_module.md) | Folded into `extraction_library.md`, Milestone 3d: Personal Auto is the first product built under the per-product module layout. |
| [`bitrix_assistant_bot.md`](bitrix_assistant_bot.md) | Let admins ask the in-app assistant questions from a one-on-one Bitrix chat with a "TNI Assistant" bot. |
| [`customer_servicing_identity_application_lifecycle.md`](customer_servicing_identity_application_lifecycle.md) | Preserve servicing-customer identity for commercial policies and accept Application documents as bound policies. |
| [`cleanup_and_hardening_2026-09.md`](cleanup_and_hardening_2026-09.md) | Remove dead Streamlit/SQLite code and fix admin, extraction and logging features that do not work in production. |
| [`railway_postgres_data_import_2026-07.md`](railway_postgres_data_import_2026-07.md) | Complete the remaining authenticated staging smoke evidence for the Railway PostgreSQL import. |

## Completed

| Plan | Outcome |
|---|---|
| [`htmx_4_migration.md`](htmx_4_migration.md) | HTMX 4 migration merged in #60. |
| [`reduce_extraction_runtime_memory_2026-07.md`](reduce_extraction_runtime_memory_2026-07.md) | Extraction memory bounded and deployed (2026-07-29). |

Current architecture and policy remain in the root guides and authoritative documentation.

Authoring reference: [PLANS.md](PLANS.md).
