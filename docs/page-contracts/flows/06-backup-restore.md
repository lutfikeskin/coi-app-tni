# Backup and restore boundary

| Field | Value |
|---|---|
| Contract ID | `FC-06` |
| Surface | None in the web application |
| Entry point | None |
| Capability | None |
| Current state | The Settings backup export was removed in September 2026; there is no backup or restore UI |
| Sources | [Operations](../../OPERATIONS.md) |

## Current behavior

The application does not create, download, or restore backups. The former Settings export packaged a local SQLite file, which does not exist on the PostgreSQL deployment, so it could not work in production and was removed.

## Where backups live

PostgreSQL and the private object-storage bucket are backed up by the hosting environment: Railway's database backups today, and the company's own `pg_dump` and bucket replication once the application is self-hosted. Restores follow the operator procedures in [Operations](../../OPERATIONS.md) and are validated in an isolated environment before touching production.
