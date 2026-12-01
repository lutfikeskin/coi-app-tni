"""Auto-derived extraction cache version (prompt, schema, assembly, validation)."""

import hashlib
import json
from pathlib import Path

from core.extraction_contract import (
    EXTRACTION_CONTRACT_VERSION,
    EXTRACTION_MODEL,
    ROUTING_MODEL,
    THINKING_LEVEL,
    static_carrier_hints_digest,
)
from core.logger import logger

from .products.commercial_auto.ontology import COMMERCIAL_AUTO_CONSTRAINT
from .products.commercial_auto.prompts import commercial_auto_policy_scope_block
from .products.commercial_auto.schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
from .prompts import (
    CLASSIFY_POLICY_PROMPT,
    get_extract_all_prompt,
    get_extract_coi_prompt,
    get_extract_endorsement_prompt,
)
from .schemas import (
    CLASSIFICATION_SCHEMA,
    COI_SUMMARY_SCHEMA,
    COMPLETE_POLICY_SCHEMA,
    ENDORSEMENT_SCHEMA,
    PERSONAL_AUTO_POLICY_SCHEMA,
)

POLICY_TYPE_ENUM: tuple[str, ...] = tuple(
    CLASSIFICATION_SCHEMA["properties"]["policy_type"]["enum"]
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ASSEMBLY_HASH_FILES = (
    _REPO_ROOT / "policyextract" / "pipeline" / "extraction_response.py",
    Path(__file__).resolve().parent / "pipeline.py",
    _REPO_ROOT / "policyextract" / "pipeline" / "strategy.py",
    Path(__file__).resolve().parent / "document_routing.py",
    Path(__file__).resolve().parent / "extraction_assembly.py",
    Path(__file__).resolve().parent / "legacy_repairs.py",
    Path(__file__).resolve().parent / "coverage_registry_minify.py",
    _REPO_ROOT / "policyextract" / "pipeline" / "coverage_signal_audit.py",
    _REPO_ROOT / "policyextract" / "pipeline" / "coverage_text_candidates.py",
    Path(__file__).resolve().parent / "gl_flat_limits.py",
    _REPO_ROOT / "policyextract" / "pipeline" / "memo_text.py",
    Path(__file__).resolve().parent / "memo_cargo_reefer.py",
    Path(__file__).resolve().parent / "memo_physical_damage.py",
    _REPO_ROOT / "policyextract" / "pipeline" / "coverage_backfill.py",
    _REPO_ROOT / "policyextract" / "ontology" / "registry.py",
    _REPO_ROOT / "policyextract" / "ontology" / "vocabulary.py",
    _REPO_ROOT / "policyextract" / "ontology" / "normalization.py",
    _REPO_ROOT / "policyextract" / "ontology" / "display.py",
    _REPO_ROOT / "policyextract" / "ontology" / "limits.py",
    _REPO_ROOT / "core" / "extraction_canonical.py",
    # Assembly calls the app wrapper of refine_vehicle_type (skip_nhtsa=True), which
    # hands off to the library function, and audit_premium_vs_fleet.
    _REPO_ROOT / "utils" / "vehicle_utils.py",
    _REPO_ROOT / "policyextract" / "_util" / "vehicle.py",
    _REPO_ROOT / "policyextract" / "_util" / "premium_audit.py",
    _REPO_ROOT / "policyextract" / "_util" / "text.py",
    _REPO_ROOT / "policyextract" / "taxonomy.py",
    _REPO_ROOT / "policyextract" / "contract.py",
    _REPO_ROOT / "policyextract" / "pipeline" / "policy_types.py",
    Path(__file__).resolve().parent / "products" / "commercial_auto" / "schema.py",
    Path(__file__).resolve().parent / "products" / "commercial_auto" / "prompts.py",
    _REPO_ROOT / "policyextract" / "products" / "commercial_auto" / "ontology.py",
    Path(__file__).resolve().parent / "products" / "commercial_auto" / "profile.py",
    Path(__file__).resolve().parent / "products" / "commercial_auto" / "routing.py",
)

# Validation and one-pass verification are part of the cached-result contract,
# but are kept separate from the historical assembly-file registry.
_VERIFICATION_HASH_FILES = (
    Path(__file__).resolve().parent / "product_profiles.py",
    Path(__file__).resolve().parent / "products" / "commercial_auto" / "validators.py",
    Path(__file__).resolve().parent / "products" / "commercial_auto" / "verification.py",
    _REPO_ROOT / "policyextract" / "validation" / "personal_auto.py",
    _REPO_ROOT / "policyextract" / "validation" / "result.py",
    # normalize_naic, used by the Commercial and Personal Auto validators.
    _REPO_ROOT / "policyextract" / "_util" / "naic.py",
)


def _content_hash(paths: tuple[Path, ...]) -> str:
    content = "".join(path.read_text(encoding="utf-8") for path in paths)
    return hashlib.md5(content.encode()).hexdigest()[:8]


def _assembly_content_hash() -> str:
    return _content_hash(_ASSEMBLY_HASH_FILES)


def _verification_content_hash() -> str:
    return _content_hash(_VERIFICATION_HASH_FILES)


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
        + EXTRACTION_CONTRACT_VERSION
        + EXTRACTION_MODEL
        + ROUTING_MODEL
        + THINKING_LEVEL
        + static_carrier_hints_digest()
    )
    return hashlib.md5(content.encode()).hexdigest()[:8]


CACHE_VERSION = f"v_auto_{_compute_cache_version()}"
logger.info(f"Extraction cache version: {CACHE_VERSION}")
