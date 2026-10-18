# Document extraction

This document describes the extraction pipeline currently on `main`. The implementation is provider-neutral above the adapter boundary. OpenAI GPT-6 Luna is the default provider/model selection; Gemini remains available for compatibility and baseline comparisons. Prompt and response-schema details remain in `modules/extraction/`; this document records the behavior that callers and operators can rely on.

## Pipeline

The production entry point is `modules.extraction.process_pdf`, also exposed through [`core/extraction_service.py`](../core/extraction_service.py). A run follows this shape:

```text
PDF preflight
→ local cache lookup
→ document upload to the provider
→ deterministic text hints or provider classification
→ document taxonomy and product routing
→ one structured extraction call
→ JSON parsing and post-processing
→ canonical assembly and field evidence
→ deterministic validation
→ at most one product-owned targeted verification pass
→ deterministic validation again
→ local cache save and cleanup
```

PDF uploads accept only PDF content, reject encrypted or malformed files, enforce the configured 25 MiB upload limit, and cap extraction at 10 pages. Preflight records only bounded signals such as file validity, size, page count, sampled native-text availability, and a native/scanned/mixed hint. It does not persist page text in run metadata. The PDF is parsed once, in a child process with a deadline and CPU/memory limits (`core/platform/pdf_sandbox.py`, `PDF_SANDBOX_TIMEOUT_SECONDS`, `PDF_SANDBOX_MAX_MEMORY_MB`); the pipeline reads page count, sizes and text from that result, and a PDF that overruns the limits fails as `unsafe_pdf`.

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

`StructuredGenerationRequest` and `StructuredGenerationResult` are the neutral provider boundary in `modules/extraction/provider.py`. Provider SDK objects remain inside their adapters (`modules/extraction/openai_transport.py` and `modules/extraction/gemini_transport.py`). The selected adapter owns uploaded-file references or document input, applies the configured reasoning/PDF-detail options where supported, tracks usage, enforces the daily provider budget (`EXTRACTION_DAILY_BUDGET`), and retries retryable provider failures up to two times. Provider selection is carried by `ExtractionModelConfig`; orchestration and product modules do not inspect SDK types.

The current contract identity and runtime model selection are defined in [`core/extraction_contract.py`](../core/extraction_contract.py):

| Field | Current value |
| --- | --- |
| Provider | `openai` by default; `gemini` for compatibility/baseline runs |
| Routing model | `gpt-6-luna` by default; provider-specific model when Gemini is selected |
| Extraction model | `gpt-6-luna` by default; provider-specific model when Gemini is selected |
| Reasoning effort | `none` by default for Luna; `minimal` is the Gemini default |
| PDF detail | `auto` by default; `high` or `low` are available for providers that support them |
| Contract version | Defined by the checked-in contract module |
| Fingerprint | Derived from provider, models, reasoning/PDF options, contract version, and carrier-hints digest; it scopes local result-cache entries |

Each durable `ExtractionRun` is created before a provider call when persistence is available. It records contract/model identity, route, goal, status, bounded step metadata, token/cost/latency totals, and optional saved entity links. It does not store raw PDFs, raw model responses, or sensitive policy values in run metadata. Provider usage is accounted in `api_usage` and grouped by correlation ID.

Production web and worker startup fails when the API key selected by
`EXTRACTION_PROVIDER` is missing. The default OpenAI selection therefore
requires `OPENAI_API_KEY`; Gemini compatibility runs require
`EXTRACTION_PROVIDER=gemini` and `GEMINI_API_KEY` on every extraction-capable
process.

## Validation and review authority

Validation is deterministic and provider-free. Product validators report invalid, inconsistent, missing, or suspicious results with bounded findings. They do not guess or manufacture policy facts. The system derives a `PASS`, `REVIEW`, or `BLOCK` disposition from extractability and validation metadata; model confidence is display metadata and cannot authorize a save, filter a result, or replace a deterministic finding. Missing or malformed validation metadata requires review.

Legacy local-text repairs are a route-gated compatibility stage. They may normalize or repair supported shapes using document evidence and ontology rules, but they do not create a second provider call or select authority from carrier names or model confidence. Coverage rows are checked against the shared and product-owned ontology before final output.

Review corrections become verified extraction corrections only when the canonical reviewed payload differs from the original extraction and is saved. Unchanged saves and model confidence are not ground truth. Exact policy matches are reported as no-op re-extractions: the run links to the existing policy/document and does not create duplicate document, extracted-field, or policy-history rows.

## Evaluation

The evaluation entry point is:

```powershell
.\.venv\Scripts\python.exe scripts\run_extraction_evaluation.py
```

