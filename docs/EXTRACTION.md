# Extraction Pipeline

Mandatory agent constraints: [`AGENTS.md`](../AGENTS.md). Focused verification: [`DEVELOPMENT.md`](DEVELOPMENT.md).

This document states durable extraction invariants. Prompts, schemas, routing, and post-processing behavior live in `modules/extraction/` and `core/extraction_contract.py`; verify current code and tests before changing behavior.

## Architecture

The current one-shot `GeminiExtractionPipeline` orchestrates PDF extraction. Global prompts and schemas, deterministic local-text repairs, and one-shot Gemini invocation are present-state behavior, not the target architecture. Callers use `ExtractionService.process_pdf` (injected session) or `modules.extraction.process_pdf` (tests/scripts). Both return `(data, usage_metadata, error_message)`.

High-level flow:

```text
validate → local cache → Gemini upload/context → routing/classification
  → invoke extraction → parse/postprocess → assemble/canonicalize → cache save
```

Routing/extraction model selection and cache fingerprinting are owned by `core/extraction_contract.py`; do not duplicate that logic elsewhere.

## Classification

Three complementary layers:

1. **Regex pre-pass** — cached early-page text hints for document and policy type.
2. **Optional LLM classifier** — lightweight routing when hints are insufficient.
3. **Extraction-time refinement** — one-shot extraction emits a `classification` block merged with user-pinned types.

Taxonomy maps document types to extraction goals (`full_policy`, `coi_summary`, `endorsement_summary`). Application documents use `full_policy` and are bound evidence: reviewed saves are Active, same as declaration pages. Quotes and non-extractable documents exit early. Use `effective_extraction_goal(decision)` for the canonical goal on extractable paths.

## Null preservation and extraction truth

Extract only what the source document contains. Missing values stay null/empty; never invent data.

When `coverages[]` is non-empty, **structured coverage rows are authoritative** for limit amounts and `limit_structure` (csl, split, per_occurrence, deductible_only). Integer limits live under each row's `limits` object. Flat `policy.*` limit strings and `has_*` flags are derived views from `core/policy_limits.py`; do not compare or golden raw LLM limit strings independently.

COI summaries with empty `coverages[]` keep LLM flat fields; per-policy backfill happens on save. UI, COI, and accuracy tests should resolve limits through the same canonical path (`canonicalize_extraction_payload()`).

Do not change coverage-ontology validation unless the task explicitly requires an ontology change; update its tests and this document when doing so.

## Deterministic repairs and audit

Local-text repairs and coverage audits are deterministic, ontology-validated, and warning-only where documented. In this present-state repair path they never invent evidence, never block saves, and never trigger a second Gemini call. That second-call restriction applies to current deterministic repairs only. It does not describe the future targeted verifier. Audit entries record repair decisions without storing sensitive document content.

Slash-limit strings such as `$500,000/$1,000,000` are parsed once; coercion must not silently take only the left side.

## Provenance and quality

Every extraction attempt creates an `ExtractionRun` before cache lookup. Runs store contract/model identity, token/cost/latency metadata, bounded step statuses, and eventual policy/document links—not PDF bytes, raw model text, policy numbers, VINs, or names.

`ExtractedField` rows retain raw extraction value, saved value, correction flag, producing run, and conservative page evidence from deterministic local-text matching or existing repair records only.

Only a canonical difference between original extraction and reviewed save is a verified correction. Model confidence and unchanged saves are not verified ground truth. `ExtractionQualityService` groups correction deltas by carrier, document type, policy type, contract version, field, and deterministic repair source. The system never changes prompts from runtime carrier-profile files.

## Duplicate re-extraction

An exact existing-policy match compares normalized scalar fields and persisted collections. Re-uploading a canonically unchanged document shows **No changes detected**, disables update actions, and links the existing `ExtractionRun` only—no new `PolicyHistory`, `Document`, or `ExtractedField` row.

The durable run links to the matched policy and existing same-SHA document when present. It emits bounded `extraction.noop_matched` audit/telemetry once per run and policy, with no policy values or document content in telemetry.

Saving a review that updates an existing policy with a non-empty diff requires explicit server confirmation (`confirm_existing_update=True`).

## Cache versioning

Local extraction cache keys include an auto-derived `CACHE_VERSION` from prompts, schemas, and assembly/routing/postprocess behavior. Changing prompts, schemas, vocabulary, routing, or canonicalization invalidates cached results. Runtime confidence profiles are not prompt input. Cache writes are atomic and lock-protected.

## Privacy and evaluation

Operational telemetry and evaluation reports must not store or emit expected/extracted field values, document text, or customer identifiers. Provider-backed accuracy evaluation is optional and budget-gated; fixture manifests and compare modes are defined in `tests/accuracy_manifest.json`, `tests/accuracy_config.py`, and accuracy tests—not narrated here.

## Target architecture (not implemented)

The current pipeline has an initial product-profile seam in `modules/extraction/product_profiles.py`. Its `ExtractionProductProfile` contract has registered `personal_auto` and `commercial_auto` profiles. Those profiles obtain schemas from the global builders, and their validation/enrichment hook is a no-op. This seam is a starting point, not full product-module ownership or the integrated target architecture.

Later milestones will route by the effective `(product_type, document_type)` pair, keep product schema/prompt/validator concerns in product modules, emit deterministic validation findings, and derive `PASS`, `REVIEW`, or `BLOCK` from system signals rather than model self-confidence. After that validation, at most one bounded targeted verification pass may run, followed by one revalidation. There is no repeated verifier loop.

The current code does not implement full product-module ownership, structured `PASS` / `REVIEW` / `BLOCK` disposition, or a targeted verifier.

## Evidence

| Concern | Authority |
|---------|-----------|
| Prompts and response schemas | `modules/extraction/prompts.py`, `schemas.py` |
| Routing and dispatch | `modules/extraction/document_routing.py`, `extraction_invoke.py` |
| Canonical assembly | `modules/extraction/extraction_assembly.py`, `core/extraction_canonical.py` |
| Coverage ontology | `core/coverage_ontology.py`, `core/coverage_extraction_vocabulary.py` |
| Contract and models | `core/extraction_contract.py` |
| Accuracy fixtures and compare | `tests/test_accuracy.py`, `tests/accuracy_manifest.json` |
