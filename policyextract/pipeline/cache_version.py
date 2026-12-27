"""Auto-derived extraction cache version (prompt, schema, assembly, validation).

``CACHE_VERSION`` is the shared identity in every result cache key. Each
registered product module also has its own identity, ``product_module_identity``:
the product id, the module's semver ``VERSION`` and a digest of what the product
owns. The runner records it with each result as ``product_module`` and treats a
cached result whose identity is not the current one as a miss. When routing scoped
the run to a product module other than the one that reads the result, that
module's identity is recorded too (``produced_by``) and must also be current. The
key format is unchanged.

The two identities split the inputs (Milestone 3d, Phase 3):

- A product's digest hashes every file of its package (found from the package
  directory, subpackages included), code it runs from outside its package, its
  full-policy prompt, its response schema and its slice of the generated coverage
  views. Editing any of them invalidates only that product's cached results.
- ``CACHE_VERSION`` hashes the shared code and data, and what the policy types
  without a product module (the legacy stubs and "unknown", which unscoped runs
  use) are sent: their prompts, schemas, prompt registries, constraints and
  vocabulary, and their capability flags and schema family. It also hashes the
  routing inputs every product module carries
  (its ``routing.py`` and its profile's routing hooks) and the policy-text hints
  of the product packages and legacy stubs, in their order, because they decide
  which product reads a document.

So a product input the shared requests also use still rotates ``CACHE_VERSION``:
today that is the Commercial Auto full-policy schema and prompt output contract,
which the legacy stubs and unscoped runs are sent (their schema family),
Commercial Auto's routing hints, and the Commercial Auto
RENTAL patterns that shared normalization reads for every policy type's results
(``_SHARED_CROSS_PRODUCT_LOOKUPS``).
"""

import hashlib
import inspect
import json
from functools import cache
from pathlib import Path

from policyextract._logging import logger
from policyextract.contract import (
    DEFAULT_MAX_OUTPUT_TOKENS,
    EXTRACTION_CONTRACT_VERSION,
    EXTRACTION_MODEL,
    ROUTING_MODEL,
    SYSTEM_INSTRUCTION,
    THINKING_LEVEL,
    static_carrier_hints_digest,
)
from policyextract.ontology.normalization import COVERAGE_ALIAS_MAP
from policyextract.ontology.registry import COVERAGE_REGISTRY, POLICY_TYPE_CONSTRAINTS
from policyextract.ontology.vocabulary import (
    AUTO_POLICY_TYPES,
    COVERAGE_EXTRACTION_VOCABULARY,
    candidate_patterns_for_code,
    get_coverage_vocabulary_for_policy_type,
)
from policyextract.products.product_profiles import get_product_profile, policy_text_hints_json
from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.prompting.prompts import (
    CLASSIFY_POLICY_PROMPT,
    get_extract_all_prompt,
    get_extract_coi_prompt,
    get_extract_endorsement_prompt,
)
from policyextract.prompting.schemas import (
    CLASSIFICATION_SCHEMA,
    COI_SUMMARY_SCHEMA,
    ENDORSEMENT_SCHEMA,
    build_complete_policy_schema,
)
from policyextract.registry import default_registry
from policyextract.registry.capabilities import capabilities_of, schema_family

POLICY_TYPE_ENUM: tuple[str, ...] = tuple(
    CLASSIFICATION_SCHEMA["properties"]["policy_type"]["enum"]
)

