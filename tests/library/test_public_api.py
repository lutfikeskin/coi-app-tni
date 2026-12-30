"""The public API: ``Extractor``, ``ExtractionResult`` and their JSON shape.

Milestone 4 of the extraction library ExecPlan. ``Extractor.extract`` runs the
library runner unchanged, so every replay case's payload hashes to the frozen
replay value; the typed fields are computed from that payload. The runner's error
strings map to library errors or to REVIEW results exactly as the table in
``policyextract/api.py`` says, and one ``Extractor`` serves concurrent calls.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import io
import json
import subprocess
import sys
import threading
from collections.abc import Mapping
from pathlib import Path

import jsonschema
import pypdf
import pytest

import policyextract
from core.application.usage_service import UsageService
from policyextract import api, contract, errors, hooks, result
from policyextract.hooks import NullObserver, UnlimitedUsageMeter
from policyextract.pdf.sandbox import UNSAFE_PDF_MESSAGE
from policyextract.providers.base import (
    OpaqueDocumentReference,
    StructuredGenerationResult,
)
from policyextract.testing.replay_provider import (
    REPLAY_LATENCY_MS,
    REPLAY_TOKEN_USAGE,
    ReplayProvider,
)
from policyextract.testing.synthetic_pdf import build_text_pdf
from policyextract.validation import (
    NON_EXTRACTABLE_REASON_CODE as VALIDATION_NON_EXTRACTABLE,
)
from policyextract.validation import derive_system_review_from_payload
from tests.library.test_pipeline_replay import CA_DEC_LINES, CASES, FROZEN, ONE_SHOT, _replay_hash

LIBRARY_ROOT = Path(policyextract.__file__).resolve().parent
REPO_ROOT = LIBRARY_ROOT.parent
SCHEMA_PATH = LIBRARY_ROOT / "resources" / "result.schema.json"
PAGE_LIMIT_ERROR = (
    "This PDF contains 51 pages. The maximum is 50 pages. Please upload the "
    "declarations and relevant coverage schedules, including any endorsements that "
    "change the limits."
)


def _pricing_meter() -> UnlimitedUsageMeter:
    # The production table, so the payload's cost fields equal the frozen replay.
    return UnlimitedUsageMeter(
        pricing={model: dict(table) for model, table in UsageService.PRICING.items()}
    )


def _responses(case_id: str) -> dict[str, list[str]]:
    responses: dict[str, list[str]] = {}
    for request_type, text in CASES[case_id].responses:
        responses.setdefault(request_type, []).append(text)
    return responses


def _extract(case_id: str, provider=None, **kwargs):
    case = CASES[case_id]
    provider = provider if provider is not None else ReplayProvider(_responses(case_id))
    extractor = policyextract.Extractor(provider, usage_meter=_pricing_meter())
    return provider, extractor.extract(
        build_text_pdf(list(case.pdf_lines)),
        product=case.user_policy_type,
        document_type=case.user_document_type,
        force_refresh=True,
        **kwargs,
    )


# --- the public surface ---------------------------------------------------------------

PUBLIC_NAMES = {
    "__version__",
    "LIBRARY_VERSION",
    "Extractor",
    "ExtractorConfig",
    "ExtractionResult",
    "Disposition",
    "Finding",
    "RoutingInfo",
    "Usage",
    "ContractIdentity",
    "result_json_schema",
    "ExtractionError",
    "InvalidRequestError",
    "UnsupportedMediaError",
    "PageLimitExceeded",
    "UnsafePdfError",
    "ProviderError",
    "ProviderBudgetExceeded",
    "UsageMeter",
    "RunObserver",
    "ResultCache",
    "RunInfo",
    "Pricing",
    "token_cost_usd",
    "UnlimitedUsageMeter",
    "InMemoryBudgetMeter",
    "NullObserver",
    "FileResultCache",
    "DEFAULT_CACHE_TTL_HOURS",
}


def test_the_public_names_are_exactly_the_planned_surface() -> None:
    assert set(policyextract.__all__) == PUBLIC_NAMES
    assert len(policyextract.__all__) == len(PUBLIC_NAMES)
    lazy = (
        policyextract._API
        | policyextract._RESULT
        | policyextract._CONFIG
        | policyextract._ERRORS
        | policyextract._HOOKS
    )
    assert lazy | {"__version__", "LIBRARY_VERSION"} == PUBLIC_NAMES
    for name in PUBLIC_NAMES:
        assert getattr(policyextract, name) is not None, name
    assert set(dir(policyextract)) >= PUBLIC_NAMES


def test_public_names_are_the_defining_modules_objects() -> None:
    assert policyextract.Extractor is api.Extractor
    assert policyextract.ExtractionResult is result.ExtractionResult
    assert policyextract.result_json_schema is result.result_json_schema
    for name in policyextract._ERRORS:
        assert getattr(policyextract, name) is getattr(errors, name), name
    for name in policyextract._HOOKS:
        assert getattr(policyextract, name) is getattr(hooks, name), name


def test_an_unknown_attribute_is_an_attribute_error() -> None:
    with pytest.raises(AttributeError, match="no attribute 'Nope'"):
        policyextract.Nope  # noqa: B018


def test_version_is_the_contract_library_version() -> None:
    assert policyextract.__version__ == policyextract.LIBRARY_VERSION == contract.LIBRARY_VERSION


def test_importing_the_package_loads_no_pipeline_and_no_provider_sdk() -> None:
    probe = (
        "import sys, policyextract\n"
        "loaded = sorted(m for m in sys.modules if m.startswith('policyextract.'))\n"
        "print(repr(loaded))\n"
        "print('google.genai' in sys.modules)\n"
    )
    completed = subprocess.run(
        [sys.executable, "-P", "-c", probe],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        env={"PYTHONPATH": str(REPO_ROOT), "SYSTEMROOT": _systemroot()},
        check=True,
    )
    loaded_line, genai_line = completed.stdout.strip().splitlines()[-2:]
    assert ast.literal_eval(loaded_line) == []
    assert genai_line == "False"


def _systemroot() -> str:
    import os

    return os.environ.get("SYSTEMROOT", "")


def test_invalid_request_error_is_a_library_error_and_a_value_error() -> None:
    assert issubclass(errors.InvalidRequestError, errors.ExtractionError)
    assert issubclass(errors.InvalidRequestError, ValueError)
    assert not issubclass(errors.InvalidRequestError, errors.UnsupportedMediaError)


# --- the public types -----------------------------------------------------------------


def _field_names(cls) -> list[str]:
    return [field.name for field in dataclasses.fields(cls)]


def test_the_public_types_have_the_planned_fields_in_order() -> None:
    assert _field_names(result.Finding) == [
        "code",
        "severity",
        "field_path",
        "entity_key",
        "message",
    ]
    assert _field_names(result.RoutingInfo) == [
        "product",
        "document_type",
        "goal",
        "product_source",
        "classifier_disagreement",
    ]
    assert _field_names(result.Usage) == [
        "provider_calls",
        "input_tokens",
        "output_tokens",
        "cached_input_tokens",
        "retries",
        "latency_ms",
    ]
    assert _field_names(result.ContractIdentity) == [
        "library_version",
        "contract_version",
        "routing_model",
        "extraction_model",
        "thinking_level",
        "fingerprint",
    ]
    # The planned fields, then the reserved per-product section (maintainer
    # answer 9 of Milestone 3d).
    assert _field_names(result.ExtractionResult) == [
        "payload",
        "extractable",
        "disposition",
        "findings",
        "routing",
        "usage",
        "contract",
        "policy",
        "product_data",
    ]


@pytest.mark.parametrize(
    "cls",
    [
        result.Finding,
        result.RoutingInfo,
        result.Usage,
        result.ContractIdentity,
        result.ExtractionResult,
    ],
)
def test_the_public_value_types_are_frozen(cls) -> None:
    assert cls.__dataclass_params__.frozen


def test_disposition_is_a_string_enum_of_the_three_verdicts() -> None:
    assert [member.value for member in result.Disposition] == ["PASS", "REVIEW", "BLOCK"]
    assert result.Disposition.PASS == "PASS"
    assert issubclass(result.Disposition, str)


def test_the_non_extractable_reason_code_is_the_validation_runtimes() -> None:
    assert result.NON_EXTRACTABLE_REASON_CODE == VALIDATION_NON_EXTRACTABLE


def test_contract_identity_names_the_library_and_the_models() -> None:
    identity = result.contract_identity()
    assert identity == result.ContractIdentity(
        library_version=policyextract.__version__,
        contract_version=contract.EXTRACTION_CONTRACT_VERSION,
        routing_model=contract.ROUTING_MODEL,
        extraction_model=contract.EXTRACTION_MODEL,
        thinking_level=contract.THINKING_LEVEL,
        fingerprint=contract.extraction_contract_fingerprint(),
    )


# --- the replay cases through Extractor ------------------------------------------------


@pytest.mark.parametrize("case_id", sorted(CASES))
def test_extract_returns_the_frozen_replay_payload_and_typed_fields(case_id) -> None:
    provider, extracted = _extract(case_id)

    assert provider.unexpected == []
    assert provider.unused_responses() == {}
    # The payload is the runner's data, unchanged.
    assert _replay_hash(dict(extracted.payload)) == FROZEN[case_id].result_hash
    assert extracted.extractable is True

    review = derive_system_review_from_payload(extracted.payload)
    assert extracted.disposition.value == review.disposition
    stored = extracted.payload["validation"]["findings"]
    assert [finding.to_dict() for finding in extracted.findings] == [
        {key: row[key] for key in ("code", "severity", "field_path", "entity_key", "message")}
        for row in stored
    ]
    assert {finding.code for finding in extracted.findings} >= set(review.reason_codes)

    case = CASES[case_id]
    classification = extracted.payload["classification"]
    assert extracted.routing.product == classification["policy_type"]
    assert extracted.routing.document_type == classification["document_type"]
    if case.user_policy_type:
        assert extracted.routing.product_source == "user"
    if extracted.routing.goal == "full_policy":
        from policyextract.model.from_payload import content_from_normalized_payload

        assert extracted.policy == content_from_normalized_payload(extracted.payload)
    else:
        assert extracted.policy is None

    calls = len(provider.requests)
    assert extracted.usage.provider_calls == calls
    assert extracted.usage.input_tokens == calls * REPLAY_TOKEN_USAGE.input_tokens
    assert extracted.usage.output_tokens == calls * REPLAY_TOKEN_USAGE.output_tokens
    assert extracted.usage.cached_input_tokens == 0
    assert extracted.usage.retries == 0
    assert extracted.usage.latency_ms >= 0
    assert extracted.contract == result.contract_identity()
    expected_product_data = extracted.payload.get("product_data")
    assert extracted.product_data == expected_product_data

    as_dict = extracted.to_dict()
    _assert_valid(as_dict)
    assert json.loads(json.dumps(as_dict)) == as_dict
    assert result.ExtractionResult.from_dict(json.loads(json.dumps(as_dict))) == extracted


def test_routing_reports_the_text_hint_and_the_classifier() -> None:
    _, hinted = _extract("hinted_commercial_auto_dec")
    assert hinted.routing == result.RoutingInfo(
        product="commercial_auto",
        document_type="declarations_page",
        goal="full_policy",
        product_source="text_hint",
        classifier_disagreement=False,
    )
    _, classified = _extract("classifier_commercial_auto_dec")
    assert classified.routing.product_source == "classifier"
    assert classified.usage.provider_calls == 2
    _, coi = _extract("commercial_auto_coi")
    assert coi.routing.goal == "coi_summary"
    assert coi.policy is None


def test_a_user_product_the_model_disputes_is_a_classifier_disagreement() -> None:
    _, mismatch = _extract("product_mismatch")
    assert mismatch.routing.product_source == "user"
    assert mismatch.routing.classifier_disagreement is True


class _DictCache:
    """An in-memory ``ResultCache`` that keeps what the runner stored."""

    def __init__(self) -> None:
        self.stored: dict[str, dict] = {}

    def get(self, key: str) -> dict | None:
        value = self.stored.get(key)
        return json.loads(json.dumps(value)) if value is not None else None

    def put(self, key: str, value: dict) -> None:
        self.stored[key] = json.loads(json.dumps(value))


@pytest.mark.parametrize(
    "case_id",
    [
        "hinted_commercial_auto_dec",
        "hinted_commercial_auto_coi",
        "hinted_personal_auto_dec",
        "classifier_commercial_auto_dec",
        "commercial_auto_dec",
    ],
)
def test_a_cache_hit_reports_the_routing_of_the_fresh_run(case_id) -> None:
    """A cache hit runs no routing step, and the payload cannot tell a text-hint route
    from a classifier route; the product source is stored beside the cached result."""
    case = CASES[case_id]
    pdf = build_text_pdf(list(case.pdf_lines))
    cache = _DictCache()
    selection = {"product": case.user_policy_type, "document_type": case.user_document_type}
    provider = ReplayProvider(_responses(case_id))
    fresh = policyextract.Extractor(provider, usage_meter=_pricing_meter(), cache=cache).extract(
        pdf, force_refresh=True, **selection
    )
    assert _replay_hash(dict(fresh.payload)) == FROZEN[case_id].result_hash
    [stored] = cache.stored.values()
    assert stored[api._CACHED_PRODUCT_SOURCE_KEY] == fresh.routing.product_source
    assert api._CACHED_PRODUCT_SOURCE_KEY not in fresh.payload

    empty = ReplayProvider({})
    hit = policyextract.Extractor(empty, usage_meter=_pricing_meter(), cache=cache).extract(
        pdf, **selection
    )
    assert empty.requests == []
    assert hit.usage.provider_calls == 0
    assert api._CACHED_PRODUCT_SOURCE_KEY not in hit.payload
    assert hit.routing == fresh.routing
    assert hit.disposition == fresh.disposition
    assert hit.findings == fresh.findings


def test_a_cache_entry_without_a_stored_source_still_reads() -> None:
    """An entry another writer stored (no product source) is served; the cached
    classification decides the source, as before."""
    case = CASES["hinted_commercial_auto_dec"]
    pdf = build_text_pdf(list(case.pdf_lines))
    cache = _DictCache()
    fresh = policyextract.Extractor(
        ReplayProvider(_responses("hinted_commercial_auto_dec")), cache=cache
    ).extract(pdf, force_refresh=True)
    for value in cache.stored.values():
        del value[api._CACHED_PRODUCT_SOURCE_KEY]
    hit = policyextract.Extractor(ReplayProvider({}), cache=cache).extract(pdf)
    assert hit.usage.provider_calls == 0
    assert hit.payload["classification"] == fresh.payload["classification"]
    assert hit.routing.product_source == "classifier"


def test_to_dict_has_the_planned_keys_and_copies_the_payload() -> None:
    _, extracted = _extract("commercial_auto_dec")
    as_dict = extracted.to_dict()
    assert list(as_dict) == [
        "schema_version",
        "library_version",
        "contract",
        "routing",
        "extractable",
        "disposition",
        "findings",
        "usage",
        "payload",
        "product_data",
    ]
    assert as_dict["schema_version"] == "policyextract-result/v1"
    assert as_dict["library_version"] == policyextract.__version__
    assert as_dict["product_data"] is None
    assert as_dict["payload"] == extracted.payload
    as_dict["payload"]["classification"]["policy_type"] = "changed"
    assert extracted.payload["classification"]["policy_type"] == "commercial_auto"


def test_from_dict_refuses_another_schema_version() -> None:
    _, extracted = _extract("commercial_auto_dec")
    as_dict = extracted.to_dict()
    as_dict["schema_version"] = "policyextract-result/v2"
    with pytest.raises(ValueError, match="schema_version"):
        result.ExtractionResult.from_dict(as_dict)


def test_the_extractor_holds_no_per_call_state() -> None:
    provider = ReplayProvider(_responses("commercial_auto_dec"))
    extractor = policyextract.Extractor(provider)
    before = dict(vars(extractor))
    extractor.extract(build_text_pdf(list(CA_DEC_LINES)), product="commercial_auto")
    assert vars(extractor) == before
    assert set(before) == {"_provider", "_config", "_usage_meter", "_observer", "_cache"}


def test_the_progress_callback_receives_status_lines() -> None:
    statuses: list[str] = []
    _extract("commercial_auto_dec", progress=statuses.append)
    assert " Reading the Document..." in statuses


class _RecordingObserver(NullObserver):
    def __init__(self) -> None:
        self.infos: list = []

    def run_started(self, info):
        self.infos.append(info)
        return super().run_started(info)


def test_a_host_runs_its_own_runner_subclass_through_the_seams() -> None:
    """``_new_pipeline`` and ``_run_pipeline``: the application's process_pdf runs its
    runner subclass and passes the actor this way; the call is still recorded."""
    from policyextract.pipeline.runner import ExtractionPipeline

    opened: list[bytes] = []

    class _HostRunner(ExtractionPipeline):
        def _open_pdf(self, file_bytes, pdf_document):
            opened.append(file_bytes)
            return super()._open_pdf(file_bytes, pdf_document)

    class _HostExtractor(policyextract.Extractor):
        def __init__(self, provider, **hooks):
            super().__init__(provider, **hooks)
            self.returned = None

        def _new_pipeline(self, provider):
            return _HostRunner(provider, usage_meter=self._usage_meter, observer=self._observer)

        def _run_pipeline(self, pipeline, pdf_bytes, progress, **options):
            self.returned = pipeline.run(pdf_bytes, progress, actor_ref="host-actor", **options)
            return self.returned

    observer = _RecordingObserver()
    provider = ReplayProvider(_responses("commercial_auto_dec"))
    extractor = _HostExtractor(provider, usage_meter=_pricing_meter(), observer=observer)
    pdf = build_text_pdf(list(CA_DEC_LINES))
    extracted = extractor.extract(
        pdf, product="commercial_auto", document_type="declarations_page", force_refresh=True
    )
    assert opened == [pdf]
    assert [info.actor_ref for info in observer.infos] == ["host-actor"]
    assert extractor.returned[0] is extracted.payload
    assert _replay_hash(extracted.payload) == FROZEN["commercial_auto_dec"].result_hash
    # The step recording works on the host's runner too.
    assert extracted.routing.product_source == "user"
    assert extracted.routing.goal == "full_policy"
    assert extracted.usage.provider_calls == 1


# --- thread safety --------------------------------------------------------------------


class _SharedReplayProvider:
    """One thread-safe provider for several cases, keyed by the uploaded document."""

    def __init__(self, case_ids):
        self._lock = threading.Lock()
        self._by_token: dict[str, dict[str, str]] = {}
        for case_id in case_ids:
            pdf = build_text_pdf(list(CASES[case_id].pdf_lines))
            self._by_token[hashlib.sha256(pdf).hexdigest()] = dict(CASES[case_id].responses)
        self.calls = 0

    def upload_document(self, file_bytes: bytes) -> OpaqueDocumentReference:
        return OpaqueDocumentReference(hashlib.sha256(file_bytes).hexdigest())

    def generate_structured(self, request) -> StructuredGenerationResult:
        with self._lock:
            self.calls += 1
        text = self._by_token[request.document.token][request.request_type]
        return StructuredGenerationResult(
            text=text, usage=REPLAY_TOKEN_USAGE, model=request.model, latency_ms=REPLAY_LATENCY_MS
        )

    def delete_document(self, document) -> None:
        return None

    def retries_for(self, correlation_id: str) -> int:
        return 0

    def last_call_retries(self) -> int:
        return 0


def _thread_cases() -> list[str]:
    """Cases with their own PDF and one response per request type."""
    chosen: dict[tuple[str, ...], str] = {}
    preferred = ["commercial_auto_dec", "commercial_auto_coi", "personal_auto_dec"]
    for case_id in preferred + sorted(set(CASES) - set(preferred)):
        case = CASES[case_id]
        types = [request_type for request_type, _ in case.responses]
        if len(types) == len(set(types)):
            chosen.setdefault(case.pdf_lines, case_id)
    return sorted(chosen.values())


def test_one_extractor_serves_concurrent_calls() -> None:
    case_ids = _thread_cases()
    # Both products and both goals run side by side.
    assert {"commercial_auto_dec", "commercial_auto_coi", "personal_auto_dec"} <= set(case_ids)
    provider = _SharedReplayProvider(case_ids)
    extractor = policyextract.Extractor(provider, usage_meter=_pricing_meter())
    rounds = 4
    jobs = [case_id for _ in range(rounds) for case_id in case_ids]
    results: dict[int, tuple[str, object]] = {}
    failures: list[BaseException] = []
    barrier = threading.Barrier(len(jobs))

    def run(index: int, case_id: str) -> None:
        case = CASES[case_id]
        try:
            barrier.wait()
            results[index] = (
                case_id,
                extractor.extract(
                    build_text_pdf(list(case.pdf_lines)),
                    product=case.user_policy_type,
                    document_type=case.user_document_type,
                    force_refresh=True,
                    correlation_id=f"thread-{index}",
                ),
            )
        except BaseException as exc:
            failures.append(exc)

    threads = [
        threading.Thread(target=run, args=(index, case_id)) for index, case_id in enumerate(jobs)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert failures == []
    assert len(results) == len(jobs)
    for case_id, extracted in results.values():
        assert _replay_hash(dict(extracted.payload)) == FROZEN[case_id].result_hash, case_id
        assert extracted.usage.provider_calls == len(CASES[case_id].responses), case_id
    assert provider.calls == sum(len(CASES[case_id].responses) for case_id in jobs)


# --- the failure mapping ----------------------------------------------------------------

# Every PipelineReturn.error string the library runner produces today, and what
# Extractor.extract does with it. "REVIEW:<code>" is a result with extractable=False.
ERROR_MAPPING = {
    "Invalid policy type": errors.InvalidRequestError,
    "Invalid document type": errors.InvalidRequestError,
    "The PDF has no readable pages.": errors.UnsupportedMediaError,
    "The PDF could not be parsed.": errors.UnsupportedMediaError,
    "Encrypted PDFs are not accepted.": errors.UnsupportedMediaError,
    PAGE_LIMIT_ERROR: errors.PageLimitExceeded,
    "This PDF contains 21 pages. The maximum is 20 pages. Please upload the "
    "declarations and relevant coverage schedules, including any endorsements that "
    "change the limits.": errors.PageLimitExceeded,
    UNSAFE_PDF_MESSAGE: errors.UnsafePdfError,
    "Extraction Error: KeyError": errors.ExtractionError,
    "Extraction Error: GeminiTransportError": errors.ExtractionError,
    "Extraction Error: ClientError 429": errors.ExtractionError,
    "Extraction Parse Error": "REVIEW:EXTRACTION_PARSE_ERROR",
    "Unknown Policy Type": "REVIEW:UNKNOWN_POLICY_TYPE",
    "Extraction Output Truncated": "BLOCK:OUTPUT_TRUNCATED",
    "Extraction Refused by Provider": "BLOCK:PROVIDER_REFUSED",
    "Something the runner never says": errors.ExtractionError,
}


@pytest.mark.parametrize("error", sorted(ERROR_MAPPING))
def test_every_runner_error_string_maps_as_the_table_says(error) -> None:
    outcome = api.classify_pipeline_error(error)
    expected = ERROR_MAPPING[error]
    if isinstance(expected, str):
        code = expected.split(":", 1)[1]
        assert outcome == api.PipelineOutcome(reason_code=code)
    else:
        assert outcome == api.PipelineOutcome(error_class=expected)


def _string_constants(node: ast.AST) -> set[str]:
    return {
        sub.value
        for sub in ast.walk(node)
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str)
    }


def test_the_mapping_covers_every_error_literal_in_the_runner_and_outcomes() -> None:
    literals: set[str] = set()
    runner_tree = ast.parse((LIBRARY_ROOT / "pipeline" / "runner.py").read_text("utf-8"))
    for node in ast.walk(runner_tree):
        # return None, {...}, "<error>"
        if (
            isinstance(node, ast.Return)
            and isinstance(node.value, ast.Tuple)
            and len(node.value.elts) == 3
            and isinstance(node.value.elts[2], ast.Constant)
            and isinstance(node.value.elts[2].value, str)
        ):
            literals.add(node.value.elts[2].value)
    outcomes_tree = ast.parse(
        (LIBRARY_ROOT / "pipeline" / "extraction_outcomes.py").read_text("utf-8")
    )
    prefixes: set[str] = set()
    for node in ast.walk(outcomes_tree):
        if isinstance(node, ast.keyword) and node.arg == "error":
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                literals.add(node.value.value)
            elif isinstance(node.value, ast.JoinedStr):
                prefixes |= _string_constants(node.value)
    assert literals == {
        "Invalid policy type",
        "Invalid document type",
        "Extraction Parse Error",
        "Unknown Policy Type",
    }
    assert prefixes == {"Extraction Error: "}
    for literal in literals:
        assert literal in ERROR_MAPPING
    # The media errors come from str(UnsupportedMediaError); these are every message
    # the library sandbox raises.
    sandbox = ast.parse((LIBRARY_ROOT / "pdf" / "sandbox.py").read_text("utf-8"))
    media_messages = set()
    for node in ast.walk(sandbox):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "UnsupportedMediaError"
        ):
            media_messages |= _string_constants(node)
    assert media_messages == {
        "The PDF has no readable pages.",
        "The PDF could not be parsed.",
        "Encrypted PDFs are not accepted.",
    }
    assert media_messages <= set(ERROR_MAPPING)


def _ca_extractor(provider, **kwargs):
    return policyextract.Extractor(provider, usage_meter=_pricing_meter(), **kwargs)


def test_an_unknown_product_raises_invalid_request() -> None:
    provider = ReplayProvider({})
    with pytest.raises(errors.InvalidRequestError) as caught:
        _ca_extractor(provider).extract(build_text_pdf(list(CA_DEC_LINES)), product="boats")
    assert str(caught.value) == "Invalid policy type"
    assert provider.uploaded == []


def test_an_unknown_document_type_raises_invalid_request() -> None:
    with pytest.raises(ValueError) as caught:
        _ca_extractor(ReplayProvider({})).extract(
            build_text_pdf(list(CA_DEC_LINES)), document_type="poem"
        )
    assert isinstance(caught.value, errors.InvalidRequestError)
    assert str(caught.value) == "Invalid document type"


def test_bytes_that_are_not_a_pdf_raise_unsupported_media() -> None:
    with pytest.raises(errors.UnsupportedMediaError) as caught:
        _ca_extractor(ReplayProvider({})).extract(b"not a pdf at all")
    assert type(caught.value) is errors.UnsupportedMediaError
    assert str(caught.value) == "The PDF could not be parsed."


def test_an_encrypted_pdf_raises_unsupported_media() -> None:
    writer = pypdf.PdfWriter(clone_from=pypdf.PdfReader(io.BytesIO(build_text_pdf(["x"]))))
    writer.encrypt("synthetic-password")
    out = io.BytesIO()
    writer.write(out)
    with pytest.raises(errors.UnsupportedMediaError) as caught:
        _ca_extractor(ReplayProvider({})).extract(out.getvalue())
    assert str(caught.value) == "Encrypted PDFs are not accepted."


def test_an_over_long_pdf_raises_page_limit_exceeded() -> None:
    writer = pypdf.PdfWriter(clone_from=pypdf.PdfReader(io.BytesIO(build_text_pdf(["x"]))))
    for _ in range(50):
        writer.add_blank_page(width=612, height=792)
    out = io.BytesIO()
    writer.write(out)
    with pytest.raises(errors.PageLimitExceeded) as caught:
        _ca_extractor(ReplayProvider({})).extract(out.getvalue())
    assert str(caught.value) == PAGE_LIMIT_ERROR


def test_an_unsafe_pdf_raises_unsafe_pdf_error(monkeypatch) -> None:
    from policyextract.pdf import ops

    def _refuse(*_args, **_kwargs):
        raise errors.UnsafePdfError(UNSAFE_PDF_MESSAGE)

    monkeypatch.setattr(ops, "read_pdf", _refuse)
    with pytest.raises(errors.UnsafePdfError) as caught:
        _ca_extractor(ReplayProvider({})).extract(build_text_pdf(list(CA_DEC_LINES)))
    assert str(caught.value) == UNSAFE_PDF_MESSAGE


def test_a_pdf_over_the_byte_limit_raises_unsupported_media() -> None:
    pdf = build_text_pdf(list(CA_DEC_LINES))
    config = policyextract.ExtractorConfig(max_file_bytes=len(pdf) - 1)
    provider = ReplayProvider({})
    with pytest.raises(errors.UnsupportedMediaError) as caught:
        _ca_extractor(provider, config=config).extract(pdf)
    assert str(caught.value) == f"PDFs are limited to {len(pdf) - 1} bytes."
    assert provider.uploaded == []


def test_a_response_that_does_not_parse_is_a_review_result() -> None:
    provider = ReplayProvider({ONE_SHOT: ["this is not json"]})
    extracted = _ca_extractor(provider).extract(
        build_text_pdf(list(CA_DEC_LINES)), product="commercial_auto"
    )
    assert extracted.extractable is False
    assert extracted.disposition is result.Disposition.REVIEW
    assert [finding.code for finding in extracted.findings] == ["EXTRACTION_PARSE_ERROR"]
    assert extracted.payload == {}
    assert extracted.policy is None
    assert extracted.routing.product == "commercial_auto"
    assert extracted.routing.product_source == "user"
    assert extracted.routing.goal == "full_policy"
    assert extracted.usage.provider_calls == 1
    assert extracted.usage.input_tokens == REPLAY_TOKEN_USAGE.input_tokens
    _assert_valid(extracted.to_dict())


NEUTRAL_LINES = ["Synthetic document", "Nothing here names a product"]
UNKNOWN_CLASSIFICATION = json.dumps(
    {"document_type": "declarations_page", "policy_type": "unknown", "confidence": "low"}
)
UNKNOWN_EXTRACTION = json.dumps(
    {
        "classification": {"policy_type": "unknown", "document_type": "declarations_page"},
        "policy": {},
        "coverages": [],
    }
)


def test_an_unknown_policy_type_is_a_review_result() -> None:
    provider = ReplayProvider(
        {"classification": [UNKNOWN_CLASSIFICATION], ONE_SHOT: [UNKNOWN_EXTRACTION]}
    )
    extracted = _ca_extractor(provider).extract(build_text_pdf(NEUTRAL_LINES))
    assert provider.unexpected == []
    assert extracted.extractable is False
    assert extracted.disposition is result.Disposition.REVIEW
    assert [finding.code for finding in extracted.findings] == ["UNKNOWN_POLICY_TYPE"]
    assert extracted.payload == {}
    assert extracted.routing.product is None
    assert extracted.routing.product_source == "classifier"
    assert extracted.usage.provider_calls == 2
    _assert_valid(extracted.to_dict())


def test_a_product_only_the_extraction_model_named_is_a_fallback() -> None:
    """The classifier said unknown and no text hint scoped the run, so the universal
    one-shot ran; the product is the extraction model's answer, not the classifier's."""
    ca_dec = CASES["commercial_auto_dec"]
    provider = ReplayProvider(
        {"classification": [UNKNOWN_CLASSIFICATION], ONE_SHOT: [dict(ca_dec.responses)[ONE_SHOT]]}
    )
    extracted = _ca_extractor(provider).extract(build_text_pdf(NEUTRAL_LINES))
    assert provider.unexpected == []
    assert extracted.usage.provider_calls == 2
    assert extracted.routing.product == "commercial_auto"
    assert extracted.routing.product_source == "fallback"


def test_an_unset_user_product_is_not_reported_as_the_users_choice() -> None:
    """``product="unknown"`` is a valid classifier value, so the runner accepts it; the
    result does not claim that the caller chose a product."""
    provider = ReplayProvider(_responses("commercial_auto_dec"))
    extracted = _ca_extractor(provider).extract(
        build_text_pdf(list(CA_DEC_LINES)),
        product="unknown",
        document_type="declarations_page",
        force_refresh=True,
    )
    assert extracted.extractable is False
    assert [finding.code for finding in extracted.findings] == ["UNKNOWN_POLICY_TYPE"]
    assert extracted.routing.product is None
    assert extracted.routing.product_source == "fallback"


def test_a_quote_is_a_non_extractable_review_result() -> None:
    provider = ReplayProvider({})
    extracted = _ca_extractor(provider).extract(
        build_text_pdf(list(CA_DEC_LINES)), product="commercial_auto", document_type="quote"
    )
    assert extracted.extractable is False
    assert extracted.disposition is result.Disposition.REVIEW
    assert [finding.code for finding in extracted.findings] == ["NON_EXTRACTABLE"]
    # A known divergence, kept on purpose until the maintainer decides: the public
    # result follows the ExecPlan (REVIEW), while the validation runtime, and so the
    # app's system review, blocks the same payload.
    app_review = derive_system_review_from_payload(extracted.payload)
    assert (app_review.disposition, app_review.reason_codes) == ("BLOCK", ("NON_EXTRACTABLE",))
    # The payload is the runner's non-extractable data, unchanged.
    assert extracted.payload["extractable"] is False
    assert extracted.payload["document_type"] == "quote"
    assert extracted.routing.document_type == "quote"
    assert extracted.routing.goal is None
    assert extracted.usage.provider_calls == 0
    _assert_valid(extracted.to_dict())


class _FailingUploadProvider(ReplayProvider):
    def __init__(self, exc: BaseException):
        super().__init__({})
        self._exc = exc

    def upload_document(self, file_bytes: bytes) -> OpaqueDocumentReference:
        raise self._exc


class _BudgetRefusal(errors.ProviderBudgetExceeded):
    """Stands in for GeminiTransportError, a ProviderBudgetExceeded subclass."""


def test_a_provider_failure_raises_provider_error_with_the_cause() -> None:
    cause = RuntimeError("synthetic transport failure")
    with pytest.raises(errors.ProviderError) as caught:
        _ca_extractor(_FailingUploadProvider(cause)).extract(
            build_text_pdf(list(CA_DEC_LINES)), product="commercial_auto"
        )
    assert type(caught.value) is errors.ProviderError
    assert str(caught.value) == "Extraction Error: RuntimeError"
    assert caught.value.__cause__ is cause


def test_a_budget_refusal_raises_provider_budget_exceeded() -> None:
    cause = _BudgetRefusal("budget spent")
    with pytest.raises(errors.ProviderBudgetExceeded) as caught:
        _ca_extractor(_FailingUploadProvider(cause)).extract(
            build_text_pdf(list(CA_DEC_LINES)), product="commercial_auto"
        )
    assert type(caught.value) is errors.ProviderBudgetExceeded
    assert str(caught.value) == "Extraction Error: _BudgetRefusal"
    assert caught.value.__cause__ is cause


class _StaleRetriesProvider(ReplayProvider):
    """Reports retries like ``GeminiProvider``: the first request retried once; the
    second is refused before it reaches the provider, which leaves the thread's
    ``last_call_retries`` at the first request's value."""

    def __init__(self, responses) -> None:
        super().__init__(responses)
        self._by_correlation: dict[str, int] = {}
        self._last = 0
        self._generate_calls = 0

    def generate_structured(self, request):
        self._generate_calls += 1
        if self._generate_calls == 2:
            raise _BudgetRefusal("budget spent")
        cid = request.correlation_id
        self._by_correlation[cid] = self._by_correlation.get(cid, 0) + 1
        self._last = 1
        return super().generate_structured(request)

    def retries_for(self, correlation_id: str) -> int:
        return self._by_correlation.get(correlation_id, 0)

    def last_call_retries(self) -> int:
        return self._last


