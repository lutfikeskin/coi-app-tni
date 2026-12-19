"""Result-cache keys: the selection scope and the storage key of a cached result."""


def extraction_result_cache_scope(
    user_policy_type: str | None,
    user_document_type: str | None = None,
) -> str:
    """Scope segment for local JSON extraction cache (auto vs manual selection)."""
    if not user_policy_type and not user_document_type:
        return "auto"
    policy = user_policy_type or "auto"
    if user_document_type:
        return f"manual_{policy}_{user_document_type}"
    return f"manual_{policy}"


def result_cache_key(version: str, scope: str, file_hash: str) -> str:
    """Storage key of a cached result: cache version, selection scope, document hash."""
    return f"{version}_{scope}_{file_hash}"
