# Document extraction

This document describes the extraction pipeline currently on `main`. The implementation is provider-neutral above the adapter boundary. Gemini is the default provider; OpenAI can be selected with `EXTRACTION_PROVIDER=openai`. Prompt and response-schema details remain in `modules/extraction/`; this document records the behavior that callers and operators can rely on.

## Pipeline

The production entry point is `modules.extraction.process_pdf`, also exposed through [`core/extraction_service.py`](../core/extraction_service.py). A run follows this shape:

```text
PDF preflight
→ local cache lookup
→ document upload to the provider
→ deterministic text hints or Gemini classification
→ document taxonomy and product routing
→ one structured extraction call
→ JSON parsing and post-processing
→ canonical assembly and field evidence
→ deterministic validation
→ at most one product-owned targeted verification pass
→ deterministic validation again
→ local cache save and cleanup
```

PDF uploads accept only PDF content, reject encrypted or malformed files, enforce the configured 25 MiB upload limit, and cap extraction at 10 pages. Preflight records only bounded signals such as file validity, size, page count, sampled native-text availability, and a native/scanned/mixed hint. It does not persist page text in run metadata.

The local result cache is keyed by document hash, policy/document selection, and an automatically derived cache version. Cache version inputs include prompts, schemas, routing, assembly, post-processing, validation, verification, ontology, and the Commercial Auto product module. Re-upload with `force_refresh=True` bypasses the local result cache.

## Routing and supported goals

The user-selected policy type is the strongest policy routing signal. The user-selected document type is pinned when supplied. Otherwise the pipeline uses deterministic early-page hints when they are unambiguous and calls the classifier only when needed. Classifier disagreement is retained as metadata and does not silently override a user selection.

The document taxonomy maps documents to these goals:

| Document type | Goal | Behavior |
| --- | --- | --- |
| Declaration, renewal declaration, application, or unknown | `full_policy` | Structured policy, parties, vehicles, drivers, coverages, and related facts |
| Certificate of insurance or memorandum | `coi_summary` | Certificate summary |
| Endorsement | `endorsement_summary` | Endorsement metadata and change summary |
| Quote/proposal | none | Explicitly skipped because it is not a bound policy |

Commercial Auto and Personal Auto are registered product profiles. Commercial Auto owns its full-policy schema, prompt scope, supported document routing, coverage ontology, deterministic validators, and targeted-verification behavior. Shared classification, assembly, normalization, and persistence remain outside the product module. Unknown or unsupported product routing falls back conservatively and never invents a product-specific result.

The extraction strategy selector currently records `ONE_SHOT` for every route. `TARGETED` is a reserved strategy type and does not activate a separate mapping pass. Product-owned targeted verification is a separate, bounded post-validation step and may make one provider call when the Commercial Auto validator identifies eligible identifiers or unresolved coverage values. A failed or unusable verification response leaves the assembled payload intact and still runs final deterministic validation.

## Provider boundary and contract identity

`StructuredGenerationRequest` and `StructuredGenerationResult` are the neutral provider boundary in `modules/extraction/provider.py`. Each provider SDK is confined to its adapter: Gemini to `modules/extraction/gemini_transport.py`, OpenAI to `modules/extraction/openai_transport.py`. Both adapters share `modules/extraction/metered_transport.py`, which tracks usage, enforces the daily provider budget (`EXTRACTION_DAILY_BUDGET`), and retries retryable provider failures up to two times. Each adapter owns its document references, sets deterministic generation temperature and a fixed system instruction, and bounds each request by `GEMINI_REQUEST_TIMEOUT_SECONDS`.

The two adapters differ in three ways:

- The Gemini adapter uploads the PDF as a temporary file and deletes it after the run. The OpenAI adapter sends the PDF inline with each request, so no file is stored with OpenAI, and turns off response storage (`store=false`).
- The OpenAI adapter converts each response schema to OpenAI's strict JSON schema. A field the schema leaves optional becomes required but may be `null`. A root that is not an object is wrapped, and unwrapped before the pipeline sees the text.
- OpenAI has no `minimal` reasoning effort, so the `minimal` thinking level maps to `none`.

The current contract identity is defined in [`core/extraction_contract.py`](../core/extraction_contract.py):

| Field | Current value |
| --- | --- |
| Provider | `EXTRACTION_PROVIDER`: `gemini` (default) or `openai` |
| Routing model | `gemini-3.1-flash-lite`, or `gpt-6-luna` with `openai` |
| Extraction model | `gemini-3.1-flash-lite`, or `gpt-6-luna` with `openai` |
| Thinking level | `minimal` |
| Contract version | `2026.09.30.1` |
| Fingerprint | Derived from the values above and the carrier-hints digest |

