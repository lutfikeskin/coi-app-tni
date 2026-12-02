"""Auto-derived extraction cache version (prompt, schema, assembly, validation).

``CACHE_VERSION`` is the shared identity in every result cache key. Each
registered product module also has its own identity, ``product_module_identity``:
the product id, the module's semver ``VERSION`` and a digest of what the product
owns (its package files, its full-policy prompt, schema and coverage views). The
runner records it with each result as ``product_module`` and treats a cached
result whose identity is not the current one as a miss, so changing one product
module, its ``VERSION`` included, invalidates only that product's cached results.
The key format is unchanged.

The product files stay in the shared file lists too, as before (the cache-version
tests pin those lists). Until they move out, an edit to a product file still
rotates ``CACHE_VERSION`` for every product; what invalidates only one product's
entries today is a change the shared identity does not see, such as its
``VERSION`` or manifest fields outside the coverage views.
"""

import hashlib
import json
from functools import cache
from pathlib import Path

from policyextract._logging import logger
from policyextract.contract import (
    EXTRACTION_CONTRACT_VERSION,
    EXTRACTION_MODEL,
    ROUTING_MODEL,
    THINKING_LEVEL,
    static_carrier_hints_digest,
)
from policyextract.ontology.normalization import COVERAGE_ALIAS_MAP
from policyextract.ontology.registry import COVERAGE_REGISTRY, POLICY_TYPE_CONSTRAINTS
from policyextract.ontology.vocabulary import (
    AUTO_POLICY_TYPES,
    COVERAGE_EXTRACTION_VOCABULARY,
    get_coverage_vocabulary_for_policy_type,
)
from policyextract.products.commercial_auto.ontology import COMMERCIAL_AUTO_CONSTRAINT
from policyextract.products.commercial_auto.prompts import commercial_auto_policy_scope_block
from policyextract.products.commercial_auto.schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
from policyextract.products.personal_auto.schema import PERSONAL_AUTO_POLICY_SCHEMA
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
    COMPLETE_POLICY_SCHEMA,
    ENDORSEMENT_SCHEMA,
    build_complete_policy_schema,
)
from policyextract.registry import default_registry

POLICY_TYPE_ENUM: tuple[str, ...] = tuple(
    CLASSIFICATION_SCHEMA["properties"]["policy_type"]["enum"]
)

_PACKAGE_ROOT = Path(__file__).resolve().parents[1]
_ASSEMBLY_HASH_FILES = (
    _PACKAGE_ROOT / "pipeline" / "extraction_response.py",
    _PACKAGE_ROOT / "pipeline" / "runner.py",
    _PACKAGE_ROOT / "pipeline" / "strategy.py",
    _PACKAGE_ROOT / "routing.py",
    _PACKAGE_ROOT / "pipeline" / "extraction_assembly.py",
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
    _PACKAGE_ROOT / "products" / "commercial_auto" / "schema.py",
    _PACKAGE_ROOT / "products" / "commercial_auto" / "prompts.py",
    _PACKAGE_ROOT / "products" / "commercial_auto" / "ontology.py",
    _PACKAGE_ROOT / "products" / "commercial_auto" / "profile.py",
    _PACKAGE_ROOT / "products" / "commercial_auto" / "routing.py",
    # Personal Auto's prompt spec, schema and profile, moved out of the shared
    # prompt and schema builders and product_profiles.py in Milestone 3d.
    _PACKAGE_ROOT / "products" / "personal_auto" / "schema.py",
    _PACKAGE_ROOT / "products" / "personal_auto" / "prompts.py",
    _PACKAGE_ROOT / "products" / "personal_auto" / "profile.py",
)

# Validation and one-pass verification are part of the cached-result contract,
# but are kept separate from the historical assembly-file registry.
_VERIFICATION_HASH_FILES = (
    _PACKAGE_ROOT / "products" / "product_profiles.py",
    _PACKAGE_ROOT / "products" / "commercial_auto" / "validators.py",
    _PACKAGE_ROOT / "products" / "commercial_auto" / "verification.py",
    _PACKAGE_ROOT / "validation" / "personal_auto.py",
    _PACKAGE_ROOT / "products" / "personal_auto" / "validators.py",
    _PACKAGE_ROOT / "validation" / "result.py",
    # normalize_naic, used by the Commercial and Personal Auto validators.
    _PACKAGE_ROOT / "_util" / "naic.py",
)


