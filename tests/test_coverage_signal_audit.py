from modules.extraction.coverage_signal_audit import (
    audit_coverage_signal_gaps,
    collect_coverage_text_signals,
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


def _codes(signals):
    return {
        code
        for signal in signals
        for code in signal.get("expected_codes", [])
    }


def test_collects_auto_coverage_text_signals_independently():
    processor = StubPdfProcessor(
        [
            (
                "Compulsory Property Damage Liability $5,000\n"
                "Uninsured Motorists CSL $100,000\n"
                "Underinsured Motorists CSL $100,000\n"
                "Rental Reimbursement $40/day"
            )
        ]
    )

    signals = collect_coverage_text_signals(processor, "commercial_auto")

    assert {"AUTO_LIAB_PD", "UM_CSL", "UIM_CSL", "RENTAL"}.issubset(
        _codes(signals)
    )


def test_audit_warns_for_missing_coverage_signal():
    processor = StubPdfProcessor(["Statutory PD limit $5,000"])
    signals = collect_coverage_text_signals(processor, "commercial_auto")

    warnings = audit_coverage_signal_gaps(signals, [])

    assert warnings == [
        {
            "severity": "warning",
            "reason": "missing_coverage",
            "signal_id": signals[0]["signal_id"],
            "label": "AUTO_LIAB_PD",
            "expected_codes": ["AUTO_LIAB_PD"],
            "matched_text": signals[0]["matched_text"],
            "page_index": 0,
            "confidence": "medium",
        }
    ]


def test_audit_warns_when_rental_limit_is_empty():
    processor = StubPdfProcessor(["Rental Reimbursement $40/day"])
    signals = collect_coverage_text_signals(processor, "commercial_auto")

    warnings = audit_coverage_signal_gaps(
        signals,
        [{"coverage_code": "RENTAL", "limits": {}}],
    )

    assert len(warnings) == 1
    assert warnings[0]["reason"] == "missing_limit"
    assert warnings[0]["expected_codes"] == ["RENTAL"]


def test_audit_suppresses_warning_when_matching_coverage_exists():
    processor = StubPdfProcessor(["Underinsured Motorists CSL $100,000"])
    signals = collect_coverage_text_signals(processor, "commercial_auto")

    warnings = audit_coverage_signal_gaps(
        signals,
        [
            {
                "coverage_code": "UIM_CSL",
                "limits": {"combined_single_limit": 100000},
            }
        ],
    )

    assert warnings == []


def test_auto_liability_csl_satisfies_bi_signal_after_csl_dominance():
    processor = StubPdfProcessor(["Bodily Injury Liability $20,000 each person"])
    signals = collect_coverage_text_signals(processor, "commercial_auto")

    warnings = audit_coverage_signal_gaps(
        signals,
        [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "limits": {"combined_single_limit": 1000000},
            }
        ],
    )

    assert warnings == []


def test_empty_pdf_text_produces_no_signals_or_warnings():
    processor = StubPdfProcessor(["", "   "])

    signals = collect_coverage_text_signals(processor, "commercial_auto")

    assert signals == []
    assert audit_coverage_signal_gaps(signals, []) == []
