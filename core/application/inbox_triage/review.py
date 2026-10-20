"""Review page reads and reviewer verdicts for inbox triage."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from core.application.authorization import Capability, require_capability
from core.application.context import RequestContext
from core.application.errors import ApplicationValidationError, ResourceNotFoundError
from core.database import Policy
from core.inbox_triage_models import InboxTriageMessage

VIEWS = ("requests", "unreviewed", "all", "failed")
PAGE_SIZE = 50
VERDICTS = {"yes": True, "no": False, "clear": None}


@dataclass(frozen=True)
class TriageMetrics:
    days: int
    checked: int
    coi: int
    review: int
    failed: int
    reviewed: int
    confirmed_coi: int
    # Of the emails the pipeline called COI requests and a person reviewed,
    # the share that really were. None until there is something to divide.
    precision: float | None
    # Of the reviewed emails that really were COI requests, the share the
    # pipeline caught (as COI or review).
    recall: float | None
    details_checked: int
    details_ok_rate: float | None

    @property
    def per_day(self) -> float:
        return (self.coi + self.review) / self.days if self.days else 0.0


class InboxTriageReviewService:
    def __init__(self, session: Session, context: RequestContext, *, mailbox: str) -> None:
        require_capability(context, Capability.INBOX_TRIAGE_MANAGE)
        self.session = session
        self.context = context
        self.mailbox = mailbox
        self.tenant_id = int(context.tenant_id or 1)

    def _base(self):
        return self.session.query(InboxTriageMessage).filter(
            InboxTriageMessage.tenant_id == self.tenant_id,
            InboxTriageMessage.mailbox_email == self.mailbox,
        )

    def list(self, view: str, *, page: int = 1) -> tuple[list[InboxTriageMessage], bool]:
        query = self._base()
        if view == "requests":
            query = query.filter(InboxTriageMessage.decision.in_(("coi", "review")))
        elif view == "unreviewed":
            query = query.filter(
                InboxTriageMessage.status == "done", InboxTriageMessage.review_is_coi.is_(None)
            )
        elif view == "failed":
            query = query.filter(InboxTriageMessage.status != "done")
        rows = (
            query.order_by(InboxTriageMessage.received_at.desc(), InboxTriageMessage.id.desc())
            .offset((max(page, 1) - 1) * PAGE_SIZE)
            .limit(PAGE_SIZE + 1)
            .all()
        )
        return rows[:PAGE_SIZE], len(rows) > PAGE_SIZE

    def get(self, row_id: int) -> InboxTriageMessage:
        row = self._base().filter(InboxTriageMessage.id == row_id).one_or_none()
        if row is None:
            raise ResourceNotFoundError("That email is not in the triage list.")
        return row

    def policies_for(self, rows: list[InboxTriageMessage]) -> dict[int, Policy]:
        ids = {row.matched_policy_id for row in rows if row.matched_policy_id}
        if not ids:
            return {}
        # Policies are not tenant-scoped yet; the ids come from this tenant's rows.
        policies = self.session.query(Policy).filter(Policy.id.in_(ids)).all()
        return {int(policy.id): policy for policy in policies}

    def record_verdict(self, row_id: int, *, field: str, value: str) -> InboxTriageMessage:
        if field not in {"is_coi", "details_ok"} or value not in VERDICTS:
            raise ApplicationValidationError("Unknown review answer.")
        row = self.get(row_id)
        if row.status != "done":
            raise ApplicationValidationError("This email has not been checked yet.")
        verdict = VERDICTS[value]
        if field == "is_coi":
            row.review_is_coi = verdict
            if verdict is not True:
                # Details are only judged on real COI requests.
                row.review_details_ok = None
        else:
            if row.review_is_coi is not True:
                raise ApplicationValidationError(
                    "Mark it as a COI request before judging its details."
                )
            row.review_details_ok = verdict
        reviewed = row.review_is_coi is not None
        row.reviewed_by_user_id = self.context.user_id if reviewed else None
        row.reviewed_at = datetime.utcnow() if reviewed else None
        self.session.flush()
        return row

    def metrics(self, *, days: int = 7) -> TriageMetrics:
        since = datetime.utcnow() - timedelta(days=days)
        rows = (
            self._base()
            .filter(InboxTriageMessage.received_at >= since)
            .with_entities(
                InboxTriageMessage.status,
                InboxTriageMessage.decision,
                InboxTriageMessage.review_is_coi,
                InboxTriageMessage.review_details_ok,
            )
            .all()
        )
        done = [row for row in rows if row.status == "done"]
        reviewed = [row for row in done if row.review_is_coi is not None]
        flagged_reviewed = [row for row in reviewed if row.decision == "coi"]
        actual = [row for row in reviewed if row.review_is_coi]
        details = [row for row in actual if row.review_details_ok is not None]
        return TriageMetrics(
            days=days,
            checked=len(done),
            coi=sum(row.decision == "coi" for row in done),
            review=sum(row.decision == "review" for row in done),
            failed=sum(row.status != "done" for row in rows),
            reviewed=len(reviewed),
            confirmed_coi=len(actual),
            precision=_share(
                sum(bool(row.review_is_coi) for row in flagged_reviewed), len(flagged_reviewed)
            ),
            recall=_share(sum(row.decision in {"coi", "review"} for row in actual), len(actual)),
            details_checked=len(details),
            details_ok_rate=_share(
                sum(bool(row.review_details_ok) for row in details), len(details)
            ),
        )


def _share(part: int, whole: int) -> float | None:
    return part / whole if whole else None
