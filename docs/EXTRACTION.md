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

## Provider boundary and contract identity

`StructuredGenerationRequest` and `StructuredGenerationResult` are the neutral provider boundary in `policyextract/providers/base.py` (re-exported by `policyextract.providers` and by `modules/extraction/provider.py`). Gemini SDK objects are confined to `policyextract/providers/gemini.py` (`GeminiProvider`); `google-genai` is an optional dependency of the library, and `policyextract.providers` does not import the adapter. The adapter owns uploaded-file references, sets deterministic generation temperature and a fixed system instruction, reports usage and asks for budget through a `UsageMeter` (`policyextract/hooks.py`), and retries retryable provider failures up to two times. `modules/extraction/gemini_transport.py` is a partial shim: its `GeminiTransport` builds the provider with a `DatabaseUsageMeter` (`modules/extraction/host_hooks.py`), which records usage and enforces the daily provider budget (`EXTRACTION_DAILY_BUDGET`), and bounds each request by `GEMINI_REQUEST_TIMEOUT_SECONDS`.

The current contract identity is defined in [`policyextract/contract.py`](../policyextract/contract.py) (re-exported by `core/extraction_contract.py`):

| Field | Current value |
| --- | --- |
| Routing model | `gemini-3.1-flash-lite` |
| Extraction model | `gemini-3.1-flash-lite` |
| Thinking level | `minimal` |
| Contract version | `2026.09.30.1` |
| Library version | `0.1.0` (`policyextract.__version__`) |
| Fingerprint | `cc67e3fbebde2be4`. Derived from the values above, the digest of the packaged `policyextract/resources/carrier_hints.json` (kept byte-identical to `data/carrier_hints.json` by `tests/library/test_moved_knowledge.py`), and, since Milestone 4, `CATALOG_VERSION`, every enabled product's version and the classifier's `policy_type` enum in its order. A library, catalog or product version bump, or a new classifier policy type, changes it (`tests/library/test_contract_fingerprint.py`) |

Each durable `ExtractionRun` is created before a provider call when persistence is available. It records contract/model identity, route, goal, status, bounded step metadata, token/cost/latency totals, and optional saved entity links. It does not store raw PDFs, raw model responses, or sensitive policy values in run metadata. Provider usage is accounted in `api_usage` and grouped by correlation ID.

## Library public API

`policyextract` exports `Extractor`, `ExtractorConfig`, `ExtractionResult`, `Disposition`, `Finding`, `RoutingInfo`, `Usage`, `ContractIdentity`, `result_json_schema`, `__version__` / `LIBRARY_VERSION`, the library errors and the host hook protocols with their defaults (`policyextract/__init__.py`; the names load on first use, so `import policyextract` imports no pipeline and no provider SDK). `Extractor(provider, *, config=None, usage_meter=None, observer=None, cache=None).extract(pdf_bytes, *, product=None, document_type=None, force_refresh=False, correlation_id=None, progress=None)` runs the library runner unchanged (`policyextract/api.py`). Each call builds its own pipeline and provider wrapper, so one `Extractor` serves concurrent calls; the provider and hooks it holds must be thread-safe themselves.

`ExtractionResult.payload` is the runner's data dictionary, unchanged. The disposition comes from `derive_system_review_from_payload`, the findings from the payload's `validation` metadata (or one system finding when that metadata is missing or malformed), `policy` is `content_from_normalized_payload(payload)` for the `full_policy` goal, and `usage` counts this call's provider requests, tokens and retries. `to_dict()` returns the `policyextract-result/v1` shape described by `policyextract/resources/result.schema.json`, which `tests/library/test_public_api.py` regenerates and compares. Its `product_data` key is reserved for product-specific sections and is always `null` today.

Failures raise library errors whose text is the runner's error string: `InvalidRequestError` (an unknown product or document type; also a `ValueError`), `UnsupportedMediaError`, `PageLimitExceeded`, `UnsafePdfError`, and for `Extraction Error: ...` a `ProviderBudgetExceeded` or `ProviderError` when the provider raised (the provider's exception is the `__cause__`), else `ExtractionError`. A PDF over `ExtractorConfig.max_file_bytes` raises `UnsupportedMediaError` before the runner starts. The outcomes some documents are expected to have return a result with `extractable=False`, `disposition=REVIEW` and one finding: `NON_EXTRACTABLE` (a quote or another skipped document type), `EXTRACTION_PARSE_ERROR` and `UNKNOWN_POLICY_TYPE`. The table in `policyextract/api.py` is the full mapping. For a non-extractable document this differs from the app's system review, which gives the same payload `BLOCK` with `NON_EXTRACTABLE` (`derive_system_review_from_payload`); the library follows the ExecPlan's `REVIEW` until the maintainer decides otherwise.

