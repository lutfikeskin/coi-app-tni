"""Scheduled Bitrix premium synchronization orchestration."""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from core import business_time
from core.application.notifications import (
    DEFAULT_TENANT_ID,
    NotificationService,
    link_app_users_to_bitrix,
)
from core.application.policy_cancellations import PolicyCancellationService
from core.audit import AuditActor
from core.database import BitrixDealIndex, IntegrationSyncRun, Policy
from core.duplicate_detection import normalize_policy_number
from core.premium_metadata import utcnow
from core.telemetry import TelemetryService
from integrations.bitrix.cancellation_import import BitrixCancellationImportService
from integrations.bitrix.client import NEW_POLICY_NUMBER_FIELD, BitrixClient
from integrations.bitrix.policy_numbers import CLEAN, UNREADABLE, read_policy_number
from integrations.bitrix.premium_import import (
    BitrixPremiumImportService,
    listing_truncated,
    records_from_items,
    resolve_deal_people,
)
from policyextract._redaction import private_hash

BITRIX_PREMIUM_INTEGRATION = "bitrix_premium"
RUNNING = "running"
SUCCESS = "success"
PARTIAL_FAILURE = "partial_failure"
FAILURE = "failure"
SKIPPED = "skipped"
FULL = "full"
CHANGED = "changed"
# Changed-only windows overlap by this much, for clock skew and slow writes.
WATERMARK_OVERLAP = timedelta(minutes=10)
KIND_LABELS = {FULL: "Full", CHANGED: "Changes only"}
# A run still marked running after this is treated as crashed (a worker task is
# killed after about 11 minutes), so a restart mid-run cannot block later syncs.
STALE_RUN_AFTER = timedelta(minutes=30)
# Deals a run could not apply are read again by the next changed-only run. A
# run with more than this many does not move the window forward instead.
RETRY_LIMIT = 200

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
    kind: str = FULL
    canceled_alerts: int = 0


