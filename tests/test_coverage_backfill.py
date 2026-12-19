"""Tests for coverage backfill and flat-limit merge helpers."""

import importlib.util
from pathlib import Path


def _load_coverage_backfill():
    root = Path(__file__).resolve().parents[1]
    path = root / "policyextract" / "pipeline" / "coverage_backfill.py"
    spec = importlib.util.spec_from_file_location("coverage_backfill", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_parse_split_liability_auto():
    cb = _load_coverage_backfill()
    rows = cb._parse_split_liability("250/500/100")
    assert len(rows) == 2
    assert rows[0]["coverage_code"] == "AUTO_LIAB_BI"
    assert rows[0]["limits"] == {"per_person": 250000, "per_accident": 500000}
    assert rows[1]["coverage_code"] == "AUTO_LIAB_PD"
    assert rows[1]["limits"] == {"per_occurrence": 100000}


def test_parse_split_liability_um():
    cb = _load_coverage_backfill()
    rows = cb._parse_split_liability(
        "250/500",
        bi_code="UM_BI",
        pd_code="UM_PD",
        source="policy.um_uim_limit",
    )
    assert rows[0]["coverage_code"] == "UM_BI"
    assert rows[0]["family"] == "uninsured_motorist"


def test_synthesize_um_csl_vs_split():
    cb = _load_coverage_backfill()
    csl = cb.synthesize_missing_coverages([], {"um_uim_limit": "1000000"}, "commercial_auto")
    assert csl[0]["coverage_code"] == "UM_CSL"
    assert csl[0]["limits"]["combined_single_limit"] == 1000000

    split = cb.synthesize_missing_coverages([], {"um_uim_limit": "250/500"}, "commercial_auto")
    assert split[0]["coverage_code"] == "UM_BI"
    assert split[0]["limits"]["per_person"] == 250000


def test_apply_flat_limit_edits_updates_existing_auto_liability():
    cb = _load_coverage_backfill()
    existing = [
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limits": {"combined_single_limit": 500000},
        }
    ]
    merged = cb.apply_flat_limit_edits(
        existing,
        {"liability_limit": "1000000"},
        "commercial_auto",
    )
    assert len(merged) == 1
    assert merged[0]["limits"]["combined_single_limit"] == 1000000


def test_apply_flat_limit_edits_preserves_unrelated_coverage_rows():
    cb = _load_coverage_backfill()
    existing = [
        {
            "coverage_code": "HNOA",
            "family": "hired_non_owned_auto",
            "limits": {"per_occurrence": 1000000},
        },
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limits": {"combined_single_limit": 500000},
        },
    ]
    merged = cb.apply_flat_limit_edits(
        existing,
        {"liability_limit": "1000000"},
        "commercial_auto",
    )
    codes = {row["coverage_code"] for row in merged}
    assert codes == {"HNOA", "AUTO_LIAB_CSL"}
    hnoa = next(row for row in merged if row["coverage_code"] == "HNOA")
    assert hnoa["limits"]["per_occurrence"] == 1000000


def test_synthesize_general_liability_rows_for_commercial_auto_package_section():
    cb = _load_coverage_backfill()
    rows = cb.synthesize_missing_coverages(
        [],
        {
            "general_liability_limit": "$500,000",
            "gl_general_aggregate": "$1,000,000",
            "gl_products_completed_operations_aggregate": "$1,000,000",
        },
        "commercial_auto",
    )

    by_code = {row["coverage_code"]: row for row in rows}
    assert by_code["GL_OCCURRENCE"]["limits"] == {"per_occurrence": 500000}
    assert by_code["GL_OCCURRENCE"]["limit_structure"] == "per_occurrence"
    assert by_code["GL_AGGREGATE"]["limits"] == {"aggregate": 1000000}
    assert by_code["GL_AGGREGATE"]["limit_structure"] == "aggregate"
    assert by_code["GL_PRODUCTS_COMP_OPS"]["limits"] == {"aggregate": 1000000}


def test_synthesize_general_liability_slash_limit_splits_occurrence_and_aggregate():
    cb = _load_coverage_backfill()
    rows = cb.synthesize_missing_coverages(
        [],
        {"general_liability_limit": "$500,000/$1,000,000"},
        "commercial_auto",
    )

    by_code = {row["coverage_code"]: row for row in rows}
    assert by_code["GL_OCCURRENCE"]["limits"] == {"per_occurrence": 500000}
    assert by_code["GL_AGGREGATE"]["limits"] == {"aggregate": 1000000}
