"""The ``policyextract`` library must never import the application or its infrastructure.

Each check runs in a fresh interpreter so modules the test process already
imported cannot hide a stray import. The guard script blocks forbidden
top-level names through a ``sys.meta_path`` finder, imports the package, and
imports every submodule found by ``pkgutil.walk_packages``. New library
modules are covered automatically, so later milestones need no change here.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

FORBIDDEN_TOP_LEVEL = (
    "core",
    "modules",
    "web",
    "worker",
    "integrations",
    "utils",
    "scripts",
    "sqlalchemy",
    "alembic",
    "fastapi",
    "celery",
    "loguru",
    "redis",
    "boto3",
    "fitz",
    "pymupdf",
)

# Run as ``python -c GUARD_SCRIPT <package> <forbidden,names> [extra sys.path entries...]``.
# Exit 0 means every module imported cleanly; exit 1 means a forbidden import
# happened (the output names it and the module being imported); exit 2 means
# the interpreter was not clean before the guard was installed.
GUARD_SCRIPT = textwrap.dedent(
    """
    import importlib
    import importlib.abc
    import pkgutil
    import sys

    package_name = sys.argv[1]
    forbidden = frozenset(sys.argv[2].split(","))
    for extra_path in reversed(sys.argv[3:]):
        sys.path.insert(0, extra_path)

    preloaded = sorted(m for m in sys.modules if m.partition(".")[0] in forbidden)
    if preloaded:
        print("forbidden modules loaded before the guard: " + ", ".join(preloaded))
        sys.exit(2)

    current = [package_name]
    violations = []


    class ForbiddenImportFinder(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path=None, target=None):
            top_level = fullname.partition(".")[0]
            if top_level in forbidden:
                message = "forbidden import: " + top_level
                violations.append(message + " (while importing " + current[0] + ")")
                raise ImportError(message, name=fullname)
            return None


    sys.meta_path.insert(0, ForbiddenImportFinder())


    def is_missing_optional_dependency(module_name, error):
        if not module_name.startswith(package_name + ".providers."):
            return False
        if type(error) is not ModuleNotFoundError or not error.name:
            return False
        missing_top_level = error.name.partition(".")[0]
        return missing_top_level not in forbidden and missing_top_level != package_name


    def import_checked(module_name):
        current[0] = module_name
        try:
            return importlib.import_module(module_name)
        except ImportError as error:
            if not violations and is_missing_optional_dependency(module_name, error):
                print("skipped " + module_name + " (missing optional dependency " + error.name + ")")
                return None
            if not violations:
                raise
        return None


    imported = [package_name]
    package = import_checked(package_name)
    if package is not None and not violations:
        walker = pkgutil.walk_packages(
            package.__path__, prefix=package_name + ".", onerror=lambda name: None
        )
        for module_info in walker:
            if import_checked(module_info.name) is not None:
                imported.append(module_info.name)
            if violations:
                break

    if violations:
        print("\\n".join(violations))
        sys.exit(1)
    print("imported " + str(len(imported)) + " module(s): " + ", ".join(imported))
    """
)


def _run_import_guard(package_name: str, *extra_paths: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-c",
            GUARD_SCRIPT,
            package_name,
            ",".join(FORBIDDEN_TOP_LEVEL),
            *(str(path) for path in extra_paths),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _output(result: subprocess.CompletedProcess[str]) -> str:
    return f"exit code {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"


def test_library_imports_without_application_modules() -> None:
    result = _run_import_guard("policyextract")

    assert result.returncode == 0, _output(result)
    assert "imported " in result.stdout, _output(result)


@pytest.mark.parametrize(
    ("module_source", "forbidden_name"),
    [
        ("import sqlalchemy\n", "sqlalchemy"),
        ("from core import document_taxonomy\n", "core"),
        ("try:\n    import loguru\nexcept ImportError:\n    loguru = None\n", "loguru"),
    ],
    ids=["third-party", "application", "swallowed"],
)
def test_import_boundary_detects_forbidden_import(
    tmp_path: Path, module_source: str, forbidden_name: str
) -> None:
    package_dir = tmp_path / "boundary_probe"
    (package_dir / "nested").mkdir(parents=True)
    (package_dir / "__init__.py").write_text('"""Throwaway probe package."""\n', encoding="utf-8")
    (package_dir / "clean.py").write_text("import json\n", encoding="utf-8")
    (package_dir / "nested" / "__init__.py").write_text("", encoding="utf-8")
    (package_dir / "nested" / "leaky.py").write_text(module_source, encoding="utf-8")

    result = _run_import_guard("boundary_probe", tmp_path)

    assert result.returncode == 1, _output(result)
    expected = f"forbidden import: {forbidden_name} (while importing boundary_probe.nested.leaky)"
    assert expected in result.stdout, _output(result)
