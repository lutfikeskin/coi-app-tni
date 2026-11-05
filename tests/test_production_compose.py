"""The single-server compose layout keeps the settings its runbook relies on."""

from __future__ import annotations

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"


def _compose() -> dict:
    return yaml.safe_load((DEPLOY / "docker-compose.production.yml").read_text(encoding="utf-8"))


def test_postgres_matches_the_current_database_major_version():
    postgres = _compose()["services"]["postgres"]
    assert postgres["image"].startswith("${POSTGRES_IMAGE:-postgres:18")
    # PostgreSQL 18 images refuse a volume at the old /var/lib/postgresql/data.
    assert postgres["volumes"] == ["coi_postgres_data:/var/lib/postgresql"]


def test_exactly_one_scheduler():
    assert _compose()["services"]["scheduler"]["deploy"]["replicas"] == 1
