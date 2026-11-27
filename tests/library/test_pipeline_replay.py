"""End-to-end replay oracle for the extraction pipeline.

Each case runs the real ``ExtractionPipeline`` (sandboxed PDF read, routing,
prompt and schema selection, parsing, assembly, normalization, repairs,
validation, optional targeted verification, cache save and cleanup) on a
synthetic PDF, against ``ReplayProvider`` returning recorded synthetic
responses. Three things are frozen per case:

- the SHA-256 of the result payload, with volatile keys removed;
- one SHA-256 per recorded provider request, in call order, over everything
  the pipeline sends except the correlation id;
- the returned usage dict, with volatile keys removed, as a literal.

Each stage test also asserts one small fact about the stage it targets, so a
failure points at that stage and not only at a changed hash.
``test_every_case_matches_its_frozen_values`` runs every case in ``CASES``,
so a case added without its own stage test is still checked. It is the last
test in the file, so under ``-x`` a targeted stage assertion fails first.

All values are synthetic. No network, provider SDK or real document is used.

Diagnostics
-----------
Every ``_assert_frozen`` call can write what it compared, as indented JSON:

- ``<case_id>.result.json``: the payload with volatile keys removed, which is
  what ``result_hash`` hashes;
- ``<case_id>.requests.json``: for each request, its index, request type,
  digest, per-field digests and every hashed field in full (model, prompt as
  a list of its lines, response schema, thinking level, MIME type, metadata,
  document token). These are source constants and synthetic values;
- ``<case_id>.usage.json``: the usage dict with volatile keys removed.

Set the environment variable ``REPLAY_DIAGNOSTICS_DIR`` to a directory (it is
created if missing; keep it outside the repository) and every run, pass or
fail, writes these files there at a stable path named after the case id.
Without the variable nothing is written on a pass, and a failure writes them
under the test's pytest ``tmp_path`` and says how to rerun with the variable.
CI leaves the variable unset.

Updating a frozen value on purpose
----------------------------------
1. Confirm the pipeline change that moved the value is intended. Never update
   a frozen value inside a pure code move: there, any change is a regression.
2. Run the failing test without ``-q`` and with ``-vv``. ``_assert_frozen``
   compares the observed ``Frozen(result_hash, requests, usage)`` with the
   frozen record in one assert, so a single run shows every value that moved.
   The message names each changed request (index and request type) with a
   digest per request field, and names the ``REQ_*``, ``RESULT_*`` or
   ``USAGE_*`` constant that holds each frozen value that no longer matches,
   with the other cases that share it.
3. To see which request field or payload key moved, run the failing test on
   the previous commit with ``REPLAY_DIAGNOSTICS_DIR=<a>`` and on the current
   tree with ``REPLAY_DIAGNOSTICS_DIR=<b>``, then diff the two directories.
   Run from the root of each checkout: ``CarrierKnowledgeBase`` reads the
   relative path ``data/carrier_hints.json``. The previous commit must already
   contain this diagnostics support. If it does not (for example while this
   file itself is uncommitted), take the ``<a>`` dump on the current tree
   before making the production change, or after ``git stash``. PowerShell,
   from the main checkout's root (other worktrees have no ``.venv``), with
   the failing case id in ``$case``::

       $case = "descriptor_only_csl"
       $py = (Resolve-Path .\\.venv\\Scripts\\python.exe).Path
       $test = "tests/library/test_pipeline_replay.py"
       git worktree add ..\\replay-prev HEAD
       Push-Location ..\\replay-prev
       $env:REPLAY_DIAGNOSTICS_DIR = "$env:TEMP\\replay-a"
       & $py -m pytest $test -vv -k $case
       Pop-Location
       $env:REPLAY_DIAGNOSTICS_DIR = "$env:TEMP\\replay-b"
       & $py -m pytest $test -vv -k $case
       Remove-Item Env:REPLAY_DIAGNOSTICS_DIR
       git diff --no-index "$env:TEMP\\replay-a" "$env:TEMP\\replay-b"
       git worktree remove ..\\replay-prev

   bash, with the project venv active::

       case=descriptor_only_csl
       test=tests/library/test_pipeline_replay.py
       git worktree add ../replay-prev HEAD
       (cd ../replay-prev &&
           REPLAY_DIAGNOSTICS_DIR=/tmp/replay-a python -m pytest "$test" -vv -k "$case")
       REPLAY_DIAGNOSTICS_DIR=/tmp/replay-b python -m pytest "$test" -vv -k "$case"
       git diff --no-index /tmp/replay-a /tmp/replay-b
       git worktree remove ../replay-prev

   ``HEAD`` is the previous commit while the change is uncommitted; name the
   commit instead once it is committed. Use fresh (or emptied) directories and
   the same test selection in both runs, so only changed files show up in the
   diff.
4. Copy the observed values from the pytest diff into ``FROZEN``, or into the
   shared constant the message names. Changing a shared constant changes
   every case that uses it, so rerun the whole file.
5. Review the targeted stage assertions too (the ``_check_*`` helpers, for
   example the 500,000 limit in ``_check_descriptor_only_csl``). The same
   intended change can break them, and they are updated by hand, not copied
   from a diff.
6. A prompt or schema change also moves the request-contract hashes in
   ``tests/test_product_profiles.py`` (``EXPECTED_PARITY_HASHES`` and
   ``EXPECTED_PERSONAL_AUTO_PARITY_HASHES``), and may affect
   ``tests/test_prompt_routing.py``, ``tests/test_extraction_prompt_vocabulary.py``
   and ``tests/test_extraction_invoke.py``. Run them and update them the same
   way.
7. State the reason for the change in the pull request.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import io
import json
import os
import socket
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import MappingProxyType

import pypdf
import pytest

from core.application.usage_service import UsageService
from core.database import ExtractionRun
from core.platform.pdf_sandbox import read_pdf
from modules.extraction.extraction_contract import EXTRACTION_MODEL
from modules.extraction.knowledge_base import CarrierKnowledgeBase
from modules.extraction.pdf_ops import PdfProcessor
from modules.extraction.pipeline import ExtractionPipeline
from modules.extraction.products.commercial_auto.verification import (
    TARGETED_VERIFICATION_REQUEST_TYPE,
    TARGETED_VERIFICATION_RESPONSE_SCHEMA,
)
from modules.extraction.prompts import CLASSIFY_POLICY_PROMPT
from modules.extraction.provider import OpaqueDocumentReference, StructuredGenerationRequest
from modules.extraction.schemas import CLASSIFICATION_SCHEMA
from modules.extraction.validation import derive_system_review_from_payload
from tests.library.support.replay_provider import (
    REPLAY_DOCUMENT_TOKEN,
    REPLAY_LATENCY_MS,
    REPLAY_TOKEN_USAGE,
    ReplayProvider,
)
from tests.library.support.synthetic_pdf import build_text_pdf

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "replay"
# Opt-in: when set, every ``_assert_frozen`` call writes its diagnostics there.
REPLAY_DIAGNOSTICS_ENV = "REPLAY_DIAGNOSTICS_DIR"
# Prefixes of the module constants that hold frozen values shared by cases.
_SHARED_CONSTANT_PREFIXES = ("REQ_", "RESULT_", "USAGE_")
SYNTHETIC_VIN = "1HGCM82633A004352"
# Seventeen characters, but O is never valid in a VIN.
SYNTHETIC_VIN_WITH_O = SYNTHETIC_VIN[:-1] + "O"

# Keys removed at any depth before hashing. Extend only with a key proven to
# vary between two runs of identical input, give the reason beside the key,
# and give the proof in the pull request.
_VOLATILE_KEYS = frozenset(
    {
        # A new random id per run; ``_replay`` checks it on every request instead.
        "correlation_id",
        # Wall-clock time of the whole run.
        "duration_ms",
        # Wall-clock time of one provider call, measured by the pipeline.
        "latency_ms",
        # Not a per-run value: a digest of prompt and source text, so it moves
        # with a pure code move while the result stays the same. Absent from
        # today's payloads.
        "cache_version",
        # Wall-clock timestamps. Absent from today's payloads.
        "created_at",
        "started_at",
        "finished_at",
        "timestamp",
        # The ExtractionRun row id, new per run; ``_replay`` checks it against
        # the row instead.
        "_extraction_run_id",
    }
)

# Every StructuredGenerationRequest field is hashed except correlation_id,
# which ``_replay`` checks against the run's correlation id instead.
_HASHED_REQUEST_FIELDS = (
    "request_type",
    "model",
    "prompt",
    "response_schema",
    "thinking_level",
    "response_mime_type",
    "metadata",
    "document",
)
_UNHASHED_REQUEST_FIELDS = frozenset({"correlation_id"})


# --- hashing helpers -------------------------------------------------------


def _strip_volatile(value):
    """Return a copy of ``value`` without any ``_VOLATILE_KEYS`` key, at any depth."""
    if isinstance(value, dict):
        return {
            key: _strip_volatile(item) for key, item in value.items() if key not in _VOLATILE_KEYS
        }
    if isinstance(value, list):
        return [_strip_volatile(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_strip_volatile(item) for item in value)
    return value


def _type_name(value) -> str:
    return f"{type(value).__module__}.{type(value).__qualname__}"


def _typed(value):
    """Mark containers JSON would encode silently (tuple) with their type name."""
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise TypeError("replay payload has a non-string key")
        return {key: _typed(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_typed(item) for item in value]
    if isinstance(value, tuple):
        return {"__type__": _type_name(value), "items": [_typed(item) for item in value]}
    return value


def _canonical_json(value, *, sort_keys: bool) -> str:
    return json.dumps(
        _typed(value),
        sort_keys=sort_keys,
        ensure_ascii=True,
        separators=(",", ":"),
        default=_typed_default,
    )


def _typed_default(value):
    """Encode a non-JSON value with its type name, so a type change changes the hash."""
    if isinstance(value, Mapping):
        return {"__type__": _type_name(value), "items": _typed(dict(value))}
    if isinstance(value, (set, frozenset)):
        items = sorted(_canonical_json(item, sort_keys=True) for item in value)
        return {"__type__": _type_name(value), "items": items}
    return {"__type__": _type_name(value), "value": str(value)}


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _replay_hash(data: dict) -> str:
    return _sha256(_canonical_json(_strip_volatile(data), sort_keys=True))


def _plain(value):
    """Thaw a request's frozen values (MappingProxyType, tuple) into dict and list."""
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, (set, frozenset)):
        items = sorted(_canonical_json(_plain(item), sort_keys=True) for item in value)
        return {"__type__": _type_name(value), "items": items}
    return value