_PACKAGE_ROOT = Path(__file__).resolve().parents[1]
_ASSEMBLY_HASH_FILES = (
    _PACKAGE_ROOT / "pipeline" / "extraction_response.py",
    _PACKAGE_ROOT / "pipeline" / "runner.py",
    _PACKAGE_ROOT / "pipeline" / "strategy.py",
    _PACKAGE_ROOT / "providers" / "base.py",
    _PACKAGE_ROOT / "routing.py",
    _PACKAGE_ROOT / "decision_routing.py",
    _PACKAGE_ROOT / "prompting" / "decision_questions.py",
    # The policy-text hint matcher; the hints, which live in the product packages,
    # are hashed as data in their order (Milestone 3d Phase 3).
    _PACKAGE_ROOT / "registry" / "text_hints.py",
    _PACKAGE_ROOT / "pipeline" / "extraction_assembly.py",
    _PACKAGE_ROOT / "pipeline" / "extraction_postprocess.py",
    _PACKAGE_ROOT / "pipeline" / "extraction_evidence.py",
    _PACKAGE_ROOT / "pipeline" / "legacy_repairs.py",
    _PACKAGE_ROOT / "prompting" / "coverage_registry_minify.py",
    _PACKAGE_ROOT / "pipeline" / "coverage_signal_audit.py",
    _PACKAGE_ROOT / "pipeline" / "coverage_text_candidates.py",
    _PACKAGE_ROOT / "pipeline" / "gl_flat_limits.py",
    _PACKAGE_ROOT / "pipeline" / "memo_text.py",
    _PACKAGE_ROOT / "pipeline" / "memo_cargo_reefer.py",
    _PACKAGE_ROOT / "pipeline" / "memo_physical_damage.py",
    _PACKAGE_ROOT / "pipeline" / "coverage_backfill.py",
    _PACKAGE_ROOT / "ontology" / "registry.py",
    _PACKAGE_ROOT / "ontology" / "vocabulary.py",
    _PACKAGE_ROOT / "ontology" / "normalization.py",
    _PACKAGE_ROOT / "ontology" / "display.py",
    _PACKAGE_ROOT / "ontology" / "limits.py",
    _PACKAGE_ROOT / "pipeline" / "canonical.py",
    # Assembly calls refine_vehicle_type (skip_nhtsa=True) and audit_premium_vs_fleet.
    _PACKAGE_ROOT / "_util" / "vehicle.py",
    _PACKAGE_ROOT / "_util" / "premium_audit.py",
    _PACKAGE_ROOT / "_util" / "text.py",
    _PACKAGE_ROOT / "taxonomy.py",
    _PACKAGE_ROOT / "contract.py",
    _PACKAGE_ROOT / "pipeline" / "policy_types.py",
    # The PDF reader: page text feeds the routing hints, carrier matching, the
    # strategy signals and assembly's text repairs, and its limits decide which
    # PDFs are read (Milestone 4, maintainer answer 5).
    _PACKAGE_ROOT / "pdf" / "ops.py",
    # has_capability and schema_family, which the gates above and the prompt and
    # schema builders call (Milestone 3d Phase 3).
    _PACKAGE_ROOT / "registry" / "capabilities.py",
)

# Validation and one-pass verification are part of the cached-result contract,
# but are kept separate from the historical assembly-file registry. The product
# validators and verification moved to the product digests in Milestone 3d.
_VERIFICATION_HASH_FILES = (
    _PACKAGE_ROOT / "products" / "product_profiles.py",
    _PACKAGE_ROOT / "validation" / "result.py",
    # The shared rules the product validators compose (Milestone 3d Phase 3).
    _PACKAGE_ROOT / "validation" / "rules.py",
    # normalize_naic, used by the shared validation rules.
    _PACKAGE_ROOT / "_util" / "naic.py",
)


def _content_hash(paths: tuple[Path, ...]) -> str:
    content = "".join(path.read_text(encoding="utf-8") for path in paths)
    return hashlib.md5(content.encode()).hexdigest()[:8]


def _assembly_content_hash() -> str:
    return _content_hash(_ASSEMBLY_HASH_FILES)


def _verification_content_hash() -> str:
    return _content_hash(_VERIFICATION_HASH_FILES)


def _has_product_module(policy_type: str) -> bool:
    """Whether an enabled product module owns (and has an identity for) the type."""
    manifest = default_registry().manifest(policy_type)
    return manifest is not None and manifest.status == "enabled"


def _shared_policy_types() -> tuple[str, ...]:
    """The classifier's policy types without a product module, in enum order.

    The legacy stubs and "unknown" (the type of an unscoped run) are read by no
    product module, so the shared identity hashes what they are sent.
    """
    return tuple(
        policy_type for policy_type in POLICY_TYPE_ENUM if not _has_product_module(policy_type)
    )


def _policy_type_vocabulary_projection(policy_type: str) -> dict[str, dict]:
    """One policy type's vocabulary slice without the names of the products.

    A vocabulary entry's ``policy_types`` names every product that lists the code,
    so the raw slice moves when another product's manifest lists or drops a shared
    code. For this policy type, only whether it is listed matters (the vocabulary
    filter reads nothing else of ``policy_types``), so that is all that is kept.
    """
    projection: dict[str, dict] = {}
    for code, entry in get_coverage_vocabulary_for_policy_type(policy_type).items():
        projected = {key: value for key, value in entry.items() if key != "policy_types"}
        projected["listed"] = policy_type in (entry.get("policy_types") or ())
        projection[code] = projected
    return projection


