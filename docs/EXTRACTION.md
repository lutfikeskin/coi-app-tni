# Extraction Pipeline

Mandatory agent constraints: [`AGENTS.md`](../AGENTS.md). Focused verification: [`DEVELOPMENT.md`](DEVELOPMENT.md).

This document states durable extraction invariants. Prompts, schemas, routing, and post-processing behavior live in `modules/extraction/` and `core/extraction_contract.py`; verify current code and tests before changing behavior.

## Architecture

The one-shot `GeminiExtractionPipeline` orchestrates PDF extraction. Callers use `ExtractionService.process_pdf` (injected session) or `modules.extraction.process_pdf` (tests/scripts). Both return `(data, usage_metadata, error_message)`.

High-level flow:

```text
validate → local cache → Gemini upload/context → routing/classification
  → invoke extraction → parse/postprocess → assemble/canonicalize → cache save
```

Routing/extraction model selection and cache fingerprinting are owned by `core/extraction_contract.py`; do not duplicate that logic elsewhere.

## Extraction plan shadow observation (M08a)

`EXTRACTION_PLAN_MODE` defaults to `disabled` and accepts only `disabled` or `shadow`. It is configured from the process environment or approved Streamlit secrets (never browser session state). It is independent of `CANDIDATE_GENERATION_MODE`: the plan observation does not select or skip field extractors in M08a.

When mode is `shadow` and the Gemini baseline returns a no-error tuple, `ExtractionService` builds one in-memory `ExtractionPlan` listing the nine registered deterministic extractor ids when `CANDIDATE_GENERATION_MODE=shadow` (otherwise an empty `extractor_ids` tuple), emits exactly one allowlisted `extraction_plan_shadow_observed` event (mode, extractor id count/ids, candidate-generation mode echo, zero provider/retry/cost), and never persists a plan, writes resolution columns, or changes the baseline tuple. Plan observation failures are contained.

**Shared document-core parse:** when `DOCUMENT_CORE_MODE=shadow` and/or `CANDIDATE_GENERATION_MODE=shadow` in the same `process_pdf`, runners receive a request-scoped shared `process=` callable so the underlying document-core processor runs at most once per source SHA-256 for that request. Plan observe itself does not require a parse.

## Document-core shadow observation

`DOCUMENT_CORE_MODE` defaults to `disabled`. In that mode `ExtractionService` calls only the existing Gemini baseline and emits no document-core telemetry. The only other accepted value is `shadow`, configured from the process environment or approved Streamlit secret; it is not a browser/session-state or user-facing control.

In `shadow` mode, `ExtractionService` first receives exactly one unchanged Gemini baseline result. Only a no-error baseline result triggers one in-memory local `process_document_core` observation (via the shared `process=` cache when other DI shadows run in the same request). That observation cannot call a provider or OCR, retry, persist, open a transaction, alter the returned `(data, usage_metadata, error_message)` tuple, create a canonical save, or expose its representation to callers.

The observation compares only the existing baseline-native PDF page count with the document-core page count. Field comparison is explicitly unavailable. It emits one best-effort `core.telemetry.log_event` record with a fixed aggregate allowlist: mode, status, timing, page-count comparison, processor identity/configuration fingerprint, zero provider calls, zero retries, and zero estimated cost. A processing failure emits only `document_core_processing_failed`, mode, status, and timing. It never emits document bytes/text, source hashes, filenames, geometry, IDs, policy data, provider payloads, correlation IDs, or exception details. Gemini remains the sole authoritative extraction baseline and rollback path.

The local PyMuPDF processor is deliberately bounded before it retains a representation: it accepts at most the existing upload gate's 25 MiB and 500 pages, then at most 1,000,000 native-text characters and 1,000,000 word-region-text characters per document (100,000 of each per page), 50,000 word regions (10,000 per page), and 10,000 blocks (2,000 per page). A limit or malformed-PDF failure is contained by the existing stable shadow failure event; it does not change the Gemini tuple or expose parser detail. The emitted configuration fingerprint is the processor's 64-hex SHA-256 of these processing settings, not a document hash. `core.telemetry.log_event` preserves only a syntactically valid value under the exact `configuration_fingerprint` metadata key; generic secret redaction still applies to all other hash-shaped fields and to invalid values.

