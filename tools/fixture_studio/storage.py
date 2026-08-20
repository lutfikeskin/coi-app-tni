"""Filesystem helpers for Fixture Studio packs (PDF + raw + corrected JSON)."""

from __future__ import annotations

import json
import os
import re
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_FIXTURE_ROOT = Path("tests/data/fixtures")
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def fixture_root(explicit: str | Path | None = None) -> Path:
    """Resolve the fixture save root (FIXTURE_STUDIO_ROOT or default)."""
    if explicit is not None:
        return Path(explicit)
    env = (os.getenv("FIXTURE_STUDIO_ROOT") or "").strip()
    if env:
        return Path(env)
    return DEFAULT_FIXTURE_ROOT


def slug(text: str | None) -> str:
    """Lowercase alphanumeric slug with underscores."""
    raw = (text or "").strip().lower()
    if not raw:
        return ""
    return _SLUG_RE.sub("_", raw).strip("_")


def carrier_bucket(carrier_name: str | None) -> str:
    if not carrier_name:
        return "generic"
    low = str(carrier_name).lower()
    if "progressive" in low:
        return "progressive"
    if "geico" in low:
        return "geico"
    return "generic"


def suggest_fixture_id(
    *,
    policy_type: str | None,
    source_filename: str | None,
    label: str | None = None,
) -> str:
    if label and label.strip():
        return slug(label) or "fixture"
    stem = Path(source_filename or "document").stem
    base = slug(f"{policy_type or 'unknown'}_{stem}") or slug(stem) or "fixture"
    return base


def suggest_meta_from_extraction(
    result: dict[str, Any] | None,
    *,
    source_filename: str | None = None,
    user_policy_type: str | None = None,
) -> dict[str, Any]:
    """Build suggested save metadata from an extraction payload."""
    data = result if isinstance(result, dict) else {}
    classification = data.get("classification") if isinstance(data.get("classification"), dict) else {}
    policy = data.get("policy") if isinstance(data.get("policy"), dict) else {}
    document_type = classification.get("document_type") or "unknown"
    policy_type = user_policy_type or classification.get("policy_type") or "unknown"
    carrier_name = policy.get("carrier_name")
    bucket = carrier_bucket(carrier_name)
    fixture_id = suggest_fixture_id(
        policy_type=policy_type,
        source_filename=source_filename,
    )
    fingerprint = (
        data.get("variant_fingerprint")
        or data.get("layout_fingerprint")
        or classification.get("layout_fingerprint")
        or ""
    )
    return {
        "carrier": bucket,
        "document_type": document_type,
        "policy_type": policy_type,
        "fixture_id": fixture_id,
        "source_filename": source_filename or "",
        "layout_fingerprint": fingerprint,
        "carrier_name": carrier_name or "",
    }


def fixture_dir(
    root: Path,
    *,
    carrier: str,
    document_type: str,
    fixture_id: str,
) -> Path:
    carrier_slug = slug(carrier) or "generic"
    doc_slug = slug(document_type) or "unknown"
    id_slug = slug(fixture_id) or "fixture"
    return root / carrier_slug / doc_slug / id_slug


def _attach_meta(
    payload: dict[str, Any],
    *,
    meta: dict[str, Any],
) -> dict[str, Any]:
    out = deepcopy(payload)
    existing = out.get("_meta") if isinstance(out.get("_meta"), dict) else {}
    merged = {**existing, **meta}
    out["_meta"] = merged
    return out


def write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
    return path


def save_fixture_pack(
    *,
    root: Path | None = None,
    carrier: str,
    document_type: str,
    fixture_id: str,
    policy_type: str,
    source_filename: str | None,
    pdf_bytes: bytes,
    raw: dict[str, Any],
    corrected: dict[str, Any] | None = None,
    correction_tag: str = "human_corrected",
    notes: str | None = None,
    layout_fingerprint: str | None = None,
) -> dict[str, str]:
    """
    Write document.pdf + raw.json, and optionally corrected.json.

    Returns relative path strings for written files.
    """
    base = fixture_root(root)
    out_dir = fixture_dir(
        base,
        carrier=carrier,
        document_type=document_type,
        fixture_id=fixture_id,
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    pdf_path = out_dir / "document.pdf"
    raw_path = out_dir / "raw.json"
    pdf_path.write_bytes(pdf_bytes)

    shared_meta: dict[str, Any] = {
        "carrier": slug(carrier) or "generic",
        "document_type": document_type or "unknown",
        "policy_type": policy_type or "unknown",
        "fixture_id": slug(fixture_id) or "fixture",
        "source_filename": source_filename or "",
        "layout_fingerprint": layout_fingerprint
        or (raw.get("variant_fingerprint") if isinstance(raw, dict) else None)
        or (raw.get("layout_fingerprint") if isinstance(raw, dict) else None)
        or "",
    }
    if notes and notes.strip():
        shared_meta["notes"] = notes.strip()

    raw_payload = _attach_meta(raw if isinstance(raw, dict) else {}, meta=shared_meta)
    write_json(raw_path, raw_payload)

    paths: dict[str, str] = {
        "dir": str(out_dir),
        "pdf": str(pdf_path),
        "raw": str(raw_path),
    }

    if corrected is not None:
        corr_path = out_dir / "corrected.json"
        corr_meta = {
            **shared_meta,
            "correction_tag": (correction_tag or "human_corrected").strip()
            or "human_corrected",
            "corrected_at": datetime.now(timezone.utc).isoformat(),
        }
        corr_payload = _attach_meta(
            corrected if isinstance(corrected, dict) else {},
            meta=corr_meta,
        )
        write_json(corr_path, corr_payload)
        paths["corrected"] = str(corr_path)

    return paths


def save_corrected_only(
    *,
    root: Path | None = None,
    carrier: str,
    document_type: str,
    fixture_id: str,
    policy_type: str,
    source_filename: str | None,
    corrected: dict[str, Any],
    correction_tag: str = "human_corrected",
    notes: str | None = None,
    layout_fingerprint: str | None = None,
) -> dict[str, str]:
    """Write or overwrite corrected.json for an existing fixture pack directory."""
    base = fixture_root(root)
    out_dir = fixture_dir(
        base,
        carrier=carrier,
        document_type=document_type,
        fixture_id=fixture_id,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    corr_path = out_dir / "corrected.json"
    meta: dict[str, Any] = {
        "carrier": slug(carrier) or "generic",
        "document_type": document_type or "unknown",
        "policy_type": policy_type or "unknown",
        "fixture_id": slug(fixture_id) or "fixture",
        "source_filename": source_filename or "",
        "layout_fingerprint": layout_fingerprint or "",
        "correction_tag": (correction_tag or "human_corrected").strip()
        or "human_corrected",
        "corrected_at": datetime.now(timezone.utc).isoformat(),
    }
    if notes and notes.strip():
        meta["notes"] = notes.strip()
    payload = _attach_meta(corrected if isinstance(corrected, dict) else {}, meta=meta)
    write_json(corr_path, payload)
    return {"dir": str(out_dir), "corrected": str(corr_path)}
