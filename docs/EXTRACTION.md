# Document extraction

This document describes the extraction pipeline currently on `main`. The implementation is provider-neutral above the adapter boundary, while Gemini is the only production provider. The pipeline, routing, prompts, response schemas, validation and product modules live in the internal library `policyextract/`; `modules/extraction/` is the application's adapter layer (composition root, host hooks, the Gemini adapter, the evaluation harness and compatibility shims). This document records the behavior that callers and operators can rely on.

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

PDF uploads accept only PDF content, reject encrypted or malformed files, enforce the configured 25 MiB upload limit, and cap extraction at 10 pages. Preflight records only bounded signals such as file validity, size, page count, sampled native-text availability, and a native/scanned/mixed hint. It does not persist page text in run metadata. The PDF is parsed once, in a child process with a deadline and CPU/memory limits (`policyextract/pdf/sandbox.py`; the app reads `PDF_SANDBOX_TIMEOUT_SECONDS` and `PDF_SANDBOX_MAX_MEMORY_MB` in `core/platform/pdf_sandbox.py`); the pipeline reads page count, sizes and text from that result, and a PDF that overruns the limits fails as `unsafe_pdf`.

The local result cache is keyed by document hash, policy/document selection, and an automatically derived shared cache version. Its inputs are the shared code and data: prompts, schemas, routing, assembly, post-processing, validation and verification; the coverage ontology, vocabulary, normalization, display and limits in `policyextract/ontology/`; the document taxonomy and contract identity (`policyextract/taxonomy.py`, `policyextract/contract.py`); the vehicle, NAIC, premium-audit and currency helpers in `policyextract/_util/`; what the policy types without a product module (the legacy stubs and unscoped runs) are sent; and every product's routing hints. Each result of a registered product also records `product_module` (product, `VERSION` and a digest of every file in its package, its prompt, schema and coverage views), and a cached result whose product module changed is extracted again, so editing one product invalidates only that product's cached results. A product input the shared requests also use still changes the shared version: today the Commercial Auto full-policy schema, which the legacy stubs and unscoped runs are sent, and Commercial Auto's routing hints. Re-upload with `force_refresh=True` bypasses the local result cache.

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

`StructuredGenerationRequest` and `StructuredGenerationResult` are the neutral provider boundary in `policyextract/providers/base.py` (re-exported by `policyextract.providers` and by `modules/extraction/provider.py`). Gemini SDK objects are confined to `policyextract/providers/gemini.py` (`GeminiProvider`); `google-genai` is an optional dependency of the library, and `policyextract.providers` does not import the adapter. The adapter owns uploaded-file references, sets deterministic generation temperature and a fixed system instruction, reports usage and asks for budget through a `UsageMeter` (`policyextract/hooks.py`), and retries retryable provider failures up to two times. `modules/extraction/gemini_transport.py` is a partial shim: its `GeminiTransport` builds the provider with a `DatabaseUsageMeter` (`modules/extraction/host_hooks.py`), which records usage and enforces the daily provider budget (`EXTRACTION_DAILY_BUDGET`), and bounds each request by `GEMINI_REQUEST_TIMEOUT_SECONDS`.

The current contract identity is defined in [`policyextract/contract.py`](../policyextract/contract.py) (re-exported by `core/extraction_contract.py`):

| Field | Current value |
| --- | --- |
| Routing model | `gemini-3.1-flash-lite` |
| Extraction model | `gemini-3.1-flash-lite` |
| Thinking level | `minimal` |
| Contract version | `2026.09.30.1` |
| Fingerprint | Derived from the values above and the digest of the packaged `policyextract/resources/carrier_hints.json`, kept byte-identical to `data/carrier_hints.json` by `tests/library/test_moved_knowledge.py` |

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

Add `--product <name>` (a registered product module such as `commercial_auto` or `personal_auto`) to evaluate only that product's fixtures against its own baseline, `tests/accuracy_baselines/<product>.json`; a product without one reports `baseline_unavailable`.

