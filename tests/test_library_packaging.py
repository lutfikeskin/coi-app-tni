"""The policyextract wheel's packaging, build script, isolated check and CI job.

Milestone 4 of the extraction library ExecPlan. Building the wheel needs the
package index, so these tests check the inputs and the checks themselves;
``scripts/check_library_isolated.py`` builds and installs the real wheel (the
``library`` CI job).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

import policyextract
from scripts.build_library import (
    LOCAL_GITIGNORE,
    PACKAGING_FILES,
    is_shipped_source,
    library_source_files,
    stage_sources,
)
from scripts.check_library_isolated import (
    FORBIDDEN_WHEEL_FILE_NAMES,
    LOCK_FILE,
    PROBE,
    REQUIRED_WHEEL_FILES,
    UNCONSTRAINED_FLAG,
    install_command,
    wheel_problems,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGING_DIR = REPO_ROOT / "packaging" / "policyextract"
LICENSE_TEXT = (
    "Proprietary. All rights reserved. License terms to be provided by the copyright holder.\n"
)
DIST_INFO = "policyextract-1.0.0.dist-info"


def _pyproject() -> dict:
    return tomllib.loads((PACKAGING_DIR / "pyproject.toml").read_text(encoding="utf-8"))


def _locked(package: str) -> str:
    lock = (REPO_ROOT / "requirements.lock").read_text(encoding="utf-8")
    match = re.search(rf"^{re.escape(package)}==([^\s;]+)", lock, re.MULTILINE)
    assert match, package
    return match.group(1)


def test_pyproject_declares_the_planned_distribution() -> None:
    data = _pyproject()
    assert data["build-system"] == {
        "requires": ["hatchling>=1.27"],
        "build-backend": "hatchling.build",
    }
    project = data["project"]
    assert project["name"] == "policyextract"
    assert project["dynamic"] == ["version"]
    assert "version" not in project
    assert project["requires-python"] == ">=3.11"
    assert project["readme"] == "README.md"
    assert project["license-files"] == ["LICENSE"]
    # PyPI refuses an upload that carries this classifier.
    assert "Private :: Do Not Upload" in project["classifiers"]


def test_dependency_lower_bounds_are_the_locked_versions() -> None:
    project = _pyproject()["project"]
    assert project["dependencies"] == [
        f"filelock>={_locked('filelock')}",
        f"pypdf>={_locked('pypdf')}",
    ]
    assert project["optional-dependencies"] == {
        "gemini": [f"google-genai>={_locked('google-genai')}"],
        "eval": [],
    }


def test_pyproject_holds_no_tool_configuration_beyond_the_version_source() -> None:
    # Ruff stays configured only by ruff.toml; hatchling needs to know where the
    # version is.
    assert _pyproject()["tool"] == {"hatch": {"version": {"path": "policyextract/__init__.py"}}}


def test_the_version_source_holds_the_library_version() -> None:
    path = REPO_ROOT / _pyproject()["tool"]["hatch"]["version"]["path"]
    match = re.search(r'^__version__ = "([^"]+)"$', path.read_text(encoding="utf-8"), re.MULTILINE)
    assert match
    assert match.group(1) == policyextract.__version__ == policyextract.LIBRARY_VERSION


def test_license_is_the_placeholder_notice() -> None:
    assert (PACKAGING_DIR / "LICENSE").read_text(encoding="utf-8") == LICENSE_TEXT


def test_readme_quickstart_matches_the_library() -> None:
    from policyextract.testing import demo_extraction

    readme = (PACKAGING_DIR / "README.md").read_text(encoding="utf-8")
    assert (
        'python -c "from policyextract.testing import demo_extraction; print(demo_extraction())"'
        in readme
    )
    assert f"    {demo_extraction()}\n" in readme
    for line in (
        "from policyextract import Extractor",
        "from policyextract.providers.gemini import GeminiProvider",
        'result = Extractor(GeminiProvider(api_key=KEY)).extract(open("dec.pdf", "rb").read(), '
        'product="commercial_auto")',
    ):
        assert f"    {line}\n" in readme, line
    assert f"policyextract-{policyextract.__version__}-py3-none-any.whl" in readme


def test_build_tooling_is_a_locked_dev_requirement() -> None:
    dev = (REPO_ROOT / "requirements-dev.txt").read_text(encoding="utf-8").splitlines()
    assert "build>=1.2,<2" in dev
    assert _locked("build")
    assert "artifacts/" in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()


def test_jsonschema_is_a_locked_dev_requirement_and_not_a_library_dependency() -> None:
    dev = (REPO_ROOT / "requirements-dev.txt").read_text(encoding="utf-8").splitlines()
    assert "jsonschema>=4.18,<5" in dev
    assert _locked("jsonschema")
    runtime = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "jsonschema" not in runtime
    # test_dependency_lower_bounds_are_the_locked_versions keeps it out of the wheel.


def test_shipped_sources_are_the_package_files_without_caches() -> None:
    files = library_source_files()
    assert files == sorted(set(files))
    for required in REQUIRED_WHEEL_FILES:
        assert required in files, required
    product_dirs = sorted(
        path.name
        for path in (REPO_ROOT / "policyextract" / "products").iterdir()
        if path.is_dir() and path.name != "__pycache__"
    )
    assert product_dirs
    for product in product_dirs:
        assert f"policyextract/products/{product}/VERSION" in files, product
        assert f"policyextract/products/{product}/__init__.py" in files, product
    fixtures = [name for name in files if name.startswith("policyextract/testing/fixtures/")]
    assert fixtures == [
        "policyextract/testing/fixtures/commercial_auto_coi.json",
        "policyextract/testing/fixtures/commercial_auto_dec.json",
        "policyextract/testing/fixtures/personal_auto_dec.json",
    ]
    assert not any("__pycache__" in name or name.endswith((".pyc", ".pyo")) for name in files)
    assert not any(name.rsplit("/", 1)[-1] in FORBIDDEN_WHEEL_FILE_NAMES for name in files)


@pytest.mark.parametrize(
    ("relative", "shipped"),
    [
        ("api.py", True),
        ("products/commercial_auto/VERSION", True),
        ("resources/carrier_hints.json", True),
        ("__pycache__/api.cpython-312.pyc", False),
        ("products/x/__pycache__/m.cpython-314.pyc", False),
        ("stray.pyc", False),
        (".DS_Store", False),
        ("products/.hidden/m.py", False),
    ],
)
def test_shipped_source_rule(relative: str, shipped: bool) -> None:
    assert is_shipped_source(Path(relative)) is shipped


def test_staging_copies_the_library_and_the_packaging_files(tmp_path: Path) -> None:
    build_dir = tmp_path / "library-build"
    (build_dir / "stale").mkdir(parents=True)
    stage_sources(build_dir)
    assert not (build_dir / "stale").exists()
    for name in PACKAGING_FILES:
        assert (build_dir / name).read_bytes() == (PACKAGING_DIR / name).read_bytes(), name
    assert (build_dir / ".gitignore").read_text(encoding="utf-8") == LOCAL_GITIGNORE
    staged = sorted(
        path.relative_to(build_dir).as_posix()
        for path in (build_dir / "policyextract").rglob("*")
        if path.is_file()
    )
    assert staged == library_source_files()
    for name in staged:
        assert (build_dir / name).read_bytes() == (REPO_ROOT / name).read_bytes(), name


def _good_wheel_names() -> list[str]:
    return [
        *library_source_files(),
        f"{DIST_INFO}/METADATA",
        f"{DIST_INFO}/WHEEL",
        f"{DIST_INFO}/licenses/LICENSE",
        f"{DIST_INFO}/RECORD",
    ]


def test_wheel_check_accepts_the_expected_contents() -> None:
    assert wheel_problems(_good_wheel_names(), library_source_files()) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (
            lambda names: [*names, "policyextract/__pycache__/api.cpython-312.pyc"],
            "bytecode or cache in the wheel: policyextract/__pycache__/api.cpython-312.pyc",
        ),
        (
            lambda names: [*names, "policyextract/new_product.py"],
            "repository-only file in the wheel: policyextract/new_product.py",
        ),
        (
            lambda names: [*names, "policyextract/testing/package_contract.py"],
            "repository-only file in the wheel: policyextract/testing/package_contract.py",
        ),
        (
            lambda names: [*names, "tests/products/package_contract.py"],
            "not a file of policyextract/: tests/products/package_contract.py",
        ),
        (
            lambda names: [n for n in names if n != "policyextract/resources/carrier_hints.json"],
            "missing from the wheel: policyextract/resources/carrier_hints.json",
        ),
        (
            lambda names: [n for n in names if not n.endswith("commercial_auto/VERSION")],
            "required file missing from the wheel: policyextract/products/commercial_auto/VERSION",
        ),
        (
            lambda names: [n for n in names if "/testing/fixtures/" not in n],
            "no testing fixtures in the wheel",
        ),
        (
            lambda names: [n for n in names if not n.endswith("/licenses/LICENSE")],
            "no LICENSE in the wheel's metadata",
        ),
    ],
)
def test_wheel_check_reports_each_defect(change, problem: str) -> None:
    assert problem in wheel_problems(change(_good_wheel_names()), library_source_files())


LIBRARY_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "library.yml"


def _workflow() -> dict:
    return yaml.safe_load(LIBRARY_WORKFLOW.read_text(encoding="utf-8"))


def _triggers(workflow: dict) -> dict:
    # PyYAML reads the bare key ``on`` as the boolean True.
    return workflow.get("on", workflow.get(True))


def test_library_ci_job_runs_the_isolated_check_on_the_planned_matrix() -> None:
    """A pull request checks Python 3.12 on Linux and Windows; the weekly and
    manual runs check every supported Python."""
    job = _workflow()["jobs"]["library"]
    assert job["strategy"]["matrix"] == {
        "os": ["ubuntu-latest", "windows-latest"],
        "python-version": (
            "${{ fromJSON(github.event_name == 'pull_request' && '[\"3.12\"]'"
            ' || \'["3.11", "3.12", "3.13"]\') }}'
        ),
    }
    assert job["strategy"]["fail-fast"] is False
    assert job["runs-on"] == "${{ matrix.os }}"
    runs = [step["run"] for step in job["steps"] if "run" in step]
    assert runs == [
        "python -m pip install -c requirements.lock build",
        "python scripts/check_library_isolated.py",
    ]
    setup = next(step for step in job["steps"] if step.get("uses") == "actions/setup-python@v5")
    assert setup["with"] == {"python-version": "${{ matrix.python-version }}"}


def test_library_ci_runs_when_anything_the_wheel_uses_changes() -> None:
    """App-only pull requests skip the library workflow, so its path filter must
    name everything the wheel is built from or checked against."""
    triggers = _triggers(_workflow())
    assert set(triggers) == {"pull_request", "schedule", "workflow_dispatch"}
    paths = set(triggers["pull_request"]["paths"])
    assert {
        "policyextract/**",
        "packaging/**",
        "tests/library/**",
        "scripts/build_library.py",
        "scripts/check_library_isolated.py",
        "requirements.lock",
        ".github/workflows/library.yml",
    } <= paths
    main_ci = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "extraction-quality.yml").read_text(encoding="utf-8")
    )
    assert not {"library", "library-latest-dependencies"} & set(main_ci["jobs"])


def test_a_second_library_job_checks_the_newest_dependency_versions() -> None:
    """CI installs the wheel with requirements.lock; another project gets the newest
    versions the lower bounds allow, so one job checks those too."""
    job = _workflow()["jobs"]["library-latest-dependencies"]
    assert job["runs-on"] == "ubuntu-latest"
    assert job["if"] == "github.event_name != 'pull_request'"
    runs = [step["run"] for step in job["steps"] if "run" in step]
    assert runs == [
        "python -m pip install -c requirements.lock build",
        f"python scripts/check_library_isolated.py {UNCONSTRAINED_FLAG}",
    ]
    setup = next(step for step in job["steps"] if step.get("uses") == "actions/setup-python@v5")
    assert setup["with"] == {"python-version": "3.13"}
    local = (REPO_ROOT / "scripts" / "run_ci_locally.sh").read_text(encoding="utf-8")
    all_jobs = re.search(r"^ALL_JOBS=\((.*)\)$", local, re.MULTILINE).group(1).split()
    assert {"library", "library-latest-dependencies"} <= set(all_jobs)
    assert f"scripts/check_library_isolated.py {UNCONSTRAINED_FLAG}" in local


def test_the_unconstrained_install_differs_only_by_the_lock(tmp_path) -> None:
    python = tmp_path / "python"
    wheel = tmp_path / "policyextract-1.0.0-py3-none-any.whl"
    locked = install_command(python, wheel)
    latest = install_command(python, wheel, constrained=False)
    assert locked[locked.index("-c") + 1] == str(LOCK_FILE)
    assert "-c" not in latest
    assert [arg for arg in locked if arg not in ("-c", str(LOCK_FILE))] == latest
    assert f"policyextract[gemini] @ {wheel.as_uri()}" in latest


def test_the_probe_runs_every_shipped_fixture_through_the_extractor(tmp_path) -> None:
    """The isolated run skips the replay oracle and the public-API tests (they import
    the application), so the probe compares the installed Extractor's results for
    the shipped fixtures with the source tree's."""
    from policyextract.testing import REPLAY_FIXTURE_NAMES

    env = dict(os.environ, PYTHONPATH=str(REPO_ROOT))
    completed = subprocess.run(
        [sys.executable, "-P", "-c", PROBE],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    values = json.loads(completed.stdout.strip().splitlines()[-1])
    results = values["fixture_results"]
    assert sorted(results) == sorted(REPLAY_FIXTURE_NAMES)
    for name, summary in results.items():
        disposition, digest = summary.split(" ")
        assert disposition == "PASS", name
        assert re.fullmatch(r"[0-9a-f]{16}", digest), name


def test_the_manifest_comment_names_its_one_tool_table() -> None:
    text = (PACKAGING_DIR / "pyproject.toml").read_text(encoding="utf-8")
    header = " ".join(line.lstrip("# ") for line in text.splitlines()[:3])
    assert "It holds no tool configuration beyond the build backend's version source" in header
    assert set(tomllib.loads(text)["tool"]) == {"hatch"}
