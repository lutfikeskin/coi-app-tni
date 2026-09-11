# Extraction Pipeline

Mandatory agent constraints: [`AGENTS.md`](../AGENTS.md). Focused verification: [`DEVELOPMENT.md`](DEVELOPMENT.md).

This document states durable extraction invariants. Prompts, schemas, routing, and post-processing behavior live in `modules/extraction/` and `core/extraction_contract.py`; verify current code and tests before changing behavior.

## Architecture

The one-shot `ExtractionPipeline` orchestrates PDF extraction through an injected provider-neutral contract. The production entry point composes the Gemini adapter; SDK types stay inside that adapter. Callers use `ExtractionService.process_pdf` (injected session) or `modules.extraction.process_pdf` (tests/scripts). Both return `(data, usage_metadata, error_message)`.

High-level flow:

```text
validate → local cache → provider document/context → routing/classification
  → invoke extraction → parse/postprocess → assemble/canonicalize → cache save
```

The separate `feat/identifier-protection-before-gemini` experiment adds
identifier protection after a cache miss and before upload. It replaces policy
numbers, VINs, driver license numbers, and SSNs with tokens and restores responses
locally. This implementation is not included in `main`. Developer runbook:
[`IDENTIFIER_PROTECTION.md`](IDENTIFIER_PROTECTION.md).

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

Legacy local-text repairs run through one explicit, route-gated compatibility stage. The stage receives the effective policy type, document type, and data source; it does not select authority from carrier names or model confidence.

The retained dispositions are bounded:

- General coverage candidates remain limited to full-policy Commercial/Personal Auto routes. They add missing UM/UIM and physical-damage facts, and may replace Rental only when an explicit per-day amount and matching maximum establish the existing limit as the detected maximum. Alternative candidates are audit-only.
- GL text limits remain fill-only for supported commercial products on extractable policy/COI routes. COI writes require a unique policy-number match or a sole policy row.
- Cargo/reefer and memorandum physical-damage repairs run only for `commercial_auto + memorandum + coi_summary`; ambiguous multi-policy summaries skip all scalar and row writes.
- NHTSA is not an extraction-assembly authority. Assembly uses local VIN normalization, WMI/keyword classification, and bounded extracted GVW; the standalone NHTSA utility remains available to non-assembly workflows.

Every provider, synthesized, candidate, and memo coverage row is checked against the existing ontology/product rules before final output. Invalid derived or repaired rows are rejected with bounded audit reasons; validators do not invent replacement values. The compatibility stage never triggers a second Gemini call and does not widen M11 verifier eligibility or activate M12 `TARGETED` extraction. Audit entries record repair decisions without adding sensitive document content to logs or telemetry.

Slash-limit strings such as `$500,000/$1,000,000` are parsed once; coercion must not silently take only the left side.

## Provenance and quality

Every extraction attempt creates an `ExtractionRun` before cache lookup. Runs store contract/model identity, token/cost/latency metadata, bounded step statuses, and eventual policy/document links—not PDF bytes, raw model text, policy numbers, VINs, or names.

`ExtractedField` rows retain raw extraction value, saved value, correction flag, producing run, and conservative page evidence from deterministic local-text matching or existing repair records only. Durable extraction jobs also retain only bounded system disposition, priority, and reason-code metadata; raw validation messages and findings stay in the private result artifact.

Only a canonical difference between original extraction and reviewed save is a verified correction. Model confidence and unchanged saves are not verified ground truth. `ExtractionQualityService` groups correction deltas by carrier, document type, policy type, contract version, field, and deterministic repair source. The system never changes prompts from runtime carrier-profile files.

## Duplicate re-extraction

An exact existing-policy match compares normalized scalar fields and persisted collections. Re-uploading a canonically unchanged document shows **No changes detected**, disables update actions, and links the existing `ExtractionRun` only—no new `PolicyHistory`, `Document`, or `ExtractedField` row.

