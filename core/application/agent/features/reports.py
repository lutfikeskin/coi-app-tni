"""Spreadsheet reports through the existing report jobs, after confirmation."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

from pydantic import Field, model_validator

from core import business_time
from core.application.agent.actions import (
    ActionRequest,
    ActionResult,
    ActionSpec,
    fingerprint,
)
from core.application.agent.contracts import (
    Evidence,
    FeatureSpec,
    PreparedAction,
    ToolCall,
    ToolInput,
    ToolResult,
    ToolSpec,
)
from core.application.authorization import Capability
from core.application.database_reports import (
    AdditionalInterestReportFilters,
    DatabaseReportService,
)
from core.application.dto.reports import (
    EXPIRING_REPORT_WINDOWS,
    CertificateIssuancesReportRequest,
)
from core.application.policy_query import PolicyQueryService
from core.platform.unit_of_work import register_post_commit_callback

ACTION_TYPE = "report.generate"
REPORT_CAPABILITIES = (Capability.POLICY_READ, Capability.DATABASE_EXPORT)
ReportKind = Literal[
    "expiring_policies",
    "customer_directory",
    "full_policy_database",
    "search_results",
    "additional_interests",
    "certificate_issuances",
]
TITLES = {
    "expiring_policies": "Expiring policies",
    "customer_directory": "Customer directory",
    "full_policy_database": "Full policy database",
    "search_results": "Policy search results",
    "additional_interests": "Additional interests",
    "certificate_issuances": "Certificates issued",
}
EXPIRING_WINDOWS = tuple(sorted(EXPIRING_REPORT_WINDOWS))
CERTIFICATE_DEFAULT_DAYS = 30
# What the Database page search (and so search_results) matches the whole term against.
SEARCH_FIELDS = (
    "For search_results. Matched as one piece of text, as on the Database page, against the "
    "policy number (also without dashes or spaces), insured and business name, VIN, "
    "additional interest name and type, carrier, underwriter, customer name and email, "
    "contact email, sales manager and responsible agent, and an exact customer phone or "
    "email."
)


class ReportPrepareInput(ToolInput):
    kind: ReportKind
    report_format: Literal["xlsx", "csv"] = "xlsx"
    days: int | None = Field(
        default=None,
        ge=1,
        le=180,
        description="For expiring_policies: policies expiring within this many days (default "
        "30). The report runs for 30, 60, 90 or 120 days: other values are rounded up, "
        "above 120 down to 120, and the card says so.",
    )
    carrier: str | None = Field(
        default=None,
        min_length=2,
        max_length=120,
        description="For expiring_policies: only carriers whose name contains this.",
    )
    search_term: str | None = Field(
        default=None, min_length=1, max_length=200, description=SEARCH_FIELDS
    )
    interest_name: str | None = Field(
        default=None,
        min_length=2,
        max_length=120,
        description="For additional_interests: only interests whose name contains this.",
    )
    interest_type: str | None = Field(
        default=None,
        min_length=2,
        max_length=60,
        description="For additional_interests: only this type, e.g. Additional Insured, "
        "Certificate Holder, Lienholder or Loss Payee.",
    )
    date_from: str | None = Field(
        default=None,
        description="For certificate_issuances: first day, YYYY-MM-DD (default "
        f"{CERTIFICATE_DEFAULT_DAYS} days before date_to).",
    )
    date_to: str | None = Field(
        default=None,
        description="For certificate_issuances: last day, YYYY-MM-DD (default today). At "
        "most 366 days in all.",
    )

    @model_validator(mode="after")
    def _options(self):
        if self.kind == "expiring_policies" and self.days is None:
            self.days = 30
        if self.kind == "search_results" and not (self.search_term or "").strip():
            raise ValueError("search_results needs a search_term")
        if self.kind == "certificate_issuances":
            end = date.fromisoformat(self.date_to) if self.date_to else business_time.today()
            start = (
                date.fromisoformat(self.date_from)
                if self.date_from
                else end - timedelta(days=CERTIFICATE_DEFAULT_DAYS)
            )
            # Raises with the reason when the range is reversed or too long.
            CertificateIssuancesReportRequest(start.isoformat(), end.isoformat())
            self.date_from, self.date_to = start.isoformat(), end.isoformat()
        else:
            self.date_from = self.date_to = None
        if self.kind != "expiring_policies":
            self.days = self.carrier = None
        if self.kind != "search_results":
            self.search_term = None
        if self.kind != "additional_interests":
            self.interest_name = self.interest_type = None
        return self


def _window(days: int) -> int:
    return next((window for window in EXPIRING_WINDOWS if window >= days), EXPIRING_WINDOWS[-1])


def _window_note(days: int, window: int) -> str | None:
    if days == window:
        return None
    note = (
        f"Asked for {days} days; the report runs for 30, 60, 90 or 120 days, so it covers "
        f"the next {window}."
    )
    if days > window:
        note += f" Policies expiring after {window} days are not in it."
    return note


def _row_count(call: ToolCall, payload: dict) -> int:
    queries = PolicyQueryService(call.session)
    reports = DatabaseReportService(call.session)
    kind = payload["kind"]
    if kind == "expiring_policies":
        return reports.count_expiring_policies(int(payload["days"]), payload["carrier"])
    if kind == "customer_directory":
        return queries.count_customers(None, orphan_filter="all")
    if kind == "search_results":
        return queries.count_database_policies(payload["search_term"])
    if kind == "additional_interests":
        return reports.count_additional_interests(
            AdditionalInterestReportFilters(
                name=payload["interest_name"], interest_type=payload["interest_type"]
            )
        )
    if kind == "certificate_issuances":
        return reports.count_certificate_issuances(
            CertificateIssuancesReportRequest(payload["date_from"], payload["date_to"])
        )
    return queries.count_database_policies(None)


def report_prepare(call: ToolCall, args: ReportPrepareInput) -> ToolResult:
    window = _window(args.days) if args.days else None
    window_note = _window_note(args.days, window) if args.days else None
    payload = {
        "kind": args.kind,
        "report_format": args.report_format,
        "days": window,
        "carrier": args.carrier,
        "search_term": args.search_term,
        "interest_name": args.interest_name,
        "interest_type": args.interest_type,
        "date_from": args.date_from,
        "date_to": args.date_to,
    }
    rows = _row_count(call, payload)
    fields = [
        {"label": "Report", "value": TITLES[args.kind]},
        {"label": "Format", "value": args.report_format.upper()},
        {"label": "Rows now", "value": f"about {rows}"},
    ]
    if window:
        fields.append({"label": "Window", "value": f"next {window} days"})
    for label, key in (
        ("Carrier contains", "carrier"),
        ("Search", "search_term"),
        ("Name contains", "interest_name"),
        ("Interest type", "interest_type"),
    ):
        if payload[key]:
            fields.append({"label": label, "value": payload[key]})
    if args.date_from:
        fields.append({"label": "Issued", "value": f"{args.date_from} to {args.date_to}"})
    note = "The file contains customer data. It appears under Database → Reports when ready."
    return ToolResult(
        data={
            "ready": True,
            "report": TITLES[args.kind],
            "estimated_rows": rows,
            "window_days": window,
            "window_note": window_note,
        },
        action=PreparedAction(
            action_type=ACTION_TYPE,
            summary={
                "title": "Create this report?",
                "confirm_label": "Create report",
                "fields": fields,
                "note": f"{window_note} {note}" if window_note else note,
            },
            payload=payload,
            fingerprint=fingerprint(payload),
            scope_keys=("kind",),
        ),
        limitations=["No file exists until the person presses Create report."],
    )


def generate_report(call: ToolCall, request: ActionRequest) -> ActionResult:
    payload = request.payload
    if fingerprint(payload) != request.fingerprint:
        raise ValueError("Stored report proposal does not match its fingerprint.")
    reports = call.runtime.report_jobs(call.session, actor=call.context.actor)
    key = f"agent-action-{request.action_id}"
    kind = payload["kind"]
    report_format = payload["report_format"]
    if kind == "expiring_policies":
        created = reports.create_expiring_policies_job(
            days=int(payload["days"]),
            report_format=report_format,
            idempotency_key=key,
            carrier=payload.get("carrier") or "",
        )
    elif kind == "customer_directory":
        created = reports.create_customer_directory_job(
            report_format=report_format, idempotency_key=key
        )
    elif kind == "search_results":
        created = reports.create_search_results_job(
            search_term=str(payload["search_term"]),
            report_format=report_format,
            idempotency_key=key,
        )
    elif kind == "additional_interests":
        created = reports.create_additional_interests_job(
            name=payload.get("interest_name") or "",
            interest_type=payload.get("interest_type") or "",
            report_format=report_format,
            idempotency_key=key,
        )
    elif kind == "certificate_issuances":
        created = reports.create_certificate_issuances_job(
            date_from=str(payload["date_from"]),
            date_to=str(payload["date_to"]),
            report_format=report_format,
            idempotency_key=key,
        )
    else:
        created = reports.create_full_policy_database_job(
            report_format=report_format, idempotency_key=key
        )
    job_uuid = str(created.snapshot.job_id)
    runtime = call.runtime
    register_post_commit_callback(call.session, lambda: runtime.dispatch_job(job_uuid))
    return ActionResult(
        message=(f"The **{TITLES[kind]}** report was queued. It appears under Reports when ready."),
        evidence=[Evidence("report_job", job_uuid)],
        outcome={"job_uuid": job_uuid},
    )


INSTRUCTIONS = """\
Reports: answer in chat when the list is short; use report_prepare when the person
wants a spreadsheet."""

FEATURE = FeatureSpec(
    name="reports",
    instructions=INSTRUCTIONS,
    tools=(
        ToolSpec(
            name="report_prepare",
            label="Prepared a report",
            description="Prepare an XLSX or CSV report for confirmation: expiring policies "
            "(optionally one carrier), customer directory, full policy database, policy "
            "search results, additional interests, or certificates issued between two dates.",
            input_model=ReportPrepareInput,
            handler=report_prepare,
            capabilities=REPORT_CAPABILITIES,
            effect="prepare",
        ),
    ),
)

ACTIONS = (
    ActionSpec(
        action_type=ACTION_TYPE,
        label="Create report",
        capabilities=REPORT_CAPABILITIES,
        execute=generate_report,
    ),
)
