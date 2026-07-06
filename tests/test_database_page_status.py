from datetime import date

from core.database import Policy
from views.database_page import _build_policy_table_rows


def _completeness_stub(_policy_data, _document_type):
    return {"score": 100, "coi_ready": True}


def test_policy_table_rows_derive_expired_status_from_dates():
    today = date(2026, 7, 6)
    progressive = Policy(
        id=1,
        policy_number="874991219",
        policy_type="commercial_auto",
        carrier_name="Progressive",
        underwriter_name="Progressive Preferred Insurance Company",
        insured_name="SHARIF SAFI",
        status="Active",
        policy_status="active",
        effective_date=date(2026, 6, 4),
        expiration_date=date(2027, 6, 4),
    )
    geico = Policy(
        id=2,
        policy_number="9300157338",
        policy_type="commercial_auto",
        carrier_name="GEICO",
        underwriter_name="GEICO Marine Insurance Company",
        insured_name="SHARIF SAFI DBA SHARIF SAFI",
        status="Active",
        policy_status="active",
        effective_date=date(2025, 6, 4),
        expiration_date=date(2026, 6, 4),
    )

    rows = _build_policy_table_rows(
        [progressive, geico],
        _completeness_stub,
        today=today,
    )

    by_number = {row["Policy#"]: row for row in rows}
    assert by_number["874991219"]["Status"] == "✅ Active"
    assert by_number["874991219"]["StatusText"] == "Active"
    assert by_number["9300157338"]["Status"] == "⏰ Expired"
    assert by_number["9300157338"]["StatusText"] == "Non-active (Expired)"
