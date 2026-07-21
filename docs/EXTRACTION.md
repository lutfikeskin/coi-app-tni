# Extraction Pipeline Architecture

Mandatory agent constraints: [`AGENTS.md`](../AGENTS.md). Extraction change-impact guidance: [`CHANGE_IMPACT.md`](CHANGE_IMPACT.md). Verification commands: [`TESTING.md`](TESTING.md).

This document describes the decomposed extraction pipeline under `modules/extraction/`. Behavior, prompts, and schemas are unchanged from the one-shot Gemini architecture; structure and service boundaries were refactored in 2026-06 with a polish pass that collapsed telemetry exits and centralized routing.

## Public API

| Entry | Use when |
|-------|----------|
| `core.extraction_service.ExtractionService.process_pdf` | Streamlit UI and integration callers with an injected SQLAlchemy session |
| `modules.extraction.process_pdf` | Tests, scripts, and backward-compatible callers (creates a short-lived session when none is passed) |

`ExtractionService` is intentionally thin: it forwards to `process_pdf` with an injected session so Streamlit, FastAPI routes, and background workers share one boundary without duplicating orchestration logic.

Both return `(data, usage_metadata, error_message)`.

## Phase flow

```text
process_pdf / ExtractionService
  └─ GeminiExtractionPipeline.run()
       1. Validate user_policy_type
       2. Local JSON cache lookup → extraction_outcomes.cache_hit_outcome
       3. Gemini file upload + context cache reuse/create
       4. document_routing.resolve_routing()  ← hints inside; optional classify_policy
       5. Non-extractable early exit → extraction_outcomes.non_extractable_outcome
       6. extraction_hints.build_carrier_context()
       7. extraction_invoke.invoke_extraction()  ← EXTRACTION_DISPATCH table
       8. parse_json_response + extraction_postprocess.apply_parsed_extraction()
       9. assemble_extraction_result (or endorsement shape)
      10. Local cache save + extraction_outcomes.success_outcome
```

## Classification layers

Three complementary layers (not redundant replacements):

1. **Regex pre-pass** (`document_routing.infer_document_type_hint`, `infer_policy_type_hint`) — uses cached `PdfProcessor.early_page_text()`; skips the LLM classifier when both hints are confident.
2. **Optional LLM classifier** (`document_routing.classify_policy`) — lightweight routing model when hints are insufficient.
3. **Extraction-time refinement** — the one-shot extraction prompt emits a `classification` block; `apply_parsed_extraction` merges it with user-pinned types.

Taxonomy routing uses `core.document_taxonomy.DOCUMENT_TYPES` → `extraction_goal` (`full_policy`, `coi_summary`, `endorsement_summary`). Declarations, renewal declarations, applications, and unknown policy-like documents use `full_policy`; certificates and memorandums use `coi_summary`; endorsements use `endorsement_summary`; quotes are skipped. Use `effective_extraction_goal(decision)` for the canonical goal string on extractable paths.

## Module responsibilities

| Module | Role |
|--------|------|
| `pipeline.py` | Thin orchestration (~280 lines): cache lifecycle, run phases, variant tracking |
| `document_routing.py` | Hints, `classify_policy`, `resolve_routing`, `RoutingDecision` |
| `extraction_hints.py` | Carrier match + unreliable-field context for prompts |
| `extraction_outcomes.py` | Telemetry-backed exit paths (`cache_hit`, parse error, success, etc.) |
| `extraction_invoke.py` | `EXTRACTION_DISPATCH` map + unified LLM dispatch |
| `extraction_postprocess.py` | Post-parse normalization and `ExtractionContext` population |
| `extraction_response.py` | JSON parse, COI/endorsement shaping |
| `extraction_assembly.py` | Ontology validation, vehicle refinement, coverage backfill, canonical limit display |
| `gemini_transport.py` | File upload, context cache, budgeted `generate_content` |
| `pdf_ops.py` | PDF I/O; `early_page_text()` caches pages 0–1 text |
| `coverage_signal_audit.py` | Warning-only local text audit for likely missed coverage rows |
| `coverage_text_candidates.py` | Conservative local text repairs for explicit, ontology-valid coverage rows |
| `extraction_local_cache.py` | Disk JSON cache + Gemini cache metadata index |
| `cache_version.py` | Auto-derived cache version from prompt, schema, and assembly hash |
| `core/coverage_extraction_vocabulary.py` | Ontology-adjacent prompt aliases and deterministic audit patterns |
| `core/extraction_canonical.py` | VIN bind + canonical payload helper shared with accuracy tests |
| `core/extraction_compare.py` | Golden vs extraction comparator (`structured` / `flat` modes) |
| `prompts.py` / `schemas.py` | Declarative LLM contracts (do not change casually) |

