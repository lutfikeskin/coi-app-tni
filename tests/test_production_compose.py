"""The single-server compose layout keeps the settings its runbook relies on."""

from __future__ import annotations

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"


def _compose() -> dict:
    return yaml.safe_load((DEPLOY / "docker-compose.production.yml").read_text(encoding="utf-8"))


def test_web_health_check_sends_the_public_host():
    # The app accepts only the host of WEB_PUBLIC_ORIGIN; a bare request to
    # 127.0.0.1 gets 400, which would keep web unhealthy and Caddy stopped.
    probe = " ".join(_compose()["services"]["web"]["healthcheck"]["test"])
    assert "WEB_PUBLIC_ORIGIN" in probe
    assert "'Host'" in probe
    assert "/health/ready" in probe


def test_postgres_matches_the_current_database_major_version():
    postgres = _compose()["services"]["postgres"]
    assert postgres["image"].startswith("postgres:18")
    # PostgreSQL 18 images refuse a volume at the old /var/lib/postgresql/data.
    assert postgres["volumes"] == ["coi_postgres_data:/var/lib/postgresql"]


def test_every_service_rotates_its_logs():
    for name, service in _compose()["services"].items():
        options = (service.get("logging") or {}).get("options") or {}
        assert options.get("max-size"), name


def test_release_tag_names_the_image_and_the_asset_version():
    services = _compose()["services"]
    for name in ("migrate", "web", "worker", "scheduler"):
        assert services[name]["image"] == "coi-app:${COI_IMAGE_TAG:-latest}", name
    assert services["web"]["environment"]["WEB_ASSET_VERSION"] == "${COI_IMAGE_TAG:-latest}"


def test_exactly_one_scheduler():
    assert _compose()["services"]["scheduler"]["deploy"]["replicas"] == 1


def test_caddy_serves_the_configured_host():
    caddyfile = (DEPLOY / "Caddyfile").read_text(encoding="utf-8")
    assert "{$COI_PUBLIC_HOST} {" in caddyfile
    template = (DEPLOY / "env.production.example").read_text(encoding="utf-8")
    assert "\nCOI_PUBLIC_HOST=" in template
