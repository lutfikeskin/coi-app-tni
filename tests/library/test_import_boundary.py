"""The ``policyextract`` library must never import the application or its infrastructure.

Two checks share ``FORBIDDEN_TOP_LEVEL``:

* A runtime guard runs in a fresh interpreter, so modules the test process already
  imported cannot hide a stray import. It blocks forbidden top-level names through a
  ``sys.meta_path`` finder, imports the package and every submodule found by
  ``pkgutil.walk_packages``, and fails if that walk missed any ``.py`` file on disk.
  Only this check sees leaks that come in through third-party code.
* A static pass parses every ``.py`` file of the package with ``ast``. It sees imports
  that only run when a function is called, ``TYPE_CHECKING`` blocks and PEP 562
  ``__getattr__``.

The static checks that guard against the regressions a pure code move can plausibly
bring are: a forbidden import at any depth; a dynamic import (``import_module``,
``__import__``, ``find_spec``, ``resolve_name``) of a literal forbidden name; a dynamic
import by computed name; and a relative import, or a relative literal name, that climbs
out of the package. A relative literal name whose package argument is a literal naming
a forbidden package, such as ``import_module('.x', 'core')``, is flagged too.

The import-system tampering checks are best-effort and known not to catch every
variant. They flag the common spellings of ``exec``/``eval``, ``getattr`` lookups of
import functions, changes to ``sys.path``/``sys.meta_path``/``sys.modules``, and code
loaded by file path or with ``runpy``. They miss, for example, an aliased ``sys.path``
(``p = sys.path`` then ``p.insert(...)``) and a relative name anchored on a computed
package (``import_module('.x', base)``). The runtime guard still catches any of these
that import a forbidden name while the module itself is being imported.

A third, static check reuses the AST helpers: library modules outside
``policyextract/providers/`` may not import a network module (``NETWORK_MODULES``) at
any depth, nor name one in a literal dynamic import.

New library modules are covered automatically, so later milestones need no change here.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import shutil
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
LIBRARY_PACKAGE = "policyextract"

FORBIDDEN_TOP_LEVEL = (
    # First-party top-level names; test_forbidden_list_covers_first_party_names keeps
    # this part complete. "alembic" is also the third-party migration tool.
    "alembic",
    "core",
    "integrations",
    "modules",
    "reporting",
    "scripts",
    "tests",
    "utils",
    "web",
    "worker",
    # Infrastructure the library must not depend on.
    "sqlalchemy",
    "fastapi",
    "celery",
    "loguru",
    "redis",
    "boto3",
    "fitz",
    "pymupdf",
    # Test-only (requirements-dev.txt); the wheel does not install it.
    "jsonschema",
)

# Paths relative to the package's parent directory, e.g. "policyextract/x.py".
# Put each entry on its own line with an inline reason, for example
#     "policyextract/registry.py",  # reason: loads product modules named in config
# and say in the pull request that adds it why a static import does not work.
#
# Files allowed to import by computed name or to run source text. Empty on purpose.
COMPUTED_IMPORT_ALLOWLIST: frozenset[str] = frozenset()
# Files allowed to change sys.path / sys.meta_path / sys.modules, load code by file
# path, or use runpy. Empty on purpose.
IMPORT_SYSTEM_ALLOWLIST: frozenset[str] = frozenset()

# Run as ``python -P -c GUARD_SCRIPT <package> <forbidden,names> [sys.path entries...]``.
# Exit 0: every module imported cleanly. Exit 1: a forbidden import happened (the
# output names it and the module being imported). Exit 2: the interpreter was not
# clean before the guard was installed. Exit 3: the walk did not cover every .py
# file in the package, or a directory lacks __init__.py.
GUARD_SCRIPT = textwrap.dedent(
    """
    import importlib
    import importlib.abc
    import os
    import pathlib
    import pkgutil
    import sys

    package_name = sys.argv[1]
    forbidden = frozenset(sys.argv[2].split(","))

    cwd = os.path.normcase(os.path.abspath(os.getcwd()))
    cwd_entries = [
        entry
        for entry in sys.path
        if os.path.normcase(os.path.abspath(entry or os.curdir)) == cwd
    ]
    if cwd_entries:
        print("working directory is on sys.path: " + repr(cwd_entries))
        sys.exit(2)

    for extra_path in reversed(sys.argv[3:]):
        sys.path.insert(0, extra_path)

    preloaded = sorted(m for m in sys.modules if m.partition(".")[0] in forbidden)
    if preloaded:
        print("forbidden modules loaded before the guard: " + ", ".join(preloaded))
        sys.exit(2)

    current = [package_name]
    violations = []
    skipped = []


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
                skipped.append(module_name)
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

    package_file = getattr(package, "__file__", None)
    if package_file is None:
        print(package_name + " has no __init__.py")
        sys.exit(3)
    print("package file: " + os.path.realpath(package_file))

    root = pathlib.Path(package_file).resolve().parent
    expected = set()
    missing_init = set()
    for path in root.rglob("*.py"):
        relative = path.relative_to(root)
        if "__pycache__" in relative.parts:
            continue
        for directory in relative.parents:
            if not (root / directory / "__init__.py").is_file():
                missing_init.add(directory.as_posix())
        parts = relative.with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        expected.add(".".join((package_name,) + parts))


    def under_skipped(name):
        return any(name == s or name.startswith(s + ".") for s in skipped)


    imported_set = set(imported)
    problems = ["missing __init__.py: " + package_name + "/" + d for d in sorted(missing_init)]
    problems += [
        "not imported by the walk: " + name
        for name in sorted(expected - imported_set)
        if not under_skipped(name)
    ]
    problems += [
        "imported but not a .py file in the package: " + name
        for name in sorted(imported_set - expected)
    ]
    if problems:
        print("\\n".join(problems))
        sys.exit(3)
    print("imported " + str(len(imported)) + " module(s): " + ", ".join(imported))
    """
)


def _library_location() -> tuple[Path, Path]:
    """Return the ``__init__.py`` this process would import and its sys.path entry."""
    spec = importlib.util.find_spec(LIBRARY_PACKAGE)
    assert spec is not None, f"{LIBRARY_PACKAGE} is not importable from the test process"
    assert spec.origin and spec.submodule_search_locations, (
        f"{LIBRARY_PACKAGE} must be a regular package with an __init__.py, got {spec!r}"
    )
    init_file = Path(spec.origin).resolve()
    return init_file, init_file.parent.parent


def _run_import_guard(
    package_name: str, *search_paths: Path, cwd: Path
) -> subprocess.CompletedProcess[str]:
    # -P keeps the working directory off sys.path; cwd is a neutral empty directory.
    # PYTHONPATH is dropped: the search path is passed explicitly, and an inherited
    # relative entry such as "." would resolve to cwd.
    cwd.mkdir(parents=True, exist_ok=True)
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    return subprocess.run(
        [
            sys.executable,
            "-P",
            "-c",
            GUARD_SCRIPT,
            package_name,
            ",".join(FORBIDDEN_TOP_LEVEL),
            *(str(path) for path in search_paths),
        ],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _output(result: subprocess.CompletedProcess[str]) -> str:
    return f"exit code {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"


def _reported_package_file(result: subprocess.CompletedProcess[str]) -> Path:
    prefix = "package file: "
    lines = [line for line in result.stdout.splitlines() if line.startswith(prefix)]
    assert len(lines) == 1, _output(result)
    return Path(lines[0].removeprefix(prefix)).resolve()


def _write_package(root: Path, files: dict[str, str]) -> None:
    for relative, source in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")


# --- static pass -------------------------------------------------------------------

_IMPORT_FUNCTIONS = frozenset({"import_module", "__import__", "find_spec", "resolve_name"})
# Calls are matched on these fully qualified names (after resolving import aliases),
# so an unrelated helper or method named, say, resolve_name or find_spec is not flagged.
_QUALIFIED_IMPORT_FUNCTIONS = frozenset(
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
# Their second argument (or ``package=``) is the anchor for a relative name.
_PACKAGE_ARGUMENT_FUNCTIONS = frozenset({"import_module", "find_spec", "resolve_name"})
_CODE_LOADERS = frozenset(
    {
        "spec_from_file_location",
        "spec_from_loader",
        "SourceFileLoader",
        "SourcelessFileLoader",
        "ExtensionFileLoader",
        "zipimporter",
        "run_path",
        "run_module",
    }
)
_SOURCE_RUNNERS = frozenset({"exec", "eval", "builtins.exec", "builtins.eval"})
_IMPORT_STATE = frozenset(
    {"sys.path", "sys.meta_path", "sys.path_hooks", "sys.path_importer_cache", "sys.modules"}
)
_SENSITIVE_ATTRIBUTES = _IMPORT_FUNCTIONS | _CODE_LOADERS | {"exec", "eval"}


def _import_aliases(tree: ast.AST) -> dict[str, str]:
    """Map local names bound by any import in the file to dotted module paths."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return aliases


