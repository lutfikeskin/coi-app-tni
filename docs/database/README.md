# Document-intelligence database sources

This directory indexes database material for the document-intelligence migration and explicitly separates target design from current implementation.

## Current implementation truth

The current ORM declarations are in [`../../core/database.py`](../../core/database.py), and the immutable migration history is under [`../../alembic/versions/`](../../alembic/versions/). Application behavior and current schema claims must be verified against those sources and their tests. PostgreSQL is the target enterprise datastore for the broader platform, but M00 does not change or execute schema.

## Target design source

[`coi_platform_core_31_tables.sql`](coi_platform_core_31_tables.sql) is a preserved, design-only target for a new PostgreSQL database. It contains 31 `CREATE TABLE` statements and is not the current ORM/Alembic schema, a migration, a bootstrap script, or an instruction to execute SQL. Its provider-neutral and tenant-safe concepts require separate approved milestone packets before any implementation.

**Restored onto `new-extraction-pipeline` (2026-08-07)** from `extract/00-governance`. Observed SHA-256 of the design SQL bytes:

`9847e7143ec8a39d0f0cec8b71bfb0c5106acf3cf68d71c5cf20887b4a830e6a`

NEP additive slices already shipped (document-core / candidates) diverge from this target design in naming and columns; see [`../architecture/insurance_document_intelligence_nep_deviation_record.md`](../architecture/insurance_document_intelligence_nep_deviation_record.md).

## Source rules

- Preserve the SQL design source bytes and verify its hash before and after governance work.
- Never describe the target SQL as current production schema.
- Additive schema slices require a new Alembic revision, tenant-consistent relationships, explicit deletion behavior, and independent database review.
- Do not execute this SQL during M00 or as a bootstrap of the integration branch.
