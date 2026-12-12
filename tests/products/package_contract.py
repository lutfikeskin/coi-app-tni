"""The product package contract, for every package under ``policyextract/products/``.

Milestone 3d Phase 4. ``tests/products/test_registry_contract.py`` checks every
product the registry enables; this module checks every package in the products
directory, found from the directory, so a package cannot escape the contract by
not being registered. A package is in exactly one of three states:

``enabled``
    Its manifest module is listed once in ``default_manifest_sources()``, every
    manifest in it is ``enabled``, and its profile is the one
    ``product_profiles`` lists for the product.
``legacy_stubs``
    Its manifest module is listed once and every manifest in it is a
    ``legacy_stub``; no stub has a profile.
``disabled``
    Its manifest module is not listed, so the product is not registered: no
    registry manifest, profile or policy-text hint names it, no library module
    outside the package imports it or names it in a hook reference or import
    literal, and the library has not imported it after loading the registry and
    the profiles. Its manifest carries ``enabled``, the status it has once listed.
    A product id that a legacy stub holds is allowed (the product replaces the
    stub when it is enabled); an enabled product's id or the unscoped policy type
    is not.

Every package:

* is a package: ``__init__.py`` holds only a docstring (an eager import would run
  whenever the registry imports the manifest);
* has ``VERSION`` (MAJOR.MINOR.PATCH) and ``manifest.py``, which imports only the
  catalog types and defines ``MANIFESTS``, a non-empty tuple of ``ProductManifest``
  whose versions are the ``VERSION``;
* names only catalog coverage codes (usages, vocabulary listings, forbidden codes),
  and hook references (validators, verifier) that resolve to callables;
* keeps its routing data declarative: a routing module (``routing.py``,
  ``routing_hints.py``) runs no statement at import beyond imports, assignments
  and definitions; every ``PolicyTextHint`` the package holds sits in a routing
  module, routes to a product the package declares, and has non-empty groups of
  non-empty lowercase phrases (the early-page text is lowercased); a registered
  package's hints are all in ``POLICY_LINE_HINTS`` and a disabled package's none.

A product package (``enabled`` or ``disabled``) also:

* declares exactly one manifest, for the product its directory names;
* has ``validators.py``, ``profile.py``, ``schema.py``, ``prompts.py`` and a
  routing module, and its manifest names at least one validator (a product
  without validators would let every result PASS);
* has a profile ``profile.<PRODUCT_ID>_PROFILE`` with every required hook, the
  result-verification hooks all or none (all when the manifest names a verifier),
  ``prompt_scope()`` and ``evaluation_requirements()`` naming the product, a
  ``FullPolicyPromptSpec``, a full-policy response schema that compiles, and a
  ``validate_result`` that runs the manifest's validators;
* builds with the real catalog and manifests: an enabled one is in the default
  registry, and a disabled one's manifest is added (in place of a legacy stub of
  the same id) to build the registry it gets once listed.

An enabled package also meets the full registry contract (``contract_problems``):
its prompt registry, document types and the registry's code definitions.

The module imports only the standard library at the top, so it also runs as a
script against another tree, with that tree's library:

    python -P tests/products/package_contract.py <root> <package> [<package> ...]

prints ``{"library": ..., "results": {package: {"state", "problems"}}}`` as JSON.
``run_package_contract`` runs it; the tests use it for disabled packages, so that
importing them never registers their validation codes in the test session.
"""

from __future__ import annotations

import argparse
import ast
import importlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

PRODUCTS_PACKAGE = "policyextract.products"
REQUIRED_HOOKS = (
    "response_schema",
    "compact_registry_json",
    "prompt_scope",
    "full_policy_prompt_spec",
    "validate_and_enrich",
    "validate_result",
    "verification_targets",
    "build_targeted_verification_request",
    "apply_targeted_verification",
    "evaluation_requirements",
)
RESULT_VERIFICATION_HOOKS = ("verification_metadata", "cached_verification_metadata")
# What a manifest may import (tests/catalog/test_registry_builder.py keeps the same set).
MANIFEST_IMPORTS = frozenset({"__future__", "policyextract.catalog.types"})
PACKAGE_FILES = ("__init__.py", "VERSION", "manifest.py")
PRODUCT_FILES = ("validators.py", "profile.py", "schema.py", "prompts.py")
ROUTING_MODULES = ("routing.py", "routing_hints.py")
STATES = ("enabled", "legacy_stubs", "disabled")
_SCHEMA_TYPES = frozenset({"OBJECT", "ARRAY", "STRING", "INTEGER", "NUMBER", "BOOLEAN"})
# Statements a routing module may run at import.
_DECLARATIVE_STATEMENTS = (
    ast.Import,
    ast.ImportFrom,
    ast.Assign,
    ast.AnnAssign,
    ast.FunctionDef,
)
_TIMEOUT = 300


