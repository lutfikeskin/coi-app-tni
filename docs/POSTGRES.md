# PostgreSQL cutover (Phase 2)

## When to do this

After production hosting is stable. Do **not** combine this with a major schema redesign or HTMX migration. Streamlit Cloud continues on SQLite until an explicit cutover decision.

## Local development

```powershell
# Example Docker or managed Postgres
$env:DATABASE_URL = "postgresql+psycopg2://coi_app:password@localhost:5432/coi_app"
.\.venv\Scripts\python.exe -m alembic upgrade head
```

When `DATABASE_URL` is unset, the app uses `insurance_data.db` (SQLite) as today.

## Migration steps

1. Provision Postgres (see `deploy/docker-compose.yml` when available).
2. Set `DATABASE_URL` in server `.env` or local shell.
3. Run Alembic: `alembic upgrade head`
4. Copy SQLite data:

   ```powershell
   .\.venv\Scripts\python.exe scripts\migrate_sqlite_to_postgres.py --sqlite insurance_data.db
   ```

5. Reconcile counts:

   ```powershell
   .\.venv\Scripts\python.exe scripts\reconcile_sqlite_postgres.py --sqlite insurance_data.db --json
   ```

6. Restart the app and run verification:
   - `pytest tests/ -v --ignore=tests/test_accuracy.py`
   - `pytest tests/test_postgres_integration.py -m postgres` (requires `DATABASE_URL`)
   - Backup export from Settings
   - Create COI smoke test

## Rollback

Keep the SQLite file until Postgres has run cleanly for at least one week. To roll back, unset `DATABASE_URL` and restart against `insurance_data.db`.

## Notes

- Backup bundles still contain `insurance_data.db` for portability.
- Import merge accepts SQLite uploads and merges into the live engine (Postgres or SQLite).
- SQLite-only runtime `ALTER TABLE` helpers in `init_db()` do not run on Postgres; use Alembic for new columns.
- Enterprise schema tables (`parties`, `accounts`, `policy_masters`, `policy_terms`, `documents`, `policy_transactions`) are created by Alembic and dual-written on save.