## Session injection

`GeminiExtractionPipeline` requires a caller-provided SQLAlchemy session for usage logging and telemetry. The Streamlit app passes `get_session(st.session_state.db_engine)` via `ExtractionService`. Parallel batch workers each open and close their own session against the shared cached engine.

## Durable run and review provenance

Every extraction attempt now creates an `ExtractionRun` before cache lookup. The run follows the PDF SHA-256 through validation, cache lookup, Gemini context, routing, invocation, parsing, post-processing, assembly, cache save, and final outcome. It stores model/contract identity, token/cost/latency metadata, bounded step statuses, and eventual policy/document links. It never stores PDF bytes, raw model text, policy numbers, VINs, or names in operational telemetry.

The reviewed document record is the durable location for sensitive extraction provenance. `ExtractedField` rows retain raw extraction value, saved value, correction flag, producing run, and conservative page evidence. Evidence comes from deterministic local-text matching or existing deterministic repair records only; no evidence is invented and no second model call is made.

Only a canonical difference between the original extraction and the reviewed save is a verified correction. Field comparison normalizes whitespace, dates, and display-only liability suffixes; coverage comparison normalizes integer limits and ignores row ordering. The system does not treat model confidence or an unchanged save as truth, and it never changes prompts from runtime carrier-profile files. `ExtractionQualityService` groups correction deltas by carrier, document type, policy type, contract version, field, and deterministic repair source.

## Canonical limits contract

When `coverages[]` is non-empty (full-policy extractions), **structured coverage rows are the single source of truth** for limit amounts and structures (`limit_structure`: csl, split, per_occurrence, deductible_only). Integer limits live under each row's `limits` object.

At the end of `assemble_extraction_result()`:

1. Coverage backfill may synthesize missing rows from flat LLM fields.
2. `bind_single_vehicle_coverage_vins()` attaches the sole vehicle VIN to physical-damage rows when unambiguous.
3. `apply_derived_limit_display()` overwrites flat `policy.*` limit strings and `has_*` flags from `core/policy_limits.py` (`resolve_limits_from_coverages` → `format_policy_limits`).

COI summaries (`policy_data_source: coi_summary`) with empty `coverages[]` keep LLM flat fields; per-policy backfill happens on save via `reconcile_flat_limits_into_coverages()`.

UI, COI, and accuracy tests should resolve limits through the same path (`canonicalize_extraction_payload()` for tests).

## Ontology-driven prompt vocabulary and coverage audit

Coverage wording for extraction lives in `core/coverage_extraction_vocabulary.py`, keyed by canonical `coverage_code`. This file is adjacent to `core/coverage_ontology.py`: ontology validation remains the source of truth for allowed codes, families, limit structures, and limit fields; the vocabulary only supplies compact aliases and deterministic text patterns.

`CARGO_REEFER` (Reefer Breakdown) is a cargo-family registry code with vocabulary aliases/audit patterns only—no dedicated prompt block. Flat Motor Truck Cargo display (`cargo_limit` / `has_cargo`) resolves from `CARGO_LEGAL_LIAB` alone via `summarize_cargo()`; Reefer uses separate `reefer_limit` / `has_reefer` slots from `summarize_reefer()` so the two never merge.