@dataclass(frozen=True)
class DealNumberIssue:
    """A sold Bitrix deal whose policy number field is not a clean number."""

    deal_id: str
    raw: str
    issue: str
    read_as: str | None
    policy_id: int | None
    policy_number: str | None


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
    kind: str = ""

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
            "started_at": business_time.format_datetime(self.started_at, empty="—"),
            "finished_at": business_time.format_datetime(self.finished_at, empty="—"),
            "fetched": f"{self.fetched:,}",
            "updated": f"{self.updated:,}",
            "skipped_protected": f"{self.skipped_protected:,}",
            "protected_mismatch": f"{self.protected_mismatch:,}",
            "failed": f"{self.failed:,}",
            "kind": KIND_LABELS.get(self.kind, ""),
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
        kind=str(metadata.get("kind") or ""),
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

    def number_issues(self) -> list[DealNumberIssue]:
        """Deals whose policy number field had a note or could not be read.

        Unreadable ones never match a policy; noted ones match but should be
        cleaned in Bitrix. Kept current by the syncs through the deal index.
        """
        rows = (
            self.session.query(BitrixDealIndex, Policy.id, Policy.policy_number)
            .outerjoin(Policy, Policy.bitrix_deal_id == BitrixDealIndex.deal_id)
            .filter(BitrixDealIndex.number_issue.isnot(None))
            .all()
        )
        issues = {}
        for row, policy_id, policy_number in rows:
            issues.setdefault(
                row.deal_id,
                DealNumberIssue(
                    deal_id=row.deal_id,
                    raw=row.raw_policy_number or "",
                    issue=row.number_issue,
                    read_as=read_policy_number(row.raw_policy_number).number,
                    policy_id=int(policy_id) if policy_id is not None else None,
                    policy_number=policy_number,
                ),
            )
        return sorted(
            issues.values(),
            key=lambda item: (
                item.issue != UNREADABLE,
                -int(item.deal_id) if item.deal_id.isdigit() else 0,
            ),
        )

    def has_active_run(self) -> bool:
        cutoff = utcnow() - STALE_RUN_AFTER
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
        cutoff = utcnow() - STALE_RUN_AFTER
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
        """Full sync: read every eligible deal, match by policy number, apply auto-matches.

        An unfiltered, complete listing also rebuilds the deal index that
        changed-only syncs count uniqueness from.
        """
        skipped = self._skip_if_running(skip_if_running, FULL)
        if skipped is not None:
            return skipped
        builds_index = max_records is None and stage_ids is None and not require_premium
        run_id = self._start_run(client, kind=FULL, stage_ids=stage_ids)
        try:
            if stage_ids is None:
                stage_ids = client.sold_stage_ids() or None
            items = client.fetch_premium_deals(
                max_records=max_records,
                stage_ids=stage_ids,
                require_premium=require_premium,
            )
            complete = not listing_truncated(client)
            index_current = builds_index and complete
            if index_current:
                self._write_index(items, replace_all=True)
            records = records_from_items(client, items)
            matches = self.import_service.preview(records, complete=complete)
            return self._apply_and_finish(
                client, run_id, records, matches, {"index_current": index_current}
            )
        except Exception as exc:
            return self._fail(run_id, exc, FULL)

    def run_changed_sync(
        self,
        client: BitrixClient,
        *,
        skip_if_running: bool = True,
        requested_at: datetime | None = None,
    ) -> BitrixSyncResult:
        """Changed-only sync: deals modified in Bitrix since the last sync, plus
        policies saved here since then that have no Bitrix deal yet.

        Uniqueness comes from the deal index, so a deal is linked only when it
        is the only eligible deal with its number, as in the full sync. Deals
        newly in a canceled stage notify people; nothing is canceled. Runs a
        full sync when no earlier sync left the index current.

        ``requested_at`` (after a save) skips the run when a sync that started
        later already covers that save.
        """
        if requested_at is not None and self.covered_since(requested_at):
            return self._empty_result(SKIPPED, "A later Bitrix sync covers this request.", CHANGED)
        previous = self._watermark_run()
        if previous is None:
            return self.run_sync(client, skip_if_running=skip_if_running)
        since = previous.started_at - WATERMARK_OVERLAP
        retry_ids = {str(deal_id) for deal_id in previous.metadata_json.get("retry_deal_ids") or ()}
        skipped = self._skip_if_running(skip_if_running, CHANGED)
        if skipped is not None:
            return skipped
        run_id = self._start_run(client, kind=CHANGED, stage_ids=None, since=since)
        try:
            unlinked = self._unlinked_numbers_since(since)
            self.import_service.end_read_transaction()
            sold = set(client.sold_stage_ids())
            changed = client.fetch_changed_deals(_bitrix_time(since))
            index_current = not listing_truncated(client)
            canceled_stages = set(client.canceled_stage_ids())
            self._write_index(changed, eligible_stages=sold)

            eligible = {str(item.get("id")): item for item in changed if _eligible(item, sold)}
            # Deals for new policies, and deals the last run could not apply.
            more = sorted((self._index_deal_ids(unlinked) | retry_ids) - set(eligible))
            self.import_service.end_read_transaction()
            if more:
                for item in client.fetch_deals_by_ids(more):
                    if _eligible(item, sold):
                        eligible.setdefault(str(item.get("id")), item)
                index_current = index_current and not listing_truncated(client)
            records = records_from_items(client, eligible.values())
            canceled = [item for item in changed if item.get("stageId") in canceled_stages]
            alerts = self._alert_canceled_deals(canceled)
            # A partial read may have missed a sibling deal, so nothing is
            # applied; the next run starts from the same point.
            matches = (
                self.import_service.preview(records, duplicate_counts=self._index_counts(records))
                if index_current
                else []
            )
            return self._apply_and_finish(
                client,
                run_id,
                records,
                matches,
                {"index_current": index_current, "canceled_alerts": alerts},
            )
        except Exception as exc:
            return self._fail(run_id, exc, CHANGED)

    def changed_since(self) -> datetime | None:
        """Where the next changed-only window starts: the start of the last sync
        that left the deal index current, less an overlap. None when there is none."""
        run = self._watermark_run()
        return run.started_at - WATERMARK_OVERLAP if run is not None else None

    def _watermark_run(self) -> IntegrationSyncRun | None:
        runs = (
            self.session.query(IntegrationSyncRun)
            .filter(
                IntegrationSyncRun.integration == BITRIX_PREMIUM_INTEGRATION,
                IntegrationSyncRun.status.in_((SUCCESS, PARTIAL_FAILURE)),
            )
            .order_by(IntegrationSyncRun.started_at.desc())
            .limit(50)
        )
        return next((run for run in runs if _advances_watermark(run)), None)

    def covered_since(self, moment: datetime) -> bool:
        """Whether a sync that started at or after ``moment`` is running or left the index current."""
        runs = self.session.query(IntegrationSyncRun).filter(
            IntegrationSyncRun.integration == BITRIX_PREMIUM_INTEGRATION,
            IntegrationSyncRun.started_at >= moment,
            IntegrationSyncRun.status.in_((RUNNING, SUCCESS, PARTIAL_FAILURE)),
        )
        return any(run.status == RUNNING or _advances_watermark(run) for run in runs)

    # -- run bookkeeping -----------------------------------------------------

    def _empty_result(self, status: str, message: str, kind: str) -> BitrixSyncResult:
        return BitrixSyncResult(
            run_id=None,
            status=status,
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
            messages=[message],
            kind=kind,
        )

    def _skip_if_running(self, skip_if_running: bool, kind: str) -> BitrixSyncResult | None:
        self.reconcile_stale_runs()
        if skip_if_running and self.has_active_run():
            return self._empty_result(SKIPPED, "Another Bitrix sync is already running.", kind)
        return None

    def _start_run(
        self,
        client: BitrixClient,
        *,
        kind: str,
        stage_ids: list[str] | None,
        since: datetime | None = None,
    ) -> int:
        metadata = {**self._run_metadata(client, stage_ids=stage_ids), "kind": kind}
        if since is not None:
            metadata["since"] = since.isoformat(timespec="seconds")
        run = IntegrationSyncRun(
            integration=BITRIX_PREMIUM_INTEGRATION,
            started_at=utcnow(),
            status=RUNNING,
            metadata_json=metadata,
        )
        self.session.add(run)
        self.session.commit()
        return int(run.id)

    def _apply_and_finish(
        self,
        client: BitrixClient,
        run_id: int,
        records: list,
        matches: list,
        metadata: dict[str, Any],
    ) -> BitrixSyncResult:
        # Provider calls stay outside the database transaction.
        self.import_service.end_read_transaction()
        matches, people = resolve_deal_people(client, matches)
        apply_result = self.import_service.apply_auto_matches(matches, sync_run_id=run_id)

        run = self.session.get(IntegrationSyncRun, run_id)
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
        retry = list(apply_result.retry_deal_ids)
        run.metadata_json = {
            **(run.metadata_json or {}),
            **metadata,
            "retry_deal_ids": retry[:RETRY_LIMIT],
            "retry_overflow": len(retry) > RETRY_LIMIT,
            "protected_mismatch": apply_result.protected_mismatch_count,
            "people_resolved": people.resolved,
            "contact_lookup_failed": people.contact_lookup_failed,
            "user_lookup_failed": people.user_lookup_failed,
        }
        self.session.commit()
        # A quiet changed-only run has no deals, so no staff to look up.
        if records and not people.user_lookup_failed:
            run.metadata_json = {
                **(run.metadata_json or {}),
                "staff_linked": self._link_staff(client),
            }
            self.session.commit()

        kind = str((run.metadata_json or {}).get("kind") or FULL)
        self.telemetry.record_event(
            "bitrix_premium_sync_completed",
            category="integration",
            status=run.status,
            count_value=run.updated,
            metadata={
                "run_id": run.id,
                "kind": kind,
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
            messages=list(apply_result.messages),
            kind=kind,
            canceled_alerts=int(metadata.get("canceled_alerts") or 0),
        )

    def _fail(self, run_id: int, exc: Exception, kind: str) -> BitrixSyncResult:
        self.session.rollback()
        run = self.session.get(IntegrationSyncRun, run_id)
        if run:
            run.finished_at = utcnow()
            run.status = FAILURE
            run.failed = max(run.failed or 0, 1)
            run.error_summary = f"{type(exc).__name__}: {exc}"
            self.session.commit()
        self.telemetry.record_event(
            "bitrix_premium_sync_completed",
            category="integration",
            status=FAILURE,
            metadata={
                "run_id": run.id if run else None,
                "kind": kind,
                "error_class": type(exc).__name__,
            },
        )
        result = self._empty_result(FAILURE, str(exc), kind)
        return replace(result, run_id=run.id if run else None, failed=1)

    # -- deal index ----------------------------------------------------------

    def _write_index(
        self,
        items: list[dict[str, Any]],
        *,
        eligible_stages: set[str] | None = None,
        replace_all: bool = False,
    ) -> None:
        """Keep the index in step with deals just read from Bitrix.

        ``replace_all`` (a complete full listing) also drops deals that were not
        listed. Otherwise listed deals outside ``eligible_stages`` are dropped.
        """
        now = utcnow()
        listed: dict[str, _IndexEntry | None] = {}
        for item in items:
            deal_id = str(item.get("id") or "").strip()
            if not deal_id or len(deal_id) > 32:
                continue
            raw = " ".join(str(item.get(NEW_POLICY_NUMBER_FIELD) or "").split())
            eligible = eligible_stages is None or _eligible(item, eligible_stages)
            if not raw or not eligible:
                listed[deal_id] = None
                continue
            reading = read_policy_number(raw)
            number = normalize_policy_number(reading.number)
            if number and len(number) <= 120:
                issue = None if reading.status == CLEAN else reading.status
            elif reading.status == UNREADABLE or number:
                # Kept without a number, so it is listed for fixing in Bitrix.
                number, issue = None, UNREADABLE
            else:
                listed[deal_id] = None
                continue
            listed[deal_id] = _IndexEntry(
                number=number,
                issue=issue,
                raw=raw[:255],
                stage_id=str(item.get("stageId") or "")[:64] or None,
                updated=str(item.get("updatedTime") or "")[:40] or None,
            )
        query = self.session.query(BitrixDealIndex)
        if not replace_all:
            if not listed:
                return
            query = query.filter(BitrixDealIndex.deal_id.in_(list(listed)))
        existing = {row.deal_id: row for row in query}
        for deal_id, row in existing.items():
            if listed.get(deal_id) is None:
                self.session.delete(row)
        self.session.flush()
        for deal_id, entry in listed.items():
            if entry is None:
                continue
            row = existing.get(deal_id)
            if row is None:
                row = BitrixDealIndex(deal_id=deal_id)
                self.session.add(row)
            row.policy_number_normalized = entry.number
            row.number_issue = entry.issue
            row.raw_policy_number = entry.raw
            row.stage_id = entry.stage_id
            row.bitrix_updated_at = entry.updated
            row.seen_at = now
        self.session.commit()

    def _index_deal_ids(self, numbers: set[str]) -> set[str]:
        if not numbers:
            return set()
        rows = self.session.query(BitrixDealIndex.deal_id).filter(
            BitrixDealIndex.policy_number_normalized.in_(sorted(numbers))
        )
        return {str(deal_id) for (deal_id,) in rows}

    def _index_counts(self, records: list) -> dict[str, int]:
        """Eligible deals per policy number, counting a record the index does not hold yet."""
        numbers = {normalize_policy_number(record.policy_number) for record in records}
        numbers.discard("")
        numbers.discard(None)
        if not numbers:
            return {}
        indexed = {
            (str(deal_id), str(number))
            for deal_id, number in self.session.query(
                BitrixDealIndex.deal_id, BitrixDealIndex.policy_number_normalized
            ).filter(BitrixDealIndex.policy_number_normalized.in_(sorted(numbers)))
        }
        counts = Counter(number for _, number in indexed)
        for record in records:
            number = normalize_policy_number(record.policy_number)
            if number and (record.deal_id, number) not in indexed:
                counts[number] += 1
        return dict(counts)

    def _unlinked_numbers_since(self, since: datetime) -> set[str]:
        """Policy numbers saved here since ``since`` that have no Bitrix deal yet."""
        rows = self.session.query(Policy.policy_number).filter(
            Policy.bitrix_deal_id.is_(None),
            Policy.policy_number.isnot(None),
            Policy.updated_at >= since,
        )
        return {number for (value,) in rows if (number := normalize_policy_number(value))}

    def _alert_canceled_deals(self, deals: list[dict[str, Any]]) -> int:
        """Notify about canceled deals whose policy is not canceled here. Returns policies."""
        if not deals:
            return 0
        rows = BitrixCancellationImportService(
            self.session, PolicyCancellationService(self.session)
        ).not_yet_canceled(deals, tenant_id=DEFAULT_TENANT_ID)
        notifications = NotificationService(self.session)
        alerted = 0
        for row in rows:
            policy = self.session.get(Policy, row.policy_id)
            if policy is not None and notifications.on_bitrix_canceled_deal(
                policy, deal_id=row.deal_id
            ):
                alerted += 1
        self.session.commit()
        return alerted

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


def _advances_watermark(run: IntegrationSyncRun) -> bool:
    """A finished run that saw every change in its window and can carry its failures forward."""
    metadata = run.metadata_json if isinstance(run.metadata_json, dict) else {}
    return (
        run.status in (SUCCESS, PARTIAL_FAILURE)
        and metadata.get("index_current") is True
        and not metadata.get("retry_overflow")
    )


@dataclass(frozen=True)
class _IndexEntry:
    number: str | None
    issue: str | None
    raw: str
    stage_id: str | None
    updated: str | None


def _eligible(item: dict[str, Any], stages: set[str]) -> bool:
    """A deal the premium sync reads: a policy number, in a sold stage (any stage if none)."""
    if not str(item.get(NEW_POLICY_NUMBER_FIELD) or "").strip():
        return False
    return not stages or item.get("stageId") in stages


def _bitrix_time(moment: datetime) -> str:
    """A naive UTC time as the ISO 8601 string Bitrix filters accept."""
    return moment.strftime("%Y-%m-%dT%H:%M:%S+00:00")
