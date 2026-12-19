"""Correlation identifiers for extraction runs, events and provider calls."""

import uuid


def new_correlation_id(prefix: str = "evt") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"
