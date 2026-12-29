from unittest.mock import MagicMock

import pytest

from policyextract.providers.base import OpaqueDocumentReference, StructuredGenerationResult
from policyextract.routing import (
    effective_extraction_goal,
    infer_document_type_hint,
    infer_policy_type_hint,
    resolve_routing,
    routing_needs_llm_classifier,
)


class StubPdfProcessor:
    def __init__(self, text: str):
        self._text = text
        self._early_page_text = text

    def early_page_text(self) -> str:
        return self._early_page_text

    def early_page_text_lower(self) -> str:
        return self._early_page_text.lower()


@pytest.fixture
def stub_pdf_processor():
    def _factory(text: str) -> StubPdfProcessor:
        return StubPdfProcessor(text)

    return _factory


def test_classify_policy_uses_neutral_request_and_opaque_context_references():
    from policyextract.routing import classify_policy

    transport = MagicMock()
    transport.generate_structured.return_value = StructuredGenerationResult(
        text='{"policy_type": "commercial_auto"}'
    )
    document = OpaqueDocumentReference("document-1")

    result = classify_policy(
        transport,
        uploaded_file=document,
        correlation_id="routing-1",
    )

    request = transport.generate_structured.call_args.args[0]
    assert result["policy_type"] == "commercial_auto"
    assert request.request_type == "classification"
    assert request.correlation_id == "routing-1"
    assert request.document is document


@pytest.mark.parametrize(
    ("finish_reason", "block_reason", "expected_signal"),
    [
        ("MAX_TOKENS", None, "classifier_output_truncated"),
        ("SAFETY", None, "classifier_provider_refused"),
        (None, "PROHIBITED_CONTENT", "classifier_provider_refused"),
    ],
)
def test_classify_policy_ignores_partial_json_on_truncation_or_refusal(
    finish_reason, block_reason, expected_signal
):
    from policyextract.routing import classify_policy

    transport = MagicMock()
    transport.generate_structured.return_value = StructuredGenerationResult(
        text='{"document_type": "declarations_page", "policy_type": "commercial_auto", "confidence": "high"}',
        finish_reason=finish_reason,
        block_reason=block_reason,
    )

    result = classify_policy(transport, uploaded_file=OpaqueDocumentReference("document-1"))

    assert result["policy_type"] == "unknown"
    assert result["document_type"] == "unknown"
    assert result["confidence"] == "low"
    assert expected_signal in result["signals"]


def test_classify_policy_downgrades_confidence_on_unexpected_finish_reason():
    from policyextract.routing import classify_policy

    transport = MagicMock()
    transport.generate_structured.return_value = StructuredGenerationResult(
        text='{"document_type": "declarations_page", "policy_type": "commercial_auto", "confidence": "high", "signals": []}',
        finish_reason="OTHER",
    )

    result = classify_policy(transport, uploaded_file=OpaqueDocumentReference("document-1"))

    assert result["policy_type"] == "commercial_auto"
    assert result["confidence"] == "low"
    assert "classifier_finish_reason_unexpected" in result["signals"]


class TestInferDocumentTypeHint:
    def test_certificate_of_insurance(self, stub_pdf_processor):
        text = (
            "ACORD 25 certificate of liability insurance "
            "certificate holder this certificate is issued as a matter of information"
        )
        assert infer_document_type_hint(stub_pdf_processor(text)) == ("certificate_of_insurance")

    def test_renewal_declarations(self, stub_pdf_processor):
        text = "renewal policy declarations page effective date"
        assert infer_document_type_hint(stub_pdf_processor(text)) == ("renewal_declarations")

    def test_declarations_page_only(self, stub_pdf_processor):
        text = "automobile policy declarations named insured"
        assert infer_document_type_hint(stub_pdf_processor(text)) == ("declarations_page")

    def test_quote_is_not_confused_with_an_extractable_document(self, stub_pdf_processor):
        assert infer_document_type_hint(stub_pdf_processor("this is a quote quotation")) == "quote"

    def test_quote_takes_precedence_over_other_document_signals(self, stub_pdf_processor):
        text = "certificate holder certificate of liability insurance this is a quote quotation"
        assert infer_document_type_hint(stub_pdf_processor(text)) == "quote"

    def test_quote_takes_precedence_over_generic_application(self, stub_pdf_processor):
        text = "APPLICATION commercial auto this is a quote quotation"
        assert infer_document_type_hint(stub_pdf_processor(text)) == "quote"

    def test_empty_text_returns_none(self, stub_pdf_processor):
        assert infer_document_type_hint(stub_pdf_processor("")) is None


