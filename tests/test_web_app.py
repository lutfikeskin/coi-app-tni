from __future__ import annotations

from fastapi.testclient import TestClient

from web.app import create_app


def test_health_endpoints_report_live_and_ready(monkeypatch, tmp_path):
    monkeypatch.setenv("COI_DB_PATH", str(tmp_path / "web-health.db"))

    with TestClient(create_app()) as client:
        assert client.get("/health/live").json() == {"status": "ok"}
        ready = client.get("/health/ready")

    assert ready.status_code == 200
    assert ready.json() == {"status": "ok"}


def test_api_documentation_is_not_public(monkeypatch, tmp_path):
    monkeypatch.setenv("COI_DB_PATH", str(tmp_path / "web-docs.db"))

    with TestClient(create_app()) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404
