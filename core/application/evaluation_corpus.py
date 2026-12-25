"""Filesystem contract for evaluation-corpus authoring. No HTTP, no Policy write."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

from core.application.errors import ApplicationValidationError, FieldError
from core.application.policy_collection_edits import (
    eligible_coverage_vins,
    parse_coverage_rows,
    parse_vehicle_rows,
)
from core.extraction_compare import LABELLED_SCHEMA_VERSION, is_labelled_golden
from policyextract.products.product_profiles import registered_product_types
from policyextract.taxonomy import DOCUMENT_TYPES

EVALUATION_CORPUS_PURPOSE = "evaluation_corpus"
CORPUS_UPLOAD_MAX_FILES = 40
PRIVATE_ROOT_ENV = "EXTRACTION_PRIVATE_ACCURACY_ROOT"
SANITIZED_DATA_DIR = Path("tests") / "data"
CORPUS_REPO_ROOT_ENV = "EVALUATION_CORPUS_REPO_ROOT"

CORPUS_TIERS = frozenset({"sanitized", "private"})
COMPARE_MODES = frozenset({"structured", "flat"})

# What a person reads from the PDF for a golden. Summary limits follow from the
# coverage rows, so they are not asked for twice.
GOLDEN_POLICY_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("policy_number", "Policy number", "text"),
    ("insured_name", "Insured name", "text"),
    ("carrier_name", "Carrier", "text"),
    ("underwriter_name", "Underwriter", "text"),
    ("effective_date", "Effective date", "date"),
    ("expiration_date", "Expiration date", "date"),
)
GOLDEN_VEHICLE_FIELDS = ("vin", "year", "make", "model")
GOLDEN_OUTCOMES = ("PASS", "REVIEW", "BLOCK")
SECTION_LISTED, SECTION_NONE = "listed", "none"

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


def _intake_meta(intake: CorpusIntake) -> dict[str, Any]:
    return {
        "carrier": intake.carrier,
        "document_type": intake.document_type,
        "policy_type": intake.policy_type,
        "compare_mode": intake.compare_mode,
        "state": intake.state,
        "covers_variants": list(intake.covers_variants),
        "known_issues": list(intake.known_issues),
    }


def build_golden_meta(
    intake: CorpusIntake,
    extracted: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    payload = extracted or {}
    fingerprint = payload.get("variant_fingerprint") or payload.get("layout_fingerprint") or ""
    return {**_intake_meta(intake), "layout_fingerprint": fingerprint}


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
    source = dict(edited if edited is not None else extracted)
    if is_labelled_golden(source):
        return {**source, "_meta": {**source["_meta"], **_intake_meta(intake)}}
    source["_meta"] = build_golden_meta(intake, extracted)
    return source


def label_from_form(items: list[tuple[str, str]], *, complete: bool = True) -> dict[str, Any]:
    """Turn the review form into a golden: what the person read, and nothing else.

    ``complete`` refuses a form with a section nobody checked. Without it, the
    unchecked sections stay out of ``sections`` and are not scored.
    """
    form = dict(items)
    errors: list[FieldError] = []
    sections: dict[str, str] = {}

    policy = {name: form.get(name, "").strip() for name, _label, _type in GOLDEN_POLICY_FIELDS}
    for name, value in policy.items():
        if len(value) > 500:
            errors.append(FieldError(name, "Limit is 500 characters."))
        if value and name.endswith("_date"):
            try:
                date.fromisoformat(value)
            except ValueError:
                errors.append(FieldError(name, "Enter a date."))
    if form.get("section_policy") == SECTION_LISTED:
        sections["policy"] = SECTION_LISTED
    elif complete:
        errors.append(FieldError("policy", "Confirm the policy details against the PDF."))

    vehicles = parse_vehicle_rows(items)
    coverages = parse_coverage_rows(
        items,
        eligible_vins=eligible_coverage_vins(row["vin"] for row in vehicles.normalized),
        as_printed=True,
    )
    for name, parsed in (("vehicles", vehicles), ("coverages", coverages)):
        if parsed.collection_error:
            errors.append(FieldError(name, parsed.collection_error))
        errors.extend(
            FieldError(f"{name}.{index + 1}.{field}", message)
            for index, row in sorted(parsed.errors.items())
            for field, message in row.items()
        )
        answer = form.get(f"section_{name}")
        if answer == SECTION_LISTED and not parsed.drafts:
            errors.append(FieldError(name, "Add what the PDF lists, or choose None on document."))
        elif answer == SECTION_NONE and parsed.drafts:
            errors.append(FieldError(name, "Remove the rows, or choose All listed."))
        elif answer in {SECTION_LISTED, SECTION_NONE}:
            sections[name] = answer
        elif complete:
            errors.append(FieldError(name, "Say whether the PDF lists any."))

    outcome = form.get("expected_disposition", "")
    if outcome not in GOLDEN_OUTCOMES and (complete or outcome):
        errors.append(FieldError("expected_disposition", "Choose the expected outcome."))
    if errors:
        raise ApplicationValidationError(
            "Finish the golden before saving." if complete else "Correct the fields below.",
            field_errors=tuple(errors),
        )
    return {
        "_meta": {
            "schema_version": LABELLED_SCHEMA_VERSION,
            "sections": sections,
            "expected_disposition": outcome,
        },
        "policy": policy,
        "vehicles": [
            {field: row[field] for field in GOLDEN_VEHICLE_FIELDS} for row in vehicles.normalized
        ],
        "coverages": [_golden_coverage(row) for row in coverages.normalized],
    }


def _golden_coverage(row: Mapping[str, Any]) -> dict[str, Any]:
    golden = {
        "coverage_code": row["coverage_code"],
        "vehicle_vin": row["vehicle_vin"],
        "limits": {name: value for name, value in row["limits"].items() if value is not None},
        "deductible": row["deductible"],
    }
    if row["limit_descriptor"]:
        golden["limit_descriptor"] = row["limit_descriptor"]
    return golden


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


def saved_corpus_file(request, summary, kind: str, *, env=None) -> bytes:
    """Read only the private fixture tied to this authorized job, including suffixes."""
    intake = intake_from_corpus_metadata(request.get("corpus") or {})
    if intake.tier != "private" or not summary.get("corpus_saved"):
        raise ApplicationValidationError("This private corpus case is unavailable.")
    destination = build_corpus_destination(
        intake, exact_slug=corpus_slug_from_summary(summary, intake), env=env
    )
    path, checksum = {
        "pdf": (destination.pdf_path, request.get("document_sha256")),
        "extracted": (destination.extracted_path, summary.get("corpus_extracted_sha256")),
        "golden": (destination.golden_path, summary.get("corpus_golden_sha256")),
    }[kind]
    try:
        if path.is_symlink() or not path.is_file():
            raise ValueError
        content = path.read_bytes()
        if checksum:
            if hashlib.sha256(content).hexdigest() != checksum:
                raise ValueError
        elif kind != "pdf":
            # Older jobs predate JSON checksums. Bind them to their original PDF.
            saved_corpus_file(request, summary, "pdf", env=env)
        else:
            raise ValueError
        return content
    except (ValueError, OSError):
        raise ApplicationValidationError(
            "The saved corpus files are missing or changed. Check the private folder before continuing."
        ) from None


def saved_corpus_payloads(request, summary, *, env=None) -> tuple[dict, dict]:
    try:
        extracted = json.loads(saved_corpus_file(request, summary, "extracted", env=env))
        golden = json.loads(saved_corpus_file(request, summary, "golden", env=env))
        if (
            not isinstance(extracted, dict)
            or not isinstance(golden, dict)
            or not isinstance(golden.get("_meta"), dict)
        ):
            raise TypeError
        return extracted, golden
    except (TypeError, ValueError):
        raise ApplicationValidationError("The saved corpus JSON could not be read.") from None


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
    golden_only: bool = False,
) -> CorpusDestination:
    if golden_only and (not replace or not exact_slug):
        raise ApplicationValidationError("A saved corpus case is required for a golden update.")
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
    expected_payload = build_expected_payload(intake, extracted=extracted, edited=edited)
    if is_labelled_golden(expected_payload):
        expected_payload["_meta"]["source_sha256"] = hashlib.sha256(pdf_bytes).hexdigest()
    contents = [(destination.golden_path, _validated_json_bytes(expected_payload))]
    if not golden_only:
        contents.extend(
            [
                (destination.pdf_path, bytes(pdf_bytes)),
                (
                    destination.extracted_path,
                    _validated_json_bytes(build_extracted_payload(extracted)),
                ),
                (
                    destination.manifest_stub_path,
                    _validated_json_bytes(build_manifest_stub(intake, destination)),
                ),
            ]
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


def compare_corpus_payloads(
    extracted: Mapping[str, Any],
    expected: Mapping[str, Any],
    *,
    carrier: str,
):
    from core.extraction_canonical import canonicalize_extraction_payload
    from core.extraction_compare import carrier_compare_config, compare_extraction_details

    return compare_extraction_details(
        canonicalize_extraction_payload(dict(extracted)),
        canonicalize_extraction_payload(dict(expected)),
        carrier_config=carrier_compare_config(carrier),
    )
