"""Confirmed timeline comments: crm_comment_prepare and the action that posts them."""

from __future__ import annotations

from core.application.agent.actions import (
    ActionRequest,
    ActionResult,
    fingerprint,
)
from core.application.agent.contracts import (
    Evidence,
    PreparedAction,
    RemoteStep,
    ToolCall,
    ToolResult,
)
from core.application.agent.features.bitrix.common import (
    _UNTRUSTED,
    COMMENT_ACTION,
    CommentInput,
    _enums,
    _free_text,
    _option,
    _pipeline,
    _remote,
    _resolve_deal,
    _text,
)
from core.application.errors import (
    ApplicationValidationError,
    ProviderUnavailableError,
    ResourceNotFoundError,
)
from core.database import Policy
from integrations.bitrix.client import (
    DEAL_ENTITY_TYPE_ID,
    NEW_POLICY_NUMBER_FIELD,
    SERVICE_SUBJECT_FIELD,
    BitrixApiError,
    BitrixClient,
)


def crm_comment_prepare(call: ToolCall, args: CommentInput) -> RemoteStep:
    deal_id, linked = _resolve_deal(call, args)
    numbers = [
        number
        for (number,) in call.session.query(Policy.policy_number)
        .filter(Policy.id.in_(linked))
        .order_by(Policy.id)
        if number
    ][:5]
    comment = f"{args.text.strip()}\n\n— Added via TNI Assistant"

    def work(client: BitrixClient) -> ToolResult:
        # Show the person which deal this lands on; a mistyped id must not stage.
        result = (
            client.call("crm.item.get", {"entityTypeId": DEAL_ENTITY_TYPE_ID, "id": deal_id}).get(
                "result"
            )
            or {}
        )
        item = result.get("item")
        if not item:
            raise ResourceNotFoundError("That deal was not found in Bitrix.")
        title = _free_text(item.get("title"), 160) or f"Deal #{deal_id}"
        crm_number = _text(item.get(NEW_POLICY_NUMBER_FIELD), 60)
        payload = {"deal_id": deal_id, "comment": comment}
        if _pipeline(item) == "service_request":
            subject = _option(
                _enums(client)[SERVICE_SUBJECT_FIELD], item.get(SERVICE_SUBJECT_FIELD)
            )
            target = {"label": "Service request", "value": f"{subject or title} (#{deal_id})"}
            heading = "Add this comment to the customer service request?"
        elif _pipeline(item) == "lead":
            target = {"label": "Lead", "value": f"{title} (#{deal_id})"}
            heading = "Add this comment to the lead?"
        elif _pipeline(item) == "existing":
            target = {"label": "Customer deal", "value": f"{title} (#{deal_id})"}
            heading = "Add this comment to the existing customer's deal?"
        else:
            target = {"label": "Policy deal", "value": f"{title} (#{deal_id})"}
            heading = "Add this comment to the policy deal?"
        fields = [target]
        if numbers:
            fields.append({"label": "Linked policies", "value": ", ".join(numbers)})
        elif crm_number:
            fields.append({"label": "Policy number in CRM", "value": crm_number})
        fields.append({"label": "Comment", "value": comment, "long": True})
        return ToolResult(
            data={"ready": True, "deal_id": deal_id, "deal_title": title},
            evidence=[Evidence("crm_deal", deal_id), *(Evidence("policy", pid) for pid in linked)],
            action=PreparedAction(
                action_type=COMMENT_ACTION,
                summary={
                    "title": heading,
                    "confirm_label": "Add comment",
                    "fields": fields,
                    "note": "Everyone who can see the deal in Bitrix will see this comment.",
                },
                payload=payload,
                fingerprint=fingerprint(payload),
            ),
            limitations=[_UNTRUSTED, "Nothing is posted until the person presses Add comment."],
        )

    return _remote(call, work)


def post_comment(call: ToolCall, request: ActionRequest) -> ActionResult:
    payload = request.payload
    if fingerprint(payload) != request.fingerprint:
        raise ApplicationValidationError(
            "The stored proposal is invalid.", error_code="agent.action_invalid"
        )
    try:
        result = call.runtime.agent.crm_client().call(
            "crm.timeline.comment.add",
            {
                "fields": {
                    "ENTITY_ID": payload["deal_id"],
                    "ENTITY_TYPE": "deal",
                    "COMMENT": payload["comment"],
                }
            },
        )
    except BitrixApiError as exc:
        raise ProviderUnavailableError(
            "Bitrix did not accept the comment. Try again.", error_code="crm.unavailable"
        ) from exc
    return ActionResult(
        message=f"Added the comment to Bitrix deal #{payload['deal_id']}.",
        evidence=[Evidence("crm_deal", payload["deal_id"])],
        outcome={"comment_id": result.get("result")},
    )
