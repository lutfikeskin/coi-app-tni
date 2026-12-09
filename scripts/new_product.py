"""Scaffold a disabled product module of the extraction library.

    python scripts/new_product.py <product_id> [--dry-run] [--root PATH]
                                               [--replace-legacy-stub]

It creates ``policyextract/products/<product_id>/`` (``__init__.py``, ``VERSION``
at 0.1.0, ``manifest.py``, ``schema.py``, ``prompts.py``, ``routing.py``,
``profile.py`` and a skeleton ``validators.py``) and
``tests/products/<product_id>/`` (one placeholder test that fails until the
validators are written, and an empty replay-case list), then prints the steps
that follow.

The new product is disabled. A product module is enabled only when its manifest
module is listed in ``policyextract.registry.default_manifest_sources()`` and its
profile in ``policyextract.products.product_profiles``; the script edits neither,
and no library code imports a product package it does not list. So no generated
coverage view, routing hint, profile lookup, capability, cache identity or
``AUTO_POLICY_TYPES`` sees the new package, and nothing another product extracts
changes. The skeleton validator gives every result a WARNING finding
(``VALIDATORS_NOT_WRITTEN``), so a result of the product can never PASS.

The script writes new files only: it refuses an id that is taken, and refuses to
overwrite anything. ``--dry-run`` lists the files and writes nothing. ``--root``
(default: this repository) is the tree to scaffold into; the library is imported
from it to read the registry. It uses the standard library and ``policyextract``
only. The templates are below, in this file; they hold no form or standard text.
"""

from __future__ import annotations

import argparse
import ast
import importlib
import keyword
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
INITIAL_VERSION = "0.1.0"
MAX_PRODUCT_ID_LENGTH = 40
# Lowercase snake_case: a letter first, single underscores between parts.
_PRODUCT_ID_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
# Ids that cannot name a package directory. The Windows reserved device names: a
# directory named like a device cannot be created or removed normally on Windows.
# And "products", which would make policyextract/products/products.
RESERVED_PRODUCT_IDS = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{digit}" for digit in range(10)),
        *(f"lpt{digit}" for digit in range(10)),
        "products",
    }
)
# The reason code of the skeleton validator's one finding.
PLACEHOLDER_REASON_CODE = "VALIDATORS_NOT_WRITTEN"
_PLACEHOLDER_MARK = re.compile(r"\{\{[a-z_]+\}\}")
# Tests that pin the product packages or the library's module inventory. They fail
# as soon as the scaffolded package exists, enabled or not, until the change that
# adds the package updates them: (test node id, what to update).
PINNED_TESTS = (
    (
        "tests/products/test_product_boundaries.py::"
        "test_the_product_packages_are_the_registered_products_and_the_legacy_stubs",
        "add the package to the pinned product packages",
    ),
    (
        "tests/catalog/test_registry_builder.py::test_manifests_import_only_the_catalog_types",
        "add the package to the pinned manifest packages",
    ),
    (
        "tests/library/test_moved_knowledge.py::"
        "test_every_moved_library_module_has_an_identity_test",
        "list the package's modules in _LIBRARY_MODULES_WITHOUT_A_PAIR",
    ),
)


class ScaffoldError(Exception):
    """The scaffold was refused; the message says why."""


# --- the product id ----------------------------------------------------------------


def product_id_syntax_problems(product_id: str) -> list[str]:
    """Why ``product_id`` cannot name a product package; empty when it can."""
    if not isinstance(product_id, str) or not product_id:
        return ["the product id is empty"]
    problems = []
    if not product_id.isascii() or not _PRODUCT_ID_RE.fullmatch(product_id):
        problems.append(
            f"{product_id!r} is not lowercase snake_case (a letter, then letters, digits "
            "and single underscores; no path separators, dots or spaces)"
        )
    elif not product_id.isidentifier():
        problems.append(f"{product_id!r} is not a valid Python identifier")
    if keyword.iskeyword(product_id) or keyword.issoftkeyword(product_id):
        problems.append(f"{product_id!r} is a Python keyword")
    if product_id == "products":
        problems.append(
            f"{product_id!r} is a reserved id: it would make policyextract/products/products"
        )
    elif product_id in RESERVED_PRODUCT_IDS:
        problems.append(
            f"{product_id!r} is a reserved id: a Windows device name, which cannot name "
            "a directory that Windows creates or removes normally"
        )
    if len(product_id) > MAX_PRODUCT_ID_LENGTH:
        problems.append(f"{product_id!r} is longer than {MAX_PRODUCT_ID_LENGTH} characters")
    return problems


