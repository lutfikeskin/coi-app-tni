"""HTML date inputs require YYYY-MM-DD; extraction often returns MM/DD/YYYY."""

from core.application.extraction_review import _editable_policy_fields, _html_date_field


def test_html_date_field_normalizes_us_slash_dates():
    assert _html_date_field("01/06/2026") == ("2026-01-06", "date")
    assert _html_date_field("2026-01-06") == ("2026-01-06", "date")
    assert _html_date_field("") == ("", "date")
    assert _html_date_field("Policy period 2026") == ("Policy period 2026", "text")


def test_editable_policy_fields_expose_iso_dates_for_date_inputs():
    data = {
        "policy": {
            "insured_name": "Kimpho Inc",
            "effective_date": "01/06/2026",
            "expiration_date": "01/06/2027",
        }
    }
    fields = {
        field.name: field
        for field in _editable_policy_fields(data, can_edit=True)
    }
    assert fields["effective_date"].value == "2026-01-06"
    assert fields["effective_date"].input_type == "date"
    assert fields["effective_date"].extracted_value == "2026-01-06"
    assert fields["effective_date"].edited is False
    assert fields["expiration_date"].value == "2027-01-06"
    assert fields["expiration_date"].input_type == "date"
