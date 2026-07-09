"""Tests for policy update diff display formatters."""

from views.policy_update_diff_display import (
    format_coverage_sig,
    format_driver_sig,
    format_scalar_display,
    format_vehicle_sig,
    prepare_update_diff_display,
)


def test_format_scalar_display_empty_values():
    assert format_scalar_display(None) == "—"
    assert format_scalar_display("") == "—"
    assert format_scalar_display("None") == "—"
    assert format_scalar_display("$200") == "$200"


def test_format_vehicle_sig_readable_label():
    line = format_vehicle_sig(
        ("VIN123456789", "2020", "Ford", "F250", "", "Truck", "", "")
    )
    assert "2020" in line
    assert "Ford" in line
    assert "F250" in line
    assert "6789" in line


def test_format_driver_sig_includes_excluded_and_license():
    line = format_driver_sig(("Jane Driver", "D1", "True"))
    assert "Jane Driver" in line
    assert "excluded" in line
    assert "D1" in line


def test_format_coverage_sig_includes_limit():
    line = format_coverage_sig(
        (
            "AUTO_LIAB",
            "auto_liability",
            "",
            "",
            "",
            "",
            "",
            "1000000",
            "",
            "",
            "",
        )
    )
    assert "AUTO_LIAB" in line
    assert "auto_liability" in line
    assert "$1,000,000 CSL" in line


def test_format_coverage_sig_uses_registry_display_name_when_type_missing():
    line = format_coverage_sig(
        (
            "COMP",
            "physical_damage",
            "",
            "3ALACWDT7FDGT3539",
            "",
            "",
            "",
            "",
            "",
            "2500",
            "",
        )
    )
    assert "Comprehensive / OTC" in line
    assert "COMP" in line
    assert "FDGT3539" in line or "3539" in line


def test_prepare_update_diff_display_scalar_labels():
    display = prepare_update_diff_display(
        [
            {
                "field": "naic_number",
                "old_value": None,
                "new_value": "35882",
            },
            {
                "field": "premium",
                "old_value": "$100",
                "new_value": "$200",
            },
        ]
    )
    assert display.total_change_groups == 2
    assert display.scalar_changes[0].label == "NAIC"
    assert display.scalar_changes[0].old_display == "—"
    assert display.scalar_changes[0].new_display == "35882"
    assert display.scalar_changes[1].label == "Premium"


def test_prepare_update_diff_display_hides_internal_fields():
    display = prepare_update_diff_display(
        [
            {
                "field": "extraction_extras",
                "old_value": "{}",
                "new_value": '{"audits": {}}',
            },
            {
                "field": "field_confidences",
                "old_value": "{}",
                "new_value": "{}",
            },
        ]
    )
    assert display.total_change_groups == 0


def test_prepare_update_diff_display_collection_delta_summary():
    display = prepare_update_diff_display(
        [
            {
                "field": "vehicles",
                "old_value": [
                    ("VINOLD123456", "2019", "Ford", "F150", "", "Truck", "", ""),
                ],
                "new_value": [
                    ("VINNEW123456", "2020", "Ford", "F250", "", "Truck", "", ""),
                ],
            }
        ]
    )
    assert display.total_change_groups == 1
    collection = display.collection_changes[0]
    assert collection.added_count == 1
    assert collection.removed_count == 1
    assert "+1 row added" in collection.summary
    assert "−1 row removed" in collection.summary
    assert any("2019" in line for line in collection.current_lines)
    assert any("2020" in line for line in collection.incoming_lines)


def test_prepare_update_diff_display_prefers_incoming_payload_for_collections():
    display = prepare_update_diff_display(
        [
            {
                "field": "drivers",
                "old_value": [("Jane Driver", "D1", "False")],
                "new_value": [("Jane Driver", "D1", "True")],
            }
        ],
        incoming_payload={
            "drivers": [
                {
                    "full_name": "Jane Driver",
                    "license_number": "D1",
                    "is_excluded": True,
                }
            ]
        },
    )
    collection = display.collection_changes[0]
    assert any("excluded" in line for line in collection.incoming_lines)
    assert any("Jane Driver" in line for line in collection.current_lines)


def test_prepare_update_diff_display_prefers_current_payload_for_saved_casing():
    display = prepare_update_diff_display(
        [
            {
                "field": "drivers",
                "old_value": [("abdulhaluk alkis", "l1", "")],
                "new_value": [("abdulhaluk alkis", "l1", "1")],
            }
        ],
        current_payload={
            "drivers": [
                {
                    "full_name": "Abdulhaluk Alkis",
                    "license_number": "L1",
                    "is_excluded": False,
                }
            ]
        },
        incoming_payload={
            "drivers": [
                {
                    "full_name": "Abdulhaluk Alkis",
                    "license_number": "L1",
                    "is_excluded": True,
                }
            ]
        },
    )
    collection = display.collection_changes[0]
    assert any("Abdulhaluk Alkis" in line for line in collection.current_lines)
    assert any("Abdulhaluk Alkis" in line for line in collection.incoming_lines)
    assert not any(line == "abdulhaluk alkis — L1" for line in collection.current_lines)


def test_prepare_update_diff_display_pairs_unique_coverage_modification():
    vin = "1FDBF6P86NKA63293"
    old = ("COMP", "physical_damage", "", vin, "", "", "", "", "", "1000", "")
    new = ("COMP", "physical_damage", "", vin, "", "", "", "", "", "2500", "")

    display = prepare_update_diff_display(
        [{"field": "coverages", "old_value": [old], "new_value": [new]}],
        current_payload={
            "coverages": [{"coverage_code": "COMP", "vehicle_vin": vin, "deductible": 1000}]
        },
        incoming_payload={
            "coverages": [{"coverage_code": "COMP", "vehicle_vin": vin, "deductible": 2500}]
        },
    )

    collection = display.collection_changes[0]
    assert collection.modified_count == 1
    assert collection.added_count == 0
    assert collection.removed_count == 0
    assert "$1,000" in collection.modified_pairs[0][0]
    assert "$2,500" in collection.modified_pairs[0][1]
    assert "~1 row modified" in collection.summary


def test_prepare_update_diff_display_keeps_duplicate_coverage_identities_unpaired():
    vin = "1FDBF6P86NKA63293"
    old = [
        ("COMP", "physical_damage", "", vin, "", "", "", "", "", "1000", ""),
        ("COMP", "physical_damage", "", vin, "", "", "", "", "", "2000", ""),
    ]
    new = [
        ("COMP", "physical_damage", "", vin, "", "", "", "", "", "3000", ""),
        ("COMP", "physical_damage", "", vin, "", "", "", "", "", "4000", ""),
    ]

    collection = prepare_update_diff_display(
        [{"field": "coverages", "old_value": old, "new_value": new}]
    ).collection_changes[0]

    assert collection.modified_pairs == []
    assert collection.added_count == 2
    assert collection.removed_count == 2


def test_prepare_update_diff_display_gl_limit_labels():
    display = prepare_update_diff_display(
        [
            {
                "field": "gl_occurrence_limit",
                "old_value": "—",
                "new_value": "$1,000,000",
            },
            {
                "field": "gl_general_aggregate",
                "old_value": "—",
                "new_value": "$2,000,000",
            },
        ]
    )
    assert display.total_change_groups == 2
    labels = {change.label for change in display.scalar_changes}
    assert "GL each occurrence" in labels
    assert "GL general aggregate" in labels