GEICO-style memoranda (`policy_data_source: coi_summary`) also run deterministic local-text repairs after Gemini:

- `gl_flat_limits.py` normalizes collapsed headers (`INCLSchedule`, `LIABILITYEach`) so Motor Truck GL aggregates parse.
- `memo_cargo_reefer.py` fills `cargo_*` and `reefer_*` from `With Refrigeration` slash pairs.
- `memo_physical_damage.py` maps ACTIVE VEHICLES Comp/Coll stanzas onto VIN-scoped `COMP`/`COLL` rows (modal deductible becomes policy flat Comp/Coll).

After those repairs, `extraction_assembly` re-runs `enrich_coverage_from_registry` on every `coverages[]` row so memo-backfilled COMP/COLL get `display_name` (Process Policies Coverages tab no longer shows "None").

**Single-policy `coi_summary` synthesize:** When `coi_summary.policies` has 0–1 rows (typical memorandum), assembly also runs `synthesize_missing_coverages` from flat `policy.*` so review shows Auto/Cargo/Reefer/GL/Med Pay rows that save would persist. Multi-policy certificates (2+ policy rows) still skip shared synthesize — per-policy save backfill owns that path.

Save-time `coverage_backfill` synthesizes `CARGO_REEFER` from flat `reefer_limit`/`reefer_deductible` the same way cargo maps to `CARGO_LEGAL_LIAB`.

`coverage_registry_minify.py` includes short aliases under the minified registry key `a`, filtered to the current policy type. Full-policy prompts should refer to the registry aliases instead of hard-coding long wording lists in `prompts.py`.

For full-policy extractions, `GeminiExtractionPipeline` collects local PDF text signals with `PdfProcessor.extract_text()` after routing determines the scoped policy type. After Gemini output is assembled and canonicalized, `coverage_signal_audit.py` compares those signals to final `coverages[]`. Any mismatch is written to `extraction_audit.coverage_signal_audit` as warnings only. The audit never creates coverage rows, never blocks saves, and never triggers a second Gemini call.

`coverage_text_candidates.py` is a stricter deterministic repair layer used during full-policy assembly. It parses explicit local PDF text for high-confidence cases such as UM/UIM CSL rows, sole-vehicle COMP/COLL deductibles, and rental per-day limits. Candidate rows must validate through `core.coverage_ontology.validate_coverage()` before they are appended or used to replace an incorrect limit. All candidate decisions are recorded under `extraction_audit.coverage_text_candidates`.

`gl_flat_limits.py` repairs explicit Commercial General Liability section limits from local PDF text via `extract_general_liability_flat_limits()` and applies them through `apply_gl_flat_repairs()`. The apply step owns extraction, audit recording, COI row matching, and legacy alias derivation (`core/policy_limits.derive_legacy_gl_flat_fields`). It populates canonical flat `policy.gl_*` fields (occurrence, general aggregate, products/completed-ops aggregate) for full-policy outputs and for COI/memorandum summaries. Full-policy outputs then let `coverage_backfill.py` synthesize `coverages[]` immediately. Single-policy COI/memorandum summaries also synthesize after repairs (see above); multi-policy COI summaries still keep shared `coverages[]` empty at assembly and copy repaired GL fields into the matching `coi_summary.policies[].limits` row (match by `policy_number`, or single-row fallback); when 2+ policy rows cannot be matched, all GL writes are skipped and an auditable skip event is recorded (`reason: ambiguous_policy_rows`). The per-policy save flow later backfills canonical coverage rows after the summary is split by policy number. Policy update diff preview compares derived flat limit fields from `coverages[]` on both the existing policy and incoming normalized extraction (`core/policy_limits.build_limit_field_diff_changes`, `core/history_service.py`).

