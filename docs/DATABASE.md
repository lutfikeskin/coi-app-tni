# Database

The application uses SQLite through SQLAlchemy. Existing Alembic migrations are immutable; schema changes require a new migration. `init_db()` also creates missing tables for deployments that initialize directly from model metadata.

## Audit events

`audit_events` is the append-only, user-attributed record of critical application actions. It is separate from operational `app_events` telemetry and from `policy_history`, which retains detailed policy diffs.

Each event stores a UUID, UTC timestamp, optional `app_users` reference, normalized actor email snapshot, role, action/category/outcome, correlation ID, safe object reference, and allowlisted redacted metadata. Actor snapshots remain readable to admins when imported records cannot be linked to a local user.

Audit metadata must never contain OAuth credentials, API keys, generated files, email bodies or recipients, complete policy payloads, policy numbers, VINs, driver license numbers, or raw policy edit values. Policy edits store only changed field names in audit metadata; detailed values remain in `policy_history`.

The default audit retention is 365 days and can be changed with `AUDIT_RETENTION_DAYS`. Cleanup is independent from telemetry retention. Unified backup format v2 includes audit events, deduplicates them by UUID, and remaps actors by normalized email. Version-1 bundles remain importable.