def _request_record(request: StructuredGenerationRequest) -> dict:
    names = {field.name for field in dataclasses.fields(request)}
    assert names == set(_HASHED_REQUEST_FIELDS) | _UNHASHED_REQUEST_FIELDS, (
        "StructuredGenerationRequest fields changed; decide whether the oracle hashes them"
    )
    document = request.document
    return {
        "request_type": request.request_type,
        "model": request.model,
        "prompt": request.prompt,
        "response_schema": _plain(request.response_schema),
        "thinking_level": request.thinking_level,
        "response_mime_type": request.response_mime_type,
        "metadata": _plain(request.metadata),
        "document": document.token if document is not None else None,
    }


def _request_digest(request: StructuredGenerationRequest) -> str:
    # Key order is kept, not sorted: the provider sees the schema in this order.
    return _sha256(_canonical_json(_request_record(request), sort_keys=False))


def _request_digests(provider: ReplayProvider) -> tuple[tuple[str, str], ...]:
    return tuple((request.request_type, _request_digest(request)) for request in provider.requests)


def _request_field_digests(request: StructuredGenerationRequest) -> dict[str, str]:
    """One short digest per hashed field, so a failure can name a field without its text."""
    record = _request_record(request)
    return {
        name: _sha256(_canonical_json(record[name], sort_keys=False))[:16]
        for name in _HASHED_REQUEST_FIELDS
        if name != "request_type"
    }


# --- cases -----------------------------------------------------------------


def _fixture_text(name: str) -> str:
    return (FIXTURE_DIR / name).read_text(encoding="utf-8")


def _edited(name: str, edit: Callable[[dict], None]) -> str:
    payload = json.loads(_fixture_text(name))
    edit(payload)
    return json.dumps(payload)


def _coverage(payload: dict, code: str) -> dict:
    (row,) = [row for row in payload["coverages"] if row["coverage_code"] == code]
    return row


@dataclass(frozen=True)
class ReplayCase:
    pdf_lines: tuple[str, ...]
    # (request_type, response text) in the order the pipeline asks for them.
    responses: tuple[tuple[str, str], ...]
    user_policy_type: str | None = None
    user_document_type: str | None = None


@dataclass(frozen=True)
class Frozen:
    result_hash: str
    requests: tuple[tuple[str, str], ...]
    usage: dict


CA_DEC_LINES = (
    "COMMERCIAL AUTO POLICY DECLARATIONS",
    "Example Mutual Insurance Company",
    "Policy Number CA-0000001",
    "Named Insured Example Trucking LLC",
    "100 Example Street, Springfield, IL 62701",
    "Policy Period 2026-01-01 to 2027-01-01",
    "Combined Single Limit 1,000,000",
    "Uninsured Motorist Bodily Injury 100,000 / 300,000",
    "Comprehensive Deductible 1,000",
    f"VIN {SYNTHETIC_VIN}",
)
CA_COI_LINES = (
    "CERTIFICATE OF LIABILITY INSURANCE",
    "Commercial Auto",
    "Example Mutual Insurance Company",
    "Policy Number CA-0000001",
    "Insured Example Trucking LLC",
    "Certificate Holder Example Holder Inc",
)
PA_DEC_LINES = (
    "PERSONAL AUTO POLICY DECLARATIONS",
    "Example Mutual Insurance Company",
    "Policy Number PA-0000001",
    "Named Insured Pat Example",
    "Bodily Injury 100,000 / 300,000",
    "Collision Deductible 500",
)
# No product or document-type marker, so routing must ask the classifier.
NEUTRAL_CA_LINES = (
    "Example Mutual Insurance Company",
    "Policy Number CA-0000001",
    "Named Insured Example Trucking LLC",
    "Combined Single Limit 1,000,000",
    "Uninsured Motorist Bodily Injury 100,000 / 300,000",
    "Comprehensive Deductible 1,000",
    f"VIN {SYNTHETIC_VIN}",
)
UM_CSL_TEXT_LINE = "Uninsured Motorist Combined Single Limit 500,000"
CA_DEC_UM_CSL_LINES = tuple(
    UM_CSL_TEXT_LINE if line.startswith("Uninsured Motorist") else line for line in CA_DEC_LINES
)
CA_DEC_FLAT_LINES = (
    "COMMERCIAL AUTO POLICY DECLARATIONS",
    "Example Mutual Insurance Company",
    "Policy Number CA-0000001",
    "Named Insured Example Trucking LLC",
    "Policy Period 2026-01-01 to 2027-01-01",
    "Liability 100/300/100",
    f"VIN {SYNTHETIC_VIN}",
)
CA_DEC_EVIDENCE_LINES = CA_DEC_LINES + ("NAIC 12345", "Total Premium $2,500.00")
# A carrier key from the static hints file, named on the first page so the
# hint path matches it. Every other value stays synthetic.
REPO_ROOT = Path(__file__).resolve().parents[2]
REPO_CARRIER_HINTS_PATH = REPO_ROOT / "data" / "carrier_hints.json"
HINTED_CARRIER_KEY = "PROGRESSIVE"
HINTED_CARRIER_NAME = "Progressive"
# ``build_carrier_context`` keeps at most this many bullets for the prompt.
CARRIER_HINT_CAP = 2
CARRIER_HINT_HEADER = "CARRIER HINTS (document-specific):"
CA_DEC_CARRIER_LINES = tuple(
    HINTED_CARRIER_NAME if line == "Example Mutual Insurance Company" else line
    for line in CA_DEC_LINES
)

CA_DEC = "commercial_auto_dec.json"
CA_COI = "commercial_auto_coi.json"
PA_DEC = "personal_auto_dec.json"
CLASSIFICATION = "classification_commercial_auto_dec.json"
INVALID_VIN_VERIFICATION_FIXTURE = "commercial_auto_vin_unresolved_verification.json"
ONE_SHOT = "universal_one_shot"
COI = "coi_summary"
VERIFY = TARGETED_VERIFICATION_REQUEST_TYPE


def _pinned_ca_dec(response: str, lines: tuple[str, ...] = CA_DEC_LINES, *extra) -> ReplayCase:
    return ReplayCase(
        pdf_lines=lines,
        responses=((ONE_SHOT, response), *extra),
        user_policy_type="commercial_auto",
        user_document_type="declarations_page",
    )


def _set_product_mismatch(payload: dict) -> None:
    payload["classification"]["policy_type"] = "personal_auto"


def _set_duplicate_vin(payload: dict) -> None:
    payload["vehicles"].append(copy.deepcopy(payload["vehicles"][0]))
    # Two vehicles with a COMP row would make COMP eligible for verification.
    payload["coverages"] = [row for row in payload["coverages"] if row["coverage_code"] != "COMP"]


def _set_descriptor_only_csl(payload: dict) -> None:
    row = _coverage(payload, "AUTO_LIAB_CSL")
    row["limits"]["combined_single_limit"] = None
    row["limit_descriptor"] = "500k CSL"


def _set_um_bi_csl_only(payload: dict) -> None:
    row = _coverage(payload, "UM_BI")
    row["limits"] = {
        "per_person": None,
        "per_accident": None,
        "per_occurrence": None,
        "combined_single_limit": 500000,
        "aggregate": None,
    }


