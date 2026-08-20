"""Unit tests for policy collection editor parse/validate commands."""

from __future__ import annotations

from core.application.extraction_review import parse_review_collection_overrides
from core.application.policy_collection_edits import (
    coverage_edit_blocker,
    eligible_coverage_vins,
    parse_coverage_rows,
    parse_driver_rows,
    parse_interest_rows,
    parse_named_collections,
    parse_vehicle_rows,
    records_to_form_items,
)
from core.coverage_ontology import COVERAGE_REGISTRY


def test_parse_vehicle_rows_rejects_invalid_year_and_gvw():
    result = parse_vehicle_rows(
        [
            ("vehicles.0.year", "not-a-year"),
            ("vehicles.0.make", "Freightliner"),
            ("vehicles.0.model", "Cascadia"),
            ("vehicles.0.vin", ""),
            ("vehicles.0.gvw", "12"),
            ("vehicles.0.type", ""),
            ("vehicles.0.chassis", ""),
            ("vehicles.0.body", ""),
        ]
    )
    assert result.collection_error is None
    assert result.errors[0]["year"]
    assert result.errors[0]["gvw"]


def test_parse_vehicle_rows_normalizes_vin():
    result = parse_vehicle_rows(
        [
            ("vehicles.0.year", "2020"),
            ("vehicles.0.make", "Ford"),
            ("vehicles.0.model", "F150"),
            ("vehicles.0.vin", "1ftfw1et5dfc10312"),
            ("vehicles.0.gvw", "8500"),
            ("vehicles.0.type", "Truck"),
            ("vehicles.0.chassis", ""),
            ("vehicles.0.body", ""),
        ]
    )
    assert not result.errors
    assert result.normalized[0]["vin"] == "1FTFW1ET5DFC10312"
    assert result.normalized[0]["year"] == 2020
    assert result.normalized[0]["gvw"] == 8500


def test_parse_driver_rows_requires_full_name():
    result = parse_driver_rows(
        [
            ("drivers.0.full_name", ""),
            ("drivers.0.license_number", "D123"),
            ("drivers.0.is_excluded", "1"),
        ]
    )
    assert result.errors[0]["full_name"]


def test_parse_coverage_rows_rejects_unknown_code_and_slash_limit():
    code = next(iter(COVERAGE_REGISTRY))
    result = parse_coverage_rows(
        [
            ("coverages.0.coverage_code", "NOT_A_REAL_CODE"),
            ("coverages.0.vehicle_vin", ""),
            ("coverages.0.per_person", ""),
            ("coverages.0.per_accident", ""),
            ("coverages.0.per_occurrence", "100/300"),
            ("coverages.0.combined_single_limit", ""),
            ("coverages.0.aggregate", ""),
            ("coverages.0.deductible", ""),
            ("coverages.0.limit_descriptor", ""),
            ("coverages.1.coverage_code", code),
            ("coverages.1.vehicle_vin", ""),
            ("coverages.1.per_person", ""),
            ("coverages.1.per_accident", ""),
            ("coverages.1.per_occurrence", "100/300"),
            ("coverages.1.combined_single_limit", ""),
            ("coverages.1.aggregate", ""),
            ("coverages.1.deductible", ""),
            ("coverages.1.limit_descriptor", ""),
        ],
        eligible_vins=set(),
    )
    assert result.errors[0]["coverage_code"] == "Select a canonical coverage."
    assert "per_occurrence" in result.errors[1]


def test_eligible_coverage_vins_requires_unique_vin():
    vin_a = "1FTFW1ET5DFC10312"
    vin_b = "1HGCM82633A004352"
    assert eligible_coverage_vins([vin_a, vin_a]) == set()
    assert eligible_coverage_vins([vin_a, vin_b]) == {vin_a, vin_b}


def test_coverage_edit_blocker_unknown_code():
    class _Cov:
        code = "LEGACY_UNKNOWN"
        vehicle_vin = None

    class _Veh:
        vin = "VINAAAAAAAAAAAAAA"

    message = coverage_edit_blocker(coverages=[_Cov()], vehicle_vins=[_Veh().vin])
    assert message and "unknown ontology" in message


def test_parse_interest_rows_rejects_duplicate_and_bad_type():
    result = parse_interest_rows(
        [
            ("interests.0.name", "Acme"),
            ("interests.0.address", "1 Main"),
            ("interests.0.interest_type", "Certificate Holder"),
            ("interests.1.name", "Acme"),
            ("interests.1.address", "1 Main"),
            ("interests.1.interest_type", "Certificate Holder"),
            ("interests.2.name", "Other Co"),
            ("interests.2.address", ""),
            ("interests.2.interest_type", "Not A Type"),
        ]
    )
    assert result.errors[1]["name"] == "Duplicate additional-interest row."
    assert result.errors[2]["interest_type"]


def test_workbench_and_review_reject_the_same_slash_limit_and_unmatched_vin():
    code = next(iter(COVERAGE_REGISTRY))
    items = [
        ("vehicles.0.year", "2020"),
        ("vehicles.0.make", "Ford"),
        ("vehicles.0.model", "F150"),
        ("vehicles.0.vin", "1FTFW1ET5DFC10312"),
        ("vehicles.0.gvw", "8500"),
        ("vehicles.0.type", "Truck"),
        ("vehicles.0.chassis", ""),
        ("vehicles.0.body", ""),
        ("coverages.0.coverage_code", code),
        ("coverages.0.vehicle_vin", "HHHHHHHHHHHHHHHHH"),
        ("coverages.0.per_person", ""),
        ("coverages.0.per_accident", ""),
        ("coverages.0.per_occurrence", "100/300"),
        ("coverages.0.combined_single_limit", ""),
        ("coverages.0.aggregate", ""),
        ("coverages.0.deductible", ""),
        ("coverages.0.limit_descriptor", ""),
    ]
    vehicles = parse_vehicle_rows(items)
    workbench = parse_coverage_rows(
        items,
        eligible_vins=eligible_coverage_vins(row.get("vin") for row in vehicles.normalized),
    )
    review = parse_review_collection_overrides(
        items,
        flags={"vehicles": True, "coverages": True},
    )

    assert workbench.errors[0]["per_occurrence"] == "Enter one non-negative monetary amount."
    assert workbench.errors[0]["vehicle_vin"] == (
        "Select one of this policy's uniquely identified vehicles."
    )
    assert review.coverage_errors[0] == workbench.errors[0]
    assert review.has_errors is True
    shared = parse_named_collections(items, kinds=("vehicles", "coverages"))
    assert shared["coverages"].errors[0] == workbench.errors[0]


def test_records_to_form_items_round_trip_normalizes_driver_exclusion():
    items = records_to_form_items(
        "drivers",
        [{"full_name": "Ada Lovelace", "license_number": "D1", "is_excluded": True}],
    )
    parsed = parse_named_collections(items, kinds=("drivers",))["drivers"]
    assert parsed.errors == {}
    assert parsed.normalized[0]["is_excluded"] is True
    assert parsed.normalized[0]["full_name"] == "Ada Lovelace"


def test_streamlit_collection_helper_normalizes_vin_through_shared_parser():
    from views.process_policies_review_form import _normalized_collection_records

    rows = _normalized_collection_records(
        "vehicles",
        [
            {
                "year": "2020",
                "make": "Ford",
                "model": "F150",
                "vin": "1ftfw1et5dfc10312",
                "gvw": "8500",
                "type": "Truck",
                "chassis": "",
                "body": "",
            }
        ],
    )
    assert rows[0]["vin"] == "1FTFW1ET5DFC10312"
    assert rows[0]["year"] == 2020
