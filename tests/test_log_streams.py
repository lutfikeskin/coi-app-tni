from __future__ import annotations

import json
import logging
import logging.config
import re
import sys
from pathlib import Path

from core.platform.log_streams import (
    BelowWarningFilter,
    StripAccessQueryFilter,
    route_stream_handlers,
)

ROOT = Path(__file__).resolve().parents[1]


def _record(level: int) -> logging.LogRecord:
    return logging.LogRecord("test", level, __file__, 1, "message", None, None)


def test_below_warning_filter_passes_only_informational_records():
    keep = BelowWarningFilter()

    assert keep.filter(_record(logging.INFO)) is True
    assert keep.filter(_record(logging.DEBUG)) is True
    assert keep.filter(_record(logging.WARNING)) is False
    assert keep.filter(_record(logging.ERROR)) is False


def test_route_stream_handlers_splits_stderr_and_keeps_other_handlers(tmp_path):
    logger = logging.getLogger("test_route_stream_handlers")
    logger.handlers.clear()
    formatter = logging.Formatter("%(levelname)s %(message)s")
    stderr_handler = logging.StreamHandler(sys.__stderr__)
    stderr_handler.setFormatter(formatter)
    file_handler = logging.FileHandler(tmp_path / "app.log")
    logger.addHandler(stderr_handler)
    logger.addHandler(file_handler)
    try:
        route_stream_handlers(logger)

        streams = [handler for handler in logger.handlers if type(handler) is logging.StreamHandler]
        info, problems = streams
        assert stderr_handler not in logger.handlers
        assert file_handler in logger.handlers
        assert info.stream is sys.stdout
        assert any(isinstance(item, BelowWarningFilter) for item in info.filters)
        assert info.formatter is formatter
        assert problems.stream is sys.stderr
        assert problems.level == logging.WARNING
        assert problems.formatter is formatter
    finally:
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)


def test_celery_does_not_relog_stdout_as_warnings():
    from worker.celery_app import celery_app

    assert celery_app.conf.worker_redirect_stdouts is False


def test_uvicorn_log_config_sends_info_to_stdout_and_warnings_to_stderr():
    config = json.loads((ROOT / "deploy" / "uvicorn-logging.json").read_text(encoding="utf-8"))
    handlers = config["handlers"]

    assert handlers["info"]["stream"] == "ext://sys.stdout"
    assert handlers["info"]["filters"] == ["below_warning"]
    assert handlers["problems"]["stream"] == "ext://sys.stderr"
    assert handlers["problems"]["level"] == "WARNING"
    assert handlers["access"]["stream"] == "ext://sys.stdout"
    assert handlers["access"]["filters"] == ["strip_query"]
    assert config["loggers"]["uvicorn"]["handlers"] == ["info", "problems"]
    # The file must load as-is: this is what `uvicorn --log-config` does.
    logging.config.dictConfig(config)


def test_start_script_passes_the_uvicorn_log_config():
    script = (ROOT / "scripts" / "start.sh").read_text(encoding="utf-8")

    assert "--log-config deploy/uvicorn-logging.json" in script


_LOGURU_CODE = (
    "from core.logger import logger; logger.info('INFO-LINE'); logger.warning('WARN-LINE')"
)
# The extraction library logs through stdlib logging; core.logger bridges it to loguru.
_LIBRARY_CODE = (
    "import logging; import core.logger; library = logging.getLogger('policyextract'); "
    "library.info('LIB-INFO'); library.warning('LIB-WARN')"
)


def _loguru_streams(service_role: str | None, code: str = _LOGURU_CODE) -> tuple[str, str]:
    import os
    import subprocess

    env = {key: value for key, value in os.environ.items() if key != "SERVICE_ROLE"}
    if service_role:
        env["SERVICE_ROLE"] = service_role
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout, result.stderr


def test_cli_processes_keep_logs_off_stdout():
    # Scripts such as run_extraction_evaluation.py print JSON on stdout.
    stdout, stderr = _loguru_streams(None)

    assert stdout == ""
    assert "INFO-LINE" in stderr and "WARN-LINE" in stderr


def test_service_processes_split_loguru_by_level():
    stdout, stderr = _loguru_streams("worker")

    assert "INFO-LINE" in stdout and "WARN-LINE" not in stdout
    assert "WARN-LINE" in stderr and "INFO-LINE" not in stderr


def _without_colors(text: str) -> str:
    # loguru colors console lines when it believes the stream is a terminal.
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def test_cli_processes_keep_library_logs_off_stdout():
    stdout, stderr = map(_without_colors, _loguru_streams(None, _LIBRARY_CODE))

    assert stdout == ""
    # The loguru console format, naming the library's caller, not the logging module.
    assert "| INFO     | __main__:<module>:1 - LIB-INFO" in stderr
    assert "| WARNING  | __main__:<module>:1 - LIB-WARN" in stderr
    assert stderr.count("LIB-INFO") == 1 and stderr.count("LIB-WARN") == 1


def test_service_processes_split_library_logs_by_level():
    stdout, stderr = map(_without_colors, _loguru_streams("worker", _LIBRARY_CODE))

    assert "| INFO     | __main__:<module>:1 - LIB-INFO" in stdout
    assert "LIB-WARN" not in stdout
    assert "| WARNING  | __main__:<module>:1 - LIB-WARN" in stderr
    assert "LIB-INFO" not in stderr


def test_access_log_filter_drops_query_strings_from_the_request_line():
    from uvicorn.logging import AccessFormatter

    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4:1", "GET", "/auth/callback?code=SENTINEL&state=X", "1.1", 303),
        None,
    )

    assert StripAccessQueryFilter().filter(record) is True
    line = AccessFormatter(fmt='%(client_addr)s - "%(request_line)s" %(status_code)s').format(
        record
    )
    assert "SENTINEL" not in line
    assert '"GET /auth/callback HTTP/1.1" 303' in line


def test_access_log_filter_leaves_other_records_alone():
    plain = logging.LogRecord("x", logging.INFO, __file__, 1, "hello %s", ("world",), None)

    assert StripAccessQueryFilter().filter(plain) is True
    assert plain.args == ("world",)