Audit entries land in `extraction_audit.general_liability_text_limits`. Successful field repairs use `{field, page_index, matched_text}`; COI routing skips use `{field: "coi_summary_policy_limits", status, reason, policy_row_count}`. LLM schema flat `general_liability_limit` remains a fallback; aggregate limits are intentionally owned by text repair + backfill rather than the Gemini declarations schema.

Slash-limit strings such as `$500,000/$1,000,000` are parsed once in `core/coverage_normalization.parse_slash_limits()`; `coerce_limit_int()` rejects them rather than coercing the left side only.

## Cache versioning

Local extraction cache keys include `CACHE_VERSION` from `cache_version.py`, derived from all prompt and schema variants **plus** a hash of routing/orchestration/assembly/normalization/audit modules (`pipeline.py`, `document_routing.py`, `extraction_assembly.py`, `coverage_registry_minify.py`, `coverage_signal_audit.py`, `coverage_text_candidates.py`, `gl_flat_limits.py`, `memo_cargo_reefer.py`, `memo_physical_damage.py`, `coverage_backfill.py`, `core/coverage_extraction_vocabulary.py`, `core/coverage_normalization.py`, `core/policy_limits.py`, `core/extraction_canonical.py`). Changing prompts, schemas, prompt vocabulary, routing, or post-assembly canonicalization invalidates cached results automatically.

The cache contract also includes the explicit extraction contract version, routing/extraction model IDs, generation thinking budget, and tracked static `data/carrier_hints.json` digest. Runtime confidence profiles are not prompt input. Cache JSON and Gemini-cache metadata index writes are atomic and lock-protected.

## Product profiles and evaluation

`modules/extraction/product_profiles.py` registers the certified `personal_auto` and `commercial_auto` extraction profiles. A future product must supply a response schema, compact coverage registry, prompt scope, deterministic validation/enrichment hook, and fixture requirements before it is certified. Shared COI, memorandum, and endorsement routing remains common orchestration.

Sanitized live fixtures are declared in `tests/accuracy_manifest.json`; each declaration names its PDF, golden JSON, carrier, document type, policy type, scanned status, and compare mode. The no-provider readiness check verifies that both files exist and that manifest dimensions match golden `_meta`. Protected real-layout holdouts are supplied through `EXTRACTION_PRIVATE_ACCURACY_ROOT` and never committed. Default tests never invoke Gemini. Provider-backed evaluation is intentionally scheduled/nightly or release-only and uses `EXTRACTION_DAILY_BUDGET` as its shared cost ceiling. The current manifest is readiness scaffolding, not a release corpus: all five declared sanitized pairs are present, but release readiness requires forty unique, valid sanitized fixtures and twenty-five mounted private holdouts. Release-tier execution runs the complete available set by default and reports an incomplete run as non-gating.

Evaluation reports read token totals, latency, cost, contract version, model IDs, and config fingerprint from the durable `ExtractionRun`, so a routing classifier and the final extraction are counted together rather than reporting only the last Gemini call. Source-safe reports retain field names and result categories, never expected or extracted values. They include per-field correctness, document accuracy, canonical coverage precision/recall, and carrier/document/product/scanned cohort rollups. The latest JSON/Markdown and timestamped fingerprint-keyed history are written under ignored `artifacts/`; `ACCURACY_BASELINE_REPORT` selects an explicit comparison baseline and `ACCURACY_OUTPUT_DIR` redirects report output for CI or local smoke runs. Select the evaluation tier with `ACCURACY_TIER` (`sanitized` default, `private`, or `release`); optional `ACCURACY_MAX_CASES` caps case count (release defaults to the full available set). Report JSON uses `schema_version: 2`.

## Verification

```bash
pytest tests/ -v --ignore=tests/test_accuracy.py
pytest tests/test_document_routing.py tests/test_extraction_invoke.py tests/test_pdf_ops.py tests/test_pipeline_parse_error.py -v
```