def _content_hash(paths: tuple[Path, ...]) -> str:
    content = "".join(path.read_text(encoding="utf-8") for path in paths)
    return hashlib.md5(content.encode()).hexdigest()[:8]


def _assembly_content_hash() -> str:
    return _content_hash(_ASSEMBLY_HASH_FILES)


def _verification_content_hash() -> str:
    return _content_hash(_VERIFICATION_HASH_FILES)


def _coverage_views_json() -> str:
    """The generated coverage views as data, order kept.

    Their source is the catalog and the product manifests, which are not hashed
    as files, so the views themselves are part of the cache identity.
    """
    views = (
        COVERAGE_REGISTRY,
        POLICY_TYPE_CONSTRAINTS,
        COVERAGE_EXTRACTION_VOCABULARY,
        AUTO_POLICY_TYPES,
        COVERAGE_ALIAS_MAP,
    )
    return json.dumps(views, sort_keys=False, separators=(",", ":"), ensure_ascii=False)


def _compute_cache_version() -> str:
    full_prompt_variants = "".join(
        get_extract_all_prompt(
            "__REGISTRY_PLACEHOLDER__",
            scoped_policy_type=policy_type,
            unreliable_fields=["__UNRELIABLE_FIELD__"],
        )
        for policy_type in POLICY_TYPE_ENUM
    )
    content = (
        CLASSIFY_POLICY_PROMPT
        + get_extract_coi_prompt()
        + get_extract_endorsement_prompt()
        + full_prompt_variants
        + json.dumps(COMPLETE_POLICY_SCHEMA, sort_keys=True)
        + json.dumps(COMMERCIAL_AUTO_FULL_POLICY_SCHEMA, sort_keys=True)
        + json.dumps(COMMERCIAL_AUTO_CONSTRAINT, sort_keys=True)
        + commercial_auto_policy_scope_block()
        + json.dumps(PERSONAL_AUTO_POLICY_SCHEMA, sort_keys=True)
        + json.dumps(COI_SUMMARY_SCHEMA, sort_keys=True)
        + json.dumps(ENDORSEMENT_SCHEMA, sort_keys=True)
        + _assembly_content_hash()
        + _verification_content_hash()
        + _coverage_views_json()
        + EXTRACTION_CONTRACT_VERSION
        + EXTRACTION_MODEL
        + ROUTING_MODEL
        + THINKING_LEVEL
        + static_carrier_hints_digest()
    )
    return hashlib.md5(content.encode()).hexdigest()[:8]


CACHE_VERSION = f"v_auto_{_compute_cache_version()}"
logger.info(f"Extraction cache version: {CACHE_VERSION}")


# --- product module identity -----------------------------------------------------

# The payload key under which the runner records the product module identity.
PRODUCT_MODULE_KEY = "product_module"

_PRODUCTS_ROOT = _PACKAGE_ROOT / "products"
# Code a product module runs that lives outside its package: Personal Auto's
# validator stayed in policyextract/validation, referenced from its package.
_PRODUCT_EXTERNAL_HASH_FILES: dict[str, tuple[Path, ...]] = {
    "personal_auto": (_PACKAGE_ROOT / "validation" / "personal_auto.py",),
}


def _product_hash_files(product_id: str) -> tuple[Path, ...]:
    """The product package's source files and VERSION, by name, then its external code."""
    package = _PRODUCTS_ROOT / product_id
    # Sorted by the name as a string, so the order is the same on every OS.
    own = sorted(
        (
            path
            for path in package.iterdir()
            if path.is_file() and (path.suffix == ".py" or path.name == "VERSION")
        ),
        key=lambda path: path.name,
    )
    return (*own, *_PRODUCT_EXTERNAL_HASH_FILES.get(product_id, ()))


def _product_vocabulary_projection(product_id: str) -> dict[str, dict]:
    """The product's vocabulary slice without other products' names.

    A vocabulary entry's ``policy_types`` names every product that lists the code,
    so the raw slice moves when another product's manifest lists or drops a shared
    code. For this product, only whether it is listed matters (the vocabulary
    filter reads nothing else of ``policy_types``), so that is all that is kept.
    """
    projection: dict[str, dict] = {}
    for code, entry in get_coverage_vocabulary_for_policy_type(product_id).items():
        projected = {key: value for key, value in entry.items() if key != "policy_types"}
        projected["listed"] = product_id in (entry.get("policy_types") or ())
        projection[code] = projected
    return projection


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
            _product_vocabulary_projection(product_id),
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
