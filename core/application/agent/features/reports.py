"""Spreadsheet reports through the existing report jobs, after confirmation."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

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
from core.application.dto.reports import EXPIRING_REPORT_WINDOWS
from core.application.policy_query import PolicyQueryService
from core.platform.unit_of_work import register_post_commit_callback

ACTION_TYPE = "report.generate"
REPORT_CAPABILITIES = (Capability.POLICY_READ, Capability.DATABASE_EXPORT)
ReportKind = Literal[
    "expiring_policies", "customer_directory", "full_policy_database", "search_results"
]
TITLES = {
    "expiring_policies": "Expiring policies",
    "customer_directory": "Customer directory",
    "full_policy_database": "Full policy database",
    "search_results": "Policy search results",
}


class ReportPrepareInput(ToolInput):
    kind: ReportKind
    report_format: Literal["xlsx", "csv"] = "xlsx"
    days: int | None = Field(
        default=None, ge=30, le=120, description="For expiring_policies: 30, 60, 90 or 120."
    )
    search_term: str | None = Field(
        default=None, min_length=1, max_length=200, description="For search_results."
    )

    @model_validator(mode="after")
    def _options(self):
        if self.kind == "expiring_policies" and self.days is None:
            self.days = 30
        if self.days is not None and self.days not in EXPIRING_REPORT_WINDOWS:
            raise ValueError("days must be 30, 60, 90 or 120")
        if self.kind == "search_results" and not (self.search_term or "").strip():
            raise ValueError("search_results needs a search_term")
        if self.kind != "expiring_policies":
            self.days = None
        if self.kind != "search_results":
            self.search_term = None
        return self


def _row_count(call: ToolCall, args: ReportPrepareInput) -> int:
    queries = PolicyQueryService(call.session)
    if args.kind == "expiring_policies":
        return queries.count_expiring_policies(int(args.days or 30))
    if args.kind == "customer_directory":
        return queries.count_customers(None, orphan_filter="all")
    if args.kind == "search_results":
        return queries.count_database_policies(args.search_term)
    return queries.count_database_policies(None)


def report_prepare(call: ToolCall, args: ReportPrepareInput) -> ToolResult:
    rows = _row_count(call, args)
    payload = {
        "kind": args.kind,
        "report_format": args.report_format,
        "days": args.days,
        "search_term": args.search_term,
    }
    fields = [
        {"label": "Report", "value": TITLES[args.kind]},
        {"label": "Format", "value": args.report_format.upper()},
        {"label": "Rows now", "value": f"about {rows}"},
    ]
    if args.days:
        fields.append({"label": "Window", "value": f"next {args.days} days"})
    if args.search_term:
        fields.append({"label": "Search", "value": args.search_term})
    return ToolResult(
        data={"ready": True, "report": TITLES[args.kind], "estimated_rows": rows},
        action=PreparedAction(
            action_type=ACTION_TYPE,
            summary={
                "title": "Create this report?",
                "confirm_label": "Create report",
                "fields": fields,
                "note": "The file contains customer data. It appears under Database → "
                "Reports when ready.",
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
    if kind == "expiring_policies":
        created = reports.create_expiring_policies_job(
            days=int(payload["days"]),
            report_format=payload["report_format"],
            idempotency_key=key,
        )
    elif kind == "customer_directory":
        created = reports.create_customer_directory_job(
            report_format=payload["report_format"], idempotency_key=key
        )
    elif kind == "search_results":
        created = reports.create_search_results_job(
            search_term=str(payload["search_term"]),
            report_format=payload["report_format"],
            idempotency_key=key,
        )
    else:
        created = reports.create_full_policy_database_job(
            report_format=payload["report_format"], idempotency_key=key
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
            description="Prepare an XLSX or CSV report (expiring policies, customer "
            "directory, full policy database or search results) for confirmation.",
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
