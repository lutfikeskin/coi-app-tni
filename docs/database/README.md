# Document-intelligence database sources

This directory indexes database material for the document-intelligence migration and explicitly separates target design from current implementation.

## Current implementation truth

The current ORM declarations are in [`../../core/database.py`](../../core/database.py), and the immutable migration history is under [`../../alembic/versions/`](../../alembic/versions/). Application behavior and current schema claims must be verified against those sources and their tests. PostgreSQL is the target enterprise datastore for the broader platform, but design SQL in this directory does not change or execute schema.

## Target design source (core platform — 31 tables)

[`coi_platform_core_31_tables.sql`](coi_platform_core_31_tables.sql) is a preserved, design-only target for a new PostgreSQL **core platform** database. It contains 31 `CREATE TABLE` statements (tenants, accounts, policies, documents, `extraction_runs`, `extracted_fields`, jobs, artifacts, and related entities). It is not the current ORM/Alembic schema, a migration, a bootstrap script, or an instruction to execute SQL.

**Restored onto `new-extraction-pipeline` (2026-08-07)** from `extract/00-governance`. Observed SHA-256 of the design SQL bytes:

`9847e7143ec8a39d0f0cec8b71bfb0c5106acf3cf68d71c5cf20887b4a830e6a`

### What this file is not

- It is **not** the document-intelligence extension catalog drawn in architecture roadmap §8 (`document_processor_runs`, text-heavy pages/regions, `field_path` candidates, separate `extraction_resolutions`, planner catalogs, …).
- NEP additive DI slices (`pipeline_component_runs`, geometry-only `document_pages` / `document_regions`, `extraction_candidates` with `field_name`, …) were added via Alembic and are mapped in [`../architecture/nep_shipped_di_schema_map.md`](../architecture/nep_shipped_di_schema_map.md).
- Planners must not invent migrations that “complete” the 31-table file with roadmap §8 names without an approved packet. Prefer additive Alembic over executing or rewriting this SQL.

NEP naming and column divergence from roadmap §8 is also summarized in [`../architecture/insurance_document_intelligence_nep_deviation_record.md`](../architecture/insurance_document_intelligence_nep_deviation_record.md) §4.

## Source rules

- Preserve the SQL design source bytes and verify its hash before and after governance work.
- Never describe the target SQL as current production schema.
- Additive schema slices require a new Alembic revision, tenant-consistent relationships, explicit deletion behavior, and independent database review.
- Do not execute this SQL during M00, cleanup, or as a bootstrap of the integration branch.
