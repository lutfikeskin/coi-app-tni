import hashlib
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from core.coverage_ontology import POLICY_TYPE_CONSTRAINTS, is_coverage_allowed_for_policy_type
from core.document_taxonomy import DOCUMENT_TYPES
from modules.extraction.coverage_registry_minify import get_cached_registry_json
from modules.extraction.product_profiles import (
    COMMERCIAL_AUTO_PROFILE,
    get_product_profile,
    registered_product_types,
)
from modules.extraction.products.commercial_auto import (
    COMMERCIAL_AUTO_CONSTRAINT,
    COMMERCIAL_AUTO_FULL_POLICY_SCHEMA,
)
from modules.extraction.prompts import (
    get_extract_all_prompt,
    get_extract_coi_prompt,
    get_extract_endorsement_prompt,
)
from modules.extraction.schemas import (
    COI_SUMMARY_SCHEMA,
    COMPLETE_POLICY_SCHEMA,
    ENDORSEMENT_SCHEMA,
    build_complete_policy_schema,
)

# Approved coverage contract and shared COI rows; source goldens remain independently reviewed.
EXPECTED_PARITY_HASHES = {
    "full_prompt_unpinned": "6fe1cdf0b802a5b89bbe69e263bb111376dcd83e425f4aded3b5f6957bffc8d7",
    "full_prompt_pinned_with_hint": "c4811a0329c8af957d29a5a192944668a27fec627ba2a772d6cdfc7a718f72ce",
    "coi_prompt_pinned_with_hint": "5f58dbccdd6ffa2d0e0459e239a85253effe2e157acf4d9c3fe379d61d43a34b",
    "endorsement_prompt_pinned_with_hint": "d77b74f2436432581c52a6516dd2af3695537db71cc0a7dace992f063f8c5187",
    "full_policy_schema": "69f037c746fc1b049a1bc6e2c1f16e89bc9c182efaf6d18dd3299984d56d3dcd",
    "coi_schema": "8613e89050f926e52aafb1f9de9cf58778043d13d15a354dca22c7b98afb8390",
    "endorsement_schema": "ef5134fe4d313885e944282ac438073ceee498dc666c7eeabf0512b8e240ac84",
    "compact_registry": "0af72c7590480811b3dd98205647739b26840067a202c2e51f35bd534463b8f4",
}

# Freezes the Personal Auto request contract (prompts, schema, compact registry) so the
# move of extraction code into the policyextract library can be checked for exact parity.
# Update a hash only when that contract changes on purpose: copy the observed value from
# the failing dict diff and state the reason in the pull request, which keeps the history.
EXPECTED_PERSONAL_AUTO_PARITY_HASHES = {
    "full_prompt_unpinned": "49891269582d3313b1bbc28c4870a12fe8b481cd6b90a004d19e3ed437f3bdd4",
    "full_prompt_pinned_with_hint": "21c8851d964d9a4048a1ef4a2ea48486c11ddcb200fe69feb481329ebb7ac3ff",
    "coi_prompt_pinned_with_hint": "4e77a55f4cd9bad83c46de7b2bebfe04ff051defadac2e45fa6511f2426ba5e2",
    "endorsement_prompt_pinned_with_hint": "d77b74f2436432581c52a6516dd2af3695537db71cc0a7dace992f063f8c5187",
    "full_policy_schema": "43f9c318c36593e08f04b148763b495e02db2e9d22a970f6b14012e2251238fb",
    "compact_registry": "b5306c93ae435149d3f8ec722fce070b787b1fea1b93e0afe5095bcdd0692882",
}