@dataclass(frozen=True)
class KnownNames:
    """The names the library already gives a meaning to."""

    enabled_products: frozenset[str]
    legacy_stubs: frozenset[str]
    unscoped_policy_type: str
    classifier_policy_types: frozenset[str]
    family_values: frozenset[str]

    @classmethod
    def from_library(cls) -> KnownNames:
        """Read them from the imported ``policyextract`` (see ``load_library``)."""
        from policyextract.catalog import iter_families
        from policyextract.prompting.schemas import CLASSIFICATION_SCHEMA
        from policyextract.registry import default_registry
        from policyextract.registry.capabilities import UNSCOPED_POLICY_TYPE

        manifests = default_registry().manifests
        return cls(
            enabled_products=frozenset(m.product_id for m in manifests if m.status == "enabled"),
            legacy_stubs=frozenset(m.product_id for m in manifests if m.status != "enabled"),
            unscoped_policy_type=UNSCOPED_POLICY_TYPE,
            classifier_policy_types=frozenset(
                CLASSIFICATION_SCHEMA["properties"]["policy_type"]["enum"]
            ),
            family_values=frozenset(
                definition.family
                for _module, definitions in iter_families()
                for definition in definitions
            ),
        )

    def replaceable_stubs(self) -> frozenset[str]:
        return self.legacy_stubs - {self.unscoped_policy_type}


def product_id_problems(
    product_id: str, known: KnownNames, *, replace_legacy_stub: bool = False
) -> list[str]:
    """Why ``product_id`` is taken by the library; empty when it is free.

    A legacy stub's policy type (for example a classifier policy type without a
    product module) may be scaffolded only with ``replace_legacy_stub``, because the
    new product is meant to replace that stub once it is enabled.
    """
    if product_id == known.unscoped_policy_type:
        return [f"{product_id!r} is the unscoped policy type, which no product may take"]
    if product_id in known.enabled_products:
        return [f"{product_id!r} is already an enabled product"]
    if product_id in known.replaceable_stubs():
        if replace_legacy_stub:
            return []
        return [
            f"{product_id!r} is a legacy stub policy type; pass --replace-legacy-stub if "
            "this product is meant to replace the stub"
        ]
    problems = []
    if replace_legacy_stub:
        problems.append(
            f"--replace-legacy-stub was given, but {product_id!r} is not a legacy stub "
            f"(the stubs: {', '.join(sorted(known.replaceable_stubs()))})"
        )
    if product_id in known.classifier_policy_types:
        problems.append(f"{product_id!r} is a classifier policy type")
    if product_id in known.family_values:
        problems.append(f"{product_id!r} is a coverage family value of the catalog")
    return problems


# Shared definitions whose string literal is a catalog value an id may also be, as
# (file relative to policyextract/, enclosing definition). A hit there only means the
# id is that value; tests/products/test_shared_code_names.py lists such a place in
# ALLOWED with a reason saying so, as its _FAMILY reason does for general_liability.
CATALOG_VALUE_OWNERS = frozenset({("catalog/types.py", "LineOfBusiness")})


def _literal_hits(library_dir: Path, product_id: str) -> list[tuple[str, int, str]]:
    """``(file, line, enclosing definition)`` of each shared literal naming the id."""
    word = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(product_id)}(?![A-Za-z0-9_])")
    products_dir = library_dir / "products"
    hits = []
    for path in sorted(library_dir.rglob("*.py")):
        if "__pycache__" in path.parts or path.is_relative_to(products_dir):
            continue
        relative = path.relative_to(library_dir).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = {
            id(node.value)
            for node in ast.walk(tree)
            if isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        }
        # (node, its enclosing class or function, dotted; "<module>" at the top)
        pending: list[tuple[ast.AST, str]] = [(tree, "<module>")]
        while pending:
            node, owner = pending.pop()
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                owner = node.name if owner == "<module>" else f"{owner}.{node.name}"
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstrings
                and word.search(node.value)
            ):
                hits.append((relative, node.lineno, owner))
            pending.extend((child, owner) for child in ast.iter_child_nodes(node))
    return sorted(hits)


