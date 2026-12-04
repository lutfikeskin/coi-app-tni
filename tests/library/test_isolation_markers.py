"""The isolated library check skips exactly the tests that need the application.

``scripts/check_library_isolated.py`` runs these tests against the installed wheel,
where the application is absent (``tests/library/_isolation.py``). A test module
that imports the application when it is imported must be in ``APP_MODULES``; a
test elsewhere that imports it in its body must carry ``needs_app``. These static
checks catch a missing entry in the repository run, before the isolated run fails
on it, and keep the list from skipping modules that do not need the skip.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.library._isolation import APP_IMPORT_ROOTS, APP_MODULES, HERE, NEEDS_APP_MARKER


def _test_modules() -> list[Path]:
    return sorted(HERE.glob("test_*.py"))


def _imported_names(nodes) -> set[str]:
    names: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def _needs_the_app(name: str) -> bool:
    parts = name.split(".")
    if parts[0] in APP_IMPORT_ROOTS:
        return True
    # Another test module of this folder that cannot be imported without the app.
    return parts[:2] == ["tests", "library"] and f"{parts[-1]}.py" in APP_MODULES


def _top_level_imports(path: Path) -> set[str]:
    return _imported_names(ast.parse(path.read_text(encoding="utf-8")).body)


def _is_needs_app_marker(node: ast.expr) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == NEEDS_APP_MARKER


def _module_is_marked(tree: ast.Module) -> bool:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "pytestmark" for target in node.targets
        ):
            values = node.value.elts if isinstance(node.value, ast.List) else [node.value]
            if any(_is_needs_app_marker(value) for value in values):
                return True
    return False


def test_every_listed_module_exists() -> None:
    present = {path.name for path in _test_modules()}
    assert sorted(APP_MODULES - present) == []


@pytest.mark.parametrize("name", sorted(APP_MODULES))
def test_every_listed_module_imports_the_app_when_imported(name: str) -> None:
    imports = _top_level_imports(HERE / name)
    assert any(_needs_the_app(module) for module in imports), (name, sorted(imports))


def test_no_other_module_imports_the_app_when_imported() -> None:
    problems = {
        path.name: sorted(name for name in _top_level_imports(path) if _needs_the_app(name))
        for path in _test_modules()
        if path.name not in APP_MODULES
    }
    assert {name: found for name, found in problems.items() if found} == {}


def test_every_test_that_imports_the_app_in_its_body_is_marked() -> None:
    unmarked = []
    for path in _test_modules():
        if path.name in APP_MODULES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if _module_is_marked(tree):
            continue
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef) or not node.name.startswith("test_"):
                continue
            imports = _imported_names(ast.walk(node))
            if not any(_needs_the_app(name) for name in imports):
                continue
            marked = any(
                _is_needs_app_marker(
                    decorator.func if isinstance(decorator, ast.Call) else decorator
                )
                for decorator in node.decorator_list
            )
            if not marked:
                unmarked.append(f"{path.name}::{node.name}")
    assert unmarked == []


def test_the_scan_finds_an_unmarked_app_import(tmp_path: Path) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import pytest\n\n"
        "def test_a():\n    from core.database import Base\n\n"
        "@pytest.mark.needs_app\ndef test_b():\n    from modules.extraction import pipeline\n\n"
        "def test_c():\n    from policyextract import api\n",
        encoding="utf-8",
    )
    tree = ast.parse(probe.read_text(encoding="utf-8"))
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    needing = {
        name
        for name, node in functions.items()
        if any(map(_needs_the_app, _imported_names(ast.walk(node))))
    }
    marked = {
        name
        for name, node in functions.items()
        if any(_is_needs_app_marker(decorator) for decorator in node.decorator_list)
    }
    assert needing == {"test_a", "test_b"}
    assert marked == {"test_b"}
    assert _needs_the_app("tests.library.test_pipeline_replay")
    assert not _needs_the_app("tests.library.support")
    assert _needs_the_app("jsonschema")
    assert not _needs_the_app("policyextract.testing")