def test_usage_counts_each_retry_once() -> None:
    """A request refused before it reached the provider adds no retries, even though
    the thread's last-call count still holds the previous request's."""
    provider = _StaleRetriesProvider(_responses("invalid_vin"))
    case = CASES["invalid_vin"]
    extracted = policyextract.Extractor(provider).extract(
        build_text_pdf(list(case.pdf_lines)),
        product=case.user_policy_type,
        document_type=case.user_document_type,
        force_refresh=True,
        correlation_id="synthetic-retries",
    )
    assert extracted.usage.provider_calls == 2
    assert provider.retries_for("synthetic-retries") == 1
    assert extracted.usage.retries == 1


def test_a_pipeline_failure_outside_the_provider_raises_extraction_error(monkeypatch) -> None:
    from policyextract.pipeline import runner

    def _broken(*_args, **_kwargs):
        raise KeyError("synthetic")

    monkeypatch.setattr(runner, "assemble_extraction_result", _broken)
    with pytest.raises(errors.ExtractionError) as caught:
        _extract("commercial_auto_dec")
    assert type(caught.value) is errors.ExtractionError
    assert str(caught.value) == "Extraction Error: KeyError"
    assert caught.value.__cause__ is None


def test_the_configured_reraise_types_propagate_unchanged() -> None:
    class _SoftLimit(BaseException):
        pass

    config = policyextract.ExtractorConfig(reraise=(_SoftLimit,))
    with pytest.raises(_SoftLimit):
        _ca_extractor(_FailingUploadProvider(_SoftLimit()), config=config).extract(
            build_text_pdf(list(CA_DEC_LINES)), product="commercial_auto"
        )


