"""Frozen pins for moved knowledge the extraction pipeline never calls.

The replay oracle in ``test_pipeline_replay.py`` cannot guard code outside the
pipeline: the canonical content model (``content_from_normalized_payload``,
called by the policy factory and query code), the NAIC carrier lookup behind it,
and ``coverage_display_order`` (called by a web presenter). Nor can it reach
inputs the pipeline replaces before a function sees them, such as a string
coverage flag on the policy dict passed to ``apply_derived_limit_display``
(``compute_summaries`` in extraction assembly recomputes the flags as bools
first). Milestone 2 moves them into ``policyextract``, so these tests freeze
their behavior on synthetic input first. They import the application paths,
which stay as re-export shims until Milestone 9, so the same test runs
unchanged before and after the move.

The contract fingerprint and the carrier hints digest are cache-key inputs; they
are frozen here as literals so a change in how they are built cannot pass by
recomputing them the same way.

Every value was observed on the pre-move code. As with the replay oracle, a
pure move must not change any of them.
"""

from __future__ import annotations

from core.canonical_policy import content_to_dict
from core.canonical_policy.adapters import content_from_normalized_payload
from core.display_format import coverage_display_order
from core.policy_limits import apply_derived_limit_display
from policyextract.contract import extraction_contract_fingerprint, static_carrier_hints_digest
from utils.naic_utils import resolve_naic_number

SYNTHETIC_VIN = "1HGCM82633A004352"
# Visible text that is not a VIN: kept, upper-cased, for review.
INVALID_VIN_TEXT = "not-a-vin x"

# NAIC codes of real carriers are public registry values, not customer data.
GEICO_GENERAL_NAIC = "35882"
GEICO_INDEMNITY_NAIC = "22055"


def _null_vehicle(**values) -> dict:
    return {
        "year": None,
        "make": None,
        "model": None,
        "vin": None,
        "gvw": None,
        "vehicle_type": None,
        "chassis": None,
        "body": None,
        **values,
    }


def _null_coverage(**values) -> dict:
    return {
        "coverage_code": None,
        "family": None,
        "type": None,
        "per_person": None,
        "per_accident": None,
        "per_occurrence": None,
        "combined_single_limit": None,
        "aggregate": None,
        "deductible": None,
        "limit_descriptor": None,
        "vehicle_vin": None,
        **values,
    }


def test_content_model_normalizes_a_synthetic_payload():
    payload = {
        "policy": {
            "policy_number": "CA-0000001",
            "carrier_name": "Geico General",
            # Not five digits, so the carrier name decides the NAIC.
            "naic_number": "1234",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "insured_name": "Example Trucking LLC",
            "premium": "$2,500.00",
        },
        "vehicles": [
            {"vin": INVALID_VIN_TEXT, "year": "2003", "make": "Example"},
            {"vin": SYNTHETIC_VIN.lower(), "gvw": "26,000"},
        ],
        "drivers": [
            {"full_name": "Pat Example", "is_excluded": "yes"},
            {"full_name": "Sam Example", "is_excluded": "No"},
        ],
        "coverages": [
            # The legacy property-damage column fills per_occurrence.
            {
                "coverage_code": "AUTO_LIAB_PD",
                "family": "auto_liability",
                "limit_property_damage": 100_000,
            },
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "vehicle_vin": INVALID_VIN_TEXT,
                "deductible": 1_000,
            },
        ],
    }

    content = content_to_dict(content_from_normalized_payload(payload))

    assert content == {
        "identity": {
            "policy_number": "CA0000001",
            "carrier_name": "Geico General",
            "underwriter_name": None,
            "naic_number": GEICO_GENERAL_NAIC,
            "account_type": None,
            "state": None,
            "financial_responsibility_name": None,
        },
        "term": {"effective_date": "2026-01-01", "expiration_date": "2027-01-01"},
        "named_insured": {
            "insured_name": "Example Trucking LLC",
            "business_name": None,
            "insured_address": None,
            "insured_city": None,
            "insured_state_code": None,
            "insured_zip": None,
        },
        "premium": {"amount": "2500", "currency": "USD", "display": "$2,500.00"},
        # Collections are sorted, so the valid VIN's vehicle comes first.
        "vehicles": [
            _null_vehicle(vin=SYNTHETIC_VIN, gvw=26_000),
            _null_vehicle(year=2003, make="Example", vin="NOT-A-VIN X"),
        ],
        "drivers": [
            {"full_name": "Pat Example", "license_number": None, "is_excluded": True},
            {"full_name": "Sam Example", "license_number": None, "is_excluded": False},
        ],
        "coverages": [
            _null_coverage(
                coverage_code="AUTO_LIAB_PD", family="auto_liability", per_occurrence=100_000
            ),
            _null_coverage(
                coverage_code="COMP",
                family="physical_damage",
                deductible=1_000,
                vehicle_vin="NOT-A-VIN X",
            ),
        ],
        "additional_interests": [],
        "product_extensions": {},
    }