def _dotted(node: ast.AST, aliases: dict[str, str]) -> str | None:
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value, aliases)
        return f"{base}.{node.attr}" if base else node.attr
    return None


def _module_name_argument(call: ast.Call) -> ast.AST | None:
    if call.args:
        return call.args[0]
    for keyword in call.keywords:
        if keyword.arg == "name":
            return keyword.value
    return None


def _package_argument(call: ast.Call) -> ast.AST | None:
    """The ``package`` argument a relative name resolves against, if it is passed."""
    if len(call.args) >= 2:
        return call.args[1]
    for keyword in call.keywords:
        if keyword.arg == "package":
            return keyword.value
    return None


def _state_targets(node: ast.AST) -> Iterator[ast.AST]:
    if isinstance(node, ast.Assign):
        targets: list[ast.AST] = list(node.targets)
    elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        targets = [node.target]
    elif isinstance(node, ast.Delete):
        targets = list(node.targets)
    else:
        return
    while targets:
        target = targets.pop()
        if isinstance(target, (ast.Tuple, ast.List)):
            targets.extend(target.elts)
        elif isinstance(target, ast.Starred):
            targets.append(target.value)
        elif isinstance(target, ast.Subscript):
            yield target.value
        else:
            yield target


def _file_problems(
    path: Path,
    package_dir: Path,
    computed_allowlist: frozenset[str],
    system_allowlist: frozenset[str],
) -> Iterator[str]:
    relative = path.relative_to(package_dir.parent)
    label = relative.as_posix()
    package_name = package_dir.name
    # a/b/c.py and a/b/__init__.py both run inside package a.b: a relative import
    # may climb at most that many levels.
    package_depth = len(relative.with_suffix("").parts) - 1
    try:
        tree = ast.parse(path.read_bytes(), filename=str(path))
    except SyntaxError as error:
        yield f"{label}:{error.lineno}: cannot parse: {error.msg}"
        return
    aliases = _import_aliases(tree)

    for node in ast.walk(tree):
        where = f"{label}:{getattr(node, 'lineno', '?')}"
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.partition(".")[0] in FORBIDDEN_TOP_LEVEL:
                    yield f"{where}: forbidden import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            if node.level > package_depth:
                yield f"{where}: relative import climbs above {package_name} (level {node.level})"
            elif node.level == 0 and node.module:
                if node.module.partition(".")[0] in FORBIDDEN_TOP_LEVEL:
                    yield f"{where}: forbidden import: {node.module}"
                if node.module == "sys" and label not in system_allowlist:
                    for alias in node.names:
                        if f"sys.{alias.name}" in _IMPORT_STATE:
                            yield f"{where}: binds sys.{alias.name}, which changes import state"
        elif isinstance(node, ast.Call):
            qualified = _dotted(node.func, aliases) or ""
            last = qualified.rpartition(".")[2]
            if qualified in _QUALIFIED_IMPORT_FUNCTIONS:
                argument = _module_name_argument(node)
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                    target = argument.value.partition(":")[0]
                    dots = len(target) - len(target.lstrip("."))
                    anchor = (
                        _package_argument(node) if last in _PACKAGE_ARGUMENT_FUNCTIONS else None
                    )
                    if (
                        dots
                        and isinstance(anchor, ast.Constant)
                        and isinstance(anchor.value, str)
                        and anchor.value.partition(".")[0] in FORBIDDEN_TOP_LEVEL
                    ):
                        yield (
                            f"{where}: {qualified}() with relative name {target!r} "
                            f"in forbidden package {anchor.value!r}"
                        )
                    elif dots > package_depth:
                        yield (
                            f"{where}: {qualified}() with relative name {target!r} "
                            f"climbing above {package_name}"
                        )
                    elif dots == 0 and target.partition(".")[0] in FORBIDDEN_TOP_LEVEL:
                        yield f"{where}: {qualified}() with forbidden module name {target!r}"
                elif label not in computed_allowlist:
                    yield f"{where}: {qualified}() with a computed module name"
            elif last in _CODE_LOADERS:
                if label not in system_allowlist:
                    yield f"{where}: {qualified}() loads or runs code outside the import system"
            elif qualified in _SOURCE_RUNNERS:
                if label not in computed_allowlist:
                    yield f"{where}: {qualified}() runs source text"
            elif qualified == "getattr" and len(node.args) >= 2:
                attribute = node.args[1]
                if (
                    isinstance(attribute, ast.Constant)
                    and attribute.value in _SENSITIVE_ATTRIBUTES
                    and label not in computed_allowlist
                ):
                    yield f"{where}: getattr() looks up {attribute.value!r}"
            if isinstance(node.func, ast.Attribute):
                receiver = _dotted(node.func.value, aliases)
                if receiver in _IMPORT_STATE and label not in system_allowlist:
                    yield f"{where}: {receiver}.{node.func.attr}() changes import state"
        else:
            for target in _state_targets(node):
                state = _dotted(target, aliases)
                if state in _IMPORT_STATE and label not in system_allowlist:
                    yield f"{where}: assignment to {state} changes import state"


