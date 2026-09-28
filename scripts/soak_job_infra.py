"""Repeatable Milestone 3 job-infra soak helper for local compose.

Usage:
  python scripts/soak_job_infra.py --check
  python scripts/soak_job_infra.py --postgres-tests
  python scripts/soak_job_infra.py --minio-orphan
  python scripts/soak_job_infra.py --all

Requires Docker Compose services from deploy/docker-compose.yml when running
live Postgres or MinIO drills. Exits non-zero when a requested step cannot run.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def _docker_available() -> bool:
    return shutil.which("docker") is not None


def _postgres_url() -> str | None:
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if url.startswith("postgresql"):
        return url
    return None


def cmd_check() -> int:
    print("Compose profile: deploy/docker-compose.yml (postgres, redis, minio, minio-init)")
    print("Start with:")
    print("  docker compose -f deploy/docker-compose.yml up -d")
    print()
    docker_ok = _docker_available()
    print(f"docker on PATH: {'yes' if docker_ok else 'no'}")
    pg = _postgres_url()
    print(f"DATABASE_URL postgres: {'yes' if pg else 'no'}")
    bucket = (os.environ.get("WEB_S3_BUCKET") or "").strip()
    endpoint = (os.environ.get("WEB_S3_ENDPOINT_URL") or "").strip()
    print(f"WEB_S3_BUCKET: {bucket or '(unset)'}")
    print(f"WEB_S3_ENDPOINT_URL: {endpoint or '(unset)'}")
    if not docker_ok:
        print("Compose soak cannot run until Docker is installed and on PATH.")
        return 1
    return 0


def cmd_postgres_tests() -> int:
    if not _postgres_url():
        print(
            "DATABASE_URL must point at Postgres "
            "(example: postgresql+psycopg://coi_app:coi_app_dev@127.0.0.1:5432/coi_app).",
            file=sys.stderr,
        )
        return 1
    env = os.environ.copy()
    return subprocess.call(
        [
            sys.executable,
            "-m",
            "pytest",
            "-m",
            "postgres and concurrency",
            "tests/test_job_concurrency_postgres.py",
            "-v",
        ],
        cwd=ROOT,
        env=env,
    )


def cmd_minio_orphan() -> int:
    bucket = (os.environ.get("WEB_S3_BUCKET") or "").strip()
    endpoint = (os.environ.get("WEB_S3_ENDPOINT_URL") or "").strip()
    if not bucket or not endpoint:
        print(
            "Set WEB_S3_BUCKET and WEB_S3_ENDPOINT_URL for the MinIO orphan drill "
            "(compose defaults: coi-artifacts, http://127.0.0.1:9000).",
            file=sys.stderr,
        )
        return 1
    try:
        import boto3
    except ImportError:
        print("boto3 is required for the MinIO orphan drill.", file=sys.stderr)
        return 1

    from core.application.artifact_storage_s3 import S3ArtifactStore
    from core.application.dto.operations import ArtifactStatus
    from core.application.job_maintenance import JobMaintenanceService
    from core.application.job_operations import JobOperationsService
    from core.audit import AuditActor
    from core.database import AppUser, Artifact, init_sqlite_db
    from core.platform.unit_of_work import UnitOfWork

    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=(os.environ.get("WEB_S3_ACCESS_KEY") or "coi_minio").strip(),
        aws_secret_access_key=(os.environ.get("WEB_S3_SECRET_KEY") or "coi_minio_dev").strip(),
        region_name=(os.environ.get("WEB_S3_REGION") or "us-east-1").strip(),
    )
    store = S3ArtifactStore(bucket=bucket, client=client, prefix="soak")
    key = f"orphan/{uuid4()}.csv"
    store.put(key, b"policy_number\n", content_type="text/csv")

    db_path = ROOT / ".cache" / "soak_job_infra.sqlite"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = init_sqlite_db(db_path)
    now = datetime.utcnow()
    try:
        with UnitOfWork(engine) as uow:
            user = AppUser(email="soak@example.com", role="user", status="approved")
            uow.session.add(user)
            uow.commit()
            actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
        with UnitOfWork(engine) as uow:
            job, _ = JobOperationsService(
                uow.session, actor=actor, now=lambda: now
            ).create_with_outbox(
                job_type="database.expiring_policies",
                request_json={"days": 30, "report_format": "csv"},
                request_fingerprint="soak-orphan",
                idempotency_key=f"soak-orphan-{uuid4()}",
            )
            job.status = "succeeded"
            uow.session.add(
                Artifact(
                    artifact_uuid=str(uuid4()),
                    job_id=job.id,
                    result_slot="result",
                    kind="database_report",
                    purpose="download",
                    status=ArtifactStatus.READY.value,
                    storage_backend="s3",
                    storage_key=key,
                    filename="soak.csv",
                    content_type="text/csv",
                    byte_count=14,
                    sha256="d" * 64,
                    created_at=now - timedelta(hours=1),
                    ready_at=now - timedelta(hours=1),
                    expires_at=now - timedelta(seconds=1),
                )
            )
            uow.commit()

        counters = JobMaintenanceService(
            engine,
            store,
            now=lambda: now,
        ).cleanup_expired_artifacts()
        print(f"MinIO orphan cleanup counters: {counters}")
        if counters.artifacts_deleted != 1:
            print("Expected one deleted artifact metadata row.", file=sys.stderr)
            return 1
        try:
            store.get(key)
            print("Expected store object to be deleted.", file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"Store object absent after cleanup (ok): {exc}")
        print("MinIO orphan drill passed.")
        return 0
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Print compose/env readiness")
    parser.add_argument(
        "--postgres-tests",
        action="store_true",
        help="Run pytest -m 'postgres and concurrency'",
    )
    parser.add_argument(
        "--minio-orphan",
        action="store_true",
        help="Expire metadata + delete MinIO object via JobMaintenanceService",
    )
    parser.add_argument(
        "--all", action="store_true", help="Run check, postgres tests, and MinIO drill"
    )
    args = parser.parse_args(argv)

    steps: list[tuple[str, Callable[[], int]]] = []
    if args.check or args.all:
        steps.append(("check", cmd_check))
    if args.postgres_tests or args.all:
        steps.append(("postgres-tests", cmd_postgres_tests))
    if args.minio_orphan or args.all:
        steps.append(("minio-orphan", cmd_minio_orphan))
    if not steps:
        parser.print_help()
        return 2

    worst = 0
    for name, fn in steps:
        print(f"== {name} ==")
        code = int(fn())
        worst = max(worst, code)
        print()
    return worst


if __name__ == "__main__":
    raise SystemExit(main())