class TestInferPolicyTypeHint:
    def test_motor_truck_cargo(self, stub_pdf_processor):
        text = "motor truck cargo policy declarations"
        assert infer_policy_type_hint(stub_pdf_processor(text)) == "motor_truck_cargo"

    def test_bare_cargo_does_not_hijack_routing_as_commercial_auto(self, stub_pdf_processor):
        assert infer_policy_type_hint(stub_pdf_processor("cargo coverage schedule")) is None
        assert (
            infer_policy_type_hint(stub_pdf_processor("inland marine cargo coverage schedule"))
            is None
        )
        assert (
            infer_policy_type_hint(stub_pdf_processor("commercial property cargo warehouse policy"))
            is None
        )

    def test_cargo_van_on_personal_auto_stays_personal_auto(self, stub_pdf_processor):
        text = (
            "personal auto policy declarations auto liability 100/300 2023 ford transit cargo van"
        )
        assert infer_policy_type_hint(stub_pdf_processor(text)) == "personal_auto"

    def test_bop_and_gl_mentioning_cargo_are_not_hijacked_as_commercial_auto(
        self, stub_pdf_processor
    ):
        assert (
            infer_policy_type_hint(stub_pdf_processor("businessowners policy cargo coverage"))
            == "bop"
        )
        assert (
            infer_policy_type_hint(
                stub_pdf_processor("commercial general liability coverage form cargo loading dock")
            )
            == "general_liability"
        )

    @pytest.mark.parametrize(
        "text",
        [
            "business auto declarations schedule",
            "non-trucking liability declarations page",
            "bobtail liability policy declarations",
            "unladen liability coverage form",
            "truckers coverage form declarations",
            "motor carrier policy declarations",
        ],
    )
    def test_genuine_commercial_auto_and_ntl_signals_route_to_commercial_auto(
        self, stub_pdf_processor, text
    ):
        assert infer_policy_type_hint(stub_pdf_processor(text)) == "commercial_auto"

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (
                "commercial umbrella liability policy declarations schedule of underlying "
                "insurance business auto liability 1,000,000 each accident",
                "umbrella",
            ),
            (
                "umbrella policy declarations schedule of underlying insurance "
                "business automobile policy employers liability",
                "umbrella",
            ),
            (
                "commercial general liability coverage part declarations "
                "other coverages written: business auto",
                "general_liability",
            ),
            (
                "businessowners policy declarations hired and non-owned auto "
                "see business auto policy for owned autos",
                "bop",
            ),
            (
                "commercial package policy declarations coverage parts: "
                "commercial property, business auto",
                "commercial_package",
            ),
            (
                "excess liability policy declarations schedule of underlying "
                "insurance business auto 1,000,000 combined single limit",
                None,
            ),
        ],
    )
    def test_business_auto_mention_does_not_override_other_line_declarations(
        self, stub_pdf_processor, text, expected
    ):
        assert infer_policy_type_hint(stub_pdf_processor(text)) == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (
                "personal auto policy declarations vehicle use: business auto",
                "personal_auto",
            ),
            (
                "private passenger auto declarations this policy does not cover "
                "business automobile use",
                "personal_auto",
            ),
            (
                "bop declarations hired and non-owned auto see business auto policy",
                "bop",
            ),
            (
                "motor truck cargo declarations insured also carries business auto policy",
                "motor_truck_cargo",
            ),
            (
                "personal auto policy declarations business auto declarations "
                "not applicable to this policy",
                "personal_auto",
            ),
        ],
    )
    def test_business_auto_ranks_behind_every_other_line_hint(
        self, stub_pdf_processor, text, expected
    ):
        assert infer_policy_type_hint(stub_pdf_processor(text)) == expected

    @pytest.mark.parametrize(
        "text",
        [
            "excess liability policy declarations underlying insurance: "
            "business auto 1,000,000 csl",
            "follow form excess declarations underlying policies business auto policy",
            "workers compensation and employers liability declarations business auto",
            "excess liability declarations underlying insurance business auto "
            "coverage form 1,000,000 each accident",
        ],
    )
    def test_bare_business_auto_mention_leaves_the_route_to_the_classifier(
        self, stub_pdf_processor, text
    ):
        assert infer_policy_type_hint(stub_pdf_processor(text)) is None

    @pytest.mark.parametrize(
        "text",
        [
            "business auto declarations item two schedule of coverages and covered autos "
            "covered autos liability 1,000,000 each accident",
            "business automobile policy declarations schedule of covered autos you own",
            "business auto coverage form ca 00 01 schedule of coverages",
            "named insured business auto policy item two covered autos symbol 1",
        ],
    )
    def test_genuine_business_auto_declarations_route_to_commercial_auto(
        self, stub_pdf_processor, text
    ):
        assert infer_policy_type_hint(stub_pdf_processor(text)) == "commercial_auto"

    def test_personal_auto(self, stub_pdf_processor):
        text = "personal auto policy your car automobile insurance"
        assert infer_policy_type_hint(stub_pdf_processor(text)) == "personal_auto"

    def test_general_liability(self, stub_pdf_processor):
        text = "commercial general liability coverage form"
        assert infer_policy_type_hint(stub_pdf_processor(text)) == "general_liability"

    def test_cargo_before_auto_still_commercial_auto(self, stub_pdf_processor):
        text = "cargo and auto liability schedule"
        assert infer_policy_type_hint(stub_pdf_processor(text)) == "commercial_auto"

    def test_commercial_auto_with_cargo_endorsement_stays_commercial_auto(self, stub_pdf_processor):
        text = "commercial auto declarations motor truck cargo endorsement"
        assert infer_policy_type_hint(stub_pdf_processor(text)) == "commercial_auto"

    def test_auto_coverage_part_with_motor_truck_cargo_stays_commercial_auto(
        self, stub_pdf_processor
    ):
        text = (
            "Application for Insurance Auto coverage part Liability To Others "
            "Motor Truck Cargo coverage part"
        )
        assert infer_policy_type_hint(stub_pdf_processor(text)) == "commercial_auto"