def _package_sources(package_dir: Path) -> list[Path]:
    return sorted(
        path
        for path in package_dir.rglob("*.py")
        if "__pycache__" not in path.relative_to(package_dir).parts
    )


def _static_problems(
    package_dir: Path,
    computed_allowlist: frozenset[str] = COMPUTED_IMPORT_ALLOWLIST,
    system_allowlist: frozenset[str] = IMPORT_SYSTEM_ALLOWLIST,
) -> list[str]:
    problems: list[str] = []
    for path in _package_sources(package_dir):
        problems.extend(_file_problems(path, package_dir, computed_allowlist, system_allowlist))
    return problems


# --- network imports ---------------------------------------------------------------

# Only provider adapters may reach the network. Everything else in the library is
# offline, so it may not import these modules (or any submodule of them) at any depth.
NETWORK_MODULES = ("requests", "httpx", "urllib.request", "http.client", "socket")
NETWORK_ALLOWED_SUBPACKAGE = "providers"


def _is_network_module(name: str) -> bool:
    return any(name == module or name.startswith(f"{module}.") for module in NETWORK_MODULES)


def _file_network_problems(path: Path, package_dir: Path) -> Iterator[str]:
    label = path.relative_to(package_dir.parent).as_posix()
    try:
        tree = ast.parse(path.read_bytes(), filename=str(path))
    except SyntaxError:
        return  # _static_problems reports unparsable files.
    aliases = _import_aliases(tree)
    for node in ast.walk(tree):
        where = f"{label}:{getattr(node, 'lineno', '?')}"
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_network_module(alias.name):
                    yield f"{where}: network import: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            # "from urllib import request" imports urllib.request.
            names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
            hit = next((name for name in names if _is_network_module(name)), None)
            if hit:
                yield f"{where}: network import: {hit}"
        elif isinstance(node, ast.Call):
            qualified = _dotted(node.func, aliases) or ""
            if qualified in _QUALIFIED_IMPORT_FUNCTIONS:
                argument = _module_name_argument(node)
                if (
                    isinstance(argument, ast.Constant)
                    and isinstance(argument.value, str)
                    and _is_network_module(argument.value.partition(":")[0])
                ):
                    yield f"{where}: {qualified}() with network module name {argument.value!r}"


