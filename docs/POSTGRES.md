# PostgreSQL cutover (Phase 2)

## When to do this

After production hosting is stable. Do **not** combine this with a major schema redesign or a large UI migration. Streamlit Cloud continues on SQLite until an explicit cutover decision. The next UI is React + TypeScript + Vite (separate repo) — see [`FRONTEND_STRATEGY.md`](FRONTEND_STRATEGY.md).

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

7. Restart the app and run verification:
   - `pytest tests/ -v --ignore=tests/test_accuracy.py`
   - `pytest tests/test_postgres_integration.py -m postgres` (requires `DATABASE_URL`; asserts `documents` and `policy_transactions` rows after extraction save)
   - Backup export from Settings
   - Create COI smoke test

## Rollback

Keep the SQLite file until Postgres has run cleanly for at least one week. To roll back, unset `DATABASE_URL` and restart against `insurance_data.db`.

## Notes

- Backup bundles still contain `insurance_data.db` for portability.
- Import merge accepts SQLite uploads and merges into the live engine (Postgres or SQLite).
- SQLite-only runtime `ALTER TABLE` helpers in `init_db()` do not run on Postgres; use Alembic for new columns.
- Enterprise schema tables (`parties`, `accounts`, `policy_masters`, `policy_terms`, `documents`, `policy_transactions`) are created by Alembic and dual-written on save.
- `tests/test_postgres_integration.py` verifies extraction save creates at least one `documents` row and one `policy_transactions` issuance row per policy.
