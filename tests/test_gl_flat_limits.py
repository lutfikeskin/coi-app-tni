from modules.extraction.gl_flat_limits import extract_general_liability_flat_limits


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
    processor = StubPdfProcessor(
        [
            (
                "MEMORANDUM OF INSURANCE COMMERCIAL AUTOMOBILE LIABILITY "
                "Schedule of Commercial General Liability MOTOR TRUCK GENERAL LIABILITY"
                "Each Occurrence Limit   -  Damage to Premises Rented To You Limit   "
                "-  Medical Expense Limit $1,000,000$100,000 per occurrence"
                "$5,000 per person General Aggregate Limit"
                "Personal and Advertising Injury Limit"
                "Product/completed Operations Aggregate Limit "
                "$2,000,000 aggregate aggregate$1,000,000"
                "$2,000,000 aggregate aggregate"
                "CARGO COVERAGE Motor Truck Cargo Coverage$100k/$1000 deductible"
            )
        ]
    )

    limits = extract_general_liability_flat_limits(processor, "commercial_auto")

    assert limits["gl_occurrence_limit"] == "$1,000,000"
    assert limits["gl_general_aggregate"] == "$2,000,000"
    assert limits["gl_products_completed_operations_aggregate"] == "$2,000,000"
    assert [row["field"] for row in limits["_audit"]] == [
        "gl_occurrence_limit",
        "gl_general_aggregate",
        "gl_products_completed_operations_aggregate",
    ]