def _network_problems(package_dir: Path) -> list[str]:
    problems: list[str] = []
    for path in _package_sources(package_dir):
        if path.relative_to(package_dir).parts[0] == NETWORK_ALLOWED_SUBPACKAGE:
            continue
        problems.extend(_file_network_problems(path, package_dir))
    return problems


# --- the real library --------------------------------------------------------------


def test_library_imports_without_application_modules(tmp_path: Path) -> None:
    init_file, search_path = _library_location()

    result = _run_import_guard(LIBRARY_PACKAGE, search_path, cwd=tmp_path)

    assert result.returncode == 0, _output(result)
    assert "imported " in result.stdout, _output(result)
    assert _reported_package_file(result) == init_file, _output(result)


# Milestone 3b moved the pipeline into these modules and packages. The walk must import
# each of them (and every module of each package) under the guard, so the boundary
# covers the runner, routing, prompting, validation and the product modules.
_MILESTONE_3B_MODULES = (
    "policyextract.pipeline.runner",
    "policyextract.pipeline.extraction_outcomes",
    "policyextract.pipeline.cache_version",
    "policyextract.routing",
)
_MILESTONE_3B_PACKAGES = ("pipeline", "prompting", "validation", "products")


def _walk_imported_modules(result: subprocess.CompletedProcess[str]) -> set[str]:
    prefix = "imported "
    lines = [line for line in result.stdout.splitlines() if line.startswith(prefix)]
    assert len(lines) == 1, _output(result)
    _, _, names = lines[0].partition(": ")
    return set(names.split(", "))


def test_library_walk_imports_the_moved_pipeline_packages(tmp_path: Path) -> None:
    init_file, search_path = _library_location()
    package_dir = init_file.parent

    result = _run_import_guard(LIBRARY_PACKAGE, search_path, cwd=tmp_path)

    assert result.returncode == 0, _output(result)
    imported = _walk_imported_modules(result)
    expected = set(_MILESTONE_3B_MODULES)
    for package in _MILESTONE_3B_PACKAGES:
        sources = _package_sources(package_dir / package)
        assert sources, package
        for path in sources:
            parts = path.relative_to(package_dir).with_suffix("").parts
            if parts[-1] == "__init__":
                parts = parts[:-1]
            expected.add(".".join((LIBRARY_PACKAGE, *parts)))
    # A few names spelled out, so an emptied package cannot pass by having no modules.
    assert {
        "policyextract.prompting.prompts",
        "policyextract.prompting.schemas",
        "policyextract.prompting.knowledge_base",
        "policyextract.validation.result",
        "policyextract.validation.personal_auto",
        "policyextract.products.product_profiles",
        "policyextract.products.commercial_auto.profile",
        "policyextract.products.commercial_auto.verification",
    } <= expected
    missing = sorted(expected - imported)
    assert not missing, f"not imported by the guarded walk: {missing}\n{_output(result)}"


# Milestone 3d adds the shared coverage catalog, the product registry and the product
# manifests. The guarded walk must import every one of their modules.
_MILESTONE_3D_PACKAGES = ("catalog", "registry", "products")


def test_library_walk_imports_the_catalog_registry_and_manifests(tmp_path: Path) -> None:
    init_file, search_path = _library_location()
    package_dir = init_file.parent

    result = _run_import_guard(LIBRARY_PACKAGE, search_path, cwd=tmp_path)

    assert result.returncode == 0, _output(result)
    imported = _walk_imported_modules(result)
    expected: set[str] = set()
    for package in _MILESTONE_3D_PACKAGES:
        for path in _package_sources(package_dir / package):
            parts = path.relative_to(package_dir).with_suffix("").parts
            if parts[-1] == "__init__":
                parts = parts[:-1]
            expected.add(".".join((LIBRARY_PACKAGE, *parts)))
    assert {
        "policyextract.catalog.types",
        "policyextract.catalog.families.motorist",
        "policyextract.registry.builder",
        "policyextract.registry.legacy_views",
        "policyextract.products.commercial_auto.manifest",
        "policyextract.products.personal_auto.manifest",
        "policyextract.products.legacy_stubs.manifest",
    } <= expected
    missing = sorted(expected - imported)
    assert not missing, f"not imported by the guarded walk: {missing}\n{_output(result)}"


# Milestone 4 ships the testing helpers (ReplayProvider, build_text_pdf, the replay
# fixtures and demo_extraction) inside the library. The guarded walk must import every
# one of their modules, so they obey the same boundary as the rest of the package.
_MILESTONE_4_TESTING_MODULES = frozenset(
    {
        "policyextract.testing",
        "policyextract.testing.demo",
        "policyextract.testing.replay_fixtures",
        "policyextract.testing.replay_provider",
        "policyextract.testing.synthetic_pdf",
    }
)


def test_library_walk_imports_the_testing_helpers(tmp_path: Path) -> None:
    init_file, search_path = _library_location()
    package_dir = init_file.parent

    result = _run_import_guard(LIBRARY_PACKAGE, search_path, cwd=tmp_path)

    assert result.returncode == 0, _output(result)
    expected: set[str] = set()
    for path in _package_sources(package_dir / "testing"):
        parts = path.relative_to(package_dir).with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        expected.add(".".join((LIBRARY_PACKAGE, *parts)))
    assert expected == _MILESTONE_4_TESTING_MODULES
    missing = sorted(expected - _walk_imported_modules(result))
    assert not missing, f"not imported by the guarded walk: {missing}\n{_output(result)}"