def shared_literal_hits(library_dir: Path, product_id: str) -> list[str]:
    """``file:line`` of string literals in shared library code naming ``product_id``.

    The rule of tests/products/test_shared_code_names.py: a whole word in a string
    literal that is not a docstring, in a ``.py`` file outside ``products/``. That
    check reads disabled packages too, so each hit fails it as soon as the package
    exists.
    """
    return [f"{path}:{line}" for path, line, _owner in _literal_hits(library_dir, product_id)]


def shared_name_note(library_dir: Path, product_id: str, *, dry_run: bool) -> str | None:
    """The ``Note:`` line for an id shared library code already names, or None.

    Checked before anything is written, so ``--dry-run`` shows it too. When every hit
    is the definition of a catalog value (``CATALOG_VALUE_OWNERS``, for example
    ``LineOfBusiness.WORKERS_COMP``), the id can stay: the shared-code-name check
    needs an ALLOWED entry for that place, as general_liability has. Any other hit
    means the id is a word shared code uses, so another id is needed.
    """
    hits = _literal_hits(library_dir, product_id)
    if not hits:
        return None
    where = ", ".join(f"{path}:{line}" for path, line, _owner in hits)
    check = "tests/products/test_shared_code_names.py"
    fails = (
        f"{check} would fail as soon as the package exists, while it is still disabled,"
        if dry_run
        else f"{check} fails now, while the package is disabled,"
    )
    if all((path, owner) in CATALOG_VALUE_OWNERS for path, _line, owner in hits):
        counts: dict[tuple[str, str], int] = {}
        for path, _line, owner in hits:
            counts[(path, owner)] = counts.get((path, owner), 0) + 1
        entries = "; ".join(
            f"ALLOWED[{place!r}] gains {product_id!r}: {count}"
            for place, count in sorted(counts.items())
        )
        return (
            f"Note: {product_id!r} is a catalog value that shared library code defines as a "
            f"string literal ({where}); {fails} until its allowlist lists that place with "
            "a reason saying the hit is the catalog value, not a policy type, as the _FAMILY "
            f"reason does for general_liability ({entries}). Add that entry in the change "
            "that adds the package; the id itself can stay."
        )
    return (
        f"Note: shared library code already uses {product_id!r} as a word in string "
        f"literals ({where}); {fails} and keeps failing: choose another id."
    )


# --- templates ---------------------------------------------------------------------

_INIT = '''"""{{title}} product module, scaffolded; disabled until listed in the registry."""
'''

_MANIFEST = '''"""{{title}} manifest: which catalog codes the product uses, as data.

Scaffolded by scripts/new_product.py. The product is disabled: no library code
imports this module until it is listed in
``policyextract.registry.default_manifest_sources()``, which is what enables it
(docs/EXTRACTION.md, "Adding a product module"). Until then no generated view,
routing hint, capability, cache identity or ``AUTO_POLICY_TYPES`` sees it.

The manifest admits no coverage code yet: its constraint allows no family and it
has no lines. Add one ``LineUsage`` per line holding a ``CoverageUsage`` for each
catalog code the product uses (``policyextract/catalog/families/``), and allow
their families in ``legacy_constraint``; ``build_registry`` refuses usages that
differ from the codes the constraint admits.
"""

from __future__ import annotations

from policyextract.catalog.types import LegacyConstraint, ProductManifest, read_version_file

PRODUCT_ID = "{{product_id}}"

MANIFEST = ProductManifest(
    product_id=PRODUCT_ID,
    version=read_version_file(__package__),
    # The status the product has once its module is listed; listing it enables it.
    status="enabled",
    composition="monoline",
    lines=(),
    capabilities=frozenset(),
    validators=("policyextract.products.{{product_id}}.validators:validate_{{product_id}}",),
    legacy_constraint=LegacyConstraint(allowed_families=()),
)

MANIFESTS = (MANIFEST,)
'''

