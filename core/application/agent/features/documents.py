"""Cancellation requests and Statements of No Loss, generated after confirmation.

Each letter has its own tool, gated on its own capability, so a caller sees
only the letters it may create and is told plainly when it may not.
"""

from __future__ import annotations

from datetime import date

from pydantic import Field, field_validator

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
from core.application.errors import (
    ApplicationValidationError,
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
)
from core.application.letter_documents import LETTER_KINDS, LetterDocumentService
from core.database import Policy

# One action type per letter, so a confirmation re-checks that letter's capability.
ACTION_TYPES = {"cancellation": "letter.cancellation", "no_loss": "letter.no_loss"}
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


class _LetterInput(ToolInput):
    policy_id: int = Field(gt=0)
    cancellation_date: str | None = None

    @field_validator("cancellation_date")
    @classmethod
    def _date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        date.fromisoformat(value)
        return value


class CancellationLetterInput(_LetterInput):
    cancellation_date: str | None = Field(
        default=None, description="YYYY-MM-DD the policy is cancelled. Defaults to today."
    )


class NoLossLetterInput(_LetterInput):
    cancellation_date: str | None = Field(
        default=None,
        description="YYYY-MM-DD, only when the statement should mention a cancellation.",
    )


def _overlay(kind: str, cancellation_date: str | None) -> dict:
    if kind == "cancellation":
        return {
            "cancellation_date": date.fromisoformat(
                cancellation_date or business_time.today().isoformat()
            )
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
            raise ForbiddenError(
                "You may not create this document type.", error_code="auth.missing_capability"
            )


def _prepare(call: ToolCall, kind: str, args: _LetterInput) -> ToolResult:
    _require(call, kind)
    policy = call.session.get(Policy, args.policy_id)
    if policy is None:
        raise ResourceNotFoundError("Policy not found.")
    service = _service(call)
    overlay = _overlay(kind, args.cancellation_date)
    payload = service.payload(policy, overlay)
    errors = service.validate(payload)
    letter = LETTER_KINDS[kind]
    if errors:
        return ToolResult(
            status="needs_changes",
            data={"ready": False, "errors": list(errors)},
            evidence=[Evidence("policy", policy.id)],
        )
    printed = _printed(payload)
    proposal = {
        "kind": kind,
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
            action_type=ACTION_TYPES[kind],
            summary={
                "title": f"Create this {letter.title}?",
                "confirm_label": "Create PDF",
                "fields": fields,
                "note": "Details come from the policy record. Edit the policy first if "
                "anything is wrong.",
            },
            payload=proposal,
            fingerprint=fingerprint(proposal),
            scope_keys=("kind", "policy_id"),
        ),
    )


def cancellation_prepare(call: ToolCall, args: CancellationLetterInput) -> ToolResult:
    return _prepare(call, "cancellation", args)


def no_loss_prepare(call: ToolCall, args: NoLossLetterInput) -> ToolResult:
    return _prepare(call, "no_loss", args)


def _generate(call: ToolCall, request: ActionRequest, kind: str) -> ActionResult:
    proposal = request.payload
    if fingerprint(proposal) != request.fingerprint or proposal.get("kind") != kind:
        raise ConflictError("The stored proposal is invalid.", error_code="agent.action_invalid")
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
    return ActionResult(
        message=(
            f"The {LETTER_KINDS[kind].title} **{letter.filename}** is ready. Use the download "
            "link below within the hour; after that it is removed."
        ),
        evidence=[
            Evidence(f"{kind}_letter", letter.preview_key),
            Evidence("policy", int(policy.id)),
        ],
        outcome={"filename": letter.filename},
    )


INSTRUCTIONS = """\
Letters: they use the policy record as it is; if a detail is wrong, the policy must be
edited first. The person presses Create PDF."""

FEATURE = FeatureSpec(
    name="documents",
    instructions=INSTRUCTIONS,
    tools=(
        ToolSpec(
            name="letter_cancellation_prepare",
            label="Prepared a cancellation request",
            description="Prepare a cancellation request letter for a policy and show a "
            "confirmation card.",
            input_model=CancellationLetterInput,
            handler=cancellation_prepare,
            capabilities=CAPABILITIES["cancellation"],
            effect="prepare",
        ),
        ToolSpec(
            name="letter_no_loss_prepare",
            label="Prepared a Statement of No Loss",
            description="Prepare a Statement of No Loss for a policy and show a confirmation card.",
            input_model=NoLossLetterInput,
            handler=no_loss_prepare,
            capabilities=CAPABILITIES["no_loss"],
            effect="prepare",
        ),
    ),
)


def generate_cancellation(call: ToolCall, request: ActionRequest) -> ActionResult:
    return _generate(call, request, "cancellation")


def generate_no_loss(call: ToolCall, request: ActionRequest) -> ActionResult:
    return _generate(call, request, "no_loss")


ACTIONS = (
    ActionSpec(
        action_type=ACTION_TYPES["cancellation"],
        label="Create PDF",
        capabilities=CAPABILITIES["cancellation"],
        execute=generate_cancellation,
    ),
    ActionSpec(
        action_type=ACTION_TYPES["no_loss"],
        label="Create PDF",
        capabilities=CAPABILITIES["no_loss"],
        execute=generate_no_loss,
    ),
)