Without `ACCURACY_ALLOW_LIVE=1`, the command performs provider-free fixture inventory and readiness checks. Provider-backed runs require the API key selected by `EXTRACTION_PROVIDER` (`OPENAI_API_KEY` by default, or `GEMINI_API_KEY` for the Gemini baseline), an explicit positive `ACCURACY_MAX_PROVIDER_COST_USD`, and a selected tier. `ACCURACY_TIER` is `sanitized`, `private`, or `release`; `ACCURACY_MAX_CASES` bounds the run. Release readiness requires the manifest's required sanitized fixtures and the configured private holdout corpus. The private corpus path is supplied by `EXTRACTION_PRIVATE_ACCURACY_ROOT` and stays outside the repository.

The committed manifest is [`tests/accuracy_manifest.json`](../tests/accuracy_manifest.json), and the tracked reference is [`tests/accuracy_baseline.json`](../tests/accuracy_baseline.json). Reports are written under the ignored `artifacts/` directory. Reports contain aggregate metrics, contract identity, and bounded diagnostics; they must not contain document text, expected or extracted values, or customer identifiers. A finite fixture corpus describes measured behavior for that cohort and does not establish universal accuracy.

Do not run live provider evaluation against customer PDFs without explicit authorization and an approved private corpus. The ordinary closure suite excludes the live accuracy test:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py
```

## Privacy and operational boundaries

The current pipeline sends the uploaded PDF to the selected provider through its adapter after local validation. The main branch does not include an identifier-redaction stage; see [`IDENTIFIER_PROTECTION.md`](IDENTIFIER_PROTECTION.md) for the current status of that design. Never log or paste policy numbers, VINs, names, addresses, license numbers, raw provider responses, or PDF bytes into telemetry, tickets, or test output.

## Evidence

| Concern | Authority |
| --- | --- |
| Pipeline composition and lifecycle | [`modules/extraction/pipeline.py`](../modules/extraction/pipeline.py), [`modules/extraction/entry.py`](../modules/extraction/entry.py) |
| Routing and taxonomy | [`modules/extraction/document_routing.py`](../modules/extraction/document_routing.py), [`core/document_taxonomy.py`](../core/document_taxonomy.py) |
| Product profiles | [`modules/extraction/product_profiles.py`](../modules/extraction/product_profiles.py), [`modules/extraction/products/commercial_auto/`](../modules/extraction/products/commercial_auto/) |
| Provider boundary and adapters | [`modules/extraction/provider.py`](../modules/extraction/provider.py), [`modules/extraction/openai_transport.py`](../modules/extraction/openai_transport.py), [`modules/extraction/gemini_transport.py`](../modules/extraction/gemini_transport.py) |
| Contract identity and cache version | [`core/extraction_contract.py`](../core/extraction_contract.py), [`modules/extraction/cache_version.py`](../modules/extraction/cache_version.py) |
| Validation and review disposition | [`modules/extraction/validation/`](../modules/extraction/validation/), [`modules/extraction/products/commercial_auto/validators.py`](../modules/extraction/products/commercial_auto/validators.py) |
| Evaluation harness | [`modules/extraction/evaluation/`](../modules/extraction/evaluation/), [`tests/accuracy_harness.py`](../tests/accuracy_harness.py) |


### Gemini transport and caching

The default Gemini `off` mode preserves the legacy Files API transport and original document-first ordering. It does not disable Google's automatic caching or the application result cache. The opt-in `implicit` mode sends PDFs of at most 10 MiB inline and removes upload/delete round trips; larger PDFs retain the Files API and cleanup retries. The 25-PDF evaluation found faster inline responses, but source-fact differences prevent a zero-regression rollout recommendation. The adapter closes SDK clients it owns and meters both generated and thinking output tokens. A successful response missing usage metadata remains visible as `usage_unavailable`, with the reservation retained as an estimate.

The application result cache also stores valid non-extractable classifications, returning the same blocked result without another provider call. Provider and parse failures remain uncached. Force refresh bypasses cached blocked results just as it does extracted policies.

Gemini automatic caching remains provider-managed and cannot be guaranteed by the application. Re-uploading an identical PDF normally uses the existing 24-hour application result cache and makes no provider calls; `force_refresh=True` bypasses it. Provider, model, reasoning, document selection, source cache version, and Gemini cache mode isolate these results.

A shared static-instruction prefix cache was evaluated, including token counting, a 60-second TTL, bounded process-local bookkeeping, budget reservations, and conservative creation/storage estimates. Moving instructions before the PDF caused a source-confirmed combined UM/UIM regression. The `prefix` and `explicit` experiments are therefore blocked by production startup; the default retains the legacy transport and original order. Targeted verification prompts and customer PDFs never enter the shared static-instruction cache. See [Gemini cache evaluation](GEMINI_CACHE_OPTIMIZATION.md) for measurements and limits.
