import pytest
from fixtures.memo_cgl_collapsed_text import (
    KIMPHO_MEMO_CGL_COLLAPSED_PAGE,
    MEMO_CGL_COLLAPSED_PAGE,
)

from policyextract.pipeline.gl_flat_limits import (
    apply_gl_flat_repairs,
    extract_general_liability_flat_limits,
)


class StubPdfProcessor:
    def __init__(self, pages):
        self.pages = pages

    def get_page_count(self):
        return len(self.pages)

    def extract_text(self, page_indices):
        return "\n".join(
            self.pages[index] for index in page_indices if 0 <= index < len(self.pages)
        )


def test_progressive_cgl_section_yields_flat_general_liability_limits():
    processor = StubPdfProcessor(
        [
            "\n".join(
                [
                    "Auto coverage part",
                    "Uninsured Motorist Property Damage $50,000 each accident $250 38",
                    "Commercial General Liability coverage part",
                    "Limited General Liability - Towing Services $500,000/$1,000,000 $368",
                    "Each Occurrence $500,000",
                    "General Aggregate $1,000,000",
                    "Products/Completed Operations Aggregate $1,000,000 included",
                    "Subtotal policy premium $368",
                ]
            )
        ]
    )

    limits = extract_general_liability_flat_limits(processor, "commercial_auto")

    assert limits["gl_occurrence_limit"] == "$500,000"
    assert limits["gl_general_aggregate"] == "$1,000,000"
    assert limits["gl_products_completed_operations_aggregate"] == "$1,000,000"
    assert [row["field"] for row in limits["_audit"]][:2] == [
        "gl_occurrence_limit",
        "gl_general_aggregate",
    ]


def test_memo_schedule_cgl_collapsed_text_yields_aggregate_limits():
    processor = StubPdfProcessor([MEMO_CGL_COLLAPSED_PAGE])

    limits = extract_general_liability_flat_limits(processor, "commercial_auto")

    assert limits["gl_occurrence_limit"] == "$1,000,000"
    assert limits["gl_general_aggregate"] == "$2,000,000"
    assert limits["gl_products_completed_operations_aggregate"] == "$2,000,000"
    assert limits["gl_personal_adv_limit"] == "$1,000,000"
    assert limits["gl_fire_damage_limit"] == "$100,000"
    assert limits["gl_med_exp_limit"] == "$5,000"
    assert [row["field"] for row in limits["_audit"]] == [
        "gl_occurrence_limit",
        "gl_general_aggregate",
        "gl_products_completed_operations_aggregate",
        "gl_personal_adv_limit",
        "gl_fire_damage_limit",
        "gl_med_exp_limit",
    ]


def test_kimpho_geico_collapsed_headers_yield_gl_aggregates():
    processor = StubPdfProcessor([KIMPHO_MEMO_CGL_COLLAPSED_PAGE])

    limits = extract_general_liability_flat_limits(processor, "commercial_auto")

    assert limits["gl_occurrence_limit"] == "$1,000,000"
    assert limits["gl_general_aggregate"] == "$1,000,000"
    assert limits["gl_products_completed_operations_aggregate"] == "$1,000,000"
    assert limits["gl_personal_adv_limit"] == "$1,000,000"
    assert limits["gl_fire_damage_limit"] == "$100,000"
    assert limits["gl_med_exp_limit"] == "$5,000"
    assert "gl_occurrence_limit" in {row["field"] for row in limits["_audit"]}


def test_gl_flat_limits_does_not_steal_neighbor_amount_when_preceding_limit_is_excluded():
    processor = StubPdfProcessor(
        [
            "\n".join(
                [
                    "Commercial General Liability Declarations",
                    "Each Occurrence Limit $1,000,000",
                    "Personal & Advertising Injury Limit Excluded",
                    "Damage to Premises Rented to You Limit $100,000",
                    "Medical Expense Limit Excluded",
                    "General Aggregate Limit $2,000,000",
                ]
            )
        ]
    )

    limits = extract_general_liability_flat_limits(processor, "general_liability")

    assert limits["gl_occurrence_limit"] == "$1,000,000"
    assert limits["gl_general_aggregate"] == "$2,000,000"
    assert limits["gl_fire_damage_limit"] == "$100,000"
    assert "gl_personal_adv_limit" not in limits
    assert "gl_med_exp_limit" not in limits


