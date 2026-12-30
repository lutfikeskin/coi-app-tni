# Document extraction

This document describes the extraction pipeline currently on `main`. The implementation is provider-neutral above the adapter boundary, while Gemini is the only production provider. The pipeline, routing, prompts, response schemas, validation and product modules live in the internal library `policyextract/`; `modules/extraction/` is the application's adapter layer (composition root, host hooks, the Gemini adapter and the evaluation harness). This document records the behavior that callers and operators can rely on.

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

PDF uploads accept only PDF content, reject encrypted or malformed files, enforce the configured 25 MiB upload limit, and cap extraction at 10 pages. Preflight records only bounded signals such as file validity, size, page count, sampled native-text availability, and a native/scanned/mixed hint. It does not persist page text in run metadata. The PDF is parsed once, in a child process with a deadline and CPU/memory limits (`policyextract/pdf/sandbox.py`; the app reads `PDF_SANDBOX_TIMEOUT_SECONDS` and `PDF_SANDBOX_MAX_MEMORY_MB` in `core/platform/pdf_sandbox.py`); the pipeline reads page count, sizes and text from that result, and a PDF that overruns the limits fails as `unsafe_pdf`. A library caller sets the page cap, deadline and memory cap in `ExtractorConfig` (`max_pages`, `pdf_sandbox_timeout_seconds`, `pdf_sandbox_max_memory_mb`); the library runner's default reader passes them to the sandbox.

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

### Decision routing and inline PDFs (experimental, off by default)

With `EXTRACTION_DECISION_ROUTING=true` the classifier step asks the Decisions API (`gemini-decision-2`) two closed questions about pages 1 and 2 (`policyextract/decision_routing.py`, questions in `policyextract/prompting/decision_questions.py`). The answer is used only when both probabilities are at least 0.85 and neither is "unknown"; otherwise, or when the call fails, the routing model classifies as before. The call gets one attempt and 10 seconds, and is metered like any other. PDFs over 5 MB skip it. With `EXTRACTION_INLINE_PDF=true` the adapter sends the PDF in each request and makes no Files API call.

Measured on 2026-12-16 over 28 private documents, three interleaved rounds, two at a time, against labels made by agents and not by people:

| Arm | Correct fields | Median | p95 | Cost per document |
| --- | --- | --- | --- | --- |
| Files API, routing model | 1821/1875 (97.1%) | 8.1 s | 11.3 s | $0.0026 |
| Inline PDF, routing model | 1821/1875 (97.1%) | 4.8 s | 7.9 s | $0.0027 |
| Inline PDF, decision routing | 1821/1875 (97.1%) | 4.6 s | 7.7 s | $0.0025 |

Nearly all of the gain is the inline PDF. Decisions answered 14 of the 19 documents that need a classifier; the other 5 fell back.

Two wider uses of Decisions were tried outside the repository and rejected:

- **Finding coverages** with yes/no questions: 97.0% agreement at the best threshold, against 98.8% for the extraction model. It flagged one of the extraction model's nine coverage errors.
- **Extracting the whole policy** by choosing among candidates found in the page text: 0.8 s per document, but 91% to 93% of fields on 10 documents it was not tuned on, against 96% for the pipeline on the same documents. It cannot read scanned pages.

## Vehicle coverage review

On Commercial Auto and Personal Auto, APD, COMP, COLL, GAP, COLL_WAIVER, TOWING_STORAGE, RENTAL and TOWING belong to one vehicle. The vehicle is chosen in this order:

1. **The policy lists one vehicle:** its rows get that vehicle (`assign_sole_vehicle`). The same rule applies when a review is saved and when a Lienholder certificate reads a policy saved without the link.
2. **The document names the vehicle:** the row keeps it. On a memorandum this means one VIN on the same printed line as the deductible.
3. **Several vehicles and no clear link:** `VEHICLE_ASSIGNMENT_REQUIRED` sends the extraction to review. The reviewer can save a draft, choose the vehicle or copy a coverage to another vehicle and enter its own deductible. Final save is refused until every row has a vehicle.

On a memorandum with several vehicles, an amount below a vehicle list does not establish a link, and neither does a vehicle chosen by the model that the printed lines do not confirm. This includes scans with no usable text. Two different deductibles for the same coverage and vehicle go to review as `DUPLICATE_COVERAGE_IDENTITY`.

## Using separately extracted policies on one certificate

1. Open Create COI on the policy that carries the physical damage schedule. Choose the holder and certificate type.
2. Select the additional Non-Trucking Liability policy and, if applicable, a General Liability policy. The choices show the recorded insurer, policy number, dates and limits. Each selection uses its own policy data. The policies keep their separate histories.
3. Enable Physical Damage and choose the vehicles. Lienholder certificates already use the physical damage row. Check the preview before issuing.

The policies must belong to the same tenant, customer and named insured, with compatible accounts and active, current terms. A supplemental NTL line needs an unambiguous limit and must cover the selected vehicles when it lists a schedule. A supplemental GL line needs occurrence and general aggregate limits. The form uses the recorded GL limits without applying a preset. A change to a selected policy version invalidates the selection and preview.

Each certificate can display one set of physical damage deductibles. Use separate certificates for different coverage or deductible combinations. Cargo and physical damage use the same form row, so choose one per certificate. When primary auto liability uses the automobile row, the form prints supplemental NTL with its policy details in Remarks.

## Provider boundary and contract identity

