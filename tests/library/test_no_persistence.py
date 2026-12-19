"""The ``policyextract`` library holds no database persistence.

Milestone 3b of the extraction library ExecPlan moved the pipeline behind the host
hooks: runs, steps and events go through a ``RunObserver``, and the application's
``DatabaseRunObserver`` (``modules/extraction/host_hooks.py``) owns the session. This
static check scans the source text of every ``.py`` file in the package, comments and
docstrings included, so that no database session, transaction call or SQLAlchemy name
comes back into the library. The probes below show that the scan finds each pattern.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import policyextract

# (label, pattern) pairs; each is searched in the raw source text of every file.
PERSISTENCE_PATTERNS = (
    ("session", re.compile(r"session", re.IGNORECASE)),
    (".rollback(", re.compile(r"\.rollback\(")),
    (".commit(", re.compile(r"\.commit\(")),
    ("sqlalchemy", re.compile(r"sqlalchemy", re.IGNORECASE)),
)


def _package_sources(package_dir: Path) -> list[Path]:
    return sorted(
        path
        for path in package_dir.rglob("*.py")
        if "__pycache__" not in path.relative_to(package_dir).parts
    )


def _persistence_problems(package_dir: Path) -> list[str]:
    problems: list[str] = []
    for path in _package_sources(package_dir):
        label = path.relative_to(package_dir.parent).as_posix()
        source = path.read_text(encoding="utf-8")
        for number, line in enumerate(source.splitlines(), start=1):
            for name, pattern in PERSISTENCE_PATTERNS:
                if pattern.search(line):
                    problems.append(f"{label}:{number}: {name}")
    return problems


def test_library_source_holds_no_database_persistence() -> None:
    package_dir = Path(policyextract.__file__).resolve().parent
    sources = _package_sources(package_dir)
    # The scan covers the moved pipeline, not only the Milestone 2 knowledge.
    relative = {path.relative_to(package_dir).as_posix() for path in sources}
    assert {
        "pipeline/runner.py",
        "pipeline/extraction_outcomes.py",
        "pipeline/cache_version.py",
        "routing.py",
        "prompting/knowledge_base.py",
        "validation/result.py",
        "products/product_profiles.py",
    } <= relative, sorted(relative)

    problems = _persistence_problems(package_dir)

    assert not problems, "\n".join(problems)


@pytest.mark.parametrize(
    ("module_source", "expected"),
    [
        ("def run(session):\n    return session\n", "session"),
        ("SESSION_FACTORY = None\n", "session"),
        ("# the observer owns the Session\n", "session"),
        ("def fail(db):\n    db.rollback()\n", ".rollback("),
        ("def save(db):\n    db.commit()\n", ".commit("),
        ("from sqlalchemy.orm import Session\n", "sqlalchemy"),
        ('ENGINE = "SQLAlchemy"\n', "sqlalchemy"),
    ],
    ids=[
        "parameter",
        "upper-case-name",
        "comment",
        "rollback",
        "commit",
        "import",
        "string",
    ],
)
def test_persistence_scan_detects_each_pattern(
    tmp_path: Path, module_source: str, expected: str
) -> None:
    package = tmp_path / "persistence_probe"
    (package / "nested").mkdir(parents=True)
    (package / "__init__.py").write_text('"""Throwaway probe package."""\n', encoding="utf-8")
    (package / "nested" / "__init__.py").write_text("", encoding="utf-8")
    (package / "nested" / "leaky.py").write_text(module_source, encoding="utf-8")

    problems = _persistence_problems(package)

    assert any(problem.endswith(f": {expected}") for problem in problems), problems
    assert all(problem.startswith("persistence_probe/nested/leaky.py:") for problem in problems)


def test_persistence_scan_accepts_a_clean_probe(tmp_path: Path) -> None:
    package = tmp_path / "persistence_probe"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "clean.py").write_text(
        "def finish(observer, handle):\n"
        "    observer.run_finished(handle, 'success', usage={}, summary={})\n"
        "COMMITTED = 'committed'\n",
        encoding="utf-8",
    )

    assert _persistence_problems(package) == []