The durable run links to the matched policy and existing same-SHA document when present. It emits bounded `extraction.noop_matched` audit/telemetry once per run and policy, with no policy values or document content in telemetry.

Saving a review that updates an existing policy with a non-empty diff requires explicit server confirmation (`confirm_existing_update=True`).

## Cache versioning

Local extraction cache keys include an auto-derived `CACHE_VERSION` from prompts, schemas, assembly/routing/postprocess behavior, and Commercial Auto product-module inputs. Changing prompts, schemas, vocabulary, routing, canonicalization, or that module authority invalidates cached results. Runtime confidence profiles are not prompt input. Cache writes are atomic and lock-protected.

## Privacy and evaluation

Operational telemetry and evaluation reports must not store or emit expected/extracted field values, document text, or customer identifiers. Provider-backed accuracy evaluation is optional and budget-gated; fixture manifests and compare modes are defined in `tests/accuracy_manifest.json`, `tests/accuracy_config.py`, and accuracy tests—not narrated here.

## Product modules

Commercial Auto is the reference product module at `modules/extraction/products/commercial_auto/`. It owns the composed full-policy schema, full-policy prompt scope, supported document routing metadata and text hints, allowed coverage-family constraint, compact registry access, and existing evaluation requirements. `modules/extraction/product_profiles.py` exposes `COMMERCIAL_AUTO_PROFILE` through the existing `ExtractionProductProfile` seam. Shared classification, document taxonomy, COI and endorsement contracts, normalization, repairs, assembly, and registry machinery stay shared. Compatibility builders such as `build_complete_policy_schema('commercial_auto')` and `POLICY_TYPE_CONSTRAINTS['commercial_auto']` alias the module. They do not keep a second copy.

Routing resolves Commercial Auto through the effective `(product_type, document_type)` pair for every currently extractable goal. User-selected product remains the strongest signal. Document type stays separate. Classifier disagreement stays recorded. One-argument `get_product_profile` remains compatible. `validate_and_enrich` remains a no-op for the legacy assembly hook; the product profile also exposes provider-free deterministic M9 validators. M10 derives a separate `PASS` / `REVIEW` / `BLOCK` system disposition from extractability and bounded validation metadata. Model confidence remains historical display metadata and is not review authority.

An authorized M7 live-comparison gate completed against the refreshed schema-4 Commercial Auto baseline and its five sanitized fixtures. It preserved quality parity, stayed within its approved cost cap, and recorded separate cold and warm latency decisions below the baseline. This finite corpus remains bounded, not a universal accuracy claim, and does not establish release readiness; private holdouts remain required.

M9 emits deterministic validation findings and bounded summaries. M10 derives `PASS` / `REVIEW` / `BLOCK` from those summaries and extractability, persists only bounded disposition metadata on durable job summaries, and exposes safe reason codes in review. Missing or malformed validation metadata conservatively requires review. Model confidence remains historical metadata and cannot filter, reorder, or authorize saves. M11 may add at most one targeted verification pass; there is no repeated verifier loop.

## Evidence

| Concern | Authority |
|---------|-----------|
| Identifier protection experiment | [`IDENTIFIER_PROTECTION.md`](IDENTIFIER_PROTECTION.md); implementation and tests exist only on `feat/identifier-protection-before-gemini` |
| Prompts and response schemas | `modules/extraction/prompts.py`, `schemas.py`; Commercial Auto full-policy schema/scope in `modules/extraction/products/commercial_auto/` |
| Routing and dispatch | `modules/extraction/document_routing.py`, `extraction_invoke.py`, `product_profiles.py` |
| Canonical assembly | `modules/extraction/extraction_assembly.py`, `core/extraction_canonical.py` |
| Coverage ontology | `core/coverage_ontology.py`, `core/coverage_extraction_vocabulary.py`; Commercial Auto allowed families in `modules/extraction/products/commercial_auto/ontology.py` |
| Contract and models | `core/extraction_contract.py` |
| Accuracy fixtures and compare | `tests/test_accuracy.py`, `tests/accuracy_manifest.json` |
