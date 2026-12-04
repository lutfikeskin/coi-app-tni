"""Check the policyextract wheel outside the repository.

1. Builds the wheel and sdist with ``scripts/build_library.py`` and checks the
   wheel's file list: every file of ``policyextract/`` (sources, ``VERSION`` files,
   ``resources/``, the testing fixtures), nothing else, no ``__pycache__`` or
   bytecode, and neither ``scripts/new_product.py`` nor
   ``tests/products/package_contract.py``.
2. Creates a fresh virtual environment under ``artifacts/library-venv/`` with the
   running interpreter and installs the wheel with the ``gemini`` extra plus
   ``pytest``, constrained by ``requirements.lock``. With ``--unconstrained`` the
   lock is not used: pip installs the newest versions the wheel's lower bounds
   allow, which is what another project gets when it installs the wheel.
3. Checks that the installed copy gives the same ``CACHE_VERSION``, product
   digests, contract fingerprint and carrier hints digest as the source tree.
   They hash the package's own files, so a missing or changed file shows here.
4. Copies ``tests/library/`` to ``artifacts/library-tests/tests/library/`` and runs
   pytest there, outside the repository's import path. Tests that need the
   application are skipped (``tests/library/_isolation.py``).
5. Runs ``demo_extraction()`` with sockets disabled and checks that its line
   starts with ``disposition=PASS``.

    python scripts/check_library_isolated.py [--unconstrained] [pytest arguments]

Other arguments are passed to the isolated pytest run (for example
``--basetemp=DIR``).
Every folder it writes is under the ignored ``artifacts/`` and is recreated on
each run. Needs ``build`` (requirements-dev.txt) and access to the package index.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import venv
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.build_library import build_library, library_source_files, remove_tree

ARTIFACTS = REPO_ROOT / "artifacts"
VENV_DIR = ARTIFACTS / "library-venv"
TESTS_DIR = ARTIFACTS / "library-tests"
LOCK_FILE = REPO_ROOT / "requirements.lock"

# Files the wheel must ship whatever else changes: packaged data the library reads
# at run time. Product VERSION files and the testing fixtures are added from the
# source tree.
REQUIRED_WHEEL_FILES = (
    "policyextract/__init__.py",
    "policyextract/py.typed",
    "policyextract/resources/carrier_hints.json",
    "policyextract/resources/result.schema.json",
)
# Maintainer decision 16: the scaffold and the package contract stay in the
# repository.
FORBIDDEN_WHEEL_FILE_NAMES = ("new_product.py", "package_contract.py")

DEMO_PREFIX = "disposition=PASS"

# Prints what the installed (or, with PYTHONPATH, the source) library reports.
# "fixture_results" runs every shipped fixture through the public Extractor and
# hashes result.to_dict() without the call's latency: the replay oracle and the
# public-API tests need the application and are skipped in the isolated run, so
# this is how the installed Extractor and ExtractionResult are compared with the
# source tree's, whose results those oracles pin.
PROBE = """
import hashlib
import json
import policyextract
from policyextract.contract import extraction_contract_fingerprint, static_carrier_hints_digest
from policyextract.pipeline.cache_version import CACHE_VERSION, product_module_identity
from policyextract.registry import default_registry
from policyextract.testing import REPLAY_FIXTURE_NAMES, ReplayProvider, build_text_pdf, replay_fixture

def fixture_result(name):
    fixture = replay_fixture(name)
    provider = ReplayProvider(fixture.responses())
    result = policyextract.Extractor(provider).extract(
        build_text_pdf(list(fixture.pdf_lines)),
        product=fixture.product,
        document_type=fixture.document_type,
    )
    if provider.unexpected or provider.unused_responses():
        raise SystemExit(f"fixture {name} did not replay exactly")
    as_dict = result.to_dict()
    del as_dict["usage"]["latency_ms"]
    text = json.dumps(as_dict, sort_keys=True)
    return f"{result.disposition.value} {hashlib.sha256(text.encode()).hexdigest()[:16]}"

products = default_registry().enabled_product_ids()
print(json.dumps({
    "file": policyextract.__file__,
    "version": policyextract.__version__,
    "cache_version": CACHE_VERSION,
    "contract_fingerprint": extraction_contract_fingerprint(),
    "carrier_hints_digest": static_carrier_hints_digest(),
    "products": {product: product_module_identity(product) for product in products},
    "fixture_results": {name: fixture_result(name) for name in REPLAY_FIXTURE_NAMES},
}, sort_keys=True))
"""

# Runs the demo with every socket call refused, so a network attempt fails loudly.
DEMO = """
import socket