def _set_policy_wide_vin(payload: dict) -> None:
    _coverage(payload, "AUTO_LIAB_CSL")["vehicle_vin"] = SYNTHETIC_VIN


def _set_passenger_type(payload: dict) -> None:
    payload["vehicles"][0]["type"] = "Sedan"


def _drop_um_bi(payload: dict) -> None:
    payload["coverages"] = [row for row in payload["coverages"] if row["coverage_code"] != "UM_BI"]


def _set_flat_limits_only(payload: dict) -> None:
    payload["coverages"] = []
    payload["policy"]["liability_limit"] = "100/300/100"
    # Not a number, so no row is synthesized and the flat text must survive.
    payload["policy"]["um_uim_limit"] = "Rejected"


def _set_same_day_term(payload: dict) -> None:
    payload["policy"]["expiration_date"] = payload["policy"]["effective_date"]


def _set_hinted_carrier(payload: dict) -> None:
    payload["policy"]["carrier_name"] = HINTED_CARRIER_NAME


_UNRESOLVED_VERIFICATION = (VERIFY, _fixture_text(INVALID_VIN_VERIFICATION_FIXTURE))

CASES: dict[str, ReplayCase] = {
    # User-pinned product and document type: no classifier call.
    "commercial_auto_dec": _pinned_ca_dec(_fixture_text(CA_DEC)),
    "commercial_auto_coi": ReplayCase(
        pdf_lines=CA_COI_LINES,
        responses=((COI, _fixture_text(CA_COI)),),
        user_policy_type="commercial_auto",
        user_document_type="certificate_of_insurance",
    ),
    "personal_auto_dec": ReplayCase(
        pdf_lines=PA_DEC_LINES,
        responses=((ONE_SHOT, _fixture_text(PA_DEC)),),
        user_policy_type="personal_auto",
        user_document_type="declarations_page",
    ),
    "invalid_vin": _pinned_ca_dec(
        _fixture_text(CA_DEC).replace(SYNTHETIC_VIN, "INVALIDVIN"),
        CA_DEC_LINES,
        _UNRESOLVED_VERIFICATION,
    ),
    # Unpinned: routing comes from the PDF text hints.
    "hinted_commercial_auto_dec": ReplayCase(CA_DEC_LINES, ((ONE_SHOT, _fixture_text(CA_DEC)),)),
    "hinted_commercial_auto_coi": ReplayCase(CA_COI_LINES, ((COI, _fixture_text(CA_COI)),)),
    "hinted_personal_auto_dec": ReplayCase(PA_DEC_LINES, ((ONE_SHOT, _fixture_text(PA_DEC)),)),
    # Unpinned with no hints: routing comes from the recorded classifier.
    "classifier_commercial_auto_dec": ReplayCase(
        NEUTRAL_CA_LINES,
        (("classification", _fixture_text(CLASSIFICATION)), (ONE_SHOT, _fixture_text(CA_DEC))),
    ),
    # Validation outcomes.
    "product_mismatch": _pinned_ca_dec(_edited(CA_DEC, _set_product_mismatch)),
    "duplicate_vin": _pinned_ca_dec(_edited(CA_DEC, _set_duplicate_vin)),
    "same_day_term": _pinned_ca_dec(_edited(CA_DEC, _set_same_day_term)),
    # Raw provider values that normalization must repair.
    "descriptor_only_csl": _pinned_ca_dec(_edited(CA_DEC, _set_descriptor_only_csl)),
    "um_bi_csl_only": _pinned_ca_dec(_edited(CA_DEC, _set_um_bi_csl_only)),
    "policy_wide_vin": _pinned_ca_dec(_edited(CA_DEC, _set_policy_wide_vin)),
    "lower_case_vin": _pinned_ca_dec(
        _fixture_text(CA_DEC).replace(SYNTHETIC_VIN, SYNTHETIC_VIN.lower())
    ),
    "vin_with_o": _pinned_ca_dec(
        _fixture_text(CA_DEC).replace(SYNTHETIC_VIN, SYNTHETIC_VIN_WITH_O),
        CA_DEC_LINES,
        _UNRESOLVED_VERIFICATION,
    ),
    "passenger_vehicle_type": _pinned_ca_dec(_edited(CA_DEC, _set_passenger_type)),
    # Local-text repairs and flat-field backfill.
    "text_candidate_um_csl": _pinned_ca_dec(_edited(CA_DEC, _drop_um_bi), CA_DEC_UM_CSL_LINES),
    "flat_field_backfill": _pinned_ca_dec(
        _edited(CA_DEC, _set_flat_limits_only), CA_DEC_FLAT_LINES
    ),
    "field_evidence": _pinned_ca_dec(_fixture_text(CA_DEC), CA_DEC_EVIDENCE_LINES),
    # Carrier hints from the static knowledge base reach the extraction prompt.
    "carrier_hint_dec": _pinned_ca_dec(_edited(CA_DEC, _set_hinted_carrier), CA_DEC_CARRIER_LINES),
}


# --- frozen values ---------------------------------------------------------
# If one changes, the pipeline changed: find out why before updating it, and
# never update it inside a "pure move". The module docstring gives the steps.

# Per-request digests. Cases that share a digest sent identical requests: the
# extraction prompt depends on the route and on a carrier hint matched in the
# early-page text, not on any other PDF text or on the response.
REQ_CA_DEC_PINNED = "c2c4f953b1a09a1afaf391c9bff591c296341d87bb9a4e54a8f7baae699fea92"
REQ_CA_DEC_PINNED_CARRIER_HINT = "84cff017c0a9a1680d04c8363c9c1ebf390a021880768a8620b79abff11e5536"
REQ_CA_COI_PINNED = "3976b52da77441a7cb21c341d4bd2db602227faa65450fa85659d12b570cfe9a"
REQ_PA_DEC_PINNED = "068b7a561b92b516866117983503a9ad989731326920d5763e1079c5f52048ef"
REQ_CA_DEC_UNPINNED = "0bf51ef72aa4973569802b4bdfb0cecc4c8d0076020df9cfabf428a7430f8e9f"
REQ_CA_COI_UNPINNED = "136f7acf552b2a8c5bf8b6df8c8f2c465d55ecbad2447b059b261f6bc6adc5b4"
REQ_PA_DEC_UNPINNED = "1853fd0baf4ce84750e549bb508aa8dddce4c7672223ff3fa6fbeb200c808fda"
REQ_CLASSIFICATION = "6f85381fee7ed8413661f107ac432ac41a9b365392f8a4eb492d072613798685"
REQ_VERIFY_INVALIDVIN = "c8850d1afaa111e9094723ca57d799d2df707d192209789d4442fdfabfb1651d"
REQ_VERIFY_VIN_WITH_O = "1c07d3e7fe425c1ff687dd7d8514e39e829095aab4dcfdf82348c1f0d27e9c80"

# Returned usage for one extraction call on the commercial declarations PDF.
USAGE_CA_DEC = {
    "cached_content_tokens": 0,
    "cost": 0.00055,
    "coverage_text_signal_count": 3,
    "document_kind_hint": "native",
    "extraction_mode": "manual",
    "extraction_strategy": "ONE_SHOT",
    "file_size_bytes": 1228,
    "file_valid": True,
    "llm_retries": 0,
    "mapping_pass_call_count": 0,
    "mapping_pass_enabled": False,
    "native_text_available": True,
    "native_text_char_count": 345,
    "output_tokens": 200,
    "page_count": 1,
    "policy_data_source": "full_policy",
    "prompt_tokens": 1000,
    "source": "api",
    "strategy_reason_code": "DEFAULT_ONE_SHOT",
    "total_tokens": 1200,
}
# A certificate has no coverage text-signal pass.
USAGE_CA_COI = {
    "cached_content_tokens": 0,
    "cost": 0.00055,
    "document_kind_hint": "native",
    "extraction_mode": "manual",
    "extraction_strategy": "ONE_SHOT",
    "file_size_bytes": 933,
    "file_valid": True,
    "llm_retries": 0,
    "mapping_pass_call_count": 0,
    "mapping_pass_enabled": False,
    "native_text_available": True,
    "native_text_char_count": 175,
    "output_tokens": 200,
    "page_count": 1,
    "policy_data_source": "coi_summary",
    "prompt_tokens": 1000,
    "source": "api",
    "strategy_reason_code": "DEFAULT_ONE_SHOT",
    "total_tokens": 1200,
}
USAGE_PA_DEC = {
    **USAGE_CA_DEC,
    "coverage_text_signal_count": 2,
    "file_size_bytes": 932,
    "native_text_char_count": 174,
}
# Extraction plus the one verifier call: both calls are counted.
USAGE_CA_DEC_VERIFIED = {
    **USAGE_CA_DEC,
    "cost": 0.0011,
    "output_tokens": 400,
    "prompt_tokens": 2000,
    "total_tokens": 2400,
}

