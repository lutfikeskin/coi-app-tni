# Phase 1 Legacy Backfill (2026-07)

Living document per `.agent/PLANS.md`.

## Purpose / Big Picture

Bring legacy production SQLite rows forward to canonical integer coverages, normalized vehicles/VINs, and resolved NAIC — on a **backup copy** before any Streamlit Cloud production apply or Alembic column drops.

## Progress

- [x] (2026-07-02) M0: `backups/phase1_working.db` from local `insurance_data.db`; baseline recorded.
- [x] (2026-07-02) M1: Coverage migration dry-run + apply (`254 migrated`, `67 ok_existing`, `3 skipped`, `0 manual_review`).
- [x] (2026-07-02) M2: `normalize_vehicle_records.py` VIN persist fix; apply `--skip-nhtsa` (`1` vehicle changed).
- [x] (2026-07-02) M3: `scripts/backfill_policy_naic.py` created; apply (`248` resolved, `0` missing NAIC after).
- [x] (2026-07-02) M4: `tests/test_backfill_scripts.py` (6 tests).
- [x] (2026-07-02) M5: Backup-copy verification + full pytest (`415 passed`, 1 skipped).
- [x] (2026-07-02) M6: `ROADMAP.md`, `DATABASE.md`, `AGENTS.md`, `HANDOFF_2026-06.md` updated.
- [x] (2026-07-02) M7: Production import verified on Streamlit Cloud.

## Production apply (2026-07-02)

- Source: `insurance_app_backup_20260702_191013.zip` (333 policies, 227 missing NAIC)
- Scripts: coverage `ok_existing` (333); vehicles 0 changed; NAIC 227 resolved
- Alembic: schema already at head via `init_db`; `alembic_version` stamped `b0c1d2e3f4a5`
- Import: `insurance_app_backup_20260702_migrated.zip` — operator confirmed OK


- Observation: `migrate_policy_limits_to_coverages.py` requires all `LEGACY_FLAT_COLUMNS` present in SQLite; partial ALTER yields `skipped` policies.
  Evidence: `test_migrate_policy_creates_coverage_from_legacy_flat_limit` failed until all columns added in test helper.
- Observation: PowerShell `>` redirect writes UTF-16; use Python stdout or `Out-File -Encoding utf8` for JSON archives.
  Evidence: `json.load` failed on `backups/coverage_apply.json` with UTF-16 BOM.

## Decision Log

- Decision: Use local `insurance_data.db` copy when Settings export unavailable in dev.
  Rationale: Plan allows offline copy; same schema as production app data.
  Date: 2026-07-02
- Decision: Run vehicle normalization with `--skip-nhtsa` first on backup copy.
  Rationale: Only 1 vehicle needed changes; avoids vPIC rate limits.
  Date: 2026-07-02

## Outcomes & Retrospective

Backup-copy backfill complete for coverage limits, vehicles/VIN, and NAIC. Production import verified 2026-07-02 (`insurance_app_backup_20260702_migrated.zip`): 333 policies, 227 NAIC resolved, schema at Alembic head (`b0c1d2e3f4a5`).

## Artifacts and Notes

Baseline on `backups/phase1_working.db` (2026-07-02):

- policies: 324
- vehicles: 398
- coverages: 1616
- policies_missing_naic: 248

Post-apply:

- coverages: 1619
- policies_missing_naic: 0
- coverage migration summary: migrated 254, ok_existing 67, skipped 3
- vehicles changed: 1 (`--skip-nhtsa`)

## Validation

```bash
.venv\Scripts\python.exe scripts\migrate_policy_limits_to_coverages.py --db backups\phase1_working.db --json
.venv\Scripts\python.exe scripts\normalize_vehicle_records.py --db backups\phase1_working.db --skip-nhtsa --json
.venv\Scripts\python.exe scripts\backfill_policy_naic.py --db backups\phase1_working.db --json
.venv\Scripts\python.exe -m pytest tests/test_backfill_scripts.py -q
.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py
```

Results: `415 passed`, 1 skipped.