The application's `process_pdf` (`modules/extraction/entry.py`) is a thin wrapper over this API. It builds an `Extractor` with the application's config (`app_extractor_config()` with `allow_unevaluated_routes=True`), `DatabaseUsageMeter` and `DatabaseRunObserver`, and converts the result back to the `(data, usage, error)` tuple the application has always received: a library error becomes its `str()`, the two REVIEW outcomes for a parse error and an unknown policy type become `Extraction Parse Error` and `Unknown Policy Type`, and `usage` is the runner's own dictionary. Two protected `Extractor` seams, `_new_pipeline` and `_run_pipeline`, let it keep the application's runner subclass (`modules/extraction/pipeline.py`: the sandboxed PDF reader, the local result cache, the actor and the pre-read document); they are not part of the public API. `process_pdf` never refuses a PDF by size (uploads are capped before it), and if the runner finished but building the typed result failed, it returns the runner's tuple. `tests/test_extraction_entry_library.py` drives every failure case, every replay case and every row-oracle scenario through `process_pdf` and requires today's strings, payloads, usage and rows.

`policyextract.testing` ships provider-free helpers for code that uses the library: `ReplayProvider` (replays recorded responses by request type, with no network, SDK or clock), `build_text_pdf` (a deterministic one-page PDF with known text), the three synthetic replay fixtures as package resources (`replay_fixture(name)` for `commercial_auto_dec`, `commercial_auto_coi` and `personal_auto_dec`: the recorded response, the PDF lines it answers and the product and document type to pin) and `demo_extraction()`. The demo runs the Commercial Auto declarations fixture through an `Extractor` with no API key, no network connection and no cache, and returns `disposition=PASS product=commercial_auto document_type=declarations_page coverages=3 provider_calls=1`. The replay oracle (`tests/library/test_pipeline_replay.py`) reads the same fixtures, so their replay hashes guard them; `tests/library/support/` holds compatibility re-exports until Milestone 9.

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

## Adding a product module

A product module is a package under `policyextract/products/<product>/` that owns one product's coverage selection, response schema, prompt pieces, routing hints, validators and version. Products never import each other, and shared library code never names a product. A new product starts disabled and is enabled in one reviewed change. Run the commands below from the repository root; replace `<product>` with the new id. Use synthetic data only, and write prompts, schemas and docs in our own words: never copy form text, standard schemas, element names or code lists.

Two limits of today's pipeline decide whether a product can be finished with this recipe; both wait for the maintainer:

- **The classifier enum.** A product can be enabled only once the classifier's `policy_type` enum (`CLASSIFICATION_SCHEMA` in `policyextract/prompting/schemas.py`) lists it. Adding a value changes every product's request digests, so it is the maintainer's decision. A product that replaces a legacy stub is already listed. See step 7.3.
- **Result sections.** Only the shared result sections reach the stored result. A product whose documents need a top-level section of their own needs a shared assembly change first. See step 4.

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

The second command still prints only the enabled products. The third prints the same values as before the scaffold (run it before too). The contract test checks the new package in the `disabled` state (`test_every_product_package_meets_the_package_contract[<product>]`). Four failures are expected while the package is new, and the script names them: the placeholder test, and three tests that pin the package set or the library's module inventory:

- `tests/products/test_product_boundaries.py::test_the_product_packages_are_the_registered_products_and_the_legacy_stubs`
- `tests/catalog/test_registry_builder.py::test_manifests_import_only_the_catalog_types`
- `tests/library/test_moved_knowledge.py::test_every_moved_library_module_has_an_identity_test`

Update those three in the change that adds the package. If the script also printed a `Note:` line, the id occurs as a whole word in a string literal of shared library code, and `tests/products/test_shared_code_names.py` fails at once, while the package is still disabled. The Note says which case applies:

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

