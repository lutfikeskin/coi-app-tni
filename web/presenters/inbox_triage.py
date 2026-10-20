"""View models for the inbox triage (shadow mode) review page."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from core import business_time
from core.application.inbox_triage import MailboxStatus, PollResult, TriageMetrics
from core.database import Policy
from core.inbox_triage_models import InboxTriageMessage

DECISION_LABELS = {"coi": "COI request", "review": "Maybe", "not_coi": "Not a COI request"}
URGENCY_LABELS = {0: "", 1: "Soon", 2: "Urgent"}
INTEREST_LABELS = {
    "certificate_holder": "Certificate holder",
    "additional_insured": "Additional insured",
    "lienholder": "Lienholder",
    "unknown": "",
}
MATCH_LABELS = {
    "policy_number": "Matched by policy number",
    "name": "Matched by name",
    "ambiguous": "Several possible policies",
    "not_found": "No policy found",
    "no_details": "No policy details in the email",
}
FLAG_LABELS = {
    "policy_not_active": "Policy not active",
    "expires_soon": "Expires within 30 days",
    "new_additional_insured": "New additional insured: endorsement first",
    "new_holder": "New holder",
}
MAILBOX_ERRORS = {
    "wrong_account": "Sign in as the shared mailbox itself, not your own account.",
    "scope_missing": "Google did not grant read access to the mailbox. Connect again and allow it.",
    "no_refresh_token": "Google did not grant lasting access. Connect again.",
    "callback_failed": "Connecting the mailbox failed. Try again.",
    "cancelled": "Connecting the mailbox was cancelled.",
    "unconfigured": "Google sign-in is not configured for the mailbox.",
    "encryption_not_configured": "GMAIL_TOKEN_ENCRYPTION_KEY is missing or invalid.",
}


@dataclass(frozen=True)
class TriageRowView:
    id: int
    received: str
    sender: str
    subject: str
    gmail_url: str
    status: str
    error_code: str
    decision: str
    decision_label: str
    probability: str
    classifier: str
    urgency: str
    endorsement: bool
    details: dict
    interest_label: str
    match_label: str
    match_status: str
    policy_id: int | None
    policy_number: str
    candidate_count: int
    precheck: dict
    request_facts: list[tuple[str, str]]
    policy_facts: list[tuple[str, str]]
    flags: list[str]
    review_is_coi: bool | None
    review_details_ok: bool | None
    can_review: bool


def gmail_thread_url(mailbox: str, thread_id: str) -> str:
    return (
        f"https://mail.google.com/mail/?authuser={quote(mailbox, safe='@')}"
        f"#all/{quote(thread_id, safe='')}"
    )


def present_rows(
    rows: list[InboxTriageMessage], policies: dict[int, Policy], *, mailbox: str
) -> list[TriageRowView]:
    return [
        present_row(row, policies.get(row.matched_policy_id or 0), mailbox=mailbox) for row in rows
    ]


def present_row(row: InboxTriageMessage, policy: Policy | None, *, mailbox: str) -> TriageRowView:
    precheck = dict(row.precheck or {})
    details = dict(row.details or {})
    return TriageRowView(
        id=int(row.id),
        received=business_time.format_datetime(row.received_at, "%b %d · %I:%M %p"),
        sender=row.sender_email or "",
        subject=row.subject or "(no subject)",
        gmail_url=gmail_thread_url(mailbox, row.gmail_thread_id),
        status=row.status,
        error_code=row.error_code or "",
        decision=row.decision or "",
        decision_label=DECISION_LABELS.get(row.decision or "", "Not checked yet"),
        probability=(
            f"{round(row.coi_probability * 100)}%" if row.coi_probability is not None else ""
        ),
        classifier="Jev" if row.classifier == "jev" else ("Gemini" if row.classifier else ""),
        urgency=URGENCY_LABELS.get(row.urgency_level or 0, ""),
        endorsement=(row.endorsement_probability or 0) >= 0.8,
        details=details,
        interest_label=INTEREST_LABELS.get(details.get("interest_type", "unknown"), ""),
        match_label=MATCH_LABELS.get(row.match_status or "", ""),
        match_status=row.match_status or "",
        policy_id=int(policy.id) if policy is not None else None,
        policy_number=(policy.policy_number or "") if policy is not None else "",
        candidate_count=int(row.candidate_count or 0),
        precheck=precheck,
        request_facts=_request_facts(details),
        policy_facts=_policy_facts(precheck),
        flags=[FLAG_LABELS.get(flag, flag) for flag in precheck.get("flags") or []],
        review_is_coi=row.review_is_coi,
        review_details_ok=row.review_details_ok,
        can_review=row.status == "done",
    )


def _money(value) -> str:
    return f"${int(value):,}" if isinstance(value, int | float) else "Not on policy"


def _request_facts(details: dict) -> list[tuple[str, str]]:
    labels = (
        ("insured_name", "Insured"),
        ("insured_company", "Company"),
        ("policy_number", "Policy number"),
        ("usdot", "USDOT"),
        ("holder_name", "Holder"),
        ("holder_address", "Holder address"),
        ("holder_email", "Send to"),
        ("deadline", "Needed by"),
        ("notes", "Notes"),
    )
    facts = [(label, str(details[key])) for key, label in labels if details.get(key)]
    interest = INTEREST_LABELS.get(details.get("interest_type") or "unknown", "")
    if interest:
        facts.insert(min(len(facts), 5), ("As", interest))
    return facts


def _policy_facts(precheck: dict) -> list[tuple[str, str]]:
    if not precheck:
        return []
    days_left = precheck.get("days_left")
    term = " to ".join(
        part for part in (precheck.get("effective_date"), precheck.get("expiration_date")) if part
    )
    if days_left is not None:
        term += f" ({days_left} days left)" if days_left >= 0 else " (expired)"
    if precheck.get("holder_on_policy_as"):
        holder = f"On the policy as {precheck['holder_on_policy_as']}"
    elif precheck.get("issued_to_holder_before"):
        holder = "COI issued to them before"
    elif precheck.get("holder_saved"):
        holder = "Saved holder"
    else:
        holder = ""
    facts = [
        ("Status", str(precheck.get("policy_status") or "unknown").replace("_", " ").capitalize()),
        ("Carrier", precheck.get("carrier") or ""),
        ("Term", term),
        ("Auto liability", _money(precheck.get("auto_liability"))),
        ("General liability", _money(precheck.get("general_liability"))),
        ("Cargo", _money(precheck.get("cargo"))),
        ("Physical damage", "Yes" if precheck.get("has_physical_damage") else "No"),
        ("Holder", holder),
    ]
    return [(label, value) for label, value in facts if value]


def present_metrics(metrics: TriageMetrics) -> dict:
    def pct(value: float | None) -> str:
        return "—" if value is None else f"{round(value * 100)}%"

    return {
        "days": metrics.days,
        "checked": metrics.checked,
        "flagged": metrics.coi + metrics.review,
        "coi": metrics.coi,
        "review": metrics.review,
        "per_day": f"{metrics.per_day:.1f}",
        "failed": metrics.failed,
        "reviewed": metrics.reviewed,
        "precision": pct(metrics.precision),
        "recall": pct(metrics.recall),
        "details_ok": pct(metrics.details_ok_rate),
        "details_checked": metrics.details_checked,
    }


def present_mailbox(status: MailboxStatus | None) -> dict:
    if status is None:
        return {"state": "unconfigured", "label": "Not configured"}
    if status.connected:
        state, label = "connected", "Connected"
    elif status.invalid_reason:
        state, label = "invalid", "Needs reconnecting"
    else:
        state, label = "disconnected", "Not connected"
    return {
        "state": state,
        "label": label,
        "mailbox": status.mailbox,
        "last_polled": business_time.format_datetime(status.last_polled_at, empty="Never"),
        "last_poll_status": status.last_poll_status,
    }


MAILBOX_NOTICES = {
    "connected": "The mailbox is connected. New emails are checked on the next run.",
    "disconnected": "The mailbox is disconnected and Google access was revoked.",
    "disconnect_partial": "The mailbox is disconnected here, but Google did not confirm the revoke.",
    "confirmation_required": "Confirm before disconnecting the mailbox.",
}
CHECK_NOTICES = {
    "queued": "Checking the inbox now. Refresh in a minute.",
    "disabled": "Inbox triage is off. Set INBOX_TRIAGE_ENABLED=true to turn it on.",
    "not_configured": "Inbox triage needs Google OAuth settings and GEMINI_API_KEY.",
    "not_connected": "Connect the mailbox first.",
}


def mailbox_notice(code: str) -> dict | None:
    if not code:
        return None
    if code in MAILBOX_NOTICES:
        kind = "error" if code == "confirmation_required" else "success"
        return {"kind": kind, "message": MAILBOX_NOTICES[code]}
    return {"kind": "error", "message": MAILBOX_ERRORS.get(code, MAILBOX_ERRORS["callback_failed"])}


def check_query(result: PollResult | None) -> dict[str, str | int]:
    """The redirect query that carries a Check now result back to the page."""

    if result is None:
        return {"check": "queued"}
    if result.status != "done":
        return {"check": result.status, "code": result.error_code or ""}
    return {
        "check": "done",
        "n": result.checked,
        "coi": result.coi,
        "maybe": result.review,
        "failed": result.failed,
    }


def check_notice(params: dict[str, str]) -> dict | None:
    status = params.get("check", "")
    if not status:
        return None
    if status == "done":
        checked, coi, maybe, failed = (
            _count(params.get(key)) for key in ("n", "coi", "maybe", "failed")
        )
        message = (
            f"Checked {checked} new email{'s' if checked != 1 else ''}: "
            f"{coi} COI request{'s' if coi != 1 else ''}, {maybe} maybe"
            + (f", {failed} failed" if failed else "")
            + "."
        )
        return {"kind": "success", "message": message}
    if status in CHECK_NOTICES:
        return {
            "kind": "success" if status == "queued" else "error",
            "message": CHECK_NOTICES[status],
        }
    code = params.get("code", "")
    safe_code = code if code.replace("_", "").isalnum() and len(code) <= 40 else ""
    return {
        "kind": "error",
        "message": f"The check failed ({safe_code})." if safe_code else "The check failed.",
    }


def _count(value: str | None) -> int:
    try:
        return max(0, min(int(value or 0), 10_000))
    except ValueError:
        return 0
