"""Result-cache keys: the selection scope and the storage key of a cached result."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence


def extraction_result_cache_scope(
    user_policy_type: str | None,
    user_document_type: str | None = None,
    *,
    max_model_pages: int | None = None,
    selected_page_indices: Sequence[int] | None = None,
) -> str:
    """Scope segment for local JSON extraction cache (auto vs manual selection).

    When a packet is sliced before extraction, ``max_model_pages`` and
    ``selected_page_indices`` scope the key to that model budget and page
    selection so different budgets never cross-contaminate. Unsliced runs omit
    them and preserve the existing scope string unchanged.
    """
    if not user_policy_type and not user_document_type:
        base = "auto"
    else:
        policy = user_policy_type or "auto"
        base = f"manual_{policy}_{user_document_type}" if user_document_type else f"manual_{policy}"
    if max_model_pages is None and selected_page_indices is None:
        return base
    parts = [base]
    if max_model_pages is not None:
        parts.append(f"p{int(max_model_pages)}")
    if selected_page_indices is not None:
        selection = ",".join(str(int(index)) for index in selected_page_indices)
        digest = hashlib.sha256(selection.encode("ascii")).hexdigest()[:12]
        parts.append(f"s{digest}")
    return "_".join(parts)


def result_cache_key(version: str, scope: str, file_hash: str) -> str:
    """Storage key of a cached result: cache version, selection scope, document hash."""
    return f"{version}_{scope}_{file_hash}"
