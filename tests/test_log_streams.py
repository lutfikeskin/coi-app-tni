from __future__ import annotations

import json
import logging
import logging.config
import sys
from pathlib import Path

from core.platform.log_streams import BelowWarningFilter, route_stream_handlers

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
    assert config["loggers"]["uvicorn"]["handlers"] == ["info", "problems"]
    # The file must load as-is: this is what `uvicorn --log-config` does.
    logging.config.dictConfig(config)


def test_start_script_passes_the_uvicorn_log_config():
    script = (ROOT / "scripts" / "railway-start.sh").read_text(encoding="utf-8")

    assert "--log-config deploy/uvicorn-logging.json" in script