RESULT_CA_DEC = "1af1d2b925b1bc7840ef22249437fe72ef74a94672e469d786afd23959923ccb"
_PINNED_DEC_REQUESTS = ((ONE_SHOT, REQ_CA_DEC_PINNED),)


def _pinned_dec(result_hash: str, **usage_changes) -> Frozen:
    return Frozen(result_hash, _PINNED_DEC_REQUESTS, {**USAGE_CA_DEC, **usage_changes})


FROZEN: dict[str, Frozen] = {
    "commercial_auto_dec": _pinned_dec(RESULT_CA_DEC),
    "commercial_auto_coi": Frozen(
        "91dd1d7d93917614616b3774d11f040f6160d889210b23112e8cff57c60a2b3f",
        ((COI, REQ_CA_COI_PINNED),),
        USAGE_CA_COI,
    ),
    "personal_auto_dec": Frozen(
        "2b0b2d1e3310e8c9cfe31e641ae462b4d93fb712c368c295e077a16ceba306a8",
        ((ONE_SHOT, REQ_PA_DEC_PINNED),),
        USAGE_PA_DEC,
    ),
    "invalid_vin": Frozen(
        "18543ffc044ad4828f9fa4559a59c2fd7d20e0e53331f9264fb934176e11abf6",
        (*_PINNED_DEC_REQUESTS, (VERIFY, REQ_VERIFY_INVALIDVIN)),
        USAGE_CA_DEC_VERIFIED,
    ),
    "hinted_commercial_auto_dec": Frozen(
        "a911918a524bb8a367ae0960bfeb49fdbae113b52930d413c6b3c750f8b9044f",
        ((ONE_SHOT, REQ_CA_DEC_UNPINNED),),
        {**USAGE_CA_DEC, "extraction_mode": "auto"},
    ),
    "hinted_commercial_auto_coi": Frozen(
        "4f781559368f95af1174a0b0c3a04e08f2b622dd2ed5d82048e504aedca17d51",
        ((COI, REQ_CA_COI_UNPINNED),),
        {**USAGE_CA_COI, "extraction_mode": "auto"},
    ),
    "hinted_personal_auto_dec": Frozen(
        "8e3ebfa79e6f5e60647cf8a887481a45e28e643bd54e49cab1c52b55585f3243",
        ((ONE_SHOT, REQ_PA_DEC_UNPINNED),),
        {**USAGE_PA_DEC, "extraction_mode": "auto"},
    ),
    # Usage counts both calls; ReplayProvider reports the same usage for each.
    "classifier_commercial_auto_dec": Frozen(
        "834176a2b4606ed8bbadbd92796ae1f2136651abf3a12fae6d8104489a1dbeb8",
        (("classification", REQ_CLASSIFICATION), (ONE_SHOT, REQ_CA_DEC_UNPINNED)),
        {
            **USAGE_CA_DEC,
            "cost": 0.0011,
            "extraction_mode": "auto",
            "file_size_bytes": 1017,
            "native_text_char_count": 228,
            "output_tokens": 400,
            "prompt_tokens": 2000,
            "total_tokens": 2400,
        },
    ),
    "product_mismatch": _pinned_dec(
        "0196e8cfc9e2323469e754044081e1cdbc7be4b217d1d7e6007cd71b2db0d9f7"
    ),
    "duplicate_vin": _pinned_dec(
        "5f37d9f636d075579fba0d9e0270795922cd79af7d38873fe3a64d1677dbe29b"
    ),
    "same_day_term": _pinned_dec(
        "7ec569fa6b729f3ddeb0a0c236f96f16fe711de338c9d61799dc74bf9d6de9c4"
    ),
    "descriptor_only_csl": _pinned_dec(
        "b08c82109d164f6cb73257aa3e6f3d1084c7d2a9ae2dc1119f79c9f7f1cdc087"
    ),
    "um_bi_csl_only": _pinned_dec(
        "1a2a22f893b1c0888b7c2f7160a75f19b209f67ad1cc602a6f9645bd95b3e7cd"
    ),
    # Normalization drops the VIN from the policy-wide row, so the payload
    # equals the clean declarations case.
    "policy_wide_vin": _pinned_dec(RESULT_CA_DEC),
    # Vehicle and coverage VINs are both upper-cased, so the payload equals the
    # clean declarations case.
    "lower_case_vin": _pinned_dec(RESULT_CA_DEC),
    "vin_with_o": Frozen(
        "7937a7143d088743c29c6f66795e149dee6aca2ec2fd72d09c2de1f295fd90d5",
        (*_PINNED_DEC_REQUESTS, (VERIFY, REQ_VERIFY_VIN_WITH_O)),
        USAGE_CA_DEC_VERIFIED,
    ),
    "passenger_vehicle_type": _pinned_dec(
        "b2158971992533c85f28fca4acf18e092b8e101c9899203538d7fdf048e15a96"
    ),
    "text_candidate_um_csl": _pinned_dec(
        "a5ccecd53cb67034d6962cfb67e58e59366c479c7af808b680d72e11f4a82acf",
        coverage_text_signal_count=2,
        file_size_bytes=1226,
        native_text_char_count=343,
    ),
    "flat_field_backfill": _pinned_dec(
        "26aa27d1a1d1a13ebc3ee06a794fa9d9623f6e7f8e93beb6b282bcce267840cc",
        coverage_text_signal_count=0,
        file_size_bytes=1000,
        native_text_char_count=211,
    ),
    "field_evidence": _pinned_dec(
        "bef3729587741226287d64f056990d4d81ca976391e73f32728c33ee8106cfb9",
        file_size_bytes=1325,
        native_text_char_count=380,
    ),
    "carrier_hint_dec": Frozen(
        "ff5bcd2f238320473d25f19b6bec38fe327553198e73c45c526ea0962ed973bd",
        ((ONE_SHOT, REQ_CA_DEC_PINNED_CARRIER_HINT),),
        {**USAGE_CA_DEC, "file_size_bytes": 1207, "native_text_char_count": 324},
    ),
}


def test_every_case_is_frozen():
    assert set(FROZEN) == set(CASES)


# --- runner ----------------------------------------------------------------


@pytest.fixture
def replay_env(monkeypatch, tmp_path):
    """Run from the repository root, isolate the local result cache, and refuse
    socket connects (``connect``, ``connect_ex``, ``create_connection``) and
    datagram sends (``sendto``).

    The working directory matters: ``CarrierKnowledgeBase`` reads the relative
    path ``data/carrier_hints.json``. Returns ``tmp_path``, where
    ``_assert_frozen`` writes failure diagnostics when ``REPLAY_DIAGNOSTICS_DIR``
    is unset.
    """
    monkeypatch.chdir(REPO_ROOT)
    monkeypatch.setenv("EXTRACTION_CACHE_DIR", str(tmp_path / "extraction-cache"))

    def _no_network(*_args, **_kwargs):
        raise AssertionError("replay tests must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", _no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _no_network)
    monkeypatch.setattr(socket.socket, "sendto", _no_network)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    return tmp_path


@dataclass(frozen=True)
class ReplayRun:
    pdf: bytes
    provider: ReplayProvider
    data: dict | None
    usage: dict
    error: str | None
    run_row: ExtractionRun | None


def _run_replay(session, case: ReplayCase) -> ReplayRun:
    pdf = build_text_pdf(list(case.pdf_lines))
    responses: dict[str, list[str]] = {}
    for request_type, text in case.responses:
        responses.setdefault(request_type, []).append(text)
    provider = ReplayProvider(responses)
    pipeline = ExtractionPipeline(
        session=session,
        provider=provider,
        # The real service on the test SQLite session: the pipeline reads only
        # its pricing table, so costs in the payload are the production ones.
        usage_service=UsageService(session),
    )
    data, usage, error = pipeline.run(
        pdf,
        force_refresh=True,
        user_policy_type=case.user_policy_type,
        user_document_type=case.user_document_type,
    )
    # The pipeline can swallow the provider's AssertionError, so check the record.
    assert provider.unexpected == [], f"unexpected provider requests: {provider.unexpected}"
    run_row = (
        session.query(ExtractionRun).filter_by(correlation_id=usage.get("correlation_id")).first()
    )
    return ReplayRun(pdf, provider, data, usage, error, run_row)


def _replay(session, case_id: str) -> ReplayRun:
    """Run one case and check the provider boundary and the run identity."""
    runs_before = session.query(ExtractionRun).count()
    run = _run_replay(session, CASES[case_id])

    assert run.error is None
    assert run.data is not None
    document = OpaqueDocumentReference(REPLAY_DOCUMENT_TOKEN)
    assert run.provider.uploaded == [run.pdf]
    # Cleanup ran exactly once for the one uploaded document.
    assert run.provider.deleted == [document]
    assert run.provider.unused_responses() == {}
    for request in run.provider.requests:
        assert request.correlation_id == run.usage["correlation_id"]

    # The payload carries the id of the one ExtractionRun row this run wrote.
    assert session.query(ExtractionRun).count() == runs_before + 1
    assert run.run_row is not None
    assert run.run_row.status == "success"
    assert run.data["_extraction_run_id"] == run.run_row.id
    return run