def test_gl_flat_limits_does_not_turn_excluded_med_exp_into_limit_from_trailing_premium():
    from policyextract.pipeline.coverage_backfill import synthesize_missing_coverages

    processor = StubPdfProcessor(
        [
            "\n".join(
                [
                    "Commercial General Liability Declarations",
                    "Each Occurrence Limit $1,000,000",
                    "General Aggregate Limit $2,000,000",
                    "Medical Expense Limit Excluded",
                    "Total Advance Premium $1,500",
                ]
            )
        ]
    )

    limits = extract_general_liability_flat_limits(processor, "general_liability")

    assert limits["gl_occurrence_limit"] == "$1,000,000"
    assert limits["gl_general_aggregate"] == "$2,000,000"
    assert "gl_med_exp_limit" not in limits

    backfilled = synthesize_missing_coverages([], limits, "general_liability")
    assert "MED_PAY" not in {row["coverage_code"] for row in backfilled}


def test_gl_flat_limits_multi_header_excluded_and_trailing_premium_never_assigns_premium():
    processor = StubPdfProcessor(
        [
            "\n".join(
                [
                    "Commercial General Liability Declarations",
                    "Each Occurrence Limit $1,000,000",
                    "Personal & Advertising Injury Limit Not Covered",
                    "Medical Expense Limit N/A",
                    "Total Advance Premium $1,500",
                    "Deductible $2,500",
                ]
            )
        ]
    )

    limits = extract_general_liability_flat_limits(processor, "general_liability")

    assert limits["gl_occurrence_limit"] == "$1,000,000"
    assert "gl_personal_adv_limit" not in limits
    assert "gl_med_exp_limit" not in limits

    blank_multi_header = StubPdfProcessor(
        [
            "\n".join(
                [
                    "Commercial General Liability Declarations",
                    "Each Occurrence Limit $1,000,000",
                    "Personal & Advertising Injury Limit",
                    "Medical Expense Limit",
                    "Total Advance Premium $1,500",
                ]
            )
        ]
    )
    blank_limits = extract_general_liability_flat_limits(blank_multi_header, "general_liability")
    assert blank_limits["gl_occurrence_limit"] == "$1,000,000"
    assert "gl_personal_adv_limit" not in blank_limits
    assert "gl_med_exp_limit" not in blank_limits


def test_gl_flat_limits_parses_limits_without_dollar_signs():
    processor = StubPdfProcessor(
        [
            "\n".join(
                [
                    "Commercial General Liability Declarations",
                    "Each Occurrence Limit 1,000,000 General Aggregate Limit 2,000,000",
                    "Products/Completed Operations Aggregate 2,000,000",
                    "Personal & Advertising Injury Limit 1,000,000",
                    "Damage to Premises Rented to You Limit 100,000",
                    "Medical Expense Limit 5,000",
                ]
            )
        ]
    )

    limits = extract_general_liability_flat_limits(processor, "general_liability")

    assert limits["gl_occurrence_limit"] == "$1,000,000"
    assert limits["gl_general_aggregate"] == "$2,000,000"
    assert limits["gl_products_completed_operations_aggregate"] == "$2,000,000"
    assert limits["gl_personal_adv_limit"] == "$1,000,000"
    assert limits["gl_fire_damage_limit"] == "$100,000"
    assert limits["gl_med_exp_limit"] == "$5,000"


def test_gl_flat_limits_preserve_labeled_monetary_suffixes():
    processor = StubPdfProcessor(
        [
            "Commercial General Liability Declarations\n"
            "Each Occurrence Limit $1.5M General Aggregate Limit 2M\n"
            "Products/Completed Operations Aggregate 1B\n"
            "Personal & Advertising Injury Limit $1M\n"
            "Damage to Premises Rented to You Limit $100K\n"
            "Medical Expense Limit $5K"
        ]
    )

    limits = extract_general_liability_flat_limits(processor, "general_liability")

    assert limits["gl_personal_adv_limit"] == "$1,000,000"
    assert limits["gl_fire_damage_limit"] == "$100,000"
    assert limits["gl_med_exp_limit"] == "$5,000"
    assert limits["gl_occurrence_limit"] == "$1,500,000"
    assert limits["gl_general_aggregate"] == "$2,000,000"
    assert limits["gl_products_completed_operations_aggregate"] == "$1,000,000,000"


