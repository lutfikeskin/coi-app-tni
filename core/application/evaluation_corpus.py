"""Filesystem contract for evaluation-corpus authoring. No HTTP, no Policy write."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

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
_SAFE_SLUG_RE = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")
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
    root = Path(raw).expanduser()
    if not root.is_absolute():
        raise ApplicationValidationError(
            "Private holdouts need an absolute root outside the repository.",
            field_errors=(FieldError("tier", "Use an absolute private corpus root."),),
        )
    resolved = root.resolve()
    repository = _REPO_ROOT.resolve()
    if resolved == repository or resolved.is_relative_to(repository):
        raise ApplicationValidationError(
            "Private holdouts must be stored outside the repository.",
            field_errors=(
                FieldError("tier", "Choose a private corpus root outside the repository."),
            ),
        )
    return root


def private_corpus_configured(*, env: Mapping[str, str] | None = None) -> bool:
    try:
        private_corpus_root(env=env)
    except ApplicationValidationError:
        return False
    return True


def validate_corpus_slug(slug: str) -> str:
    value = (slug or "").strip()
    if not _SAFE_SLUG_RE.fullmatch(value):
        raise ApplicationValidationError(
            "The saved corpus target is invalid.",
            field_errors=(FieldError("source_filename", "Unsafe corpus slug."),),
        )
    return value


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
    exact_slug: str | None = None,
) -> CorpusDestination:
    root = corpus_root_for_tier(intake.tier, repo_root=repo_root, env=env)
    directory = root / intake.carrier / intake.document_type
    resolved_root = root.resolve()
    resolved_directory = directory.resolve()
    if not resolved_directory.is_relative_to(resolved_root):
        raise ApplicationValidationError(
            "The corpus bucket resolves outside its configured root.",
            field_errors=(FieldError("carrier", "Unsafe corpus destination."),),
        )
    slug = (
        validate_corpus_slug(exact_slug)
        if exact_slug is not None
        else _unique_slug(directory, slugify_filename(intake.source_filename), replace=replace)
    )
    pdf_path = directory / f"{slug}.pdf"
    golden_path = directory / f"{slug}.json"
    extracted_path = directory / f"{slug}.extracted.json"
    stub_path = directory / f"{slug}.manifest-stub.json"
    if intake.tier == "sanitized":
        relative_pdf = str(
            SANITIZED_DATA_DIR / intake.carrier / intake.document_type / f"{slug}.pdf"
        )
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
    reviewed: bool = False,
) -> dict[str, Any]:
    source = edited if edited is not None else extracted
    payload = dict(source)
    payload.pop("_meta", None)
    payload["_meta"] = build_golden_meta(intake, extracted)
    payload["_meta"]["extraction_review_status"] = "human_verified" if reviewed else "pending"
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


def corpus_slug_from_summary(summary: Mapping[str, Any], intake: CorpusIntake) -> str:
    """Return the persisted target for replace, including safe legacy summaries."""

    stored = str(summary.get("corpus_slug") or "").strip()
    if stored:
        stored = validate_corpus_slug(stored)
        legacy = dict(summary)
        legacy.pop("corpus_slug", None)
        if corpus_slug_from_summary(legacy, intake) != stored:
            raise ApplicationValidationError(
                "The previously saved corpus target cannot be verified.",
                field_errors=(FieldError("replace", "Saved target metadata is inconsistent."),),
            )
        return stored

    pdf_raw = str(summary.get("corpus_pdf_path") or "").replace("\\", "/")
    golden_raw = str(summary.get("corpus_golden_path") or "").replace("\\", "/")
    if not pdf_raw or not golden_raw:
        raise ApplicationValidationError(
            "The previously saved corpus target cannot be verified.",
            field_errors=(FieldError("replace", "Saved target metadata is incomplete."),),
        )
    pdf_path = PurePosixPath(pdf_raw)
    golden_path = PurePosixPath(golden_raw)
    if pdf_path.is_absolute() or golden_path.is_absolute():
        raise ApplicationValidationError(
            "The previously saved corpus target cannot be verified.",
            field_errors=(FieldError("replace", "Saved target metadata is unsafe."),),
        )
    if ".." in pdf_path.parts or ".." in golden_path.parts:
        raise ApplicationValidationError(
            "The previously saved corpus target cannot be verified.",
            field_errors=(FieldError("replace", "Saved target metadata is unsafe."),),
        )
    if pdf_path.suffix != ".pdf" or golden_path.suffix != ".json":
        raise ApplicationValidationError(
            "The previously saved corpus target cannot be verified.",
            field_errors=(FieldError("replace", "Saved target metadata has invalid files."),),
        )
    slug = validate_corpus_slug(pdf_path.stem)
    if golden_path.stem != slug or pdf_path.parent != golden_path.parent:
        raise ApplicationValidationError(
            "The previously saved corpus target cannot be verified.",
            field_errors=(FieldError("replace", "Saved files do not identify one fixture."),),
        )
    expected_parent = PurePosixPath(intake.carrier, intake.document_type)
    if intake.tier == "sanitized":
        expected_parent = PurePosixPath(*SANITIZED_DATA_DIR.parts) / expected_parent
    if pdf_path.parent != expected_parent:
        raise ApplicationValidationError(
            "The previously saved corpus target cannot be verified.",
            field_errors=(FieldError("replace", "Saved target is outside its corpus bucket."),),
        )
    return slug


def _validated_json_bytes(payload: Mapping[str, Any]) -> bytes:
    serialized = json.dumps(payload, indent=2, default=str, allow_nan=False)
    json.loads(serialized)
    return serialized.encode("utf-8")


def _stage_file(directory: Path, content: bytes) -> Path:
    with tempfile.NamedTemporaryFile(dir=directory, prefix=".corpus-", delete=False) as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
        return Path(handle.name)


def write_corpus_case(
    intake: CorpusIntake,
    *,
    pdf_bytes: bytes,
    extracted: Mapping[str, Any],
    edited: Mapping[str, Any] | None = None,
    repo_root: Path | None = None,
    env: Mapping[str, str] | None = None,
    replace: bool = False,
    exact_slug: str | None = None,
    reviewed: bool = False,
) -> CorpusDestination:
    if exact_slug is None and not replace:
        # The same PDF already sits in the corpus without a golden (a document
        # imported for review): add its files under that name, not a copy.
        existing = build_corpus_destination(intake, repo_root=repo_root, env=env, replace=True)
        if (
            existing.pdf_path.is_file()
            and not existing.golden_path.exists()
            and existing.pdf_path.read_bytes() == bytes(pdf_bytes)
        ):
            exact_slug, replace = existing.slug, True
    destination = build_corpus_destination(
        intake,
        repo_root=repo_root,
        env=env,
        replace=replace,
        exact_slug=exact_slug,
    )
    if not replace and _slug_conflicts(destination.directory, destination.slug):
        raise ApplicationValidationError(
            "A corpus fixture with this name already exists.",
            field_errors=(FieldError("source_filename", "Refusing to overwrite existing files."),),
        )
    extracted_payload = build_extracted_payload(extracted)
    if not reviewed and destination.golden_path.exists():
        raise ApplicationValidationError("Unreviewed intake cannot replace an existing golden.")
    expected_payload = build_expected_payload(
        intake, extracted=extracted, edited=edited, reviewed=reviewed
    )
    stub = build_manifest_stub(intake, destination)
    contents = (
        (destination.pdf_path, bytes(pdf_bytes)),
        (destination.extracted_path, _validated_json_bytes(extracted_payload)),
        (
            destination.golden_path
            if reviewed
            else destination.directory / f"{destination.slug}.draft.json",
            _validated_json_bytes(expected_payload),
        ),
        (destination.manifest_stub_path, _validated_json_bytes(stub)),
    )
    destination.directory.mkdir(parents=True, exist_ok=True)
    staged: list[tuple[Path, Path]] = []
    try:
        for target, content in contents:
            staged.append((_stage_file(destination.directory, content), target))
        for temporary, target in staged:
            os.replace(temporary, target)
    finally:
        for temporary, _target in staged:
            temporary.unlink(missing_ok=True)
    return destination


def iter_private_fixtures(root: Path, *, heldout_only: bool = False):
    """One discovery boundary for live evaluation and provider-free readiness.

    Preserve legacy PDF/golden pairs. Newly authored answers require explicit
    review; development collections never count toward the held-out gate.
    """
    if not root.is_dir():
        return
    for golden_path in sorted(root.rglob("*.json")):
        if "_collections" in golden_path.relative_to(root).parts:
            continue
        if golden_path.name == "ontology_golden.json" or golden_path.name.endswith(
            (
                ".draft.json",
                ".extracted.json",
                ".pii.json",
                ".case.json",
                ".manifest-stub.json",
                ".protected.json",
                ".metadata.json",
            )
        ):
            continue
        pdf_path = golden_path.with_suffix(".pdf")
        if not pdf_path.is_file() or not all(
            path.resolve().is_relative_to(root.resolve()) for path in (pdf_path, golden_path)
        ):
            continue
        try:
            golden = json.loads(golden_path.read_text(encoding="utf-8"))
            if not isinstance(golden, dict) or golden.get("artifact_type"):
                continue
            meta = golden.get("_meta") or {}
            if not isinstance(meta, dict):
                continue
            status = meta.get("extraction_review_status")
            if status is not None and status != "human_verified":
                continue
            case_path = golden_path.with_suffix(".case.json")
            if case_path.exists():
                if not case_path.resolve().is_relative_to(root.resolve()):
                    continue
                case = json.loads(case_path.read_text(encoding="utf-8"))
                # Existing reviewed/legacy goldens remain available when intake
                # discovers a duplicate; collection metadata cannot approve them.
                if not case.get("existing_golden_preserved") and (
                    case.get("extraction_review_status") != "human_verified"
                    or status != "human_verified"
                ):
                    continue
                if (
                    heldout_only
                    and case.get("usage_role") == "development_regression"
                    and not case.get("existing_golden_preserved")
                ):
                    continue
            if heldout_only and meta.get("usage_role") == "development_regression":
                continue
            with pdf_path.open("rb") as handle:
                if handle.read(5) != b"%PDF-":
                    continue
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, AttributeError):
            continue
        yield pdf_path, golden_path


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