_SCHEMA = '''"""{{title}} full-policy response schema.

Scaffolded by scripts/new_product.py from the shared schema pieces in
``policyextract.prompting.schemas``: the classification, the base declarations and
the base coverage rows. Add the product's own fields here. Only the shared result
sections (policy, compliance, coverages, vehicles, drivers) reach the result today:
the pipeline drops any other top-level section the provider returns (docs/EXTRACTION.md,
"Adding a product module", step 4). Key order is part of the request contract, so an
edit here changes the product's request digests.
"""

from policyextract.prompting.schemas import (
    _BASE_COVERAGE_ITEM_PROPS,
    _BASE_DECLARATIONS_FIELDS,
    _BASE_DECLARATIONS_REQUIRED,
    CLASSIFICATION_SCHEMA,
)

{{constant}}_POLICY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "classification": CLASSIFICATION_SCHEMA,
        "policy": {
            "type": "OBJECT",
            "properties": dict(_BASE_DECLARATIONS_FIELDS),
            "required": list(_BASE_DECLARATIONS_REQUIRED),
        },
        "coverages": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": dict(_BASE_COVERAGE_ITEM_PROPS),
            },
        },
    },
    "required": ["classification", "policy", "coverages"],
}
'''

_PROMPTS = '''"""{{title}} full-policy prompt pieces.

Scaffolded by scripts/new_product.py. ``{{product_id}}_full_policy_prompt_spec``
reads the constants below when it is called, so the shared prompt builder sees
this module's current values. Write the scope block in our own words for the
product's documents; never paste form or standard text into it. The confidence
fields are the base declarations fields with a ``_confidence`` sibling.
"""

from policyextract.prompting.prompts import FullPolicyPromptSpec

{{constant}}_SCOPE_BLOCK = """
    --- POLICY DETAILS ---
    - Extract every coverage shown with its limits and deductibles.
    - Return an empty coverages array when the document shows no coverage.
    """

{{constant}}_CONFIDENCE_FIELDS = (
    "policy_number",
    "effective_date",
    "expiration_date",
    "premium",
    "insured_name",
    "carrier_name",
    "underwriter_name",
)

{{constant}}_OUTPUT_KEYS = "classification, policy, coverages"


def {{product_id}}_full_policy_prompt_spec() -> FullPolicyPromptSpec:
    return FullPolicyPromptSpec(
        scope_block={{constant}}_SCOPE_BLOCK,
        confidence_fields={{constant}}_CONFIDENCE_FIELDS,
        ntl_guidance="",
        compliance_block="",
        output_keys={{constant}}_OUTPUT_KEYS,
        compliance_note="",
    )
'''

_ROUTING = '''"""{{title}} document routing: policy-text hints, as data.

Scaffolded by scripts/new_product.py with no hint. A hint
(``policyextract.registry.text_hints.PolicyTextHint``) routes a document whose
early-page text holds one phrase of each of its groups to this product. Nothing
reads ``POLICY_TEXT_HINTS`` until the product is enabled and its hints are placed
in ``policyextract.products.product_profiles.POLICY_LINE_HINTS``, whose order
decides between products.
"""

from policyextract.registry.text_hints import PolicyTextHint

POLICY_TEXT_HINTS: tuple[PolicyTextHint, ...] = ()
'''

_PROFILE = '''"""{{title}} product profile behind ExtractionProductProfile.

Scaffolded by scripts/new_product.py with the smallest hook set: no targeted
verification (the verification hooks return nothing, and without
``verification_metadata`` / ``cached_verification_metadata`` results carry no
``verification`` block), no routing matchers and no
``supported_document_types``, so every document type resolves. Nothing imports
this module until the product is enabled and the profile is listed in
``policyextract.products.product_profiles``.
"""

from __future__ import annotations

from dataclasses import dataclass

from policyextract.prompting.coverage_registry_minify import get_cached_registry_json

from . import schema
from .manifest import PRODUCT_ID
from .prompts import {{product_id}}_full_policy_prompt_spec
from .validators import validate_{{product_id}}


@dataclass(frozen=True)
class {{class_prefix}}ProductProfile:
    policy_type: str = PRODUCT_ID

    def response_schema(self, extraction_goal: str) -> dict:
        # Read at call time, so the module attribute is the one source.
        return schema.{{constant}}_POLICY_SCHEMA

    def compact_registry_json(self) -> str:
        return get_cached_registry_json(self.policy_type)

    def prompt_scope(self) -> str:
        return self.policy_type

    def full_policy_prompt_spec(self):
        return {{product_id}}_full_policy_prompt_spec()

    def validate_and_enrich(self, final_result: dict, context, processor) -> None:
        return None

    def validate_result(self, final_result: dict, context=None, processor=None):
        return validate_{{product_id}}(final_result, context, processor)

    def verification_targets(self, final_result: dict, validation):
        return ()

    def build_targeted_verification_request(self, targets, **kwargs):
        return None

    def apply_targeted_verification(self, text, final_result: dict, targets, *, page_count):
        return None

    def evaluation_requirements(self) -> dict:
        return {"requires_live_fixture": True, "product": self.policy_type}


{{constant}}_PROFILE = {{class_prefix}}ProductProfile()
'''

