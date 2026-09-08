"""Bounded checks for the production database, Redis, private object storage, and worker.

The default command performs configuration validation plus read-only PostgreSQL
(``SELECT 1``), Redis (``PING``), and S3 (``HeadBucket``) checks::

    python scripts/check_operational_dependencies.py

S3 write/read/delete and Celery dispatch are intentionally gated behind an
explicit exercise flag. The exercise writes one synthetic UUID object and
dispatches a no-argument worker task; neither operation carries policy data::

    python scripts/check_operational_dependencies.py --exercise

Production acceptance requires ``APP_ENV=production``. An isolated rehearsal
may pass ``--allow-non-production`` explicitly, but PostgreSQL, Redis, and S3
configuration remain required. Network operations use short bounded timeouts.
The command emits only aggregate statuses and never prints URLs, credentials,
exception text, task IDs, object keys, or application data.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Mapping
from uuid import uuid4

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DEFAULT_TIMEOUT_SECONDS = 5.0
MAX_TIMEOUT_SECONDS = 30.0
_SMOKE_BODY = b"coi-operational-smoke-v1"
_Status = Literal["PASS", "FAIL", "SKIP"]


@dataclass(frozen=True)
class CheckResult:
    """One safe, aggregate check result suitable for operator output."""

    name: str
    status: _Status
    detail: str


def _result(name: str, status: _Status, detail: str) -> CheckResult:
    return CheckResult(name=name, status=status, detail=detail)


def _is_postgres_url(value: str) -> bool:
    lowered = value.strip().lower()
    return lowered.startswith("postgresql://") or lowered.startswith(
        ("postgresql+", "postgres+")
    )


def _configuration_result(
    env: Mapping[str, str], *, allow_non_production: bool
) -> CheckResult:
    missing: list[str] = []
    invalid: list[str] = []
    from core.platform.production import application_environment

    try:
        app_env = application_environment(env)
    except ValueError:
        return _result("configuration", "FAIL", "required settings invalid: APP_ENV")
    database_url = (env.get("DATABASE_URL") or "").strip()
    redis_url = (env.get("REDIS_URL") or "").strip()
    bucket = (env.get("WEB_S3_BUCKET") or "").strip()

    if app_env != "production" and not allow_non_production:
        invalid.append("APP_ENV")
    if not database_url:
        missing.append("DATABASE_URL")
    elif not _is_postgres_url(database_url):
        invalid.append("DATABASE_URL")
    if not redis_url:
        missing.append("REDIS_URL")
    if not bucket:
        missing.append("WEB_S3_BUCKET")

    if missing or invalid:
        fields = ", ".join(missing + invalid)
        return _result("configuration", "FAIL", f"required settings invalid: {fields}")

    if app_env == "production" and not _production_policy_accepts(env):
        return _result("configuration", "FAIL", "production policy rejected configuration")
    detail = "production settings present" if app_env == "production" else "rehearsal settings present"
    return _result("configuration", "PASS", detail)


def _production_policy_accepts(env: Mapping[str, str]) -> bool:
    """Apply the shared production validator; missing policy is a failure."""

    try:
        from core.platform.production import validate_production_environment
        validate_production_environment(env)
    except Exception:
        # Do not expose validator details: they may include deployment values.
        return False
    return True


def _check_postgres(database_url: str, timeout: float) -> CheckResult:
    try:
        from sqlalchemy import create_engine, text

        timeout_seconds = max(1, int(timeout))
        statement_timeout_ms = max(1_000, int(timeout * 1_000))
        engine = create_engine(
            database_url,
            pool_pre_ping=True,
            pool_size=1,
            max_overflow=0,
            pool_timeout=timeout_seconds,
            connect_args={
                "connect_timeout": timeout_seconds,
                "options": f"-c statement_timeout={statement_timeout_ms}",
            },
        )
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        finally:
            engine.dispose()
    except Exception:
        return _result("postgres", "FAIL", "SELECT 1 failed")
    return _result("postgres", "PASS", "SELECT 1 ok")


def _check_redis(redis_url: str, timeout: float) -> CheckResult:
    client = None
    try:
        import redis

        client = redis.Redis.from_url(
            redis_url,
            socket_connect_timeout=timeout,
            socket_timeout=timeout,
            retry_on_timeout=False,
            health_check_interval=0,
        )
        client.ping()
    except Exception:
        return _result("redis", "FAIL", "PING failed")
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
    return _result("redis", "PASS", "PING ok")


def _s3_client(env: Mapping[str, str], timeout: float):
    import boto3
    from botocore.config import Config

    kwargs: dict[str, object] = {
        "region_name": (env.get("WEB_S3_REGION") or "us-east-1").strip()
        or "us-east-1",
        "config": Config(
            connect_timeout=timeout,
            read_timeout=timeout,
            retries={"max_attempts": 0, "mode": "standard"},
        ),
    }
    endpoint = (env.get("WEB_S3_ENDPOINT_URL") or "").strip()
    if endpoint:
        kwargs["endpoint_url"] = endpoint
    access_key = (env.get("WEB_S3_ACCESS_KEY") or "").strip()
    secret_key = (env.get("WEB_S3_SECRET_KEY") or "").strip()
    if access_key:
        kwargs["aws_access_key_id"] = access_key
    if secret_key:
        kwargs["aws_secret_access_key"] = secret_key
    return boto3.client("s3", **kwargs)


def _close_s3_client(client) -> None:
    try:
        client.close()
    except Exception:
        pass


def _check_s3_readonly(env: Mapping[str, str], timeout: float) -> CheckResult:
    client = None
    try:
        client = _s3_client(env, timeout)
        client.head_bucket(Bucket=(env.get("WEB_S3_BUCKET") or "").strip())
    except Exception:
        return _result("s3_read", "FAIL", "bucket read check failed")
    finally:
        if client is not None:
            _close_s3_client(client)
    return _result("s3_read", "PASS", "bucket read check ok")


def _check_s3_exercise(env: Mapping[str, str], timeout: float) -> CheckResult:
    """Write, read, and delete one UUID object, cleaning only that key."""

    client = None
    deleted = False
    bucket = (env.get("WEB_S3_BUCKET") or "").strip()
    configured_prefix = (env.get("WEB_S3_PREFIX") or "artifacts").strip().strip("/")
    key = f"{configured_prefix}/__operational_smoke__/{uuid4().hex}.txt"
    try:
        client = _s3_client(env, timeout)
        client.put_object(
            Bucket=bucket,
            Key=key,
            Body=_SMOKE_BODY,
            ContentType="text/plain",
        )
        response = client.get_object(Bucket=bucket, Key=key)
        stream = response["Body"]
        try:
            body = stream.read(len(_SMOKE_BODY) + 1)
        finally:
            stream.close()
        if body != _SMOKE_BODY:
            return _result("s3_exercise", "FAIL", "synthetic object content mismatch")
        client.delete_object(Bucket=bucket, Key=key)
        deleted = True
    except Exception:
        return _result("s3_exercise", "FAIL", "synthetic object round-trip failed")
    finally:
        if client is not None:
            # A timeout can occur after the provider accepts PutObject. Retrying
            # delete is bounded by the same client timeout and touches this UUID
            # key only; failures are reflected by the primary result above.
            if not deleted:
                try:
                    client.delete_object(Bucket=bucket, Key=key)
                except Exception:
                    pass
            _close_s3_client(client)
    return _result("s3_exercise", "PASS", "synthetic object round-trip ok")


def _operational_smoke_task():
    from worker.tasks import operational_smoke

    return operational_smoke


def _configure_celery_timeouts(timeout: float) -> None:
    """Bound broker publish and result-backend operations for this process."""

    from worker.celery_app import celery_app
    transport_options = dict(celery_app.conf.get("broker_transport_options") or {})
    transport_options.update(
        {
            "socket_connect_timeout": timeout,
            "socket_timeout": timeout,
            "retry_policy": {"timeout": timeout, "max_retries": 0},
        }
    )
    result_options = dict(
        celery_app.conf.get("result_backend_transport_options") or {}
    )
    result_options.update(
        {"socket_connect_timeout": timeout, "socket_timeout": timeout}
    )
    celery_app.conf.update(
        broker_connection_timeout=timeout,
        broker_connection_max_retries=0,
        task_publish_retry=False,
        broker_transport_options=transport_options,
        result_backend_transport_options=result_options,
        redis_socket_connect_timeout=timeout,
        redis_socket_timeout=timeout,
        redis_retry_on_timeout=False,
    )


def _check_celery_exercise(timeout: float) -> CheckResult:
    result = None
    try:
        _configure_celery_timeouts(timeout)
        result = _operational_smoke_task().apply_async()
        value = result.get(timeout=timeout, propagate=True)
        if value is not True:
            return _result("celery_exercise", "FAIL", "smoke task returned unexpected result")
    except Exception:
        return _result("celery_exercise", "FAIL", "smoke task round-trip failed")
    finally:
        if result is not None:
            try:
                result.forget()
            except Exception:
                pass
    return _result("celery_exercise", "PASS", "smoke task round-trip ok")


def _skip(name: str, detail: str) -> CheckResult:
    return _result(name, "SKIP", detail)


def run_checks(
    env: Mapping[str, str], *, exercise: bool, allow_non_production: bool, timeout: float
) -> list[CheckResult]:
    configuration = _configuration_result(
        env, allow_non_production=allow_non_production
    )
    results = [configuration]
    if configuration.status != "PASS":
        results.extend(
            [
                _skip("postgres", "configuration failed"),
                _skip("redis", "configuration failed"),
                _skip("s3_read", "configuration failed"),
            ]
        )
        if exercise:
            results.extend(
                [
                    _skip("s3_exercise", "configuration failed"),
                    _skip("celery_exercise", "configuration failed"),
                ]
            )
        else:
            results.extend(
                [
                    _skip("s3_exercise", "use --exercise for object mutation"),
                    _skip("celery_exercise", "use --exercise for task dispatch"),
                ]
            )
        return results

    results.extend(
        [
            _check_postgres((env.get("DATABASE_URL") or "").strip(), timeout),
            _check_redis((env.get("REDIS_URL") or "").strip(), timeout),
            _check_s3_readonly(env, timeout),
        ]
    )
    if not exercise:
        results.extend(
            [
                _skip("s3_exercise", "use --exercise for object mutation"),
                _skip("celery_exercise", "use --exercise for task dispatch"),
            ]
        )
        return results

    s3_read = next(item for item in results if item.name == "s3_read")
    results.append(
        _check_s3_exercise(env, timeout)
        if s3_read.status == "PASS"
        else _skip("s3_exercise", "bucket read check failed")
    )
    results.append(_check_celery_exercise(timeout))
    return results


def _print_results(results: list[CheckResult]) -> None:
    for item in results:
        print(f"{item.status:<4} {item.name}: {item.detail}")


def _exit_code(results: list[CheckResult]) -> int:
    if all(item.status == "PASS" for item in results):
        return 0
    if any(item.status == "FAIL" for item in results):
        return 1
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--exercise",
        action="store_true",
        help="Write/read/delete one UUID S3 object and dispatch the smoke task.",
    )
    parser.add_argument(
        "--allow-non-production",
        action="store_true",
        help="Allow APP_ENV other than production for an isolated rehearsal.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"Per-client network/result timeout in seconds (1-{MAX_TIMEOUT_SECONDS:g}).",
    )
    args = parser.parse_args(argv)
    if not 1 <= args.timeout <= MAX_TIMEOUT_SECONDS:
        parser.error(f"--timeout must be between 1 and {MAX_TIMEOUT_SECONDS:g} seconds")
    results = run_checks(
        os.environ,
        exercise=args.exercise,
        allow_non_production=args.allow_non_production,
        timeout=args.timeout,
    )
    _print_results(results)
    return _exit_code(results)


if __name__ == "__main__":
    raise SystemExit(main())