class TestRoutingNeedsLlmClassifier:
    def test_skips_when_user_pinned(self):
        # Pinned product skips classifier when document type is hinted or pinned,
        # but invokes classifier when no document type signal exists (e.g., scanned PDF).
        assert routing_needs_llm_classifier("commercial_auto", None, None)
        assert not routing_needs_llm_classifier("commercial_auto", "declarations_page", None)
        assert not routing_needs_llm_classifier("commercial_auto", None, None, "declarations_page")

    def test_skips_when_both_hints_present(self):
        assert not routing_needs_llm_classifier(None, "declarations_page", "commercial_auto")

    def test_needs_classifier_when_hints_incomplete(self):
        assert routing_needs_llm_classifier(None, "declarations_page", None)

    def test_skips_when_document_type_pinned_and_policy_hint_present(self):
        assert not routing_needs_llm_classifier(
            None, None, "commercial_auto", "certificate_of_insurance"
        )


class TestResolveRoutingBusinessAutoMention:
    def test_umbrella_declarations_listing_business_auto_keep_umbrella_route(
        self, stub_pdf_processor
    ):
        def classify_fn():
            raise AssertionError("text hints should decide this route")

        decision = resolve_routing(
            processor=stub_pdf_processor(
                "Umbrella Policy Declarations Schedule of Underlying Insurance "
                "Business Auto Liability 1,000,000 combined single limit"
            ),
            user_policy_type=None,
            classify_fn=classify_fn,
        )
        assert decision.classification["policy_type"] == "umbrella"
        assert decision.scoped_policy_type == "umbrella"

    def test_excess_declarations_listing_business_auto_ask_the_classifier(self, stub_pdf_processor):
        calls = []

        def classify_fn():
            calls.append(True)
            return {
                "document_type": "declarations_page",
                "policy_type": "unknown",
                "confidence": "low",
            }

        decision = resolve_routing(
            processor=stub_pdf_processor(
                "Excess Liability Policy Declarations Underlying Insurance: "
                "Business Auto 1,000,000 CSL"
            ),
            user_policy_type=None,
            classify_fn=classify_fn,
        )
        assert calls
        assert decision.skip_reason == "llm"
        assert decision.scoped_policy_type is None

    def test_user_selected_product_type_still_overrides(self, stub_pdf_processor):
        def classify_fn():
            raise AssertionError("a user-selected product type skips the classifier")

        decision = resolve_routing(
            processor=stub_pdf_processor(
                "Umbrella Policy Declarations Schedule of Underlying Insurance Business Auto"
            ),
            user_policy_type="commercial_auto",
            classify_fn=classify_fn,
        )
        assert decision.scoped_policy_type == "commercial_auto"
        assert decision.skip_reason == "user_pinned"