_VALIDATORS = '''"""{{title}} validators: a skeleton that never lets a result pass.

Scaffolded by scripts/new_product.py. Until the real checks are written, every
result gets one WARNING finding, ``VALIDATORS_NOT_WRITTEN``, so its system review
is REVIEW, never PASS. Replace ``validate_{{product_id}}`` with deterministic
checks, usually composed from ``policyextract.validation.rules`` (``ProductRules``
and ``validate_with_rules``), then replace the placeholder test in
tests/products/{{product_id}}/test_validators.py with tests of those checks.
Messages stay static: a finding never holds a policy value.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from policyextract.validation.result import (
    ValidationFinding,
    ValidationResult,
    register_validation_code,
)

# Registered, so a review summary names the code instead of reporting the
# validation metadata as malformed.
VALIDATORS_NOT_WRITTEN = register_validation_code("{{placeholder_code}}")

_NOT_WRITTEN_MESSAGE = (
    "The validators of this product are not written yet, so every result needs review."
)


def validate_{{product_id}}(
    final_result: Mapping[str, Any], context: Any = None, processor: Any = None
) -> ValidationResult:
    """Return the skeleton's one finding; the result is not read."""
    del final_result, context, processor
    return ValidationResult(
        (
            ValidationFinding(
                severity="WARNING",
                code=VALIDATORS_NOT_WRITTEN,
                field_path="validation",
                entity_key=None,
                message=_NOT_WRITTEN_MESSAGE,
            ),
        )
    )


__all__ = ["VALIDATORS_NOT_WRITTEN", "validate_{{product_id}}"]
'''

_TESTS_INIT = '''"""Tests of the {{title}} product module."""
'''

_TEST_VALIDATORS = '''"""Tests of the {{title}} validators.

Scaffolded by scripts/new_product.py with one placeholder test, which fails while
the validators are the skeleton. Replace it with tests of the real checks, on
synthetic payloads only.
"""

import pytest

from policyextract.products.{{product_id}}.validators import validate_{{product_id}}


def test_the_{{product_id}}_validators_are_written():
    result = validate_{{product_id}}({}, None, None)
    if "{{placeholder_code}}" in {finding.code for finding in result.findings}:
        pytest.fail(
            "Placeholder: the {{product_id}} validators are not written yet. Write real "
            "validators in policyextract/products/{{product_id}}/validators.py and "
            "replace this test with tests of them."
        )
'''

_REPLAY_CASES = '''"""Replay cases of the {{title}} product module: none until it is enabled.

A replay case is a synthetic PDF text plus the provider responses the pipeline
asks for (``ReplayCase`` in tests/library/test_pipeline_replay.py), frozen with
its result hash and request digests. When the product is enabled, its cases join
``CASES`` and ``FROZEN`` there, and their ids are listed here and under
``CASES_BY_PRODUCT["{{product_id}}"]``.
"""

REPLAY_CASE_IDS: tuple[str, ...] = ()
'''

# Paths are relative to the root, with "{{product_id}}" in them; order is the
# order the files are written and listed.
_TEMPLATES: tuple[tuple[str, str], ...] = (
    ("policyextract/products/{{product_id}}/__init__.py", _INIT),
    ("policyextract/products/{{product_id}}/VERSION", INITIAL_VERSION + "\n"),
    ("policyextract/products/{{product_id}}/manifest.py", _MANIFEST),
    ("policyextract/products/{{product_id}}/schema.py", _SCHEMA),
    ("policyextract/products/{{product_id}}/prompts.py", _PROMPTS),
    ("policyextract/products/{{product_id}}/routing.py", _ROUTING),
    ("policyextract/products/{{product_id}}/profile.py", _PROFILE),
    ("policyextract/products/{{product_id}}/validators.py", _VALIDATORS),
    ("tests/products/{{product_id}}/__init__.py", _TESTS_INIT),
    ("tests/products/{{product_id}}/test_validators.py", _TEST_VALIDATORS),
    ("tests/products/{{product_id}}/replay_cases.py", _REPLAY_CASES),
)
# The directories the scaffold creates, relative to the root.
_NEW_DIRECTORIES = ("policyextract/products/{{product_id}}", "tests/products/{{product_id}}")
# Directories that must already exist under the root.
_REQUIRED_DIRECTORIES = ("policyextract/products", "tests/products")


