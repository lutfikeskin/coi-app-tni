"""A product package never imports another product package.

Milestone 3d, Phase 2: a product module may import the shared library (catalog,
prompting, validation, the registry and ``products.product_profiles``) and its own
package, never another product. The check is static, with the AST helpers of
``tests/library/test_import_boundary.py``, and sees every spelling the library uses:

* ``import policyextract.products.<other>...`` and ``from policyextract.products.<other>
  import x``;
* ``from policyextract.products import <other>``;
* relative imports that climb out of the package (``from ..<other> import x``,
  ``from .. import <other>``, ``from ...products.<other> import x``);
* a literal module name passed to ``importlib.import_module``, ``__import__``,
  ``importlib.util.find_spec`` or ``pkgutil.resolve_name`` (a relative literal
  resolved against a literal package argument, or against the module's own package);
* a hook reference string (``'policyextract.products.<other>.module:attribute'``),
  which the registry resolves to an import.

A product package is a directory under ``policyextract/products/`` holding a file
outside ``__pycache__`` (``package_contract.discover_product_packages``), with or
without an ``__init__.py``: Python imports a directory without one as a namespace
package, so it is checked too (Milestone 3d Phase 4; the package contract refuses
the missing ``__init__.py`` itself). The negative probe writes a throwaway
``products`` tree under ``tmp_path`` and checks that each spelling is reported.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from tests.library.test_import_boundary import (
    _dotted,
    _import_aliases,
    _package_sources,
    _write_package,
)
from tests.products.package_contract import discover_product_packages

REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCTS_DIR = REPO_ROOT / "policyextract" / "products"
PRODUCTS_PACKAGE = "policyextract.products"

_LITERAL_IMPORT_FUNCTIONS = frozenset(
    {
        "__import__",
        "builtins.__import__",
        "importlib.__import__",
        "importlib.import_module",
        "importlib.util.find_spec",
        "importlib.util.resolve_name",
        "pkgutil.resolve_name",
    }
)
_HOOK_REFERENCE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*):[A-Za-z_][A-Za-z0-9_]*$")


def product_packages(products_dir: Path) -> tuple[str, ...]:
    return discover_product_packages(products_dir)


def _module_parts(path: Path, products_dir: Path, products_package: str) -> tuple[str, ...]:
    parts = path.relative_to(products_dir).with_suffix("").parts
    return (*products_package.split("."), *parts)


def _resolve_relative(name: str, level: int, package: tuple[str, ...]) -> str | None:
    """``name`` imported ``level`` dots up from ``package``; None if it climbs out."""
    if level - 1 > len(package):
        return None
    base = package[: len(package) - (level - 1)]
    return ".".join((*base, name)) if name else ".".join(base)


def _literal(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _imported_names(tree: ast.AST, package: tuple[str, ...]) -> list[tuple[int, str]]:
    """Every module name the file imports, statically or by a literal name."""
    aliases = _import_aliases(tree)
    names: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = _resolve_relative(node.module or "", node.level, package)
                if base is None:
                    names.append((node.lineno, "." * node.level + (node.module or "")))
                    continue
            else:
                base = node.module or ""
            names.append((node.lineno, base))
            # ``from pkg import name`` may import the submodule ``pkg.name``.
            names.extend((node.lineno, f"{base}.{alias.name}") for alias in node.names)
        elif isinstance(node, ast.Call):
            function = _dotted(node.func, aliases)
            if function not in _LITERAL_IMPORT_FUNCTIONS:
                continue
            target = _literal(node.args[0]) if node.args else None
            if target is None:
                continue
            if target.startswith("."):
                level = len(target) - len(target.lstrip("."))
                anchor = _literal(node.args[1]) if len(node.args) > 1 else None
                anchor_parts = tuple(anchor.split(".")) if anchor else package
                resolved = _resolve_relative(target.lstrip("."), level, anchor_parts)
                target = resolved or target
            names.append((node.lineno, target.partition(":")[0]))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            match = _HOOK_REFERENCE.match(node.value)
            if match:
                names.append((node.lineno, match.group(1)))
    return names


def cross_product_imports(
    products_dir: Path = PRODUCTS_DIR,
    products_package: str = PRODUCTS_PACKAGE,
) -> list[str]:
    """``path:line: <product> imports <module of another product>`` for each one found."""
    products = product_packages(products_dir)
    problems: list[str] = []
    for product in products:
        for path in _package_sources(products_dir / product):
            # The last part is the module name, or ``__init__`` for a package init;
            # either way the rest is the package a relative import starts from.
            package = _module_parts(path, products_dir, products_package)[:-1]
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            relative = path.relative_to(products_dir).as_posix()
            for line, name in _imported_names(tree, package):
                if name.startswith("."):
                    problems.append(f"{relative}:{line}: {product} climbs out with {name}")
                    continue
                prefix = f"{products_package}."
                if not name.startswith(prefix):
                    continue
                target = name[len(prefix) :].split(".")[0]
                if target in products and target != product:
                    problems.append(f"{relative}:{line}: {product} imports {name}")
    return problems


def test_the_product_packages_are_the_registered_products_and_the_legacy_stubs():
    from policyextract.products.product_profiles import registered_product_types

    assert product_packages(PRODUCTS_DIR) == (
        "commercial_auto",
        "general_liability",
        "legacy_stubs",
        "personal_auto",
    )
    assert set(registered_product_types()) < set(product_packages(PRODUCTS_DIR))


def test_no_product_package_imports_another_product_package():
    assert cross_product_imports() == []


def test_the_check_reads_every_product_module():
    # An emptied package cannot pass by having no files.
    sources = {
        path.relative_to(PRODUCTS_DIR).as_posix()
        for product in product_packages(PRODUCTS_DIR)
        for path in _package_sources(PRODUCTS_DIR / product)
    }
    assert {
        "commercial_auto/profile.py",
        "commercial_auto/manifest.py",
        "general_liability/profile.py",
        "general_liability/manifest.py",
        "personal_auto/profile.py",
        "personal_auto/prompts.py",
        "personal_auto/schema.py",
        "personal_auto/validators.py",
        "personal_auto/manifest.py",
        "legacy_stubs/manifest.py",
    } <= sources


# --- negative probe ------------------------------------------------------------------

_CLEAN_ALPHA = {
    "probe_lib/__init__.py": '"""Probe library."""\n',
    "probe_lib/products/__init__.py": '"""Probe products."""\n',
    "probe_lib/products/registry_glue.py": "from .alpha import profile\n",
    "probe_lib/products/alpha/__init__.py": '"""Alpha."""\n',
    "probe_lib/products/alpha/profile.py": (
        "import importlib\n"
        "from policyextract.prompting.prompts import FullPolicyPromptSpec\n"
        "from probe_lib.products import registry_glue\n"
        "from probe_lib.products.alpha import schema\n"
        "from . import schema as same_product\n"
        "from .schema import SCHEMA\n"
        "HOOK = 'probe_lib.products.alpha.validators:validate'\n"
        "def lazy():\n"
        "    return importlib.import_module('probe_lib.products.alpha.schema')\n"
    ),
    "probe_lib/products/alpha/schema.py": "SCHEMA = {}\n",
    "probe_lib/products/beta/__init__.py": '"""Beta."""\n',
    "probe_lib/products/beta/schema.py": "SCHEMA = {}\n",
}

_CROSS_PRODUCT_SPELLINGS = {
    "absolute import": "import probe_lib.products.beta.schema\n",
    "absolute from-import": "from probe_lib.products.beta.schema import SCHEMA\n",
    "from the products package": "from probe_lib.products import beta\n",
    "relative from the parent": "from ..beta import schema\n",
    "relative module from the parent": "from ..beta.schema import SCHEMA\n",
    "relative name from the parent": "from .. import beta\n",
    "relative from the grandparent": "from ...products.beta import schema\n",
    "importlib literal": (
        "import importlib\nimportlib.import_module('probe_lib.products.beta.schema')\n"
    ),
    "importlib relative literal": (
        "import importlib\nimportlib.import_module('..beta.schema', 'probe_lib.products.alpha')\n"
    ),
    "__import__ literal": "__import__('probe_lib.products.beta')\n",
    "find_spec literal": (
        "from importlib.util import find_spec\nfind_spec('probe_lib.products.beta.schema')\n"
    ),
    "aliased importlib": "import importlib as il\nil.import_module('probe_lib.products.beta')\n",
    "hook reference": "VALIDATOR = 'probe_lib.products.beta.validators:validate'\n",
    "lazy import in a function": (
        "def later():\n    from probe_lib.products.beta import schema\n    return schema\n"
    ),
}


def _probe(tmp_path: Path, extra: dict[str, str] | None = None) -> list[str]:
    _write_package(tmp_path, {**_CLEAN_ALPHA, **(extra or {})})
    return cross_product_imports(tmp_path / "probe_lib" / "products", "probe_lib.products")


def test_clean_probe_has_no_cross_product_import(tmp_path: Path):
    assert _probe(tmp_path) == []


@pytest.mark.parametrize("spelling", sorted(_CROSS_PRODUCT_SPELLINGS))
def test_each_cross_product_spelling_is_detected(tmp_path: Path, spelling: str):
    source = _CROSS_PRODUCT_SPELLINGS[spelling]
    problems = _probe(tmp_path, {"probe_lib/products/alpha/leak.py": source})
    assert problems, spelling
    assert all(problem.startswith("alpha/leak.py:") for problem in problems), problems
    assert any("alpha imports probe_lib.products.beta" in problem for problem in problems), problems


def test_a_leak_in_a_package_init_is_detected(tmp_path: Path):
    leak = {"probe_lib/products/beta/__init__.py": "from ..alpha import schema\n"}
    problems = _probe(tmp_path, leak)
    assert "beta/__init__.py:1: beta imports probe_lib.products.alpha" in problems, problems


def test_a_relative_import_that_climbs_out_of_the_tree_is_reported(tmp_path: Path):
    problems = _probe(tmp_path, {"probe_lib/products/alpha/leak.py": "from ..... import x\n"})
    assert problems and "climbs out" in problems[0], problems


def test_a_product_directory_without_an_init_is_still_checked(tmp_path: Path):
    # Python imports it as a namespace package, so it must not escape the check.
    files = {
        relative: source
        for relative, source in _CLEAN_ALPHA.items()
        if relative != "probe_lib/products/beta/__init__.py"
    }
    files["probe_lib/products/beta/leak.py"] = "from ..alpha import schema\n"
    files["probe_lib/products/alpha/leak.py"] = "from ..beta import schema\n"
    _write_package(tmp_path, files)
    products = tmp_path / "probe_lib" / "products"
    assert not (products / "beta" / "__init__.py").exists()
    assert product_packages(products) == ("alpha", "beta")
    problems = cross_product_imports(products, "probe_lib.products")
    assert "beta/leak.py:1: beta imports probe_lib.products.alpha" in problems, problems
    assert "alpha/leak.py:1: alpha imports probe_lib.products.beta" in problems, problems
