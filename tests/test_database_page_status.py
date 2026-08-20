from datetime import date
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from core.database import AdditionalInterest, Policy
from views.database_page import (
    _build_policy_table_rows,
    _dataframe_selected_indices,
    _selected_table_row,
)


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


def test_policy_table_rows_show_only_matching_additional_interests():
    policy = Policy(
        id=3,
        policy_number="AI-GRID-1",
        insured_name="Grid Insured",
        carrier_name="Carrier",
    )
    policy.additional_interests = [
        AdditionalInterest(name="Delta Express INC", interest_type="Certificate Holder"),
        AdditionalInterest(name="Other Bank", interest_type="Lienholder"),
    ]

    row = _build_policy_table_rows(
        [policy],
        _completeness_stub,
        search_term="DELTA",
    )[0]

    assert row["Additional Interest"] == "Delta Express INC"
    assert row["Interest Type"] == "Certificate Holder"

    policy_match = _build_policy_table_rows(
        [policy],
        _completeness_stub,
        search_term="AI-GRID",
    )[0]
    assert policy_match["Additional Interest"] == ""
    assert policy_match["Interest Type"] == ""


def test_selected_table_row_uses_original_dataframe_index():
    df = pd.DataFrame(
        [
            {"ID": 11, "Policy#": "A"},
            {"ID": 22, "Policy#": "B"},
            {"ID": 33, "Policy#": "C"},
        ]
    )

    selected = _selected_table_row(df, [1])
    assert selected is not None
    assert int(selected["ID"]) == 22
    assert selected["Policy#"] == "B"
    assert _selected_table_row(df, []) is None
    assert _selected_table_row(df, [-1]) is None
    assert _selected_table_row(df, [99]) is None


def test_dataframe_selected_indices_reads_streamlit_selection_state():
    assert _dataframe_selected_indices(None) == []
    assert _dataframe_selected_indices({"selection": {"rows": [2, 5]}}) == [2, 5]
    assert _dataframe_selected_indices({"selection": {}}) == []


def test_database_page_does_not_use_aggrid():
    source = (Path(__file__).resolve().parents[1] / "views" / "database_page.py").read_text(
        encoding="utf-8"
    )
    assert "st_aggrid" not in source
    assert "AgGrid" not in source


def test_policy_records_native_dataframe_renders_in_streamlit():
    at = AppTest.from_string(
        """
from datetime import date

import pandas as pd
import streamlit as st

from core.database import Policy
from views.database_page import _build_policy_table_rows

def completeness(_policy_data, _document_type):
    return {"score": 100, "coi_ready": True}

policy = Policy(
    id=7,
    policy_number="POL-7",
    insured_name="Ada Trucking",
    carrier_name="Progressive",
    effective_date=date(2026, 1, 1),
    expiration_date=date(2027, 1, 1),
    status="Active",
    policy_status="active",
    premium=None,
)
policy.vehicles = []
policy.drivers = []
policy.additional_interests = []
rows = _build_policy_table_rows([policy], completeness, today=date(2026, 8, 20))
df = pd.DataFrame(rows)
st.subheader("Policy Records")
st.dataframe(
    df[["Status", "Policy#", "Insured", "Premium"]],
    hide_index=True,
    width="stretch",
    height=600,
    key="db_policy_records",
    on_select="rerun",
    selection_mode="single-row",
)
""",
        default_timeout=10,
    )
    at.run()
    assert not at.exception
    assert len(at.dataframe) == 1
    rendered = at.dataframe[0].value
    assert list(rendered["Policy#"]) == ["POL-7"]
    assert list(rendered["Insured"]) == ["Ada Trucking"]