Without `ACCURACY_ALLOW_LIVE=1`, the command performs provider-free fixture inventory and readiness checks. Provider-backed runs require `GEMINI_API_KEY`, an explicit positive `ACCURACY_MAX_PROVIDER_COST_USD`, and a selected tier. `ACCURACY_TIER` is `sanitized`, `private`, or `release`; `ACCURACY_MAX_CASES` bounds the run. Release readiness requires the manifest's required sanitized fixtures and the configured private holdout corpus. The private corpus path is supplied by `EXTRACTION_PRIVATE_ACCURACY_ROOT` and stays outside the repository.

The committed manifest is [`tests/accuracy_manifest.json`](../tests/accuracy_manifest.json), and the tracked reference is [`tests/accuracy_baseline.json`](../tests/accuracy_baseline.json). Reports are written under the ignored `artifacts/` directory. Reports contain aggregate metrics, contract identity, and bounded diagnostics; they must not contain document text, expected or extracted values, or customer identifiers. A finite fixture corpus describes measured behavior for that cohort and does not establish universal accuracy.

Do not run live provider evaluation against customer PDFs without explicit authorization and an approved private corpus. The ordinary closure suite excludes the live accuracy test:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py
```

## Privacy and operational boundaries

The current pipeline sends the uploaded PDF to Gemini through the adapter after local validation. The main branch does not include an identifier-redaction stage; see [`IDENTIFIER_PROTECTION.md`](IDENTIFIER_PROTECTION.md) for the current status of that design. Never log or paste policy numbers, VINs, names, addresses, license numbers, raw provider responses, or PDF bytes into telemetry, tickets, or test output.

## Evidence

| Concern | Authority |
| --- | --- |
| Pipeline composition and lifecycle | [`policyextract/pipeline/runner.py`](../policyextract/pipeline/runner.py), [`modules/extraction/pipeline.py`](../modules/extraction/pipeline.py) (the application's hooks), [`modules/extraction/entry.py`](../modules/extraction/entry.py) |
| Routing and taxonomy | [`policyextract/routing.py`](../policyextract/routing.py), [`policyextract/taxonomy.py`](../policyextract/taxonomy.py) |
| Product profiles | [`policyextract/products/product_profiles.py`](../policyextract/products/product_profiles.py), [`policyextract/products/commercial_auto/`](../policyextract/products/commercial_auto/) |
| Provider boundary and Gemini adapter | [`policyextract/providers/base.py`](../policyextract/providers/base.py), [`policyextract/providers/gemini.py`](../policyextract/providers/gemini.py) (application shim [`modules/extraction/gemini_transport.py`](../modules/extraction/gemini_transport.py)) |
| Contract identity and cache version | [`policyextract/contract.py`](../policyextract/contract.py), [`policyextract/resources/carrier_hints.json`](../policyextract/resources/carrier_hints.json), [`policyextract/pipeline/cache_version.py`](../policyextract/pipeline/cache_version.py) |
| Coverage ontology, normalization, limits and display | [`policyextract/ontology/`](../policyextract/ontology/), [`policyextract/products/commercial_auto/ontology.py`](../policyextract/products/commercial_auto/ontology.py) |
| Canonical content model | [`policyextract/model/`](../policyextract/model/) |
| Redaction helpers | [`policyextract/_redaction.py`](../policyextract/_redaction.py) |
| Library import boundary and parity oracles | [`tests/library/`](../tests/library/), [`tests/test_product_profiles.py`](../tests/test_product_profiles.py) |
| Validation and review disposition | [`policyextract/validation/`](../policyextract/validation/), [`policyextract/products/commercial_auto/validators.py`](../policyextract/products/commercial_auto/validators.py) |
| Evaluation harness | [`modules/extraction/evaluation/`](../modules/extraction/evaluation/), [`tests/accuracy_harness.py`](../tests/accuracy_harness.py) |
