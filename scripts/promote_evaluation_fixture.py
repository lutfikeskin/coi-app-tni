"""Promote a reviewed, deidentified fixture bundle into the tracked test corpus."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Mapping, Sequence

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.application.errors import ApplicationValidationError  # noqa: E402
from core.application.evaluation_corpus import (  # noqa: E402
    build_corpus_destination,
    validate_corpus_intake,
    validate_corpus_slug,
    write_corpus_case,
)

BUNDLE_SCHEMA = "sanitized-bundle/v1"
RECEIPT_SCHEMA = "evaluation-corpus-privacy-receipt/v1"
_BUNDLE_FILES = ("metadata.json", "fixture.pdf", "extracted.json", "expected.json")
_FORBIDDEN_KEYS = frozenset(
    {
        "api_key",
        "document_bytes",
        "gemini_response",
        "internal",
        "provider_response",
        "raw_provider_response",
        "raw_response",
        "response_text",
        "secret",
        "source_pdf",
        "system_prompt",
    }
)


class PromotionError(ValueError):
    """A safe, operator-facing bundle validation failure."""


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _reject_json_constant(value: str):
    raise ValueError(f"invalid JSON constant {value}")


def _load_object(path: Path) -> tuple[dict[str, Any], bytes]:
    content = path.read_bytes()
    try:
        payload = json.loads(content, parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise PromotionError(f"{path.name} must contain valid JSON.") from exc
    if not isinstance(payload, dict):
        raise PromotionError(f"{path.name} must contain a JSON object.")
    return payload, content


def _assert_no_forbidden_fields(value: Any, *, location: str) -> None:
    if isinstance(value, Mapping):
        for raw_key, nested in value.items():
            key = str(raw_key).strip().lower()
            if (
                key in _FORBIDDEN_KEYS
                or key.startswith("_internal")
                or ("provider" in key and "response" in key)
            ):
                raise PromotionError(f"{location} contains forbidden field {raw_key!r}.")
            _assert_no_forbidden_fields(nested, location=location)
    elif isinstance(value, list):
        for nested in value:
            _assert_no_forbidden_fields(nested, location=location)


def _validate_bundle_path(raw_bundle: str) -> Path:
    bundle = Path(raw_bundle)
    if not bundle.is_absolute():
        raise PromotionError("--bundle must be an absolute path.")
    if bundle.is_symlink():
        raise PromotionError("The bundle directory must not be a symlink.")
    resolved = bundle.resolve(strict=True)
    if resolved == ROOT.resolve() or resolved.is_relative_to(ROOT.resolve()):
        raise PromotionError("The source bundle must be outside the repository.")
    if not resolved.is_dir():
        raise PromotionError("--bundle must identify a directory.")
    for filename in _BUNDLE_FILES:
        candidate = resolved / filename
        if candidate.is_symlink() or not candidate.is_file():
            raise PromotionError(f"Bundle file {filename} is missing or is a symlink.")
    return resolved


def _validate_pdf(content: bytes) -> None:
    if not content.startswith(b"%PDF-"):
        raise PromotionError("fixture.pdf is not a PDF.")
    try:
        reader = PdfReader(BytesIO(content), strict=True)
        if reader.is_encrypted or len(reader.pages) == 0:
            raise PromotionError("fixture.pdf must be readable, unencrypted, and non-empty.")
    except PromotionError:
        raise
    except Exception as exc:
        raise PromotionError("fixture.pdf is malformed or unreadable.") from exc


def _atomic_write(path: Path, content: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".receipt-", delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def promote_bundle(
    *,
    bundle_path: str,
    reviewer: str,
    confirm_deidentified: bool,
    replace: bool,
    apply: bool,
    repo_root: Path = ROOT,
) -> dict[str, Any]:
    reviewer_id = reviewer.strip()
    if not reviewer_id:
        raise PromotionError("--reviewer must be non-empty.")
    if not confirm_deidentified:
        raise PromotionError("--confirm-deidentified is required.")

    bundle = _validate_bundle_path(bundle_path)
    metadata, metadata_bytes = _load_object(bundle / "metadata.json")
    extracted, extracted_bytes = _load_object(bundle / "extracted.json")
    expected, expected_bytes = _load_object(bundle / "expected.json")
    if metadata.get("schema_version") != BUNDLE_SCHEMA:
        raise PromotionError(f"metadata.json schema_version must be {BUNDLE_SCHEMA!r}.")
    if metadata.get("deidentified") is not True:
        raise PromotionError("metadata.json must attest deidentified=true.")
    if not isinstance(metadata.get("scanned"), bool):
        raise PromotionError("metadata.json scanned must be a boolean.")
    for payload, location in (
        (metadata, "metadata.json"),
        (extracted, "extracted.json"),
        (expected, "expected.json"),
    ):
        _assert_no_forbidden_fields(payload, location=location)

    slug = validate_corpus_slug(str(metadata.get("slug") or ""))
    try:
        intake = validate_corpus_intake(
            policy_type=str(metadata.get("policy_type") or ""),
            document_type=str(metadata.get("document_type") or ""),
            carrier=str(metadata.get("carrier") or ""),
            tier="sanitized",
            scanned=bool(metadata.get("scanned")),
            compare_mode=str(metadata.get("compare_mode") or ""),
            source_filename=f"{slug}.pdf",
            state=str(metadata.get("state") or ""),
            covers_variants=metadata.get("covers_variants") or (),
            known_issues=metadata.get("known_issues") or (),
        )
    except ApplicationValidationError as exc:
        raise PromotionError(str(exc)) from exc

    pdf_bytes = (bundle / "fixture.pdf").read_bytes()
    _validate_pdf(pdf_bytes)
    destination = build_corpus_destination(
        intake,
        repo_root=repo_root,
        replace=replace,
        exact_slug=slug,
    )
    existing = tuple(
        path.exists()
        for path in (
            destination.pdf_path,
            destination.golden_path,
            destination.extracted_path,
            destination.manifest_stub_path,
        )
    )
    if replace and not all(existing):
        raise PromotionError("--replace requires one complete existing fixture target.")
    if not replace and any(existing):
        raise PromotionError("The target fixture already exists; use --replace after review.")

    targets = {
        "pdf": destination.relative_pdf,
        "expected": destination.relative_golden,
        "extracted": str(destination.extracted_path.relative_to(repo_root)).replace("\\", "/"),
        "manifest_stub": str(destination.manifest_stub_path.relative_to(repo_root)).replace(
            "\\", "/"
        ),
        "privacy_receipt": str(
            (destination.directory / f"{slug}.privacy-receipt.json").relative_to(repo_root)
        ).replace("\\", "/"),
    }
    hashes = {
        "bundle_metadata_sha256": _sha256(metadata_bytes),
        "bundle_pdf_sha256": _sha256(pdf_bytes),
        "bundle_extracted_sha256": _sha256(extracted_bytes),
        "bundle_expected_sha256": _sha256(expected_bytes),
    }
    result = {
        "schema_version": BUNDLE_SCHEMA,
        "mode": "apply" if apply else "dry-run",
        "replace": replace,
        "reviewer": reviewer_id,
        "slug": slug,
        "targets": targets,
        "hashes": hashes,
    }
    if not apply:
        return result

    written = write_corpus_case(
        intake,
        pdf_bytes=pdf_bytes,
        extracted=extracted,
        edited=expected,
        repo_root=repo_root,
        replace=replace,
        exact_slug=slug,
        reviewed=True,
    )
    reviewed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    receipt = {
        "schema_version": RECEIPT_SCHEMA,
        "reviewer": reviewer_id,
        "reviewed_at": reviewed_at,
        "targets": targets,
        "hashes": hashes,
    }
    receipt_path = written.directory / f"{slug}.privacy-receipt.json"
    _atomic_write(
        receipt_path,
        json.dumps(receipt, indent=2, sort_keys=True).encode("utf-8"),
    )
    result["reviewed_at"] = reviewed_at
    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", required=True)
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--confirm-deidentified", action="store_true")
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--apply", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = promote_bundle(
            bundle_path=args.bundle,
            reviewer=args.reviewer,
            confirm_deidentified=args.confirm_deidentified,
            replace=args.replace,
            apply=args.apply,
        )
    except (PromotionError, ApplicationValidationError, OSError) as exc:
        print(f"promotion refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
