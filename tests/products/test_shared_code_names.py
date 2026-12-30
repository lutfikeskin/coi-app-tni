"""Shared library code names no product (Milestone 3d Phase 3, design note step 5).

Only ``policyextract/products/`` may name a product id. Every other module asks
capability flags (``policyextract.registry.capabilities``), a product's schema
family, or the products layer (``policyextract.products.product_profiles``), so
adding or changing a product is an edit in its package.

The check is static. In each ``.py`` file under ``policyextract/`` outside
``policyextract/products/`` it reports, per enclosing definition:

* a string literal that contains a product id as a whole word (letters, digits
  and ``_`` do not continue it; so ``general_liability_limit`` is not a hit,
  while ``"bop"``, ``"umbrella/excess"`` and the dotted ``commercial_auto.x`` are);
* an import of a product package, ``policyextract.products.<id>...``, absolute
  or relative (``from ..products.<id> import x``, ``from ..products import <id>``).

The product ids are the registry's, plus the directory name of every product
package the registry does not list (a disabled, scaffolded product; Milestone 3d
Phase 4), so a new product is checked before it is enabled.

Docstrings are not read; comments are not in the syntax tree. Identifiers are
not read either: shared function and field names such as
``apply_commercial_auto_audits`` and ``has_general_liability`` name what the
code computes, not which product gets it.

``ALLOWED`` lists the names that remain, each with the reason it is not a
product decision, and exactly how many hits it has. The classifier prose is
frozen, so its counts are pinned too: a product-name branch added inside
``get_extract_all_prompt`` changes a count and fails. A new hit, in a listed
place or not, fails.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

import pytest

from policyextract.registry import default_manifest_sources, default_registry
from policyextract.registry.capabilities import UNSCOPED_POLICY_TYPE
from tests.products.package_contract import discover_product_packages

LIBRARY_ROOT = Path(__file__).resolve().parents[2] / "policyextract"
PRODUCTS_PACKAGE = "policyextract.products"

# Reasons, shared by the entries below.
_CLASSIFIER = (
    "the classifier's policy_type enum and its prose: the provider is asked to "
    "choose one of these values, so the prompt and the schema sent must list them"
)
_FAMILY = (
    "general_liability is also a coverage family and line-of-business value "
    "(CoverageFamily.GENERAL_LIABILITY, LineOfBusiness.GENERAL_LIABILITY); these "
    "hits read or write a coverage row's family, not a policy type"
)
_COMPAT_SCHEMAS = (
    "compatibility names of prompting.schemas (COMPLETE_POLICY_SCHEMA, "
    "PERSONAL_AUTO_*), re-exported lazily from the product packages; "
    "tests/library/test_moved_knowledge.py pins these lazy imports"
)
_RENTAL_LOOKUP = (
    "the RENTAL daily and maximum patterns are read through Commercial Auto's view "
    "for every policy type's results; the lookup and its entry in the shared cache "
    "identity are pinned by tests/products/test_product_cache.py::"
    "test_every_cross_product_lookup_in_shared_code_is_in_the_shared_identity"
)
_DISCOVERY = (
    "manifest discovery: the registry imports every manifest module in the registry's product order"
)
_PA_VALIDATOR = (
    "the old library path of Personal Auto's validator, which moved into its package "
    "in Milestone 3d Phase 3 and is re-exported here; a removable Milestone 9 shim "
    "since Milestone 4: nothing in the library imports through it and no cache "
    "digest hashes it; the path is pinned by the import-boundary, moved-knowledge "
    "and profile tests"
)
_MESSAGE = (
    "an example of a namespaced product-extension key in an error message; messages do not change"
)

# (file relative to policyextract/, enclosing definition) -> (product id -> count, reason)
ALLOWED: dict[tuple[str, str], tuple[dict[str, int], str]] = {
    ("prompting/prompts.py", "CLASSIFY_POLICY_PROMPT"): (
        {
            "personal_auto": 1,
            "commercial_auto": 4,
            "general_liability": 1,
            "bop": 2,
            "commercial_package": 3,
            "umbrella": 4,
            "motor_truck_cargo": 2,
        },
        _CLASSIFIER,
    ),
    ("prompting/prompts.py", "get_extract_all_prompt"): (
        {
            "personal_auto": 1,
            "commercial_auto": 2,
            "general_liability": 1,
            "bop": 1,
            "commercial_package": 2,
            "umbrella": 1,
            "motor_truck_cargo": 1,
        },
        _CLASSIFIER,
    ),
    ("prompting/decision_questions.py", "CLASSIFICATION_QUESTIONS"): (
        {
            "personal_auto": 1,
            "commercial_auto": 1,
            "general_liability": 1,
            "bop": 1,
            "commercial_package": 1,
            "umbrella": 1,
            "motor_truck_cargo": 1,
        },
        _CLASSIFIER,
    ),
    ("prompting/schemas.py", "CLASSIFICATION_SCHEMA"): (
        {
            "personal_auto": 1,
            "commercial_auto": 1,
            "general_liability": 1,
            "bop": 1,
            "commercial_package": 1,
            "umbrella": 1,
            "motor_truck_cargo": 1,
        },
        _CLASSIFIER,
    ),
    ("prompting/schemas.py", "_FAMILY_ENUM"): ({"general_liability": 1}, _FAMILY),
    ("prompting/schemas.py", "__getattr__"): (
        {"commercial_auto": 1, "personal_auto": 1},
        _COMPAT_SCHEMAS,
    ),
    ("catalog/types.py", "LineOfBusiness"): ({"general_liability": 1}, _FAMILY),
    ("catalog/types.py", "CoverageFamily"): ({"general_liability": 1}, _FAMILY),
    ("pipeline/coverage_backfill.py", "_derive_flat_targets"): (
        {"general_liability": 3},
        _FAMILY,
    ),
    ("pipeline/extraction_assembly.py", "compute_summaries"): (
        {"general_liability": 1},
        _FAMILY,
    ),
    ("ontology/normalization.py", "normalize_extracted_coverages"): (
        {"commercial_auto": 1},
        _RENTAL_LOOKUP,
    ),
    ("pipeline/cache_version.py", "_SHARED_CROSS_PRODUCT_LOOKUPS"): (
        {"commercial_auto": 1},
        _RENTAL_LOOKUP,
    ),
    ("registry/__init__.py", "default_manifest_sources"): (
        {"commercial_auto": 1, "general_liability": 1, "personal_auto": 1},
        _DISCOVERY,
    ),
    ("validation/personal_auto.py", "<module>"): (
        {"personal_auto": 1},
        _PA_VALIDATOR,
    ),
    ("model/_support.py", "_normalize_product_extensions"): (
        {"commercial_auto": 1},
        _MESSAGE,
    ),
}


def product_ids() -> frozenset[str]:
    """Every manifest's product id except the unscoped policy type."""
    ids = {manifest.product_id for manifest in default_registry().manifests}
    return frozenset(ids - {UNSCOPED_POLICY_TYPE})


