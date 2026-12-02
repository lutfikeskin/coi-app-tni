"""Auto-derived extraction cache version (prompt, schema, assembly, validation)."""

import hashlib
import json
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
from policyextract.ontology.vocabulary import AUTO_POLICY_TYPES, COVERAGE_EXTRACTION_VOCABULARY
from policyextract.products.commercial_auto.ontology import COMMERCIAL_AUTO_CONSTRAINT
from policyextract.products.commercial_auto.prompts import commercial_auto_policy_scope_block
from policyextract.products.commercial_auto.schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
from policyextract.products.personal_auto.schema import PERSONAL_AUTO_POLICY_SCHEMA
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
)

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