# Milestone 3d: the request-contract hashes grouped by product module. The values
# are the dicts above, the same objects, so a product isolation test can check
# one product's hashes while another product's module is edited.
PARITY_HASHES_BY_PRODUCT = {
    "commercial_auto": EXPECTED_PARITY_HASHES,
    "personal_auto": EXPECTED_PERSONAL_AUTO_PARITY_HASHES,
}


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _sha256_json(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def observed_parity_hashes(product: str) -> dict[str, str]:
    """Hash one product's request contract, keyed like its frozen dict.

    Each entry is computed the way the two per-product tests below compute it.
    The prompt registry is read through the lru_cache, as those tests do, so a
    caller that edits coverage data must clear ``get_cached_registry_json`` first.
    """
    profile = get_product_profile(product)
    assert profile is not None, product
    hashers = {
        "full_prompt_unpinned": lambda: _sha256_text(
            get_extract_all_prompt(
                "__REGISTRY_PLACEHOLDER__",
                scoped_policy_type=product,
                unreliable_fields=["__UNRELIABLE_FIELD__"],
            )
        ),
        "full_prompt_pinned_with_hint": lambda: _sha256_text(
            get_extract_all_prompt(
                "__REGISTRY_PLACEHOLDER__",
                user_policy_type=product,
                carrier_hints_suffix="__HINT__",
                unreliable_fields=["__UNRELIABLE_FIELD__"],
            )
        ),
        "coi_prompt_pinned_with_hint": lambda: _sha256_text(
            get_extract_coi_prompt(user_policy_type=product, carrier_hints_suffix="__HINT__")
        ),
        "endorsement_prompt_pinned_with_hint": lambda: _sha256_text(
            get_extract_endorsement_prompt(
                user_policy_type=product, carrier_hints_suffix="__HINT__"
            )
        ),
        "full_policy_schema": lambda: _sha256_json(profile.response_schema("full_policy")),
        "coi_schema": lambda: _sha256_json(COI_SUMMARY_SCHEMA),
        "endorsement_schema": lambda: _sha256_json(ENDORSEMENT_SCHEMA),
        "compact_registry": lambda: _sha256_text(get_cached_registry_json(product)),
    }
    return {key: hashers[key]() for key in PARITY_HASHES_BY_PRODUCT[product]}


def test_parity_hashes_by_product_are_the_frozen_dicts():
    assert set(PARITY_HASHES_BY_PRODUCT) == set(registered_product_types())
    assert PARITY_HASHES_BY_PRODUCT["commercial_auto"] is EXPECTED_PARITY_HASHES
    assert PARITY_HASHES_BY_PRODUCT["personal_auto"] is EXPECTED_PERSONAL_AUTO_PARITY_HASHES


@pytest.mark.parametrize("product", sorted(PARITY_HASHES_BY_PRODUCT))
def test_each_product_request_contract_matches_its_frozen_hashes(product):
    assert observed_parity_hashes(product) == PARITY_HASHES_BY_PRODUCT[product]


def test_observed_parity_hashes_see_a_change_in_one_product(monkeypatch):
    from policyextract.prompting import schemas as library_schemas

    properties = library_schemas.PERSONAL_AUTO_POLICY_SCHEMA["properties"]
    monkeypatch.setitem(properties, "drivers", {**properties["drivers"], "description": "x"})
    personal = observed_parity_hashes("personal_auto")
    assert (
        personal["full_policy_schema"] != EXPECTED_PERSONAL_AUTO_PARITY_HASHES["full_policy_schema"]
    )
    assert observed_parity_hashes("commercial_auto") == EXPECTED_PARITY_HASHES


def test_auto_product_profiles_are_registered_and_scope_schemas():
    assert set(registered_product_types()) == {"personal_auto", "commercial_auto"}
    personal = get_product_profile("personal_auto")
    commercial = get_product_profile("commercial_auto")
    assert personal is not None and commercial is not None
    assert commercial is COMMERCIAL_AUTO_PROFILE
    assert "compliance" not in personal.response_schema("full_policy")["properties"]
    assert "compliance" in commercial.response_schema("full_policy")["properties"]


def test_unregistered_products_are_not_certified_profiles():
    assert get_product_profile("workers_comp") is None


def test_commercial_auto_module_is_schema_and_ontology_authority():
    assert COMPLETE_POLICY_SCHEMA is COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
    assert build_complete_policy_schema("commercial_auto") is COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
    assert POLICY_TYPE_CONSTRAINTS["commercial_auto"] is COMMERCIAL_AUTO_CONSTRAINT
    assert (
        COMMERCIAL_AUTO_PROFILE.response_schema("full_policy") is COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
    )


def test_get_product_profile_one_argument_compatibility():
    assert get_product_profile("commercial_auto") is COMMERCIAL_AUTO_PROFILE
    signature = inspect.signature(get_product_profile)
    assert list(signature.parameters) == ["policy_type", "document_type"]
    assert signature.parameters["document_type"].default is None


def test_commercial_auto_resolves_for_every_extractable_document_type():
    extractable = [
        doc_type
        for doc_type, meta in DOCUMENT_TYPES.items()
        if meta.get("extractable") is not False
    ]
    assert extractable
    for doc_type in extractable:
        assert get_product_profile("commercial_auto", doc_type) is COMMERCIAL_AUTO_PROFILE, doc_type
    assert get_product_profile("commercial_auto", "quote") is None
    assert get_product_profile("commercial_auto", "not_a_document") is None


def test_validate_and_enrich_remains_noop_and_evaluation_requirements_are_unchanged():
    payload = {"touched": False}
    assert COMMERCIAL_AUTO_PROFILE.validate_and_enrich(payload, None, None) is None
    assert payload == {"touched": False}
    assert COMMERCIAL_AUTO_PROFILE.evaluation_requirements() == {
        "requires_live_fixture": True,
        "product": "commercial_auto",
    }


def test_commercial_auto_ontology_alias_preserves_allowed_and_rejected_coverages():
    assert is_coverage_allowed_for_policy_type("AUTO_LIAB_CSL", "commercial_auto")
    assert is_coverage_allowed_for_policy_type("CARGO_LEGAL_LIAB", "commercial_auto")
    assert is_coverage_allowed_for_policy_type("GL_OCCURRENCE", "commercial_auto")
    assert COMMERCIAL_AUTO_PROFILE.allowed_coverage_families() == [
        "auto_liability",
        "non_trucking_liability",
        "uninsured_motorist",
        "underinsured_motorist",
        "physical_damage",
        "medical_payments",
        "pip",
        "cargo",
        "general_liability",
        "other",
    ]


def test_commercial_auto_request_contract_hashes_remain_frozen():
    registry = get_cached_registry_json("commercial_auto")
    observed = {
        "full_prompt_unpinned": _sha256_text(
            get_extract_all_prompt(
                "__REGISTRY_PLACEHOLDER__",
                scoped_policy_type="commercial_auto",
                unreliable_fields=["__UNRELIABLE_FIELD__"],
            )
        ),
        "full_prompt_pinned_with_hint": _sha256_text(
            get_extract_all_prompt(
                "__REGISTRY_PLACEHOLDER__",
                user_policy_type="commercial_auto",
                carrier_hints_suffix="__HINT__",
                unreliable_fields=["__UNRELIABLE_FIELD__"],
            )
        ),
        "coi_prompt_pinned_with_hint": _sha256_text(
            get_extract_coi_prompt(
                user_policy_type="commercial_auto",
                carrier_hints_suffix="__HINT__",
            )
        ),
        "endorsement_prompt_pinned_with_hint": _sha256_text(
            get_extract_endorsement_prompt(
                user_policy_type="commercial_auto",
                carrier_hints_suffix="__HINT__",
            )
        ),
        "full_policy_schema": _sha256_json(COMMERCIAL_AUTO_PROFILE.response_schema("full_policy")),
        "coi_schema": _sha256_json(COI_SUMMARY_SCHEMA),
        "endorsement_schema": _sha256_json(ENDORSEMENT_SCHEMA),
        "compact_registry": _sha256_text(registry),
    }
    assert observed == EXPECTED_PARITY_HASHES
    assert (
        _sha256_text(COMMERCIAL_AUTO_PROFILE.compact_registry_json())
        == (EXPECTED_PARITY_HASHES["compact_registry"])
    )


def test_personal_auto_request_contract_hashes_remain_frozen():
    profile = get_product_profile("personal_auto")
    assert profile is not None
    registry = get_cached_registry_json("personal_auto")
    observed = {
        "full_prompt_unpinned": _sha256_text(
            get_extract_all_prompt(
                "__REGISTRY_PLACEHOLDER__",
                scoped_policy_type="personal_auto",
                unreliable_fields=["__UNRELIABLE_FIELD__"],
            )
        ),
        "full_prompt_pinned_with_hint": _sha256_text(
            get_extract_all_prompt(
                "__REGISTRY_PLACEHOLDER__",
                user_policy_type="personal_auto",
                carrier_hints_suffix="__HINT__",
                unreliable_fields=["__UNRELIABLE_FIELD__"],
            )
        ),
        "coi_prompt_pinned_with_hint": _sha256_text(
            get_extract_coi_prompt(
                user_policy_type="personal_auto",
                carrier_hints_suffix="__HINT__",
            )
        ),
        "endorsement_prompt_pinned_with_hint": _sha256_text(
            get_extract_endorsement_prompt(
                user_policy_type="personal_auto",
                carrier_hints_suffix="__HINT__",
            )
        ),
        "full_policy_schema": _sha256_json(profile.response_schema("full_policy")),
        "compact_registry": _sha256_text(registry),
    }
    assert observed == EXPECTED_PERSONAL_AUTO_PARITY_HASHES


_REPO_ROOT = Path(__file__).resolve().parents[1]

_BATCH_C_SHIM_IMPORTS = (
    "import core.canonical_policy as package\n"
    "import core.canonical_policy._support as support_shim\n"
    "import core.canonical_policy.adapters as adapters\n"
    "import core.canonical_policy.contract as contract\n"
    "import core.canonical_policy.serialize as serialize\n"
    "import core.collection_compare as collection_compare\n"
    "import core.premium_metadata as premium_metadata\n"
    "import utils.naic_utils as app_naic\n"
    "import utils.policy_number_utils as app_policy_number\n"
    "import utils.premium_audit as app_premium_audit\n"
    "import utils.text_utils as app_text\n"
    "import utils.vehicle_utils as app_vehicle\n"
)
_BATCH_C_LIBRARY_IMPORTS = (
    "import policyextract._util.naic as naic\n"
    "import policyextract._util.nullish as nullish\n"
    "import policyextract._util.policy_number as policy_number\n"
    "import policyextract._util.premium as premium\n"
    "import policyextract._util.premium_audit as premium_audit\n"
    "import policyextract._util.text as text\n"
    "import policyextract._util.vehicle as vehicle\n"
    "import policyextract.model._support as support\n"
    "import policyextract.model.content as content\n"
    "import policyextract.model.from_payload as from_payload\n"
)
# utils.vehicle_utils.refine_vehicle_type is the one app name that is not a
# re-export: it wraps the library function to add the NHTSA decoder.
_BATCH_C_IDENTITY_CHECK = (
    "pairs = ((contract, content), (support_shim, support), (adapters, from_payload),\n"
    "         (serialize, from_payload), (collection_compare, nullish),\n"
    "         (premium_metadata, premium), (app_vehicle, vehicle), (app_naic, naic),\n"
    "         (app_policy_number, policy_number), (app_premium_audit, premium_audit),\n"
    "         (app_text, text))\n"
    "shared = 0\n"
    "for shim, lib in pairs:\n"
    "    for name in shim.__all__:\n"
    "        if not hasattr(lib, name):\n"
    "            continue\n"
    "        if shim is app_vehicle and name == 'refine_vehicle_type':\n"
    "            continue\n"
    "        assert getattr(shim, name) is getattr(lib, name), (shim.__name__, name)\n"
    "        shared += 1\n"
    "assert shared >= 50, shared\n"
    "assert package.CanonicalPolicyContent is content.CanonicalPolicyContent\n"
    "assert package.CanonicalPolicyError is support.CanonicalPolicyError\n"
    "print('ok')"
)

# Library paths (Milestone 3b, step 1): the leaf pipeline helpers live in
# policyextract.pipeline and the validation package in policyextract.validation. The app
# paths are re-export shims, and the validation code registry is one module state.
_M3B_LEAF_SHIM_IMPORTS = (
    "import modules.extraction.coverage_backfill as s_coverage_backfill\n"
    "import modules.extraction.coverage_signal_audit as s_coverage_signal_audit\n"
    "import modules.extraction.coverage_text_candidates as s_coverage_text_candidates\n"
    "import modules.extraction.extraction_evidence as s_extraction_evidence\n"
    "import modules.extraction.extraction_postprocess as s_extraction_postprocess\n"
    "import modules.extraction.extraction_response as s_extraction_response\n"
    "import modules.extraction.extraction_types as s_extraction_types\n"
    "import modules.extraction.memo_text as s_memo_text\n"
    "import modules.extraction.policy_types as s_policy_types\n"
    "import modules.extraction.strategy as s_strategy\n"
    "import modules.extraction.validation as s_validation\n"
    "import modules.extraction.validation.personal_auto as s_personal_auto\n"
    "import modules.extraction.validation.result as s_result\n"
)
_M3B_LEAF_LIBRARY_IMPORTS = (
    "import policyextract.pipeline.coverage_backfill as coverage_backfill\n"
    "import policyextract.pipeline.coverage_signal_audit as coverage_signal_audit\n"
    "import policyextract.pipeline.coverage_text_candidates as coverage_text_candidates\n"
    "import policyextract.pipeline.extraction_evidence as extraction_evidence\n"
    "import policyextract.pipeline.extraction_postprocess as extraction_postprocess\n"
    "import policyextract.pipeline.extraction_response as extraction_response\n"
    "import policyextract.pipeline.extraction_types as extraction_types\n"
    "import policyextract.pipeline.memo_text as memo_text\n"
    "import policyextract.pipeline.policy_types as policy_types\n"
    "import policyextract.pipeline.strategy as strategy\n"
    "import policyextract.validation as validation\n"
    "import policyextract.validation.personal_auto as personal_auto\n"
    "import policyextract.validation.result as result\n"
)
_M3B_LEAF_IDENTITY_CHECK = (
    "pairs = ((s_coverage_backfill, coverage_backfill),\n"
    "         (s_coverage_signal_audit, coverage_signal_audit),\n"
    "         (s_coverage_text_candidates, coverage_text_candidates),\n"
    "         (s_extraction_evidence, extraction_evidence),\n"
    "         (s_extraction_postprocess, extraction_postprocess),\n"
    "         (s_extraction_response, extraction_response),\n"
    "         (s_extraction_types, extraction_types), (s_memo_text, memo_text),\n"
    "         (s_policy_types, policy_types), (s_strategy, strategy),\n"
    "         (s_validation, validation), (s_personal_auto, personal_auto),\n"
    "         (s_result, result))\n"
    "for shim, lib in pairs:\n"
    "    assert shim.__all__, shim.__name__\n"
    "    for name in shim.__all__:\n"
    "        assert getattr(shim, name) is getattr(lib, name), (shim.__name__, name)\n"
    "assert s_validation.registered_validation_codes is result.registered_validation_codes\n"
    "assert s_extraction_postprocess.is_unset_policy_type is policy_types.is_unset_policy_type\n"
    "print('ok')"
)

# Library paths (Milestone 3b, step 2): assembly, the legacy repairs and the memo and GL
# repairs live in policyextract.pipeline, and the VIN binding in
# policyextract.pipeline.canonical. core.extraction_canonical keeps
# canonicalize_extraction_payload and re-exports the binding.
_M3B_ASSEMBLY_SHIM_IMPORTS = (
    "import core.extraction_canonical as s_canonical\n"
    "import modules.extraction.extraction_assembly as s_extraction_assembly\n"
    "import modules.extraction.gl_flat_limits as s_gl_flat_limits\n"
    "import modules.extraction.legacy_repairs as s_legacy_repairs\n"
    "import modules.extraction.memo_cargo_reefer as s_memo_cargo_reefer\n"
    "import modules.extraction.memo_physical_damage as s_memo_physical_damage\n"
)
_M3B_ASSEMBLY_LIBRARY_IMPORTS = (
    "import policyextract.pipeline.canonical as canonical\n"
    "import policyextract.pipeline.extraction_assembly as extraction_assembly\n"
    "import policyextract.pipeline.gl_flat_limits as gl_flat_limits\n"
    "import policyextract.pipeline.legacy_repairs as legacy_repairs\n"
    "import policyextract.pipeline.memo_cargo_reefer as memo_cargo_reefer\n"
    "import policyextract.pipeline.memo_physical_damage as memo_physical_damage\n"
)
_M3B_ASSEMBLY_IDENTITY_CHECK = (
    "pairs = ((s_extraction_assembly, extraction_assembly),\n"
    "         (s_gl_flat_limits, gl_flat_limits), (s_legacy_repairs, legacy_repairs),\n"
    "         (s_memo_cargo_reefer, memo_cargo_reefer),\n"
    "         (s_memo_physical_damage, memo_physical_damage))\n"
    "for shim, lib in pairs:\n"
    "    assert shim.__all__, shim.__name__\n"
    "    for name in shim.__all__:\n"
    "        assert getattr(shim, name) is getattr(lib, name), (shim.__name__, name)\n"
    "binder = canonical.bind_single_vehicle_coverage_vins\n"
    "assert s_canonical.bind_single_vehicle_coverage_vins is binder\n"
    "assert extraction_assembly.bind_single_vehicle_coverage_vins is binder\n"
    "import policyextract._util.vehicle as vehicle\n"
    "assert extraction_assembly.refine_vehicle_type is vehicle.refine_vehicle_type\n"
    "print('ok')"
)

# Library paths (Milestone 3b, step 3): prompting and schemas live in
# policyextract.prompting, the product registry in policyextract.products.product_profiles
# and the Commercial Auto module in policyextract.products.commercial_auto. They form two
# import cycles (schemas and the Commercial Auto schema; prompts, the registry and the
# Commercial Auto profile), so every entry point is also imported first on its own.
_M3B_PRODUCT_SHIM_IMPORTS = (
    "import modules.extraction.products.commercial_auto.profile as s_profile\n"
    "import modules.extraction.products.commercial_auto.schema as s_ca_schema\n"
    "import modules.extraction.products.commercial_auto.prompts as s_ca_prompts\n"
    "import modules.extraction.products.commercial_auto.routing as s_routing\n"
    "import modules.extraction.products.commercial_auto.validators as s_validators\n"
    "import modules.extraction.products.commercial_auto.verification as s_verification\n"
    "import modules.extraction.products.commercial_auto as s_package\n"
    "import modules.extraction.product_profiles as s_product_profiles\n"
    "import modules.extraction.prompts as s_prompts\n"
    "import modules.extraction.schemas as s_schemas\n"
    "import modules.extraction.coverage_registry_minify as s_minify\n"
    "import core.coverage_ontology as s_registry\n"
)
_M3B_PRODUCT_LIBRARY_IMPORTS = (
    "import policyextract.products.commercial_auto.schema as ca_schema\n"
    "import policyextract.prompting.prompts as prompts\n"
    "import policyextract.products.product_profiles as product_profiles\n"
    "import policyextract.products.commercial_auto.profile as profile\n"
    "import policyextract.products.commercial_auto.prompts as ca_prompts\n"
    "import policyextract.products.commercial_auto.routing as routing\n"
    "import policyextract.products.commercial_auto.validators as validators\n"
    "import policyextract.products.commercial_auto.verification as verification\n"
    "import policyextract.prompting.schemas as schemas\n"
    "import policyextract.prompting.coverage_registry_minify as minify\n"
    "import policyextract.products.commercial_auto.ontology as ca_ontology\n"
    "import policyextract.ontology.registry as registry\n"
)
_M3B_PRODUCT_IDENTITY_CHECK = (
    "pairs = ((s_minify, minify), (s_schemas, schemas), (s_prompts, prompts),\n"
    "         (s_product_profiles, product_profiles), (s_ca_schema, ca_schema),\n"
    "         (s_ca_prompts, ca_prompts), (s_routing, routing),\n"
    "         (s_validators, validators), (s_verification, verification),\n"
    "         (s_profile, profile))\n"
    "for shim, lib in pairs:\n"
    "    assert shim.__all__, shim.__name__\n"
    "    for name in shim.__all__:\n"
    "        assert getattr(shim, name) is getattr(lib, name), (shim.__name__, name)\n"
    "constraint = ca_ontology.COMMERCIAL_AUTO_CONSTRAINT\n"
    "assert registry.POLICY_TYPE_CONSTRAINTS['commercial_auto'] is constraint\n"
    "assert s_registry.POLICY_TYPE_CONSTRAINTS['commercial_auto'] is constraint\n"
    "assert s_package.COMMERCIAL_AUTO_CONSTRAINT is constraint\n"
    "assert s_package.COMMERCIAL_AUTO_PROFILE is profile.COMMERCIAL_AUTO_PROFILE\n"
    "assert s_product_profiles.COMMERCIAL_AUTO_PROFILE is profile.COMMERCIAL_AUTO_PROFILE\n"
    "assert s_product_profiles._PROFILES is product_profiles._PROFILES\n"
    "full = ca_schema.COMMERCIAL_AUTO_FULL_POLICY_SCHEMA\n"
    "assert s_package.COMMERCIAL_AUTO_FULL_POLICY_SCHEMA is full\n"
    "assert s_schemas.COMPLETE_POLICY_SCHEMA is full\n"
    "assert schemas.COMPLETE_POLICY_SCHEMA is full\n"
    "print('ok')"
)
# Imported first on its own, each library module of the two cycles resolves the lazy
# imports (the Commercial Auto schema, the profile's prompts, the registry's validators)
# and loads no core, modules or utils package.
_M3B_PRODUCT_LAZY_CHECK = (
    "import policyextract.prompting.schemas as schemas\n"
    "import policyextract.prompting.prompts as prompts\n"
    "import policyextract.products.product_profiles as product_profiles\n"
    "import policyextract.products.commercial_auto.ontology as ca_ontology\n"
    "import policyextract.ontology.registry as registry\n"
    "constraint = ca_ontology.COMMERCIAL_AUTO_CONSTRAINT\n"
    "assert registry.POLICY_TYPE_CONSTRAINTS['commercial_auto'] is constraint\n"
    "ca = product_profiles.get_product_profile('commercial_auto')\n"
    "assert schemas.build_complete_policy_schema('commercial_auto') is (\n"
    "    ca.response_schema('full_policy'))\n"
    "assert ca.build_prompt('full_policy', registry_json='R')\n"
    "assert prompts.get_extract_all_prompt('R', scoped_policy_type='commercial_auto')\n"
    "pa = product_profiles.get_product_profile('personal_auto')\n"
    "assert type(pa.validate_result({})).__name__ == 'ValidationResult'\n"
    "import sys\n"
    "leaked = sorted(\n"
    "    m for m in sys.modules if m.split('.')[0] in {'core', 'modules', 'utils'}\n"
    ")\n"
    "assert not leaked, leaked\n"
    "print('ok')"
)
_M3B_PRODUCT_ENTRY_SCRIPTS = tuple(
    f"import {module}\n" + _M3B_PRODUCT_LAZY_CHECK
    for module in (
        "policyextract.prompting.schemas",
        "policyextract.prompting.prompts",
        "policyextract.prompting.coverage_registry_minify",
        "policyextract.products.product_profiles",
        "policyextract.products.commercial_auto.schema",
        "policyextract.products.commercial_auto.prompts",
        "policyextract.products.commercial_auto.profile",
        "policyextract.products.commercial_auto.validators",
        "policyextract.products.commercial_auto.verification",
    )
)

# Library paths (Milestone 3b, step 4): routing lives in policyextract.routing, the
# carrier knowledge base and hints in policyextract.prompting and the invocation in
# policyextract.pipeline. Routing loads the product registry lazily, so each library
# module is also imported first on its own.
_M3B_ROUTING_SHIM_IMPORTS = (
    "import modules.extraction.document_routing as s_routing\n"
    "import modules.extraction.knowledge_base as s_knowledge_base\n"
    "import modules.extraction.extraction_hints as s_hints\n"
    "import modules.extraction.extraction_invoke as s_invoke\n"
)
_M3B_ROUTING_LIBRARY_IMPORTS = (
    "import policyextract.routing as routing\n"
    "import policyextract.prompting.knowledge_base as knowledge_base\n"
    "import policyextract.prompting.extraction_hints as hints\n"
    "import policyextract.pipeline.extraction_invoke as invoke\n"
    "import policyextract.pipeline.policy_types as policy_types\n"
)
_M3B_ROUTING_IDENTITY_CHECK = (
    "pairs = ((s_routing, routing), (s_knowledge_base, knowledge_base),\n"
    "         (s_hints, hints), (s_invoke, invoke))\n"
    "for shim, lib in pairs:\n"
    "    assert shim.__all__, shim.__name__\n"
    "    for name in shim.__all__:\n"
    "        assert getattr(shim, name) is getattr(lib, name), (shim.__name__, name)\n"
    "assert s_routing.is_unset_policy_type is policy_types.is_unset_policy_type\n"
    "assert hints.CarrierKnowledgeBase is knowledge_base.CarrierKnowledgeBase\n"
    "print('ok')"
)
# Imported first on its own, each library module resolves the policy type hint through
# the lazily loaded product registry, builds the carrier context from the packaged hints
# and loads no core, modules or utils package.
_M3B_ROUTING_LAZY_CHECK = (
    "import policyextract.routing as routing\n"
    "import policyextract.prompting.extraction_hints as hints\n"
    "import policyextract.prompting.knowledge_base as knowledge_base\n"
    "class Processor:\n"
    "    def early_page_text_lower(self):\n"
    "        return 'commercial auto declarations progressive'\n"
    "assert routing.infer_policy_type_hint(Processor()) == 'commercial_auto'\n"
    "kb = knowledge_base.CarrierKnowledgeBase()\n"
    "context = hints.build_carrier_context(\n"
    "    kb, early_text_lower=Processor().early_page_text_lower(),\n"
    "    doc_type='declarations_page', policy_type='commercial_auto',\n"
    "    extraction_goal='full_policy')\n"
    "assert context.matched_carrier == 'PROGRESSIVE', context\n"
    "assert context.carrier_hint_block, context\n"
    "import sys\n"
    "leaked = sorted(\n"
    "    m for m in sys.modules if m.split('.')[0] in {'core', 'modules', 'utils'}\n"
    ")\n"
    "assert not leaked, leaked\n"
    "print('ok')"
)
_M3B_ROUTING_ENTRY_SCRIPTS = tuple(
    f"import {module}\n" + _M3B_ROUTING_LAZY_CHECK
    for module in (
        "policyextract.routing",
        "policyextract.prompting.knowledge_base",
        "policyextract.prompting.extraction_hints",
        "policyextract.pipeline.extraction_invoke",
    )
)

# Library paths (Milestone 3b, step 5a): new_correlation_id lives in
# policyextract._util.ids and the result-cache scope in policyextract.pipeline.cache_keys;
# core.telemetry and the local cache re-export them. SoftTimeLimitExceeded lives in
# modules.extraction.host_config, so host_hooks no longer imports the pipeline.
_M3B_RUNNER_PREP_SHIM_IMPORTS = (
    "import core.telemetry as s_telemetry\n"
    "import modules.extraction.extraction_local_cache as s_local_cache\n"
)
_M3B_RUNNER_PREP_LIBRARY_IMPORTS = (
    "import policyextract._util.ids as ids\n"
    "import policyextract.pipeline.cache_keys as cache_keys\n"
)
_M3B_RUNNER_PREP_IDENTITY_CHECK = (
    "assert s_telemetry.new_correlation_id is ids.new_correlation_id\n"
    "assert s_local_cache.extraction_result_cache_scope is (\n"
    "    cache_keys.extraction_result_cache_scope)\n"
    "key = s_local_cache.ExtractionCache._result_storage_key('f' * 64, 'auto')\n"
    "from modules.extraction.cache_version import CACHE_VERSION\n"
    "assert cache_keys.result_cache_key(CACHE_VERSION, 'auto', 'f' * 64) == key\n"
    "print('ok')"
)
_M3B_SOFT_LIMIT_CHECK = (
    "from modules.extraction import host_config, host_hooks, pipeline\n"
    "assert host_hooks.SoftTimeLimitExceeded is host_config.SoftTimeLimitExceeded\n"
    "assert pipeline.SoftTimeLimitExceeded is host_config.SoftTimeLimitExceeded\n"
    "print('ok')"
)
# Library paths (Milestone 3b, step 5b): the runner, its outcomes and the cache version
# live in policyextract.pipeline; modules.extraction.pipeline is the app adapter that
# subclasses the runner, and the outcomes and cache version paths are identity shims.
_M3B_RUNNER_SHIM_IMPORTS = (
    "import modules.extraction.pipeline as s_pipeline\n"
    "import modules.extraction.extraction_outcomes as s_outcomes\n"
    "import modules.extraction.cache_version as s_cache_version\n"
)
_M3B_RUNNER_LIBRARY_IMPORTS = (
    "import policyextract.pipeline.runner as runner\n"
    "import policyextract.pipeline.extraction_outcomes as outcomes\n"
    "import policyextract.pipeline.cache_version as cache_version\n"
)
_M3B_RUNNER_IDENTITY_CHECK = (
    "assert issubclass(s_pipeline.ExtractionPipeline, runner.ExtractionPipeline)\n"
    "assert s_pipeline.ExtractionPipeline is not runner.ExtractionPipeline\n"
    "assert s_outcomes.success_outcome is outcomes.success_outcome\n"
    "assert s_outcomes.PipelineReturn is outcomes.PipelineReturn\n"
    "assert s_cache_version.CACHE_VERSION is cache_version.CACHE_VERSION\n"
    "assert s_cache_version.POLICY_TYPE_ENUM is runner.POLICY_TYPE_ENUM\n"
    "assert s_cache_version._ASSEMBLY_HASH_FILES is cache_version._ASSEMBLY_HASH_FILES\n"
    "from modules.extraction.extraction_local_cache import ExtractionCache\n"
    "assert ExtractionCache._result_storage_key('f' * 64, 'auto') == (\n"
    "    runner.result_cache_key(runner.CACHE_VERSION, 'auto', 'f' * 64))\n"
    "print('ok')"
)
# The application entry points reach the adapter through entry.py and the package.
_M3B_RUNNER_ENTRY_SCRIPTS = (
    "import modules.extraction.entry\nimport modules.extraction.pipeline as p\n"
    "import policyextract.pipeline.runner as runner\n"
    "assert issubclass(p.ExtractionPipeline, runner.ExtractionPipeline)\n"
    "assert modules.extraction.entry.ExtractionPipeline is p.ExtractionPipeline\n"
    "print('ok')",
    "import modules.extraction.pipeline as p\nimport modules.extraction.entry\n"
    "assert modules.extraction.entry.ExtractionPipeline is p.ExtractionPipeline\n"
    "print('ok')",
    "import modules.extraction.host_hooks\nimport policyextract.pipeline.runner\n"
    "import modules.extraction.pipeline\nprint('ok')",
)

# Milestone 3d step 2: the coverage views are generated from the catalog and the
# product manifests by policyextract.registry. The catalog and the registry import
# neither the ontology, the prompts nor the profiles, and whichever module is
# imported first, POLICY_TYPE_CONSTRAINTS['commercial_auto'] stays the Commercial
# Auto module object.
_M3D_CONSTRAINT_IDENTITY_CHECK = (
    "from policyextract.ontology.registry import POLICY_TYPE_CONSTRAINTS\n"
    "from policyextract.products.commercial_auto.ontology import (\n"
    "    COMMERCIAL_AUTO_ALLOWED_FAMILIES,\n"
    "    COMMERCIAL_AUTO_CONSTRAINT,\n"
    ")\n"
    "import core.coverage_ontology\n"
    "from modules.extraction.products.commercial_auto.ontology import (\n"
    "    COMMERCIAL_AUTO_CONSTRAINT as SHIM_CONSTRAINT,\n"
    ")\n"
    "assert POLICY_TYPE_CONSTRAINTS['commercial_auto'] is COMMERCIAL_AUTO_CONSTRAINT\n"
    "assert core.coverage_ontology.POLICY_TYPE_CONSTRAINTS is POLICY_TYPE_CONSTRAINTS\n"
    "assert SHIM_CONSTRAINT is COMMERCIAL_AUTO_CONSTRAINT\n"
    "assert COMMERCIAL_AUTO_CONSTRAINT['allowed_families'] is COMMERCIAL_AUTO_ALLOWED_FAMILIES\n"
    "print('ok')"
)
_M3D_NOTHING_ELSE_LOADED = (
    "import sys\n"
    "loaded = sorted(\n"
    "    m for m in sys.modules\n"
    "    if m.split('.')[0] in {'core', 'modules', 'utils'}\n"
    "    or m.startswith(('policyextract.ontology', 'policyextract.prompting',\n"
    "                     'policyextract.pipeline', 'policyextract.validation',\n"
    "                     'policyextract.products.product_profiles',\n"
    "                     'policyextract.products.commercial_auto.profile'))\n"
    ")\n"
    "assert not loaded, loaded\n"
)
_M3D_REGISTRY_SCRIPTS = (
    (
        "import policyextract.catalog.types\n"
        "from policyextract.catalog import iter_families\n"
        "assert len(iter_families()) == 8\n"
        + _M3D_NOTHING_ELSE_LOADED
        + "assert 'policyextract.registry' not in sys.modules\n"
        + _M3D_CONSTRAINT_IDENTITY_CHECK
    ),
    (
        "from policyextract.registry import default_registry\n"
        "assert default_registry().enabled_product_ids() == "
        "('personal_auto', 'commercial_auto')\n"
        + _M3D_NOTHING_ELSE_LOADED
        + _M3D_CONSTRAINT_IDENTITY_CHECK
    ),
    (
        "import policyextract.products.commercial_auto.manifest\n"
        "import policyextract.registry.legacy_views\n"
        + _M3D_NOTHING_ELSE_LOADED
        + "import policyextract.ontology.vocabulary\n"
        + _M3D_CONSTRAINT_IDENTITY_CHECK
    ),
    (
        "import policyextract.products.personal_auto.manifest\n"
        "import policyextract.ontology.normalization\n"
        "import policyextract.products.product_profiles\n" + _M3D_CONSTRAINT_IDENTITY_CHECK
    ),
    (
        "import modules.extraction.products.commercial_auto.ontology\n"
        "import policyextract.registry\n"
        "import policyextract.pipeline.cache_version\n" + _M3D_CONSTRAINT_IDENTITY_CHECK
    ),
)


_IMPORT_ISOLATION_SCRIPTS = (
    "import core.coverage_ontology; print('ok')",
    (
        "import modules.extraction\n"
        "import modules.extraction.product_profiles\n"
        "from modules.extraction.products.commercial_auto.ontology "
        "import COMMERCIAL_AUTO_CONSTRAINT\n"
        "import core.coverage_ontology\n"
        "assert (\n"
        "    core.coverage_ontology.POLICY_TYPE_CONSTRAINTS['commercial_auto']\n"
        "    is COMMERCIAL_AUTO_CONSTRAINT\n"
        ")\n"
        "print('ok')"
    ),
    (
        "import core.coverage_ontology\n"
        "import modules.extraction\n"
        "import modules.extraction.product_profiles\n"
        "from modules.extraction.products.commercial_auto.ontology "
        "import COMMERCIAL_AUTO_CONSTRAINT\n"
        "assert (\n"
        "    core.coverage_ontology.POLICY_TYPE_CONSTRAINTS['commercial_auto']\n"
        "    is COMMERCIAL_AUTO_CONSTRAINT\n"
        ")\n"
        "print('ok')"
    ),
    (
        "from modules.extraction.products.commercial_auto.ontology "
        "import COMMERCIAL_AUTO_CONSTRAINT\n"
        "import modules.extraction.product_profiles\n"
        "import core.coverage_ontology\n"
        "assert (\n"
        "    core.coverage_ontology.POLICY_TYPE_CONSTRAINTS['commercial_auto']\n"
        "    is COMMERCIAL_AUTO_CONSTRAINT\n"
        ")\n"
        "print('ok')"
    ),
    # Library paths (Milestone 2, batch A): taxonomy, contract and redaction live in
    # policyextract, and the app paths are re-export shims of the same objects. The
    # shim-first and library-first orders must both give one object per name.
    (
        "import core.document_taxonomy as core_taxonomy\n"
        "import core.extraction_contract as core_contract\n"
        "import modules.extraction.extraction_contract as module_contract\n"
        "import core.telemetry as telemetry\n"
        "import policyextract.taxonomy as taxonomy\n"
        "import policyextract.contract as contract\n"
        "import policyextract._redaction as redaction\n"
        "assert core_taxonomy.DOCUMENT_TYPES is taxonomy.DOCUMENT_TYPES\n"
        "assert core_taxonomy.EXTRACTION_GOAL_GROUPS is taxonomy.EXTRACTION_GOAL_GROUPS\n"
        "for name in ('EXTRACTION_CONTRACT_VERSION', 'EXTRACTION_MODEL', 'ROUTING_MODEL',\n"
        "             'THINKING_LEVEL', 'extraction_contract_fingerprint',\n"
        "             'static_carrier_hints_digest'):\n"
        "    assert getattr(core_contract, name) is getattr(contract, name), name\n"
        "    assert getattr(module_contract, name) is getattr(contract, name), name\n"
        "for name in ('SENSITIVE_KEYS', 'VIN_RE', 'error_summary', 'private_hash',\n"
        "             'redact_payload', 'redact_value', 'short_hash'):\n"
        "    assert getattr(telemetry, name) is getattr(redaction, name), name\n"
        "print('ok')"
    ),
    (
        "import policyextract._redaction as redaction\n"
        "import policyextract.contract as contract\n"
        "import policyextract.taxonomy as taxonomy\n"
        "import sys\n"
        "leaked = sorted(m for m in sys.modules if m.split('.')[0] in {'core', 'modules'})\n"
        "assert not leaked, leaked\n"
        "import core.telemetry as telemetry\n"
        "import modules.extraction.extraction_contract as module_contract\n"
        "import core.extraction_contract as core_contract\n"
        "import core.document_taxonomy as core_taxonomy\n"
        "assert core_taxonomy.DOCUMENT_TYPES is taxonomy.DOCUMENT_TYPES\n"
        "assert core_taxonomy.EXTRACTION_GOAL_GROUPS is taxonomy.EXTRACTION_GOAL_GROUPS\n"
        "for name in ('EXTRACTION_CONTRACT_VERSION', 'EXTRACTION_MODEL', 'ROUTING_MODEL',\n"
        "             'THINKING_LEVEL', 'extraction_contract_fingerprint',\n"
        "             'static_carrier_hints_digest'):\n"
        "    assert getattr(core_contract, name) is getattr(contract, name), name\n"
        "    assert getattr(module_contract, name) is getattr(contract, name), name\n"
        "for name in ('SENSITIVE_KEYS', 'VIN_RE', 'error_summary', 'private_hash',\n"
        "             'redact_payload', 'redact_value', 'short_hash'):\n"
        "    assert getattr(telemetry, name) is getattr(redaction, name), name\n"
        "print('ok')"
    ),
    # Library paths (Milestone 2, batch B): the coverage ontology package lives in
    # policyextract.ontology and the Commercial Auto product ontology in
    # policyextract.products.commercial_auto. The app paths are re-export shims, and
    # the shim-first and library-first orders must both give one object per name.
    "import policyextract.ontology.registry; print('ok')",
    (
        "import policyextract.products.commercial_auto.ontology as product\n"
        "import policyextract.ontology.registry as registry\n"
        "import policyextract.ontology.vocabulary as vocabulary\n"
        "import policyextract.ontology.normalization as normalization\n"
        "import policyextract.ontology.display as display\n"
        "import policyextract.ontology.limits as limits\n"
        "import sys\n"
        "leaked = sorted(m for m in sys.modules if m.split('.')[0] in {'core', 'modules'})\n"
        "assert not leaked, leaked\n"
        "import core.coverage_ontology as core_registry\n"
        "import core.coverage_extraction_vocabulary as core_vocabulary\n"
        "import core.coverage_normalization as core_normalization\n"
        "import core.display_format as core_display\n"
        "import core.policy_limits as core_limits\n"
        "import core.coverage_persistence as persistence\n"
        "import modules.extraction.product_profiles\n"
        "import modules.extraction.products.commercial_auto.ontology as module_product\n"
        "for shim, lib in ((core_registry, registry), (core_vocabulary, vocabulary),\n"
        "                  (core_normalization, normalization), (core_display, display),\n"
        "                  (module_product, product)):\n"
        "    for name in shim.__all__:\n"
        "        assert getattr(shim, name) is getattr(lib, name), (shim.__name__, name)\n"
        "constraints = registry.POLICY_TYPE_CONSTRAINTS\n"
        "assert constraints['commercial_auto'] is product.COMMERCIAL_AUTO_CONSTRAINT\n"
        "assert core_limits.resolve_policy_limits is limits.resolve_policy_limits\n"
        "assert persistence.coverage_to_dict is limits.coverage_to_dict\n"
        "print('ok')"
    ),
    (
        "import core.policy_limits as core_limits\n"
        "import core.coverage_persistence as persistence\n"
        "import core.display_format as core_display\n"
        "import core.coverage_normalization as core_normalization\n"
        "import core.coverage_extraction_vocabulary as core_vocabulary\n"
        "import modules.extraction\n"
        "import modules.extraction.product_profiles\n"
        "import modules.extraction.products.commercial_auto.ontology as module_product\n"
        "import core.coverage_ontology as core_registry\n"
        "import policyextract.ontology.registry as registry\n"
        "import policyextract.ontology.vocabulary as vocabulary\n"
        "import policyextract.ontology.normalization as normalization\n"
        "import policyextract.ontology.display as display\n"
        "import policyextract.ontology.limits as limits\n"
        "import policyextract.products.commercial_auto.ontology as product\n"
        "for shim, lib in ((core_registry, registry), (core_vocabulary, vocabulary),\n"
        "                  (core_normalization, normalization), (core_display, display),\n"
        "                  (module_product, product)):\n"
        "    for name in shim.__all__:\n"
        "        assert getattr(shim, name) is getattr(lib, name), (shim.__name__, name)\n"
        "constraints = core_registry.POLICY_TYPE_CONSTRAINTS\n"
        "assert constraints['commercial_auto'] is product.COMMERCIAL_AUTO_CONSTRAINT\n"
        "assert core_limits.apply_derived_limit_display is limits.apply_derived_limit_display\n"
        "assert persistence.coverage_to_dict is limits.coverage_to_dict\n"
        "print('ok')"
    ),
    # Library paths (Milestone 2, batch C): the canonical content model lives in
    # policyextract.model and the small helpers in policyextract._util. The app paths
    # re-export the same objects in shim-first and library-first order, and the
    # library modules load no core, modules or utils package.
    _BATCH_C_SHIM_IMPORTS + _BATCH_C_LIBRARY_IMPORTS + _BATCH_C_IDENTITY_CHECK,
    (
        _BATCH_C_LIBRARY_IMPORTS + "import sys\n"
        "leaked = sorted(\n"
        "    m for m in sys.modules if m.split('.')[0] in {'core', 'modules', 'utils'}\n"
        ")\n"
        "assert not leaked, leaked\n" + _BATCH_C_SHIM_IMPORTS + _BATCH_C_IDENTITY_CHECK
    ),
    # Library paths (Milestone 3a): the provider contracts live in
    # policyextract.providers.base, and the result cache in policyextract.hooks. The
    # app paths give the same objects in shim-first and library-first order.
    (
        "import modules.extraction.provider as shim\n"
        "import modules.extraction.extraction_local_cache as local_cache\n"
        "import policyextract.providers as providers\n"
        "import policyextract.providers.base as base\n"
        "import policyextract.hooks as hooks\n"
        "for name in shim.__all__:\n"
        "    assert getattr(shim, name) is getattr(base, name), name\n"
        "    assert getattr(providers, name) is getattr(base, name), name\n"
        "assert hooks.TokenUsage is base.TokenUsage\n"
        "assert local_cache.DEFAULT_CACHE_TTL_HOURS is hooks.DEFAULT_CACHE_TTL_HOURS\n"
        "assert local_cache.FileResultCache is hooks.FileResultCache\n"
        "print('ok')"
    ),
    (
        "import policyextract.hooks as hooks\n"
        "import policyextract.providers.base as base\n"
        "import sys\n"
        "leaked = sorted(m for m in sys.modules if m.split('.')[0] in {'core', 'modules'})\n"
        "assert not leaked, leaked\n"
        "import modules.extraction.provider as shim\n"
        "import modules.extraction.extraction_local_cache as local_cache\n"
        "for name in shim.__all__:\n"
        "    assert getattr(shim, name) is getattr(base, name), name\n"
        "assert local_cache.FileResultCache is hooks.FileResultCache\n"
        "print('ok')"
    ),
    # The PDF sandbox and PdfProcessor live in policyextract.pdf; the app paths are
    # partial shims that re-export the data types and constants, in either import order.
    (
        "import modules.extraction.pdf_ops as ops_shim\n"
        "import core.platform.pdf_sandbox as sandbox_shim\n"
        "import policyextract.pdf.ops as ops\n"
        "import policyextract.pdf.sandbox as sandbox\n"
        "names = ('PAGE_TEXT_CHAR_BUDGET', 'UNSAFE_PDF_MESSAGE', 'PdfPage', 'SandboxedPdf')\n"
        "for name in names:\n"
        "    assert getattr(sandbox_shim, name) is getattr(sandbox, name), name\n"
        "assert sandbox_shim._CHILD_SCRIPT is sandbox._CHILD_SCRIPT\n"
        "assert issubclass(ops_shim.PdfProcessor, ops.PdfProcessor)\n"
        "print('ok')"
    ),
    (
        "import policyextract.pdf as pdf\n"
        "import sys\n"
        "leaked = sorted(m for m in sys.modules if m.split('.')[0] in {'core', 'modules'})\n"
        "assert not leaked, leaked\n"
        "import core.platform.pdf_sandbox as sandbox_shim\n"
        "import modules.extraction.pdf_ops as ops_shim\n"
        "assert sandbox_shim.SandboxedPdf is pdf.SandboxedPdf\n"
        "assert issubclass(ops_shim.PdfProcessor, pdf.PdfProcessor)\n"
        "print('ok')"
    ),
    _M3B_LEAF_SHIM_IMPORTS + _M3B_LEAF_LIBRARY_IMPORTS + _M3B_LEAF_IDENTITY_CHECK,
    (
        _M3B_LEAF_LIBRARY_IMPORTS + "import sys\n"
        "leaked = sorted(\n"
        "    m for m in sys.modules if m.split('.')[0] in {'core', 'modules', 'utils'}\n"
        ")\n"
        "assert not leaked, leaked\n" + _M3B_LEAF_SHIM_IMPORTS + _M3B_LEAF_IDENTITY_CHECK
    ),
    _M3B_ASSEMBLY_SHIM_IMPORTS + _M3B_ASSEMBLY_LIBRARY_IMPORTS + _M3B_ASSEMBLY_IDENTITY_CHECK,
    (
        _M3B_ASSEMBLY_LIBRARY_IMPORTS + "import sys\n"
        "leaked = sorted(\n"
        "    m for m in sys.modules if m.split('.')[0] in {'core', 'modules', 'utils'}\n"
        ")\n"
        "assert not leaked, leaked\n" + _M3B_ASSEMBLY_SHIM_IMPORTS + _M3B_ASSEMBLY_IDENTITY_CHECK
    ),
    _M3B_PRODUCT_SHIM_IMPORTS + _M3B_PRODUCT_LIBRARY_IMPORTS + _M3B_PRODUCT_IDENTITY_CHECK,
    (
        _M3B_PRODUCT_LIBRARY_IMPORTS + "import sys\n"
        "leaked = sorted(\n"
        "    m for m in sys.modules if m.split('.')[0] in {'core', 'modules', 'utils'}\n"
        ")\n"
        "assert not leaked, leaked\n" + _M3B_PRODUCT_SHIM_IMPORTS + _M3B_PRODUCT_IDENTITY_CHECK
    ),
    *_M3B_PRODUCT_ENTRY_SCRIPTS,
    _M3B_ROUTING_SHIM_IMPORTS + _M3B_ROUTING_LIBRARY_IMPORTS + _M3B_ROUTING_IDENTITY_CHECK,
    (
        _M3B_ROUTING_LIBRARY_IMPORTS + "import sys\n"
        "leaked = sorted(\n"
        "    m for m in sys.modules if m.split('.')[0] in {'core', 'modules', 'utils'}\n"
        ")\n"
        "assert not leaked, leaked\n" + _M3B_ROUTING_SHIM_IMPORTS + _M3B_ROUTING_IDENTITY_CHECK
    ),
    *_M3B_ROUTING_ENTRY_SCRIPTS,
    _M3B_RUNNER_PREP_SHIM_IMPORTS
    + _M3B_RUNNER_PREP_LIBRARY_IMPORTS
    + _M3B_RUNNER_PREP_IDENTITY_CHECK,
    (
        _M3B_RUNNER_PREP_LIBRARY_IMPORTS + "import sys\n"
        "assert ids.new_correlation_id('extract').startswith('extract_')\n"
        "assert cache_keys.extraction_result_cache_scope(None) == 'auto'\n"
        "leaked = sorted(\n"
        "    m for m in sys.modules if m.split('.')[0] in {'core', 'modules', 'utils'}\n"
        ")\n"
        "assert not leaked, leaked\n"
        + _M3B_RUNNER_PREP_SHIM_IMPORTS
        + _M3B_RUNNER_PREP_IDENTITY_CHECK
    ),
    "import modules.extraction.host_hooks\nimport modules.extraction.pipeline\n"
    + _M3B_SOFT_LIMIT_CHECK,
    "import modules.extraction.pipeline\nimport modules.extraction.host_hooks\n"
    + _M3B_SOFT_LIMIT_CHECK,
    "import modules.extraction.host_config\nimport modules.extraction.host_hooks\n"
    + _M3B_SOFT_LIMIT_CHECK,
    _M3B_RUNNER_SHIM_IMPORTS + _M3B_RUNNER_LIBRARY_IMPORTS + _M3B_RUNNER_IDENTITY_CHECK,
    (
        _M3B_RUNNER_LIBRARY_IMPORTS + "import sys\n"
        "assert runner.ExtractionPipeline(object())._reraise == ()\n"
        "leaked = sorted(\n"
        "    m for m in sys.modules\n"
        "    if m.split('.')[0] in {'core', 'modules', 'utils', 'celery', 'sqlalchemy', 'loguru'}\n"
        ")\n"
        "assert not leaked, leaked\n" + _M3B_RUNNER_SHIM_IMPORTS + _M3B_RUNNER_IDENTITY_CHECK
    ),
    *_M3B_RUNNER_ENTRY_SCRIPTS,
    *_M3D_REGISTRY_SCRIPTS,
)


def _fresh_python(script: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        os.pathsep.join([str(_REPO_ROOT), existing]) if existing else str(_REPO_ROOT)
    )
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=_REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_coverage_ontology_import_is_isolated_from_extraction_package_init():
    for script in _IMPORT_ISOLATION_SCRIPTS:
        result = _fresh_python(script)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip().splitlines()[-1] == "ok"


def test_personal_auto_does_not_request_unevaluated_verification():
    from modules.extraction.validation import ValidationResult

    profile = get_product_profile("personal_auto")
    payload = {
        "vehicles": [{"vin": "invalid"}],
        "coverages": [{"coverage_code": "RENTAL", "vehicle_vin": None}],
    }
    assert profile.verification_targets(payload, ValidationResult()) == ()
    assert profile.build_targeted_verification_request(()) is None
