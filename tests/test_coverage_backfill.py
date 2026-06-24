"""Tests for coverage backfill and flat-limit upsert helpers."""

import importlib.util
from pathlib import Path


def _load_coverage_backfill():
    root = Path(__file__).resolve().parents[1]
    path = root / "modules" / "extraction" / "coverage_backfill.py"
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


def test_backfill_um_csl_vs_split():
    cb = _load_coverage_backfill()
    csl = cb.backfill_coverages_from_flat_limits([], {"um_uim_limit": "1000000"}, "commercial_auto")
    assert csl[0]["coverage_code"] == "UM_CSL"
    assert csl[0]["limits"]["combined_single_limit"] == 1000000

    split = cb.backfill_coverages_from_flat_limits([], {"um_uim_limit": "250/500"}, "commercial_auto")
    assert split[0]["coverage_code"] == "UM_BI"
    assert split[0]["limits"]["per_person"] == 250000


def test_upsert_updates_existing_auto_liability():
    cb = _load_coverage_backfill()
    existing = [
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limits": {"combined_single_limit": 500000},
        }
    ]
    merged = cb.upsert_coverages_from_flat_limits(
        existing,
        {"liability_limit": "1000000"},
        "commercial_auto",
    )
    assert len(merged) == 1
    assert merged[0]["limits"]["combined_single_limit"] == 1000000


def test_upsert_preserves_unrelated_coverage_rows():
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
    merged = cb.upsert_coverages_from_flat_limits(
        existing,
        {"liability_limit": "1000000"},
        "commercial_auto",
    )
    codes = {row["coverage_code"] for row in merged}
    assert codes == {"HNOA", "AUTO_LIAB_CSL"}
    hnoa = next(row for row in merged if row["coverage_code"] == "HNOA")
    assert hnoa["limits"]["per_occurrence"] == 1000000