# --- helpers shared with tests/products/test_registry_contract.py --------------------


def resolve_hook(reference: str) -> Callable:
    module_name, _, attribute = reference.partition(":")
    return getattr(importlib.import_module(module_name), attribute)


def minimal_payload(product: str) -> dict:
    return {
        "classification": {"policy_type": product, "document_type": "declarations_page"},
        "policy": {},
        "coverages": [],
        "vehicles": [],
        "drivers": [],
    }


def extractable_document_types() -> list[str]:
    from policyextract.taxonomy import DOCUMENT_TYPES

    return [name for name, meta in DOCUMENT_TYPES.items() if meta.get("extractable") is not False]


def schema_problems(node, path: str = "$") -> list[str]:
    """Why a response schema would not compile; empty when it is well formed."""
    if not isinstance(node, dict):
        return [f"{path}: not a schema object"]
    problems: list[str] = []
    kind = node.get("type")
    if kind not in _SCHEMA_TYPES:
        problems.append(f"{path}: unknown type {kind!r}")
    if "nullable" in node and not isinstance(node["nullable"], bool):
        problems.append(f"{path}: nullable is not a boolean")
    if "enum" in node:
        enum = node["enum"]
        if (
            not isinstance(enum, list)
            or not enum
            or not all(isinstance(value, str) for value in enum)
            or len(set(enum)) != len(enum)
        ):
            problems.append(f"{path}: enum is not a list of distinct strings")
    if kind == "OBJECT":
        properties = node.get("properties")
        if not isinstance(properties, dict):
            problems.append(f"{path}: OBJECT without properties")
            properties = {}
        required = node.get("required", [])
        if not isinstance(required, list) or len(set(required)) != len(required):
            problems.append(f"{path}: required is not a list of distinct names")
        else:
            undeclared = [name for name in required if name not in properties]
            if undeclared:
                problems.append(f"{path}: required names undeclared properties {undeclared}")
        for name, child in properties.items():
            problems.extend(schema_problems(child, f"{path}.{name}"))
    elif kind == "ARRAY":
        if "items" not in node:
            problems.append(f"{path}: ARRAY without items")
        else:
            problems.extend(schema_problems(node["items"], f"{path}[]"))
    return problems


# --- the profile ---------------------------------------------------------------------


def hook_problems(product: str, profile, manifest) -> tuple[list[str], bool]:
    """Problems of a profile's hooks, and whether every required hook is there."""
    problems: list[str] = []
    if getattr(profile, "policy_type", None) != product:
        problems.append(f"{product}: profile.policy_type is {profile.policy_type!r}")
    missing = [name for name in REQUIRED_HOOKS if not callable(getattr(profile, name, None))]
    if missing:
        problems.append(f"{product}: missing hooks {missing}")
        return problems, False
    present = [name for name in RESULT_VERIFICATION_HOOKS if callable(getattr(profile, name, None))]
    if present and len(present) != len(RESULT_VERIFICATION_HOOKS):
        problems.append(f"{product}: verification hooks must be all or none, has {present}")
    if manifest.verifier is not None and len(present) != len(RESULT_VERIFICATION_HOOKS):
        problems.append(f"{product}: the manifest names a verifier but the profile lacks {present}")
    from policyextract.prompting.prompts import FullPolicyPromptSpec

    if profile.prompt_scope() != product:
        problems.append(f"{product}: prompt_scope() is {profile.prompt_scope()!r}")
    if not isinstance(profile.full_policy_prompt_spec(), FullPolicyPromptSpec):
        problems.append(f"{product}: full_policy_prompt_spec() is not a FullPolicyPromptSpec")
    if profile.evaluation_requirements().get("product") != product:
        problems.append(f"{product}: evaluation_requirements() names another product")
    return problems, True