def _render(template: str, product_id: str) -> str:
    values = {
        "product_id": product_id,
        "title": " ".join(part.capitalize() for part in product_id.split("_")),
        "constant": product_id.upper(),
        "class_prefix": "".join(part.capitalize() for part in product_id.split("_")),
        "placeholder_code": PLACEHOLDER_REASON_CODE,
    }
    for name, value in values.items():
        template = template.replace("{{" + name + "}}", value)
    leftover = _PLACEHOLDER_MARK.search(template)
    if leftover:
        raise ScaffoldError(f"template placeholder {leftover.group(0)} has no value")
    return template


def planned_files(product_id: str) -> dict[str, str]:
    """``relative path -> content`` of every file the scaffold writes, in order."""
    files = {}
    for path, template in _TEMPLATES:
        content = _render(template, product_id)
        if "\r" in content or not content.endswith("\n"):
            raise ScaffoldError(f"template {path} must use LF line endings and end with one")
        files[_render(path, product_id)] = content
    return files


def existing_targets(root: Path, product_id: str) -> list[str]:
    """Paths the scaffold would need that already exist (a package, module or file)."""
    candidates = []
    for directory in _NEW_DIRECTORIES:
        relative = _render(directory, product_id)
        candidates.extend((relative, relative + ".py"))
    candidates.extend(planned_files(product_id))
    return [relative for relative in candidates if (root / relative).exists()]


# --- writing -----------------------------------------------------------------------


def check_root(root: Path) -> None:
    missing = [relative for relative in _REQUIRED_DIRECTORIES if not (root / relative).is_dir()]
    if missing:
        raise ScaffoldError(f"{root} is not a repository root: missing {', '.join(missing)}")


def load_library(root: Path) -> None:
    """Import ``policyextract`` from ``root``, or refuse if another copy is loaded."""
    library_dir = (root / "policyextract").resolve()
    if "policyextract" not in sys.modules:
        sys.path.insert(0, str(root))
    library = importlib.import_module("policyextract")
    loaded_from = Path(library.__file__).resolve().parent
    if loaded_from != library_dir:
        raise ScaffoldError(
            f"policyextract was imported from {loaded_from}, not from the root {root}"
        )


def write_files(root: Path, product_id: str, files: dict[str, str]) -> None:
    """Create the new directories and files; never overwrite, undo on failure."""
    created: list[Path] = []
    try:
        for directory in _NEW_DIRECTORIES:
            path = root / _render(directory, product_id)
            path.mkdir()
            created.append(path)
        for relative, content in files.items():
            path = root / relative
            with path.open("xb") as handle:
                created.append(path)
                handle.write(content.encode("utf-8"))
    except OSError:
        for path in reversed(created):
            if path.is_dir():
                path.rmdir()
            elif path.exists():
                path.unlink()
        raise