- **Schema.** `schema.py` starts from the shared classification, declarations and coverage-row pieces; add the product's own fields there. Only the shared top-level sections reach the stored result today: `apply_parsed_extraction` (`policyextract/pipeline/extraction_postprocess.py`) copies `policy`, `compliance`, `coverages`, `vehicles` and `drivers` (and `coi_summary` for that goal) from the provider's response, and `assemble_extraction_result` (`policyextract/pipeline/extraction_assembly.py`) builds the result from them, so the result also carries the Commercial-Auto-shaped `compliance`, `vehicles` and `drivers` keys. Any other top-level section is asked for, paid for and dropped, and no profile hook can keep it. Put product fields inside those sections, and check with a replay case (step 8) that they reach the result, or leave them out; a product section of its own needs a shared assembly change, which is the maintainer's decision and changes the result shape. Key order is part of the request contract. An enabled product is its own schema family. The legacy stubs and unscoped runs are sent the schema and prompt output contract of the product their manifest names in `schema_family` (Commercial Auto today), so that product's schema is a shared input.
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

Enabling a product rotates `CACHE_VERSION` too: `policyextract/products/product_profiles.py` is a hashed shared file, and the routing inputs gain the product. Record the rotation and its cause in the pull request.

### 7. Enable the product

Enable it in one reviewed change, once the validators, schema, prompts and hints are real and the classifier enum lists the product (item 3):

1. In `policyextract/registry/__init__.py`, import the manifest module in `default_manifest_sources()` and add it to `modules` after the enabled products and before `legacy_stubs`. The order is the product order of the generated views, so keep the existing products' order.
2. In `policyextract/products/product_profiles.py`, import `<PRODUCT>_PROFILE` and add it to the profiles passed to `_profiles_for_enabled_products`, then place the product's hints in `POLICY_LINE_HINTS`. The registry refuses an enabled product without a profile, and a profile without an enabled manifest.
3. When the product replaces a legacy stub, remove the stub's manifest, scope block (`SCOPE_BLOCKS` in `legacy_stubs/prompts.py`) and hint (`legacy_stubs/routing.py` and `POLICY_LINE_HINTS`); its id is already in the classifier's `policy_type` enum. Any other product can be enabled only after the maintainer adds it to that enum (`CLASSIFICATION_SCHEMA` in `policyextract/prompting/schemas.py`). Without the entry:
   - the user cannot select the product: the library runner refuses a user policy type outside the enum (`POLICY_TYPE_ENUM`) with "Invalid policy type", and the app offers and accepts only the enum's values (`SUPPORTED_POLICY_TYPE_OVERRIDES` in `core/application/extraction_jobs.py`);
   - a text hint is the only way in, and it is fragile: the product's response schema embeds the classifier schema, so the provider cannot answer with the product id, and any other policy type it answers replaces the hinted one (`apply_parsed_extraction`), so the product's validators do not run; the hint survives only when the provider answers `unknown` or no policy type;
   - `tests/catalog/test_registry_builder.py::test_default_registry_covers_every_classifier_policy_type_once` and `tests/products/test_shared_code_names.py::test_the_product_ids_are_the_classifiers_policy_types` fail, because they pin the manifests to the enum.

   Adding the value changes the request digests of every product, because the classifier schema is part of every full-policy and COI response schema: the replay request digests and parity hashes of the existing products move, the legacy snapshot gains a policy type, and `LEGACY_SCHEMA_FAMILY` in `tests/products/test_capabilities.py` gains the product. That is the maintainer's decision, made before this change.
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
   - `tests/products/test_capabilities.py`: the product's flags (step 3), and its schema family in `LEGACY_SCHEMA_FAMILY` (item 3).
5. If the product's constraint, vocabulary listing or an `auto` line changes the generated views, `tests/catalog/test_registry_parity.py` fails and names the section. Check that only the new product's entries moved, and refresh the frozen `tests/catalog/fixtures/legacy_snapshot.json` deliberately in this change, giving the reason. Never refresh it in a change that is meant to move nothing.

### 8. Freeze the hashes

Use the Milestone 1 procedure, written out in the docstring of `tests/library/test_pipeline_replay.py` ("Updating a frozen value on purpose"):

