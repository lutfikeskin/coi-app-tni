"""Auto-derived extraction cache version (prompt, schema, assembly, validation)."""

import hashlib
import json
from pathlib import Path
from typing import Tuple

from core.logger import logger
from core.extraction_contract import (
    EXTRACTION_CONTRACT_VERSION,
    EXTRACTION_MODEL,
    ROUTING_MODEL,
    THINKING_LEVEL,
    static_carrier_hints_digest,
)

from .schemas import (
    CLASSIFICATION_SCHEMA,
    COMPLETE_POLICY_SCHEMA,
    PERSONAL_AUTO_POLICY_SCHEMA,
    COI_SUMMARY_SCHEMA,
    ENDORSEMENT_SCHEMA,
)
from .prompts import (
    CLASSIFY_POLICY_PROMPT,
    get_extract_all_prompt,
    get_extract_coi_prompt,
    get_extract_endorsement_prompt,
)
from .products.commercial_auto.ontology import COMMERCIAL_AUTO_CONSTRAINT
from .products.commercial_auto.prompts import commercial_auto_policy_scope_block
from .products.commercial_auto.schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA

POLICY_TYPE_ENUM: Tuple[str, ...] = tuple(
    CLASSIFICATION_SCHEMA["properties"]["policy_type"]["enum"]
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ASSEMBLY_HASH_FILES = (
    Path(__file__).resolve().parent / "extraction_response.py",
    Path(__file__).resolve().parent / "pipeline.py",
    Path(__file__).resolve().parent / "strategy.py",
    Path(__file__).resolve().parent / "document_routing.py",
    Path(__file__).resolve().parent / "extraction_assembly.py",
    Path(__file__).resolve().parent / "identifier_detection.py",
    Path(__file__).resolve().parent / "identifier_protection.py",
    Path(__file__).resolve().parent / "identifier_vault.py",
    Path(__file__).resolve().parent / "identifier_ocr.py",
    Path(__file__).resolve().parent / "identifier_redaction.py",
    Path(__file__).resolve().parent / "legacy_repairs.py",
    Path(__file__).resolve().parent / "coverage_registry_minify.py",
    Path(__file__).resolve().parent / "coverage_signal_audit.py",
    Path(__file__).resolve().parent / "coverage_text_candidates.py",
    Path(__file__).resolve().parent / "gl_flat_limits.py",
    Path(__file__).resolve().parent / "memo_text.py",
    Path(__file__).resolve().parent / "memo_cargo_reefer.py",
    Path(__file__).resolve().parent / "memo_physical_damage.py",
    Path(__file__).resolve().parent / "coverage_backfill.py",
    _REPO_ROOT / "core" / "coverage_extraction_vocabulary.py",
    _REPO_ROOT / "core" / "coverage_normalization.py",
    _REPO_ROOT / "core" / "policy_limits.py",
    _REPO_ROOT / "core" / "extraction_canonical.py",
    _REPO_ROOT / "utils" / "vehicle_utils.py",
    Path(__file__).resolve().parent / "products" / "commercial_auto" / "schema.py",
    Path(__file__).resolve().parent / "products" / "commercial_auto" / "prompts.py",
    Path(__file__).resolve().parent / "products" / "commercial_auto" / "ontology.py",
    Path(__file__).resolve().parent / "products" / "commercial_auto" / "profile.py",
    Path(__file__).resolve().parent / "products" / "commercial_auto" / "routing.py",
)

# Validation and one-pass verification are part of the cached-result contract,
# but are kept separate from the historical assembly-file registry.
_VERIFICATION_HASH_FILES = (
    Path(__file__).resolve().parent / "products" / "commercial_auto" / "validators.py",
    Path(__file__).resolve().parent / "products" / "commercial_auto" / "verification.py",
    Path(__file__).resolve().parent / "validation" / "result.py",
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