def next_steps(product_id: str, known: KnownNames, *, replace_legacy_stub: bool) -> list[str]:
    package = f"policyextract/products/{product_id}"
    constant = product_id.upper()
    enable = [
        f"   - list policyextract.products.{product_id}.manifest in "
        "default_manifest_sources() (policyextract/registry/__init__.py);",
        f"   - add {constant}_PROFILE to the profiles in "
        "policyextract/products/product_profiles.py, and its routing hints to "
        "POLICY_LINE_HINTS there;",
    ]
    if replace_legacy_stub:
        enable.append(
            f"   - remove the {product_id} legacy stub from policyextract/products/legacy_stubs "
            "(manifest, prompts, routing hints);"
        )
    elif product_id not in known.classifier_policy_types:
        enable.insert(
            0,
            "   - first, the classifier policy_type enum (CLASSIFICATION_SCHEMA) must list "
            f'"{product_id}": the runner refuses a user selection outside it, the provider\'s '
            "classification cannot name the product and overrides a text hint unless it "
            "returns unknown or nothing, and tests pin the enabled products to it. Adding it "
            "changes every product's request digests and needs the maintainer's decision, "
            "before enabling;",
        )
    enable.append(
        "   - update every test that pins the registered products, the classifier enum, "
        "the line hints or the shared-code-name allowlist (docs/EXTRACTION.md, step 7 "
        "lists them);"
    )
    enable[-1] = enable[-1].removesuffix(";") + "."
    return [
        "These tests fail now, while the product is still disabled, besides the "
        "placeholder test; update them in the same change that adds the package:",
        *(f"  - {node_id}: {update}" for node_id, update in PINNED_TESTS),
        "Next steps (docs/EXTRACTION.md, 'Adding a product module'):",
        f" 1. Coverages: in {package}/manifest.py add one LineUsage per line with a "
        "CoverageUsage for each catalog code the product uses (a new shared code goes "
        "into its family module under policyextract/catalog/families/ first), and allow "
        "their families in legacy_constraint.",
        f" 2. Validators: write the checks in {package}/validators.py (usually ProductRules "
        "and validate_with_rules from policyextract.validation.rules), then replace the "
        f"placeholder test in tests/products/{product_id}/test_validators.py, which fails "
        "until then.",
        f" 3. Schema, prompts and routing: fill in {package}/schema.py, prompts.py (in our "
        "own words, never form text) and routing.py. Only the shared result sections reach "
        "the result today; a new top-level schema section is dropped (docs step 4).",
        " 4. Enable it, as one reviewed change (it moves the shared CACHE_VERSION and the "
        "generated views; record why):",
        *enable,
        " 5. Replay cases: add synthetic cases to tests/library/test_pipeline_replay.py "
        f'(CASES, FROZEN and CASES_BY_PRODUCT["{product_id}"]) and list their ids in '
        f"tests/products/{product_id}/replay_cases.py.",
        f" 6. Baseline: after an authorized live run, write tests/accuracy_baselines/"
        f"{product_id}.json; scripts/run_extraction_evaluation.py --product {product_id} "
        "runs the provider-free readiness.",
        " 7. Docs: describe the product in docs/EXTRACTION.md.",
    ]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Scaffold a disabled product module of the extraction library."
    )
    parser.add_argument("product_id", help="lowercase snake_case id of the new product")
    parser.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help="repository root to scaffold into (default: this repository)",
    )
    parser.add_argument("--dry-run", action="store_true", help="list the files and write nothing")
    parser.add_argument(
        "--replace-legacy-stub",
        action="store_true",
        help="allow the id of a legacy stub policy type the new product will replace",
    )
    return parser


def scaffold(
    product_id: str,
    root: Path,
    *,
    dry_run: bool = False,
    replace_legacy_stub: bool = False,
) -> list[str]:
    """Check, then write (unless ``dry_run``); return the lines to print."""
    problems = product_id_syntax_problems(product_id)
    if problems:
        raise ScaffoldError("; ".join(problems))
    check_root(root)
    load_library(root)
    known = KnownNames.from_library()
    problems = product_id_problems(product_id, known, replace_legacy_stub=replace_legacy_stub)
    if problems:
        raise ScaffoldError("; ".join(problems))
    taken = existing_targets(root, product_id)
    if taken:
        raise ScaffoldError(f"refusing to overwrite what exists: {', '.join(taken)}")
    files = planned_files(product_id)
    # Before anything is written, so a dry run shows it too. A legacy stub's id is
    # already in the shared-code-name allowlist.
    note = (
        None
        if replace_legacy_stub
        else shared_name_note(root / "policyextract", product_id, dry_run=dry_run)
    )
    if dry_run:
        return [
            f"Dry run: would create {len(files)} files under {root}; nothing was written.",
            *(f"  {relative}" for relative in files),
            *([note] if note else []),
        ]
    write_files(root, product_id, files)
    lines = [
        f"Created the product module {product_id} {INITIAL_VERSION}, disabled: no registry, "
        "view, routing hint, capability or cache identity sees it until it is enabled.",
        *(f"  {relative}" for relative in files),
    ]
    if note:
        lines.append(note)
    lines.extend(next_steps(product_id, known, replace_legacy_stub=replace_legacy_stub))
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        lines = scaffold(
            args.product_id,
            args.root.resolve(),
            dry_run=args.dry_run,
            replace_legacy_stub=args.replace_legacy_stub,
        )
    except ScaffoldError as error:
        print(f"new_product: refused: {error}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
