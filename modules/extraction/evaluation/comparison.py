"""Private, resumable comparison using the real extraction composition root."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import mimetypes
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
import warnings
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

REPO = Path(__file__).resolve().parents[3]
ASSETS = REPO / "scripts" / "extraction_comparison_assets"
DEFAULT_CORPUS = Path("/Users/lutfikeskin/Documents/coi-model-comparison-25")


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".comparison-", suffix=".json")
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def load_cohort(root: Path) -> tuple[dict, str]:
    manifest_path = root / "manifest.json"
    raw = manifest_path.read_bytes()
    manifest = json.loads(raw)
    cases = manifest["cases"]
    if len(cases) != 25 or len({c["id"] for c in cases}) != 25:
        raise ValueError("Expected the frozen 25-case comparison cohort")
    hashes = set()
    for case in cases:
        if not re.fullmatch(r"case-\d{3}", case["id"]):
            raise ValueError("Invalid opaque case ID")
        unresolved = root / case["pdf_path"]
        source = unresolved.resolve()
        if not source.is_relative_to(root.resolve()) or unresolved.is_symlink():
            raise ValueError("Invalid cohort PDF reference")
        content = source.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if digest != case["sha256"] or digest in hashes:
            raise ValueError("Cohort PDF hash mismatch or duplicate")
        if not 1 <= case["page_count"] <= 10 or len(content) > 25 * 1024 * 1024:
            raise ValueError("Cohort document exceeds application limits")
        hashes.add(digest)
    return manifest, hashlib.sha256(raw).hexdigest()


def model_configs(effort="none", detail="auto"):
    from core.extraction_contract import ExtractionModelConfig

    return {
        "gemini": ExtractionModelConfig(
            provider="gemini",
            extraction_model="gemini-3.1-flash-lite",
            routing_model="gemini-3.1-flash-lite",
            thinking_level="minimal",
            gemini_cache_mode="off",
        ),
        "luna": ExtractionModelConfig(thinking_level=effort, pdf_detail=detail),
    }


def _provider_call_failures(result: dict) -> int:
    """Count provider calls whose durable usage status is anything but success."""
    calls = result.get("calls")
    if isinstance(calls, list):
        return sum(
            not isinstance(call, dict)
            or call.get("status") != "success"
            or bool(call.get("failed"))
            or bool(call.get("error_message"))
            for call in calls
        )
    try:
        value = int(result.get("provider_call_failures", 0) or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, value)


def refresh_summary(report: dict) -> None:
    summary = {}
    for model in report["models"]:
        results = [c["results"].get(model["id"], {}) for c in report["cases"]]
        completed = [r for r in results if r.get("status") in {"success", "error"}]
        for result in completed:
            # Keep this scalar on each result so downstream CSV/JSON exports do
            # not need to reconstruct it from the detailed call list.
            result["provider_call_failures"] = _provider_call_failures(result)
        latencies = sorted(r["latency_ms"] for r in completed)
        summary[model["id"]] = {
            "total": len(results),
            "completed": len(completed),
            "successful": sum(r.get("status") == "success" for r in results),
            "failed": sum(r.get("status") == "error" for r in results),
            "provider_call_failures": sum(_provider_call_failures(r) for r in completed),
            "median_latency_ms": statistics.median(latencies) if latencies else None,
            "p95_latency_ms": latencies[max(0, math.ceil(len(latencies) * 0.95) - 1)]
            if latencies
            else None,
            "total_cost_usd": sum(r.get("cost_usd", 0) for r in completed),
            "validation_status_counts": dict(
                Counter(
                    (r.get("system_review") or {}).get("disposition", "unavailable")
                    for r in completed
                )
            ),
        }
    report["summary"] = {"models": summary}
    report["updated_at"] = datetime.now(UTC).isoformat()


def prepare(root: Path, output: Path, *, effort="none", detail="auto", render=True) -> dict:
    manifest, cohort_digest = load_cohort(root)
    configs = model_configs(effort, detail)
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    report_path = output / "comparison.json"
    if report_path.exists():
        report = json.loads(report_path.read_text())
        expected = {key: cfg.fingerprint() for key, cfg in configs.items()}
        if (
            report["cohort_sha256"] != cohort_digest
            or report["configuration_fingerprints"] != expected
        ):
            raise ValueError(
                "Existing comparison has different cohort or settings; choose a new output folder"
            )
    else:
        from core.extraction_contract import EXTRACTION_CONTRACT_VERSION

        report = {
            "schema_version": 1,
            "created_at": datetime.now(UTC).isoformat(),
            "cohort_sha256": cohort_digest,
            "configuration_fingerprints": {key: cfg.fingerprint() for key, cfg in configs.items()},
            "contract_version": EXTRACTION_CONTRACT_VERSION,
            "authorization": {
                "basis": "Explicit user instruction in this Codex task",
                "purpose": "Compare both extraction pipelines on the selected 25 private PDFs",
                "providers": ["Google Gemini", "OpenAI"],
                "training_authorized": False,
                "source_corpus_flags_unchanged": True,
            },
            "cost_basis": "Estimated USD from API-reported tokens at published Standard rates, including reasoning output tokens and cached input discounts. Not an invoice.",
            "pricing_verified_date": "2026-10-07",
            "pricing_sources": [
                "https://developers.openai.com/api/docs/models/gpt-6-luna",
                "https://ai.google.dev/gemini-api/docs/pricing",
            ],
            "quality_basis": "Unreviewed outputs for personal adjudication. No approved goldens; differences and deterministic validation do not establish accuracy.",
            "routing_inputs": {
                "user_policy_type": None,
                "user_document_type": None,
                "mode": "same automatic routing for both models",
            },
            "models": [
                {
                    "id": key,
                    "label": "Gemini 3.1 Flash-Lite" if key == "gemini" else "GPT-6 Luna",
                    "model": cfg.extraction_model,
                    "provider": cfg.provider,
                    "settings": {
                        **asdict(cfg),
                        "service_tier": "Standard",
                        "max_output_tokens": 32768,
                        "store": False if key == "luna" else None,
                    },
                }
                for key, cfg in configs.items()
            ],
            "cases": [
                {
                    "id": case["id"],
                    "sha256": case["sha256"],
                    "pdf_url": f"/inputs/{case['id']}.pdf",
                    "page_images": [],
                    "page_count": case["page_count"],
                    "pdf_kind": case["pdf_kind"],
                    "document_type": case["document_type"],
                    "product_type": case["product_type"],
                    "related_case_ids": case.get("related_case_ids", []),
                    "classification_status": case.get("classification_status"),
                    "results": {key: {"status": "pending"} for key in configs},
                }
                for case in manifest["cases"]
            ],
        }
    if ASSETS.is_dir():
        for path in ASSETS.iterdir():
            if path.is_file() and path.suffix in {".html", ".css", ".js"}:
                shutil.copyfile(path, output / path.name)
                (output / path.name).chmod(0o600)
    if render:
        for case, original in zip(report["cases"], manifest["cases"], strict=True):
            folder = output / "pages" / case["id"]
            names = [f"page-{i:03}.png" for i in range(1, case["page_count"] + 1)]
            if not all((folder / name).is_file() for name in names):
                folder.mkdir(parents=True, exist_ok=True, mode=0o700)
                child = REPO / "scripts" / "render_comparison_pdf.py"
                result = subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-B",
                        str(child),
                        str(root / original["pdf_path"]),
                        str(folder),
                    ],
                    capture_output=True,
                    timeout=60,
                    check=False,
                    env={
                        k: v
                        for k, v in os.environ.items()
                        if k in {"PATH", "LANG", "TMPDIR", "TEMP", "TMP"}
                    },
                )
                if result.returncode or not all((folder / name).is_file() for name in names):
                    raise RuntimeError(f"{case['id']}: local PDF preview rendering failed")
            case["page_images"] = [f"/pages/{case['id']}/{name}" for name in names]
    refresh_summary(report)
    atomic_json(report_path, report)
    return report


def run(
    root: Path,
    output: Path,
    env_file: Path,
    *,
    max_cases=25,
    effort="none",
    detail="auto",
    budget_usd=2.5,
) -> dict:
    if not math.isfinite(budget_usd) or budget_usd <= 0:
        raise ValueError("Comparison budget must be a finite positive USD amount")
    # Read just the two authorized keys. Never load a DATABASE_URL or agent settings.
    from dotenv import dotenv_values

    values = dotenv_values(env_file)
    keys = {
        name: (values.get(name) or os.environ.get(name) or "").strip()
        for name in ("OPENAI_API_KEY", "GEMINI_API_KEY")
    }
    if not all(keys.values()):
        raise ValueError("Both authorized provider API keys are required")
    report = prepare(root, output, effort=effort, detail=detail)
    from core.database import ApiUsage, AppEvent, get_session, init_sqlite_db
    from core.extraction_contract import EXTRACTION_CONTRACT_VERSION
    from core.logger import logger
    from modules.extraction.cache_version import CACHE_VERSION
    from modules.extraction.entry import process_pdf
    from modules.extraction.validation.result import derive_system_review_from_payload

    logger.disable("")
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("ignore")
    engine = init_sqlite_db(output / "comparison-private.db")
    configs = model_configs(effort, detail)
    if report.get("source_cache_version") not in (None, CACHE_VERSION):
        raise ValueError("Extraction source changed during comparison; choose a new output folder")
    report["source_cache_version"] = CACHE_VERSION
    report["contract_version"] = EXTRACTION_CONTRACT_VERSION
    manifest, _ = load_cohort(root)
    sources = {c["id"]: root / c["pdf_path"] for c in manifest["cases"]}
    for index, case in enumerate(report["cases"][:max_cases]):
        # Alternate order to avoid always favoring the second provider.
        order = ("gemini", "luna") if index % 2 == 0 else ("luna", "gemini")
        for name in order:
            if case["results"][name]["status"] in {"success", "error"}:
                continue
            with get_session(engine) as check_session:
                spent = sum(float(r.cost or 0) for r in check_session.query(ApiUsage).all())
            if spent + 0.15 > budget_usd:
                raise RuntimeError("Comparison budget guard reached before the next extraction")
            correlation = f"compare-{name}-{case['id']}-{uuid.uuid4().hex[:12]}"
            started_at = datetime.now(UTC).isoformat()
            started = time.perf_counter()
            result = None
            usage = {}
            error = None
            with get_session(engine) as session:
                try:
                    result, usage, error = process_pdf(
                        sources[case["id"]].read_bytes(),
                        keys[configs[name].api_key_env_var],
                        force_refresh=True,
                        correlation_id=correlation,
                        session=session,
                        model_config=configs[name],
                    )
                except Exception as exc:
                    error = type(exc).__name__
                latency = max(0, round((time.perf_counter() - started) * 1000))
                session.rollback()
                calls = (
                    session.query(ApiUsage)
                    .filter(ApiUsage.correlation_id == correlation)
                    .order_by(ApiUsage.id)
                    .all()
                )
                retries = sum(
                    int(e.count_value or 1)
                    for e in session.query(AppEvent)
                    .filter(
                        AppEvent.correlation_id == correlation, AppEvent.event_name == "llm_retry"
                    )
                    .all()
                )
                call_rows = [
                    {
                        "request_type": c.request_type,
                        "model": c.model_name,
                        "status": c.status,
                        "latency_ms": c.latency_ms,
                        "cost_usd": float(c.cost or 0),
                        "input_tokens": c.input_tokens,
                        "cached_input_tokens": c.cached_input_tokens,
                        "output_tokens": c.output_tokens,
                        # Keep provider error details out of the comparison
                        # artifact while preserving a CSV-safe failure flag.
                        "failed": c.status != "success" or bool(c.error_message),
                    }
                    for c in calls
                ]
                accounting = {
                    "cost_usd": sum(float(c.cost or 0) for c in calls),
                    "provider_latency_ms": sum(int(c.latency_ms or 0) for c in calls),
                    "usage": {
                        k: sum(int(getattr(c, k) or 0) for c in calls)
                        for k in (
                            "input_tokens",
                            "output_tokens",
                            "cached_input_tokens",
                            "total_tokens",
                        )
                    },
                    "retries": retries,
                    "provider_call_failures": sum(call["failed"] for call in call_rows),
                    "calls": call_rows,
                }
            review = (
                derive_system_review_from_payload(result)
                if isinstance(result, dict) and not error
                else None
            )
            case["results"][name] = {
                "status": "success" if isinstance(result, dict) and not error else "error",
                "started_at": started_at,
                "latency_ms": latency,
                **accounting,
                "provider_call_failures": accounting["provider_call_failures"],
                "correlation_id": correlation,
                "output": result,
                "validation": (result or {}).get("validation")
                if isinstance(result, dict)
                else None,
                "system_review": {
                    "disposition": review.disposition,
                    "reason_codes": list(review.reason_codes),
                }
                if review
                else None,
                "pipeline_usage": usage,
                "error": {"kind": "extraction_failed", "code": error} if error else None,
                "cost_estimated": True,
            }
            refresh_summary(report)
            atomic_json(output / "comparison.json", report)
            print(
                json.dumps(
                    {
                        "case_id": case["id"],
                        "model": name,
                        "status": case["results"][name]["status"],
                        "latency_ms": latency,
                        "estimated_cost_usd": round(accounting["cost_usd"], 6),
                        "completed": sum(
                            v["completed"] for v in report["summary"]["models"].values()
                        ),
                    }
                ),
                flush=True,
            )
    engine.dispose()
    return report


def serve(root: Path, output: Path, *, port=8766) -> None:
    manifest, _ = load_cohort(root)
    inputs = {f"/inputs/{c['id']}.pdf": (root / c["pdf_path"]).resolve() for c in manifest["cases"]}
    assets = {
        f"/{p.name}": p.resolve()
        for p in output.iterdir()
        if p.is_file() and p.suffix in {".html", ".css", ".js"}
    }
    assets["/"] = (output / "index.html").resolve()
    assets["/comparison.json"] = (output / "comparison.json").resolve()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            host = self.headers.get("Host", "")
            if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                self.send_error(403)
                return
            route = unquote(urlsplit(self.path).path)
            path = inputs.get(route) or assets.get(route)
            if re.fullmatch(r"/pages/case-\d{3}/page-\d{3}\.png", route):
                path = (output / route.lstrip("/")).resolve()
                if not path.is_relative_to(output.resolve()):
                    path = None
            if path is None or not path.is_file():
                self.send_error(404)
                return
            content = path.read_bytes()
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; script-src 'self'; style-src 'self'; object-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'",
            )
            self.end_headers()
            self.wfile.write(content)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(
        json.dumps({"viewer_url": f"http://127.0.0.1:{port}", "private_local_only": True}),
        flush=True,
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "run", "serve"))
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--max-cases", type=int, default=25, choices=range(1, 26))
    parser.add_argument(
        "--luna-effort", default="none", choices=("none", "low", "medium", "high", "xhigh", "max")
    )
    parser.add_argument("--pdf-detail", default="auto", choices=("auto", "low", "high"))
    parser.add_argument("--budget-usd", type=float, default=2.5)
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args(argv)
    output = args.output or args.corpus / "comparison"
    os.umask(0o077)
    try:
        if args.action == "serve":
            serve(args.corpus, output, port=args.port)
        elif args.action == "prepare":
            report = prepare(args.corpus, output, effort=args.luna_effort, detail=args.pdf_detail)
            print(json.dumps({"prepared_cases": len(report["cases"]), "output": str(output)}))
        else:
            if args.env_file is None:
                parser.error("--env-file is required for the authorized live comparison")
            report = run(
                args.corpus,
                output,
                args.env_file,
                max_cases=args.max_cases,
                effort=args.luna_effort,
                detail=args.pdf_detail,
                budget_usd=args.budget_usd,
            )
            print(json.dumps({"summary": report["summary"]}))
    except Exception as exc:
        # Raw provider/parser exception messages can contain policy facts.
        print(json.dumps({"status": "failed", "error_class": type(exc).__name__}), file=sys.stderr)
        return 1
    return 0
