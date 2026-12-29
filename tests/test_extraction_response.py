from policyextract.pipeline.extraction_postprocess import apply_parsed_extraction
from policyextract.pipeline.extraction_response import (
    normalize_coi_result,
    normalize_endorsement_result,
    parse_json_response,
)
from policyextract.pipeline.extraction_types import ExtractionContext


class TestParseJsonResponse:
    def test_unwraps_single_element_list(self):
        ctx = ExtractionContext(file_bytes=b"x", file_hash="h")
        result = parse_json_response('[{"policy": {"carrier_name": "Acme"}}]', ctx)
        assert result == {"policy": {"carrier_name": "Acme"}}
        assert ctx.usage_metadata["json_unwraps"] == 1

    def test_invalid_json_returns_empty_dict(self):
        ctx = ExtractionContext(file_bytes=b"x", file_hash="h")
        result = parse_json_response("not json", ctx)
        assert result == {}
        assert ctx.errors


class TestNormalizeCoiResult:
    def test_preserves_separate_source_motorist_rows(self):
        rows = [
            {"coverage_code": code, "limits": {"combined_single_limit": 50000}}
            for code in ("UM_CSL", "UIM_CSL")
        ]
        result = normalize_coi_result({"coverages": rows}, {"policy_type": "commercial_auto"})
        assert result["coverages"] == rows

    def test_aggregates_limits_across_policies(self):
        # Multi-policy COI must isolate the flattened policy summary to row 0 without
        # mixing sibling policy limits or underwriters, while preserving all rows in coi_summary.
        raw = {
            "policies": [
                {
                    "carrier_name": "Carrier A",
                    "limits": {"liability_limit": "$1,000,000"},
                },
                {
                    "carrier_name": "Carrier B",
                    "limits": {"general_liability_limit": "$2,000,000"},
                },
            ],
            "insured": {"name": "Test Insured"},
        }
        result = normalize_coi_result(raw, {"policy_type": "commercial_auto"})
        assert result["policy"]["liability_limit"] == "$1,000,000"
        assert result["policy"]["general_liability_limit"] is None
        assert result["policy"]["carrier_name"] == "Carrier A"
        assert len(result["coi_summary"]["policies"]) == 2
        assert (
            result["coi_summary"]["policies"][1]["limits"]["general_liability_limit"]
            == "$2,000,000"
        )

    def test_med_pay_included_from_row_evidence(self):
        raw = {
            "policies": [
                {
                    "policy_type": "commercial_auto",
                    "limits": {},
                    "notes": "Medical Payments Included",
                }
            ],
            "insured": {"name": "Test"},
        }
        result = normalize_coi_result(raw, {"policy_type": "commercial_auto"})
        assert result["policy"]["med_pay_limit"] == "Included"

    def test_address_without_parseable_pattern_keeps_full_string(self):
        raw = {
            "policies": [],
            "insured": {
                "name": "Acme LLC",
                "address": "123 Main St, Springfield, IL 62701",
            },
        }
        result = normalize_coi_result(raw, {})
        assert result["policy"]["insured_address"] == "123 Main St, Springfield, IL 62701"
        assert result["policy"]["insured_city"] is None

    def test_parses_us_address_with_standard_format(self):
        raw = {
            "policies": [],
            "insured": {
                "name": "Acme LLC",
                "address": "123 Main St Springfield, IL 62701",
            },
        }
        result = normalize_coi_result(raw, {})
        assert result["policy"]["insured_address"] == "123 Main St"
        assert result["policy"]["insured_city"] == "Springfield"
        assert result["policy"]["insured_state_code"] == "IL"
        assert result["policy"]["insured_zip"] == "62701"

    def test_defaults_document_type_in_classification(self):
        raw = {"policies": [], "insured": {"name": "X"}}
        result = normalize_coi_result(raw, {"policy_type": "personal_auto"})
        assert result["classification"]["document_type"] == "certificate_of_insurance"

    def test_postprocess_preserves_coi_summary_for_assembly(self):
        ctx = ExtractionContext(file_bytes=b"x", file_hash="h")
        ctx.classification = {
            "document_type": "memorandum",
            "policy_type": "commercial_auto",
            "confidence": "high",
        }
        raw = {
            "policies": [
                {
                    "policy_number": "9300217157",
                    "policy_type": "commercial_auto",
                    "limits": {"liability_limit": "$1,000,000"},
                }
            ],
            "insured": {"name": "Rebber United Group LLC"},
        }

        error = apply_parsed_extraction(raw, ctx, "coi_summary")

        assert error is None
        assert ctx.extracted_data["coi_summary"]["policies"][0]["policy_number"] == "9300217157"
        assert ctx.usage_metadata["policy_data_source"] == "coi_summary"

    def test_postprocess_keeps_user_document_type_over_model(self):
        ctx = ExtractionContext(file_bytes=b"x", file_hash="h")
        ctx.classification = {
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
            "signals": ["user_selected"],
        }
        raw = {
            "classification": {
                "document_type": "memorandum",
                "policy_type": "personal_auto",
            },
            "policy": {"insured_name": "A"},
            "coverages": [],
            "vehicles": [],
            "drivers": [],
        }
        error = apply_parsed_extraction(
            raw,
            ctx,
            "full_policy",
            user_policy_type="commercial_auto",
            user_document_type="declarations_page",
        )
        assert error is None
        assert ctx.classification["document_type"] == "declarations_page"
        assert ctx.classification["policy_type"] == "commercial_auto"
        assert ctx.classification_warnings


