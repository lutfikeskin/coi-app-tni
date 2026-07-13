from __future__ import annotations

from fastapi.testclient import TestClient

from web.app import create_app
from web.settings import WebSettings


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
        docs = client.get("/docs")
        redoc = client.get("/redoc")

    assert docs.status_code == 404
    assert docs.json()["error_code"] == "http.404"
    assert redoc.status_code == 404


def test_security_headers_and_request_metadata_are_added(monkeypatch, tmp_path):
    monkeypatch.setenv("COI_DB_PATH", str(tmp_path / "web-security.db"))
    supplied_request_id = "b650b40e-e1b8-4a96-bc3d-e5df09f12c57"

    with TestClient(create_app()) as client:
        response = client.get("/health/live", headers={"X-Request-ID": supplied_request_id})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == supplied_request_id
    assert response.headers["X-Correlation-ID"]
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert "Strict-Transport-Security" not in response.headers


def test_invalid_request_identifier_is_replaced(monkeypatch, tmp_path):
    monkeypatch.setenv("COI_DB_PATH", str(tmp_path / "web-request-id.db"))

    with TestClient(create_app()) as client:
        response = client.get("/health/live", headers={"X-Request-ID": "not-a-uuid"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] != "not-a-uuid"


def test_untrusted_host_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv("COI_DB_PATH", str(tmp_path / "web-host.db"))
    settings = WebSettings(
        environment="production",
        public_origin="https://coi.example.com",
        allowed_hosts=("coi.example.com",),
    )

    with TestClient(create_app(settings)) as client:
        response = client.get("/health/live", headers={"Host": "attacker.example"})

    assert response.status_code == 400


def test_production_responses_include_hsts(monkeypatch, tmp_path):
    monkeypatch.setenv("COI_DB_PATH", str(tmp_path / "web-hsts.db"))
    settings = WebSettings(
        environment="production",
        public_origin="https://coi.example.com",
        allowed_hosts=("testserver",),
    )

    with TestClient(create_app(settings)) as client:
        response = client.get("/health/live")

    assert response.status_code == 200
    assert response.headers["Strict-Transport-Security"].startswith("max-age=31536000")


def test_production_origin_must_use_https():
    try:
        WebSettings.from_env(
            {
                "APP_ENV": "production",
                "WEB_PUBLIC_ORIGIN": "http://coi.example.com",
            }
        )
    except ValueError as exc:
        assert "HTTPS" in str(exc)
    else:
        raise AssertionError("Production HTTP origin was accepted")
