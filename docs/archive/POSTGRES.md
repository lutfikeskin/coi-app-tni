# PostgreSQL cutover (Phase 2)

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

## When to do this

PostgreSQL development and integration testing proceed alongside the FastAPI/Jinja/HTMX migration, but production database cutover remains a separately rehearsed operation. Streamlit continues on SQLite until the database cutover gate is approved. Before the first new-web **write** workflow reaches production, Streamlit and FastAPI must share the same managed PostgreSQL database so workflow rollback can switch presentation layers without losing current data. See [`FRONTEND_STRATEGY.md`](FRONTEND_STRATEGY.md).

Do not combine the production database switch with a large schema redesign or a frontend workflow launch. Prepare and test schema, migration, reconciliation, backup, and rollback first; move Streamlit to PostgreSQL and soak it; then enable web writes in a later change.

## Local development

The checked-in compose profile binds PostgreSQL only to localhost and uses development-only defaults from `.env.example`:

```powershell
docker compose -f deploy/docker-compose.yml up -d postgres
$env:DATABASE_URL = "postgresql+psycopg2://coi_app:coi_app_dev@localhost:5432/coi_app"
.\.venv\Scripts\python.exe -m alembic upgrade head
```

Use `docker compose -f deploy/docker-compose.yml down` to stop the container without deleting data. Add `-v` only when intentionally deleting the local PostgreSQL volume.

When `DATABASE_URL` is unset, the app uses `SQLITE_DB_PATH` or `insurance_data.db` as today. The application and Alembic now resolve the same SQLite override path.

## Migration steps

1. Provision Postgres (see `deploy/docker-compose.yml` when available).
2. Set `DATABASE_URL` in server `.env` or local shell.
3. **SQLite databases upgraded via `init_db()` only:** stamp Alembic without re-running migrations:

   ```powershell
   .\.venv\Scripts\python.exe scripts\stamp_alembic_head_if_current.py --db insurance_data.db
   ```

   Use `alembic upgrade head` only on fresh Postgres or SQLite that has not already received enterprise tables from `init_db()`.
4. Run Alembic on fresh targets: `alembic upgrade head`
5. Copy SQLite data:

   ```powershell
   .\.venv\Scripts\python.exe scripts\migrate_sqlite_to_postgres.py --sqlite insurance_data.db
   ```

6. Reconcile counts:

   ```powershell
   .\.venv\Scripts\python.exe scripts\reconcile_sqlite_postgres.py --sqlite insurance_data.db --json
   ```

7. Run verification:
   - `pytest tests/ -v --ignore=tests/test_accuracy.py`
   - `pytest tests/test_postgres_integration.py -m postgres` (requires `DATABASE_URL`; asserts `documents` and `policy_transactions` rows after extraction save)
   - `pytest tests/test_job_concurrency_postgres.py -m "postgres and concurrency"` (requires `DATABASE_URL`; claim/create/lease/outbox contention)
   - Backup export from Settings
   - Create COI smoke test

## Rollback

Keep the reconciled SQLite file and migration evidence until PostgreSQL has run cleanly for at least one business week. Before any production write reaches PostgreSQL, rollback may unset `DATABASE_URL` and restart Streamlit against `insurance_data.db` after verifying that no newer write would be lost.

After Streamlit or FastAPI accepts a new production write in PostgreSQL, the old SQLite file is no longer a valid rollback target. From that point, workflow rollback means disabling the new web feature flag and routing users back to Streamlit while both presentations continue to use PostgreSQL. Database recovery uses managed PostgreSQL snapshots or point-in-time recovery, not the stale SQLite file.

## Notes

- Backup bundles still contain `insurance_data.db` for portability.
- Import merge accepts SQLite uploads and merges into the live engine (Postgres or SQLite).
- SQLite-only runtime `ALTER TABLE` helpers in `init_db()` do not run on Postgres; use Alembic for new columns.
- Enterprise schema tables (`parties`, `accounts`, `policy_masters`, `policy_terms`, `documents`, `policy_transactions`) are created by Alembic and dual-written on save.
- `tests/test_postgres_integration.py` verifies extraction save creates at least one `documents` row and one `policy_transactions` issuance row per policy.