Optional live accuracy: `pytest tests/test_accuracy.py` with `GEMINI_API_KEY` set.

Set `ACCURACY_FORCE_REFRESH=1` when authoring or re-baselining goldens to bypass the local extraction cache.

**Accuracy compare modes** (golden `_meta`):

| Mode | When | Compares |
|------|------|----------|
| `structured` | Full-policy fixtures with `coverages[]` (default when coverages present) | Canonicalized payloads: derived flat limits + strict integer coverage rows; `_meta.required_coverages`, `optional_coverages`, `identity_required`; undeclared extracted coverage rows are tracked as non-critical false positives for precision |
| `flat` | COI/memorandum fixtures (may still include VIN-scoped COMP/COLL rows) | Flat `policy.*` limit strings and metadata; declared coverage rows are compared when present, but the set is not assumed exhaustive and extra rows are not counted as false positives |

Both sides are passed through `canonicalize_extraction_payload()` before compare.

**Live pairs under `tests/data/` (verified 2026-07-19):** Progressive commercial-auto declarations (`commercial_auto_standard`, `commercial_auto_variant_a`); GEICO COI (`coi_standard`); generic COI seed; GEICO memorandum (`geico/memorandum/kimpho_inc_memo`) locking cargo/reefer/GL flats and VIN-scoped Comp/Coll. All five manifest-declared PDF/JSON pairs are present. Geico carrier critical fields in `tests/accuracy_config.py` include `reefer_*`, `cargo_deductible`, and `gl_*` aggregates.

**Accuracy status (2026-07-09):** Live `pytest tests/test_accuracy.py -k "kimpho or coi_standard or coi_generic"` — **3 passed** (Kimpho memo + both COI goldens) under expanded geico critical fields. Progressive `commercial_auto_*` historically fail on coverage recall (UM/UIM/PD, rental limit); see `docs/HANDOFF_2026-06.md` §2026-06-29 triage.

**Hardening smoke (2026-07-09):** The evaluation harness passed one current sanitized COI fixture through provider routing and extraction with 3,675 total tokens, $0.002 estimated cost, and 18.1 s duration. This confirms durable run accounting; it is not a release-quality baseline because the approved corpus remains 5 / 40 fixtures.

## Re-extraction review semantics

An exact existing-policy match is compared after deterministic normalization of scalar fields and all persisted collections. Review-editor missing values (`None`, `NaN`, `<NA>`, and textual `nan`/`null`) are absent values, never VINs, limits, or deductibles. Re-uploading a canonically unchanged document shows **No changes detected**, disables both update actions, does not replace collections, and does not create a `PolicyHistory` version, transaction, document, or extracted-field snapshot.

HTML date inputs are normalized from MM/DD/YYYY display strings to ISO `YYYY-MM-DD` for `<input type="date">`; unparseable values fall back to text inputs (`core/application/extraction_review.py`). Saving a review that updates an existing policy with a non-empty diff requires an explicit `confirm_existing_update=True` server flag (`core/application/extraction_jobs.py` / review save path); omitting it returns a validation error.

The durable extraction run remains traceable: an unchanged review links its `ExtractionRun` to the matched policy and to an already-existing same-SHA document when one exists. The link emits bounded `extraction.noop_matched` audit and `extraction_noop_matched` telemetry events once per run and policy. It stores no policy values, VINs, names, snippets, or PDF bytes in telemetry.

Collection comparison uses a multiset so repeated rows remain distinct. A coverage with exactly one saved and one incoming shared identity `(coverage_code, vehicle_vin)` is displayed as one paired before/after modification when a deductible or limit changes. Duplicate identities stay as explicit additions/removals rather than being guessed. Static registry metadata such as `limit_structure` is rehydrated when deriving flat display values from ORM coverage rows, so structured coverage authority does not create a phantom flat-limit diff.