def response_schema_problems(product: str, profile) -> list[str]:
    problems: list[str] = []
    schema = profile.response_schema("full_policy")
    if not isinstance(schema, dict) or schema.get("type") != "OBJECT":
        problems.append(f"{product}: the full-policy schema is not an OBJECT")
    problems.extend(f"{product}: {problem}" for problem in schema_problems(schema))
    try:
        json.dumps(schema, allow_nan=False)
    except (TypeError, ValueError) as error:
        problems.append(f"{product}: the schema does not serialize: {error}")
    return problems


def validator_problems(product: str, profile, manifest) -> list[str]:
    problems: list[str] = []
    if not manifest.validators:
        problems.append(f"{product}: no validators")
    for reference in manifest.validators:
        try:
            validator = resolve_hook(reference)
        except (ImportError, AttributeError) as error:
            problems.append(f"{product}: validator {reference} does not resolve: {error}")
            continue
        if not callable(validator):
            problems.append(f"{product}: validator {reference} is not callable")
            continue
        payload = minimal_payload(product)
        if validator(payload, None, None) != profile.validate_result(payload, None, None):
            problems.append(f"{product}: validate_result does not run {reference}")
    return problems


def profile_problems(product: str, profile, manifest) -> list[str]:
    """What every product profile must meet, registered or not."""
    problems, complete = hook_problems(product, profile, manifest)
    if not complete:
        return problems
    return [
        *problems,
        *response_schema_problems(product, profile),
        *validator_problems(product, profile, manifest),
    ]


def contract_problems(product: str, profile, registry) -> list[str]:
    """Every way ``profile`` breaks the product registry contract (enabled products)."""
    from policyextract.catalog.types import parse_semver, read_version_file
    from policyextract.products.product_profiles import get_product_profile

    manifest = registry.manifest(product)
    if manifest is None or manifest.status != "enabled":
        return [f"{product}: no enabled manifest"]

    # Hooks.
    problems, complete = hook_problems(product, profile, manifest)
    if not complete:
        return problems

    # Schema.
    problems.extend(response_schema_problems(product, profile))

    # Coverage codes.
    used = {usage.code for usage in manifest.usages()}
    named = (
        used
        | set(manifest.legacy_vocabulary_codes)
        | set((manifest.legacy_constraint and manifest.legacy_constraint.forbidden_codes) or ())
    )
    unknown = sorted(code for code in named if registry.definition(code) is None)
    if unknown:
        problems.append(f"{product}: codes outside the catalog {unknown}")
    prompt_codes = set(json.loads(profile.compact_registry_json()))
    if not prompt_codes or not prompt_codes <= used:
        problems.append(f"{product}: prompt registry codes {sorted(prompt_codes - used)} unused")

    # Validators.
    problems.extend(validator_problems(product, profile, manifest))

    # Document types.
    for document_type in extractable_document_types():
        if get_product_profile(product, document_type) is not profile:
            problems.append(f"{product}: document type {document_type} does not resolve")

    # Version.
    package = f"{PRODUCTS_PACKAGE}.{product}"
    try:
        version = read_version_file(package)
        parse_semver(version)
    except (OSError, ValueError) as error:
        problems.append(f"{product}: VERSION does not parse: {error}")
    else:
        if version != manifest.version:
            problems.append(f"{product}: VERSION {version} differs from the manifest")
    return problems


# --- static checks -------------------------------------------------------------------


def discover_product_packages(products_dir: Path) -> tuple[str, ...]:
    """Every directory under ``products_dir`` holding a file outside ``__pycache__``.

    A directory without ``__init__.py`` is found too (Python imports it as a
    namespace package), and the contract refuses it. A directory left holding only
    bytecode caches (a deleted package) is not a package.
    """
    found = []
    for path in sorted(products_dir.iterdir()):
        if not path.is_dir() or path.name == "__pycache__":
            continue
        files = [
            child
            for child in path.rglob("*")
            if child.is_file() and "__pycache__" not in child.relative_to(path).parts
        ]
        if files:
            found.append(path.name)
    return tuple(found)


