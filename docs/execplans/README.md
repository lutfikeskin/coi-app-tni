# ExecPlans

Living execution plans follow [`.agent/PLANS.md`](../../.agent/PLANS.md). Keep each plan's `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` current. New living plans belong directly in `docs/execplans/`; completed plans move to [`completed/`](completed/README.md).

## Active plans

| Plan | Purpose |
|---|---|
| [`agent_guide_information_architecture_2026-07.md`](agent_guide_information_architecture_2026-07.md) | Shorten the root agent guides and move detailed navigation, change-impact, and testing material into focused docs. |
| [`bitrix_scheduled_premium_sync.md`](bitrix_scheduled_premium_sync.md) | Operate scheduled Bitrix premium synchronization with safe matching, observability, and controls. |
| [`customer_identity_web_writes.md`](customer_identity_web_writes.md) | Deliver conflict-safe customer identity edits in the FastAPI web migration. |
| [`enterprise_database_evolution.md`](enterprise_database_evolution.md) | Evolve the SQLite-first schema additively toward the enterprise model and eventual PostgreSQL cutover. |
| [`extraction_enterprise_hardening.md`](extraction_enterprise_hardening.md) | Strengthen extraction provenance, review, evaluation, and product extension boundaries. |
| [`htmx_jinja_migration.md`](htmx_jinja_migration.md) | Migrate workflows from Streamlit to FastAPI/Jinja/HTMX one production-safe cutover at a time. |
| [`kimpho_memo_extraction_completeness.md`](kimpho_memo_extraction_completeness.md) | Preserve complete Kimpho-style memorandum extraction across canonicalization, review, and save. |
| [`process_policies_ux_overhaul.md`](process_policies_ux_overhaul.md) | **Complete 2026-07-20** — Simplify Process Policies upload, per-document decisions, and side-by-side review (landed on `htmx-extraction-improvement`; merge back to migration line when ready). |
| [`re_extraction_diff_integrity.md`](re_extraction_diff_integrity.md) | Keep re-extraction diffs truthful and exact duplicate runs audit-safe. |
| [`review_screen_memo_coverage_integrity.md`](review_screen_memo_coverage_integrity.md) | Align Process Policies memo coverage display, editing, and persisted coverage rows. |
| [`streamlit_parity_web_workflows_2026-07.md`](streamlit_parity_web_workflows_2026-07.md) | Close remaining Streamlit-to-web workflow parity gaps on the migration branch. |
| [`streamlit_visual_parity_2026-07.md`](streamlit_visual_parity_2026-07.md) | **Complete 2026-07-20** — Align the complete web interface with the familiar Streamlit visual language while retaining accessible HTMX behavior. |
| [`ux_local_testing_remediation_2026-07-17.md`](ux_local_testing_remediation_2026-07-17.md) | **Complete** — Reproduce and remediate the ten findings from the 2026-07-17 local FastAPI UX walkthrough (`70cb851`). |
| [`thermos_production_hardening_2026-07.md`](thermos_production_hardening_2026-07.md) | Complete production hardening and operational safeguards for the Thermos-related workstream. |
| [`thermos_htmx_extraction_pr_hardening_2026-07.md`](thermos_htmx_extraction_pr_hardening_2026-07.md) | Harden `htmx-extraction-improvement` after Thermos review before PR into the migration line. |

## Completed plans

The completed archive is indexed in [`completed/README.md`](completed/README.md). Completed plans are historical evidence; current architecture and policy remain in the root guides and canonical domain documentation.