def test_pdf_bytes_must_be_bytes() -> None:
    with pytest.raises(TypeError):
        _ca_extractor(ReplayProvider({})).extract("not bytes")  # type: ignore[arg-type]


def test_an_extractor_needs_a_provider() -> None:
    with pytest.raises(TypeError):
        policyextract.Extractor(None)  # type: ignore[arg-type]


def test_the_default_hooks_are_the_library_defaults() -> None:
    provider = ReplayProvider(_responses("commercial_auto_dec"))
    extracted = policyextract.Extractor(provider).extract(
        build_text_pdf(list(CA_DEC_LINES)), product="commercial_auto"
    )
    # The default meter prices nothing, the default observer records no run.
    assert extracted.payload["_extraction_run_id"] is None
    assert isinstance(NullObserver(), hooks.RunObserver)


# --- the JSON Schema ------------------------------------------------------------------


def test_the_checked_in_schema_is_the_generated_schema() -> None:
    assert SCHEMA_PATH.read_text(encoding="utf-8") == result.render_result_json_schema()
    assert result.packaged_result_json_schema() == result.result_json_schema()
    assert result.result_json_schema() is not result.result_json_schema()


def test_the_schema_reserves_the_product_section() -> None:
    schema = result.result_json_schema()
    product_data = schema["properties"]["product_data"]
    assert product_data["type"] == ["object", "null"]
    assert "Reserved" in product_data["description"]
    assert schema["additionalProperties"] is False
    assert schema["required"] == list(schema["properties"])