def disabled_package_ids(products_dir: Path) -> frozenset[str]:
    """The product ids of the packages under ``products_dir`` the registry does not list.

    A disabled (scaffolded, unlisted) product is in no registry manifest, so
    ``product_ids`` misses it; the package contract requires its directory to name
    its product. Shared code must not name it either, before or after it is enabled.
    """
    if not products_dir.is_dir():
        return frozenset()
    listed = {name.split(".")[2] for name, _manifests in default_manifest_sources()}
    return frozenset(set(discover_product_packages(products_dir)) - listed)


def _docstring_constants(tree: ast.AST) -> set[int]:
    """ids of string constants that are a whole expression statement (docstrings)."""
    return {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }


def _owner_of(stack: list[str], statement: ast.stmt | None) -> str:
    if stack:
        return ".".join(stack)
    if isinstance(statement, ast.Assign):
        for target in statement.targets:
            if isinstance(target, ast.Name):
                return target.id
    if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
        return statement.target.id
    return "<module>"


def _imported_modules(node: ast.AST, package: str) -> list[str]:
    """Absolute names a node imports; ``package`` resolves relative imports."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    if node.level == 0:
        module = node.module
    else:
        parts = package.split(".")
        if node.level > len(parts):
            return []
        base = parts[: len(parts) - node.level + 1]
        module = ".".join([*base, node.module] if node.module else base)
    if not module:
        return []
    return [module, *(f"{module}.{alias.name}" for alias in node.names)]


def names_in_source(
    source: str, ids: frozenset[str], package: str = "policyextract"
) -> Counter[tuple[str, str]]:
    """``(owner, product id) -> hits`` in one module's source.

    ``package`` is the module's package (``policyextract.pipeline`` for
    ``policyextract/pipeline/x.py``); relative imports resolve against it.
    """
    tree = ast.parse(source)
    docstrings = _docstring_constants(tree)
    words = re.compile(
        r"(?<![A-Za-z0-9_])("
        + "|".join(sorted(map(re.escape, ids), key=len, reverse=True))
        + r")(?![A-Za-z0-9_])"
    )
    hits: Counter[tuple[str, str]] = Counter()

    def visit(node: ast.AST, stack: list[str], statement: ast.stmt | None) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            stack = [*stack, node.name]
        if isinstance(node, ast.stmt) and not stack:
            statement = node
        owner = _owner_of(stack, statement)
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ):
            for match in words.finditer(node.value):
                hits[(owner, match.group(1))] += 1
        for module in _imported_modules(node, package):
            parts = module.split(".")
            if module.startswith(PRODUCTS_PACKAGE + ".") and len(parts) > 2 and parts[2] in ids:
                hits[(owner, parts[2])] += 1
                break
        for child in ast.iter_child_nodes(node):
            visit(child, stack, statement)

    visit(tree, [], None)
    return hits


def shared_files(root: Path = LIBRARY_ROOT) -> list[Path]:
    products = root / "products"
    return sorted(
        path
        for path in root.rglob("*.py")
        if "__pycache__" not in path.parts and not path.is_relative_to(products)
    )


def package_of(path: Path, root: Path) -> str:
    """The package of a module under ``root``, which stands for ``policyextract``."""
    return ".".join(["policyextract", *path.parent.relative_to(root).parts])


def unexpected_names(
    root: Path = LIBRARY_ROOT,
    ids: frozenset[str] | None = None,
    allowed=ALLOWED,
) -> list[str]:
    """``file:owner: id xN`` for every hit beyond the allowlist."""
    if ids is None:
        ids = product_ids() | disabled_package_ids(root / "products")
    problems = []
    for path in shared_files(root):
        relative = path.relative_to(root).as_posix()
        for (owner, product_id), count in sorted(
            names_in_source(path.read_text(encoding="utf-8"), ids, package_of(path, root)).items()
        ):
            allowed_ids, _reason = allowed.get((relative, owner), ({}, ""))
            if product_id not in allowed_ids:
                problems.append(f"{relative}:{owner}: {product_id} x{count}")
                continue
            limit = allowed_ids[product_id]
            if count != limit:
                problems.append(f"{relative}:{owner}: {product_id} x{count}, allowed {limit}")
    return problems


def test_shared_library_code_names_no_product_beyond_the_allowlist():
    assert unexpected_names() == []


def test_every_allowlist_entry_is_still_needed():
    ids = product_ids()
    found: dict[tuple[str, str], Counter] = {}
    for path in shared_files():
        relative = path.relative_to(LIBRARY_ROOT).as_posix()
        for (owner, product_id), count in names_in_source(
            path.read_text(encoding="utf-8"), ids, package_of(path, LIBRARY_ROOT)
        ).items():
            found.setdefault((relative, owner), Counter())[product_id] += count
    for place, (allowed_ids, reason) in ALLOWED.items():
        assert reason, place
        assert place in found, place
        assert set(found[place]) == set(allowed_ids), (place, dict(found[place]))


def test_the_product_ids_are_the_classifiers_policy_types():
    from policyextract.prompting.schemas import CLASSIFICATION_SCHEMA

    enum = set(CLASSIFICATION_SCHEMA["properties"]["policy_type"]["enum"])
    assert product_ids() == enum - {UNSCOPED_POLICY_TYPE}


# --- negative probe ------------------------------------------------------------------

_PROBE_IDS = frozenset({"alpha_line", "beta"})


@pytest.mark.parametrize(
    "source",
    [
        'def gate(policy_type):\n    return policy_type in {"alpha_line", "other"}\n',
        'def gate(policy_type):\n    return policy_type == "beta"\n',
        'BLOCK = """\n    Focus on beta limits.\n"""\n',
        "def hook():\n    from policyextract.products.alpha_line import schema\n",
        "import policyextract.products.beta.manifest\n",
        'HOOK = "policyextract.products.beta.validators:validate"\n',
        'def label(policy_type):\n    return f"{policy_type} is not alpha_line.x"\n',
    ],
)
def test_the_check_reports_each_spelling(tmp_path, source):
    (tmp_path / "shared.py").write_text(source, encoding="utf-8")
    (tmp_path / "products" / "alpha_line").mkdir(parents=True)
    (tmp_path / "products" / "alpha_line" / "owned.py").write_text(
        'NAME = "alpha_line"\n', encoding="utf-8"
    )
    problems = unexpected_names(tmp_path, _PROBE_IDS, allowed={})
    assert problems and all(problem.startswith("shared.py:") for problem in problems)


@pytest.mark.parametrize(
    ("relative_path", "source"),
    [
        ("pipeline/shared.py", "from ..products.alpha_line import x\n"),
        ("pipeline/shared.py", "def hook():\n    from ..products import beta\n"),
        ("pipeline/shared.py", "from ..products.beta.schema import S\n"),
        ("shared.py", "from .products.alpha_line import x\n"),
        ("shared.py", "from .products import beta\n"),
    ],
)
def test_the_check_reports_a_relative_import_of_a_product_package(tmp_path, relative_path, source):
    target = tmp_path / relative_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    problems = unexpected_names(tmp_path, _PROBE_IDS, allowed={})
    assert problems and all(problem.startswith(relative_path + ":") for problem in problems)


def test_a_relative_import_of_a_shared_module_is_not_a_hit(tmp_path):
    (tmp_path / "pipeline").mkdir()
    (tmp_path / "pipeline" / "shared.py").write_text(
        "from ..registry import capabilities\nfrom . import beta_tools\n", encoding="utf-8"
    )
    assert unexpected_names(tmp_path, _PROBE_IDS, allowed={}) == []


@pytest.mark.parametrize(
    "source",
    [
        '"""A docstring may name alpha_line."""\n',
        "# A comment may name beta.\n",
        'FIELD = "alpha_line_limit"\n',
        "def apply_alpha_line_audits():\n    return None\n",
        'NAME = "betamax"\n',
    ],
)
def test_the_check_ignores_what_is_not_a_product_id(tmp_path, source):
    (tmp_path / "shared.py").write_text(source, encoding="utf-8")
    assert unexpected_names(tmp_path, _PROBE_IDS, allowed={}) == []


def test_a_count_beyond_the_allowlist_is_reported(tmp_path):
    (tmp_path / "shared.py").write_text(
        'ENUM = ["beta"]\nOTHER = ["beta", "beta"]\n', encoding="utf-8"
    )
    allowed = {
        ("shared.py", "ENUM"): ({"beta": 1}, "probe"),
        ("shared.py", "OTHER"): ({"beta": 1}, "probe"),
    }
    assert unexpected_names(tmp_path, _PROBE_IDS, allowed=allowed) == [
        "shared.py:OTHER: beta x2, allowed 1"
    ]


def test_a_product_branch_added_to_the_prompt_builder_is_reported(tmp_path):
    """The classifier prose owners are pinned, so a branch inside them still fails."""
    source = (LIBRARY_ROOT / "prompting" / "prompts.py").read_text(encoding="utf-8")
    anchor = '    prompt_policy_type = user_policy_type or scoped_policy_type or "unknown"\n'
    assert source.count(anchor) == 1
    branch = (
        '    if scoped_policy_type == "umbrella":\n        registry_text = registry_text + ""\n'
    )
    (tmp_path / "prompting").mkdir()
    (tmp_path / "prompting" / "prompts.py").write_text(
        source.replace(anchor, anchor + branch), encoding="utf-8"
    )
    assert unexpected_names(tmp_path) == [
        "prompting/prompts.py:get_extract_all_prompt: umbrella x2, allowed 1"
    ]


def test_every_allowlist_entry_pins_its_count():
    for place, (allowed_ids, _reason) in ALLOWED.items():
        for product_id, count in allowed_ids.items():
            assert isinstance(count, int) and count > 0, (place, product_id, count)


def test_a_disabled_package_id_is_checked_before_it_is_enabled(tmp_path):
    (tmp_path / "products" / "unlisted_probe").mkdir(parents=True)
    (tmp_path / "products" / "unlisted_probe" / "manifest.py").write_text(
        'PRODUCT_ID = "unlisted_probe"\n', encoding="utf-8"
    )
    (tmp_path / "shared.py").write_text(
        'def gate(policy_type):\n    return policy_type == "unlisted_probe"\n', encoding="utf-8"
    )
    assert disabled_package_ids(tmp_path / "products") == {"unlisted_probe"}
    assert unexpected_names(tmp_path, allowed={}) == ["shared.py:gate: unlisted_probe x1"]
