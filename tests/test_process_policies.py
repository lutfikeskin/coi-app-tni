from views.process_policies import resolve_review_naic


def test_resolve_review_naic_prefers_valid_explicit_value():
    value, warning = resolve_review_naic(
        {
            "carrier_name": "Progressive",
            "underwriter_name": "United Financial Casualty Co",
            "naic_number": "12345",
        }
    )

    assert value == "12345"
    assert warning is None


def test_resolve_review_naic_replaces_invalid_extracted_value_from_registry():
    value, warning = resolve_review_naic(
        {
            "carrier_name": "Progressive",
            "underwriter_name": "United Financial Casualty Co",
            "naic_number": "BAD",
        }
    )

    assert value == "11770"
    assert warning == "Invalid extracted NAIC was replaced from the carrier registry."


def test_resolve_review_naic_warns_when_missing_and_unresolved():
    value, warning = resolve_review_naic(
        {
            "carrier_name": "Unknown Carrier",
            "underwriter_name": None,
            "naic_number": None,
        }
    )

    assert value == ""
    assert warning == "Missing NAIC. Enter a 5-digit NAIC code before issuing a COI."