def _observed(run: ReplayRun) -> Frozen:
    # Usage keys are sorted like the frozen literals, so a pytest diff shows only
    # the keys that moved. Dict equality ignores order: the comparison is unchanged.
    usage = _strip_volatile(run.usage)
    return Frozen(
        _replay_hash(run.data), _request_digests(run.provider), dict(sorted(usage.items()))
    )


# --- diagnostics -----------------------------------------------------------

_MISSING = object()


def _diagnostics_env_dir() -> Path | None:
    """The ``REPLAY_DIAGNOSTICS_DIR`` directory, or None when the variable is unset or empty."""
    value = os.environ.get(REPLAY_DIAGNOSTICS_ENV, "").strip()
    return Path(value).absolute() if value else None


def _diagnostic_json(value, *, sort_keys: bool) -> str:
    text = json.dumps(
        _typed(value),
        sort_keys=sort_keys,
        indent=2,
        ensure_ascii=True,
        default=_typed_default,
    )
    return text + "\n"


def _request_dump(index: int, request: StructuredGenerationRequest) -> dict:
    """Every hashed field of one request in full, with its digest and field digests."""
    record = _request_record(request)
    dump = {
        "index": index,
        "request_type": record["request_type"],
        "digest": _request_digest(request),
        "field_digests": _request_field_digests(request),
    }
    dump.update((name, record[name]) for name in _HASHED_REQUEST_FIELDS if name != "request_type")
    # One string per line, line endings kept, so a diff names the changed line.
    # "".join(dump["prompt"]) is the exact prompt that was hashed.
    if isinstance(dump["prompt"], str):
        dump["prompt"] = dump["prompt"].splitlines(keepends=True)
    return dump


def _write_diagnostics(run: ReplayRun, case_id: str, directory: Path) -> dict[str, Path]:
    """Write what ``_assert_frozen`` compares to ``<directory>/<case_id>.<kind>.json``."""
    directory.mkdir(parents=True, exist_ok=True)
    requests = [
        _request_dump(index, request) for index, request in enumerate(run.provider.requests)
    ]
    contents = {
        "result": _diagnostic_json(_strip_volatile(run.data), sort_keys=True),
        # Key order kept, not sorted: the request digest hashes this order.
        "requests": _diagnostic_json(requests, sort_keys=False),
        "usage": _diagnostic_json(_strip_volatile(run.usage), sort_keys=True),
    }
    paths: dict[str, Path] = {}
    for kind, text in contents.items():
        path = directory / f"{case_id}.{kind}.json"
        path.write_text(text, encoding="utf-8", newline="\n")
        paths[kind] = path
    return paths


def _shared_constants(value) -> list[str]:
    """Names of the module ``REQ_*``, ``RESULT_*`` and ``USAGE_*`` constants equal to ``value``."""
    return sorted(
        name
        for name, item in globals().items()
        if name.startswith(_SHARED_CONSTANT_PREFIXES)
        and type(item) is type(value)
        and item == value
    )


def _differing_keys(left: dict, right: dict) -> list[str]:
    keys = set(left) | set(right)
    return sorted(key for key in keys if left.get(key, _MISSING) != right.get(key, _MISSING))


def _closest_usage_constant(usage: dict) -> tuple[str, list[str]] | None:
    """The ``USAGE_*`` constant with the same keys that differs from ``usage`` in fewest values."""
    candidates = [
        (len(_differing_keys(usage, item)), name, _differing_keys(usage, item))
        for name, item in globals().items()
        if name.startswith("USAGE_") and isinstance(item, dict) and set(item) == set(usage)
    ]
    if not candidates:
        return None
    _count, name, keys = min(candidates)
    return name, keys


def _frozen_value_note(what: str, value, case_id: str, sharing: list[str]) -> str:
    """Name the constant that holds a frozen value, and the other cases that freeze it too."""
    names = _shared_constants(value)
    if names:
        text = f"{what} is the module constant {' and '.join(names)}"
    else:
        text = f"{what} is not a REQ_/RESULT_/USAGE_ constant: it is written in FROZEN[{case_id!r}]"
        if isinstance(value, dict):
            closest = _closest_usage_constant(value)
            if closest is not None:
                name, keys = closest
                text += f" (it differs from {name} only in: {', '.join(keys)})"
    if sharing:
        text += (
            f"; {len(sharing)} other case(s) freeze the same value: {', '.join(sharing)}."
            " Updating a shared constant changes those cases too."
        )
    else:
        text += "; no other case freezes this value."
    return text


def _request_mismatch_lines(
    run: ReplayRun, case_id: str, expected: Frozen, requests_path: Path
) -> list[str]:
    """Name each request that differs, with field digests but no prompt or document text."""
    lines: list[str] = []
    requests = run.provider.requests
    for index in range(max(len(requests), len(expected.requests))):
        frozen = expected.requests[index] if index < len(expected.requests) else None
        if index >= len(requests):
            lines.append(f"request {index}: frozen {frozen[0]} request was not sent")
            continue
        request = requests[index]
        observed = (request.request_type, _request_digest(request))
        if observed == frozen:
            continue
        frozen_text = f"frozen {frozen[0]} {frozen[1]}" if frozen else "not frozen (extra request)"
        fields = ", ".join(f"{k}={v}" for k, v in _request_field_digests(request).items())
        lines.append(
            f"request {index} ({request.request_type}): observed {observed[1]}, {frozen_text}"
        )
        lines.append(f"  field digests: {fields}")
        if frozen is not None:
            sharing = sorted(
                other
                for other, record in FROZEN.items()
                if other != case_id and frozen[1] in {digest for _type, digest in record.requests}
            )
            lines.append(
                "  " + _frozen_value_note("the frozen request digest", frozen[1], case_id, sharing)
            )
    if lines:
        lines.append(
            f"  Every request field is written in full to {requests_path}; diff that file"
            " against the one from a run on the previous commit to see which field changed."
        )
    return lines


def _frozen_mismatch_message(
    run: ReplayRun,
    case_id: str,
    observed: Frozen,
    paths: dict[str, Path] | None,
    tmp_dir: Path,
) -> str:
    """Explain a mismatch. ``paths`` is None when ``REPLAY_DIAGNOSTICS_DIR`` is unset."""
    stable = paths is not None
    if paths is None:
        paths = _write_diagnostics(run, case_id, tmp_dir / "replay-diagnostics")
    expected = FROZEN[case_id]
    lines = [f"replay case {case_id!r} differs from FROZEN[{case_id!r}]"]
    if observed.requests != expected.requests:
        lines.extend(_request_mismatch_lines(run, case_id, expected, paths["requests"]))
    if observed.result_hash != expected.result_hash:
        sharing = sorted(
            other
            for other, record in FROZEN.items()
            if other != case_id and record.result_hash == expected.result_hash
        )
        lines.append(
            f"result hash differs: observed {observed.result_hash}, frozen {expected.result_hash}"
        )
        lines.append(
            "  "
            + _frozen_value_note("the frozen result hash", expected.result_hash, case_id, sharing)
        )
        lines.append(f"  The stripped payload that is hashed is in {paths['result']}.")
    if observed.usage != expected.usage:
        sharing = sorted(
            other
            for other, record in FROZEN.items()
            if other != case_id and record.usage == expected.usage
        )
        changed = ", ".join(_differing_keys(observed.usage, expected.usage))
        lines.append(f"usage differs in: {changed}; see the usage attribute in the diff below.")
        lines.append(
            "  " + _frozen_value_note("the frozen usage", expected.usage, case_id, sharing)
        )
    directory = paths["result"].parent
    if stable:
        lines.append(
            f"Diagnostics are in {directory}. Diff it against a {REPLAY_DIAGNOSTICS_ENV}"
            " directory from a run on the previous commit (module docstring, 'Updating a"
            " frozen value on purpose', step 3)."
        )
    else:
        lines.append(
            f"Diagnostics were written to {directory}, a pytest tmp path that changes between"
            f" runs. To write them at a stable path on every run, pass or fail, rerun with"
            f" {REPLAY_DIAGNOSTICS_ENV}=<dir> on this tree and on the previous commit, then"
            " diff the two directories (module docstring, 'Updating a frozen value on"
            " purpose', step 3)."
        )
    return "\n".join(lines)


def _assert_frozen(run: ReplayRun, case_id: str, diagnostics_dir: Path) -> None:
    """Compare the observed record with the frozen one in one assert.

    pytest then shows every attribute that moved in one diff, ready to copy. With
    ``REPLAY_DIAGNOSTICS_DIR`` set, the compared values are written there first,
    pass or fail; without it, only a failure writes them, under ``diagnostics_dir``.
    """
    observed = _observed(run)
    env_dir = _diagnostics_env_dir()
    paths = _write_diagnostics(run, case_id, env_dir) if env_dir is not None else None
    assert observed == FROZEN[case_id], _frozen_mismatch_message(
        run, case_id, observed, paths, diagnostics_dir
    )


