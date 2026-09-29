"""Scheduled Bitrix premium synchronization orchestration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from core.application.notifications import link_app_users_to_bitrix
from core.audit import AuditActor
from core.database import IntegrationSyncRun, Policy
from core.premium_metadata import utcnow
from core.telemetry import TelemetryService, private_hash
from integrations.bitrix.client import BitrixClient
from integrations.bitrix.premium_import import (
    BitrixPremiumImportService,
    listing_truncated,
    records_from_client,
    resolve_deal_people,
)

BITRIX_PREMIUM_INTEGRATION = "bitrix_premium"
RUNNING = "running"
SUCCESS = "success"
PARTIAL_FAILURE = "partial_failure"
FAILURE = "failure"
SKIPPED = "skipped"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BitrixSyncResult:
    run_id: int | None
    status: str
    fetched: int
    auto_matched: int
    updated: int
    unchanged: int
    skipped_protected: int
    protected_mismatch: int
    metadata_updated: int
    needs_review: int
    no_match: int
    failed: int
    messages: list[str]


@dataclass(frozen=True)
class SyncRunSummary:
    """Framework-neutral last-run snapshot for UI and future web callers."""

    status: str
    started_at: datetime | None
    finished_at: datetime | None
    fetched: int
    updated: int
    skipped_protected: int
    protected_mismatch: int
    failed: int

    @classmethod
    def never_run(cls) -> SyncRunSummary:
        return cls(
            status="Never run",
            started_at=None,
            finished_at=None,
            fetched=0,
            updated=0,
            skipped_protected=0,
            protected_mismatch=0,
            failed=0,
        )

    def as_display(self) -> dict[str, str]:
        """Pre-formatted strings for the sync status display."""
        return {
            "status": self.status,
            "started_at": str(self.started_at or "—"),
            "finished_at": str(self.finished_at or "—"),
            "fetched": f"{self.fetched:,}",
            "updated": f"{self.updated:,}",
            "skipped_protected": f"{self.skipped_protected:,}",
            "protected_mismatch": f"{self.protected_mismatch:,}",
            "failed": f"{self.failed:,}",
        }


def _summary_from_run(run: IntegrationSyncRun | None) -> SyncRunSummary:
    if run is None:
        return SyncRunSummary.never_run()
    metadata = run.metadata_json if isinstance(run.metadata_json, dict) else {}
    return SyncRunSummary(
        status=run.status,
        started_at=run.started_at,
        finished_at=run.finished_at,
        fetched=run.fetched,
        updated=run.updated,
        skipped_protected=run.skipped_protected,
        protected_mismatch=int(metadata.get("protected_mismatch") or 0),
        failed=run.failed,
    )


class BitrixSyncService:
    """Runs Bitrix premium fetch/match/apply cycles with durable run records."""

    def __init__(
        self,
        session: Session,
        *,
        actor: AuditActor | None = None,
        interval_hours: int = 6,
    ) -> None:
        self.session = session
        self.actor = actor
        self.interval_hours = max(1, interval_hours)
        self.telemetry = TelemetryService(session)
        self.import_service = BitrixPremiumImportService(session, actor=actor)

    def latest_run(self) -> IntegrationSyncRun | None:
        return (
            self.session.query(IntegrationSyncRun)
            .filter(IntegrationSyncRun.integration == BITRIX_PREMIUM_INTEGRATION)
            .order_by(IntegrationSyncRun.started_at.desc())
            .first()
        )

    def latest_run_summary(self) -> SyncRunSummary:
        return _summary_from_run(self.latest_run())

    def has_active_run(self) -> bool:
        cutoff = utcnow() - timedelta(hours=self.interval_hours * 2)
        active = (
            self.session.query(IntegrationSyncRun)
            .filter(
                IntegrationSyncRun.integration == BITRIX_PREMIUM_INTEGRATION,
                IntegrationSyncRun.status == RUNNING,
                IntegrationSyncRun.started_at >= cutoff,
            )
            .first()
        )
        return active is not None

    def reconcile_stale_runs(self) -> int:
        """Mark long-running sync rows as failed so crashed workers do not block future runs."""
        cutoff = utcnow() - timedelta(hours=self.interval_hours * 2)
        stale_runs = (
            self.session.query(IntegrationSyncRun)
            .filter(
                IntegrationSyncRun.integration == BITRIX_PREMIUM_INTEGRATION,
                IntegrationSyncRun.status == RUNNING,
                IntegrationSyncRun.started_at < cutoff,
            )
            .all()
        )
        if not stale_runs:
            return 0
        now = utcnow()
        for run in stale_runs:
            run.status = FAILURE
            run.finished_at = now
            run.error_summary = "Stale run reconciled"
        self.session.commit()
        return len(stale_runs)

    def run_sync(
        self,
        client: BitrixClient,
        *,
        max_records: int | None = None,
        stage_ids: list[str] | None = None,
        require_premium: bool = False,
        skip_if_running: bool = True,
    ) -> BitrixSyncResult:
        """Fetch Bitrix deals, match by policy number, and apply auto-matched premiums."""
        self.reconcile_stale_runs()
        if skip_if_running and self.has_active_run():
            return BitrixSyncResult(
                run_id=None,
                status=SKIPPED,
                fetched=0,
                auto_matched=0,
                updated=0,
                unchanged=0,
                skipped_protected=0,
                protected_mismatch=0,
                metadata_updated=0,
                needs_review=0,
                no_match=0,
                failed=0,
                messages=["Another Bitrix sync is already running."],
            )

        run = IntegrationSyncRun(
            integration=BITRIX_PREMIUM_INTEGRATION,
            started_at=utcnow(),
            status=RUNNING,
            metadata_json=self._run_metadata(client, stage_ids=stage_ids),
        )
        self.session.add(run)
        self.session.commit()
        run_id = run.id

        messages: list[str] = []
        try:
            if stage_ids is None:
                stage_ids = client.sold_stage_ids() or None
            records = records_from_client(
                client,
                max_records=max_records,
                stage_ids=stage_ids,
                require_premium=require_premium,
            )
            matches = self.import_service.preview(records, complete=not listing_truncated(client))
            # Provider calls stay outside the database transaction.
            self.import_service.end_read_transaction()
            matches, people = resolve_deal_people(client, matches)
            apply_result = self.import_service.apply_auto_matches(matches, sync_run_id=run_id)

            run.fetched = len(records)
            run.auto_matched = sum(1 for match in matches if match.status == "auto_match")
            run.updated = apply_result.updated_count
            run.unchanged = apply_result.unchanged_count
            run.skipped_protected = apply_result.skipped_protected_count
            run.needs_review = sum(1 for match in matches if match.status == "needs_review")
            run.no_match = sum(1 for match in matches if match.status == "no_match")
            run.failed = apply_result.failed_count
            run.finished_at = utcnow()
            run.status = SUCCESS if apply_result.failed_count == 0 else PARTIAL_FAILURE
            run.metadata_json = {
                **(run.metadata_json or {}),
                "protected_mismatch": apply_result.protected_mismatch_count,
                "people_resolved": people.resolved,
                "contact_lookup_failed": people.contact_lookup_failed,
                "user_lookup_failed": people.user_lookup_failed,
            }
            messages.extend(apply_result.messages)
            self.session.commit()
            if not people.user_lookup_failed:
                run.metadata_json = {
                    **(run.metadata_json or {}),
                    "staff_linked": self._link_staff(client),
                }
                self.session.commit()

            self.telemetry.record_event(
                "bitrix_premium_sync_completed",
                category="integration",
                status=run.status,
                count_value=run.updated,
                metadata={
                    "run_id": run.id,
                    "fetched": run.fetched,
                    "updated": run.updated,
                    "skipped_protected": run.skipped_protected,
                    "protected_mismatch": apply_result.protected_mismatch_count,
                    "metadata_updated": apply_result.metadata_updated_count,
                    "failed": run.failed,
                },
            )
            return BitrixSyncResult(
                run_id=run.id,
                status=run.status,
                fetched=run.fetched,
                auto_matched=run.auto_matched,
                updated=run.updated,
                unchanged=run.unchanged,
                skipped_protected=run.skipped_protected,
                protected_mismatch=apply_result.protected_mismatch_count,
                metadata_updated=apply_result.metadata_updated_count,
                needs_review=run.needs_review,
                no_match=run.no_match,
                failed=run.failed,
                messages=messages,
            )
        except Exception as exc:
            self.session.rollback()
            run = self.session.get(IntegrationSyncRun, run_id)
            if run:
                run.finished_at = utcnow()
                run.status = FAILURE
                run.failed = max(run.failed, 1)
                run.error_summary = f"{type(exc).__name__}: {exc}"
                self.session.commit()
            self.telemetry.record_event(
                "bitrix_premium_sync_completed",
                category="integration",
                status=FAILURE,
                metadata={"run_id": run.id if run else None, "error_class": type(exc).__name__},
            )
            return BitrixSyncResult(
                run_id=run.id if run else None,
                status=FAILURE,
                fetched=0,
                auto_matched=0,
                updated=0,
                unchanged=0,
                skipped_protected=0,
                protected_mismatch=0,
                metadata_updated=0,
                needs_review=0,
                no_match=0,
                failed=1,
                messages=[str(exc)],
            )

    def _link_staff(self, client: BitrixClient) -> int:
        """Match the policies' Bitrix sales managers to app users by email (best effort)."""
        try:
            manager_ids = [
                str(value)
                for (value,) in self.session.query(Policy.bitrix_sales_manager_id)
                .filter(Policy.bitrix_sales_manager_id.isnot(None))
                .distinct()
            ]
            self.import_service.end_read_transaction()
            # Profiles fetched for the names above are cached on the client.
            emails = client.user_emails(manager_ids)
            linked = link_app_users_to_bitrix(self.session, emails)
            self.session.commit()
            return linked
        except Exception as exc:
            self.session.rollback()
            logger.warning("Bitrix staff linking failed: %s", type(exc).__name__)
            return 0

    def _run_metadata(self, client: BitrixClient, *, stage_ids: list[str] | None) -> dict[str, Any]:
        host = urlparse(client.webhook_url).netloc
        return {
            "webhook_host": private_hash(host) if host else "",
            "stage_filter_count": len(stage_ids or []),
            "interval_hours": self.interval_hours,
        }