class TestApplyParsedExtraction:
    def test_postprocess_keeps_routing_type_when_model_returns_unknown(self):
        ctx = ExtractionContext(file_bytes=b"x", file_hash="h")
        ctx.classification = {
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
            "signals": ["text_hint"],
        }
        raw = {
            "classification": {
                "document_type": "declarations_page",
                "policy_type": "unknown",
            },
            "policy": {"insured_name": "A"},
            "coverages": [],
            "vehicles": [],
            "drivers": [],
        }
        error = apply_parsed_extraction(raw, ctx, "full_policy")
        assert error is None
        assert ctx.classification["policy_type"] == "commercial_auto"

    def test_postprocess_rejects_unknown_without_routed_product(self):
        ctx = ExtractionContext(file_bytes=b"x", file_hash="h")
        ctx.classification = {
            "document_type": "declarations_page",
            "policy_type": "unknown",
        }
        raw = {
            "classification": {
                "document_type": "declarations_page",
                "policy_type": "unknown",
            },
            "policy": {"insured_name": "A"},
            "coverages": [],
            "vehicles": [],
            "drivers": [],
        }
        error = apply_parsed_extraction(raw, ctx, "full_policy")
        assert error == "Unknown Policy Type"

    def test_document_pin_keeps_routed_product_when_extractor_returns_unknown(self):
        ctx = ExtractionContext(file_bytes=b"x", file_hash="h")
        ctx.classification = {
            "document_type": "declarations_page",
            "policy_type": "personal_auto",
            "signals": ["text_hint"],
        }
        raw = {
            "classification": {
                "document_type": "declarations_page",
                "policy_type": "unknown",
            },
            "policy": {"insured_name": "A"},
            "coverages": [],
            "vehicles": [],
            "drivers": [],
        }
        error = apply_parsed_extraction(
            raw,
            ctx,
            "full_policy",
            user_document_type="declarations_page",
        )
        assert error is None
        assert ctx.classification["policy_type"] == "personal_auto"


class TestNormalizeEndorsementResult:
    def test_shapes_endorsement_payload(self):
        raw = {
            "parent_policy_number": "POL-1",
            "endorsement_type": "additional_insured",
            "endorsement_form_number": "CA 20 01",
            "effective_date": "2026-01-01",
            "changes_summary": "Adds holder",
        }
        result = normalize_endorsement_result(raw, {}, "filehash123")
        assert result["classification"]["document_type"] == "endorsement"
        assert result["endorsement"]["parent_policy_number"] == "POL-1"
        assert result["endorsement"]["file_hash"] == "filehash123"
