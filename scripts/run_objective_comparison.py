"""Run or score the frozen, source-backed Gemini/Luna comparison.

The live path is intentionally evaluation-only. It writes private raw payloads
under the requested output directory, records request fingerprints without
recording prompts or PII, disables the application result cache, and bypasses
the optional verifier for the controlled first pass. Reports use scoring
version 2's bounded collection normalization. The default command only scores
already captured output and therefore cannot make provider calls.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import logging
import math
import os
import statistics
import sys
import time
import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
if str(REPO / "tests") not in sys.path:
    sys.path.insert(0, str(REPO / "tests"))

from modules.extraction.evaluation.objective import (
    MODEL_IDS,
    ObjectiveEvaluationError,
    compare_paired,
    load_references,
    project_reference,
    sha256_bytes,
)

DEFAULT_CORPUS = Path("/Users/lutfikeskin/Documents/coi-model-comparison-25")
DEFAULT_REFERENCES = Path("/private/tmp/coi-objective-goldens")
LEGACY_PROTOCOL_ID = "objective_gemini_luna_source_v1"
PROTOCOL_ID = "objective_gemini_luna_source_v2"
MAX_OUTPUT_TOKENS = 32768
IMMUTABLE_PROTOCOL_KEYS = (
    "protocol_id",
    "cohort_sha256",
    "source_reference_sha256",
    "code_sha256",
    "controls",
    "controlled_case_ids",
    "excluded_nonextractable_case_ids",
)


def _atomic_json(path: Path, value: MappingLike) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(path)
    path.chmod(0o600)


MappingLike = dict[str, Any]


def _plain_json(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _plain_json(item) for key, item in value.items()}
    if hasattr(value, "items"):
        return {str(key): _plain_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain_json(item) for item in value]
    return value


def _digest_files(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(str(path.relative_to(REPO)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def code_fingerprint() -> str:
    paths = [
        REPO / "modules/extraction/extraction_invoke.py",
        REPO / "modules/extraction/provider.py",
        REPO / "modules/extraction/schemas.py",
        REPO / "modules/extraction/gemini_transport.py",
        REPO / "modules/extraction/openai_transport.py",
        REPO / "modules/extraction/pipeline.py",
        REPO / "modules/extraction/evaluation/objective.py",
        REPO / "modules/extraction/evaluation/normalization_v2.py",
        REPO / "core/extraction_contract.py",
        REPO / "scripts/run_objective_comparison.py",
    ]
    return _digest_files([path for path in paths if path.is_file()])


def _cohort(root: Path) -> tuple[dict, str]:
    manifest_path = root / "manifest.json"
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    cases = manifest.get("cases") or []
    if len(cases) != 25 or len({case.get("id") for case in cases}) != 25:
        raise ObjectiveEvaluationError("objective run requires the frozen 25-case cohort")
    seen: set[str] = set()
    for case in cases:
        case_id = case.get("id")
        pdf = (root / case["pdf_path"]).resolve()
        if case_id in seen or not pdf.is_file() or not pdf.is_relative_to(root.resolve()):
            raise ObjectiveEvaluationError(f"invalid cohort reference: {case_id}")
        if sha256_bytes(pdf.read_bytes()) != case.get("sha256"):
            raise ObjectiveEvaluationError(f"{case_id}: PDF hash mismatch")
        seen.add(case_id)
    return manifest, sha256_bytes(manifest_bytes)


def _load_output_file(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(value, dict) and isinstance(value.get("output"), dict):
        return value["output"]
    return value if isinstance(value, dict) else None


def _read_outputs(root: Path) -> dict[str, dict[str, dict | None]]:
    return {
        model: {
            path.stem: _load_output_file(path)
            for path in sorted((root / model).glob("case-*.json"))
        }
        for model in MODEL_IDS
    }


def _application_payload(actual: dict | None, reference: dict) -> dict | None:
    """Expose the stored COI summary roots for application-mode scoring."""
    if not isinstance(actual, dict):
        return actual
    payload = dict(actual)
    summary = actual.get("coi_summary")
    if isinstance(summary, dict):
        for root in ("insured", "policies", "certificate_holder", "producer"):
            if (root not in payload or not payload.get(root)) and root in summary:
                payload[root] = summary[root]
    return payload


def _reference_digest(references: dict[str, dict]) -> str:
    encoded = json.dumps(references, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def protocol_manifest(manifest: dict, references: dict[str, dict], cohort_sha256: str) -> dict:
    return {
        "protocol_id": PROTOCOL_ID,
        "scoring_version": 2,
        "created_at": datetime.now(UTC).isoformat(),
        "cohort_sha256": cohort_sha256,
        "source_reference_sha256": _reference_digest(references),
        "source_review_status": "ai_source_checked; human_reviewed remains per-case metadata",
        "code_sha256": code_fingerprint(),
        "case_count": len(manifest["cases"]),
        "controls": {
            "cache": "application_result_cache_disabled_with_force_refresh",
            "application_cache_storage": "private output_root/application-result-cache",
            "targeted_verifier": "disabled_for_controlled_first_pass",
            "controlled_extraction_goal": "full_policy for extractable cases; endorsement documents retain the shared endorsement_summary contract",
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "provider_order": "alternates_by_case",
            "gemini": {"model": "gemini-3.1-flash-lite", "thinking": "minimal", "temperature": 0},
            "luna": {
                "model": "gpt-6-luna",
                "reasoning": "none",
                "temperature": "provider_default_unsent",
            },
            "wire_transport_difference": "Gemini file/context transport and Luna inline PDF transport remain provider-specific",
            "scoring_normalization": "objective_v2_bounded_full_vehicle_set_coverage_expansion",
        },
    }


def load_or_create_protocol(path: Path, protocol: dict) -> dict:
    """Make resume fail closed if source, code or controls changed."""
    if path.is_file():
        existing = json.loads(path.read_text(encoding="utf-8"))
        if any(existing.get(key) != protocol.get(key) for key in IMMUTABLE_PROTOCOL_KEYS):
            raise ObjectiveEvaluationError("existing objective run has a different frozen protocol")
        return existing
    _atomic_json(path, protocol)
    return protocol


def score_existing(
    *, corpus: Path, references_root: Path, outputs_root: Path, output: Path
) -> dict:
    manifest, cohort_sha256 = _cohort(corpus)
    references = load_references(references_root, cohort_root=corpus)
    expected_ids = {case["id"] for case in manifest["cases"]}
    if set(references) != expected_ids:
        raise ObjectiveEvaluationError("source references must cover exactly the frozen 25 cases")
    application_references = {
        case_id: project_reference(reference, mode="application")
        for case_id, reference in references.items()
    }
    raw_outputs = _read_outputs(outputs_root)
    application_outputs = {
        model: {
            case_id: _application_payload(payload, references[case_id])
            for case_id, payload in model_outputs.items()
        }
        for model, model_outputs in raw_outputs.items()
    }
    report = compare_paired(application_references, application_outputs)
    report["protocol"] = protocol_manifest(manifest, references, cohort_sha256)
    report["output_mode"] = "score_existing_private_outputs"
    _atomic_json(output, report)
    return report


@contextlib.contextmanager
def _controlled_pipeline(cache_dir: Path):
    """Apply controlled-only parity shims in this evaluation process."""
    from modules.extraction import gemini_transport, openai_transport, pipeline
    from modules.extraction.openai_transport import normalize_openai_schema
    from modules.extraction.pipeline import ExtractionPipeline

    original = ExtractionPipeline._run_targeted_verification
    original_goal = pipeline.effective_extraction_goal
    original_sdk_parts = gemini_transport.GeminiTransport._sdk_request_parts
    original_cache = pipeline.ExtractionCache
    original_gemini_system = gemini_transport.SYSTEM_INSTRUCTION
    original_openai_system = openai_transport.SYSTEM_INSTRUCTION

    def skip_verifier(self, final_result, ctx, profile, initial_validation, **kwargs):
        return initial_validation

    def full_policy_goal(decision):
        # Endorsement-only contracts have facts that the full-policy schema
        # cannot express. Keep that route for both providers so the pair is
        # still prompt/schema equivalent; every other extractable document is
        # evaluated under the common full-policy contract.
        if decision.classification.get("document_type") == "endorsement":
            return original_goal(decision)
        return "full_policy" if decision.extractable else original_goal(decision)

    def strict_gemini_schema(self, request, *, allow_explicit=True):
        contents, config = original_sdk_parts(self, request, allow_explicit=allow_explicit)
        # Google exposes ``response_json_schema`` alongside its legacy
        # response_schema field. Use the same strict, lowercase schema shape
        # that the OpenAI adapter derives from the neutral logical schema.
        config.response_schema = None
        config.response_json_schema = normalize_openai_schema(request.response_schema)
        return contents, config

    class PrivateEvaluationCache(original_cache):
        def __init__(self, *args, **kwargs):
            kwargs["cache_dir"] = str(cache_dir)
            super().__init__(*args, **kwargs)

    ExtractionPipeline._run_targeted_verification = skip_verifier
    pipeline.effective_extraction_goal = full_policy_goal
    pipeline.ExtractionCache = PrivateEvaluationCache
    gemini_transport.GeminiTransport._sdk_request_parts = strict_gemini_schema
    common_system = original_openai_system
    gemini_transport.SYSTEM_INSTRUCTION = common_system
    openai_transport.SYSTEM_INSTRUCTION = common_system
    try:
        yield
    finally:
        ExtractionPipeline._run_targeted_verification = original
        pipeline.effective_extraction_goal = original_goal
        pipeline.ExtractionCache = original_cache
        gemini_transport.GeminiTransport._sdk_request_parts = original_sdk_parts
        gemini_transport.SYSTEM_INSTRUCTION = original_gemini_system
        openai_transport.SYSTEM_INSTRUCTION = original_openai_system


def _request_fingerprint(request: Any, provider: Any) -> dict[str, Any]:
    """Return metadata hashes at the neutral and provider wire boundaries."""
    logical_schema = _plain_json(request.response_schema)
    record = {
        "request_type": request.request_type,
        "model": request.model,
        "prompt_sha256": sha256_bytes(request.prompt.encode()),
        "logical_schema_sha256": sha256_bytes(json.dumps(logical_schema, sort_keys=True).encode()),
        "pdf_present": request.document is not None,
    }
    try:
        if provider.__class__.__name__ == "OpenAITransport":
            wire = provider._request_kwargs(request)
            wire_schema = wire["text"]["format"]["schema"]
            system = wire["input"][0]["content"][0]["text"]
            record.update(
                system_sha256=sha256_bytes(system.encode()),
                wire_schema_sha256=sha256_bytes(
                    json.dumps(_plain_json(wire_schema), sort_keys=True).encode()
                ),
            )
        else:
            _, config = provider._sdk_request_parts(request, allow_explicit=False)
            system = str(getattr(config, "system_instruction", ""))
            wire_schema = getattr(config, "response_json_schema", None) or getattr(
                config, "response_schema", {}
            )
            record.update(
                system_sha256=sha256_bytes(system.encode()),
                wire_schema_sha256=sha256_bytes(
                    json.dumps(_plain_json(wire_schema), sort_keys=True).encode()
                ),
            )
    except Exception as exc:
        record["wire_fingerprint_error"] = type(exc).__name__
    return record


def run_live(
    *,
    corpus: Path,
    references_root: Path,
    output_root: Path,
    env_file: Path,
    max_cases: int = 25,
    budget_usd: float = 2.5,
) -> dict:
    """Run the controlled first pass through the existing app composition root."""
    if budget_usd <= 0:
        raise ValueError("budget must be positive")
    manifest, cohort_sha256 = _cohort(corpus)
    references = load_references(references_root, cohort_root=corpus)
    if len(references) != len(manifest["cases"]):
        raise ObjectiveEvaluationError("all 25 source references must be frozen before live calls")
    from dotenv import dotenv_values

    env = dotenv_values(env_file)
    keys = {
        name: (env.get(name) or os.environ.get(name) or "").strip()
        for name in ("GEMINI_API_KEY", "OPENAI_API_KEY")
    }
    if not all(keys.values()):
        raise ValueError("GEMINI_API_KEY and OPENAI_API_KEY are required")
    from core.database import ApiUsage, get_session, init_sqlite_db
    from core.extraction_contract import ExtractionModelConfig
    from core.logger import logger
    from modules.extraction.entry import process_pdf

    protocol = protocol_manifest(manifest, references, cohort_sha256)
    controlled_ids = [
        case["id"]
        for case in manifest["cases"]
        if (references[case["id"]].get("route") or {}).get("extractable", True) is not False
    ][:max_cases]
    protocol["controlled_case_ids"] = controlled_ids
    protocol["excluded_nonextractable_case_ids"] = [
        case["id"] for case in manifest["cases"] if case["id"] not in controlled_ids
    ]
    output_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    protocol_path = output_root / "protocol.json"
    protocol = load_or_create_protocol(protocol_path, protocol)
    old_umask = os.umask(0o077)
    try:
        private_db = init_sqlite_db(output_root / "objective-private.db")
    finally:
        os.umask(old_umask)
    database_path = output_root / "objective-private.db"
    if database_path.exists():
        database_path.chmod(0o600)
    configs = {
        "gemini": ExtractionModelConfig(
            provider="gemini",
            extraction_model="gemini-3.1-flash-lite",
            routing_model="gemini-3.1-flash-lite",
            thinking_level="minimal",
            gemini_cache_mode="off",
        ),
        "luna": ExtractionModelConfig(
            provider="openai",
            extraction_model="gpt-6-luna",
            routing_model="gpt-6-luna",
            thinking_level="none",
        ),
    }
    controlled_references = {
        case_id: project_reference(references[case_id], mode="controlled")
        for case_id in controlled_ids
    }
    results: dict[str, dict[str, dict | None]] = {model: {} for model in MODEL_IDS}
    timings: dict[str, list[int]] = {model: [] for model in MODEL_IDS}
    request_records: dict[str, dict[str, list[dict]]] = {model: {} for model in MODEL_IDS}
    raw_responses: dict[str, dict[str, list[str]]] = {model: {} for model in MODEL_IDS}
    completed_records: dict[tuple[str, str], dict] = {}
    for model in MODEL_IDS:
        for case_id in controlled_ids:
            path = output_root / "raw" / model / f"{case_id}.json"
            if not path.is_file():
                continue
            record = json.loads(path.read_text(encoding="utf-8"))
            completed_records[(model, case_id)] = record
            if record.get("status") in {"success", "error"}:
                results[model][case_id] = record.get("output")
                if isinstance(record.get("latency_ms"), int):
                    timings[model].append(record["latency_ms"])
                request_records[model][case_id] = record.get("request_fingerprints") or []

    progress_path = output_root / "progress.json"

    def write_progress() -> None:
        counts: dict[str, dict[str, int]] = {}
        for model in MODEL_IDS:
            statuses = [
                (completed_records.get((model, case_id)) or {}).get("status", "pending")
                for case_id in controlled_ids
            ]
            counts[model] = {
                "pending": statuses.count("pending"),
                "success": statuses.count("success"),
                "error": statuses.count("error"),
            }
        _atomic_json(
            progress_path,
            {
                "protocol_id": protocol["protocol_id"],
                "case_count": len(controlled_ids),
                "total_provider_calls": len(controlled_ids) * len(MODEL_IDS),
                "models": counts,
            },
        )

    write_progress()
    from modules.extraction import gemini_transport, openai_transport

    original_methods = {
        "gemini": gemini_transport.GeminiTransport.generate_structured,
        "luna": openai_transport.OpenAITransport.generate_structured,
    }
    for model, transport_module in (("gemini", gemini_transport), ("luna", openai_transport)):
        original = original_methods[model]

        def capture(provider, request, *, _original=original, _model=model):
            correlation = request.correlation_id or "unknown"
            case_id = correlation.split("-", 2)[-1]
            request_records[_model].setdefault(case_id, []).append(
                _request_fingerprint(request, provider)
            )
            response = _original(provider, request)
            raw_responses[_model].setdefault(case_id, []).append(response.text)
            return response

        transport_module.__dict__["_objective_original_generate_structured"] = original
        transport_module.__dict__["_objective_capture_generate_structured"] = capture
        transport_module.__dict__[f"{model}_generate_structured_original"] = original
        transport_module.__dict__[f"{model}_generate_structured_capture"] = capture
        if model == "gemini":
            transport_module.GeminiTransport.generate_structured = capture
        else:
            transport_module.OpenAITransport.generate_structured = capture
    previous_logging_disable = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    logger.disable("")
    warnings.simplefilter("ignore")
    try:
        with _controlled_pipeline(output_root / "application-result-cache"):
            for index, case in enumerate(manifest["cases"]):
                if case["id"] not in controlled_ids:
                    continue
                for model in ("gemini", "luna") if index % 2 == 0 else ("luna", "gemini"):
                    case_id = case["id"]
                    if (model, case_id) in completed_records and completed_records[
                        (model, case_id)
                    ].get("status") in {"success", "error"}:
                        continue
                    with get_session(private_db) as check_session:
                        spent_before = sum(
                            float(row.cost or 0) for row in check_session.query(ApiUsage).all()
                        )
                    if spent_before + 0.05 > budget_usd:
                        raise RuntimeError(
                            "objective comparison budget guard reached before provider call"
                        )
                    started = time.perf_counter()
                    try:
                        with get_session(private_db) as session:
                            result, usage, error = process_pdf(
                                (corpus / case["pdf_path"]).read_bytes(),
                                api_key=keys[configs[model].api_key_env_var],
                                force_refresh=True,
                                user_policy_type=(references[case_id].get("route") or {}).get(
                                    "product_type"
                                ),
                                user_document_type=(references[case_id].get("route") or {}).get(
                                    "document_type"
                                ),
                                model_config=configs[model],
                                session=session,
                                correlation_id=f"objective-{model}-{case_id}",
                            )
                    except Exception as exc:
                        result, usage, error = None, {}, type(exc).__name__
                    elapsed = max(0, round((time.perf_counter() - started) * 1000))
                    timings[model].append(elapsed)
                    with get_session(private_db) as accounting_session:
                        calls = (
                            accounting_session.query(ApiUsage)
                            .filter(ApiUsage.correlation_id == f"objective-{model}-{case_id}")
                            .order_by(ApiUsage.id)
                            .all()
                        )
                        call_rows = [
                            {
                                "request_type": row.request_type,
                                "model": row.model_name,
                                "status": row.status,
                                "input_tokens": row.input_tokens or 0,
                                "cached_input_tokens": row.cached_input_tokens or 0,
                                "output_tokens": row.output_tokens or 0,
                                "total_tokens": row.total_tokens or 0,
                                "cost_usd": float(row.cost or 0),
                                "latency_ms": row.latency_ms or 0,
                                "failed": row.status != "success" or bool(row.error_message),
                            }
                            for row in calls
                        ]
                    result_record = {
                        "status": "success" if isinstance(result, dict) and not error else "error",
                        "output": result if isinstance(result, dict) else None,
                        "error": error,
                        "usage": usage or {},
                        "latency_ms": elapsed,
                        "calls": call_rows,
                        "request_fingerprints": request_records[model].get(case_id, []),
                        "raw_provider_responses": raw_responses[model].get(case_id, []),
                    }
                    results[model][case_id] = (
                        result if isinstance(result, dict) and not error else None
                    )
                    _atomic_json(output_root / "raw" / model / f"{case_id}.json", result_record)
                    completed_records[(model, case_id)] = result_record
                    write_progress()
                    with get_session(private_db) as session:
                        spent = sum(float(row.cost or 0) for row in session.query(ApiUsage).all())
                    if spent >= budget_usd:
                        raise RuntimeError("objective comparison budget guard reached")
                paired_records = [request_records[model].get(case["id"], []) for model in MODEL_IDS]
                if bool(paired_records[0]) != bool(paired_records[1]):
                    raise ObjectiveEvaluationError(
                        f"{case['id']}: one provider has no request fingerprint"
                    )
                if all(paired_records):
                    if any(
                        "wire_fingerprint_error" in record
                        for records in paired_records
                        for record in records
                    ):
                        raise ObjectiveEvaluationError(
                            f"{case['id']}: request wire fingerprint failed"
                        )
                    if len(paired_records[0]) != len(paired_records[1]):
                        raise ObjectiveEvaluationError(f"{case['id']}: provider call count differs")
                    for left, right in zip(paired_records[0], paired_records[1], strict=True):
                        fields = (
                            "request_type",
                            "prompt_sha256",
                            "logical_schema_sha256",
                            "system_sha256",
                            "wire_schema_sha256",
                        )
                        if any(left.get(field) != right.get(field) for field in fields):
                            raise ObjectiveEvaluationError(
                                f"{case['id']}: controlled request parity mismatch"
                            )
    finally:
        gemini_transport.GeminiTransport.generate_structured = original_methods["gemini"]
        openai_transport.OpenAITransport.generate_structured = original_methods["luna"]
        logging.disable(previous_logging_disable)
        logger.enable("")
        private_db.dispose()
    report = compare_paired(controlled_references, results)
    report["protocol"] = protocol
    report["output_mode"] = "controlled_live_first_pass"
    report["timing_ms"] = {
        model: {
            "p50": statistics.median(values) if values else None,
            "p95": sorted(values)[max(0, math.ceil(len(values) * 0.95) - 1)] if values else None,
        }
        for model, values in timings.items()
    }
    report["request_fingerprints"] = request_records
    _atomic_json(output_root / "objective-report.json", report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--references", type=Path, default=DEFAULT_REFERENCES)
    parser.add_argument(
        "--outputs", type=Path, help="Existing private output root for score-only mode"
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="Report path or live output directory"
    )
    parser.add_argument("--env-file", type=Path, default=REPO / ".env")
    parser.add_argument("--run-live", action="store_true", help="Make authorized provider calls")
    parser.add_argument("--max-cases", type=int, default=25)
    parser.add_argument("--budget-usd", type=float, default=2.5)
    args = parser.parse_args(argv)
    if args.run_live:
        run_live(
            corpus=args.corpus,
            references_root=args.references,
            output_root=args.output,
            env_file=args.env_file,
            max_cases=args.max_cases,
            budget_usd=args.budget_usd,
        )
    else:
        if args.outputs is None:
            parser.error("--outputs is required unless --run-live is provided")
        score_existing(
            corpus=args.corpus,
            references_root=args.references,
            outputs_root=args.outputs,
            output=args.output,
        )
    print(
        json.dumps(
            {
                "report": str(
                    args.output / "objective-report.json" if args.run_live else args.output
                )
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
