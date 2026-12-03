"""``scripts/new_product.py`` scaffolds a product module that stays disabled.

Milestone 3d Phase 4. The script is run, as a user runs it, against a temporary
copy of the library (``--root``), never against this checkout. A probe process
imports that copy before and after the scaffold and reports what the library
derives from its registry: the shared ``CACHE_VERSION``, the contract fingerprint,
every product module identity, the registered products, the manifests and their
sources, ``AUTO_POLICY_TYPES``, the capability holders, the policy-text hints and
the frozen legacy views (``build_legacy_snapshot`` of
``tests/catalog/test_registry_parity.py``). The tests prove:

* the scaffold writes exactly its planned files, UTF-8 with LF line endings;
* none of those derived values moves, and the copy matches this checkout;
* the new product is disabled: the library never imports its package, and it is
  absent from the registry, the profiles, routing, ``AUTO_POLICY_TYPES``, the
  capabilities and the views, which treat its id like any unlisted policy type;
* its manifest builds together with the real catalog and manifests (the registry
  it would get once listed), and its skeleton validator never lets a result PASS;
* every package of the copy, the new one included, meets the package contract
  (``tests/products/package_contract.py``) for its state, the new one as disabled;
* the package imports under the library's import guard and passes the static
  import, network, environment-read, product-boundary and shared-code-name checks,
  and ruff;
* the output names the pinned tests that fail as soon as the package exists;
* an id that shared string literals already use is noted as failing the
  shared-code-name check now, while the package is disabled, and a dry run notes
  it too; a catalog line-of-business value (``workers_comp``) is noted with the
  allowlist entry that makes the check pass, instead of "choose another id";
* the next steps say the classifier enum must list the product before it is enabled;
* the one placeholder test fails, with its message;
* ``--dry-run`` writes nothing; bad ids, reserved ids (the Windows device names
  and ``products``), ids the library already uses and existing paths are refused
  without writing anything.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from tests.catalog.test_registry_builder import _MANIFEST_IMPORTS, _imported_modules
from tests.library.test_errors_config_logging import _environment_reads
from tests.library.test_import_boundary import (
    _network_problems,
    _run_import_guard,
    _static_problems,
)
from tests.products.package_contract import discover_product_packages, run_package_contract
from tests.products.test_product_boundaries import cross_product_imports
from tests.products.test_registry_contract import schema_problems
from tests.products.test_shared_code_names import (
    ALLOWED,
    disabled_package_ids,
    product_ids,
    unexpected_names,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "new_product.py"
# Not the ExecPlan's example_product, so this test also runs in a tree where that
# example was scaffolded (and is still disabled).
PRODUCT = "scaffold_probe"
PLACEHOLDER_MESSAGE = (
    f"Placeholder: the {PRODUCT} validators are not written yet. Write real "
    f"validators in policyextract/products/{PRODUCT}/validators.py and replace "
    "this test with tests of them."
)
EXPECTED_FILES = tuple(
    path.format(product=PRODUCT)
    for path in (
        "policyextract/products/{product}/__init__.py",
        "policyextract/products/{product}/VERSION",
        "policyextract/products/{product}/manifest.py",
        "policyextract/products/{product}/schema.py",
        "policyextract/products/{product}/prompts.py",
        "policyextract/products/{product}/routing.py",
        "policyextract/products/{product}/profile.py",
        "policyextract/products/{product}/validators.py",
        "tests/products/{product}/__init__.py",
        "tests/products/{product}/test_validators.py",
        "tests/products/{product}/replay_cases.py",
    )
)
_TIMEOUT = 300


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("new_product_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # Dataclasses look their module up in sys.modules while the class is built.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


new_product = _load_script()


# --- the probe -----------------------------------------------------------------------

# Run as ``python -P -c PROBE <root> [<product>]``: imports the library under
# <root> and prints what it derives from its registry as JSON. With a product, it
# then imports that package itself and reports what the package would do.
PROBE = r"""
import hashlib, importlib, json, sys
from pathlib import Path