1. Write the product's replay cases: a synthetic PDF text and the recorded provider responses (`ReplayCase` in `CASES`), and a `FROZEN` entry with placeholder values. List their ids in `tests/products/<product>/replay_cases.py` and under `CASES_BY_PRODUCT`, and raise the product's count in `test_cases_by_product_partition_the_cases_exactly`.
2. Add the parity-hash dict with placeholder values.
3. Freeze the rows each new case leaves in the database. `tests/library/test_pipeline_rows.py` runs every case in `CASES` and fails without `tests/library/fixtures/rows/<case>.json`. Run it with `ROWS_ORACLE_DIAGNOSTICS_DIR` set to a directory outside the repository (its docstring), review the observed `<case>.json` of each new case, and copy it into `tests/library/fixtures/rows/`. Only the new cases' files are new; a changed file of an existing case means the change is not isolated.
4. Run the tests once with `-vv`, copy the observed values from the failure diff, and run them green:

   ```powershell
   .\.venv\Scripts\python.exe -m pytest tests/library/test_pipeline_replay.py tests/library/test_pipeline_rows.py tests/test_product_profiles.py -vv
   ```

5. Check that no other product's frozen value moved. A moved replay hash, request digest, usage literal, rows file or parity hash of another product means the change is not isolated; fix the change instead of re-freezing that value. The one exception is the classifier enum entry (step 7.3): it moves every product's request digests by the maintainer's decision, and its values are frozen with that reason, apart from the product's own.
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

`VERSION` holds the product's semver version, and the contract test checks that every manifest of the package carries it. Bump it in the change that alters what the product sends or returns: a patch for a fix that keeps its request and result shape, a minor version for an addition (a coverage usage, a schema field, a document type), and a major version for a change that breaks what readers of its results rely on. The version is part of the product's cache digest and of its evaluation cohort, so a bump invalidates only that product's cached results and is recorded with its baselines. The catalog has its own `CATALOG_VERSION` in `policyextract/catalog/__init__.py`.

## Privacy and operational boundaries

The current pipeline sends the uploaded PDF to Gemini through the adapter after local validation. The main branch does not include an identifier-redaction stage; see [`IDENTIFIER_PROTECTION.md`](IDENTIFIER_PROTECTION.md) for the current status of that design. Never log or paste policy numbers, VINs, names, addresses, license numbers, raw provider responses, or PDF bytes into telemetry, tickets, or test output.

## Evidence

| Concern | Authority |
| --- | --- |
| Pipeline composition and lifecycle | [`policyextract/pipeline/runner.py`](../policyextract/pipeline/runner.py), [`modules/extraction/pipeline.py`](../modules/extraction/pipeline.py) (the application's hooks), [`modules/extraction/entry.py`](../modules/extraction/entry.py) |
| Routing and taxonomy | [`policyextract/routing.py`](../policyextract/routing.py), [`policyextract/taxonomy.py`](../policyextract/taxonomy.py) |
| Product profiles | [`policyextract/products/product_profiles.py`](../policyextract/products/product_profiles.py), [`policyextract/products/commercial_auto/`](../policyextract/products/commercial_auto/) |
| Product modules: catalog, registry, scaffold and package contract | [`policyextract/catalog/`](../policyextract/catalog/), [`policyextract/registry/`](../policyextract/registry/), [`scripts/new_product.py`](../scripts/new_product.py), [`tests/products/`](../tests/products/) |
| Provider boundary and Gemini adapter | [`policyextract/providers/base.py`](../policyextract/providers/base.py), [`policyextract/providers/gemini.py`](../policyextract/providers/gemini.py) (application shim [`modules/extraction/gemini_transport.py`](../modules/extraction/gemini_transport.py)) |
| Contract identity and cache version | [`policyextract/contract.py`](../policyextract/contract.py), [`policyextract/resources/carrier_hints.json`](../policyextract/resources/carrier_hints.json), [`policyextract/pipeline/cache_version.py`](../policyextract/pipeline/cache_version.py) |
| Coverage ontology, normalization, limits and display | [`policyextract/ontology/`](../policyextract/ontology/), [`policyextract/products/commercial_auto/ontology.py`](../policyextract/products/commercial_auto/ontology.py) |
| Canonical content model | [`policyextract/model/`](../policyextract/model/) |
| Redaction helpers | [`policyextract/_redaction.py`](../policyextract/_redaction.py) |
| Library import boundary and parity oracles | [`tests/library/`](../tests/library/), [`tests/test_product_profiles.py`](../tests/test_product_profiles.py) |
| Validation and review disposition | [`policyextract/validation/`](../policyextract/validation/), [`policyextract/products/commercial_auto/validators.py`](../policyextract/products/commercial_auto/validators.py) |
| Evaluation harness | [`modules/extraction/evaluation/`](../modules/extraction/evaluation/), [`tests/accuracy_harness.py`](../tests/accuracy_harness.py) |