class TestResolveRoutingLlmPath:
    def test_scoped_policy_from_high_confidence_classify(self, stub_pdf_processor):
        decision = resolve_routing(
            processor=stub_pdf_processor("random doc"),
            user_policy_type=None,
            classify_fn=lambda: {
                "document_type": "declarations_page",
                "policy_type": "commercial_auto",
                "confidence": "high",
            },
        )
        assert decision.scoped_policy_type == "commercial_auto"
        assert decision.skip_reason == "llm"

    def test_fallback_to_commercial_auto_hint_when_unknown(self, stub_pdf_processor):
        decision = resolve_routing(
            processor=stub_pdf_processor("commercial auto cargo schedule"),
            user_policy_type=None,
            classify_fn=lambda: {
                "document_type": "declarations_page",
                "policy_type": "unknown",
                "confidence": "low",
            },
        )
        assert decision.scoped_policy_type == "commercial_auto"
        assert decision.classification["policy_type"] == "commercial_auto"
        assert "defaulted_unknown_policy_type" in decision.classification.get("signals", [])

    def test_unknown_without_hint_stays_unscoped(self, stub_pdf_processor):
        decision = resolve_routing(
            processor=stub_pdf_processor("random declarations extra words here"),
            user_policy_type=None,
            classify_fn=lambda: {
                "document_type": "declarations_page",
                "policy_type": "unknown",
                "confidence": "low",
                "signals": ["llm"],
            },
        )
        assert decision.scoped_policy_type is None
        assert decision.classification["policy_type"] == "unknown"
        assert "defaulted_unknown_policy_type" not in decision.classification.get("signals", [])

    def test_low_confidence_real_product_stays_unscoped(self, stub_pdf_processor):
        decision = resolve_routing(
            processor=stub_pdf_processor("random declarations extra words here"),
            user_policy_type=None,
            classify_fn=lambda: {
                "document_type": "declarations_page",
                "policy_type": "personal_auto",
                "confidence": "low",
                "signals": ["llm"],
            },
        )
        assert decision.scoped_policy_type is None
        assert decision.classification["policy_type"] == "personal_auto"

    def test_fallback_to_gl_hint_on_low_confidence(self, stub_pdf_processor):
        text = "commercial general liability coverage form extra words"
        decision = resolve_routing(
            processor=stub_pdf_processor(text),
            user_policy_type=None,
            classify_fn=lambda: {
                "document_type": "declarations_page",
                "policy_type": "unknown",
                "confidence": "low",
            },
        )
        assert decision.scoped_policy_type == "general_liability"
        assert decision.classification["policy_type"] == "general_liability"

    @pytest.mark.parametrize(
        ("text", "expected_policy_type"),
        [
            ("motor truck cargo coverage schedule extra words", "motor_truck_cargo"),
            ("excess umbrella liability schedule extra words", "umbrella"),
            ("commercial package policy schedule extra words", "commercial_package"),
            ("businessowners policy schedule extra words", "bop"),
        ],
    )
    def test_low_confidence_fallback_honors_all_supported_policy_type_hints(
        self, stub_pdf_processor, text, expected_policy_type
    ):
        decision = resolve_routing(
            processor=stub_pdf_processor(text),
            user_policy_type=None,
            classify_fn=lambda: {
                "document_type": "declarations_page",
                "policy_type": "unknown",
                "confidence": "low",
            },
        )
        assert decision.scoped_policy_type == expected_policy_type
        assert decision.classification["policy_type"] == expected_policy_type
        assert "defaulted_unknown_policy_type" in decision.classification.get("signals", [])

    def test_low_confidence_non_unknown_llm_falls_back_to_supported_hint(self, stub_pdf_processor):
        decision = resolve_routing(
            processor=stub_pdf_processor("excess umbrella liability schedule extra words"),
            user_policy_type=None,
            classify_fn=lambda: {
                "document_type": "declarations_page",
                "policy_type": "general_liability",
                "confidence": "low",
            },
        )
        assert decision.scoped_policy_type == "umbrella"
        assert decision.classification["policy_type"] == "general_liability"


