"""Cancellation requests and Statements of No Loss, generated after confirmation."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field, field_validator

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
from core.application.errors import ApplicationValidationError, ConflictError, ResourceNotFoundError
from core.application.letter_documents import LETTER_KINDS, LetterDocumentService
from core.database import Policy

ACTION_TYPE = "letter.generate"
CAPABILITIES = {
    "cancellation": (Capability.POLICY_READ, Capability.CANCELLATION_COMPOSE),
    "no_loss": (Capability.POLICY_READ, Capability.NO_LOSS_COMPOSE),
}
# Fields that reach the PDF; a change after preparation invalidates the proposal.
_PRINTED = (
    "insured_name",
    "insured_address",
    "insured_city",
    "insured_state_code",
    "insured_zip",
    "carrier_name",
    "naic_number",
    "policy_number",
    "policy_type",
    "effective_date",
    "expiration_date",
    "cancellation_date",
)


class LetterPrepareInput(ToolInput):
    kind: Literal["cancellation", "no_loss"]
    policy_id: int = Field(gt=0)
    cancellation_date: str | None = Field(
        default=None,
        description="YYYY-MM-DD. Cancellation requests default to today. For a Statement of "
        "No Loss, give it only when the statement should mention a cancellation.",
    )

    @field_validator("cancellation_date")
    @classmethod
    def _date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        date.fromisoformat(value)
        return value


def _overlay(kind: str, cancellation_date: str | None) -> dict:
    if kind == "cancellation":
        return {
            "cancellation_date": date.fromisoformat(cancellation_date or date.today().isoformat())
        }
    return {
        "cancellation_date": date.fromisoformat(cancellation_date) if cancellation_date else None
    }


def _printed(payload: dict) -> dict:
    return {key: str(payload.get(key) or "") for key in _PRINTED}


def _service(call: ToolCall) -> LetterDocumentService:
    return LetterDocumentService(
        call.session, call.runtime.artifact_store(), actor=call.context.actor
    )


def _require(call: ToolCall, kind: str) -> None:
    for capability in CAPABILITIES[kind]:
        if not call.context.has_capability(capability):
            raise ResourceNotFoundError("That document type is not available.")


def letter_prepare(call: ToolCall, args: LetterPrepareInput) -> ToolResult:
    _require(call, args.kind)
    policy = call.session.get(Policy, args.policy_id)
    if policy is None:
        raise ResourceNotFoundError("Policy not found.")
    service = _service(call)
    overlay = _overlay(args.kind, args.cancellation_date)
    payload = service.payload(policy, overlay)
    errors = service.validate(payload)
    letter = LETTER_KINDS[args.kind]
    if errors:
        return ToolResult(
            status="needs_changes",
            data={"ready": False, "errors": list(errors)},
            evidence=[Evidence("policy", policy.id)],
        )
    printed = _printed(payload)
    proposal = {
        "kind": args.kind,
        "policy_id": int(policy.id),
        "cancellation_date": args.cancellation_date,
        "printed": printed,
    }
    fields = [
        {"label": "Document", "value": letter.title},
        {"label": "Policy", "value": f"{printed['policy_number']} · {printed['insured_name']}"},
        {"label": "Carrier", "value": printed["carrier_name"] or "Not recorded"},
        {
            "label": "Insured address",
            "value": ", ".join(
                part
                for part in (
                    printed["insured_address"],
                    printed["insured_city"],
                    printed["insured_state_code"],
                    printed["insured_zip"],
                )
                if part
            )
            or "Not recorded",
        },
    ]
    if printed["cancellation_date"]:
        fields.append({"label": "Cancellation date", "value": printed["cancellation_date"]})
    return ToolResult(
        data={"ready": True, "document": letter.title, "printed_fields": printed},
        evidence=[Evidence("policy", policy.id)],
        action=PreparedAction(
            action_type=ACTION_TYPE,
            summary={
                "title": f"Create this {letter.title}?",
                "confirm_label": "Create PDF",
                "fields": fields,
                "note": "Details come from the policy record. Edit the policy first if "
                "anything is wrong.",
            },
            payload=proposal,
            fingerprint=fingerprint(proposal),
        ),
    )


def generate_letter(call: ToolCall, request: ActionRequest) -> ActionResult:
    proposal = request.payload
    if fingerprint(proposal) != request.fingerprint:
        raise ConflictError("The stored proposal is invalid.", error_code="agent.action_invalid")
    kind = proposal["kind"]
    _require(call, kind)
    policy = call.session.get(Policy, int(proposal["policy_id"]))
    if policy is None:
        raise ResourceNotFoundError("Policy not found.")
    service = _service(call)
    overlay = _overlay(kind, proposal.get("cancellation_date"))
    current = _printed(service.payload(policy, overlay))
    if current != proposal["printed"]:
        raise ConflictError(
            "The policy changed after the document was prepared. Prepare it again.",
            error_code="letter.preparation_changed",
        )
    letter = service.generate(kind, int(policy.id), overlay)
    if not letter.ok:
        raise ApplicationValidationError(
            "; ".join(letter.errors), error_code="letter.generation_failed"
        )
    params = (
        ("policy_id", str(letter.policy_id)),
        ("insured_name", letter.insured_name),
        ("correlation_id", letter.correlation_id),
    )
    return ActionResult(
        message=(
            f"The {LETTER_KINDS[kind].title} **{letter.filename}** is ready. Use the download "
            "link below; it expires soon."
        ),
        evidence=[
            Evidence(f"{kind}_letter", letter.preview_key, params),
            Evidence("policy", int(policy.id)),
        ],
        outcome={"filename": letter.filename},
    )


INSTRUCTIONS = """\
Documents: letter_prepare prepares a cancellation request or a Statement of No Loss for one
policy. The letter uses the policy record; if a detail is wrong, the policy must be edited
first. The person presses Create PDF to generate it."""

FEATURE = FeatureSpec(
    name="documents",
    instructions=INSTRUCTIONS,
    tools=(
        ToolSpec(
            name="letter_prepare",
            label="Prepared a document",
            description="Prepare a cancellation request or a Statement of No Loss for a "
            "policy and show a confirmation card.",
            input_model=LetterPrepareInput,
            handler=letter_prepare,
            capabilities=(Capability.POLICY_READ,),
            effect="prepare",
        ),
    ),
)

ACTIONS = (
    ActionSpec(
        action_type=ACTION_TYPE,
        label="Create PDF",
        capabilities=(Capability.POLICY_READ,),
        execute=generate_letter,
    ),
)