# Lookups of one product's coverage view that shared code makes for every policy
# type's results: (coverage code, product) passed to ``candidate_patterns_for_code``.
# Normalization reads the RENTAL daily and maximum patterns through Commercial
# Auto's view, so whether Commercial Auto lists or allows RENTAL changes how
# Personal Auto, legacy stub and unscoped results are normalized. The product
# digests do not cover the other products' results, so the shared identity hashes
# what each lookup returns.
_SHARED_CROSS_PRODUCT_LOOKUPS: tuple[tuple[str, str], ...] = (("RENTAL", "commercial_auto"),)


def _cross_product_lookups() -> dict[str, dict[str, str]]:
    return {
        f"{code}@{product_id}": candidate_patterns_for_code(code, product_id)
        for code, product_id in _SHARED_CROSS_PRODUCT_LOOKUPS
    }


def _coverage_views_json() -> str:
    """The shared part of the generated coverage views as data, order kept.

    Their source is the catalog and the product manifests, which are not hashed
    as shared files, so the views themselves are part of the cache identity. The
    catalog-wide views are hashed whole (the vocabulary without the product names
    in ``policy_types``); the per-policy-type views only for the policy types
    without a product module, and what the shared code's cross-product lookups
    return. Each product's own slice is in its digest.
    """
    shared_types = _shared_policy_types()
    views = (
        COVERAGE_REGISTRY,
        {
            policy_type: constraint
            for policy_type, constraint in POLICY_TYPE_CONSTRAINTS.items()
            if not _has_product_module(policy_type)
        },
        {
            code: {key: value for key, value in entry.items() if key != "policy_types"}
            for code, entry in COVERAGE_EXTRACTION_VOCABULARY.items()
        },
        tuple(
            policy_type for policy_type in AUTO_POLICY_TYPES if not _has_product_module(policy_type)
        ),
        COVERAGE_ALIAS_MAP,
        {
            policy_type: _policy_type_vocabulary_projection(policy_type)
            for policy_type in shared_types
        },
        {policy_type: get_cached_registry_json(policy_type) for policy_type in shared_types},
        _cross_product_lookups(),
    )
    return json.dumps(views, sort_keys=False, separators=(",", ":"), ensure_ascii=False)


def _shared_capabilities_json() -> str:
    """The capability flags and schema family of each policy type without a module.

    Shared code tests the flags instead of product ids, so a legacy stub's flags
    decide which repairs its results get. Its manifest is not a hashed file, so the
    flags are hashed as data. A product's own flags are in its manifest, a file of
    its digest.
    """
    return json.dumps(
        {
            policy_type: {
                "capabilities": sorted(capabilities_of(policy_type)),
                "schema_family": schema_family(policy_type),
            }
            for policy_type in _shared_policy_types()
        },
        sort_keys=False,
        separators=(",", ":"),
    )


_PRODUCTS_ROOT = _PACKAGE_ROOT / "products"
# The profile hooks that decide which product a document's text belongs to.
_ROUTING_HOOKS = ("matches_policy_text", "matches_fallback_policy_text")


def _routing_inputs_json() -> str:
    """Every product module's routing inputs, in the registry's product order.

    Routing hints decide which product module reads a document, so an edit to one
    product's hints can move another product's, a legacy stub's or an unscoped
    run's results: they stay in the shared identity, as well as in the product's
    own digest. A product's hints live in its ``routing.py``; its profile's hooks
    delegate to them, and ``supported_document_types`` narrows the documents it
    reads.
    """
    entries = []
    for product_id in default_registry().enabled_product_ids():
        profile = get_product_profile(product_id)
        profile_type = type(profile)
        hooks = {
            name: inspect.getsource(getattr(profile_type, name))
            for name in _ROUTING_HOOKS
            if callable(getattr(profile_type, name, None))
        }
        supported = getattr(profile, "supported_document_types", None)
        routing_module = _PRODUCTS_ROOT / product_id / "routing.py"
        entries.append(
            {
                "product": product_id,
                "hooks": hooks,
                "supported_document_types": None if supported is None else sorted(supported),
                "routing_module": (
                    routing_module.read_text(encoding="utf-8") if routing_module.is_file() else None
                ),
            }
        )
    return json.dumps(entries, sort_keys=False, ensure_ascii=False)