root, product = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "")
sys.path.insert(0, root)

import policyextract
from policyextract.contract import extraction_contract_fingerprint
from policyextract.ontology import registry as ontology_registry
from policyextract.ontology import vocabulary
from policyextract.pipeline.cache_version import (
    CACHE_VERSION, POLICY_TYPE_ENUM, product_module_identity,
)
from policyextract.products.product_profiles import (
    get_product_profile, match_policy_text_hint, policy_text_hints_json,
    registered_product_types,
)
from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.prompting.schemas import build_complete_policy_schema
from policyextract.registry import default_manifest_sources, default_registry
from policyextract.registry.capabilities import CAPABILITY_FLAGS, capability_holders
from tests.catalog.test_registry_parity import build_legacy_snapshot

def digest(value):
    text = json.dumps(value, sort_keys=False, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

out = {
    "library": str(Path(policyextract.__file__).resolve().parent),
    "cache_version": CACHE_VERSION,
    "fingerprint": extraction_contract_fingerprint(),
    "registered": list(registered_product_types()),
    "identities": {p: product_module_identity(p) for p in registered_product_types()},
    "manifests": [(m.product_id, m.status) for m in default_registry().manifests],
    "manifest_sources": [name for name, _ in default_manifest_sources()],
    "auto_policy_types": list(vocabulary.AUTO_POLICY_TYPES),
    "policy_type_enum": list(POLICY_TYPE_ENUM),
    "capabilities": {f: sorted(capability_holders(f)) for f in sorted(CAPABILITY_FLAGS)},
    "hints": policy_text_hints_json(),
    "snapshot": digest(build_legacy_snapshot()),
    "loaded_products": sorted(m for m in sys.modules if m.startswith("policyextract.products.")),
}
if product:
    listed_codes = {
        code: entry.get("policy_types")
        for code, entry in vocabulary.COVERAGE_EXTRACTION_VOCABULARY.items()
    }
    out["seen_by_library"] = {
        "profile": get_product_profile(product) is not None,
        "identity": product_module_identity(product),
        "constraint": product in ontology_registry.POLICY_TYPE_CONSTRAINTS,
        "vocabulary": sorted(c for c, types in listed_codes.items() if product in (types or ())),
        "routes_to": match_policy_text_hint(product.replace("_", " ") + " declarations"),
        "registry_json_is_unlisted": get_cached_registry_json(product)
        == get_cached_registry_json("unlisted_policy_type_probe"),
        "schema_is_unscoped": build_complete_policy_schema(product)
        == build_complete_policy_schema("unknown"),
    }

    from policyextract.catalog import CATALOG_VERSION, iter_families
    from policyextract.registry import build_registry, require_schema_families
    from policyextract.registry.legacy_views import build_auto_policy_types
    from policyextract.validation.result import derive_system_review_disposition

    package = "policyextract.products." + product
    manifest = importlib.import_module(package + ".manifest")
    sources = default_manifest_sources()
    if manifest.__name__ not in [name for name, _ in sources]:
        sources = (*sources, (manifest.__name__, manifest.MANIFESTS))
    listed = require_schema_families(
        build_registry(iter_families(), sources, catalog_version=CATALOG_VERSION)
    )
    profile = getattr(importlib.import_module(package + ".profile"), product.upper() + "_PROFILE")
    validate = getattr(importlib.import_module(package + ".validators"), "validate_" + product)
    payloads = (
        {},
        {"policy": {"policy_number": "SYN-0001"}, "coverages": []},
        {"classification": {"policy_type": product}, "policy": {}, "coverages": []},
    )
    results = [validate(payload, None, None) for payload in payloads]
    spec = profile.full_policy_prompt_spec()
    out["package"] = {
        "manifest_version": manifest.MANIFEST.version,
        "listed_enabled": list(listed.enabled_product_ids()),
        "listed_auto_policy_types": list(build_auto_policy_types(listed)),
        "listed_capabilities": sorted(listed.manifest(product).capabilities),
        "profile_policy_type": profile.policy_type,
        "profile_validates_with_the_manifest_validator": (
            profile.validate_result({}, None, None) == results[0]
        ),
        "schema": profile.response_schema("full_policy"),
        "confidence_fields": list(spec.confidence_fields),
        "finding_codes": [[f.code for f in result.findings] for result in results],
        "dispositions": [
            derive_system_review_disposition(True, result).disposition for result in results
        ],
    }
    out["registered_after_import"] = list(registered_product_types())
print(json.dumps(out))
"""


def _run(command: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
    # PYTHONPATH is dropped so the copy under the root, not this checkout, is imported.
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    return subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=_TIMEOUT,
        check=False,
    )


def _output(result: subprocess.CompletedProcess[str]) -> str:
    return f"exit code {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"


def _probe(root: Path, product: str = "") -> dict:
    command = [sys.executable, "-P", "-c", PROBE, str(root)]
    result = _run([*command, product] if product else command, cwd=root)
    assert result.returncode == 0, _output(result)
    return json.loads(result.stdout.splitlines()[-1])


def _run_script(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return _run([sys.executable, str(SCRIPT), *arguments, "--root", str(root)], cwd=root)


def _tree(root: Path) -> dict[str, str]:
    """``relative path -> sha256`` of every file, bytecode caches left out."""
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file() and "__pycache__" not in path.relative_to(root).parts
    }


def _copy_library(root: Path) -> Path:
    """A repository root holding a copy of the library and the tests the probe needs."""
    ignore = shutil.ignore_patterns("__pycache__")
    shutil.copytree(REPO_ROOT / "policyextract", root / "policyextract", ignore=ignore)
    shutil.copytree(REPO_ROOT / "tests" / "catalog", root / "tests" / "catalog", ignore=ignore)
    (root / "tests" / "products").mkdir(parents=True)
    shutil.copy2(REPO_ROOT / "tests" / "__init__.py", root / "tests" / "__init__.py")
    shutil.copy2(
        REPO_ROOT / "tests" / "products" / "__init__.py",
        root / "tests" / "products" / "__init__.py",
    )
    # The repository's ruff configuration, so ruff reads the copy as it reads this tree.
    shutil.copy2(REPO_ROOT / "ruff.toml", root / "ruff.toml")
    # An empty configuration, so pytest in the copy never reads one from a parent.
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    return root


@pytest.fixture(scope="module")
def scaffolded(tmp_path_factory) -> SimpleNamespace:
    root = _copy_library(tmp_path_factory.mktemp("scaffold") / "repo")
    before_tree = _tree(root)
    before = _probe(root)
    result = _run_script(root, PRODUCT)
    assert result.returncode == 0, _output(result)
    return SimpleNamespace(
        root=root,
        before_tree=before_tree,
        after_tree=_tree(root),
        before=before,
        after=_probe(root, PRODUCT),
        stdout=result.stdout,
    )


# --- what the scaffold writes --------------------------------------------------------


def test_the_scaffold_writes_exactly_its_planned_files(scaffolded):
    assert tuple(new_product.planned_files(PRODUCT)) == EXPECTED_FILES
    added = set(scaffolded.after_tree) - set(scaffolded.before_tree)
    assert added == set(EXPECTED_FILES)
    # Nothing that existed changed.
    assert {path: scaffolded.after_tree[path] for path in scaffolded.before_tree} == (
        scaffolded.before_tree
    )
    for relative in EXPECTED_FILES:
        assert relative in scaffolded.stdout, relative


def test_the_files_are_utf8_with_lf_line_endings(scaffolded):
    planned = new_product.planned_files(PRODUCT)
    for relative in EXPECTED_FILES:
        data = (scaffolded.root / relative).read_bytes()
        assert b"\r" not in data, relative
        assert data.endswith(b"\n"), relative
        assert data.decode("utf-8") == planned[relative], relative
    version = scaffolded.root / "policyextract" / "products" / PRODUCT / "VERSION"
    assert version.read_bytes() == b"0.1.0\n"


def test_the_output_names_the_next_steps(scaffolded):
    for step in (
        "default_manifest_sources()",
        "product_profiles.py",
        "CASES_BY_PRODUCT",
        f"tests/accuracy_baselines/{PRODUCT}.json",
        "Adding a product module",
        "classifier policy_type enum",
    ):
        assert step in scaffolded.stdout, step


# The tests that fail as soon as a package is scaffolded, before it is enabled (a gate
# run in a scratch tree with a scaffolded example_product showed these and the
# placeholder test, on Python 3.12 and 3.14).
_PINNED_NODE_IDS = (
    "tests/products/test_product_boundaries.py::"
    "test_the_product_packages_are_the_registered_products_and_the_legacy_stubs",
    "tests/catalog/test_registry_builder.py::test_manifests_import_only_the_catalog_types",
    "tests/library/test_moved_knowledge.py::test_every_moved_library_module_has_an_identity_test",
)


def test_the_output_names_the_pins_that_fail_right_away(scaffolded):
    lines = scaffolded.stdout.splitlines()
    first_step = next(i for i, line in enumerate(lines) if line.startswith(" 1. "))
    before_the_steps = "\n".join(lines[:first_step])
    after_the_steps = "\n".join(lines[first_step:])
    assert "fail now" in before_the_steps
    for node_id in _PINNED_NODE_IDS:
        assert node_id in before_the_steps, node_id
        file_name = node_id.split("::")[0]
        # Not repeated as a step of enabling: they fail before that.
        assert file_name not in after_the_steps, file_name
    assert tuple(node_id for node_id, _update in new_product.PINNED_TESTS) == _PINNED_NODE_IDS


@pytest.mark.parametrize("node_id", _PINNED_NODE_IDS)
def test_the_named_pins_exist(node_id):
    relative, name = node_id.split("::")
    source = (REPO_ROOT / relative).read_text(encoding="utf-8")
    assert f"\ndef {name}(" in source, node_id


# --- nothing else moves --------------------------------------------------------------


def test_the_copy_matches_this_checkout(scaffolded):
    from policyextract.pipeline.cache_version import CACHE_VERSION, product_module_identity
    from policyextract.products.product_profiles import registered_product_types
    from tests.catalog.test_registry_parity import build_legacy_snapshot

    before = scaffolded.before
    assert Path(before["library"]) == (scaffolded.root / "policyextract").resolve()
    assert before["cache_version"] == CACHE_VERSION
    assert before["identities"] == {
        product: product_module_identity(product) for product in registered_product_types()
    }
    snapshot = json.dumps(
        build_legacy_snapshot(), sort_keys=False, separators=(",", ":"), ensure_ascii=False
    )
    assert before["snapshot"] == hashlib.sha256(snapshot.encode("utf-8")).hexdigest()


_DERIVED = (
    "cache_version",
    "fingerprint",
    "registered",
    "identities",
    "manifests",
    "manifest_sources",
    "auto_policy_types",
    "policy_type_enum",
    "capabilities",
    "hints",
    "snapshot",
    "loaded_products",
)


@pytest.mark.parametrize("key", _DERIVED)
def test_scaffolding_moves_no_derived_value(scaffolded, key):
    assert scaffolded.after[key] == scaffolded.before[key]


# --- the product stays disabled ------------------------------------------------------


def test_the_library_never_imports_the_new_package(scaffolded):
    package = f"policyextract.products.{PRODUCT}"
    loaded = scaffolded.after["loaded_products"]
    assert not [name for name in loaded if name == package or name.startswith(package + ".")]


def test_the_new_product_is_disabled(scaffolded):
    after = scaffolded.after
    assert PRODUCT not in after["registered"]
    assert PRODUCT not in after["registered_after_import"]
    assert PRODUCT not in {product for product, _status in after["manifests"]}
    assert not [name for name in after["manifest_sources"] if PRODUCT in name]
    assert PRODUCT not in after["auto_policy_types"]
    assert PRODUCT not in after["policy_type_enum"]
    assert not [flag for flag, holders in after["capabilities"].items() if PRODUCT in holders]
    assert after["seen_by_library"] == {
        "profile": False,
        "identity": None,
        "constraint": False,
        "vocabulary": [],
        "routes_to": after["seen_by_library"]["routes_to"],
        "registry_json_is_unlisted": True,
        "schema_is_unscoped": True,
    }
    assert after["seen_by_library"]["routes_to"] != PRODUCT


def test_the_manifest_builds_with_the_real_catalog_and_manifests(scaffolded):
    package = scaffolded.after["package"]
    assert package["manifest_version"] == "0.1.0"
    # The registry the product gets once its manifest module is listed.
    assert package["listed_enabled"] == [*scaffolded.after["registered"], PRODUCT]
    assert PRODUCT not in package["listed_auto_policy_types"]
    assert package["listed_capabilities"] == []
    assert package["profile_policy_type"] == PRODUCT
    assert package["profile_validates_with_the_manifest_validator"] is True


def test_the_skeleton_validator_never_lets_a_result_pass(scaffolded):
    package = scaffolded.after["package"]
    assert package["finding_codes"] == [[new_product.PLACEHOLDER_REASON_CODE]] * 3
    assert package["dispositions"] == ["REVIEW"] * 3


def test_the_generated_schema_compiles(scaffolded):
    package = scaffolded.after["package"]
    assert schema_problems(package["schema"]) == []
    properties = package["schema"]["properties"]["policy"]["properties"]
    for field in package["confidence_fields"]:
        assert f"{field}_confidence" in properties, field


# --- the package follows the library's rules -----------------------------------------


def test_the_library_copy_imports_under_the_import_guard(scaffolded, tmp_path):
    result = _run_import_guard("policyextract", scaffolded.root, cwd=tmp_path / "cwd")
    assert result.returncode == 0, _output(result)
    imported = result.stdout.rsplit("module(s): ", 1)[-1]
    for module in ("manifest", "profile", "prompts", "routing", "schema", "validators"):
        assert f"policyextract.products.{PRODUCT}.{module}" in imported, module


def test_the_package_passes_the_static_import_and_network_checks(scaffolded):
    library = scaffolded.root / "policyextract"
    assert _static_problems(library) == []
    assert _network_problems(library) == []


def test_the_library_copy_reads_no_environment_variables(scaffolded):
    # tests/library/test_errors_config_logging.py reads only this checkout's library.
    library = scaffolded.root / "policyextract"
    problems = [
        f"{path.relative_to(library).as_posix()}:{problem}"
        for path in sorted(library.rglob("*.py"))
        for problem in _environment_reads(path)
    ]
    assert problems == []
    package = library / "products" / PRODUCT
    assert len(list(package.rglob("*.py"))) == 7


def test_the_manifest_imports_only_the_catalog_types(scaffolded):
    manifest = scaffolded.root / "policyextract" / "products" / PRODUCT / "manifest.py"
    imported = _imported_modules(
        manifest.read_text(encoding="utf-8"), f"policyextract.products.{PRODUCT}"
    )
    assert imported <= _MANIFEST_IMPORTS, imported - _MANIFEST_IMPORTS


def test_the_package_imports_no_other_product(scaffolded):
    products = scaffolded.root / "policyextract" / "products"
    assert (products / PRODUCT / "__init__.py").is_file()
    assert cross_product_imports(products, "policyextract.products") == []


def test_shared_code_does_not_name_the_new_product(scaffolded):
    library = scaffolded.root / "policyextract"
    assert unexpected_names(library, product_ids() | {PRODUCT}) == []
    assert new_product.shared_literal_hits(library, PRODUCT) == []
    # The check finds the new product by its unlisted package, without being told.
    assert PRODUCT in disabled_package_ids(library / "products")
    assert unexpected_names(library) == []


def test_an_id_shared_code_already_uses_is_noted_as_failing_now(tmp_path):
    # "auto" is free as a product id but occurs as a word in shared string
    # literals, so test_shared_code_names fails as soon as the package exists,
    # while it is still disabled; the Note must say so, not "once enabled".
    root = _copy_library(tmp_path / "repo")
    result = _run_script(root, "auto")
    assert result.returncode == 0, _output(result)
    note = next(line for line in result.stdout.splitlines() if line.startswith("Note: "))
    assert "tests/products/test_shared_code_names.py fails now" in note, note
    assert "while the package is disabled" in note, note
    assert "choose another id" in note, note
    assert "once the product is enabled" not in result.stdout
    library = root / "policyextract"
    assert "auto" in disabled_package_ids(library / "products")
    assert unexpected_names(library) != []


def _note(result: subprocess.CompletedProcess[str]) -> str:
    notes = [line for line in result.stdout.splitlines() if line.startswith("Note: ")]
    assert len(notes) == 1, _output(result)
    return notes[0]


def test_a_dry_run_notes_an_id_shared_code_already_uses(scaffolded):
    # The check runs before anything is written, so the dry run the docs say to run
    # first warns too.
    tree = _tree(scaffolded.root)
    result = _run_script(scaffolded.root, "auto", "--dry-run")
    assert result.returncode == 0, _output(result)
    note = _note(result)
    assert "tests/products/test_shared_code_names.py would fail" in note, note
    assert "choose another id" in note, note
    assert _tree(scaffolded.root) == tree


def test_a_line_of_business_id_is_noted_with_the_allowlist_entry_it_needs(tmp_path):
    # workers_comp is free as a product id, but LineOfBusiness defines it as a string
    # literal, which the shared-code-name check reads as a product name. Like
    # general_liability, the place needs an ALLOWED entry; the id can stay.
    root = _copy_library(tmp_path / "repo")
    place = ("catalog/types.py", "LineOfBusiness")
    entry = f"ALLOWED[{place!r}] gains 'workers_comp': 1"

    dry = _note(_run_script(root, "workers_comp", "--dry-run"))
    assert entry in dry, dry
    assert "choose another id" not in dry, dry

    result = _run_script(root, "workers_comp")
    assert result.returncode == 0, _output(result)
    note = _note(result)
    assert entry in note, note
    assert "tests/products/test_shared_code_names.py fails now" in note, note
    assert "_FAMILY" in note, note
    assert "choose another id" not in note, note

    library = root / "policyextract"
    assert unexpected_names(library) == ["catalog/types.py:LineOfBusiness: workers_comp x1"]
    ids, reason = ALLOWED[place]
    allowed = {**ALLOWED, place: ({**ids, "workers_comp": 1}, reason)}
    assert unexpected_names(library, allowed=allowed) == []


def test_the_next_steps_put_the_classifier_enum_before_enabling(scaffolded):
    lines = scaffolded.stdout.splitlines()
    enum = next(i for i, line in enumerate(lines) if "classifier policy_type enum" in line)
    listing = next(i for i, line in enumerate(lines) if "default_manifest_sources()" in line)
    assert enum < listing
    text = lines[enum]
    assert "runner refuses a user selection outside it" in text, text
    assert "overrides a text hint" in text, text
    assert "maintainer's decision, before enabling" in text, text
    assert "docs/EXTRACTION.md, step 7 lists them" in scaffolded.stdout


def test_every_package_of_the_scaffolded_tree_meets_the_package_contract(scaffolded):
    # tests/products/package_contract.py, run on the copy's own library.
    library = scaffolded.root / "policyextract"
    packages = discover_product_packages(library / "products")
    assert PRODUCT in packages
    result = run_package_contract(scaffolded.root, packages)
    assert Path(result["library"]) == library.resolve()
    assert {package: r["problems"] for package, r in result["results"].items()} == {
        package: [] for package in packages
    }
    states = {package: r["state"] for package, r in result["results"].items()}
    assert states[PRODUCT] == "disabled"
    listed = {name.split(".")[2] for name in scaffolded.after["manifest_sources"]}
    for package, state in states.items():
        expected = ("enabled", "legacy_stubs") if package in listed else ("disabled",)
        assert state in expected, (package, state)
    assert {p for p, state in states.items() if state == "enabled"} == set(
        scaffolded.after["registered"]
    )


def test_the_generated_python_is_ruff_clean(scaffolded):
    if importlib.util.find_spec("ruff") is None:
        pytest.skip("ruff is not installed in this interpreter")
    files = [path for path in EXPECTED_FILES if path.endswith(".py")]
    for command in (["check", "--no-cache"], ["format", "--check", "--no-cache"]):
        result = _run([sys.executable, "-m", "ruff", *command, *files], cwd=scaffolded.root)
        assert result.returncode == 0, _output(result)


# --- the placeholder test ------------------------------------------------------------


def test_the_one_placeholder_test_fails_with_its_message(scaffolded, tmp_path):
    test_file = f"tests/products/{PRODUCT}/test_validators.py"
    result = _run(
        [
            sys.executable,
            "-m",
            "pytest",
            test_file,
            "-q",
            "-p",
            "no:cacheprovider",
            f"--basetemp={tmp_path / 'basetemp'}",
        ],
        cwd=scaffolded.root,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1, _output(result)
    assert "1 failed" in output, output
    assert "passed" not in output, output
    assert " ".join(PLACEHOLDER_MESSAGE.split()) in " ".join(output.split()), output


# --- refusals ------------------------------------------------------------------------


def test_dry_run_lists_the_files_and_writes_nothing(scaffolded):
    tree = _tree(scaffolded.root)
    result = _run_script(scaffolded.root, "dry_run_product", "--dry-run")
    assert result.returncode == 0, _output(result)
    assert "nothing was written" in result.stdout
    for relative in new_product.planned_files("dry_run_product"):
        assert relative in result.stdout, relative
    assert _tree(scaffolded.root) == tree


def test_an_existing_package_is_refused_and_nothing_is_overwritten(scaffolded):
    tree = _tree(scaffolded.root)
    result = _run_script(scaffolded.root, PRODUCT)
    assert result.returncode == 1, _output(result)
    assert "refusing to overwrite" in result.stderr, _output(result)
    assert _tree(scaffolded.root) == tree


def test_a_bad_id_is_refused_before_anything_is_read(tmp_path):
    result = _run_script(tmp_path, "Example-Product")
    assert result.returncode == 1, _output(result)
    assert "not lowercase snake_case" in result.stderr, _output(result)
    assert list(tmp_path.iterdir()) == []


def test_a_root_without_the_library_is_refused(tmp_path, capsys):
    assert new_product.main(["example_product", "--root", str(tmp_path)]) == 1
    assert "not a repository root" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "product_id",
    [
        "",
        "Example",
        "example-product",
        "example product",
        "example/product",
        "example\\product",
        "../example",
        "example.product",
        "1example",
        "_example",
        "example_",
        "example__product",
        "exämple",
        "class",
        "match",
        "type",
        "x" * 41,
    ],
)
def test_ids_that_cannot_name_a_package_are_refused(product_id):
    assert new_product.product_id_syntax_problems(product_id)


# The Windows reserved device names, and the products directory itself.
_DEVICE_NAME_IDS = (
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{digit}" for digit in range(10)),
    *(f"lpt{digit}" for digit in range(10)),
)
_RESERVED_IDS = (*_DEVICE_NAME_IDS, "products")


def _reserved_reason(product_id: str) -> str:
    if product_id == "products":
        return "it would make policyextract/products/products"
    return "a Windows device name"


def test_the_reserved_ids_are_the_device_names_and_products():
    assert frozenset(_RESERVED_IDS) == new_product.RESERVED_PRODUCT_IDS


@pytest.mark.parametrize("product_id", _RESERVED_IDS)
def test_a_reserved_id_is_refused_by_its_syntax_check(product_id):
    problems = new_product.product_id_syntax_problems(product_id)
    assert len(problems) == 1, problems
    assert f"{product_id!r} is a reserved id" in problems[0], problems
    assert _reserved_reason(product_id) in problems[0], problems


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry_run", "real_run"])
@pytest.mark.parametrize("product_id", _RESERVED_IDS)
def test_a_reserved_id_is_refused_and_nothing_is_written(scaffolded, product_id, dry_run):
    # Against the full library copy, so the refusal is the reserved-id rule and not a
    # later check (for "nul", the path that exists on Windows).
    tree = _tree(scaffolded.root)
    result = _run_script(scaffolded.root, product_id, *(["--dry-run"] if dry_run else []))
    assert result.returncode == 1, _output(result)
    assert result.stdout == "", _output(result)
    assert f"{product_id!r} is a reserved id" in result.stderr, _output(result)
    assert _reserved_reason(product_id) in result.stderr, _output(result)
    assert "refusing to overwrite" not in result.stderr, _output(result)
    assert _tree(scaffolded.root) == tree


@pytest.mark.parametrize("product_id", ["example_product", "motor_home2", "x" * 40])
def test_lowercase_snake_case_ids_are_accepted(product_id):
    assert new_product.product_id_syntax_problems(product_id) == []


@pytest.fixture(scope="module")
def known():
    return new_product.KnownNames.from_library()


@pytest.mark.parametrize(
    ("product_id", "reason"),
    [
        ("commercial_auto", "already an enabled product"),
        ("personal_auto", "already an enabled product"),
        ("unknown", "unscoped policy type"),
        ("bop", "legacy stub"),
        ("general_liability", "legacy stub"),
        ("auto_liability", "coverage family value"),
        ("cargo", "coverage family value"),
    ],
)
def test_ids_the_library_uses_are_refused(known, product_id, reason):
    problems = new_product.product_id_problems(product_id, known)
    assert any(reason in problem for problem in problems), problems


def test_a_legacy_stub_id_needs_the_replace_flag(known):
    assert new_product.product_id_problems("umbrella", known, replace_legacy_stub=True) == []
    assert new_product.product_id_problems("unknown", known, replace_legacy_stub=True)
    problems = new_product.product_id_problems(PRODUCT, known, replace_legacy_stub=True)
    assert any("is not a legacy stub" in problem for problem in problems), problems


def test_a_free_id_has_no_problem(known):
    assert new_product.product_id_problems(PRODUCT, known) == []


@pytest.mark.parametrize(
    "existing",
    [
        "policyextract/products/half_product",
        "policyextract/products/half_product.py",
        "tests/products/half_product",
        "tests/products/half_product/test_validators.py",
    ],
)
def test_an_existing_path_blocks_the_scaffold(tmp_path, existing):
    (tmp_path / "policyextract" / "products").mkdir(parents=True)
    (tmp_path / "tests" / "products").mkdir(parents=True)
    path = tmp_path / existing
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix:
        path.write_text("", encoding="utf-8")
    else:
        path.mkdir()
    assert existing in new_product.existing_targets(tmp_path, "half_product")


def test_the_writer_never_overwrites_and_undoes_a_partial_scaffold(tmp_path):
    (tmp_path / "policyextract" / "products").mkdir(parents=True)
    (tmp_path / "tests" / "products").mkdir(parents=True)
    # A directory that appears between the check and the write stops it after the
    # package directory was made; the writer removes what it made.
    (tmp_path / "tests" / "products" / "half_product").mkdir()
    before = _tree(tmp_path)
    with pytest.raises(FileExistsError):
        new_product.write_files(tmp_path, "half_product", new_product.planned_files("half_product"))
    assert _tree(tmp_path) == before
    assert not (tmp_path / "policyextract" / "products" / "half_product").exists()
    assert list((tmp_path / "tests" / "products" / "half_product").iterdir()) == []
