"""Map PolicyRevision rows onto the existing PolicyHistoryEntry UI shape."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.application.dto.policies import PolicyHistoryChange, PolicyHistoryEntry
from core.application.errors import ConflictError
from core.database import PolicyRevision, PolicyRevisionChange
from core.history_model import PolicyHistory

BITRIX_HISTORY_SOURCES = frozenset({"bitrix_premium_import"})
BITRIX_HISTORY_EVENTS = frozenset({"bitrix_premium_import"})
PREMIUM_ONLY_HISTORY_FIELDS = frozenset(
    {"premium", "premium_amount", "premium_currency", "premium_source"}
)


def legacy_entry_key(history_id: int) -> str:
    return f"legacy:{int(history_id)}"


def revision_entry_key(revision_id: int) -> str:
    return f"revision:{int(revision_id)}"


def is_synthetic_import_backfill(revision: PolicyRevision) -> bool:
    """M5 cutover baselines: hide when legacy operational history is also shown."""
    return (
        str(revision.source_kind or "").casefold() == "import"
        and str(revision.change_kind or "").casefold() == "backfill"
    )


def legacy_history_row_to_entry(row: PolicyHistory) -> PolicyHistoryEntry:
    """Map one ORM ``PolicyHistory`` row onto the shared UI entry shape."""
    changes: list[PolicyHistoryChange] = []
    for item in row.changes if isinstance(row.changes, list) else []:
        if not isinstance(item, dict):
            continue
        changes.append(
            PolicyHistoryChange(
                field=str(item.get("field") or "Unknown field"),
                old_value=item.get("old_value"),
                new_value=item.get("new_value"),
            )
        )
    source = str(row.source) if row.source else None
    event_type = str(row.event_type or "UPDATE")
    change_fields = {change.field.casefold() for change in changes}
    is_bitrix_premium_only = bool(change_fields) and change_fields.issubset(
        PREMIUM_ONLY_HISTORY_FIELDS
    ) and (
        (source or "").casefold() in BITRIX_HISTORY_SOURCES
        or event_type.casefold() in BITRIX_HISTORY_EVENTS
    )
    history_id = int(row.id)
    return PolicyHistoryEntry(
        id=history_id,
        timestamp=row.timestamp,
        source=source,
        event_type=event_type,
        policy_version=int(row.policy_version or 1),
        changes=tuple(changes),
        display_kind=(
            "bitrix_premium_sync" if is_bitrix_premium_only else "material_change"
        ),
        entry_key=legacy_entry_key(history_id),
    )


_SCALAR_FIELD_MAP = {
    "identity": {
        "policy_number": "policy_number",
        "carrier_name": "carrier_name",
        "underwriter_name": "underwriter_name",
        "naic_number": "naic_number",
        "account_type": "account_type",
        "state": "state",
        "financial_responsibility_name": "financial_responsibility_name",
    },
    "term": {
        "effective_date": "effective_date",
        "expiration_date": "expiration_date",
    },
    "named_insured": {
        "insured_name": "insured_name",
        "business_name": "business_name",
        "insured_address": "insured_address",
        "insured_city": "insured_city",
        "insured_state_code": "insured_state_code",
        "insured_zip": "insured_zip",
    },
    "premium": {
        "display": "premium",
        "amount": "premium_amount",
        "currency": "premium_currency",
    },
}
_ATOMIC_PATHS = {
    "vehicles",
    "drivers",
    "coverages",
    "additional_interests",
    "product_extensions",
}


def validated_revision_paths(
    change: PolicyRevisionChange,
    revision: PolicyRevision,
) -> tuple[str, ...]:
    paths = change.changed_paths
    if not isinstance(paths, (list, tuple)):
        raise ConflictError(
            f"revision {revision.revision_number} has malformed changed paths"
        )
    validated = tuple(paths)
    if not validated:
        raise ConflictError(
            f"revision {revision.revision_number} is missing changed paths"
        )
    if any(not isinstance(path, str) or not path.strip() for path in validated):
        raise ConflictError(
            f"revision {revision.revision_number} has malformed changed paths"
        )
    if len(set(validated)) != len(validated):
        raise ConflictError(
            f"revision {revision.revision_number} has duplicate changed paths"
        )
    return validated


def revision_to_history_entry(
    revision: PolicyRevision,
    previous: PolicyRevision | None,
    change: PolicyRevisionChange,
) -> PolicyHistoryEntry:
    content = revision.canonical_snapshot
    if not isinstance(content, Mapping):
        raise ConflictError(
            f"revision {revision.revision_number} snapshot is malformed (expected a mapping)"
        )
    prev_content = previous.canonical_snapshot if previous is not None else None
    if previous is not None and not isinstance(prev_content, Mapping):
        raise ConflictError(
            f"revision {previous.revision_number} snapshot is malformed (expected a mapping)"
        )

    missing = object()

    def _get(mapping: Mapping[str, Any] | None, path: str):
        if mapping is None:
            return missing
        parts = path.split(".")
        value: Any = mapping
        for part in parts:
            if not isinstance(value, Mapping) or part not in value:
                return missing
            value = value[part]
        return value

    def _coerce_collection(value):
        if value is None:
            return []
        if isinstance(value, (list, tuple)):
            return list(value)
        return [value]

    changed_paths = validated_revision_paths(change, revision)
    allowed_scalar_paths = {
        f"{section}.{field}"
        for section, fields in _SCALAR_FIELD_MAP.items()
        for field in fields
    }
    if revision.previous_revision_id is None and changed_paths != ("$",):
        raise ConflictError(
            f"revision {revision.revision_number} has invalid initial changed paths"
        )
    if revision.previous_revision_id is not None and "$" in changed_paths:
        raise ConflictError(
            f"revision {revision.revision_number} has invalid creation path"
        )
    for path in changed_paths:
        if path in {"$", "$schema_version"}:
            continue
        if path not in allowed_scalar_paths and path not in _ATOMIC_PATHS:
            raise ConflictError(
                f"revision {revision.revision_number} has an unsupported changed path"
            )
        current_value = _get(content, path)
        previous_value = _get(prev_content, path)
        if current_value is missing or (
            prev_content is not None and previous_value is missing
        ):
            raise ConflictError(
                f"revision {revision.revision_number} is missing changed-path data"
            )

    grouped_changes: dict[str, PolicyHistoryChange] = {}
    for path in changed_paths:
        if path == "$":
            grouped_changes["policy"] = PolicyHistoryChange(
                field="policy",
                old_value=None,
                new_value="Policy created",
            )
            continue
        if path == "$schema_version":
            grouped_changes["schema_version"] = PolicyHistoryChange(
                field="schema_version",
                old_value=None,
                new_value="Schema version changed",
            )
            continue

        parts = path.split(".")
        top = parts[0]

        if (
            top in _SCALAR_FIELD_MAP
            and len(parts) >= 2
            and parts[1] in _SCALAR_FIELD_MAP[top]
        ):
            field = _SCALAR_FIELD_MAP[top][parts[1]]
            old_value = _get(prev_content, path)
            new_value = _get(content, path)
            grouped_changes[field] = PolicyHistoryChange(
                field=field, old_value=old_value, new_value=new_value
            )
        elif top in {"vehicles", "drivers", "coverages", "additional_interests"}:
            if top not in grouped_changes:
                old_value = _get(prev_content, top) if prev_content else []
                new_value = _get(content, top)
                grouped_changes[top] = PolicyHistoryChange(
                    field=top,
                    old_value=_coerce_collection(old_value),
                    new_value=_coerce_collection(new_value),
                )
        elif top == "product_extensions":
            if top not in grouped_changes:
                old_value = _get(prev_content, top) if prev_content else {}
                new_value = _get(content, top)
                grouped_changes[top] = PolicyHistoryChange(
                    field=top,
                    old_value=old_value,
                    new_value=new_value,
                )
        else:
            field = parts[-1] if len(parts) > 1 else top
            old_value = _get(prev_content, path)
            new_value = _get(content, path)
            grouped_changes[field] = PolicyHistoryChange(
                field=field, old_value=old_value, new_value=new_value
            )

    changes = tuple(grouped_changes.values())
    change_fields = {item.field.casefold() for item in changes}
    is_bitrix_premium_only = (
        bool(change_fields)
        and change_fields.issubset(PREMIUM_ONLY_HISTORY_FIELDS)
        and str(revision.change_kind or "").casefold() == "premium_sync"
    )

    source = str(revision.source_kind or revision.source_system or "")
    event_type = str(revision.change_kind or "UPDATE").upper()
    revision_id = int(revision.id)
    return PolicyHistoryEntry(
        id=revision_id,
        timestamp=revision.recorded_at,
        source=source,
        event_type=event_type,
        policy_version=int(revision.revision_number),
        changes=changes,
        display_kind=(
            "bitrix_premium_sync" if is_bitrix_premium_only else "material_change"
        ),
        entry_key=revision_entry_key(revision_id),
    )