# Milestone 3c moved the Gemini adapter into the library. The guarded walk skips a
# providers.* module whose optional dependency is missing, so these tests make sure the
# walk really imported the adapter, that google.genai is its only third-party import,
# and that the rest of the library imports without google-genai.
GEMINI_PROVIDER_MODULE = "policyextract.providers.gemini"
GEMINI_PROVIDER_FILE = "providers/gemini.py"
GEMINI_SDK = "google.genai"


def test_library_walk_imports_the_gemini_provider(tmp_path: Path) -> None:
    try:
        sdk_spec = importlib.util.find_spec(GEMINI_SDK)
    except ModuleNotFoundError:
        sdk_spec = None
    if sdk_spec is None:
        pytest.skip("google-genai (the 'gemini' extra) is not installed")
    _, search_path = _library_location()

    result = _run_import_guard(LIBRARY_PACKAGE, search_path, cwd=tmp_path)

    assert result.returncode == 0, _output(result)
    assert "skipped " not in result.stdout, _output(result)
    assert GEMINI_PROVIDER_MODULE in _walk_imported_modules(result), _output(result)


def _third_party_imports(path: Path) -> set[str]:
    """Return the most specific name of each non-stdlib, non-library import in ``path``."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            candidates = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"relative import in {path}: line {node.lineno}"
            module = node.module or ""
            candidates = [f"{module}.{alias.name}" for alias in node.names]
        else:
            continue
        for name in candidates:
            top_level = name.partition(".")[0]
            if top_level in sys.stdlib_module_names or top_level in {
                "__future__",
                LIBRARY_PACKAGE,
            }:
                continue
            names.add(name)
    return names


def test_gemini_provider_imports_only_google_genai_from_third_party() -> None:
    init_file, _ = _library_location()
    path = init_file.parent / GEMINI_PROVIDER_FILE
    assert path.is_file(), path

    third_party = _third_party_imports(path)

    assert third_party, f"{path} imports no third-party module; expected {GEMINI_SDK}"
    stray = sorted(
        name for name in third_party if name != GEMINI_SDK and not name.startswith(f"{GEMINI_SDK}.")
    )
    assert not stray, stray


# Blocks every ``google`` module the way a missing distribution would, then imports the
# library and every submodule. Prints one line per module that failed to import.
WITHOUT_GOOGLE_SCRIPT = textwrap.dedent(
    """
    import importlib
    import importlib.abc
    import pkgutil
    import sys

    package_name = sys.argv[1]
    for extra_path in reversed(sys.argv[2:]):
        sys.path.insert(0, extra_path)


    class NoGoogle(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path=None, target=None):
            if fullname.partition(".")[0] == "google":
                raise ModuleNotFoundError("No module named " + repr(fullname), name=fullname)
            return None


    sys.meta_path.insert(0, NoGoogle())
    package = importlib.import_module(package_name)
    importlib.import_module(package_name + ".providers")
    adapter_loaded = (package_name + ".providers.gemini") in sys.modules
    print("providers imports gemini: " + str(adapter_loaded))
    walker = pkgutil.walk_packages(
        package.__path__, prefix=package_name + ".", onerror=lambda name: None
    )
    count = 1
    for module_info in walker:
        try:
            importlib.import_module(module_info.name)
        except ImportError as error:
            print(
                "failed " + module_info.name + " " + type(error).__name__ + " " + str(error.name)
            )
            print("message " + str(error))
            continue
        count += 1
    print("imported " + str(count))
    """
)


def test_library_imports_without_google_genai(tmp_path: Path) -> None:
    _, search_path = _library_location()
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}

    result = subprocess.run(
        [sys.executable, "-P", "-c", WITHOUT_GOOGLE_SCRIPT, LIBRARY_PACKAGE, str(search_path)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, _output(result)
    failed = [line for line in result.stdout.splitlines() if line.startswith("failed ")]
    # Only the adapter fails, for want of the SDK (the name is the first missing
    # module, "google" when the whole namespace is absent).
    assert len(failed) == 1, _output(result)
    module_name, error_type, missing = failed[0].removeprefix("failed ").split(" ")
    assert (module_name, error_type) == (GEMINI_PROVIDER_MODULE, "ModuleNotFoundError")
    assert missing.partition(".")[0] == "google", _output(result)
    assert "the 'gemini' extra" in result.stdout, _output(result)
    assert "providers imports gemini: False" in result.stdout, _output(result)
    imported = [line for line in result.stdout.splitlines() if line.startswith("imported ")]
    assert len(imported) == 1 and int(imported[0].removeprefix("imported ")) > 1, _output(result)


# With google-genai installed, importing the providers package and the runner must still
# leave the adapter and the SDK unloaded: only an explicit import of the adapter loads it.
PROVIDERS_WITHOUT_ADAPTER_SCRIPT = textwrap.dedent(
    """
    import importlib
    import sys

    package_name = sys.argv[1]
    for extra_path in reversed(sys.argv[2:]):
        sys.path.insert(0, extra_path)

    for name in ("", ".providers", ".providers.base", ".pipeline.runner"):
        importlib.import_module(package_name + name)
    print("adapter loaded: " + str((package_name + ".providers.gemini") in sys.modules))
    print("sdk loaded: " + str("google.genai" in sys.modules))
    importlib.import_module(package_name + ".providers.gemini")
    print("adapter loaded after import: " + str((package_name + ".providers.gemini") in sys.modules))
    """
)


def test_importing_providers_does_not_load_the_gemini_adapter(tmp_path: Path) -> None:
    try:
        sdk_spec = importlib.util.find_spec(GEMINI_SDK)
    except ModuleNotFoundError:
        sdk_spec = None
    if sdk_spec is None:
        pytest.skip("google-genai (the 'gemini' extra) is not installed")
    _, search_path = _library_location()
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}

    result = subprocess.run(
        [
            sys.executable,
            "-P",
            "-c",
            PROVIDERS_WITHOUT_ADAPTER_SCRIPT,
            LIBRARY_PACKAGE,
            str(search_path),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, _output(result)
    lines = result.stdout.splitlines()
    assert "adapter loaded: False" in lines, _output(result)
    assert "sdk loaded: False" in lines, _output(result)
    # The probe itself works: an explicit import does load the adapter.
    assert "adapter loaded after import: True" in lines, _output(result)


def test_library_source_has_no_forbidden_or_dynamic_imports() -> None:
    init_file, _ = _library_location()
    package_dir = init_file.parent
    assert _package_sources(package_dir), f"no .py files under {package_dir}"

    problems = _static_problems(package_dir)

    assert not problems, "\n".join(problems)
    for entry in sorted(COMPUTED_IMPORT_ALLOWLIST | IMPORT_SYSTEM_ALLOWLIST):
        assert (package_dir.parent / entry).is_file(), f"stale allowlist entry: {entry}"


def test_forbidden_list_covers_first_party_names() -> None:
    # Any tracked top-level directory holding a .py file (at any depth) is importable
    # from the repository root, as a regular or namespace package; so is a root-level
    # module. Directories without .py files (docs, deploy, assets) run no code on import.
    git = shutil.which("git")
    if git is None or not (REPO_ROOT / ".git").exists():
        pytest.skip("needs git and a git checkout of the repository")
    listed = subprocess.run(
        [git, "ls-files", "-z", "--", "*.py"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    ).stdout
    names = set()
    for path in filter(None, listed.split("\0")):
        head, separator, _ = path.partition("/")
        name = head if separator else head.removesuffix(".py")
        # Only identifiers are importable by name (".github" is not).
        if name.isidentifier():
            names.add(name)
    assert LIBRARY_PACKAGE in names, sorted(names)
    names.discard(LIBRARY_PACKAGE)

    missing = sorted(names - set(FORBIDDEN_TOP_LEVEL))

    assert not missing, f"add these first-party names to FORBIDDEN_TOP_LEVEL: {missing}"


def test_library_outside_providers_imports_no_network_module() -> None:
    init_file, _ = _library_location()

    problems = _network_problems(init_file.parent)

    assert not problems, "\n".join(problems)


# --- runtime guard probes ----------------------------------------------------------


@pytest.mark.parametrize(
    ("module_source", "forbidden_name"),
    [
        ("import sqlalchemy\n", "sqlalchemy"),
        ("from core import document_taxonomy\n", "core"),
        ("try:\n    import loguru\nexcept ImportError:\n    loguru = None\n", "loguru"),
        ("import tests.library.support.synthetic_pdf\n", "tests"),
        ("from reporting import charts\n", "reporting"),
    ],
    ids=["third-party", "application", "swallowed", "tests-package", "reporting-package"],
)
def test_import_boundary_detects_forbidden_import(
    tmp_path: Path, module_source: str, forbidden_name: str
) -> None:
    _write_package(
        tmp_path / "src",
        {
            "boundary_probe/__init__.py": '"""Throwaway probe package."""\n',
            "boundary_probe/clean.py": "import json\n",
            "boundary_probe/nested/__init__.py": "",
            "boundary_probe/nested/leaky.py": module_source,
        },
    )

    result = _run_import_guard("boundary_probe", tmp_path / "src", cwd=tmp_path / "cwd")

    assert result.returncode == 1, _output(result)
    expected = f"forbidden import: {forbidden_name} (while importing boundary_probe.nested.leaky)"
    assert expected in result.stdout, _output(result)


def test_import_boundary_passes_clean_probe_and_reports_its_file(tmp_path: Path) -> None:
    _write_package(
        tmp_path / "src",
        {
            "boundary_probe/__init__.py": "",
            "boundary_probe/clean.py": "import json\n",
            "boundary_probe/nested/__init__.py": "from . import leaf\n",
            "boundary_probe/nested/leaf.py": "from ..clean import json\n",
        },
    )

    result = _run_import_guard("boundary_probe", tmp_path / "src", cwd=tmp_path / "cwd")

    assert result.returncode == 0, _output(result)
    expected_file = (tmp_path / "src" / "boundary_probe" / "__init__.py").resolve()
    assert _reported_package_file(result) == expected_file, _output(result)
    assert "imported 4 module(s)" in result.stdout, _output(result)


def test_import_boundary_detects_directory_without_init(tmp_path: Path) -> None:
    _write_package(
        tmp_path / "src",
        {
            "boundary_probe/__init__.py": "",
            "boundary_probe/products/__init__.py": "",
            "boundary_probe/products/personal_auto/schema.py": "import core\n",
        },
    )

    result = _run_import_guard("boundary_probe", tmp_path / "src", cwd=tmp_path / "cwd")

    assert result.returncode == 3, _output(result)
    assert "missing __init__.py: boundary_probe/products/personal_auto" in result.stdout, _output(
        result
    )
    assert "not imported by the walk: boundary_probe.products.personal_auto.schema" in (
        result.stdout
    ), _output(result)


def test_import_boundary_keeps_working_directory_off_sys_path(tmp_path: Path) -> None:
    # The probe package exists only in the working directory, so it must not import.
    _write_package(tmp_path / "cwd", {"boundary_probe/__init__.py": ""})

    result = _run_import_guard("boundary_probe", cwd=tmp_path / "cwd")

    assert result.returncode != 0, _output(result)
    assert "No module named 'boundary_probe'" in result.stderr, _output(result)


# --- static pass probes ------------------------------------------------------------


@pytest.mark.parametrize(
    ("relative_path", "module_source", "expected"),
    [
        (
            "mod.py",
            "def load():\n    from core import document_taxonomy\n    return document_taxonomy\n",
            "boundary_probe/mod.py:2: forbidden import: core",
        ),
        (
            "mod.py",
            "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    import sqlalchemy\n",
            "boundary_probe/mod.py:4: forbidden import: sqlalchemy",
        ),
        (
            "__init__.py",
            "def __getattr__(name):\n    import web.app\n\n    return web.app\n",
            "boundary_probe/__init__.py:2: forbidden import: web.app",
        ),
        (
            "mod.py",
            "import tests.library.support.synthetic_pdf\n",
            "boundary_probe/mod.py:1: forbidden import: tests.library.support.synthetic_pdf",
        ),
        (
            "mod.py",
            "import importlib\n\n\ndef load():\n"
            "    return importlib.import_module('core.document_taxonomy')\n",
            "boundary_probe/mod.py:5: importlib.import_module() with forbidden module name"
            " 'core.document_taxonomy'",
        ),
        (
            "mod.py",
            "from importlib import import_module as load\n\nload('utils.vehicle_utils')\n",
            "boundary_probe/mod.py:3: importlib.import_module() with forbidden module name"
            " 'utils.vehicle_utils'",
        ),
        (
            "mod.py",
            "loguru = __import__('loguru')\n",
            "boundary_probe/mod.py:1: __import__() with forbidden module name 'loguru'",
        ),
        (
            "mod.py",
            "import importlib.util\n\nimportlib.util.find_spec('modules')\n",
            "boundary_probe/mod.py:3: importlib.util.find_spec() with forbidden module name"
            " 'modules'",
        ),
        (
            "mod.py",
            "import importlib\n\n\ndef load(name):\n"
            "    return importlib.import_module('policy' + name)\n",
            "boundary_probe/mod.py:5: importlib.import_module() with a computed module name",
        ),
        (
            "mod.py",
            "import importlib\n\nloader = getattr(importlib, 'import_module')\n",
            "boundary_probe/mod.py:3: getattr() looks up 'import_module'",
        ),
        (
            "mod.py",
            "exec('import core')\n",
            "boundary_probe/mod.py:1: exec() runs source text",
        ),
        (
            "mod.py",
            "import sys\n\nsys.path.insert(0, '..')\n",
            "boundary_probe/mod.py:3: sys.path.insert() changes import state",
        ),
        (
            "mod.py",
            "import sys as system\n\nsystem.path[:0] = ['..']\n",
            "boundary_probe/mod.py:3: assignment to sys.path changes import state",
        ),
        (
            "mod.py",
            "from sys import path\n",
            "boundary_probe/mod.py:1: binds sys.path, which changes import state",
        ),
        (
            "mod.py",
            "import sys\n\nsys.modules['core'] = None\n",
            "boundary_probe/mod.py:3: assignment to sys.modules changes import state",
        ),
        (
            "mod.py",
            "import importlib.util\n\n"
            "spec = importlib.util.spec_from_file_location('x', '../core/x.py')\n",
            "boundary_probe/mod.py:3: importlib.util.spec_from_file_location() loads or runs"
            " code outside the import system",
        ),
        (
            "mod.py",
            "import runpy\n\nrunpy.run_path('../scripts/tool.py')\n",
            "boundary_probe/mod.py:3: runpy.run_path() loads or runs code outside the import"
            " system",
        ),
        (
            "mod.py",
            "from .. import core\n",
            "boundary_probe/mod.py:1: relative import climbs above boundary_probe (level 2)",
        ),
        (
            "nested/leaky.py",
            "from ...core import document_taxonomy\n",
            "boundary_probe/nested/leaky.py:1: relative import climbs above boundary_probe"
            " (level 3)",
        ),
        (
            "mod.py",
            "import importlib\n\nimportlib.import_module('..core', __package__)\n",
            "boundary_probe/mod.py:3: importlib.import_module() with relative name '..core'"
            " climbing above boundary_probe",
        ),
        (
            "mod.py",
            "import importlib\n\nimportlib.import_module('.document_taxonomy', 'core')\n",
            "boundary_probe/mod.py:3: importlib.import_module() with relative name"
            " '.document_taxonomy' in forbidden package 'core'",
        ),
        (
            "mod.py",
            "import importlib.util\n\nimportlib.util.find_spec('.x', package='utils.sub')\n",
            "boundary_probe/mod.py:3: importlib.util.find_spec() with relative name '.x'"
            " in forbidden package 'utils.sub'",
        ),
    ],
    ids=[
        "function-body",
        "type-checking",
        "pep562-getattr",
        "tests-package",
        "import-module-literal",
        "aliased-import-module",
        "dunder-import-literal",
        "find-spec-literal",
        "computed-name",
        "getattr-lookup",
        "exec",
        "sys-path-insert",
        "sys-path-slice-assign",
        "sys-path-alias",
        "sys-modules-assign",
        "spec-from-file-location",
        "runpy-run-path",
        "relative-escape",
        "nested-relative-escape",
        "relative-name-escape",
        "relative-name-forbidden-package",
        "relative-name-forbidden-package-keyword",
    ],
)
def test_static_pass_detects_bypass(
    tmp_path: Path, relative_path: str, module_source: str, expected: str
) -> None:
    files = {
        "boundary_probe/__init__.py": "",
        "boundary_probe/nested/__init__.py": "",
        f"boundary_probe/{relative_path}": module_source,
    }
    _write_package(tmp_path, files)

    problems = _static_problems(tmp_path / "boundary_probe")

    assert expected in problems, "\n".join(problems)


def test_static_pass_accepts_clean_probe(tmp_path: Path) -> None:
    _write_package(
        tmp_path,
        {
            "boundary_probe/__init__.py": "from . import clean\n",
            "boundary_probe/clean.py": (
                "import importlib\nimport importlib.resources\nimport json\nimport re\n"
                "import sys\n\nPATTERN = re.compile('x')\nVERSION = sys.version_info\n\n\n"
                "def load():\n    return importlib.import_module('json')\n\n\n"
                "def schema():\n    return importlib.resources.files(__package__)\n"
            ),
            "boundary_probe/nested/__init__.py": "from .. import clean\n",
            "boundary_probe/nested/leaf.py": "from ..clean import json\n",
        },
    )

    assert _static_problems(tmp_path / "boundary_probe") == []


def test_static_allowlist_permits_computed_names_but_never_forbidden_literals(
    tmp_path: Path,
) -> None:
    _write_package(
        tmp_path,
        {
            "boundary_probe/__init__.py": "",
            "boundary_probe/registry.py": (
                "import importlib\n\n\ndef load(name):\n"
                "    importlib.import_module('core')\n"
                "    return importlib.import_module(name)\n"
            ),
        },
    )
    allowlist = frozenset({"boundary_probe/registry.py"})

    problems = _static_problems(tmp_path / "boundary_probe", computed_allowlist=allowlist)

    assert problems == [
        "boundary_probe/registry.py:5: importlib.import_module() with forbidden module name 'core'"
    ]


# --- network import probes ---------------------------------------------------------


@pytest.mark.parametrize(
    ("module_source", "expected"),
    [
        ("import requests\n", "boundary_probe/mod.py:1: network import: requests"),
        (
            "def fetch():\n    import httpx\n\n    return httpx\n",
            "boundary_probe/mod.py:2: network import: httpx",
        ),
        (
            "from urllib.request import urlopen\n",
            "boundary_probe/mod.py:1: network import: urllib.request",
        ),
        ("from urllib import request\n", "boundary_probe/mod.py:1: network import: urllib.request"),
        ("import http.client\n", "boundary_probe/mod.py:1: network import: http.client"),
        ("from http import client\n", "boundary_probe/mod.py:1: network import: http.client"),
        (
            "from socket import create_connection\n",
            "boundary_probe/mod.py:1: network import: socket",
        ),
        (
            "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    import requests.adapters\n",
            "boundary_probe/mod.py:4: network import: requests.adapters",
        ),
        (
            "import importlib\n\nimportlib.import_module('socket')\n",
            "boundary_probe/mod.py:3: importlib.import_module() with network module name 'socket'",
        ),
    ],
    ids=[
        "requests",
        "function-body-httpx",
        "urllib-request",
        "from-urllib-import-request",
        "http-client",
        "from-http-import-client",
        "socket",
        "type-checking-submodule",
        "import-module-literal",
    ],
)
def test_network_check_detects_network_import(
    tmp_path: Path, module_source: str, expected: str
) -> None:
    _write_package(
        tmp_path,
        {
            "boundary_probe/__init__.py": "",
            "boundary_probe/mod.py": module_source,
        },
    )

    problems = _network_problems(tmp_path / "boundary_probe")

    assert expected in problems, "\n".join(problems)


def test_network_check_allows_providers_and_offline_stdlib(tmp_path: Path) -> None:
    _write_package(
        tmp_path,
        {
            "boundary_probe/__init__.py": "",
            "boundary_probe/clean.py": (
                "import http\nimport json\nimport urllib.parse\n"
                "from http import HTTPStatus\nfrom urllib.parse import quote\n"
            ),
            "boundary_probe/providers/__init__.py": "",
            "boundary_probe/providers/remote.py": "import httpx\nimport socket\n",
            "boundary_probe/nested/__init__.py": "",
            "boundary_probe/nested/providers.py": "import requests\n",
        },
    )

    problems = _network_problems(tmp_path / "boundary_probe")

    # Only the providers subpackage is exempt; a module merely named providers is not.
    assert problems == ["boundary_probe/nested/providers.py:1: network import: requests"]
