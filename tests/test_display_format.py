"""Tests for unified display formatters."""

from policyextract.ontology.display import (
    format_coverage_limit,
    format_currency,
    format_deductible,
    format_liability_summary,
    format_limit_for_pdf,
    format_limit_shorthand,
    format_med_pay_display,
)


def test_format_currency():
    assert format_currency(1000000) == "$1,000,000"
    assert format_currency(None) == ""
    assert format_currency(500) == "$500"


def test_format_deductible():
    assert format_deductible(1000) == "$1,000"


def test_format_coverage_limit_csl():
    cov = {"combined_single_limit": 1000000}
    assert format_coverage_limit(cov) == "$1,000,000 CSL"


def test_format_coverage_limit_split():
    cov = {"per_person": 250000, "per_accident": 500000}
    assert format_coverage_limit(cov) == "$250K/$500K"


def test_format_coverage_limit_included():
    cov = {"limit_descriptor": "Included"}
    assert format_coverage_limit(cov) == "Included"


def test_format_liability_summary_csl():
    assert format_liability_summary({"type": "csl", "value": 1000000}) == "$1,000,000 CSL"


def test_format_limit_shorthand():
    assert format_limit_shorthand(100000) == "$100K"
    assert format_limit_shorthand(300000) == "$300K"
    assert format_limit_shorthand(1000000) == "$1M"
    assert format_limit_shorthand(500) == "$500"


def test_format_liability_summary_split():
    assert (
        format_liability_summary(
            {"type": "split", "bi_person": 250000, "bi_accident": 500000, "pd_accident": 100000}
        )
        == "$250K/$500K/$100K"
    )
    assert (
        format_liability_summary({"type": "split", "bi_person": 100000, "bi_accident": 300000})
        == "$100K/$300K"
    )


def test_format_limit_for_pdf():
    assert format_limit_for_pdf("1000000") == "$1,000,000"
    assert format_limit_for_pdf("$1,000,000 CSL") == "$1,000,000"
    assert format_limit_for_pdf("100K") == "$100K"
    assert format_limit_for_pdf("$100K") == "$100K"
    assert format_limit_for_pdf("$1.5M") == "$1.5M"
    assert format_limit_for_pdf("1,000,000 CSL") == "$1,000,000"


def test_format_um_uim_summary():
    from policyextract.ontology.display import format_um_uim_summary

    assert format_um_uim_summary("1000000 CSL") == "$1,000,000 CSL"
    assert format_um_uim_summary("$250,000/$500,000") == "$250,000/$500,000"


def test_format_med_pay_included():
    assert format_med_pay_display(None, "Included") == "Included"
    assert format_med_pay_display(5000, None) == "$5,000"