def _review(data: dict) -> tuple[str, tuple[str, ...]]:
    review = derive_system_review_from_payload(data)
    return review.disposition, review.reason_codes


def _request_types(run: ReplayRun) -> list[str]:
    return [request.request_type for request in run.provider.requests]


def _codes(data: dict) -> list[str]:
    return [row["coverage_code"] for row in data["coverages"]]


# --- synthetic PDF self-tests ----------------------------------------------


def test_synthetic_pdf_text_is_extracted_by_pypdf():
    lines = [
        "COMMERCIAL AUTO POLICY DECLARATIONS",
        "Parentheses (stay) literal",
        "Back\\slash and ) unbalanced (",
        "Example Mutual Insurance Company",
    ]
    pdf = build_text_pdf(lines)

    reader = pypdf.PdfReader(io.BytesIO(pdf), strict=True)
    assert len(reader.pages) == 1
    text = reader.pages[0].extract_text()
    for line in lines:
        assert line in text


def test_synthetic_pdf_is_accepted_by_the_app_pdf_sandbox():
    lines = list(CA_DEC_LINES)
    pdf = build_text_pdf(lines)

    document = read_pdf(pdf)
    assert document.page_count == 1
    assert len(document.pages) == 1
    for line in lines:
        assert line in document.pages[0].text

    processor = PdfProcessor(pdf)
    assert processor.get_page_count() == 1
    assert "commercial auto policy declarations" in processor.early_page_text_lower()


def test_synthetic_pdf_is_byte_deterministic():
    lines = list(PA_DEC_LINES)
    assert build_text_pdf(lines) == build_text_pdf(lines)
    assert build_text_pdf(lines) != build_text_pdf(lines + ["extra"])


# --- replay provider and hashing self-tests --------------------------------


def test_replay_provider_names_the_exhausted_request_type():
    provider = ReplayProvider({"classification": ["{}"]})
    request = StructuredGenerationRequest(
        model=EXTRACTION_MODEL,
        prompt="synthetic",
        response_schema={"type": "OBJECT"},
        request_type="classification",
    )
    first = provider.generate_structured(request)
    assert first.text == "{}"
    assert first.usage == REPLAY_TOKEN_USAGE
    assert first.latency_ms == REPLAY_LATENCY_MS
    assert first.model == EXTRACTION_MODEL
    with pytest.raises(AssertionError, match="classification"):
        provider.generate_structured(request)
    with pytest.raises(AssertionError, match="universal_one_shot"):
        provider.generate_structured(
            StructuredGenerationRequest(
                model=EXTRACTION_MODEL,
                prompt="synthetic",
                response_schema={"type": "OBJECT"},
                request_type="universal_one_shot",
            )
        )
    assert len(provider.requests) == 3
    assert provider.retries_for("any") == 0
    assert provider.last_call_retries() == 0


def test_strip_volatile_removes_listed_keys_at_any_depth():
    payload = {
        "keep": 1,
        "duration_ms": 9,
        "_extraction_run_id": 7,
        "nested": [{"latency_ms": 3, "value": "x"}, {"timestamp": "t"}],
        "inner": {"correlation_id": "c", "deep": {"created_at": "d", "kept": True}},
        "pair": ({"started_at": "s", "v": 1},),
    }
    assert _strip_volatile(payload) == {
        "keep": 1,
        "nested": [{"value": "x"}, {}],
        "inner": {"deep": {"kept": True}},
        "pair": ({"v": 1},),
    }


def test_replay_hash_sees_value_types():
    assert _replay_hash({"d": "2026-01-01"}) != _replay_hash({"d": date(2026, 1, 1)})
    assert _replay_hash({"v": [1, 2]}) != _replay_hash({"v": (1, 2)})
    assert _replay_hash({"v": 1}) != _replay_hash({"v": 1.0})
    assert _replay_hash({"v": 1}) != _replay_hash({"v": True})
    assert _replay_hash({"v": {"a"}}) != _replay_hash({"v": ["a"]})
    assert _replay_hash({"v": MappingProxyType({"a": 1})}) != _replay_hash({"v": {"a": 1}})
    with pytest.raises(TypeError, match="non-string key"):
        _replay_hash({"v": {1: "a"}})


def test_request_digest_thaws_frozen_values():
    schema = {"type": "OBJECT", "properties": {"a": {"type": "STRING", "enum": ["x", "y"]}}}
    request = StructuredGenerationRequest(
        model=EXTRACTION_MODEL,
        prompt="synthetic",
        response_schema=schema,
        metadata={"k": [1, 2]},
        request_type="classification",
    )
    assert isinstance(request.response_schema, MappingProxyType)
    assert _plain(request.response_schema) == schema
    assert _plain(request.metadata) == {"k": [1, 2]}

    changed = copy.deepcopy(schema)
    changed["properties"]["a"]["enum"] = ["x", "z"]
    for variant in (
        dataclasses.replace(request, response_schema=changed),
        dataclasses.replace(request, metadata={"k": [1, 3]}),
        dataclasses.replace(request, thinking_level="high"),
        dataclasses.replace(request, response_mime_type="text/plain"),
        dataclasses.replace(request, document=OpaqueDocumentReference("other")),
    ):
        assert _request_digest(variant) != _request_digest(request)
    # The correlation id is checked separately, not hashed.
    assert _request_digest(dataclasses.replace(request, correlation_id="c")) == (
        _request_digest(request)
    )


# --- diagnostics self-tests ------------------------------------------------


def test_diagnostics_directory_is_opt_in(monkeypatch):
    monkeypatch.delenv(REPLAY_DIAGNOSTICS_ENV, raising=False)
    assert _diagnostics_env_dir() is None
    monkeypatch.setenv(REPLAY_DIAGNOSTICS_ENV, "  ")
    assert _diagnostics_env_dir() is None


def test_diagnostics_are_written_on_a_pass_when_the_directory_is_set(
    mock_db_session, replay_env, monkeypatch
):
    # A directory that does not exist yet: the dump creates it.
    target = replay_env / "not" / "yet" / "there"
    monkeypatch.setenv(REPLAY_DIAGNOSTICS_ENV, str(target))
    run = _replay(mock_db_session, "invalid_vin")
    _assert_frozen(run, "invalid_vin", replay_env)

    assert sorted(path.name for path in target.iterdir()) == [
        "invalid_vin.requests.json",
        "invalid_vin.result.json",
        "invalid_vin.usage.json",
    ]
    requests = json.loads((target / "invalid_vin.requests.json").read_text(encoding="utf-8"))
    assert [(item["index"], item["request_type"], item["digest"]) for item in requests] == [
        (0, ONE_SHOT, REQ_CA_DEC_PINNED),
        (1, VERIFY, REQ_VERIFY_INVALIDVIN),
    ]
    for item, request in zip(requests, run.provider.requests, strict=True):
        assert "".join(item["prompt"]) == request.prompt
        assert item["response_schema"] == _plain(request.response_schema)
        assert item["model"] == request.model
        assert item["document"] == REPLAY_DOCUMENT_TOKEN
        assert item["field_digests"] == _request_field_digests(request)
        assert "correlation_id" not in item
    usage_text = (target / "invalid_vin.usage.json").read_text(encoding="utf-8")
    assert json.loads(usage_text) == FROZEN["invalid_vin"].usage
    result = json.loads((target / "invalid_vin.result.json").read_text(encoding="utf-8"))
    assert "_extraction_run_id" not in result
    assert result["vehicles"][0]["vin"] == "INVALIDVIN"
    # A pass writes nothing under the pytest tmp path.
    assert not (replay_env / "replay-diagnostics").exists()


def test_a_mismatch_names_the_shared_constants_and_the_rerun_variable(
    mock_db_session, replay_env, monkeypatch
):
    monkeypatch.delenv(REPLAY_DIAGNOSTICS_ENV, raising=False)
    # In memory only: freeze descriptor_only_csl with other cases' shared values.
    monkeypatch.setitem(
        FROZEN,
        "descriptor_only_csl",
        Frozen(RESULT_CA_DEC, ((ONE_SHOT, REQ_PA_DEC_PINNED),), USAGE_CA_COI),
    )
    run = _replay(mock_db_session, "descriptor_only_csl")
    with pytest.raises(AssertionError) as excinfo:
        _assert_frozen(run, "descriptor_only_csl", replay_env)
    message = str(excinfo.value)

    assert "the frozen request digest is the module constant REQ_PA_DEC_PINNED" in message
    assert "1 other case(s) freeze the same value: personal_auto_dec." in message
    assert "the frozen result hash is the module constant RESULT_CA_DEC" in message
    assert "commercial_auto_dec, lower_case_vin, policy_wide_vin." in message
    assert "the frozen usage is the module constant USAGE_CA_COI" in message
    assert "usage differs in: " in message
    assert f"rerun with {REPLAY_DIAGNOSTICS_ENV}=<dir>" in message
    diagnostics = replay_env / "replay-diagnostics"
    assert sorted(path.name for path in diagnostics.iterdir()) == [
        "descriptor_only_csl.requests.json",
        "descriptor_only_csl.result.json",
        "descriptor_only_csl.usage.json",
    ]
    assert str(diagnostics / "descriptor_only_csl.requests.json") in message


