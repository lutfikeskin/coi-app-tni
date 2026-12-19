"""Load and persist certificate holders, with the JSON file as a legacy seed."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from core.database import CoiHolder

DEFAULT_HOLDERS_PATH = Path("data/coi_holders.json")


class COIHolderError(ValueError):
    """Validation or persistence error for COI holder records."""


@dataclass
class HolderMergeResult:
    imported: int = 0
    skipped_duplicates: int = 0
    errors: list[str] = field(default_factory=list)


def build_full_address(
    address: str = "",
    city: str = "",
    state: str = "",
    zip_code: str = "",
) -> str:
    """Compose full_address to match existing coi_holders.json records."""
    address = (address or "").strip()
    city = (city or "").strip()
    state = (state or "").strip()
    zip_code = (zip_code or "").strip()

    lines: list[str] = []
    if address:
        lines.append(address)

    city_state_zip_parts = []
    if city:
        city_state_zip_parts.append(city)
    tail = " ".join(p for p in (state, zip_code) if p).strip()
    if tail:
        if city_state_zip_parts:
            lines.append(f"{city_state_zip_parts[0]}, {tail}")
        else:
            lines.append(tail)
    elif city_state_zip_parts:
        lines.append(city_state_zip_parts[0])

    return "\n".join(lines)


def _normalize_holder_record(raw: dict[str, Any]) -> dict[str, str]:
    name = str(raw.get("name", "")).strip()
    address = str(raw.get("address", "")).strip()
    city = str(raw.get("city", "")).strip()
    state = str(raw.get("state", "")).strip()
    zip_code = str(raw.get("zip", "")).strip()
    email = str(raw.get("email", "")).strip()
    return {
        "name": name,
        "address": address,
        "city": city,
        "state": state,
        "zip": zip_code,
        "email": email,
    }


def _write_holders_file(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(
        suffix=".json",
        dir=str(path.parent),
        text=True,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            json.dump(records, tmp, indent=4, ensure_ascii=False)
            tmp.write("\n")
        os.replace(temp_path, path)
    except Exception:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
        raise


def _coerce_holder_record(raw: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    normalized = _normalize_holder_record(raw)
    name = normalized["name"]
    if not name:
        return None
    address = normalized["address"]
    city = normalized["city"]
    state = normalized["state"]
    zip_code = normalized["zip"]
    email = str(raw.get("email", "")).strip()
    full_address = str(raw.get("full_address", "")).strip()
    if not full_address:
        full_address = build_full_address(address, city, state, zip_code)
    return {
        "name": name,
        "full_address": full_address,
        "address": address,
        "city": city,
        "state": state,
        "zip": zip_code,
        "email": email,
    }


def _read_holders_file(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise COIHolderError(f"Expected a JSON array in {path}")
    return data


def holder_file_name_keys(path: str | Path | None = None, *, tenant_id: int = 1) -> frozenset[str]:
    """Case-folded names the legacy holders file contributes to ``tenant_id``'s library.

    The file seeds tenant 1 only, as ``load_coi_holders`` reads it.
    """
    if tenant_id != 1:
        return frozenset()
    holders_path = Path(path) if path is not None else DEFAULT_HOLDERS_PATH
    try:
        records = _read_holders_file(holders_path)
    except (OSError, ValueError):
        return frozenset()
    return frozenset(
        name.casefold()
        for raw in records
        if isinstance(raw, dict) and (name := str(raw.get("name", "")).strip())
    )


def load_coi_holders(
    path: str | Path | None = None,
    *,
    session: Session | None = None,
    tenant_id: int = 1,
) -> dict[str, dict[str, str]]:
    """
    Read holder library and return dict keyed by company name (UI quick-fill shape).
    Later entries win when names duplicate case-insensitively.
    """
    holders_path = Path(path) if path is not None else DEFAULT_HOLDERS_PATH
    try:
        records = _read_holders_file(holders_path) if tenant_id == 1 else []
    except (OSError, ValueError):
        records = []
    if session is not None:
        records.extend(
            {
                field: getattr(holder, field)
                for field in ("name", "address", "city", "state", "zip", "email")
            }
            for holder in session.query(CoiHolder).filter_by(tenant_id=tenant_id)
        )

    companies: dict[str, dict[str, str]] = {}
    seen_lower: dict[str, str] = {}

    for raw in records:
        if not isinstance(raw, dict):
            continue
        normalized = _normalize_holder_record(raw)
        name = normalized["name"]
        if not name:
            continue
        key_lower = name.casefold()
        if key_lower in seen_lower:
            del companies[seen_lower[key_lower]]
        seen_lower[key_lower] = name
        companies[name] = normalized

    return companies


def append_coi_holder(
    path: str | Path | None = None,
    *,
    name: str,
    address: str = "",
    city: str = "",
    state: str = "",
    zip_code: str = "",
    email: str = "",
) -> dict[str, str]:
    """Append a holder record after validation; returns the saved record dict."""
    holders_path = Path(path) if path is not None else DEFAULT_HOLDERS_PATH
    name = (name or "").strip()
    if not name:
        raise COIHolderError("Holder name is required.")

    address = (address or "").strip()
    city = (city or "").strip()
    state = (state or "").strip()
    zip_code = (zip_code or "").strip()
    email = (email or "").strip()

    records = _read_holders_file(holders_path)
    for raw in records:
        if not isinstance(raw, dict):
            continue
        existing_name = str(raw.get("name", "")).strip()
        if existing_name and existing_name.casefold() == name.casefold():
            raise COIHolderError(f"A holder named '{existing_name}' already exists.")

    record = {
        "name": name,
        "full_address": build_full_address(address, city, state, zip_code),
        "address": address,
        "city": city,
        "state": state,
        "zip": zip_code,
        "email": email,
    }
    records.append(record)
    _write_holders_file(holders_path, records)

    return _normalize_holder_record(record)