class TestEffectiveExtractionGoal:
    def test_returns_taxonomy_goal(self):
        from policyextract.routing import RoutingDecision

        decision = RoutingDecision(
            classification={"document_type": "certificate_of_insurance"},
            scoped_policy_type="commercial_auto",
            extraction_goal="coi_summary",
            extractable=True,
            skip_reason="text_hints",
        )
        assert effective_extraction_goal(decision) == "coi_summary"

    def test_application_routes_to_full_policy_extraction(self):
        decision = resolve_routing(
            processor=StubPdfProcessor(
                "APPLICATION\nCommercial auto policy number outline of coverage"
            ),
            user_policy_type=None,
            classify_fn=lambda: {
                "document_type": "application",
                "policy_type": "commercial_auto",
                "confidence": "high",
            },
        )

        assert decision.extractable
        assert decision.classification["document_type"] == "application"
        assert decision.extraction_goal == "full_policy"
        assert effective_extraction_goal(decision) == "full_policy"

    def test_pinned_policy_type_cannot_extract_application_quote_conflict(self):
        decision = resolve_routing(
            processor=StubPdfProcessor("APPLICATION commercial auto this is a quote quotation"),
            user_policy_type="commercial_auto",
            classify_fn=lambda: pytest.fail("quote routing must not call classifier"),
        )

        assert decision.classification["document_type"] == "quote"
        assert decision.extractable is False
        assert decision.extraction_goal is None
        assert decision.skip_reason == "user_pinned"


class TestCommercialAutoModuleRouting:
    def test_user_selected_product_stays_strongest_and_records_disagreement_signals(
        self, stub_pdf_processor
    ):
        decision = resolve_routing(
            processor=stub_pdf_processor(
                "personal auto policy declarations your car automobile insurance"
            ),
            user_policy_type="commercial_auto",
            classify_fn=lambda: pytest.fail("user pin with declarations hint must skip classifier"),
        )
        assert decision.scoped_policy_type == "commercial_auto"
        assert decision.classification["policy_type"] == "commercial_auto"
        assert decision.classification["signals"][0] == "user_selected"
        assert decision.skip_reason == "user_pinned"

    def test_module_text_hints_cover_extractable_commercial_auto_goals(self, stub_pdf_processor):
        from policyextract.products.product_profiles import get_product_profile

        cases = [
            ("commercial auto declarations page named insured", "declarations_page", "full_policy"),
            (
                "certificate holder acord 25 certificate of liability insurance commercial auto",
                "certificate_of_insurance",
                "coi_summary",
            ),
            (
                "ENDORSEMENT This endorsement modifies insurance provided under the policy. Form CA 99 10 03 06 commercial auto",
                "endorsement",
                "endorsement_summary",
            ),
        ]
        for text, document_type, goal in cases:
            decision = resolve_routing(
                processor=stub_pdf_processor(text),
                user_policy_type=None,
                classify_fn=lambda: pytest.fail("hints must skip classifier"),
            )
            assert decision.scoped_policy_type == "commercial_auto"
            assert decision.classification["document_type"] == document_type
            assert decision.extraction_goal == goal
            assert decision.extractable is True
            assert get_product_profile(decision.scoped_policy_type, document_type) is not None


class TestUserDocumentTypePin:
    def test_user_document_type_wins_over_hint_and_records_disagreement(self, stub_pdf_processor):
        decision = resolve_routing(
            processor=stub_pdf_processor(
                "ACORD 25 certificate of liability insurance "
                "certificate holder this certificate is issued as a matter of information "
                "commercial auto"
            ),
            user_policy_type="commercial_auto",
            user_document_type="declarations_page",
            classify_fn=lambda: pytest.fail("user pin must skip classifier"),
        )
        assert decision.classification["document_type"] == "declarations_page"
        assert decision.classification["policy_type"] == "commercial_auto"
        assert (
            "document_type_disagreement:certificate_of_insurance"
            in decision.classification["signals"]
        )
        assert decision.extraction_goal == "full_policy"
        assert decision.extractable is True
        assert decision.skip_reason == "user_pinned"

    def test_document_type_pin_without_policy_pin_uses_policy_hint(self, stub_pdf_processor):
        decision = resolve_routing(
            processor=stub_pdf_processor("commercial auto cargo schedule"),
            user_policy_type=None,
            user_document_type="memorandum",
            classify_fn=lambda: pytest.fail("policy hint plus document pin must skip classifier"),
        )
        assert decision.classification["document_type"] == "memorandum"
        assert decision.scoped_policy_type == "commercial_auto"
        assert decision.extraction_goal == "coi_summary"
        assert decision.skip_reason == "user_pinned"

    def test_unpinned_quote_hint_still_blocks_extraction(self, stub_pdf_processor):
        decision = resolve_routing(
            processor=stub_pdf_processor("APPLICATION commercial auto this is a quote quotation"),
            user_policy_type="commercial_auto",
            classify_fn=lambda: pytest.fail("quote routing must not call classifier"),
        )
        assert decision.classification["document_type"] == "quote"
        assert decision.extractable is False