**Future processor bake-off:** [Firecrawl pdf-inspector](https://github.com/firecrawl/pdf-inspector) is recorded as a deferred M08 evaluation candidate against this PyMuPDF adapter when the planner introduces fast/enriched routing. It is not wired today.

## Field candidate shadow skeletons (M06a / M07a / M07c / M07e / M07g / M07i / M07k / M07m / M07o)

The internal frozen scalar-field registry is the application-layer source of ordered orchestration metadata for the nine existing observers, persistence specs, and extraction-plan IDs. It binds existing behaviors rather than defining extraction or persistence semantics; public compatibility surfaces and named runner injection remain unchanged.

`CANDIDATE_GENERATION_MODE` and `SHADOW_FIELD_COMPARISON_MODE` each default to `disabled` and accept only `disabled` or `shadow`. They are configured from the process environment or approved Streamlit secrets (never browser session state).

When `CANDIDATE_GENERATION_MODE=shadow` and the Gemini baseline returns a no-error tuple, `ExtractionService` runs nine independently contained in-memory observations (each in its own try/except; any one failing never suppresses the others or the baseline tuple):

* `policy.policy_number` (M06a) — label-anchored candidates → validation → resolution → optional field comparison; event `policy_number_shadow_observed`
* `policy.effective_date` (M07a) — same shape for effective-date / eff-date labels and `%Y-%m-%d` / `%m/%d/%Y` value tokens; event `effective_date_shadow_observed`
* `policy.expiration_date` (M07c) — same shape for expiration-date / exp-date labels (bare `expiration` / bare `exp` are not labels) and the same two date formats; event `expiration_date_shadow_observed`
* `policy.insured_name` (M07e) — multi-token named-insured / insured-name labels (bare `insured` is not a label); stop before address/policy/carrier/date/DBA/`trading` tokens; event `insured_name_shadow_observed`
* `policy.carrier_name` (M07g) — multi-token carrier / carrier-name / insurance-carrier / insurer / insurance-company labels (bare `company` is not a label; underwriter labels are excluded); stop before underwriter/NAIC/policy/date/insured/form/VIN/address tokens; event `carrier_name_shadow_observed`
* `policy.underwriter_name` (M07i) — multi-token underwriter / underwritten-by labels (carrier/insurer/insurance-company labels are excluded; bare `company` is not a label; logo/header without underwriter labels is out of scope); stop before carrier/insurer/NAIC/policy/date/insured/form/VIN/address tokens (do not stop on `insurance` or `company`); event `underwriter_name_shadow_observed`
* `policy.naic_number` (M07k) — single adjacent token after `naic` / `naic #` / `naic no` / `naic num` / `naic number` (+ compacted forms); accept exact `\d{5}` only (leading zeros preserved); bare unlabeled digits and registry inference are out of scope; event `naic_number_shadow_observed`
* `endorsement.endorsement_form_number` (M07m / M07R-A) — 1–6 identifier-token span after `form` / `form #` / `form no` / `form number` (+ compacted forms); uppercase + whitespace collapse; bare unlabeled form IDs and `compliance.doc_endorsements[].form_id` are out of scope; cardinality `COLLECTION`; event `form_number_shadow_observed`
* `vehicles[].vin` (M07o / M07R-A) — single adjacent token after `vin` / `v.i.n.` / `vehicle identification` / `vehicle identification number` (+ compacted `vin` / `vin#` / `v.i.n.`); accept exact `[A-HJ-NPR-Z0-9]{17}` only (no check digit); bare unlabeled VINs and coverage `vehicle_vin` linkage are out of scope; cardinality `COLLECTION`; baseline comparison uses the first non-empty `vehicles[i].vin`; event `vin_shadow_observed`

Each observation uses local `process_document_core` (shared once per `process_pdf` when multiple DI shadows run; see M08a above), cannot persist, open a transaction, call a provider, alter the returned baseline tuple, or become canonical. Competing candidates are retained through resolution; evidence refs are geometry-only (`page=<n>;word=<reading_order>`).

**Cardinality (M07R-A):** `core/field_cardinality.py` registers `vehicles[].vin` and `endorsement.endorsement_form_number` as `COLLECTION`. For those fields, two or more distinct valid normalized values resolve as collection success: `reason_code=resolution.multiple_expected`, `selected=None`, shadow `resolution_status=multiple_expected` (not `conflicting_candidates`). The seven scalar shadow fields (`policy_number`, `effective_date`, `expiration_date`, `insured_name`, `carrier_name`, `underwriter_name`, `naic_number`) still emit legacy `conflicting_candidates` on multi-distinct values. Helper `resolve_distinct_normalized` reserves `resolution.conflicting_scalar` for SCALAR multi-distinct; production scalar resolvers are not renamed in M07R-A. Baseline field comparison remains scalar-first (first VIN / endorsement form number only).

`SHADOW_FIELD_COMPARISON_MODE=shadow` is effective only while candidate generation is shadowed. It records allowlisted comparison codes (`match_exact`, `match_normalized`, `mismatch`, `baseline_missing`, `candidate_missing`, `both_missing`) for each field. When comparison is disabled, telemetry reports `field_comparison: "disabled"` and does not inspect baseline field values.

Exactly one best-effort allowlisted event is emitted per field per shadowed run (counts, statuses, reason codes, extractor/processor identities, configuration fingerprint, zero provider/token/cost). Events never emit field values, matched text, normalized values, baseline values, snippets, document bytes, or exception detail. Gemini remains the sole authoritative extraction baseline and rollback path.

## Document-core persistence at save time (M06b / M07R-B)

`DOCUMENT_CORE_PERSISTENCE_MODE` defaults to `disabled` and accepts only `disabled` or `shadow`. It is independent of `DOCUMENT_CORE_MODE`: processing observation and persistence are separately controllable. Configuration comes from the process environment or approved Streamlit secrets (never browser session state).

When mode is `shadow`, a successful job-mediated save (`ExtractionJobService.save_review_for_job` with disposition `saved`) re-parses the retained source artifact after SHA-256 verification against `_source_document_sha256`, then **appends** one `pipeline_component_runs` row (`component_type=document_processor`), one `document_pages` row per page for that run, and geometry-only `document_regions` (reading order and normalized bounding boxes). Native text, region text, page images, and `artifact_reference` are never persisted. Persistence is append-only (M07R-B): prior `document_processor` runs, pages, regions, candidates, evidence, and `field_extractor` runs are retained. Page uniqueness is `(tenant_id, document_id, component_run_id, page_number)` with `document_pages.component_run_id` NOT NULL. Matching representation fingerprints do not short-circuit a new run.

Persistence runs in the same caller-owned unit of work behind a SAVEPOINT and is fully contained: missing/expired artifacts, SHA mismatches, parse failures, and non-`saved` dispositions leave the save disposition, message, and policy data unchanged and emit reason-coded `document_core_persistence_observed` telemetry without document text, filenames, or PII. Disabled mode performs no artifact read, no parse, no row writes, and no telemetry. Document identity remains save-time (ADR-0001). The Streamlit direct-save path is intentionally uncovered (no durable source bytes). Gemini remains the sole authoritative extraction baseline; these rows are observational until a later promotion decision.

## Candidate and evidence persistence at save time (M06c / M07b / M07d / M07f / M07h / M07j / M07l / M07n / M07p / M07R-B)

`CANDIDATE_PERSISTENCE_MODE` defaults to `disabled` and accepts only `disabled` or `shadow`. Configuration comes from the process environment or approved Streamlit secrets (never browser session state). It is independent of `CANDIDATE_GENERATION_MODE` (M06a / M07a / M07c / M07e / M07g / M07i / M07k / M07m / M07o in-memory observation).

Hard dependency: shadow candidate persistence runs only when `DOCUMENT_CORE_PERSISTENCE_MODE=shadow` and the document-core writer reports `persisted` in the same job-mediated save. Otherwise each field attempt is skipped with reason `regions_missing` and no candidate rows are written.

When both flags are `shadow` and document-core persistence succeeds, the save reuses the already-parsed `DocumentRepresentation` (no second parse) and writes, sequentially per field (policy number, effective date, expiration date, insured name, carrier name, underwriter name, naic number, form number, then VIN), each in its own SAVEPOINT:

* one `pipeline_component_runs` row with `component_type=field_extractor` per extractor implementation (`policy_number_label_extractor`, `effective_date_label_extractor`, `expiration_date_label_extractor`, `insured_name_label_extractor`, `carrier_name_label_extractor`, `underwriter_name_label_extractor`, `naic_number_label_extractor`, `form_number_label_extractor`, `vin_label_extractor`);
* one `extraction_candidates` row per `policy.policy_number`, `policy.effective_date`, `policy.expiration_date`, `policy.insured_name`, `policy.carrier_name`, `policy.underwriter_name`, `policy.naic_number`, `endorsement.endorsement_form_number`, and `vehicles[].vin` candidate (valid and invalid), including validation columns; competing values are preserved; form ID and VIN strings may appear in `raw_value`/`normalized_value` when persistence shadow is on (same M05 pattern as other candidate value columns); multiple VIN candidates share `field_name="vehicles[].vin"` and (M07R-C) emit DI identity `entity_type="vehicle"`, `entity_key`=normalized 17-char VIN when valid else NULL, and `ordinal`=1-based emission order; scalar fields and unwired `endorsement.endorsement_form_number` keep `entity_type`/`entity_key`/`ordinal` NULL; pre-M07R-C append-only rows may also be NULL;
* one `extraction_candidate_evidence` row per resolvable evidence ref linked to a word `document_regions` row from the **latest** `document_processor` component run (max `pipeline_component_runs.id` for that document) via `(page_number, region_type=word, reading_order)`.

Unresolved evidence refs are skipped and counted; `region_id` is never invented. A candidate with zero resolvable refs is still persisted. `extracted_fields` resolution columns (`selected_candidate_id` and companions) are never written. A failure for one field does not affect the others. Insured-name, carrier-name, and underwriter legal-entity strings, and policy-number / NAIC / form / VIN strings, are stored only in M05 `raw_value`/`normalized_value` columns; telemetry remains value-free and must not include name, carrier, underwriter, policy-number, NAIC, form, or VIN text.

Document-core persistence no longer deletes prior candidate/evidence/`field_extractor` rows (M07R-B). Re-saves append a new processor run and new field_extractor/candidate/evidence rows; prior observational history remains. Evidence linking always targets regions belonging to the latest processor run so refs do not attach to stale geometry when multiple runs coexist.

**Selected-candidate schema posture (M07R-D).** The reserved `extracted_fields.selected_candidate_id` link is tenant- and document-safe at the database boundary: `extracted_fields.tenant_id` is required and backfilled from its `Document`, and the named `RESTRICT` foreign key covers `(tenant_id, document_id, selected_candidate_id)` to the matching candidate key. The composite constraint still permits `selected_candidate_id IS NULL` under PostgreSQL MATCH SIMPLE. `DocumentProvenanceService` supplies `tenant_id=document.tenant_id` for both existing `ExtractedField` insert shapes. M07R-D adds no resolver or selected-candidate writes; all resolution columns remain NULL and Gemini remains authoritative. Runtime link writes are deferred to the separately scoped M08d packet.

Persistence is SAVEPOINT-contained per field and cannot change save disposition, message, or policy data. Telemetry event `candidate_persistence_observed` is emitted once per field (nine per shadowed save, including gated skips) and is value-free (counts, statuses, identities, durations only). Disabled mode emits no candidate event and writes no candidate rows. Gemini remains the sole authoritative extraction baseline.

### M07R-E component telemetry

For a successful shadow persistence attempt, the `pipeline_component_runs.duration_ms` value is written only after the component's durable work has completed. A `document_processor` run measures from entry to `_append_document_core_rows` through its final pages/regions flush. A `field_extractor` run measures from immediately before `spec.extract` through `_write_candidates_and_evidence`, including extraction and candidate/evidence writes. Each successful `DocumentCorePersistenceOutcome` or `CandidatePersistenceOutcome` carries that run's integer `component_run_id`.

The existing value-free `document_core_persistence_observed` and `candidate_persistence_observed` events include `component_run_id` only when the outcome is `persisted`. In job-mediated saves, each observation is written as a durable `AppEvent` through `TelemetryService.record_event(commit=False)` using the caller-owned unit of work; the structured log form is retained as a separate best-effort emission. A caller commit makes both the component rows and event durable, while a caller rollback removes both. Skipped and failed outcomes expose no fabricated identifier. The identifier is the only new metadata field; events still exclude source text, extracted values, filenames, bytes, hashes, VINs, names, policy text, and exception details. A component row starts with no completion timestamp and receives `completed_at` together with its finalized duration after the last component-work flush. Disabled persistence modes continue to perform no DI writes and emit no persistence telemetry. These changes do not alter the Gemini baseline, canonical save disposition/message/policy data, save-time SHA verification, or artifact re-parse required by ADR-0001.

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

Local-text repairs and coverage audits are deterministic, ontology-validated, and warning-only where documented. They never invent evidence, never block saves, and never trigger a second Gemini call. Audit entries record repair decisions without storing sensitive document content.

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

## Authoring accuracy goldens (local labeler)

New sanitized release fixtures should be drafted with the local tool at [`tools/gold_labeler/`](../tools/gold_labeler/README.md) (also summarized in [`DEVELOPMENT.md`](DEVELOPMENT.md)):

1. Run Gemini baseline extract into immutable `draft.json`.
2. Human-correct fields in the UI; Save writes `golden.json` plus `edit_diff.json` (draft unchanged).
3. Optionally open **Preview generated COI PDF** to verify how limits/flags render on the ACORD template (cwd-independent template path under `modules/coi/generator.py`).
4. Keep document-type labels distinct: `certificate_of_insurance` vs `memorandum`. Memoranda are not COIs; they may still use the historical summary extraction goal / `coi_summary` payload key until a later pipeline rename.
5. Sanitize, copy into `tests/data/`, and register in `tests/accuracy_manifest.json` before live accuracy claims.

Goldens remain Gemini-compatible (`_meta` + `policy` + coverages/vehicles/drivers). New-architecture candidates are predictions scored against these goldens, not a replacement golden schema.

## Evidence

| Concern | Authority |
|---------|-----------|
| Prompts and response schemas | `modules/extraction/prompts.py`, `schemas.py` |
| Routing and dispatch | `modules/extraction/document_routing.py`, `extraction_invoke.py` |
| Canonical assembly | `modules/extraction/extraction_assembly.py`, `core/extraction_canonical.py` |
| Coverage ontology | `core/coverage_ontology.py`, `core/coverage_extraction_vocabulary.py` |
| Contract and models | `core/extraction_contract.py` |
| Accuracy fixtures and compare | `tests/test_accuracy.py`, `tests/accuracy_manifest.json` |
| Local golden authoring / COI preview verify | `tools/gold_labeler/`, `modules/coi/generator.py` |
