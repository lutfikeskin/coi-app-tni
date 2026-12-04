"""Which library tests need the application, for the isolated library check.

``scripts/check_library_isolated.py`` installs the built wheel into a fresh virtual
environment, copies ``tests/library/`` outside the repository and runs it there,
so ``policyextract`` is the installed copy and the application (``core``,
``modules``, ...) and the repository's files are absent. Tests that need them are
skipped there, never deleted:

* ``APP_MODULES``: test modules that import the application, or a module that
  does, when they are imported. ``conftest.py`` skips each as a whole.
* ``needs_app``: the marker for one test in any other module that imports the
  application inside its body or reads a file of the repository checkout.

In the repository checkout nothing is skipped. ``test_isolation_markers.py`` keeps
the list and the markers in step with the imports.
"""

from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]

# The application package is beside tests/ in a checkout, and absent in the copy
# the isolated check runs.
APP_AVAILABLE = (REPO_ROOT / "core" / "__init__.py").is_file()

NEEDS_APP_MARKER = "needs_app"
NEEDS_APP_REASON = (
    "needs the application or the repository checkout; "
    "the isolated library check runs against the installed wheel alone"
)

APP_MODULES = frozenset(
    {
        "test_gemini_rows.py",
        "test_knowledge_pins.py",
        "test_pipeline_replay.py",
        "test_pipeline_rows.py",
        "test_public_api.py",
        "test_runner_without_app.py",
        "test_testing_helpers.py",
    }
)

# First-party application packages, the application's third-party dependencies
# that the library does not install, and test-only dependencies from
# requirements-dev.txt that the isolated virtual environment does not install.
APP_IMPORT_ROOTS = frozenset(
    {
        "alembic",
        "celery",
        "core",
        "fastapi",
        "integrations",
        "jsonschema",
        "loguru",
        "modules",
        "reporting",
        "scripts",
        "sqlalchemy",
        "utils",
        "web",
        "worker",
    }
)
