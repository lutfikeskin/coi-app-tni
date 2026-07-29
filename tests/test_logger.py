from core.logger import resolve_log_dir


def test_log_directory_defaults_to_temp_filesystem(monkeypatch, tmp_path):
    monkeypatch.delenv("APP_LOG_DIR", raising=False)
    monkeypatch.setattr("core.logger.tempfile.gettempdir", lambda: str(tmp_path))

    assert resolve_log_dir() == str(tmp_path / "coi-app-logs")


def test_log_directory_can_be_configured(monkeypatch, tmp_path):
    configured = tmp_path / "logs"
    monkeypatch.setenv("APP_LOG_DIR", str(configured))

    assert resolve_log_dir() == str(configured)