`StructuredGenerationRequest` and `StructuredGenerationResult` are the neutral provider boundary in `policyextract/providers/base.py` (re-exported by `policyextract.providers`). Gemini SDK objects are confined to `policyextract/providers/gemini.py` (`GeminiProvider`); `google-genai` is an optional dependency of the library, and `policyextract.providers` does not import the adapter. The adapter owns uploaded-file references, sets a fixed system instruction (leaving Gemini's default sampling temperature intact), reports usage and asks for budget through a `UsageMeter` (`policyextract/hooks.py`), and retries retryable provider failures up to two times. `modules/extraction/gemini_transport.py`: its `GeminiTransport` builds the provider with a `DatabaseUsageMeter` (`modules/extraction/host_hooks.py`), which records usage and enforces the daily provider budget (`EXTRACTION_DAILY_BUDGET`), and bounds each request by `GEMINI_REQUEST_TIMEOUT_SECONDS`.

The current contract identity is defined in [`policyextract/contract.py`](../policyextract/contract.py):

| Field | Current value |
| --- | --- |
| Routing model | `gemini-3.1-flash-lite` |
| Extraction model | `gemini-3.1-flash-lite` |
| Thinking level | `minimal` |
| Contract version | `2026.09.30.1` |
| Library version | `1.0.0` (`policyextract.__version__`) |
| Fingerprint | `2dba441d993c4ebb`. Derived from the values above, the digest of the packaged `policyextract/resources/carrier_hints.json` (kept byte-identical to `data/carrier_hints.json` by `tests/library/test_moved_knowledge.py`), and, since Milestone 4, `CATALOG_VERSION`, every enabled product's version, the classifier's `policy_type` enum in its order and its `document_type` enum sorted (both from `CLASSIFICATION_SCHEMA` in `policyextract/prompting/schemas.py`). A library, catalog or product version bump, or a new classifier policy type or document type, changes it; reordering the document types does not (`tests/library/test_contract_fingerprint.py`) |

Each durable `ExtractionRun` is created before a provider call when persistence is available. It records contract/model identity, route, goal, status, bounded step metadata, token/cost/latency totals, and optional saved entity links. It does not store raw PDFs, raw model responses, or sensitive policy values in run metadata. Provider usage is accounted in `api_usage` and grouped by correlation ID.

## Using the library

`policyextract` can be used without the application: install its wheel, pass it a PDF and a provider, and read back a typed result. The library's own code reads no environment variables and opens no database. It writes nothing to disk except through a cache it is given (`FileResultCache`); `GeminiProvider` sends PDFs inline or uploads them from memory via `io.BytesIO` without creating temporary files. Usage, budgets, run records and caching go through hooks the caller may implement. The wheel's own quickstart is [`packaging/policyextract/README.md`](../packaging/policyextract/README.md).

### Public API

`policyextract` exports `Extractor`, `ExtractorConfig`, `ExtractionResult`, `Disposition`, `Finding`, `RoutingInfo`, `Usage`, `ContractIdentity`, `result_json_schema`, `__version__` / `LIBRARY_VERSION`, the library errors and the host hook protocols with their defaults (`UsageMeter`, `UnlimitedUsageMeter`, `InMemoryBudgetMeter`, `RunObserver` with the `RunInfo` it receives, `NullObserver`, `ResultCache`, `FileResultCache` with its default `DEFAULT_CACHE_TTL_HOURS`, `Pricing`, `token_cost_usd`). The names load on first use, so `import policyextract` imports no pipeline and no provider SDK. `__all__` in `policyextract/__init__.py` is the full list, and `tests/library/test_public_api.py` keeps it equal to what the package serves. The provider boundary (`policyextract.providers`, and `GeminiProvider` in `policyextract.providers.gemini`) and `policyextract.testing` are public too. Anything else, including the modules under `policyextract.pipeline` and every name that starts with an underscore, is internal and may change in any version. That includes the type of `ExtractionResult.policy`, `CanonicalPolicyContent` from `policyextract.model.content`: read it as a convenience view that may change in a minor version. The stable data is `payload` and `to_dict()`.

```python
from policyextract import Extractor, ExtractorConfig, InMemoryBudgetMeter
from policyextract.providers.gemini import GeminiProvider  # needs the 'gemini' extra

meter = InMemoryBudgetMeter(daily_limit_usd=5.0, cost_per_call_usd=0.05)
provider = GeminiProvider(api_key=key, usage_meter=meter, request_timeout_seconds=60)
extractor = Extractor(provider, usage_meter=meter, config=ExtractorConfig(max_pages=10))
result = extractor.extract(pdf_bytes, product="commercial_auto")
print(result.disposition.value, result.routing.document_type, len(result.findings))
```

`Extractor(provider, *, config=None, usage_meter=None, observer=None, cache=None)` holds only what it is given. `extract(pdf_bytes, *, product=None, document_type=None, force_refresh=False, correlation_id=None, progress=None)` runs the library runner unchanged (`policyextract/api.py`). Each call builds its own pipeline and provider wrapper, so one `Extractor` serves concurrent calls; the provider and hooks it holds must be thread-safe themselves (the shipped ones are). `product` and `document_type` pin the route, as the user's selection does in the application; leave them out and the pipeline uses text hints and the classifier. `ExtractorConfig` carries the limits and switches the extractor applies: the page cap, the file-size cap, the PDF reader's deadline and memory cap, an optional carrier hints file, and the exception types bookkeeping must never swallow (`reraise`). Its defaults are the application's values. Its `request_timeout_seconds` and `max_output_tokens` are only the defaults of the `GeminiProvider` arguments of the same name: the extractor does not pass them to a provider the caller built, so set them on the provider. Likewise, `Extractor(usage_meter=...)` only prices tokens for the result's cost fields; a budget is enforced by the meter the provider was given (`GeminiProvider(usage_meter=...)`), which is why the example passes one meter to both. The PDF reader runs in a child process with the page cap and a wall-clock deadline everywhere; its memory cap is a resource limit applied on Linux, its CPU limit applies on Linux and macOS, and on Windows the deadline is the only bound.

The provider is an object the caller builds with its own key (`GeminiProvider(api_key=...)`); the library never holds keys of its own. `google-genai` is needed only by `policyextract.providers.gemini` and is installed with the `gemini` extra. That SDK reads its own environment variables, which the library code does not: for example `GOOGLE_GENAI_USE_VERTEXAI=true` sends `GeminiProvider`'s requests to Vertex AI instead of the Gemini API, and proxy settings apply. Retry events have no public hook: they reach the caller as `result.usage.retries` and as lines on the standard `policyextract` logger. The library configures no handler for it, so in a program that configures no logging, Python's last-resort handler prints the library's warnings and errors (a response that does not parse, a refused PDF, a budget refusal) to stderr; configure the `policyextract` logger to route or silence them.

### Result shape

`ExtractionResult` wraps the pipeline's data dictionary and computes typed fields from it:

| Field | What it holds |
| --- | --- |
| `payload` | The runner's data dictionary, unchanged: what `process_pdf` returns to the application. Empty for a parse error or an unknown policy type. |
| `extractable` | False for the outcomes that carry no extracted data (see "Errors and expected outcomes"). |
| `disposition` | `PASS`, `REVIEW` or `BLOCK`, from `derive_system_review_from_payload`; never from model confidence. |
| `findings` | The payload's validation findings in stored order, each with `code`, `severity`, `field_path`, `entity_key` and a static `message`. When the validation metadata is missing or malformed (no product validator ran), one system finding says so. |
| `routing` | `product` (None when unknown), `document_type`, `goal` (`full_policy`, `coi_summary`, `endorsement_summary`, or None for a skipped document), `product_source` and `classifier_disagreement` (both defined below the table). |
| `usage` | This call's `provider_calls` (decision and failed requests included, uploads not), `input_tokens`, `output_tokens`, `cached_input_tokens`, `retries` (for the requests that returned a response, as the pipeline records them) and the wall-clock `latency_ms` of the whole call. |
| `contract` | The `ContractIdentity` the result was produced under (see "Contract identity"). |
| `policy` | The canonical content model, `content_from_normalized_payload(payload)`, for the `full_policy` goal; None for other goals or a payload the model refuses. |
| `product_data` | Optional product-specific result sections preserved by a profile's `product_data_keys` or `extract_product_data` hook. `None` for Commercial Auto and Personal Auto. |

`routing.product_source` says who named the product: `user` (the caller passed a known `product`), `text_hint` (the early page text named it), `classifier` (the classifier named it) or `fallback` (none of them did: a scoped text hint filled an unset classifier answer, the classifier said unknown and the product is the extraction model's own answer, or the caller passed `product="unknown"`). A cached result reports the source of the run that stored it, which `Extractor` keeps beside the cached result. `routing.classifier_disagreement` is True when some routing evidence disagreed with the route taken: the extraction model named another product than the one selected, the page text suggested another document type than the one pinned (even when no classifier request was made), or the pipeline recorded a classification warning.

The payload is the pipeline's data dictionary: its sections come from the product's extraction schema (`policyextract/products/<product>/schema.py`) and from the pipeline (`classification`, `validation`, `extraction_audit` and others). The result schema checks only that it is an object.

`to_dict()` returns a JSON-safe dictionary with the keys `schema_version` (`policyextract-result/v1`), `library_version`, `contract`, `routing`, `extractable`, `disposition`, `findings`, `usage`, `payload` and `product_data`; `policy` is left out because it is computed from the payload, and `ExtractionResult.from_dict()` rebuilds it. `policyextract.result_json_schema()` returns the JSON Schema of that dictionary. It is checked in as `policyextract/resources/result.schema.json`, and `tests/library/test_public_api.py` regenerates it and compares.

`product_data` is the optional per-product section in the v1 shape (`null` by default). A product profile that needs non-shared top-level sections can declare `product_data_keys: tuple[str, ...]` or implement `extract_product_data(raw_payload) -> dict | None` (read via `extract_profile_product_data` in `policyextract/products/product_profiles.py`). `apply_parsed_extraction` and `assemble_extraction_result` preserve the returned mapping under `payload["product_data"]`, and `ExtractionResult.product_data` surfaces it without a new result schema version. Commercial Auto and Personal Auto leave it unset so their payloads stay unchanged and serialize `product_data: null`.

### Errors and expected outcomes

A failed extraction raises a subclass of `policyextract.ExtractionError` whose `str()` is the runner's error string. The outcomes some documents are expected to have return a result instead, with `extractable=False`, `disposition=REVIEW` and one finding carrying the reason code:

| Runner outcome | `extract` |
| --- | --- |
| `Invalid policy type`, `Invalid document type` (a product or document type the library does not know) | raises `InvalidRequestError`, which is also a `ValueError` |
| An unreadable, unparsable or encrypted PDF | raises `UnsupportedMediaError` |
| More pages than `ExtractorConfig.max_pages` | raises `PageLimitExceeded` (an `UnsupportedMediaError`) |
| A PDF that overruns the reader's deadline, or its memory cap on Linux | raises `UnsafePdfError` (an `UnsupportedMediaError`) |
| `Extraction Error: ...` | raises `ProviderBudgetExceeded` when the provider refused for budget, `ProviderError` for any other provider exception (the provider's exception is the `__cause__`), else `ExtractionError` |
| `Extraction Parse Error` | REVIEW result, reason `EXTRACTION_PARSE_ERROR` |
| `Unknown Policy Type` | REVIEW result, reason `UNKNOWN_POLICY_TYPE` |
| A quote or another skipped document type | REVIEW result, reason `NON_EXTRACTABLE`; the payload is the runner's data |
| Any other error string | raises `ExtractionError` |

A PDF over `ExtractorConfig.max_file_bytes` raises `UnsupportedMediaError` before the runner starts, and a `pdf_bytes` that is not bytes raises `TypeError`. Exceptions the runner itself raises (a `reraise` type, an observer that fails when the run starts, an `OSError` when the PDF reader cannot start) propagate unchanged. The table in the `policyextract/api.py` docstring is the authority. For a non-extractable document the library's `REVIEW` differs from the application's system review, which gives the same payload `BLOCK` with `NON_EXTRACTABLE`; the library follows the ExecPlan until the maintainer decides otherwise.

### Contract identity

Every result carries `result.contract`: `library_version`, `contract_version`, `routing_model`, `extraction_model`, `thinking_level` and `fingerprint`, the values in the table under "Provider boundary and contract identity". The fingerprint is a digest of the contract version, the models, the thinking level, the packaged carrier hints, `LIBRARY_VERSION`, `CATALOG_VERSION`, every enabled product's `id=version`, the classifier's `policy_type` enum in its order and its `document_type` enum sorted. Two results with the same fingerprint were produced by the same contract, provided both used the packaged carrier hints: a custom `ExtractorConfig.carrier_hints_path` changes the hints the runner uses but neither the fingerprint nor the result cache key, so keep one hints file per cache and record which file a deployment uses. The evaluation reports record it as `config_fingerprint`, and their history identity changes with it.

So the fingerprint changes when the library version is bumped, the catalog version is bumped, a product is enabled or its `VERSION` is bumped, a policy type is added to the classifier's `policy_type` enum (with or without a product), a document type is added to or removed from its `document_type` enum (reordering the document types does not change it), the hints change or a model changes. `tests/library/test_contract_fingerprint.py` pins the value and checks that the version and enum inputs move it. The fingerprint value is not a cache input: `CACHE_VERSION` and the product digests hash the files themselves (see "Pipeline" and step 6 of "Adding a product module"), so a product `VERSION` bump moves that product's digest as well as the fingerprint.

### Testing helpers

`policyextract.testing` ships provider-free helpers for code that uses the library:

- `ReplayProvider` replays recorded structured responses by request type, with no network, SDK or clock. `unused_responses()` reports what was recorded but never asked for.
- `build_text_pdf(lines)` writes a deterministic one-page PDF with known text.
- `replay_fixture(name)` returns one of the three synthetic fixtures shipped as package resources (`REPLAY_FIXTURE_NAMES`: `commercial_auto_dec`, `commercial_auto_coi`, `personal_auto_dec`): the recorded responses, the PDF lines they answer, and the product and document type to pin.
- `demo_extraction()` runs the Commercial Auto declarations fixture through an `Extractor` with no API key, no network connection and no cache, and returns `disposition=PASS product=commercial_auto document_type=declarations_page coverages=3 provider_calls=1`. `demo_result()` returns the `ExtractionResult` behind that line, and `summarize(result)` formats any result the same way.

```python
from policyextract import Extractor
from policyextract.testing import ReplayProvider, build_text_pdf, replay_fixture

fixture = replay_fixture("personal_auto_dec")
result = Extractor(ReplayProvider(fixture.responses())).extract(
    build_text_pdf(list(fixture.pdf_lines)),
    product=fixture.product,
    document_type=fixture.document_type,
)
```

The replay oracle (`tests/library/test_pipeline_replay.py`) reads the same fixtures, so their frozen replay hashes guard them. The package contract (`tests/products/package_contract.py`) and the product scaffold (`scripts/new_product.py`) stay in the repository and are not part of the wheel.

### How the application uses it

The application's `process_pdf` (`modules/extraction/entry.py`) is a thin wrapper over this API. It builds an `Extractor` with the application's config (`app_extractor_config()` with `allow_unevaluated_routes=True`), `DatabaseUsageMeter` and `DatabaseRunObserver`, and converts the result back to the `(data, usage, error)` tuple the application has always received: a library error becomes its `str()`, the two REVIEW outcomes for a parse error and an unknown policy type become `Extraction Parse Error` and `Unknown Policy Type`, and `usage` is the runner's own dictionary. Two protected `Extractor` seams, `_new_pipeline` and `_run_pipeline`, let it keep the application's runner subclass (`modules/extraction/pipeline.py`: the sandboxed PDF reader, the local result cache, the actor and the pre-read document); they are not part of the public API. `process_pdf` never refuses a PDF by size (uploads are capped before it), and if the runner finished but building the typed result failed, it returns the runner's tuple. `tests/test_extraction_entry_library.py` drives every failure case, every replay case and every row-oracle scenario through `process_pdf` and requires today's strings, payloads, usage and rows. The application itself imports `policyextract` from the source tree (the repository root is on the import path), not from the wheel.

### Building and checking the wheel

The packaging manifest is `packaging/policyextract/pyproject.toml` (hatchling; the version is read from `policyextract/__init__.py`; dependencies `pypdf` and `filelock`; extras `gemini` and the empty, reserved `eval`), with the wheel's `README.md` and placeholder `LICENSE` beside it. It holds no tool configuration beyond the build backend's version source; Ruff stays configured by `ruff.toml`.

```powershell
.\.venv\Scripts\python.exe scripts\build_library.py
.\.venv\Scripts\python.exe scripts\check_library_isolated.py
```

`build_library.py` recreates `artifacts/library-build/`, copies `policyextract/` (without caches, bytecode or hidden files) and the packaging files into it, builds the wheel and the sdist there and prints the wheel's path. `check_library_isolated.py` builds them, checks the wheel's file list, installs it with the `gemini` extra and pytest into a fresh `artifacts/library-venv/` (constrained by `requirements.lock`), checks that the installed copy gives the same `CACHE_VERSION`, product digests, fingerprint and carrier hints digest as the source tree, and the same `to_dict()` for each of the three shipped fixtures run through the installed `Extractor`, runs a copy of `tests/library/` there outside the repository's import path (tests that need the application are skipped, among them the replay oracle and the public-API tests, which is why the fixture comparison is there), and runs the demo with sockets disabled. With `--unconstrained` it installs without the lock, at the newest dependency versions the wheel allows, which is what another project gets; the weekly `library-latest-dependencies` CI job runs that. It ends with the demo line and `library isolated check: OK`. Both need `build` (`requirements-dev.txt`) and the package index. Commands and the CI job are in [`DEVELOPMENT.md`](DEVELOPMENT.md#extraction-library-wheel).

Releases are published only by `.github/workflows/library-release.yml`, and only when a tag named `policyextract-v<version>` is pushed. To release a version, bump `__version__` in `policyextract/__init__.py` (which changes the contract fingerprint; record it), merge that change, then tag the merge commit and push the tag (`git tag policyextract-v<version> <commit>` and `git push origin policyextract-v<version>`). The workflow runs `scripts/check_release_tag.py` (the tag must be exactly `policyextract-v` plus `__version__`, otherwise nothing is built or published), then `scripts/check_library_isolated.py`, and attaches the wheel and sdist that check built and installed to a GitHub release of the tag, with their SHA-256 sums in `SHA256SUMS.txt` and in the release notes. CI builds and checks the wheel on every pull request that changes the library, and weekly, but publishes it only from such a tag. Other projects pin the exact version and check the wheel's hash, as the wheel's README shows.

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

The committed manifest is [`tests/accuracy_manifest.json`](../tests/accuracy_manifest.json), and the tracked reference is [`tests/accuracy_baseline.json`](../tests/accuracy_baseline.json). Reports are written under the ignored `artifacts/` directory. Besides field accuracy, a live report says what the system review did with each document, for the whole run and per product (`by_policy_type`): `disposition_counts` (PASS, REVIEW, BLOCK, and ERROR for a pipeline error), the rates of each, `pass_precision` (the share of PASS documents with no critical field error) and `silent_critical_error_count` (PASS documents with a critical field error, which nothing sent to review). `expected_dispositions` compares the outcome with the one the golden expects; its `missed_review_count` counts documents that passed although the golden asks for REVIEW or BLOCK. These are recorded in baselines but do not take part in the quality gate yet. Reports contain aggregate metrics, contract identity, and bounded diagnostics; they must not contain document text, expected or extracted values, or customer identifiers. A finite fixture corpus describes measured behavior for that cohort and does not establish universal accuracy.

Do not run live provider evaluation against customer PDFs without explicit authorization and an approved private corpus. The ordinary closure suite excludes the live accuracy test:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py
```

## Adding a product module

A product module is a package under `policyextract/products/<product>/` that owns one product's coverage selection, response schema, prompt pieces, routing hints, validators and version. Products never import each other, and shared library code never names a product. A new product starts disabled and is enabled in one reviewed change. Run the commands below from the repository root; replace `<product>` with the new id. Use synthetic data only, and write prompts, schemas and docs in our own words: never copy form text, standard schemas, element names or code lists.

One limit of today's pipeline decides whether a product can be finished with this recipe; it waits for the maintainer:

- **The classifier enum.** A product can be enabled only once the classifier's `policy_type` enum (`CLASSIFICATION_SCHEMA` in `policyextract/prompting/schemas.py`) lists it. Adding a value changes every product's request digests, so it is the maintainer's decision. A product that replaces a legacy stub is already listed. See step 7.3.

Products whose documents need top-level sections outside the shared sections (`policy`, `compliance`, `coverages`, `vehicles`, `drivers`) can opt into `product_data` through their profile's `product_data_keys` or `extract_product_data(raw_payload)` hook (see step 4).

### 1. Scaffold the package

```powershell
.\.venv\Scripts\python.exe scripts\new_product.py <product> --dry-run
.\.venv\Scripts\python.exe scripts\new_product.py <product>
```

The id is lowercase snake_case, at most 40 characters, and not a Python keyword (`class`, `match`, `type`). It is not a reserved id either: a Windows device name (`con`, `prn`, `aux`, `nul`, `com0` to `com9`, `lpt0` to `lpt9`), which cannot name a directory that Windows creates or removes normally, or `products`, which would make `policyextract/products/products`. The script checks these before it imports the library, the dry run included. The script refuses an id the library already gives a meaning to (an enabled product, `unknown`, a classifier policy type, a coverage family value) and refuses to overwrite anything. A legacy stub's id (for example `umbrella`) is allowed only with `--replace-legacy-stub`. Before it writes anything, the dry run included, it checks whether shared library code already names the id in a string literal and prints a `Note:` line if so (see below). It prints the files it wrote and the next steps.

| File | What it is for |
| --- | --- |
| `policyextract/products/<product>/__init__.py` | A docstring only; the package contract refuses code here. |
| `VERSION` | The module's semver version, starting at `0.1.0`. |
| `manifest.py` | `MANIFEST` and `MANIFESTS`: a frozen `ProductManifest`, pure data. It holds the lines and coverage usages, capability flags, validator references and the legacy constraint, and imports only `policyextract.catalog.types`. It starts with no lines and a constraint that admits no coverage code. |
| `schema.py` | `<PRODUCT>_POLICY_SCHEMA`, the full-policy response schema, built from the shared schema pieces. |
| `prompts.py` | `<product>_full_policy_prompt_spec()`: the scope block, confidence fields and output keys of the full-policy prompt. |
| `routing.py` | `POLICY_TEXT_HINTS`, the product's policy-text hints as data (none yet). |
| `profile.py` | `<PRODUCT>_PROFILE`, the hooks the pipeline calls: schema, prompt, validation, and no targeted verification. |
| `validators.py` | A skeleton validator that gives every result one WARNING finding, `VALIDATORS_NOT_WRITTEN`, so no result can PASS. |
| `tests/products/<product>/__init__.py` | A docstring only; makes the test directory a package. |
| `tests/products/<product>/test_validators.py` | One placeholder test that fails until the validators are written. |
| `tests/products/<product>/replay_cases.py` | `REPLAY_CASE_IDS = ()`, the product's replay case ids once it has some. |

Nothing lists the new package, so no registry, generated view, routing hint, capability, cache identity or `AUTO_POLICY_TYPES` sees it, and no other product's frozen value moves. Check that:

```powershell
.\.venv\Scripts\python.exe -c "import policyextract.products.<product>.profile"
.\.venv\Scripts\python.exe -c "from policyextract.registry import default_registry; print(default_registry().enabled_product_ids())"
.\.venv\Scripts\python.exe -c "from policyextract.pipeline.cache_version import CACHE_VERSION, product_module_identity as p; from policyextract.contract import extraction_contract_fingerprint as f; print(CACHE_VERSION, f(), p('commercial_auto'), p('personal_auto'))"
.\.venv\Scripts\python.exe -m pytest tests/products/test_registry_contract.py tests/products/test_shared_code_names.py tests/products/test_isolation.py -q
.\.venv\Scripts\python.exe -P -m pytest tests/library/test_import_boundary.py tests/products/test_product_boundaries.py -q
.\.venv\Scripts\python.exe -m pytest tests/library tests/catalog tests/products tests/test_product_profiles.py tests/test_cache_version.py -q
```

The second command still prints only the enabled products. The third prints the same values as before the scaffold (run it before too): the contract fingerprint covers only the enabled products' versions, and a disabled package is in no digest. The contract test checks the new package in the `disabled` state (`test_every_product_package_meets_the_package_contract[<product>]`). Three failures are expected while the package is new, and the script names them: the placeholder test, and two tests that pin the package set:

- `tests/products/test_product_boundaries.py::test_the_product_packages_are_the_registered_products_and_the_legacy_stubs`
- `tests/catalog/test_registry_builder.py::test_manifests_import_only_the_catalog_types`

Update those two in the change that adds the package. If the script also printed a `Note:` line, the id occurs as a whole word in a string literal of shared library code, and `tests/products/test_shared_code_names.py` fails at once, while the package is still disabled. The Note says which case applies:

- The only hit is where the catalog defines the id as a value (`LineOfBusiness` in `policyextract/catalog/types.py`, for example `workers_comp`). Keep the id, and add the count the Note names to that place's `ALLOWED` entry in `tests/products/test_shared_code_names.py`, with a reason saying the hit is the catalog value and not a policy type, as the `_FAMILY` reason does for `general_liability`. Do it in the change that adds the package.
- Any other hit (for example `property` or `auto`, which shared prose and patterns use): choose another id. Rewording a shared literal is a deliberate shared change, not part of adding a product.

Any other failure means the scaffold moved something. To throw a trial scaffold away, delete both directories:

```powershell
Remove-Item -Recurse -Force policyextract\products\<product>, tests\products\<product>
```

### 2. Add coverages

Each coverage code is defined once, as a `CoverageDefinition` in a family module under `policyextract/catalog/families/`; `iter_families()` in `policyextract/catalog/__init__.py` lists those modules. A product never copies a definition. It selects codes in its manifest:

- **Reuse a shared code.** This is the normal case. Add a `LineUsage` (`line_id`, `lines_kind` `"personal"` or `"commercial"`, `risk_units`) with one `CoverageUsage(code=...)` per code, and allow the codes' families in `legacy_constraint` (`LegacyConstraint(allowed_families=..., forbidden_codes=...)`). Once the manifest declares lines, the usages must be exactly the codes the constraint admits: every code of an allowed family that is not forbidden. A manifest without lines is not checked against its constraint. That is the scaffold's starting state, so widening `allowed_families` before adding lines reports nothing; the mismatch fails only when the first line is added. Add the lines and the families in the same edit. A usage may narrow the catalog shape (`shape_override`) but never widen it, attaches only at the definition's levels, and may add `product_aliases` that no other product sends to a different code.
- **A code no family defines.** There are no product-owned definitions yet: the registry reads definitions only from the catalog family modules. Add the definition to the family module that fits, or to a new family module listed in `iter_families()`, with the next free `legacy_registry_index`, and select it only in this product's manifest. This is a shared change. Every policy type without a constraint (most legacy stubs and unscoped runs) is sent the whole registry, so it rotates `CACHE_VERSION` and changes the legacy snapshot. Every enabled product whose constraint allows that family must then add a usage for the code or forbid it, or the library import fails with `RegistryConflictError`. Commercial Auto allows every family today, and Personal Auto allows most of them, so a new code in an existing family edits their manifests: their own product digests and cached results move, though their replay hashes, request digests and parity hashes need not. The new code also fails tests that pin existing values, while the new product is still disabled: the frozen validation matrices of both products (`tests/products/test_validation_rules.py`, which iterate the whole registry), the catalog code count and the probes built on it (`tests/catalog/test_registry_parity.py`), the pins of Commercial Auto's `forbidden_codes` (`tests/products/test_isolation.py` and `tests/products/test_product_cache.py`), and, for a new family module, the module count in `tests/catalog/test_registry_builder.py::test_catalog_modules_import_only_the_catalog`. Give the reason for each in the pull request. A new family value is also missing from the response schemas' family enum (`_FAMILY_ENUM` in `policyextract/prompting/schemas.py`), and adding it there changes every product's request contract. Both need the maintainer's decision.
- **Vocabulary listings.** A code's vocabulary entry (prompt aliases, audit and candidate patterns) reaches a product through its constraint. `legacy_vocabulary_codes` additionally lists codes whose vocabulary entry names the product, even if the constraint forbids them; a new product normally needs none. A listing changes only this product's vocabulary slice. The legacy stubs and unscoped runs carry their own explicit listing (`unconstrained_vocabulary_codes` in `policyextract/products/legacy_stubs/manifest.py`).

`build_registry` runs when the library is imported, so a conflict makes the import fail with `RegistryConflictError`, whose message names the module or both modules. It refuses:

- a code defined twice, or a legacy index used twice;
- vocabulary data without a vocabulary index;
- an alias that resolves to two codes;
- a usage of an unknown code, a usage listed twice, a usage outside the definition's levels, or one that widens the shape;
- usages that differ from what the constraint admits (checked only when the manifest declares lines);
- unknown families or codes in the constraint, or a bad vocabulary listing;
- an unknown capability flag;
- an enabled product without validators;
- a hook reference that is not `policyextract.module:attribute`;
- a version that is not semver;
- a product declared twice.

While the product is disabled, the contract test builds the registry the product would get once listed, so `.\.venv\Scripts\python.exe -m pytest tests/products/test_registry_contract.py -q -k <product>` reports these conflicts before you enable it.

### 3. Declare capabilities

Shared code never compares a policy type with product ids. It asks `has_capability(policy_type, FLAG)` and `schema_family(policy_type)` in `policyextract/registry/capabilities.py`. A product opts into shared behaviour by listing flags from `CAPABILITY_FLAGS` in its manifest's `capabilities`, for example `vehicle_schedule` for the local-text coverage candidates bound to a vehicle schedule. So adding or changing a product is an edit in its own package plus the registration lines. `tests/products/test_shared_code_names.py` fails on a product id, of an enabled or a disabled package, in a string literal or import of shared code. If no flag covers a behaviour, add a flag to `capabilities.py` and test it at the shared site, never a product-id branch. That is a shared change and rotates `CACHE_VERSION`. `tests/products/test_capabilities.py` freezes each flag's holders, so update it for the flags the product lists.

### 4. Write the schema, prompts and routing hints

- **Schema.** `schema.py` starts from the shared classification, declarations and coverage-row pieces; add the product's own fields there. `apply_parsed_extraction` (`policyextract/pipeline/extraction_postprocess.py`) copies the shared sections (`policy`, `compliance`, `coverages`, `vehicles`, `drivers`, and `coi_summary` for that goal) from the provider's response, and `assemble_extraction_result` (`policyextract/pipeline/extraction_assembly.py`) builds the result from them. To preserve additional product-specific top-level sections, declare `product_data_keys: tuple[str, ...]` or implement `extract_product_data(raw_payload) -> dict | None` on the product profile (`policyextract/products/product_profiles.py`); non-empty results are carried on `payload["product_data"]` and surfaced on `ExtractionResult.product_data` while leaving Commercial Auto and Personal Auto payloads unchanged. Any other undeclared top-level section is dropped. Check with a replay case (step 8) that every requested field reaches the result. Key order is part of the request contract. An enabled product is its own schema family. The legacy stubs and unscoped runs are sent the schema and prompt output contract of the product their manifest names in `schema_family` (Commercial Auto today), so that product's schema is a shared input.
- **Prompts.** `prompts.py` returns a `FullPolicyPromptSpec`. Write the scope block for the product's documents; keep `output_keys` in step with the schema's top-level keys.
- **Routing hints.** Add `PolicyTextHint(policy_type=..., phrase_groups=...)` values to `POLICY_TEXT_HINTS` in `routing.py`. A hint matches when one phrase of every group occurs in the lowercased early-page text. Keep the module declarative (imports, assignments and function definitions only). Hints take effect only once they are placed in `POLICY_LINE_HINTS` (step 7), where their order decides between products. The user's selection still wins over any hint.

### 5. Write the validators

Replace the skeleton in `validators.py` with deterministic checks, usually composed from `policyextract/validation/rules.py`. A `ProductRules` value says how the product applies the shared rules: required fields (`RequiredField`), date formats, VIN and coverage-shape options, and a static message for a coverage the product does not allow. `validate_with_rules(final_result, context, rules)` runs them; add product checks after it. Findings carry static messages and never echo a policy value. Register any new reason code with `register_validation_code`. Then replace the placeholder test in `tests/products/<product>/test_validators.py` with tests of the real checks on synthetic payloads. The placeholder fails while `VALIDATORS_NOT_WRITTEN` is still reported. The manifest must name at least one validator; the registry refuses an enabled product without one.

### 6. Understand the cache identity

Each enabled product has its own cache digest (`product_module_identity` in `policyextract/pipeline/cache_version.py`). It covers the product id and `VERSION`, every file of its package (subpackages included; bytecode, `__pycache__` and hidden files are skipped), code its profile names in `external_hash_files`, its full-policy prompt, its response schema and its slice of the coverage views. Editing any of them invalidates only that product's cached results. Product files must be UTF-8.

The shared `CACHE_VERSION` covers the shared code and data, and what the legacy stubs and unscoped runs are sent. Three couplings let a product edit rotate it, and with it every product's cached results:

1. **Schema family:** the full-policy schema and prompt output contract of the product the legacy stubs name in `schema_family`.
2. **Routing inputs:** every enabled product's `routing.py`, its profile's routing hooks (`matches_policy_text`, `matches_fallback_policy_text`) and `supported_document_types`, and the hints in `POLICY_LINE_HINTS`, because they decide which product reads a document.
3. **Shared cross-product lookups:** `_SHARED_CROSS_PRODUCT_LOOKUPS`, today Commercial Auto's RENTAL patterns, which shared normalization reads for every policy type's results.

Enabling a product rotates `CACHE_VERSION` too: `policyextract/products/product_profiles.py` is a hashed shared file, and the routing inputs gain the product. It also changes the contract fingerprint, which covers every enabled product's version (see "Contract identity"). Record both and their cause in the pull request.

### 7. Enable the product

Enable it in one reviewed change, once the validators, schema, prompts and hints are real and the classifier enum lists the product (item 3):

1. In `policyextract/registry/__init__.py`, import the manifest module in `default_manifest_sources()` and add it to `modules` after the enabled products and before `legacy_stubs`. The order is the product order of the generated views, so keep the existing products' order.
2. In `policyextract/products/product_profiles.py`, import `<PRODUCT>_PROFILE` and add it to the profiles passed to `_profiles_for_enabled_products`, then place the product's hints in `POLICY_LINE_HINTS`. The registry refuses an enabled product without a profile, and a profile without an enabled manifest.
3. When the product replaces a legacy stub, remove the stub's manifest, scope block (`SCOPE_BLOCKS` in `legacy_stubs/prompts.py`) and hint (`legacy_stubs/routing.py` and `POLICY_LINE_HINTS`); its id is already in the classifier's `policy_type` enum. Any other product can be enabled only after the maintainer adds it to that enum (`CLASSIFICATION_SCHEMA` in `policyextract/prompting/schemas.py`). Without the entry:
   - the user cannot select the product: the library runner refuses a user policy type outside the enum (`POLICY_TYPE_ENUM`) with "Invalid policy type", and the app offers and accepts only the enum's values (`SUPPORTED_POLICY_TYPE_OVERRIDES` in `core/application/extraction_jobs.py`);
   - a text hint is the only way in, and it is fragile: the product's response schema embeds the classifier schema, so the provider cannot answer with the product id, and any other policy type it answers replaces the hinted one (`apply_parsed_extraction`), so the product's validators do not run; the hint survives only when the provider answers `unknown` or no policy type;
   - `tests/catalog/test_registry_builder.py::test_default_registry_covers_every_classifier_policy_type_once` and `tests/products/test_shared_code_names.py::test_the_product_ids_are_the_classifiers_policy_types` fail, because they pin the manifests to the enum.

   Adding the value changes the request digests of every product, because the classifier schema is part of every full-policy and COI response schema: the replay request digests and parity hashes of the existing products move, the legacy snapshot gains a policy type, and `LEGACY_SCHEMA_FAMILY` in `tests/products/test_capabilities.py` gains the product. It also changes the contract fingerprint, which hashes the enum in its order (maintainer answer to open question 8), so the enum change is versioned by the fingerprint whether or not a product comes with it. That is the maintainer's decision, made before this change.
4. Update the tests that pin the registered products, in the same change. Enabling fails each of these until it is updated; none of them may be loosened to stop pinning:
   - `tests/library/test_pipeline_replay.py`: add replay cases (step 8), list them under `CASES_BY_PRODUCT["<product>"]`, whose keys must equal the registered products, and add the product's case count to `test_cases_by_product_partition_the_cases_exactly`;
   - `tests/library/test_pipeline_rows.py`: a frozen rows file for each new case (step 8);
   - `tests/test_product_profiles.py`: add an `EXPECTED_<PRODUCT>_PARITY_HASHES` dict for the product's request contract to `PARITY_HASHES_BY_PRODUCT` (the isolation tests read it too), and add the product to the registered set in `test_auto_product_profiles_are_registered_and_scope_schemas` and to the enabled ids the subprocess in `test_coverage_ontology_import_is_isolated_from_extraction_package_init` asserts;
   - `tests/products/test_registry_contract.py`: the registered products in registry order (`test_registered_products_are_the_enabled_manifests_in_registry_order`), the products the refusal message names in `test_an_enabled_manifest_without_a_profile_is_refused`, and the `_PROFILES` order the subprocess in `test_the_personal_auto_package_imports_in_any_order` asserts;
   - `tests/catalog/test_registry_builder.py`: the enabled ids in `test_default_registry_covers_every_classifier_policy_type_once`;
   - `tests/products/test_policy_text_hints.py`: the pinned hint order (`LEGACY_LINE_HINT_ORDER`) and the set of hints each package declares (`test_each_package_declares_only_its_own_policy_types`), once the product's hints are in `POLICY_LINE_HINTS`;
   - `tests/products/test_shared_code_names.py`: the product's import in `default_manifest_sources()` is a hit, so add `"<product>": 1` to `ALLOWED[("registry/__init__.py", "default_manifest_sources")]`. Until then `tests/products/test_new_product_scaffold.py::test_shared_code_does_not_name_the_new_product` fails too, because it checks a copy of the live library;
   - `tests/products/test_isolation.py`: write at least three `EDITS` for the product (a prompt-spec, a schema and a manifest edit, each with the parity-hash keys it must change), and add the product to `OTHER_PRODUCT`. `OTHER_PRODUCT` maps each product to one other product, so an entry checks the new product's edits against that one product's frozen values only. With a third product, turn it into a check against every other registered product, in that change; adding one dict entry is not enough;
   - `tests/products/test_product_cache.py`: a pinned and a text-hinted case of the product in `_CASES_OF`, and the product in its own `OTHER_PRODUCT` (the same one-to-one limit);
   - `tests/products/test_capabilities.py`: the product's flags (step 3), and its schema family in `LEGACY_SCHEMA_FAMILY` (item 3);
   - the contract fingerprint pins, because the fingerprint gains the product's `id=version`: `FROZEN_FINGERPRINT` in `tests/library/test_contract_fingerprint.py`, the pins in `tests/test_cache_version.py`, `tests/library/test_knowledge_pins.py` and `tests/test_extraction_strategy.py`, the `config_fingerprint` of every frozen rows file in `tests/library/fixtures/rows/`, and the value in this document's contract identity table. Move each to the new exact value; nothing else in the rows files may change.
5. If the product's constraint, vocabulary listing or an `auto` line changes the generated views, `tests/catalog/test_registry_parity.py` fails and names the section. Check that only the new product's entries moved, and refresh the frozen `tests/catalog/fixtures/legacy_snapshot.json` deliberately in this change, giving the reason. Never refresh it in a change that is meant to move nothing.

### 8. Freeze the hashes

Use the Milestone 1 procedure, written out in the docstring of `tests/library/test_pipeline_replay.py` ("Updating a frozen value on purpose"):

1. Write the product's replay cases: a synthetic PDF text and the recorded provider responses (`ReplayCase` in `CASES`), and a `FROZEN` entry with placeholder values. List their ids in `tests/products/<product>/replay_cases.py` and under `CASES_BY_PRODUCT`, and raise the product's count in `test_cases_by_product_partition_the_cases_exactly`.
2. Add the parity-hash dict with placeholder values.
3. Freeze the rows each new case leaves in the database. `tests/library/test_pipeline_rows.py` runs every case in `CASES` and fails without `tests/library/fixtures/rows/<case>.json`. Run it with `ROWS_ORACLE_DIAGNOSTICS_DIR` set to a directory outside the repository (its docstring), review the observed `<case>.json` of each new case, and copy it into `tests/library/fixtures/rows/`. Only the new cases' files are new. In an existing case's file only `config_fingerprint` may change, and only in the change that enables the product or bumps a version (step 7.4, "Versioning"); any other change means the change is not isolated.
4. Run the tests once with `-vv`, copy the observed values from the failure diff, and run them green:

   ```powershell
   .\.venv\Scripts\python.exe -m pytest tests/library/test_pipeline_replay.py tests/library/test_pipeline_rows.py tests/test_product_profiles.py -vv
   ```

5. Check that no other product's frozen value moved. A moved replay hash, request digest, usage literal, rows file or parity hash of another product means the change is not isolated; fix the change instead of re-freezing that value. Two exceptions: the classifier enum entry (step 7.3) moves every product's request digests by the maintainer's decision, and its values are frozen with that reason, apart from the product's own; and the contract fingerprint moves with every enabled product's version, so `config_fingerprint` moves in every rows file (step 7.4).
6. State the reason for every new or changed frozen value in the pull request.

### 9. Evaluate the product

```powershell
.\.venv\Scripts\python.exe scripts\run_extraction_evaluation.py --product <product>
```

`--product` accepts only enabled products. It evaluates the fixtures of `tests/accuracy_manifest.json` whose `policy_type` is the product, against `tests/accuracy_baselines/<product>.json`. Without that file, the report's `baseline_status` is `baseline_unavailable` and the M07 gate blocks with that reason; the file is written only from the reviewed report of an authorized live run (see "Evaluation"). The cohort fingerprint of a product run covers the manifest's settings and that product's fixtures only, so another product's new fixture does not change it. The report's cohort also records `product`, `product_version` and `catalog_version`. Without `ACCURACY_ALLOW_LIVE=1` the run is provider-free.

### 10. Run the checks

Before the pull request, run the product, isolation, boundary, contract and shared-code-name tests and the oracles on Python 3.12 and 3.14:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/products/<product> tests/products/test_isolation.py tests/products/test_registry_contract.py tests/products/test_shared_code_names.py -q
.\.venv\Scripts\python.exe -P -m pytest tests/library/test_import_boundary.py tests/products/test_product_boundaries.py -q
.\.venv\Scripts\python.exe -m pytest tests/library tests/catalog tests/products tests/test_product_profiles.py tests/test_cache_version.py -q
.\.venv\Scripts\python.exe -m ruff check policyextract\products\<product> tests\products\<product>
```

Then run the closure suite (above).

### Versioning

`VERSION` holds the product's semver version, and the contract test checks that every manifest of the package carries it. Bump it in the change that alters what the product sends or returns: a patch for a fix that keeps its request and result shape, a minor version for an addition (a coverage usage, a schema field, a document type), and a major version for a change that breaks what readers of its results rely on. The version is part of the product's cache digest and of its evaluation cohort, so a bump invalidates only that product's cached results and is recorded with its baselines. The version is also part of the contract fingerprint, so a bump changes the fingerprint every result reports: move the fingerprint pins listed in step 7.4 to the new exact value in the same change and record the old and new value. The catalog has its own `CATALOG_VERSION` in `policyextract/catalog/__init__.py`, and the library its `__version__`; a bump of either changes the fingerprint the same way.

## Privacy and operational boundaries

The current pipeline sends the uploaded PDF to Gemini through the adapter after local validation. The main branch does not include an identifier-redaction stage, so policy identifiers in the uploaded document are visible to the provider. Any future redaction belongs at the provider boundary, before upload. Don't send customer documents to another OCR or AI service as a workaround without explicit authorization. Never log or paste policy numbers, VINs, names, addresses, license numbers, raw provider responses, or PDF bytes into telemetry, tickets, or test output.

## Evidence

| Concern | Authority |
| --- | --- |
| Pipeline composition and lifecycle | [`policyextract/pipeline/runner.py`](../policyextract/pipeline/runner.py), [`modules/extraction/pipeline.py`](../modules/extraction/pipeline.py) (the application's hooks), [`modules/extraction/entry.py`](../modules/extraction/entry.py) |
| Public API, result shape and error mapping | [`policyextract/__init__.py`](../policyextract/__init__.py), [`policyextract/api.py`](../policyextract/api.py), [`policyextract/result.py`](../policyextract/result.py), [`policyextract/resources/result.schema.json`](../policyextract/resources/result.schema.json), [`tests/library/test_public_api.py`](../tests/library/test_public_api.py) |
| Testing helpers and the demo | [`policyextract/testing/`](../policyextract/testing/) |
| Wheel packaging and the isolated check | [`packaging/policyextract/`](../packaging/policyextract/), [`scripts/build_library.py`](../scripts/build_library.py), [`scripts/check_library_isolated.py`](../scripts/check_library_isolated.py) |
| Routing and taxonomy | [`policyextract/routing.py`](../policyextract/routing.py), [`policyextract/taxonomy.py`](../policyextract/taxonomy.py) |
| Product profiles | [`policyextract/products/product_profiles.py`](../policyextract/products/product_profiles.py), [`policyextract/products/commercial_auto/`](../policyextract/products/commercial_auto/), [`policyextract/products/personal_auto/`](../policyextract/products/personal_auto/) |
| Product modules: catalog, registry, scaffold and package contract | [`policyextract/catalog/`](../policyextract/catalog/), [`policyextract/registry/`](../policyextract/registry/), [`scripts/new_product.py`](../scripts/new_product.py), [`tests/products/`](../tests/products/) |
| Provider boundary and Gemini adapter | [`policyextract/providers/base.py`](../policyextract/providers/base.py), [`policyextract/providers/gemini.py`](../policyextract/providers/gemini.py) (application adapter [`modules/extraction/gemini_transport.py`](../modules/extraction/gemini_transport.py)) |
| Contract identity and cache version | [`policyextract/contract.py`](../policyextract/contract.py), [`policyextract/resources/carrier_hints.json`](../policyextract/resources/carrier_hints.json), [`policyextract/pipeline/cache_version.py`](../policyextract/pipeline/cache_version.py) |
| Coverage ontology, normalization, limits and display | [`policyextract/ontology/`](../policyextract/ontology/), [`policyextract/products/commercial_auto/ontology.py`](../policyextract/products/commercial_auto/ontology.py) |
| Canonical content model | [`policyextract/model/`](../policyextract/model/) |
| Redaction helpers | [`policyextract/_redaction.py`](../policyextract/_redaction.py) |
| Library import boundary and parity oracles | [`tests/library/`](../tests/library/), [`tests/test_product_profiles.py`](../tests/test_product_profiles.py) |
| Validation and review disposition | [`policyextract/validation/`](../policyextract/validation/), [`policyextract/products/commercial_auto/validators.py`](../policyextract/products/commercial_auto/validators.py), [`policyextract/products/personal_auto/validators.py`](../policyextract/products/personal_auto/validators.py) |
| Evaluation harness | [`modules/extraction/evaluation/`](../modules/extraction/evaluation/), [`tests/accuracy_harness.py`](../tests/accuracy_harness.py) |
