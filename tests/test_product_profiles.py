import hashlib
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from policyextract.ontology.registry import (
    POLICY_TYPE_CONSTRAINTS,
    is_coverage_allowed_for_policy_type,
)
from policyextract.products.commercial_auto.ontology import COMMERCIAL_AUTO_CONSTRAINT
from policyextract.products.commercial_auto.schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
from policyextract.products.product_profiles import (
    COMMERCIAL_AUTO_PROFILE,
    get_product_profile,
    registered_product_types,
)
from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.prompting.prompts import (
    get_extract_all_prompt,
    get_extract_coi_prompt,
    get_extract_endorsement_prompt,
)
from policyextract.prompting.schemas import (
    COI_SUMMARY_SCHEMA,
    COMPLETE_POLICY_SCHEMA,
    ENDORSEMENT_SCHEMA,
    build_complete_policy_schema,
)
from policyextract.taxonomy import DOCUMENT_TYPES

# Approved coverage contract and shared COI rows; source goldens remain independently reviewed.
EXPECTED_PARITY_HASHES = {
    "full_prompt_unpinned": "6fe1cdf0b802a5b89bbe69e263bb111376dcd83e425f4aded3b5f6957bffc8d7",
    "full_prompt_pinned_with_hint": "c4811a0329c8af957d29a5a192944668a27fec627ba2a772d6cdfc7a718f72ce",
    "coi_prompt_pinned_with_hint": "5f58dbccdd6ffa2d0e0459e239a85253effe2e157acf4d9c3fe379d61d43a34b",
    "endorsement_prompt_pinned_with_hint": "d77b74f2436432581c52a6516dd2af3695537db71cc0a7dace992f063f8c5187",
    "full_policy_schema": "1f55a063017e8f772e8bb77948285631016dd74befad0ad45c1757542f7bfaa1",
    "coi_schema": "8613e89050f926e52aafb1f9de9cf58778043d13d15a354dca22c7b98afb8390",
    "endorsement_schema": "ef5134fe4d313885e944282ac438073ceee498dc666c7eeabf0512b8e240ac84",
    "compact_registry": "685697c857ff9a1d2961dcc51f6de68edfd6ae8ca386315c03564b1f4e1ab32f",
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
    "full_policy_schema": "ff1a1937bfceb09d684c325053a360d09265a02c3c83266f0c8bd404351b13f9",
    "compact_registry": "b5306c93ae435149d3f8ec722fce070b787b1fea1b93e0afe5095bcdd0692882",
}

EXPECTED_GENERAL_LIABILITY_PARITY_HASHES = {
    "full_prompt_unpinned": "05a8f9f5de2f7549c0620f6341e738ea4a138ca1e9bc64ce634cff6984d58bed",
    "full_prompt_pinned_with_hint": "5dad936462931ee7f9d9098a2c1c488407ee13b3c03fc5342f4e30a15074919e",
    "coi_prompt_pinned_with_hint": "4325eb61a6317381e69578857e6f5251c2de312d4c13e3ab2521b8238c7e10c9",
    "endorsement_prompt_pinned_with_hint": "d77b74f2436432581c52a6516dd2af3695537db71cc0a7dace992f063f8c5187",
    "full_policy_schema": "472f4a2c23bf8f09a17fea5813603ff21c68f4052e538cc8ede5daa2957a67ba",
    "coi_schema": "8613e89050f926e52aafb1f9de9cf58778043d13d15a354dca22c7b98afb8390",
    "endorsement_schema": "ef5134fe4d313885e944282ac438073ceee498dc666c7eeabf0512b8e240ac84",
    "compact_registry": "7da1c4ae286e9d5c3720dd09684931673f80afdf5add1850dd11019a9fba046c",
}