def test_the_schema_is_a_valid_draft_2020_12_schema() -> None:
    jsonschema.Draft202012Validator.check_schema(result.result_json_schema())


def test_the_schema_refuses_a_result_with_an_extra_or_missing_key() -> None:
    _, extracted = _extract("commercial_auto_dec")
    as_dict = extracted.to_dict()
    extra = dict(as_dict, surprise=1)
    missing = {key: value for key, value in as_dict.items() if key != "usage"}
    bad_source = json.loads(json.dumps(as_dict))
    bad_source["routing"]["product_source"] = "guess"
    for broken in (extra, missing, bad_source):
        assert _problems(broken), broken.keys()


def test_an_integer_field_refuses_a_float_and_a_bool() -> None:
    _, extracted = _extract("commercial_auto_dec")
    as_dict = json.loads(json.dumps(extracted.to_dict()))
    assert _problems(as_dict) == []
    for wrong in (1.0, True):
        broken = json.loads(json.dumps(as_dict))
        broken["usage"]["provider_calls"] = wrong
        assert _problems(broken), wrong


def _assert_valid(instance: Mapping) -> None:
    assert _problems(instance) == []


def _is_int(_checker, value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


# A Python int, as to_dict() writes it: JSON Schema alone also accepts 1.0.
_StrictValidator = jsonschema.validators.extend(
    jsonschema.Draft202012Validator,
    type_checker=jsonschema.Draft202012Validator.TYPE_CHECKER.redefine("integer", _is_int),
)


def _problems(value) -> list[str]:
    validator = _StrictValidator(result.result_json_schema())
    return [
        f"{error.json_path}: {error.message}"
        for error in sorted(validator.iter_errors(value), key=lambda error: error.json_path)
    ]


# --- finish_reason truncation / refusal / unexpected & product_data hook -----------------


@pytest.mark.parametrize(
    ("finish_reason", "block_reason", "expected_code"),
    [
        ("MAX_TOKENS", None, "OUTPUT_TRUNCATED"),
        ("SAFETY", None, "PROVIDER_REFUSED"),
        ("PROHIBITED_CONTENT", None, "PROVIDER_REFUSED"),
        ("RECITATION", None, "PROVIDER_REFUSED"),
        ("MODEL_ARMOR", None, "PROVIDER_REFUSED"),
        (None, "SAFETY", "PROVIDER_REFUSED"),
    ],
)
def test_truncated_or_refused_response_blocks_with_no_data_and_is_never_cached(
    finish_reason, block_reason, expected_code
) -> None:
    ca_text = dict(CASES["commercial_auto_dec"].responses)[ONE_SHOT]
    cache = _DictCache()
    provider = ReplayProvider(
        {
            ONE_SHOT: [
                StructuredGenerationResult(
                    text=ca_text,
                    finish_reason=finish_reason,
                    block_reason=block_reason,
                    model_version="gemini-3.1-flash-lite-001",
                )
            ]
        }
    )
    extracted = policyextract.Extractor(
        provider, usage_meter=_pricing_meter(), cache=cache
    ).extract(build_text_pdf(list(CA_DEC_LINES)), product="commercial_auto")

    assert extracted.extractable is False
    assert extracted.disposition is result.Disposition.BLOCK
    assert [(f.code, f.severity) for f in extracted.findings] == [(expected_code, "ERROR")]
    assert extracted.payload == {}
    assert extracted.policy is None
    assert cache.stored == {}
    _assert_valid(extracted.to_dict())


def test_classifier_refusal_aborts_before_extraction_call() -> None:
    provider = ReplayProvider(
        {
            "classification": [
                StructuredGenerationResult(
                    text='{"document_type": "declarations_page", "policy_type": "commercial_auto"}',
                    finish_reason="SAFETY",
                )
            ]
        }
    )
    extracted = _ca_extractor(provider).extract(build_text_pdf(NEUTRAL_LINES))

    assert extracted.extractable is False
    assert extracted.disposition is result.Disposition.BLOCK
    assert [(f.code, f.severity) for f in extracted.findings] == [("PROVIDER_REFUSED", "ERROR")]
    assert [r.request_type for r in provider.requests] == ["classification"]
    assert extracted.payload == {}


def test_unexpected_finish_reason_with_parseable_json_reviews_and_persists_on_cache_hit() -> None:
    ca_text = dict(CASES["commercial_auto_dec"].responses)[ONE_SHOT]
    pdf = build_text_pdf(list(CA_DEC_LINES))
    cache = _DictCache()
    provider = ReplayProvider(
        {
            ONE_SHOT: [
                StructuredGenerationResult(
                    text=ca_text,
                    finish_reason="OTHER",
                    model_version="gemini-3.1-flash-lite-001",
                )
            ]
        }
    )

    fresh = policyextract.Extractor(provider, usage_meter=_pricing_meter(), cache=cache).extract(
        pdf, product="commercial_auto", force_refresh=True
    )
    assert fresh.extractable is True
    assert fresh.disposition is result.Disposition.REVIEW
    assert any(
        f.code == "PROVIDER_FINISH_REASON_UNEXPECTED" and f.severity == "WARNING"
        for f in fresh.findings
    )
    _assert_valid(fresh.to_dict())

    # Cache hit preserves PROVIDER_FINISH_REASON_UNEXPECTED without calling the provider.
    empty = ReplayProvider({})
    hit = policyextract.Extractor(empty, usage_meter=_pricing_meter(), cache=cache).extract(
        pdf, product="commercial_auto"
    )
    assert empty.requests == []
    assert hit.disposition is result.Disposition.REVIEW
    assert any(
        f.code == "PROVIDER_FINISH_REASON_UNEXPECTED" and f.severity == "WARNING"
        for f in hit.findings
    )
    _assert_valid(hit.to_dict())


def test_product_data_is_surfaced_when_present_in_payload_and_none_for_auto(monkeypatch) -> None:
    from policyextract.pipeline import runner

    # CA and PA stay None.
    _, ca = _extract("commercial_auto_dec")
    _, pa = _extract("personal_auto_dec")
    assert ca.product_data is None
    assert pa.product_data is None
    assert ca.to_dict()["product_data"] is None
    assert pa.to_dict()["product_data"] is None

    # A product that attaches payload["product_data"] gets it exposed and round-tripped.
    original_assemble = runner.assemble_extraction_result

    def _assemble_with_product_data(ctx, processor):
        assembled = original_assemble(ctx, processor)
        assembled["product_data"] = {"cargo_schedule": {"refrigeration": True}}
        return assembled

    monkeypatch.setattr(runner, "assemble_extraction_result", _assemble_with_product_data)
    case = CASES["commercial_auto_dec"]
    provider = ReplayProvider(_responses("commercial_auto_dec"))
    extracted = policyextract.Extractor(provider, usage_meter=_pricing_meter()).extract(
        build_text_pdf(list(case.pdf_lines)),
        product=case.user_policy_type,
        document_type=case.user_document_type,
        force_refresh=True,
    )
    assert extracted.product_data == {"cargo_schedule": {"refrigeration": True}}
    as_dict = extracted.to_dict()
    assert as_dict["product_data"] == {"cargo_schedule": {"refrigeration": True}}
    _assert_valid(as_dict)
    assert result.ExtractionResult.from_dict(json.loads(json.dumps(as_dict))) == extracted
