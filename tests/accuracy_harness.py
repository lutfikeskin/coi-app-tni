"""Shared, no-provider helpers for live extraction evaluation discovery."""

from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
MANIFEST_PATH = ROOT / "accuracy_manifest.json"


def load_accuracy_manifest() -> dict:
    with MANIFEST_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def manifest_readiness() -> dict:
    manifest = load_accuracy_manifest()
    fixtures = manifest.get("fixtures") or []
    sanitized = [row for row in fixtures if row.get("tier") == "sanitized"]
    return {
        "sanitized_count": len(sanitized),
        "required_release_fixture_count": int(manifest.get("required_release_fixture_count") or 0),
        "release_ready": len(sanitized) >= int(manifest.get("required_release_fixture_count") or 0),
    }