def _refuse(*args, **kwargs):
    raise RuntimeError("the demo tried to open a network connection")

socket.socket.connect = _refuse
socket.socket.connect_ex = _refuse
socket.create_connection = _refuse
socket.getaddrinfo = _refuse

from policyextract.testing import demo_extraction
print(demo_extraction())
"""

# The wheel's dependencies and their installed versions, on one line.
VERSIONS = """
from importlib.metadata import version
print(", ".join(f"{name} {version(name)}" for name in ("pypdf", "filelock", "google-genai")))
"""


class CheckFailed(Exception):
    pass


def _wheel_package_files(names: list[str]) -> list[str]:
    return [name for name in names if not name.split("/", 1)[0].endswith(".dist-info")]


def wheel_problems(names: list[str], source_files: list[str]) -> list[str]:
    """What is wrong with a wheel whose archive holds ``names``; empty when nothing is.

    ``source_files`` are the files of ``policyextract/`` that must ship, as
    ``library_source_files()`` lists them.
    """
    problems: list[str] = []
    for name in names:
        parts = name.split("/")
        if "__pycache__" in parts or name.endswith((".pyc", ".pyo")):
            problems.append(f"bytecode or cache in the wheel: {name}")
        if parts[-1] in FORBIDDEN_WHEEL_FILE_NAMES:
            problems.append(f"repository-only file in the wheel: {name}")
    package_files = set(_wheel_package_files(names))
    expected = set(source_files)
    problems.extend(f"missing from the wheel: {name}" for name in sorted(expected - package_files))
    problems.extend(
        f"not a file of policyextract/: {name}" for name in sorted(package_files - expected)
    )
    required = set(REQUIRED_WHEEL_FILES)
    required.update(
        name
        for name in source_files
        if name.startswith("policyextract/products/") and name.endswith("/VERSION")
    )
    required.update(
        name for name in source_files if name.startswith("policyextract/testing/fixtures/")
    )
    problems.extend(
        f"required file missing from the wheel: {name}" for name in sorted(required - package_files)
    )
    if not any(name.startswith("policyextract/testing/fixtures/") for name in package_files):
        problems.append("no testing fixtures in the wheel")
    if not any(name.endswith("/VERSION") for name in package_files):
        problems.append("no product VERSION files in the wheel")
    dist_info_names = [name for name in names if name not in package_files]
    if not any(name.endswith(".dist-info/licenses/LICENSE") for name in dist_info_names):
        problems.append("no LICENSE in the wheel's metadata")
    return problems


def check_wheel_contents(wheel: Path) -> int:
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
    problems = wheel_problems(names, library_source_files())
    if problems:
        raise CheckFailed("wheel contents:\n  " + "\n  ".join(problems))
    return len(_wheel_package_files(names))


def _venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def isolated_environment(pythonpath: Path | None = None) -> dict[str, str]:
    """The caller's environment without anything that would reach the repository."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONSAFEPATH"}
    }
    env["PYTHONNOUSERSITE"] = "1"
    if pythonpath is not None:
        env["PYTHONPATH"] = str(pythonpath)
    return env


def _run(argv: list[str], *, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, check=False)


UNCONSTRAINED_FLAG = "--unconstrained"


def install_command(python: Path, wheel: Path, *, constrained: bool = True) -> list[str]:
    """The pip command that installs the wheel, its ``gemini`` extra and pytest."""
    constraints = ["-c", str(LOCK_FILE)] if constrained else []
    return [
        str(python),
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--quiet",
        *constraints,
        f"policyextract[gemini] @ {wheel.as_uri()}",
        "pytest",
    ]


def create_environment(wheel: Path, *, constrained: bool = True) -> Path:
    remove_tree(VENV_DIR)
    venv.EnvBuilder(with_pip=True, clear=True).create(VENV_DIR)
    python = _venv_python(VENV_DIR)
    completed = _run(
        install_command(python, wheel, constrained=constrained),
        cwd=VENV_DIR,
        env=isolated_environment(),
    )
    if completed.returncode != 0:
        raise CheckFailed(f"pip install failed:\n{completed.stdout}{completed.stderr}")
    return python


