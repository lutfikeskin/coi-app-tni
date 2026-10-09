from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHA256 = r"sha256:[0-9a-f]{64}"


def test_dockerfile_pins_the_base_image_and_runs_as_non_root():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert re.search(rf"^ARG PYTHON_IMAGE=python:3\.12-slim@{SHA256}$", dockerfile, re.MULTILINE)
    assert "USER app" in dockerfile


def test_production_compose_requires_one_immutable_application_image():
    compose = (ROOT / "deploy" / "docker-compose.production.yml").read_text(encoding="utf-8")

    assert compose.count("${COI_APP_IMAGE:?") == 2
    assert "image: coi-app:latest" not in compose
    assert "  build:" not in compose


def test_gitlab_entrypoint_delegates_to_the_central_tai_pipeline():
    entrypoint = (ROOT / ".gitlab-ci.yml").read_text(encoding="utf-8")

    assert 'project: "devops/pipelines-includes"' in entrypoint
    assert 'file: "/projects-ci/tai/gitlab-ci.yml"' in entrypoint
    assert "dev/staging" not in entrypoint


def test_remote_deploy_rejects_mutable_image_tags_before_network_access():
    script_path = ROOT / "scripts" / "deploy_remote.sh"
    result = subprocess.run(
        ["sh", str(script_path)],
        cwd=ROOT,
        env={
            **os.environ,
            "COI_APP_IMAGE": "registry.example/devops/coi-app-tni:latest",
            "DEPLOY_HOST": "production.example.com",
        },
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 64
    assert "immutable sha256 digest" in result.stderr
    assert script_path.stat().st_mode & stat.S_IXUSR
