# Bitrix Scheduled Premium Sync

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

Maintain this document in accordance with [`.agent/PLANS.md`](../../.agent/PLANS.md). Extends the completed Bitrix MVP in [`completed/uncommitted_work_remediation_2026-06-30.md`](completed/uncommitted_work_remediation_2026-06-30.md).

## Purpose / Big Picture

Operators configure `BITRIX_WEBHOOK_URL` (and optional sync toggles) in Streamlit secrets or environment variables. While the app runs, a background scheduler periodically fetches Bitrix deal premiums, matches them to local policies by normalized policy number, and writes premium data only when the local policy does not already have extraction- or manual-sourced premium. The existing **Bitrix Premiums** review page remains for manual fetch/import, and now shows auto-sync status plus a **Sync now** button for admins.

Observable success: start Streamlit with secrets set, open Admin → Bitrix Premiums, see auto-sync status and last run counts. Policies with empty premium gain `premium_source=bitrix`; policies saved from PDF extraction keep their extracted premium unchanged while still receiving `bitrix_deal_id` link metadata when matched.

## Progress

- [x] (2026-07-02) M0 — Alembic migration `c1d2e3f4a5b6_add_bitrix_premium_metadata.py`; `Policy` premium metadata columns; `integration_sync_runs` table; `scripts/backfill_premium_source.py`.
- [x] (2026-07-02) M1 — `core/premium_metadata.py`; extraction/manual/bitrix source on save paths; `should_apply_bitrix_premium` priority in `integrations/bitrix/premium_import.py`; expanded tests.
- [x] (2026-07-02) M2 — `core/application/bitrix_sync.py`; `AppRuntime.bitrix_sync()`; `BITRIX_AUTO_SYNC` / `BITRIX_SYNC_INTERVAL_HOURS` in `RuntimeSettings`.
- [x] (2026-07-02) M3 — `core/platform/bitrix_scheduler.py`; scheduler start in `app.py`; `scripts/run_bitrix_sync.py` CLI.
- [x] (2026-07-02) M4 — `views/bitrix_premiums.py` auto-sync panel, Sync now, secrets-first webhook config.
- [x] (2026-07-02) M5 — `README.md`, `docs/ROADMAP.md` §5/§9, `AGENTS.md` blast-radius rows; `422 passed` non-accuracy pytest.

## Surprises & Discoveries

- Observation: `core/premium_metadata.py` cannot import `integrations.bitrix.client` at module load time without a circular import through `integrations.bitrix.__init__`.
  Evidence: pytest collection `ImportError: cannot import name 'PREMIUM_SOURCE_BITRIX' from partially initialized module 'core.premium_metadata'`. Fixed by keeping premium parsing self-contained in `core/premium_metadata.py`.

- Observation: Policies with non-empty premium but null `premium_source` are treated as protected from Bitrix overwrite (same as `legacy` after backfill).
  Evidence: `test_apply_auto_matches_updates_only_premium_and_records_audit` initially failed until the fixture used an empty premium policy.

## Decision Log

- Decision: Use lightweight `integration_sync_runs` table instead of full `IntegrationJobService`.
  Rationale: Delivers operator-visible run history without blocking on Section 6 platform work.
  Date/Author: 2026-07-02 / implementation agent.

- Decision: Scheduled sync runs in a daemon thread inside Streamlit (`BITRIX_AUTO_SYNC=1`), not external cron.
  Rationale: User-selected approach; CLI `scripts/run_bitrix_sync.py` provides cron parity.
  Date/Author: 2026-07-02 / user + implementation agent.

- Decision: Scheduler runs one sync cycle immediately on startup, then sleeps for `BITRIX_SYNC_INTERVAL_HOURS` between cycles.
  Rationale: Operators see fresh CRM premiums without waiting for the first interval; manual **Sync now** and CLI remain available.
  Date/Author: 2026-07-02 / implementation agent.

- Observation: SQLite allows only one writer at a time. The scheduler opens its own session per cycle while Streamlit pages may write concurrently; keep sync cycles short and rely on SQLAlchemy session-per-request patterns. Postgres removes this writer lock for production cutover.
  Evidence: `core/platform/bitrix_scheduler.py` uses `get_session(db_engine)` in `_run_sync_cycle`; Streamlit pages use separate sessions against the same engine.