# Milestone 3d: the request-contract hashes grouped by product module. The values
# are the dicts above, the same objects, so a product isolation test can check
# one product's hashes while another product's module is edited.
PARITY_HASHES_BY_PRODUCT = {
    "commercial_auto": EXPECTED_PARITY_HASHES,
    "personal_auto": EXPECTED_PERSONAL_AUTO_PARITY_HASHES,
    "general_liability": EXPECTED_GENERAL_LIABILITY_PARITY_HASHES,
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
    assert PARITY_HASHES_BY_PRODUCT["general_liability"] is EXPECTED_GENERAL_LIABILITY_PARITY_HASHES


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
    assert set(registered_product_types()) == {
        "personal_auto",
        "commercial_auto",
        "general_liability",
    }
    personal = get_product_profile("personal_auto")
    commercial = get_product_profile("commercial_auto")
    gl = get_product_profile("general_liability")
    assert personal is not None and commercial is not None and gl is not None
    assert commercial is COMMERCIAL_AUTO_PROFILE
    assert "compliance" not in personal.response_schema("full_policy")["properties"]
    assert "compliance" in commercial.response_schema("full_policy")["properties"]
    assert "general_liability" in gl.response_schema("full_policy")["properties"]
    assert "vehicles" not in gl.response_schema("full_policy")["properties"]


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

_M3B_ASSEMBLY_LIBRARY_IMPORTS = (
    "import policyextract.pipeline.canonical as canonical\n"
    "import policyextract.pipeline.extraction_assembly as extraction_assembly\n"
    "import policyextract.pipeline.gl_flat_limits as gl_flat_limits\n"
    "import policyextract.pipeline.legacy_repairs as legacy_repairs\n"
    "import policyextract.pipeline.memo_cargo_reefer as memo_cargo_reefer\n"
    "import policyextract.pipeline.memo_physical_damage as memo_physical_damage\n"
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

_M3B_ROUTING_LIBRARY_IMPORTS = (
    "import policyextract.routing as routing\n"
    "import policyextract.prompting.knowledge_base as knowledge_base\n"
    "import policyextract.prompting.extraction_hints as hints\n"
    "import policyextract.pipeline.extraction_invoke as invoke\n"
    "import policyextract.pipeline.policy_types as policy_types\n"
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

_M3B_RUNNER_PREP_LIBRARY_IMPORTS = (
    "import policyextract._util.ids as ids\n"
    "import policyextract.pipeline.cache_keys as cache_keys\n"
)
_M3B_SOFT_LIMIT_CHECK = (
    "from modules.extraction import host_config, host_hooks, pipeline\n"
    "assert host_hooks.SoftTimeLimitExceeded is host_config.SoftTimeLimitExceeded\n"
    "assert pipeline.SoftTimeLimitExceeded is host_config.SoftTimeLimitExceeded\n"
    "print('ok')"
)
_M3B_RUNNER_LIBRARY_IMPORTS = (
    "import policyextract.pipeline.runner as runner\n"
    "import policyextract.pipeline.extraction_outcomes as outcomes\n"
    "import policyextract.pipeline.cache_version as cache_version\n"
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
    "assert POLICY_TYPE_CONSTRAINTS['commercial_auto'] is COMMERCIAL_AUTO_CONSTRAINT\n"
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
        "('personal_auto', 'commercial_auto', 'general_liability')\n"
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
        "import policyextract.products.commercial_auto.ontology\n"
        "import policyextract.registry\n"
        "import policyextract.pipeline.cache_version\n" + _M3D_CONSTRAINT_IDENTITY_CHECK
    ),
)


_NO_APPLICATION_LOADED = (
    "import sys\n"
    "leaked = sorted(\n"
    "    m for m in sys.modules if m.split('.')[0] in {'core', 'modules', 'utils'}\n"
    ")\n"
    "assert not leaked, leaked\n"
    "print('ok')"
)

# Each script imports library modules in a fresh interpreter and checks that they
# load no application package (core, modules, utils).
_IMPORT_ISOLATION_SCRIPTS = (
    "import policyextract.ontology.registry; print('ok')",
    # Batch A: taxonomy, contract and redaction.
    (
        "import policyextract._redaction\n"
        "import policyextract.contract\n"
        "import policyextract.taxonomy\n" + _NO_APPLICATION_LOADED
    ),
    # Batch B: the coverage ontology package and the Commercial Auto product ontology.
    (
        "import policyextract.products.commercial_auto.ontology\n"
        "import policyextract.ontology.registry\n"
        "import policyextract.ontology.vocabulary\n"
        "import policyextract.ontology.normalization\n"
        "import policyextract.ontology.display\n"
        "import policyextract.ontology.limits\n" + _NO_APPLICATION_LOADED
    ),
    # Batch C: the canonical content model and the small helpers.
    _BATCH_C_LIBRARY_IMPORTS + _NO_APPLICATION_LOADED,
    # Milestone 3a: the provider contracts and the result cache.
    "import policyextract.hooks\nimport policyextract.providers.base\n" + _NO_APPLICATION_LOADED,
    "import policyextract.pdf\n" + _NO_APPLICATION_LOADED,
    _M3B_LEAF_LIBRARY_IMPORTS + _NO_APPLICATION_LOADED,
    _M3B_ASSEMBLY_LIBRARY_IMPORTS + _NO_APPLICATION_LOADED,
    _M3B_PRODUCT_LIBRARY_IMPORTS + _NO_APPLICATION_LOADED,
    *_M3B_PRODUCT_ENTRY_SCRIPTS,
    _M3B_ROUTING_LIBRARY_IMPORTS + _NO_APPLICATION_LOADED,
    *_M3B_ROUTING_ENTRY_SCRIPTS,
    (
        _M3B_RUNNER_PREP_LIBRARY_IMPORTS + "import sys\n"
        "assert ids.new_correlation_id('extract').startswith('extract_')\n"
        "assert cache_keys.extraction_result_cache_scope(None) == 'auto'\n" + _NO_APPLICATION_LOADED
    ),
    "import modules.extraction.host_hooks\nimport modules.extraction.pipeline\n"
    + _M3B_SOFT_LIMIT_CHECK,
    "import modules.extraction.pipeline\nimport modules.extraction.host_hooks\n"
    + _M3B_SOFT_LIMIT_CHECK,
    "import modules.extraction.host_config\nimport modules.extraction.host_hooks\n"
    + _M3B_SOFT_LIMIT_CHECK,
    (
        _M3B_RUNNER_LIBRARY_IMPORTS + "import sys\n"
        "assert runner.ExtractionPipeline(object())._reraise == ()\n"
        "leaked = sorted(\n"
        "    m for m in sys.modules\n"
        "    if m.split('.')[0] in {'core', 'modules', 'utils', 'celery', 'sqlalchemy', 'loguru'}\n"
        ")\n"
        "assert not leaked, leaked\n"
        "print('ok')"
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


def test_library_import_orders_load_no_application_package():
    for script in _IMPORT_ISOLATION_SCRIPTS:
        result = _fresh_python(script)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip().splitlines()[-1] == "ok"


def test_personal_auto_does_not_request_unevaluated_verification():
    from policyextract.validation import ValidationResult

    profile = get_product_profile("personal_auto")
    payload = {
        "vehicles": [{"vin": "invalid"}],
        "coverages": [{"coverage_code": "RENTAL", "vehicle_vin": None}],
    }
    assert profile.verification_targets(payload, ValidationResult()) == ()
    assert profile.build_targeted_verification_request(()) is None


def test_extract_profile_product_data_defaults_to_none_for_auto_and_supports_custom_hooks():
    from policyextract.products.product_profiles import extract_profile_product_data

    raw = {"policy": {"policy_number": "P-1"}, "custom_section": {"tier": "gold"}, "empty": None}
    for product in registered_product_types():
        assert extract_profile_product_data(get_product_profile(product), raw) is None

    class KeysProfile:
        product_data_keys = ("custom_section", "empty", "missing")

    class MethodProfile:
        def extract_product_data(self, payload):
            return {"from_method": payload["custom_section"]["tier"]}

    class BadProfile:
        def extract_product_data(self, payload):
            return ["not", "a", "mapping"]

    extracted = extract_profile_product_data(KeysProfile(), raw)
    assert extracted == {"custom_section": {"tier": "gold"}}
    extracted["custom_section"]["tier"] = "mutated"
    assert raw["custom_section"]["tier"] == "gold"

    assert extract_profile_product_data(MethodProfile(), raw) == {"from_method": "gold"}
    with pytest.raises(TypeError, match="mapping or None"):
        extract_profile_product_data(BadProfile(), raw)


def test_custom_endorsement_profile_preserves_product_data_through_runner(tmp_path):
    from unittest.mock import patch

    from policyextract.hooks import FileResultCache
    from policyextract.pipeline.runner import ExtractionPipeline
    from policyextract.providers.base import OpaqueDocumentReference, StructuredGenerationResult
    from policyextract.testing.synthetic_pdf import build_text_pdf

    class EndorsementExtensionProfile:
        policy_type = "commercial_auto"
        product_data_keys = ("endorsement_schedule",)

        def compact_registry_json(self):
            return COMMERCIAL_AUTO_PROFILE.compact_registry_json()

        def response_schema(self, extraction_goal: str):
            return COMMERCIAL_AUTO_PROFILE.response_schema(extraction_goal)

        def build_prompt(self, extraction_goal: str, **kwargs):
            return COMMERCIAL_AUTO_PROFILE.build_prompt(extraction_goal, **kwargs)

        def validate_result(self, final_result, context=None, processor=None):
            return COMMERCIAL_AUTO_PROFILE.validate_result(final_result, context, processor)

    class StubProvider:
        def __init__(self):
            self.calls = 0

        def upload_document(self, file_bytes: bytes):
            return OpaqueDocumentReference("doc-end")

        def delete_document(self, document):
            return None

        def retries_for(self, correlation_id: str) -> int:
            return 0

        def last_call_retries(self) -> int:
            return 0

        def generate_structured(self, request):
            self.calls += 1
            return StructuredGenerationResult(
                text=json.dumps(
                    {
                        "parent_policy_number": "CA-END-100",
                        "endorsement_type": "vehicle_add",
                        "endorsement_form_number": "CA 99 10",
                        "effective_date": "2026-02-01",
                        "changes_summary": "Adds scheduled tractor",
                        "endorsement_schedule": {"unit_count": 2, "form_edition": "10 13"},
                    }
                ),
                finish_reason="STOP",
            )

    pdf_bytes = build_text_pdf(
        [
            "COMMERCIAL AUTO ENDORSEMENT",
            "Form CA 99 10",
            "Policy Number CA-END-100",
        ]
    )
    provider = StubProvider()
    cache = FileResultCache(tmp_path / "cache")
    custom_profile = EndorsementExtensionProfile()
    pipeline = ExtractionPipeline(provider, cache=cache)

    with patch("policyextract.pipeline.runner.get_product_profile", return_value=custom_profile):
        fresh, usage_fresh, err_fresh = pipeline.run(
            pdf_bytes,
            user_policy_type="commercial_auto",
            user_document_type="endorsement",
        )
        cached, usage_cached, err_cached = pipeline.run(
            pdf_bytes,
            user_policy_type="commercial_auto",
            user_document_type="endorsement",
        )

    assert err_fresh is None
    assert err_cached is None
    assert usage_fresh["source"] == "api"
    assert usage_cached["source"] == "cache"
    assert provider.calls == 1
    assert fresh["product_data"] == {
        "endorsement_schedule": {"unit_count": 2, "form_edition": "10 13"}
    }
    assert cached["product_data"] == fresh["product_data"]