def _compute_cache_version() -> str:
    shared_types = _shared_policy_types()
    # What the policy types without a product module are sent; each product's own
    # prompt and schema are in its digest.
    full_prompt_variants = "".join(
        get_extract_all_prompt(
            "__REGISTRY_PLACEHOLDER__",
            scoped_policy_type=policy_type,
            unreliable_fields=["__UNRELIABLE_FIELD__"],
        )
        for policy_type in shared_types
    )
    full_policy_schemas = json.dumps(
        [build_complete_policy_schema(policy_type) for policy_type in shared_types],
        sort_keys=True,
    )
    content = (
        CLASSIFY_POLICY_PROMPT
        + get_extract_coi_prompt()
        + get_extract_endorsement_prompt()
        + full_prompt_variants
        + full_policy_schemas
        + json.dumps(COI_SUMMARY_SCHEMA, sort_keys=True)
        + json.dumps(ENDORSEMENT_SCHEMA, sort_keys=True)
        + _assembly_content_hash()
        + _verification_content_hash()
        + _routing_inputs_json()
        + policy_text_hints_json()
        + _coverage_views_json()
        + _shared_capabilities_json()
        + EXTRACTION_CONTRACT_VERSION
        + EXTRACTION_MODEL
        + ROUTING_MODEL
        + THINKING_LEVEL
        + SYSTEM_INSTRUCTION
        + str(DEFAULT_MAX_OUTPUT_TOKENS)
        + static_carrier_hints_digest()
    )
    return hashlib.md5(content.encode()).hexdigest()[:8]


CACHE_VERSION = f"v_auto_{_compute_cache_version()}"
logger.info(f"Extraction cache version: {CACHE_VERSION}")


# --- product module identity -----------------------------------------------------

# The payload key under which the runner records the product module identity.
PRODUCT_MODULE_KEY = "product_module"
# The key inside that block for the identity of the product module routing scoped
# the run to, when it is not the product that reads the result.
PRODUCED_BY_KEY = "produced_by"

# The profile attribute that names code a product module runs from outside its
# package, as paths relative to the library root.
_EXTERNAL_HASH_FILES_ATTRIBUTE = "external_hash_files"


def _product_external_hash_files(product_id: str) -> tuple[Path, ...]:
    """Code the product's profile says it runs from outside its package."""
    profile = get_product_profile(product_id)
    relative_paths = getattr(profile, _EXTERNAL_HASH_FILES_ATTRIBUTE, ())
    return tuple(_PACKAGE_ROOT.joinpath(*Path(path).parts) for path in relative_paths)


def _is_package_file(package: Path, path: Path) -> bool:
    """A source or data file of the package: no bytecode, caches or hidden files."""
    if not path.is_file() or path.suffix in {".pyc", ".pyo"}:
        return False
    parts = path.relative_to(package).parts
    return not any(part == "__pycache__" or part.startswith(".") for part in parts)


def _product_hash_files(product_id: str) -> tuple[Path, ...]:
    """Every file of the product package, subpackages included, then its external code."""
    package = _PRODUCTS_ROOT / product_id
    # Sorted by the path inside the package as a string, so the order is the same
    # on every OS.
    own = sorted(
        (path for path in package.rglob("*") if _is_package_file(package, path)),
        key=lambda path: path.relative_to(package).as_posix(),
    )
    return (*own, *_product_external_hash_files(product_id))


@cache
def _product_cache_digest(product_id: str, version: str) -> str:
    """Digest of what one product module owns; the version is part of it."""
    content = (
        product_id
        + version
        + _content_hash(_product_hash_files(product_id))
        + get_extract_all_prompt(
            "__REGISTRY_PLACEHOLDER__",
            scoped_policy_type=product_id,
            unreliable_fields=["__UNRELIABLE_FIELD__"],
        )
        + json.dumps(build_complete_policy_schema(product_id), sort_keys=True)
        + get_cached_registry_json(product_id)
        + json.dumps(POLICY_TYPE_CONSTRAINTS.get(product_id), sort_keys=False)
        + json.dumps(
            _policy_type_vocabulary_projection(product_id),
            sort_keys=False,
            ensure_ascii=False,
        )
    )
    return f"v_{hashlib.md5(content.encode()).hexdigest()[:8]}"


def product_module_identity(product_id: str | None) -> dict[str, str] | None:
    """``{product, version, cache_version}`` of an enabled product module, else None.

    Legacy stubs and unknown policy types have no product module, so no identity.
    ``cache_version`` is the product digest; replay oracles drop keys of that name
    as volatile, like the shared ``CACHE_VERSION``.
    """
    if not isinstance(product_id, str) or not product_id:
        return None
    manifest = default_registry().manifest(product_id)
    if manifest is None or manifest.status != "enabled":
        return None
    return {
        "product": product_id,
        "version": manifest.version,
        "cache_version": _product_cache_digest(product_id, manifest.version),
    }
