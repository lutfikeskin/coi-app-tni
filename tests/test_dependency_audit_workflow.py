"""The dependency audit workflow (Milestone 5 of the extraction library ExecPlan).

``pip-audit`` checks every pin in ``requirements.lock`` against published
advisories. It must run when a dependency file changes and on a schedule, because
an advisory can be published for a package that did not change.
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "dependency-audit.yml"


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_audit_runs_on_dependency_changes_and_weekly() -> None:
    workflow = _workflow()
    # PyYAML reads the bare key ``on`` as the boolean True.
    triggers = workflow.get("on", workflow.get(True))
    assert set(triggers) == {"pull_request", "schedule", "workflow_dispatch"}
    assert {"requirements.txt", "requirements-dev.txt", "requirements.lock"} <= set(
        triggers["pull_request"]["paths"]
    )
    assert triggers["schedule"]
    assert workflow["permissions"] == {"contents": "read"}


def test_audit_checks_every_locked_pin_and_fails_on_any_advisory() -> None:
    job = _workflow()["jobs"]["pip-audit"]
    runs = [step["run"] for step in job["steps"] if "run" in step]
    install, audit = runs
    assert install.startswith("python -m pip install pip-audit==")
    assert "--requirement requirements.lock" in audit
    # The lock lists every transitive package, so nothing is resolved again, and a
    # package pip-audit cannot check fails the run instead of being skipped.
    assert "--no-deps" in audit
    assert "--strict" in audit
