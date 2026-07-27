"""Human-readable formatting for extraction review duplicate diffs."""

from __future__ import annotations

from core.application.extraction_review import build_diff_rows, format_review_diff_value
from core.application.policy_review import PolicyReviewPreview


def test_format_vehicle_signature_list_is_labeled() -> None:
    text = format_review_diff_value(
        [
            (
                "w1y4edhy2mt064741",
                "2021",
                "mercedes-benz",
                "sprinter",
                "290011000040824536",
                "straight truck",
                "cab chassis",
                "",
            )
        ],
        field="vehicles",
    )
    assert "VIN w1y4edhy2mt064741" in text
    assert "Year 2021" in text
    assert "Make mercedes-benz" in text
    assert "[(" not in text
    assert text.startswith("1. ")


def test_format_empty_collection_is_none() -> None:
    assert format_review_diff_value([], field="additional_interests") == "None"


def test_build_diff_rows_formats_collections_and_keeps_scalars() -> None:
    preview = PolicyReviewPreview(
        duplicate_info={
            "status": "update",
            "message": "Existing policy found with differences",
            "existing_policy_id": 1,
            "existing_policy_number": "9300180028",
        },
        diff_preview={
            "changes": [
                {
                    "field": "insured_name",
                    "old_value": "Khalil Alharaz",
                    "new_value": "Khalil Alharaz LLC",
                },
                {
                    "field": "vehicles",
                    "old_value": [("vin1", "2020", "ford", "transit", "", "van", "", "")],
                    "new_value": [("vin1", "2021", "ford", "transit", "", "van", "", "")],
                },
                {
                    "field": "additional_interests",
                    "old_value": [("4u logistics llc", "9235 sw 8th st", "")],
                    "new_value": [],
                },
            ]
        },
        has_existing_policy=True,
        duplicate_action="update_existing",
    )
    rows = {row.field: row for row in build_diff_rows(preview)}

    assert rows["insured_name"].database_value == "Khalil Alharaz"
    assert rows["insured_name"].change_kind == "changed"
    assert "VIN vin1" in rows["vehicles"].database_value
    assert "Year 2021" in rows["vehicles"].extracted_value
    assert rows["additional_interests"].extracted_value == "None"
    assert rows["additional_interests"].change_kind == "removed"
    assert "[(" not in rows["vehicles"].database_value