@pytest.mark.parametrize("label", ["Each Occurrence Limit", "Each Occurrence / General Aggregate"])
def test_gl_flat_limits_preserve_both_labeled_slash_amounts(label):
    processor = StubPdfProcessor([f"Commercial General Liability Declarations\n{label} $1M/$2M"])

    limits = extract_general_liability_flat_limits(processor, "general_liability")

    assert limits["gl_occurrence_limit"] == "$1,000,000"
    assert limits["gl_general_aggregate"] == "$2,000,000"


def test_gl_flat_limits_ignores_policy_period_dates_and_extracts_real_limits():
    with_limits = StubPdfProcessor(
        [
            "\n".join(
                [
                    "Commercial General Liability Declarations",
                    "Policy Period: 01/01/2026 to 01/01/2027",
                    "Each Occurrence Limit $1,000,000",
                    "General Aggregate Limit $2,000,000",
                ]
            )
        ]
    )
    limits = extract_general_liability_flat_limits(with_limits, "general_liability")
    assert limits["gl_occurrence_limit"] == "$1,000,000"
    assert limits["gl_general_aggregate"] == "$2,000,000"

    dates_only = StubPdfProcessor(
        [
            "\n".join(
                [
                    "Commercial General Liability Declarations",
                    "Each Occurrence Limit",
                    "Policy Period: 01/01/2026 to 01/01/2027",
                    "Effective Date: 01/01/26 Expiration Date: 01/01/27",
                    "General Aggregate Limit Form CG 00 01 04/13 M Class Code 91580",
                ]
            )
        ]
    )
    empty = extract_general_liability_flat_limits(dates_only, "general_liability")
    assert "gl_occurrence_limit" not in empty
    assert "gl_general_aggregate" not in empty


def test_gl_flat_limits_parses_genuine_slash_limits_even_when_dates_precede_them():
    shorthand_m = StubPdfProcessor(
        [
            "\n".join(
                [
                    "Commercial General Liability Declarations",
                    "Policy Period: 01/01/2026 to 01/01/2027",
                    "Commercial General Liability 1M/2M",
                ]
            )
        ]
    )
    m_limits = extract_general_liability_flat_limits(shorthand_m, "general_liability")
    assert m_limits["gl_occurrence_limit"] == "$1,000,000"
    assert m_limits["gl_general_aggregate"] == "$2,000,000"

    dollar_slash = StubPdfProcessor(
        [
            "\n".join(
                [
                    "Commercial General Liability Declarations",
                    "Policy Period: 2026/01/01 to 2027/01/01",
                    "General Liability $1,000,000/$2,000,000",
                ]
            )
        ]
    )
    d_limits = extract_general_liability_flat_limits(dollar_slash, "general_liability")
    assert d_limits["gl_occurrence_limit"] == "$1,000,000"
    assert d_limits["gl_general_aggregate"] == "$2,000,000"


def test_apply_gl_flat_repairs_ambiguous_multi_policy_skips_all_writes():
    processor = StubPdfProcessor([MEMO_CGL_COLLAPSED_PAGE])
    final = {
        "policy": {"policy_number": "UNKNOWN-999"},
        "coi_summary": {
            "policies": [
                {"policy_number": "111", "limits": {}},
                {"policy_number": "222", "limits": {}},
            ]
        },
        "extraction_audit": {},
    }

    apply_gl_flat_repairs(
        final,
        processor,
        "commercial_auto",
        policy_data_source="coi_summary",
    )

    assert "gl_occurrence_limit" not in final["policy"]
    for row in final["coi_summary"]["policies"]:
        assert not row["limits"]
    audit = final["extraction_audit"]["general_liability_text_limits"]
    assert any(row.get("reason") == "ambiguous_policy_rows" for row in audit)