def probe(python: Path, *, source_root: Path | None = None) -> dict:
    completed = _run(
        [str(python), "-P", "-c", PROBE],
        cwd=VENV_DIR,
        env=isolated_environment(source_root),
    )
    if completed.returncode != 0:
        raise CheckFailed(f"probe failed:\n{completed.stdout}{completed.stderr}")
    return json.loads(completed.stdout.strip().splitlines()[-1])


def _is_within(path: str, folder: Path) -> bool:
    return Path(path).resolve().is_relative_to(folder.resolve())


def compare_with_source(python: Path) -> dict:
    installed = probe(python)
    source = probe(python, source_root=REPO_ROOT)
    if not _is_within(installed["file"], VENV_DIR):
        raise CheckFailed(f"the venv imported policyextract from {installed['file']}")
    if not _is_within(source["file"], REPO_ROOT / "policyextract"):
        raise CheckFailed(f"the source probe imported policyextract from {source['file']}")
    installed_values = {key: value for key, value in installed.items() if key != "file"}
    source_values = {key: value for key, value in source.items() if key != "file"}
    if installed_values != source_values:
        raise CheckFailed(
            "the installed wheel and the source tree disagree:\n"
            f"  installed: {json.dumps(installed_values, sort_keys=True)}\n"
            f"  source:    {json.dumps(source_values, sort_keys=True)}"
        )
    return installed_values


def copy_tests() -> Path:
    remove_tree(TESTS_DIR)
    package = TESTS_DIR / "tests"
    package.mkdir(parents=True)
    (package / "__init__.py").write_bytes(b"")
    # Stops pytest's search for a configuration file at this folder, so the
    # repository's pytest.ini and conftest files play no part.
    (TESTS_DIR / "pytest.ini").write_bytes(b"[pytest]\n")
    shutil.copytree(
        REPO_ROOT / "tests" / "library",
        package / "library",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )
    return TESTS_DIR


def run_tests(python: Path, pytest_args: list[str]) -> None:
    completed = subprocess.run(
        [str(python), "-P", "-m", "pytest", "tests/library", "-q", "-p", "no:cacheprovider"]
        + pytest_args,
        cwd=TESTS_DIR,
        env=isolated_environment(),
        check=False,
    )
    if completed.returncode != 0:
        raise CheckFailed(f"the isolated library tests failed (exit {completed.returncode})")


def run_demo(python: Path) -> str:
    completed = _run([str(python), "-P", "-c", DEMO], cwd=VENV_DIR, env=isolated_environment())
    if completed.returncode != 0:
        raise CheckFailed(f"demo_extraction failed:\n{completed.stdout}{completed.stderr}")
    line = completed.stdout.strip().splitlines()[-1] if completed.stdout.strip() else ""
    if not line.startswith(DEMO_PREFIX):
        raise CheckFailed(f"demo_extraction printed {line!r}, expected {DEMO_PREFIX}...")
    return line


def installed_versions(python: Path) -> str:
    """The installed versions of the wheel's dependencies, for the log."""
    completed = _run([str(python), "-P", "-c", VERSIONS], cwd=VENV_DIR, env=isolated_environment())
    if completed.returncode != 0:
        raise CheckFailed(f"version probe failed:\n{completed.stdout}{completed.stderr}")
    return completed.stdout.strip()


def main(argv: list[str] | None = None) -> int:
    pytest_args = list(sys.argv[1:] if argv is None else argv)
    constrained = UNCONSTRAINED_FLAG not in pytest_args
    pytest_args = [arg for arg in pytest_args if arg != UNCONSTRAINED_FLAG]
    try:
        wheel = build_library()
        shipped = check_wheel_contents(wheel)
        print(f"wheel: {wheel.name}, {shipped} package files, contents OK", flush=True)
        python = create_environment(wheel, constrained=constrained)
        source = "requirements.lock" if constrained else "the newest allowed versions"
        print(f"dependencies ({source}): {installed_versions(python)}", flush=True)
        values = compare_with_source(python)
        print(
            f"installed wheel matches the source tree: {json.dumps(values, sort_keys=True)}",
            flush=True,
        )
        copy_tests()
        run_tests(python, pytest_args)
        print(run_demo(python), flush=True)
    except (CheckFailed, subprocess.CalledProcessError) as exc:
        print(f"library isolated check: FAILED: {exc}", file=sys.stderr)
        return 1
    print("library isolated check: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