def test_observed_usage_keys_are_sorted(mock_db_session, replay_env):
    run = _replay(mock_db_session, "commercial_auto_dec")
    usage = _observed(run).usage
    assert list(usage) == sorted(usage)


# --- pinned replay oracles -------------------------------------------------


def test_commercial_auto_declarations_replay_hash_is_frozen(mock_db_session, replay_env):
    run = _replay(mock_db_session, "commercial_auto_dec")
    data = run.data
    assert _review(data) == ("PASS", ())
    assert data["validation"]["summary"]["total_count"] == 0
    assert _request_types(run) == [ONE_SHOT]
    assert run.run_row.routing_source == "user_pinned"
    assert data["policy_data_source"] == "full_policy"
    assert _codes(data) == ["AUTO_LIAB_CSL", "UM_BI", "COMP"]
    assert data["vehicles"][0]["vin"] == SYNTHETIC_VIN
    # One vehicle, valid identifiers, no ambiguous coverage: not eligible.
    assert data["verification"]["status"] == "not_eligible"
    assert data["verification"]["call_count"] == 0
    _assert_frozen(run, "commercial_auto_dec", replay_env)


def test_commercial_auto_certificate_replay_hash_is_frozen(mock_db_session, replay_env):
    run = _replay(mock_db_session, "commercial_auto_coi")
    data = run.data
    assert _review(data) == ("PASS", ())
    assert _request_types(run) == [COI]
    assert data["policy_data_source"] == "coi_summary"
    assert data["coi_summary"]["policies"][0]["policy_number"] == "CA-0000001"
    assert data["verification"]["status"] == "not_eligible"
    assert data["verification"]["call_count"] == 0
    _assert_frozen(run, "commercial_auto_coi", replay_env)


def test_personal_auto_declarations_replay_hash_is_frozen(mock_db_session, replay_env):
    run = _replay(mock_db_session, "personal_auto_dec")
    data = run.data
    assert _review(data) == ("PASS", ())
    assert _request_types(run) == [ONE_SHOT]
    assert data["policy_data_source"] == "full_policy"
    assert _codes(data) == ["AUTO_LIAB_BI", "AUTO_LIAB_PD", "COLL"]
    # The generic Personal Auto profile has no targeted verification hook.
    assert "verification" not in data
    _assert_frozen(run, "personal_auto_dec", replay_env)


def test_invalid_vin_replay_blocks(mock_db_session, replay_env):
    run = _replay(mock_db_session, "invalid_vin")
    data = run.data
    assert _review(data) == ("BLOCK", ("INVALID_VIN", "BROKEN_VEHICLE_REFERENCE"))
    assert data["validation"]["summary"]["reason_code_counts"]["INVALID_VIN"] == 1
    # INVALID_VIN makes the field eligible for the one verifier pass; the
    # recorded verifier cannot see the VIN and changes nothing.
    assert _request_types(run) == [ONE_SHOT, VERIFY]
    verification_request = run.provider.requests[1]
    assert _plain(verification_request.response_schema) == TARGETED_VERIFICATION_RESPONSE_SCHEMA
    assert data["verification"]["status"] == "no_correction"
    assert data["verification"]["call_count"] == 1
    assert data["verification"]["unresolved_count"] == 1
    assert data["vehicles"][0]["vin"] == "INVALIDVIN"
    _assert_frozen(run, "invalid_vin", replay_env)


def test_replay_hash_ignores_the_run_identity(mock_db_session, replay_env):
    first = _replay(mock_db_session, "commercial_auto_dec")
    second = _replay(mock_db_session, "commercial_auto_dec")
    assert first.run_row.id != second.run_row.id
    assert _replay_hash(first.data) == _replay_hash(second.data)
    _assert_frozen(second, "commercial_auto_dec", replay_env)


def test_replay_hash_detects_payload_change(mock_db_session, replay_env):
    changed = json.loads(_fixture_text(CA_DEC))
    _coverage(changed, "AUTO_LIAB_CSL")["limits"]["combined_single_limit"] = 2_000_000

    run = _run_replay(mock_db_session, _pinned_ca_dec(json.dumps(changed)))

    assert run.error is None
    assert run.data["coverages"][0]["limits"]["combined_single_limit"] == 2_000_000
    assert _replay_hash(run.data) != FROZEN["commercial_auto_dec"].result_hash


# --- routing oracles -------------------------------------------------------


@pytest.mark.parametrize(
    ("case_id", "request_type", "policy_type", "document_type", "goal"),
    [
        (
            "hinted_commercial_auto_dec",
            ONE_SHOT,
            "commercial_auto",
            "declarations_page",
            "full_policy",
        ),
        (
            "hinted_commercial_auto_coi",
            COI,
            "commercial_auto",
            "certificate_of_insurance",
            "coi_summary",
        ),
        ("hinted_personal_auto_dec", ONE_SHOT, "personal_auto", "declarations_page", "full_policy"),
    ],
)
def test_text_hint_routed_replay_is_frozen(
    mock_db_session, replay_env, case_id, request_type, policy_type, document_type, goal
):
    run = _replay(mock_db_session, case_id)
    assert _review(run.data) == ("PASS", ())
    # Text hints decide the route: no classifier request.
    assert _request_types(run) == [request_type]
    assert run.run_row.routing_source == "text_hints"
    assert run.run_row.resolved_policy_type == policy_type
    assert run.run_row.document_type == document_type
    assert run.run_row.extraction_goal == goal
    assert run.usage["extraction_mode"] == "auto"
    _assert_frozen(run, case_id, replay_env)


def test_classifier_routed_replay_is_frozen(mock_db_session, replay_env):
    run = _replay(mock_db_session, "classifier_commercial_auto_dec")
    assert _review(run.data) == ("PASS", ())
    assert _request_types(run) == ["classification", ONE_SHOT]
    classification_request = run.provider.requests[0]
    assert classification_request.prompt == CLASSIFY_POLICY_PROMPT
    assert _plain(classification_request.response_schema) == CLASSIFICATION_SCHEMA
    assert run.run_row.routing_source == "llm"
    assert run.run_row.resolved_policy_type == "commercial_auto"
    assert run.run_row.extraction_goal == "full_policy"
    _assert_frozen(run, "classifier_commercial_auto_dec", replay_env)


# --- validation oracles ----------------------------------------------------


def test_product_mismatch_replay_reviews(mock_db_session, replay_env):
    run = _replay(mock_db_session, "product_mismatch")
    data = run.data
    assert _review(data) == ("REVIEW", ("PRODUCT_MISMATCH",))
    assert data["extraction_audit"]["classification_warnings"] == [
        "Model classification (personal_auto) differs from user-selected (commercial_auto)."
    ]
    # The user's selection still decides the product.
    assert data["classification"]["policy_type"] == "commercial_auto"
    assert _request_types(run) == [ONE_SHOT]
    _assert_frozen(run, "product_mismatch", replay_env)


def test_duplicate_vin_replay_reviews(mock_db_session, replay_env):
    run = _replay(mock_db_session, "duplicate_vin")
    data = run.data
    assert _review(data) == ("REVIEW", ("DUPLICATE_VIN",))
    assert [vehicle["vin"] for vehicle in data["vehicles"]] == [SYNTHETIC_VIN, SYNTHETIC_VIN]
    # Only policy-wide coverages, so nothing is eligible for verification.
    assert _codes(data) == ["AUTO_LIAB_CSL", "UM_BI"]
    assert _request_types(run) == [ONE_SHOT]
    assert data["verification"]["status"] == "not_eligible"
    _assert_frozen(run, "duplicate_vin", replay_env)


def test_same_day_term_replay_blocks(mock_db_session, replay_env):
    run = _replay(mock_db_session, "same_day_term")
    assert _review(run.data) == ("BLOCK", ("INVALID_DATE_RANGE",))
    assert run.data["policy"]["expiration_date"] == "2026-01-01"
    assert _request_types(run) == [ONE_SHOT]
    _assert_frozen(run, "same_day_term", replay_env)


# --- raw provider value oracles --------------------------------------------


def _check_descriptor_only_csl(data: dict) -> None:
    row = data["coverages"][0]
    assert row["coverage_code"] == "AUTO_LIAB_CSL"
    assert row["limits"]["combined_single_limit"] == 500_000
    assert row["limit_descriptor"] == "500k CSL"
    assert data["policy"]["liability_limit"] == "$500,000 CSL"


