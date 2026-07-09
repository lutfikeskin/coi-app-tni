from core.application.extraction_corrections import is_human_correction


def test_display_only_liability_and_date_formats_are_not_corrections():
    assert is_human_correction("liability_limit", "$1,000,000", "$1,000,000 CSL") is False
    assert is_human_correction("effective_date", "01/02/2026", "2026-01-02") is False


def test_coverage_rows_compare_canonically_without_order_noise():
    original = [
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limit_structure": "csl",
            "limits": {"combined_single_limit": "$1,000,000"},
        },
        {
            "coverage_code": "COMP",
            "family": "physical_damage",
            "limit_structure": "deductible_only",
            "limits": {},
            "deductible": "$1,000",
        },
    ]
    reviewed = list(reversed([
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limit_structure": "csl",
            "limits": {"combined_single_limit": 1000000},
        },
        {
            "coverage_code": "COMP",
            "family": "physical_damage",
            "limit_structure": "deductible_only",
            "limits": {},
            "deductible": 1000,
        },
    ]))
    assert is_human_correction("coverages", original, reviewed) is False


def test_changed_coverage_limit_is_a_correction():
    assert is_human_correction(
        "coverages",
        [{"coverage_code": "COMP", "limits": {}, "deductible": 1000}],
        [{"coverage_code": "COMP", "limits": {}, "deductible": 1500}],
    ) is True