def test_naic_lookup_resolves_carrier_names():
    # A valid explicit NAIC wins over the carrier name.
    assert resolve_naic_number("12345", "Geico General") == "12345"
    # An invalid explicit NAIC falls back to the carrier name.
    assert resolve_naic_number("1234", "Geico General") == GEICO_GENERAL_NAIC
    # A short name that is part of a longer registry name.
    assert resolve_naic_number(None, "Geico General") == GEICO_GENERAL_NAIC
    # A longer name that contains a registry name.
    assert (
        resolve_naic_number(None, "GEICO General Insurance Company of Example")
        == GEICO_GENERAL_NAIC
    )
    # The legal underwriter wins over the carrier brand.
    assert (
        resolve_naic_number(None, "Geico General", "GEICO Indemnity Company")
        == GEICO_INDEMNITY_NAIC
    )
    assert resolve_naic_number(None, "Synthetic Example Carrier") is None
    assert resolve_naic_number(None, None, None) is None


def test_coverage_display_order_groups_and_orders_by_vin():
    rows = [
        {"coverage_code": "COMP", "vehicle_vin": "2SYNTHETICVIN0002"},
        {"coverage_code": "UM_BI", "vehicle_vin": ""},
        {"coverage_code": "coll", "vehicle_vin": "1syntheticvin0001"},
        {"coverage_code": "AUTO_LIAB_CSL", "vehicle_vin": ""},
        {"coverage_code": "UIM_BI", "vehicle_vin": ""},
        {"coverage_code": "COLL", "vehicle_vin": ""},
    ]

    assert [coverage_display_order(row) for row in rows] == [
        (3, "2SYNTHETICVIN0002"),
        (2, ""),
        (3, "1SYNTHETICVIN0001"),
        (0, ""),
        (1, ""),
        # Physical damage without a VIN still sorts with the vehicle rows.
        (3, ""),
    ]
    ordered = sorted(rows, key=coverage_display_order)
    assert [(row["coverage_code"], row["vehicle_vin"]) for row in ordered] == [
        ("AUTO_LIAB_CSL", ""),
        ("UIM_BI", ""),
        ("UM_BI", ""),
        ("COLL", ""),
        ("coll", "1syntheticvin0001"),
        ("COMP", "2SYNTHETICVIN0002"),
    ]


def test_contract_fingerprint_and_carrier_hints_digest_are_frozen():
    # tests/test_cache_version.py pins the same fingerprint; this keeps it with
    # the Milestone 2 oracles that every move commit runs.
    assert extraction_contract_fingerprint() == "75db43f33b818935"
    assert static_carrier_hints_digest() == "bff43b78d526"


def test_derived_limit_display_overwrites_and_keeps_string_flags():
    # Flags a caller set as strings: a truthy one the coverages confirm is
    # replaced with the derived bool; a truthy one they do not explain is kept.
    policy = {"has_auto_liability": "Yes", "has_cargo": "Yes"}
    coverages = [
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limits": {"combined_single_limit": 1_000_000},
        }
    ]
    apply_derived_limit_display(policy, coverages)
    assert policy == {
        "has_auto_liability": True,
        "has_cargo": "Yes",
        "liability_limit": "$1,000,000 CSL",
        "non_trucking_liability_limit": "",
        "general_liability_limit": "",
        "gl_occurrence_limit": "",
        "gl_general_aggregate": "",
        "gl_products_completed_operations_aggregate": "",
        "cargo_limit": "",
        "cargo_deductible": "",
        "reefer_limit": "",
        "reefer_deductible": "",
        "um_uim_limit": "",
        "med_pay_limit": "",
        "pip_limit": "",
        "comp_deductible": "",
        "coll_deductible": "",
        "has_non_trucking_liability": False,
        "has_general_liability": False,
        "has_reefer": False,
        "has_full_collision": False,
    }