def _check_um_bi_csl_only(data: dict) -> None:
    assert _codes(data) == ["AUTO_LIAB_CSL", "UM_CSL", "COMP"]
    assert data["coverages"][1]["limits"]["combined_single_limit"] == 500_000
    assert (
        "Aligned UM_CSL code with its explicit combined single limit."
        in (data["extraction_audit"]["ontology_notes"])
    )


def _check_policy_wide_vin(data: dict) -> None:
    assert data["coverages"][0]["coverage_code"] == "AUTO_LIAB_CSL"
    assert data["coverages"][0]["vehicle_vin"] is None


def _check_lower_case_vin(data: dict) -> None:
    assert data["vehicles"][0]["vin"] == SYNTHETIC_VIN
    # The coverage row is stored in the same form as the vehicle it names.
    assert data["coverages"][2]["vehicle_vin"] == SYNTHETIC_VIN


def _check_vin_with_o(data: dict) -> None:
    assert _review(data) == ("BLOCK", ("INVALID_VIN", "BROKEN_VEHICLE_REFERENCE"))
    assert data["vehicles"][0]["vin"] == SYNTHETIC_VIN_WITH_O
    assert data["verification"]["status"] == "no_correction"
    assert data["verification"]["call_count"] == 1


def _check_passenger_vehicle_type(data: dict) -> None:
    assert data["vehicles"][0]["type"] == "Private Passenger Auto"


@pytest.mark.parametrize(
    ("case_id", "check", "request_types", "disposition"),
    [
        ("descriptor_only_csl", _check_descriptor_only_csl, [ONE_SHOT], "PASS"),
        ("um_bi_csl_only", _check_um_bi_csl_only, [ONE_SHOT], "PASS"),
        ("policy_wide_vin", _check_policy_wide_vin, [ONE_SHOT], "PASS"),
        ("lower_case_vin", _check_lower_case_vin, [ONE_SHOT], "PASS"),
        ("vin_with_o", _check_vin_with_o, [ONE_SHOT, VERIFY], "BLOCK"),
        ("passenger_vehicle_type", _check_passenger_vehicle_type, [ONE_SHOT], "PASS"),
    ],
)
def test_raw_provider_values_replay_is_frozen(
    mock_db_session, replay_env, case_id, check, request_types, disposition
):
    run = _replay(mock_db_session, case_id)
    assert _review(run.data)[0] == disposition
    assert _request_types(run) == request_types
    check(run.data)
    _assert_frozen(run, case_id, replay_env)


# --- repair and backfill oracles -------------------------------------------


def test_text_candidate_repair_replay_is_frozen(mock_db_session, replay_env):
    run = _replay(mock_db_session, "text_candidate_um_csl")
    data = run.data
    assert _review(data) == ("PASS", ())
    assert data["extraction_audit"]["coverage_text_candidates"] == [
        {
            "coverage_code": "UM_CSL",
            "action": "add_missing",
            "status": "applied",
            "source": "pdf_text_candidate",
            "confidence": "high",
            "page_index": 0,
            "matched_text": UM_CSL_TEXT_LINE,
            "limits": {"combined_single_limit": 500_000},
            "reason": "added_missing",
        }
    ]
    assert _codes(data) == ["AUTO_LIAB_CSL", "COMP", "UM_CSL"]
    assert data["coverages"][2]["limits"] == {"combined_single_limit": 500_000}
    _assert_frozen(run, "text_candidate_um_csl", replay_env)


def test_flat_field_backfill_replay_is_frozen(mock_db_session, replay_env):
    run = _replay(mock_db_session, "flat_field_backfill")
    data = run.data
    assert _review(data) == ("PASS", ())
    assert data["extraction_audit"]["backfilled_coverages"] == [
        {"coverage_code": "AUTO_LIAB_BI", "source": "policy.liability_limit"},
        {"coverage_code": "AUTO_LIAB_PD", "source": "policy.liability_limit"},
    ]
    assert [(row["coverage_code"], row["limits"]) for row in data["coverages"]] == [
        ("AUTO_LIAB_BI", {"per_person": 100_000, "per_accident": 300_000}),
        ("AUTO_LIAB_PD", {"per_occurrence": 100_000}),
    ]
    assert data["policy"]["liability_limit"] == "$100K/$300K/$100K"
    # Derived display does not blank a flat value no coverage row explains.
    assert data["policy"]["um_uim_limit"] == "Rejected"
    _assert_frozen(run, "flat_field_backfill", replay_env)


def test_field_evidence_replay_is_frozen(mock_db_session, replay_env):
    run = _replay(mock_db_session, "field_evidence")
    evidence = run.data["field_evidence"]
    for field in ("premium", "naic_number", "policy_number"):
        assert [item["source"] for item in evidence[field]] == ["local_exact_match"], field
    assert "Total Premium $2,500.00" in evidence["premium"][0]["matched_text"]
    _assert_frozen(run, "field_evidence", replay_env)


# --- carrier hint oracles --------------------------------------------------


def _repo_carrier_hints() -> dict[str, list[str]]:
    return json.loads(REPO_CARRIER_HINTS_PATH.read_text(encoding="utf-8"))


def _hint_bullets(prompt: str) -> list[str]:
    return [line.strip() for line in prompt.splitlines() if line.strip().startswith("- ")]


def test_carrier_hint_replay_is_frozen(mock_db_session, replay_env):
    no_carrier = _replay(mock_db_session, "commercial_auto_dec")
    run = _replay(mock_db_session, "carrier_hint_dec")
    assert _review(run.data) == ("PASS", ())
    assert _request_types(run) == [ONE_SHOT]
    assert run.data["policy"]["carrier_name"] == HINTED_CARRIER_NAME
    (base_request,) = no_carrier.provider.requests
    (request,) = run.provider.requests

    # CarrierKnowledgeBase reads the relative path data/carrier_hints.json; replay_env
    # runs from the repository root, and this test reads the same file by absolute
    # path to build the expected hint block.
    hints = _repo_carrier_hints()[HINTED_CARRIER_KEY]
    assert hints, "the chosen carrier must have hints"
    capped = hints[:CARRIER_HINT_CAP]
    expected_block = CARRIER_HINT_HEADER + "\n" + "\n".join(f"- {hint}" for hint in capped)
    assert CARRIER_HINT_HEADER not in base_request.prompt
    assert expected_block in request.prompt
    for hint in hints[CARRIER_HINT_CAP:]:
        assert hint not in request.prompt
    # The hint block is the only difference from the no-carrier request.
    assert request.prompt == base_request.prompt + "\n" + expected_block + "\n"
    added = _hint_bullets(request.prompt)[len(_hint_bullets(base_request.prompt)) :]
    assert len(added) <= CARRIER_HINT_CAP
    assert {k: v for k, v in _request_record(request).items() if k != "prompt"} == {
        k: v for k, v in _request_record(base_request).items() if k != "prompt"
    }
    assert _request_digest(request) != REQ_CA_DEC_PINNED
    _assert_frozen(run, "carrier_hint_dec", replay_env)


def test_carrier_hint_request_digest_sees_the_hint_text(mock_db_session, replay_env, monkeypatch):
    original = _repo_carrier_hints()
    hints = original[HINTED_CARRIER_KEY]
    assert len(hints) >= CARRIER_HINT_CAP, (
        f"{HINTED_CARRIER_KEY} needs at least {CARRIER_HINT_CAP} hints in data/carrier_hints.json"
    )
    kept, replaced = hints[0], hints[1]
    changed_hint = "Synthetic changed hint for the replay oracle."
    past_cap_hint = "Synthetic hint past the bullet cap."
    changed = {**original, HINTED_CARRIER_KEY: [kept, changed_hint, past_cap_hint]}
    # In memory only: the hints file on disk is not touched.
    monkeypatch.setattr(CarrierKnowledgeBase, "_load_hints", lambda self: copy.deepcopy(changed))

    run = _replay(mock_db_session, "carrier_hint_dec")
    (request,) = run.provider.requests
    assert f"- {kept}" in request.prompt
    assert f"- {changed_hint}" in request.prompt
    assert replaced not in request.prompt
    assert past_cap_hint not in request.prompt
    assert _request_digests(run.provider) != FROZEN["carrier_hint_dec"].requests
    assert _request_digest(request) != REQ_CA_DEC_PINNED


# --- every case -----------------------------------------------------------
# Last in the file on purpose: pytest runs tests in file order, so under -x a
# targeted stage assertion above (for example ``assert 512000 == 500000``)
# fails first, before this generic frozen-value check.


@pytest.mark.parametrize("case_id", sorted(CASES))
def test_every_case_matches_its_frozen_values(mock_db_session, replay_env, case_id):
    # The stage tests above add the targeted assertions; this one makes sure a
    # case added to CASES without a stage test still runs against FROZEN.
    run = _replay(mock_db_session, case_id)
    _assert_frozen(run, case_id, replay_env)