def _imported_modules(tree: ast.AST, module_package: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = module_package.rsplit(".", node.level - 1)[0]
                names.add(f"{base}.{node.module}" if node.module else base)
            else:
                names.add(node.module or "")
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "import_module":
            names.add("<dynamic import>")
    return names


def _is_docstring(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )


def routing_module_problems(source: str, label: str) -> list[str]:
    """Statements of a routing module that run logic at import."""
    problems = []
    for statement in ast.parse(source).body:
        if _is_docstring(statement) or isinstance(statement, _DECLARATIVE_STATEMENTS):
            continue
        problems.append(
            f"{label}:{statement.lineno}: routing runs a {type(statement).__name__} statement "
            "at import; routing data is declared, not computed by statements"
        )
    return problems


def static_problems(products_dir: Path, package: str) -> list[str]:
    """The checks that read the package's files without importing it."""
    directory = products_dir / package
    problems = [
        f"{package}: missing {name}" for name in PACKAGE_FILES if not (directory / name).is_file()
    ]
    if not (directory / "__init__.py").is_file():
        problems.append(f"{package}: not a package (no __init__.py)")
    else:
        body = ast.parse((directory / "__init__.py").read_text(encoding="utf-8")).body
        if len(body) != 1 or not _is_docstring(body[0]):
            problems.append(f"{package}: __init__.py imports or runs code; it holds a docstring")
    if (directory / "VERSION").is_file():
        from policyextract.catalog.types import parse_semver

        text = (directory / "VERSION").read_text(encoding="utf-8").strip()
        try:
            parse_semver(text)
        except ValueError as error:
            problems.append(f"{package}: VERSION does not parse: {error}")
    if (directory / "manifest.py").is_file():
        tree = ast.parse((directory / "manifest.py").read_text(encoding="utf-8"))
        imported = _imported_modules(tree, f"{PRODUCTS_PACKAGE}.{package}")
        if not imported <= MANIFEST_IMPORTS:
            problems.append(
                f"{package}: manifest.py imports {sorted(imported - MANIFEST_IMPORTS)}; a "
                "manifest is data and imports only the catalog types"
            )
    for name in ROUTING_MODULES:
        if (directory / name).is_file():
            problems.extend(
                routing_module_problems(
                    (directory / name).read_text(encoding="utf-8"), f"{package}/{name}"
                )
            )
    return problems


def _package_parts(path: Path, base: Path, base_package: tuple[str, ...]) -> tuple[str, ...]:
    return (*base_package, *path.relative_to(base).parts[:-1])


def _resolve_relative(name: str, level: int, package: tuple[str, ...]) -> str | None:
    if level - 1 > len(package):
        return None
    base = package[: len(package) - (level - 1)]
    return ".".join((*base, name)) if name else ".".join(base)


def outside_references(package: str, library_dir: Path, products_dir: Path) -> list[str]:
    """``file:line: name`` for each reference to the package from outside it.

    Reads every module of the library (and of ``products_dir``, when that is
    elsewhere) outside the package: imports, absolute or relative, and string
    literals holding the package's dotted name (hook references and literal names
    given to ``importlib``).
    """
    target = f"{PRODUCTS_PACKAGE}.{package}"
    literal = re.compile(rf"(?<![\w.]){re.escape(target)}(?!\w)")
    own = (products_dir / package).resolve()
    roots = [(library_dir, ("policyextract",))]
    if not products_dir.resolve().is_relative_to(library_dir.resolve()):
        roots.append((products_dir, tuple(PRODUCTS_PACKAGE.split("."))))
    found = []
    for base, base_package in roots:
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts or path.resolve().is_relative_to(own):
                continue
            module_package = _package_parts(path, base, base_package)
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    if node.level:
                        module = _resolve_relative(node.module or "", node.level, module_package)
                    else:
                        module = node.module
                    if module:
                        names = [module, *(f"{module}.{alias.name}" for alias in node.names)]
                elif (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and literal.search(node.value)
                ):
                    names = [target]
                if any(name == target or name.startswith(target + ".") for name in names):
                    relative = path.relative_to(base).as_posix()
                    found.append(f"{relative}:{node.lineno}: names {target}")
    return found


# --- the contract --------------------------------------------------------------------


def _package_modules(products_dir: Path, package: str) -> list[str]:
    directory = products_dir / package
    names = []
    for path in sorted(directory.rglob("*.py")):
        if "__pycache__" in path.relative_to(directory).parts:
            continue
        parts = path.relative_to(directory).with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        names.append(".".join((PRODUCTS_PACKAGE, package, *parts)))
    return names


def _hints_in(module) -> list[tuple[str, object]]:
    from policyextract.registry.text_hints import PolicyTextHint

    hints = []
    for name, value in vars(module).items():
        values = value if isinstance(value, tuple | list | set | frozenset) else (value,)
        hints.extend((name, item) for item in values if isinstance(item, PolicyTextHint))
    return hints


def _phrase_problems(phrase_groups) -> str | None:
    if not isinstance(phrase_groups, tuple) or not phrase_groups:
        return "phrase_groups is not a non-empty tuple"
    for group in phrase_groups:
        if not isinstance(group, tuple) or not group:
            return "a phrase group is not a non-empty tuple"
        for phrase in group:
            if not isinstance(phrase, str) or not phrase.strip():
                return "a phrase is not a non-empty string"
            if phrase != phrase.lower():
                return f"phrase {phrase!r} is not lowercase, and the text it reads is"
    return None


def routing_hint_problems(package: str, modules: dict, ids: set[str], registered: bool) -> list:
    """Problems of the package's PolicyTextHint values; ``modules`` maps name -> module."""
    from policyextract.products.product_profiles import POLICY_LINE_HINTS

    in_routing: dict[int, tuple[str, object]] = {}
    elsewhere: dict[int, tuple[str, object]] = {}
    for module_name, module in modules.items():
        is_routing = f"{module_name.rsplit('.', 1)[-1]}.py" in ROUTING_MODULES
        for name, hint in _hints_in(module):
            label = f"{module_name.rsplit('.', 1)[-1]}.{name}"
            (in_routing if is_routing else elsewhere)[id(hint)] = (label, hint)
    problems = [
        f"{package}: policy-text hint {label} is declared outside a routing module"
        for key, (label, _hint) in elsewhere.items()
        if key not in in_routing
    ]
    ordered = {id(hint) for hint in POLICY_LINE_HINTS}
    for key, (label, hint) in in_routing.items():
        if hint.policy_type not in ids:
            problems.append(
                f"{package}: policy-text hint {label} routes to {hint.policy_type!r}, "
                f"which this package does not declare"
            )
        phrase_problem = _phrase_problems(hint.phrase_groups)
        if phrase_problem:
            problems.append(f"{package}: policy-text hint {label}: {phrase_problem}")
        if registered and key not in ordered:
            problems.append(f"{package}: policy-text hint {label} is not in POLICY_LINE_HINTS")
        if not registered and key in ordered:
            problems.append(
                f"{package}: policy-text hint {label} of a disabled package is in POLICY_LINE_HINTS"
            )
    return problems


def _manifest_code_problems(package: str, manifests, catalog_codes: set[str]) -> list[str]:
    problems = []
    for manifest in manifests:
        named = (
            {usage.code for usage in manifest.usages()}
            | set(manifest.legacy_vocabulary_codes)
            | set(manifest.unconstrained_vocabulary_codes or ())
            | set((manifest.legacy_constraint and manifest.legacy_constraint.forbidden_codes) or ())
        )
        unknown = sorted(named - catalog_codes)
        if unknown:
            problems.append(
                f"{package}: {manifest.product_id} names codes outside the catalog {unknown}"
            )
    return problems


def _hook_reference_problems(package: str, manifests) -> list[str]:
    problems = []
    for manifest in manifests:
        for reference in (*manifest.validators, manifest.verifier):
            if reference is None:
                continue
            try:
                hook = resolve_hook(reference)
            except (ImportError, AttributeError, ValueError) as error:
                problems.append(f"{package}: hook {reference} does not resolve: {error}")
                continue
            if not callable(hook):
                problems.append(f"{package}: hook {reference} is not callable")
    return problems


def _would_be_registry_problems(package: str, module_name: str, manifests) -> list[str]:
    """Build the registry the package gets once its manifest module is listed."""
    from policyextract.catalog import CATALOG_VERSION, iter_families
    from policyextract.registry import (
        RegistryConflictError,
        build_registry,
        default_manifest_sources,
        require_schema_families,
    )

    ids = {manifest.product_id for manifest in manifests}
    sources = [
        (name, tuple(m for m in listed if not (m.status == "legacy_stub" and m.product_id in ids)))
        for name, listed in default_manifest_sources()
    ]
    sources.append((module_name, tuple(manifests)))
    try:
        require_schema_families(
            build_registry(iter_families(), sources, catalog_version=CATALOG_VERSION)
        )
    except RegistryConflictError as error:
        return [f"{package}: the registry does not build with its manifest listed: {error}"]
    return []


def package_contract(
    package: str,
    products_dir: Path | None = None,
    library_dir: Path | None = None,
) -> tuple[str | None, list[str]]:
    """``(state, problems)`` of one package; the state is None when it is undecided.

    ``products_dir`` defaults to the imported library's ``products`` directory; a
    test may point it at a directory added to ``policyextract.products.__path__``.
    """
    import policyextract
    from policyextract.catalog import iter_families
    from policyextract.catalog.types import ProductManifest
    from policyextract.products import product_profiles
    from policyextract.registry import default_manifest_sources, default_registry
    from policyextract.registry.capabilities import UNSCOPED_POLICY_TYPE

    library_dir = library_dir or Path(policyextract.__file__).resolve().parent
    products_dir = products_dir or library_dir / "products"
    prefix = f"{PRODUCTS_PACKAGE}.{package}"
    module_name = f"{prefix}.manifest"
    # Before this function imports anything of the package.
    loaded = sorted(name for name in sys.modules if name == prefix or name.startswith(prefix + "."))

    problems = static_problems(products_dir, package)
    directory = products_dir / package
    if not all((directory / name).is_file() for name in PACKAGE_FILES):
        return None, problems

    listed = [name for name, _manifests in default_manifest_sources()]
    count = listed.count(module_name)
    if count > 1:
        problems.append(f"{package}: {module_name} is listed {count} times in the manifest sources")
    strays = sorted({name for name in listed if name.startswith(prefix + ".")} - {module_name})
    if strays:
        problems.append(f"{package}: the manifest sources list {strays}, not {module_name}")

    try:
        manifest_module = importlib.import_module(module_name)
    except Exception as error:
        return None, [*problems, f"{package}: manifest.py does not import: {error!r}"]
    manifests = getattr(manifest_module, "MANIFESTS", None)
    if (
        not isinstance(manifests, tuple)
        or not manifests
        or not all(isinstance(m, ProductManifest) for m in manifests)
    ):
        return None, [*problems, f"{package}: MANIFESTS is not a non-empty tuple of manifests"]
    ids = [manifest.product_id for manifest in manifests]
    if len(set(ids)) != len(ids):
        problems.append(f"{package}: MANIFESTS declares a product twice: {ids}")
    version = (directory / "VERSION").read_text(encoding="utf-8").strip()
    for manifest in manifests:
        if manifest.version != version:
            problems.append(
                f"{package}: {manifest.product_id} version {manifest.version} differs from "
                f"VERSION {version}"
            )
    catalog_codes = {d.code for _module, definitions in iter_families() for d in definitions}
    problems.extend(_manifest_code_problems(package, manifests, catalog_codes))
    problems.extend(_hook_reference_problems(package, manifests))

    statuses = {manifest.status for manifest in manifests}
    registry = default_registry()
    profiles = product_profiles._PROFILES
    if count:
        if statuses == {"enabled"}:
            state = "enabled"
        elif statuses == {"legacy_stub"}:
            state = "legacy_stubs"
        else:
            return None, [*problems, f"{package}: mixes manifest statuses {sorted(statuses)}"]
        for manifest in manifests:
            if registry.manifest_modules.get(manifest.product_id) != module_name:
                problems.append(f"{package}: {manifest.product_id} is not in the registry")
            elif registry.manifest(manifest.product_id) != manifest:
                problems.append(f"{package}: the registry holds another {manifest.product_id}")
        if state == "legacy_stubs":
            with_profiles = sorted(set(ids) & set(profiles))
            if with_profiles:
                problems.append(f"{package}: legacy stubs {with_profiles} have profiles")
    else:
        state = "disabled"
        if statuses != {"enabled"}:
            problems.append(
                f"{package}: a disabled package's manifest has status 'enabled', the status "
                f"it gets once listed, not {sorted(statuses)}"
            )
        for product in ids:
            if product == UNSCOPED_POLICY_TYPE:
                problems.append(f"{package}: {product} is the unscoped policy type")
            if product in registry.enabled_product_ids():
                problems.append(f"{package}: {product} is already enabled by another package")
            if product in profiles:
                problems.append(f"{package}: a profile is listed for the disabled {product}")
        if loaded:
            problems.append(f"{package}: the library imported the disabled package: {loaded}")
        problems.extend(
            f"{package}: disabled, but {reference}"
            for reference in outside_references(package, library_dir, products_dir)
        )

    modules = {}
    for name in _package_modules(products_dir, package):
        try:
            modules[name] = importlib.import_module(name)
        except Exception as error:
            problems.append(f"{package}: {name} does not import: {error!r}")
    problems.extend(routing_hint_problems(package, modules, set(ids), registered=bool(count)))

    if state in ("enabled", "disabled"):
        problems.extend(
            _product_problems(package, state, manifests, modules, products_dir / package)
        )
    return state, problems


def _has_module(directory: Path, file_name: str) -> bool:
    """A module file, or a subpackage of the same name."""
    stem = file_name.removesuffix(".py")
    return (directory / file_name).is_file() or (directory / stem / "__init__.py").is_file()


def _product_problems(package: str, state: str, manifests, modules: dict, directory: Path) -> list:
    from policyextract.products import product_profiles
    from policyextract.registry import default_registry

    problems = [
        f"{package}: missing {name}" for name in PRODUCT_FILES if not _has_module(directory, name)
    ]
    if not any(_has_module(directory, name) for name in ROUTING_MODULES):
        problems.append(f"{package}: missing a routing module ({', '.join(ROUTING_MODULES)})")
    if [manifest.product_id for manifest in manifests] != [package]:
        problems.append(
            f"{package}: a product package declares one manifest, for {package!r}; it "
            f"declares {[manifest.product_id for manifest in manifests]}"
        )
        return problems
    manifest = manifests[0]
    profile_module = modules.get(f"{PRODUCTS_PACKAGE}.{package}.profile")
    profile_name = f"{package.upper()}_PROFILE"
    profile = getattr(profile_module, profile_name, None)
    if profile is None:
        return [*problems, f"{package}: no profile {profile_name} in profile.py"]
    if state == "enabled":
        if product_profiles._PROFILES.get(package) is not profile:
            problems.append(f"{package}: product_profiles does not list {profile_name}")
            return problems
        problems.extend(contract_problems(package, profile, default_registry()))
        return problems
    problems.extend(profile_problems(package, profile, manifest))
    module_name = f"{PRODUCTS_PACKAGE}.{package}.manifest"
    problems.extend(_would_be_registry_problems(package, module_name, manifests))
    return problems


# --- running against another tree ----------------------------------------------------


def run_package_contract(root: Path, packages: Iterable[str], python: str = sys.executable) -> dict:
    """Run the contract in a fresh interpreter on the library under ``root``.

    Returns ``{"library": <its directory>, "results": {package: {"state",
    "problems"}}}``. ``PYTHONPATH`` is dropped and ``-P`` keeps the working
    directory and this file's directory off ``sys.path``, so only ``root`` serves
    ``policyextract``.
    """
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    result = subprocess.run(
        [python, "-P", str(Path(__file__).resolve()), str(root), *packages],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=_TIMEOUT,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"the package contract run failed (exit code {result.returncode})\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return json.loads(result.stdout.splitlines()[-1])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", type=Path)
    parser.add_argument("packages", nargs="+")
    arguments = parser.parse_args(argv)
    root = arguments.root.resolve()
    sys.path.insert(0, str(root))
    import policyextract

    library = Path(policyextract.__file__).resolve().parent
    if library != (root / "policyextract").resolve():
        print(f"policyextract was imported from {library}, not from {root}", file=sys.stderr)
        return 2
    results = {}
    for package in arguments.packages:
        state, problems = package_contract(package)
        results[package] = {"state": state, "problems": problems}
    print(json.dumps({"library": str(library), "results": results}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
