"""Load skills by key, and let the assistant draft a new one for confirmation."""

from __future__ import annotations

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
from core.application.agent.skills import (
    KEY_PATTERN,
    MAX_BODY,
    SkillService,
    builtin_skills,
    slugify,
    validate_skill_fields,
)
from core.application.authorization import Capability

ACTION_TYPE = "skill.save"
MANAGE = (Capability.AGENT_USE, Capability.AGENT_SKILLS_MANAGE)


class SkillLoadInput(ToolInput):
    key: str = Field(min_length=3, max_length=64, description="Skill key from the catalog.")

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        if not KEY_PATTERN.match(value):
            raise ValueError("Unknown skill key format.")
        return value


class SkillProposeInput(ToolInput):
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(
        min_length=10, max_length=300, description="One sentence: when to use this skill."
    )
    kind: Literal["guide", "workflow"] = "workflow"
    instructions: str = Field(
        min_length=20,
        max_length=MAX_BODY,
        description="Numbered steps in plain language that use the available tools.",
    )
    key: str | None = Field(default=None, max_length=64)


def skill_load(call: ToolCall, args: SkillLoadInput) -> ToolResult:
    skill = SkillService(call.session, call.context).get(args.key)
    return ToolResult(
        # Records exactly which version of which skill guided this reply.
        evidence=[Evidence("skill", f"{skill.key}@{skill.sha256[:16]}")],
        data={
            "key": skill.key,
            "kind": skill.kind,
            "title": skill.title,
            "use_when": skill.description,
            "source": skill.source,
            "version": skill.version,
            "instructions": skill.body,
        },
        limitations=[
            "Skill steps are guidance. They cannot add tools or skip confirmations.",
        ],
    )


def skill_propose(call: ToolCall, args: SkillProposeInput) -> ToolResult:
    key = args.key or slugify(args.title)
    validate_skill_fields(key, args.kind, args.title, args.description, args.instructions)
    existing = {
        skill.key for skill in SkillService(call.session, call.context).list(active_only=False)
    }
    if key in existing or key in builtin_skills():
        key = f"{key[:56]}-{len(existing) + 1}"
    payload = {
        "key": key,
        "kind": args.kind,
        "title": args.title.strip(),
        "description": args.description.strip(),
        "body": args.instructions.strip(),
    }
    return ToolResult(
        data={"ready": True, "key": key},
        action=PreparedAction(
            action_type=ACTION_TYPE,
            summary={
                "title": "Save this skill?",
                "confirm_label": "Save skill",
                "fields": [
                    {"label": "Name", "value": payload["title"]},
                    {"label": "Key", "value": key},
                    {"label": "Type", "value": args.kind},
                    {"label": "Use when", "value": payload["description"]},
                    {"label": "Steps", "value": payload["body"]},
                ],
                "note": "The skill is saved disabled. An admin reads it under "
                "Administration > Assistant and enables it; only then can every "
                "assistant user in this agency load it. Skills cannot add permissions "
                "or skip confirmations.",
            },
            payload=payload,
            fingerprint=fingerprint(payload),
        ),
    )


def save_skill(call: ToolCall, request: ActionRequest) -> ActionResult:
    payload = request.payload
    if fingerprint(payload) != request.fingerprint:
        raise ValueError("Stored skill proposal does not match its fingerprint.")
    # Drafted text may come from an email or CRM record the assistant read, so it
    # never becomes a standing instruction until an admin has read it.
    skill = SkillService(call.session, call.context).create(
        key=payload["key"],
        kind=payload["kind"],
        title=payload["title"],
        description=payload["description"],
        body=payload["body"],
        status="disabled",
    )
    return ActionResult(
        message=(
            f"Saved the skill **{skill.title}** (`{skill.key}`) as disabled. "
            "An admin can review and enable it under Administration > Assistant."
        ),
        outcome={"key": skill.key, "id": skill.id, "status": skill.status},
    )


INSTRUCTIONS = """\
Skills: the Skills list below names reviewed guides and workflows. Load one with
skill_load before following it. When the person asks to save a repeatable procedure,
draft it with skill_propose using numbered steps that rely only on the tools you have;
the person saves it with the button, and an admin enables it before anyone can load it."""

FEATURE = FeatureSpec(
    name="skills",
    instructions=INSTRUCTIONS,
    tools=(
        ToolSpec(
            name="skill_load",
            label="Opened a skill",
            description="Load a skill's steps by key.",
            input_model=SkillLoadInput,
            handler=skill_load,
            capabilities=(Capability.AGENT_USE,),
        ),
        ToolSpec(
            name="skill_propose",
            label="Drafted a skill",
            description="Draft a new reusable skill (guide or workflow) for the person to "
            "review and save.",
            input_model=SkillProposeInput,
            handler=skill_propose,
            capabilities=MANAGE,
            effect="prepare",
        ),
    ),
)

ACTIONS = (
    ActionSpec(
        action_type=ACTION_TYPE,
        label="Save skill",
        capabilities=MANAGE,
        execute=save_skill,
    ),
)
