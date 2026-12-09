import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from core.logger import resolve_log_dir

ROOT = Path(__file__).resolve().parents[1]
ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")


def test_log_directory_defaults_to_temp_filesystem(monkeypatch, tmp_path):
    monkeypatch.delenv("APP_LOG_DIR", raising=False)
    monkeypatch.setattr("core.logger.tempfile.gettempdir", lambda: str(tmp_path))

    assert resolve_log_dir() == str(tmp_path / "coi-app-logs")


def test_log_directory_can_be_configured(monkeypatch, tmp_path):
    configured = tmp_path / "logs"
    monkeypatch.setenv("APP_LOG_DIR", str(configured))

    assert resolve_log_dir() == str(configured)


# Raises with a policy number in a local variable, logs the exception, and
# prints nothing itself: the sinks configured by core.logger are the output.
_LOG_AN_EXCEPTION = """
from core.logger import logger

def save(policy_number):
    raise ValueError("save failed" if policy_number else "no number")

number = "PN-55501234"
try:
    save(number)
except ValueError:
    logger.exception("policy save failed")
"""


@pytest.mark.parametrize("service_role", ["web", ""])
def test_exception_logs_never_print_local_variable_values(tmp_path, service_role):
    env = {**os.environ, "APP_LOG_DIR": str(tmp_path), "SERVICE_ROLE": service_role}
    env.pop("LOGURU_DIAGNOSE", None)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(ROOT), env.get("PYTHONPATH")]))
    # A real file, so the traceback can show source lines and what they hold.
    script = tmp_path / "log_an_exception.py"
    script.write_text(_LOG_AN_EXCEPTION, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    # CI runners make loguru colour its output, and a colour code can split a
    # value apart; compare the plain text.
    outputs = {
        name: ANSI_ESCAPE.sub("", text)
        for name, text in {
            "stdout": result.stdout,
            "stderr": result.stderr,
            "app.log": (tmp_path / "app.log").read_text(encoding="utf-8"),
        }.items()
    }

    assert "ValueError: save failed" in outputs["stderr"]
    assert "ValueError: save failed" in outputs["app.log"]
    leaked = [name for name, text in outputs.items() if "55501234" in text]
    assert leaked == []