- Decision: Bitrix Premiums auto-sync panel reads `BitrixSyncService.latest_run_summary()` (`SyncRunSummary` DTO), not `IntegrationSyncRun` ORM rows in views.
  Rationale: Prevents `DetachedInstanceError` after `session_scope` closes; matches telemetry/portfolio DTO boundaries for Postgres and future Flask routes.
  Date/Author: 2026-07-02 / implementation agent.

- Decision: Bitrix may update `bitrix_deal_id`, `premium_match_status`, and `premium_synced_at` even when premium is protected.
  Rationale: Preserves extraction priority for dollar amounts while still linking CRM deals.
  Date/Author: 2026-07-02 / plan + implementation agent.

## Outcomes & Retrospective

Scheduled Bitrix premium sync is implemented end-to-end: schema metadata, priority rules, sync service with run records, in-process scheduler, admin UI, CLI, and backfill script. Full non-accuracy pytest suite passes (`422 passed, 1 skipped`). Deferred: ranked multi-signal matching, full `IntegrationJobService`, carrier/expiration overwrite, Bitrix memorandum webhook (TODO §10).

## Context and Orientation

Bitrix CRM stores sold-deal premium prices in custom deal fields. The read-only client lives in `integrations/bitrix/client.py`. Matching and apply logic lives in `integrations/bitrix/premium_import.py`. Orchestration for scheduled runs lives in `core/application/bitrix_sync.py`. Configuration resolves through `core/platform/config.py` and `core/platform/streamlit_adapter.py`. The review UI is `views/bitrix_premiums.py`.

Premium provenance is tracked on `policies.premium_source` with values `extraction`, `manual`, `bitrix`, or `legacy`. Extraction saves set `extraction` when a premium is present. Manual edits set `manual`. Bitrix apply sets `bitrix`. The backfill script infers `extraction` or `legacy` for existing rows.

## Plan of Work

Add premium metadata columns and `integration_sync_runs` via Alembic and `core/database.py` `init_db()` compatibility upgrades. Introduce `core/premium_metadata.py` for parsing and priority rules. Wire extraction and manual save paths to set `premium_source`. Refactor Bitrix apply to skip protected premiums but always update link metadata. Add `BitrixSyncService` to record runs and call the import service. Start a daemon scheduler from `app.py` when `BITRIX_AUTO_SYNC=1`. Extend the Bitrix Premiums page with status and Sync now.

## Concrete Steps

    cd C:\Users\Lutfy\Projects\coi-app-tni
    .\.venv\Scripts\python.exe -m alembic upgrade head
    .\.venv\Scripts\python.exe scripts/backfill_premium_source.py --apply
    .\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py

Set secrets:

    BITRIX_WEBHOOK_URL = "https://your-domain.bitrix24.com/rest/1/xxxxx/"
    BITRIX_AUTO_SYNC = "1"
    BITRIX_SYNC_INTERVAL_HOURS = "6"

## Validation and Acceptance

1. Save a policy from extraction with premium → `premium_source=extraction`.
2. Run sync (Sync now or `scripts/run_bitrix_sync.py`) → extracted premium unchanged; `bitrix_deal_id` populated when matched.
3. Policy with empty premium → Bitrix premium applied; `premium_source=bitrix`.
4. Re-sync updates only `bitrix`-sourced premium rows.

## Idempotence and Recovery

Sync apply is idempotent when premiums are unchanged. A running-guard on `integration_sync_runs` skips overlapping cycles. Batch apply rolls back entirely on commit failure (existing test). Backfill script defaults to dry-run; pass `--apply` to commit.

## Artifacts and Notes

    pytest tests/ -v --ignore=tests/test_accuracy.py
    422 passed, 1 skipped

## Interfaces and Dependencies

In `core/application/bitrix_sync.py`:

    class BitrixSyncService:
        def run_sync(self, client: BitrixClient, *, max_records: int | None = 2000, ...) -> BitrixSyncResult

In `core/premium_metadata.py`:

    def should_apply_bitrix_premium(policy) -> bool

In `core/platform/runtime.py`:

    def bitrix_sync(self, session, actor=None, *, interval_hours: int | None = None) -> BitrixSyncService

In `core/platform/bitrix_scheduler.py`:

    def start_bitrix_scheduler(app_runtime, db_engine) -> None
    def run_bitrix_sync_once(app_runtime, db_engine) -> BitrixSyncResult | None
