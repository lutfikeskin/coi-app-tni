"""Filesystem contract for evaluation-corpus authoring. No HTTP, no Policy write."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from core.application.errors import ApplicationValidationError, FieldError
from core.document_taxonomy import DOCUMENT_TYPES
from modules.extraction.product_profiles import registered_product_types


EVALUATION_CORPUS_PURPOSE = "evaluation_corpus"
CORPUS_UPLOAD_MAX_FILES = 40
PRIVATE_ROOT_ENV = "EXTRACTION_PRIVATE_ACCURACY_ROOT"
SANITIZED_DATA_DIR = Path("tests") / "data"
CORPUS_REPO_ROOT_ENV = "EVALUATION_CORPUS_REPO_ROOT"

CORPUS_TIERS = frozenset({"sanitized", "private"})
COMPARE_MODES = frozenset({"structured", "flat"})

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_CARRIER_RE = re.compile(r"[^a-z0-9_-]+")

_REPO_ROOT = Path(__file__).resolve().parents[2]


def extractable_document_types() -> tuple[str, ...]:
    return tuple(
        doc_type
        for doc_type, meta in DOCUMENT_TYPES.items()
        if meta.get("extractable") is not False
    )


def corpus_product_types() -> tuple[str, ...]:
    return registered_product_types()


@dataclass(frozen=True)
class CorpusIntake:
    policy_type: str
    document_type: str
    carrier: str
    tier: str
    scanned: bool
    compare_mode: str
    source_filename: str
    state: str = ""
    covers_variants: tuple[str, ...] = ()
    known_issues: tuple[str, ...] = ()


@dataclass(frozen=True)
class CorpusDestination:
    root: Path
    directory: Path
    slug: str
    pdf_path: Path
    golden_path: Path
    extracted_path: Path
    manifest_stub_path: Path
    relative_pdf: str
    relative_golden: str


def slugify_filename(filename: str | None) -> str:
    stem = Path((filename or "document").replace("\\", "/").split("/")[-1]).stem
    slug = _SLUG_RE.sub("_", stem.strip().lower()).strip("_")
    return slug or "document"


def _normalize_carrier(raw: str) -> str:
    value = _CARRIER_RE.sub("_", (raw or "").strip().lower()).strip("_-")
    if value == "generic":
        return "default"
    return value


def _string_list(values: Any) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, str):
        parts = [item.strip() for item in values.split(",")]
        return tuple(item for item in parts if item)
    if isinstance(values, (list, tuple)):
        return tuple(str(item).strip() for item in values if str(item).strip())
    raise ApplicationValidationError(
        "List fields must be strings or string lists.",
        field_errors=(FieldError("covers_variants", "Invalid list."),),
    )


def validate_corpus_intake(
    *,
    policy_type: str,
    document_type: str,
    carrier: str,
    tier: str,
    scanned: bool,
    compare_mode: str,
    source_filename: str,
    state: str = "",
    covers_variants: Any = (),
    known_issues: Any = (),
) -> CorpusIntake:
    errors: list[FieldError] = []
    product = (policy_type or "").strip()
    if product not in corpus_product_types():
        errors.append(FieldError("policy_type", "Choose a registered product type."))
    doc = (document_type or "").strip()
    if not doc:
        errors.append(FieldError("document_type", "Choose a document type."))
    elif DOCUMENT_TYPES.get(doc, {}).get("extractable") is False:
        errors.append(FieldError("document_type", "This document type is not extractable."))
    elif doc not in DOCUMENT_TYPES:
        errors.append(FieldError("document_type", "Choose a known document type."))
    carrier_bucket = _normalize_carrier(carrier)
    if not carrier_bucket:
        errors.append(FieldError("carrier", "Carrier is required."))
    chosen_tier = (tier or "").strip()
    if chosen_tier not in CORPUS_TIERS:
        errors.append(FieldError("tier", "Tier must be sanitized or private."))
    mode = (compare_mode or "").strip()
    if mode not in COMPARE_MODES:
        errors.append(FieldError("compare_mode", "Compare mode must be structured or flat."))
    if errors:
        raise ApplicationValidationError(
            "Corpus intake is incomplete.",
            field_errors=tuple(errors),
        )
    return CorpusIntake(
        policy_type=product,
        document_type=doc,
        carrier=carrier_bucket,
        tier=chosen_tier,
        scanned=bool(scanned),
        compare_mode=mode,
        source_filename=source_filename or "document.pdf",
        state=(state or "").strip(),
        covers_variants=_string_list(covers_variants),
        known_issues=_string_list(known_issues),
    )


def corpus_repo_root(*, env: Mapping[str, str] | None = None) -> Path | None:
    source = env if env is not None else os.environ
    raw = str(source.get(CORPUS_REPO_ROOT_ENV) or "").strip()
    return Path(raw) if raw else None


def sanitized_corpus_root(repo_root: Path | None = None) -> Path:
    return (repo_root or _REPO_ROOT) / SANITIZED_DATA_DIR


def private_corpus_root(*, env: Mapping[str, str] | None = None) -> Path:
    source = env if env is not None else os.environ
    raw = str(source.get(PRIVATE_ROOT_ENV) or "").strip()
    if not raw:
        raise ApplicationValidationError(
            "Private holdouts need EXTRACTION_PRIVATE_ACCURACY_ROOT.",
            field_errors=(
                FieldError(
                    "tier",
                    "Set EXTRACTION_PRIVATE_ACCURACY_ROOT before saving private fixtures.",
                ),
            ),
        )
    return Path(raw)


def corpus_root_for_tier(
    tier: str,
    *,
    repo_root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    if tier == "private":
        return private_corpus_root(env=env)
    if tier == "sanitized":
        return sanitized_corpus_root(repo_root)
    raise ApplicationValidationError(
        "Tier must be sanitized or private.",
        field_errors=(FieldError("tier", "Tier must be sanitized or private."),),
    )


def _unique_slug(directory: Path, base: str, *, replace: bool) -> str:
    if replace or not _slug_conflicts(directory, base):
        return base
    index = 2
    while _slug_conflicts(directory, f"{base}_{index}"):
        index += 1
        if index > 10_000:
            raise ApplicationValidationError(
                "Could not allocate a unique corpus slug.",
                field_errors=(FieldError("source_filename", "Too many slug collisions."),),
            )
    return f"{base}_{index}"


def _slug_conflicts(directory: Path, slug: str) -> bool:
    return (directory / f"{slug}.pdf").exists() or (directory / f"{slug}.json").exists()


def build_corpus_destination(
    intake: CorpusIntake,
    *,
    repo_root: Path | None = None,
    env: Mapping[str, str] | None = None,
    replace: bool = False,
) -> CorpusDestination:
    root = corpus_root_for_tier(intake.tier, repo_root=repo_root, env=env)
    directory = root / intake.carrier / intake.document_type
    slug = _unique_slug(directory, slugify_filename(intake.source_filename), replace=replace)
    pdf_path = directory / f"{slug}.pdf"
    golden_path = directory / f"{slug}.json"
    extracted_path = directory / f"{slug}.extracted.json"
    stub_path = directory / f"{slug}.manifest-stub.json"
    if intake.tier == "sanitized":
        relative_pdf = str(SANITIZED_DATA_DIR / intake.carrier / intake.document_type / f"{slug}.pdf")
        relative_golden = str(
            SANITIZED_DATA_DIR / intake.carrier / intake.document_type / f"{slug}.json"
        )
    else:
        relative_pdf = str(Path(intake.carrier) / intake.document_type / f"{slug}.pdf")
        relative_golden = str(Path(intake.carrier) / intake.document_type / f"{slug}.json")
    return CorpusDestination(
        root=root,
        directory=directory,
        slug=slug,
        pdf_path=pdf_path,
        golden_path=golden_path,
        extracted_path=extracted_path,
        manifest_stub_path=stub_path,
        relative_pdf=relative_pdf.replace("\\", "/"),
        relative_golden=relative_golden.replace("\\", "/"),
    )


def build_golden_meta(
    intake: CorpusIntake,
    extracted: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    payload = extracted or {}
    fingerprint = payload.get("variant_fingerprint") or payload.get("layout_fingerprint") or ""
    return {
        "carrier": intake.carrier,
        "document_type": intake.document_type,
        "policy_type": intake.policy_type,
        "compare_mode": intake.compare_mode,
        "layout_fingerprint": fingerprint,
        "state": intake.state,
        "covers_variants": list(intake.covers_variants),
        "known_issues": list(intake.known_issues),
    }


def build_extracted_payload(pipeline_result: Mapping[str, Any]) -> dict[str, Any]:
    payload = dict(pipeline_result)
    payload.pop("_meta", None)
    return payload


def build_expected_payload(
    intake: CorpusIntake,
    *,
    extracted: Mapping[str, Any],
    edited: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    source = edited if edited is not None else extracted
    payload = dict(source)
    payload.pop("_meta", None)
    payload["_meta"] = build_golden_meta(intake, extracted)
    return payload


def build_manifest_stub(intake: CorpusIntake, destination: CorpusDestination) -> dict[str, Any]:
    return {
        "id": f"{intake.carrier}-{destination.slug}",
        "tier": intake.tier,
        "carrier": intake.carrier,
        "document_type": intake.document_type,
        "policy_type": intake.policy_type,
        "scanned": intake.scanned,
        "compare_mode": intake.compare_mode,
        "pdf_path": destination.relative_pdf,
        "golden_path": destination.relative_golden,
    }


def write_corpus_case(
    intake: CorpusIntake,
    *,
    pdf_bytes: bytes,
    extracted: Mapping[str, Any],
    edited: Mapping[str, Any] | None = None,
    repo_root: Path | None = None,
    env: Mapping[str, str] | None = None,
    replace: bool = False,
) -> CorpusDestination:
    destination = build_corpus_destination(
        intake, repo_root=repo_root, env=env, replace=replace
    )
    if not replace and _slug_conflicts(destination.directory, destination.slug):
        raise ApplicationValidationError(
            "A corpus fixture with this name already exists.",
            field_errors=(FieldError("source_filename", "Refusing to overwrite existing files."),),
        )
    destination.directory.mkdir(parents=True, exist_ok=True)
    extracted_payload = build_extracted_payload(extracted)
    expected_payload = build_expected_payload(intake, extracted=extracted, edited=edited)
    stub = build_manifest_stub(intake, destination)
    destination.pdf_path.write_bytes(pdf_bytes)
    destination.extracted_path.write_text(
        json.dumps(extracted_payload, indent=2, default=str),
        encoding="utf-8",
    )
    destination.golden_path.write_text(
        json.dumps(expected_payload, indent=2, default=str),
        encoding="utf-8",
    )
    destination.manifest_stub_path.write_text(
        json.dumps(stub, indent=2),
        encoding="utf-8",
    )
    return destination


_CARRIER_COMPARE_CONFIGS: dict[str, dict[str, Any]] = {
    "default": {
        "critical": [
            "policy_number",
            "effective_date",
            "expiration_date",
            "carrier_name",
            "insured_name",
            "liability_limit",
            "underwriter_name",
        ],
        "variable": ["drivers", "vehicles", "coverages"],
        "skip": [],
    },
    "progressive": {
        "critical": [
            "policy_number",
            "effective_date",
            "expiration_date",
            "liability_limit",
            "carrier_name",
            "underwriter_name",
            "insured_name",
        ],
        "variable": ["drivers", "vehicles"],
        "skip": ["um_uim_limit", "pip_limit"],
    },
    "geico": {
        "critical": [
            "policy_number",
            "insured_name",
            "carrier_name",
            "effective_date",
            "expiration_date",
            "liability_limit",
            "cargo_limit",
            "cargo_deductible",
            "reefer_limit",
            "reefer_deductible",
            "gl_occurrence_limit",
            "gl_general_aggregate",
            "gl_products_completed_operations_aggregate",
            "um_uim_limit",
        ],
        "variable": ["vehicles", "drivers"],
        "skip": ["insured_zip"],
    },
}


def intake_from_corpus_metadata(
    corpus: Mapping[str, Any],
    *,
    source_filename: str = "document.pdf",
) -> CorpusIntake:
    return validate_corpus_intake(
        policy_type=str(corpus.get("policy_type") or ""),
        document_type=str(corpus.get("document_type") or ""),
        carrier=str(corpus.get("carrier") or ""),
        tier=str(corpus.get("tier") or ""),
        scanned=bool(corpus.get("scanned")),
        compare_mode=str(corpus.get("compare_mode") or ""),
        source_filename=str(corpus.get("source_filename") or source_filename),
        state=str(corpus.get("state") or ""),
        covers_variants=corpus.get("covers_variants") or (),
        known_issues=corpus.get("known_issues") or (),
    )


def carrier_compare_config(carrier: str) -> dict[str, Any]:
    key = (carrier or "default").strip().lower()
    config = _CARRIER_COMPARE_CONFIGS.get(key) or _CARRIER_COMPARE_CONFIGS["default"]
    return dict(config)


def compare_corpus_payloads(
    extracted: Mapping[str, Any],
    expected: Mapping[str, Any],
    *,
    carrier: str,
):
    from core.extraction_canonical import canonicalize_extraction_payload
    from core.extraction_compare import compare_extraction_details

    return compare_extraction_details(
        canonicalize_extraction_payload(dict(extracted)),
        canonicalize_extraction_payload(dict(expected)),
        carrier_config=carrier_compare_config(carrier),
    )
