from core.application.extraction_review import build_diff_rows
from core.application.policy_review import PolicyReviewPreview


def test_build_diff_rows_uses_history_style_values():
    preview = PolicyReviewPreview(
        duplicate_info={},
        diff_preview={
            "changes": [
                {"field": "document_type", "old_value": None, "new_value": "memorandum"},
                {
                    "field": "classification_signals",
                    "old_value": [],
                    "new_value": ["user_selected", "text_hint:memorandum"],
                },
                {
                    "field": "field_confidences",
                    "old_value": {"premium": "low"},
                    "new_value": None,
                },
                {
                    "field": "premium_audit_flag",
                    "old_value": None,
                    "new_value": "MISSING_DATA",
                },
                {
                    "field": "additional_interests",
                    "old_value": [
                        (
                            "ambufreight inc",
                            "4800 w 34th street ste c51,\nhouston, tx 77092",
                            "additional insured",
                        )
                    ],
                    "new_value": [],
                },
            ]
        },
        has_existing_policy=True,
        duplicate_action="update_existing",
    )

    rows = {row.field: row for row in build_diff_rows(preview)}

    assert "classification_signals" not in rows
    assert "field_confidences" not in rows
    assert "premium_audit_flag" not in rows
    assert "additional_interests" not in rows
    assert rows["document_type"].label == "Document Type"
    assert rows["document_type"].database_value == "—"
    assert rows["document_type"].edited_value == "Memorandum"


def test_build_diff_rows_shows_additional_interest_additions_only():
    preview = PolicyReviewPreview(
        duplicate_info={},
        diff_preview={
            "changes": [
                {
                    "field": "additional_interests",
                    "old_value": [
                        ("existing holder", "100 main st", "certificate holder"),
                    ],
                    "new_value": [
                        ("existing holder", "100 main st", "certificate holder"),
                        (
                            "ambufreight inc",
                            "4800 w 34th street ste c51,\nhouston, tx 77092",
                            "additional insured",
                        ),
                    ],
                },
            ]
        },
        has_existing_policy=True,
        duplicate_action="update_existing",
    )

    rows = {row.field: row for row in build_diff_rows(preview)}
    added = rows["additional_interests"]
    assert added.change_kind == "added"
    assert added.database_value == "—"
    assert "Ambufreight Inc" in added.edited_value
    assert "Additional Insured" in added.edited_value
    assert "4800 W 34th Street Ste C51" in added.edited_value
    assert "Houston, TX 77092" in added.edited_value
    assert "Existing Holder" not in added.edited_value
    assert "Certificate Holder" not in added.edited_value
