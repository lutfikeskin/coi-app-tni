"""Heuristics for named-insured entity classification."""

from __future__ import annotations

import re

ORGANIZATION_TOKENS = {
    "llc",
    "inc",
    "corp",
    "corporation",
    "company",
    "co",
    "ltd",
    "trucking",
    "transport",
    "logistics",
    "services",
    "service",
    "enterprises",
    "express",
    "group",
    "holdings",
}


def _normalized_tokens(value: str) -> list[str]:
    return [
        re.sub(r"[^a-z0-9]", "", token.lower())
        for token in re.split(r"\s+", value or "")
        if token.strip()
    ]


def is_organization_name(value: str | None) -> bool:
    """Return True when the insured name looks like a business entity."""
    tokens = _normalized_tokens(value or "")
    if not tokens:
        return False
    return any(token in ORGANIZATION_TOKENS for token in tokens)


def infer_entity_type_for_insured_name(value: str | None) -> str:
    """Map an insured name to a customer-entity type label."""
    if is_organization_name(value):
        return "organization"
    return "personal"