Each durable `ExtractionRun` is created before a provider call when persistence is available. It records contract/model identity, route, goal, status, bounded step metadata, token/cost/latency totals, and optional saved entity links. It does not store raw PDFs, raw model responses, or sensitive policy values in run metadata. Provider usage is accounted in `api_usage` and grouped by correlation ID.

## Validation and review authority

Validation is deterministic and provider-free. Product validators report invalid, inconsistent, missing, or suspicious results with bounded findings. They do not guess or manufacture policy facts. The system derives a `PASS`, `REVIEW`, or `BLOCK` disposition from extractability and validation metadata; model confidence is display metadata and cannot authorize a save, filter a result, or replace a deterministic finding. Missing or malformed validation metadata requires review.

Legacy local-text repairs are a route-gated compatibility stage. They may normalize or repair supported shapes using document evidence and ontology rules, but they do not create a second provider call or select authority from carrier names or model confidence. Coverage rows are checked against the shared and product-owned ontology before final output.

Review corrections become verified extraction corrections only when the canonical reviewed payload differs from the original extraction and is saved. Unchanged saves and model confidence are not ground truth. Exact policy matches are reported as no-op re-extractions: the run links to the existing policy/document and does not create duplicate document, extracted-field, or policy-history rows.

## Evaluation

The evaluation entry point is:

```powershell
.\.venv\Scripts\python.exe scripts\run_extraction_evaluation.py
```

Without `ACCURACY_ALLOW_LIVE=1`, the command performs provider-free fixture inventory and readiness checks. Provider-backed runs require the configured provider's key (`GEMINI_API_KEY`, or `OPENAI_API_KEY` with `EXTRACTION_PROVIDER=openai`), an explicit positive `ACCURACY_MAX_PROVIDER_COST_USD`, and a selected tier. `ACCURACY_TIER` is `sanitized`, `private`, or `release`; `ACCURACY_MAX_CASES` bounds the run. Release readiness requires the manifest's required sanitized fixtures and the configured private holdout corpus. The private corpus path is supplied by `EXTRACTION_PRIVATE_ACCURACY_ROOT` and stays outside the repository.

The committed manifest is [`tests/accuracy_manifest.json`](../tests/accuracy_manifest.json), and the tracked reference is [`tests/accuracy_baseline.json`](../tests/accuracy_baseline.json). Reports are written under the ignored `artifacts/` directory. Reports contain aggregate metrics, contract identity, and bounded diagnostics; they must not contain document text, expected or extracted values, or customer identifiers. A finite fixture corpus describes measured behavior for that cohort and does not establish universal accuracy.

Do not run live provider evaluation against customer PDFs without explicit authorization and an approved private corpus. The ordinary closure suite excludes the live accuracy test:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py
```

## Privacy and operational boundaries

The current pipeline sends the uploaded PDF to the configured provider (Gemini or OpenAI) through its adapter after local validation. Before switching providers, confirm that the provider account's data-processing terms cover customer documents. The main branch does not include an identifier-redaction stage; see [`IDENTIFIER_PROTECTION.md`](IDENTIFIER_PROTECTION.md) for the current status of that design. Never log or paste policy numbers, VINs, names, addresses, license numbers, raw provider responses, or PDF bytes into telemetry, tickets, or test output.

## Evidence

| Concern | Authority |
| --- | --- |
| Pipeline composition and lifecycle | [`modules/extraction/pipeline.py`](../modules/extraction/pipeline.py), [`modules/extraction/entry.py`](../modules/extraction/entry.py) |
| Routing and taxonomy | [`modules/extraction/document_routing.py`](../modules/extraction/document_routing.py), [`core/document_taxonomy.py`](../core/document_taxonomy.py) |
| Product profiles | [`modules/extraction/product_profiles.py`](../modules/extraction/product_profiles.py), [`modules/extraction/products/commercial_auto/`](../modules/extraction/products/commercial_auto/) |
| Provider boundary and adapters | [`modules/extraction/provider.py`](../modules/extraction/provider.py), [`modules/extraction/metered_transport.py`](../modules/extraction/metered_transport.py), [`modules/extraction/gemini_transport.py`](../modules/extraction/gemini_transport.py), [`modules/extraction/openai_transport.py`](../modules/extraction/openai_transport.py) |
| Contract identity and cache version | [`core/extraction_contract.py`](../core/extraction_contract.py), [`modules/extraction/cache_version.py`](../modules/extraction/cache_version.py) |
| Validation and review disposition | [`modules/extraction/validation/`](../modules/extraction/validation/), [`modules/extraction/products/commercial_auto/validators.py`](../modules/extraction/products/commercial_auto/validators.py) |
| Evaluation harness | [`modules/extraction/evaluation/`](../modules/extraction/evaluation/), [`tests/accuracy_harness.py`](../tests/accuracy_harness.py) |
