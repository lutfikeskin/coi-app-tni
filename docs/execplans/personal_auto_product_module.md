# Make Personal Auto a first-class extraction product module

This ExecPlan is a living document. Keep its `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` current under [`docs/execplans/PLANS.md`](PLANS.md).

Status (2026-11-28): this plan is folded into [`extraction_library.md`](extraction_library.md), Milestone 3d ("product modules and coverage catalog"). Personal Auto is the first product built under that milestone's module layout. Read this plan with these changes:

- **Paths.** Every `modules/extraction/...` path below means its `policyextract/...` equivalent after the library's pure moves (Milestones 2 and 3b). The product package is `policyextract/products/personal_auto/`, not `modules/extraction/products/personal_auto/`.
- **Package layout.** It is the one settled in Milestone 3d's design note (`docs/execplans/extraction_product_design.md`). The proposal is a `coverages.py` that references shared coverage families in `policyextract/coverages/shared/` instead of a local `ontology.py`, plus a `VERSION` file and the explicit registration rules.
- **Frozen hashes.** Milestone 1a's step is already done: `EXPECTED_PERSONAL_AUTO_PARITY_HASHES` and the Personal Auto replay cases were committed in the library's Milestone 1 (PR #166).
- **Milestones 1b to 3** below run as part of library Milestone 3d, Phase 3. Milestone 4, the measured baseline, stays blocked on reviewed, de-identified documents.
- **Where to record progress.** In both plans, until this one is complete.

## Purpose / Big Picture

Today the extraction pipeline has one real product module, Commercial Auto, and one placeholder, Personal Auto. Commercial Auto owns its response schema, prompt wording, routing hints, coverage ontology, deterministic validators and targeted verification inside a single package, `modules/extraction/products/commercial_auto/`. Personal Auto is registered as a generic stand-in object whose product knowledge is scattered through shared files, and it performs no deterministic validation at all, so every personal auto extraction is reported as `PASS` regardless of what the model returned.

After this plan, Personal Auto lives in its own package, `modules/extraction/products/personal_auto/`, built to the same shape as Commercial Auto. Shared extraction code no longer contains the literal string `personal_auto` in product-specific branches. Personal auto extractions receive the same structural checks as commercial ones, so a malformed VIN or a cargo coverage on a personal policy sends the result to review instead of passing silently. Finally, adding a third product (General Liability, Businessowners, and so on) becomes a directory copy plus one registry line, because the cache version, the routing hints and a contract test all derive from the registry instead of hardcoding product names.

A user sees this working in three ways. Uploading a personal auto declarations page through Process Policies produces the same extraction as before the change (proved by frozen prompt and schema hashes, not by eye). Uploading a personal auto document with an invalid VIN now shows a `BLOCK` disposition with the reason code `INVALID_VIN` in the review screen instead of `PASS`. And running the focused test suite named in each milestone passes.

## Progress

- [x] (2026-10-23) Surveyed the current state: product seam, Commercial Auto reference module, scattered Personal Auto branches, missing validators, empty evaluation manifest. Findings are recorded under Context and Orientation.
- [x] (2026-10-23) Wrote this plan and registered it in `docs/execplans/README.md`.
- [x] (2026-11-28) Milestone 1a: Personal Auto prompt and schema parity hashes and replay cases were frozen and committed as part of the extraction library's Milestone 1 (PR #166).
- [ ] Milestone 1b: create `modules/extraction/products/personal_auto/` (schema, prompts, routing, ontology, profile) and move the product knowledge out of shared files with hashes unchanged.
- [ ] Milestone 1c: remove `AutoProductProfile`, update documentation, open and merge the Milestone 1 pull request.
- [ ] Milestone 2: extract product-neutral validation rules into `modules/extraction/validation/rules.py`, compose Commercial Auto from them with identical findings, add Personal Auto validators, open and merge the pull request.
- [ ] Milestone 3: derive cache-version inputs and routing membership from the registry, add the product-contract test, document the package layout, open and merge the pull request.
- [ ] Milestone 4: promote reviewed, deidentified personal auto fixtures into `tests/accuracy_manifest.json` and record a sanitized baseline. Blocked on the repository owner supplying deidentified documents.

## Surprises & Discoveries

- Observation: Personal Auto has no deterministic validation. `AutoProductProfile.validate_result` returns an empty `ValidationResult`, and `derive_system_review_disposition` treats a valid zero-finding result as `PASS`.
  Evidence: `modules/extraction/product_profiles.py` lines 30 to 62 and `modules/extraction/validation/result.py`, docstring of `derive_system_review_disposition`: "a valid zero-finding result passes".
- Observation: The coverage-mapping rule "On personal auto, Uninsured/Underinsured Motorists Bodily Injury maps to UM_BI" is emitted for every policy type, not only personal auto. Moving it into the personal module would change the Commercial Auto prompt hash.
  Evidence: `modules/extraction/prompts.py`, the `coverage_block` string inside `get_extract_all_prompt` has no `is_personal_auto` guard.
- Observation: The evaluation manifest has no fixtures for any product, so accuracy parity cannot be measured; only prompt and schema parity can be proved.
  Evidence: `tests/accuracy_manifest.json` contains `"fixtures": []`.
- Observation: Registry iteration order is routing priority. `match_registered_policy_text` walks `_PROFILES` in dictionary order, and `personal_auto` is listed first, which today has no effect only because the placeholder profile has no `matches_policy_text` method.
  Evidence: `modules/extraction/product_profiles.py` lines 65 to 68 and 93 to 99.

## Decision Log

- Decision: Milestone 1 is a pure move. Its acceptance is that frozen SHA-256 hashes of the personal auto full-policy prompt (pinned and unpinned), the personal auto response schema and the personal auto compact registry are byte-identical before and after, and that the existing Commercial Auto hashes in `tests/test_product_profiles.py` are untouched.
  Rationale: There is no accuracy baseline to fall back on. The Commercial Auto module landed the same way (commit `1b7bd3c`), and frozen hashes are the only parity evidence this repository can produce without a live provider run.
  Date/Author: 2026-10-23 / Claude with repository owner
- Decision: The shared UM_BI coverage-mapping sentence stays in the shared coverage block in Milestone 1. Relocating it is a prompt change that needs evaluation evidence and belongs after Milestone 4.
  Rationale: Moving it changes the Commercial Auto prompt hash and therefore is not a pure move.
  Date/Author: 2026-10-23 / Claude
- Decision: `get_extract_all_prompt` becomes a parameterized assembler that takes a small `FullPolicyPromptSpec` supplied by the product profile, instead of each product duplicating the full prompt text.
  Rationale: Two near-identical prompt copies would drift. The shared blocks (classification, declarations, null handling, coverage mapping) are product-neutral by design.
  Date/Author: 2026-10-23 / Claude with repository owner
- Decision: `AUTO_POLICY_SCOPE_BLOCK` and the base schema fragments (`_BASE_DECLARATIONS_FIELDS`, `_BASE_COVERAGE_ITEM_PROPS`, `_BASE_VEHICLE_ITEM_PROPS`, `DRIVER_SCHEMA`) stay in shared files as building blocks that both auto products import.
  Rationale: Commercial Auto already composes its scope block and schema from them. They are shared vocabulary, not product knowledge.
  Date/Author: 2026-10-23 / Claude
- Decision: The personal auto `ontology.py` uses string literals for coverage family names and imports nothing from `core`.
  Rationale: `core/coverage_ontology.py` imports product ontology modules. A product ontology that imported `core.coverage_ontology` back would create an import cycle. The Commercial Auto ontology already follows this rule, and `tests/test_product_profiles.py` has import-isolation tests that run in fresh interpreters to catch regressions.
  Date/Author: 2026-10-23 / Claude
- Decision: Registry order becomes an explicit, documented routing priority: `commercial_auto` first, then `personal_auto`. The weak "your car" hint stays a lower-priority fallback through a separate optional profile method, `fallback_policy_text_match`.
  Rationale: Today's `infer_policy_type_hint` checks commercial wording before personal wording, and checks "your car" only after general liability, businessowners and umbrella wording. Both orderings must survive the move.
  Date/Author: 2026-10-23 / Claude
- Decision: Milestone 2 reuses the shared rule severities for Personal Auto unchanged (`ERROR` blocks, `WARNING` requires review).
  Rationale: The rules are structural facts (VIN shape, date order, registry conformance) and do not depend on the product. If real personal auto documents show a high `BLOCK` rate, the first mitigation is a per-product severity override in the personal validators, recorded here when it happens.
  Date/Author: 2026-10-23 / Claude
- Decision: Lines-of-business branches in `core/application/identity_service.py`, `core/application/policy_persistence.py`, `core/customer_resolver.py` and `ACCOUNT_TYPE_BY_POLICY` in `core/application/policy_normalization.py` are out of scope.
  Rationale: Those decide whether a policy is personal or commercial lines for customer and account handling. That is a business concept shared by every commercial product, not extraction behavior, and it must not move into an extraction module.
  Date/Author: 2026-10-23 / Claude with repository owner

## Outcomes & Retrospective

Not started. Fill in at the end of each milestone: what was merged, which tests proved it, what remains.

## Context and Orientation

This section describes the repository as it is before any work on this plan. Everything a contributor needs is here; do not rely on other plans.

The application is a FastAPI web app that extracts structured policy data from uploaded insurance PDFs. Extraction runs through `modules/extraction/pipeline.py`. The pipeline uploads the PDF to the AI provider (Gemini, confined to `modules/extraction/gemini_transport.py`), decides which product and document type it is looking at (routing), asks the model for a structured JSON answer that matches a response schema, assembles the answer into a canonical payload, runs deterministic validation, optionally runs one bounded verification call, and caches the result locally.

A "product" is a line of insurance such as personal auto or commercial auto. A "product profile" is the Python object that tells the pipeline how to handle one product. The contract is the `ExtractionProductProfile` protocol in `modules/extraction/product_profiles.py`. The pipeline resolves a profile with `get_product_profile(policy_type, document_type)` and calls these hooks on it: `response_schema(goal)` for the JSON schema sent to the provider, `compact_registry_json()` for the coverage registry text embedded in the prompt, `build_prompt(goal, **kwargs)` for the prompt itself (optional; when absent the shared builders in `modules/extraction/prompts.py` are used), `matches_policy_text(text)` for deterministic routing hints from early-page text (optional), `policy_scope_block()` for the product-specific prompt paragraph (optional), `validate_result(payload, context, processor)` for deterministic validation, and the `verification_*` family for the single targeted verification pass. Every registered profile is stored in the module-level dictionary `_PROFILES` in that same file; `registered_product_types()` returns its keys.

Commercial Auto is the reference module. Its package `modules/extraction/products/commercial_auto/` contains: `schema.py` (composes `COMMERCIAL_AUTO_FULL_POLICY_SCHEMA` from shared schema fragments), `prompts.py` (its scope paragraph, which is the shared `AUTO_POLICY_SCOPE_BLOCK` plus two commercial lines), `routing.py` (supported document types and `matches_commercial_auto_policy_text`), `ontology.py` (`COMMERCIAL_AUTO_CONSTRAINT`, the list of coverage families the product may emit), `validators.py` (`validate_commercial_auto`, about 600 lines of provider-free checks), `verification.py` (targeted verification), and `profile.py` (`CommercialAutoProductProfile`, which wires the above into the protocol). `core/coverage_ontology.py` does not copy the commercial constraint; its `POLICY_TYPE_CONSTRAINTS["commercial_auto"]` is the very same object imported from the module, and a test asserts identity with `is`.

Personal Auto is not a module. `_PROFILES["personal_auto"]` is `AutoProductProfile("personal_auto")`, a generic dataclass defined in `product_profiles.py`. Its `response_schema` returns `PERSONAL_AUTO_POLICY_SCHEMA` from the shared `modules/extraction/schemas.py`; its `validate_result` returns an empty result; it has no `build_prompt`, `matches_policy_text` or `policy_scope_block`. The product knowledge is in shared files:

- `modules/extraction/schemas.py` defines `PERSONAL_AUTO_DECLARATIONS_SCHEMA`, `PERSONAL_AUTO_COVERAGE_SCHEMA`, `PERSONAL_AUTO_VEHICLE_SCHEMA` and `PERSONAL_AUTO_POLICY_SCHEMA`, each a copy of a base fragment without the commercial extras, and `build_complete_policy_schema` has an `if policy_type == "personal_auto"` branch.
- `modules/extraction/prompts.py`, function `get_extract_all_prompt`, computes `is_personal_auto` and uses it three times: to choose the list of fields that get a `_confidence` sibling (personal auto omits `liability_limit` and `cargo_limit`), to omit the `--- COMPLIANCE (optional) ---` block, and to omit `compliance` from the output-keys line. The helper `_get_policy_scope_block` returns `AUTO_POLICY_SCOPE_BLOCK` for `personal_auto` after first asking a registered profile for `policy_scope_block`.
- `modules/extraction/document_routing.py`, function `infer_policy_type_hint`, first asks registered profiles via `match_registered_policy_text`, then checks cargo wording, then returns `personal_auto` for "personal auto", "personal automobile" or "private passenger auto", then checks general liability, businessowners and umbrella wording, and finally returns `personal_auto` for "your car" together with "automobile policy" or "automobile insurance". Later in `resolve_routing`, line 300, the set literal `{"personal_auto", "commercial_auto"}` decides when a deterministic hint may override a low-confidence classifier.
- `core/coverage_ontology.py` defines `POLICY_TYPE_CONSTRAINTS["personal_auto"]` inline with six allowed families and two forbidden codes, `CARGO_LEGAL_LIAB` and `CARGO_REEFER`.
- `modules/extraction/cache_version.py` imports `PERSONAL_AUTO_POLICY_SCHEMA` directly and lists the five Commercial Auto files by name in `_ASSEMBLY_HASH_FILES` and two more in `_VERIFICATION_HASH_FILES`. `CACHE_VERSION` is an MD5 over prompts, schemas and those file contents; changing any of them rotates the local result cache, which is expected and harmless.

Other shared files test membership in the auto family with the set `{"commercial_auto", "personal_auto"}`: `extraction_assembly.py` (`apply_auto_liability_rules`), `legacy_repairs.py` (`_AUTO_POLICY_TYPES`), `coverage_text_candidates.py`, `extraction_response.py`, and `core/coverage_extraction_vocabulary.py` (`AUTO_POLICY_TYPES`). These describe behavior shared by every auto product and are not moved by this plan; Milestone 3 may replace the literals with a registry query where that is a no-op.

The deterministic validation runtime lives in `modules/extraction/validation/result.py`. A `ValidationFinding` has a severity (`ERROR` or `WARNING`), a reason code from a fixed registry `_CODE_ORDER`, a field path, an entity key and a static message that must never echo document values. `derive_system_review_disposition` turns the findings into `BLOCK` (any error), `REVIEW` (warnings only, or missing metadata) or `PASS` (valid metadata with zero findings). New reason codes must be added to `_CODE_ORDER` or they are rejected as malformed.

Tests that guard this area: `tests/test_product_profiles.py` (registry contents, Commercial Auto frozen hashes in `EXPECTED_PARITY_HASHES`, import isolation in fresh interpreters, `test_personal_auto_does_not_request_unevaluated_verification`), `tests/test_cache_version.py` (including `test_cache_identity_includes_commercial_auto_module_inputs`, which asserts the exact set of Commercial Auto file names in `_ASSEMBLY_HASH_FILES`), `tests/test_document_routing.py` and `tests/test_prompt_routing.py` (hint order, including the State Farm "your car" case), `tests/test_extraction_invoke.py`, `tests/test_extraction_validation.py`, `tests/test_extraction_validation_pipeline.py`, and `tests/test_documentation_contracts.py` (documentation links and authorities).

Documentation that names the current state and must be updated as milestones land: `docs/EXTRACTION.md` (paragraph beginning "Commercial Auto and Personal Auto are registered product profiles" and the cache-version sentence ending "and the Commercial Auto product module"), `docs/ARCHITECTURE.md` line 122 ("Personal Auto uses the shared profile"), and the backlog item in the local-only `docs/ROADMAP.local.md` under P3.

Repository conventions that apply throughout: Python 3.12 with the virtual environment at `.\.venv`; run commands from the repository root with `.\.venv\Scripts\python.exe -m ...`. Ruff is the only linter and formatter; fix issues in files you touch. GitHub Flow: one short-lived branch and one pull request into `main` per milestone. No Co-Authored-By trailers or generated-with footers in commits or pull requests. Never log or paste policy numbers, VINs, names or raw provider responses into tests, docs or tickets; use synthetic values such as the VIN `1HGCM82633A004352` already used in `tests/test_extraction_validation.py`.

## Plan of Work

### Milestone 1: Personal Auto becomes a package with zero behavior change

At the end of this milestone, `modules/extraction/products/personal_auto/` exists with five files, `_PROFILES["personal_auto"]` is a `PersonalAutoProductProfile`, `AutoProductProfile` is deleted, and no shared extraction file branches on the literal `"personal_auto"` for product-specific behavior. The prompt text, response schema and compact registry the provider receives for a personal auto document are byte-identical to today, proved by hashes frozen before the first edit.

Step 1a, freeze the oracle before touching anything. In `tests/test_product_profiles.py`, add a constant `EXPECTED_PERSONAL_AUTO_PARITY_HASHES` and a test `test_personal_auto_request_contract_hashes_remain_frozen` modeled on the existing commercial one. It computes `_sha256_text` of `get_extract_all_prompt("__REGISTRY_PLACEHOLDER__", scoped_policy_type="personal_auto", unreliable_fields=["__UNRELIABLE_FIELD__"])`, of the same call with `user_policy_type="personal_auto"` and `carrier_hints_suffix="__HINT__"`, `_sha256_json` of `get_product_profile("personal_auto").response_schema("full_policy")`, and `_sha256_text` of `get_cached_registry_json("personal_auto")`. Fill the constant with placeholder strings, run the test once, copy the observed values from the assertion diff into the constant, run again to green, and commit that test alone with the message "Freeze Personal Auto prompt and schema parity hashes". Also add a routing-order test that feeds `infer_policy_type_hint` the text "personal auto policy commercial auto coverage part" and asserts `commercial_auto`, and one that feeds "umbrella liability your car automobile policy" and asserts `umbrella`; both describe today's order and must keep passing after the move.

    .\.venv\Scripts\python.exe -m pytest tests/test_product_profiles.py tests/test_document_routing.py -v

Step 1b, create the package. Create `modules/extraction/products/personal_auto/__init__.py` with the same lazy `__getattr__` style as the commercial `__init__.py`, exporting `PERSONAL_AUTO_CONSTRAINT`, `PERSONAL_AUTO_FULL_POLICY_SCHEMA`, `PERSONAL_AUTO_PROFILE` and `PersonalAutoProductProfile`.

Create `ontology.py` containing `PERSONAL_AUTO_ALLOWED_FAMILIES` (the six strings `auto_liability`, `uninsured_motorist`, `underinsured_motorist`, `physical_damage`, `medical_payments`, `pip`), `PERSONAL_AUTO_FORBIDDEN_CODES` (`CARGO_LEGAL_LIAB`, `CARGO_REEFER`) and `PERSONAL_AUTO_CONSTRAINT = {"allowed_families": ..., "forbidden_codes": ...}`. No imports. In `core/coverage_ontology.py`, import `PERSONAL_AUTO_CONSTRAINT` next to the commercial import and replace the inline personal dictionary with the alias, keeping the key order of `POLICY_TYPE_CONSTRAINTS` unchanged. Add a fourth and fifth script to `_IMPORT_ISOLATION_SCRIPTS` in `tests/test_product_profiles.py` that assert `POLICY_TYPE_CONSTRAINTS["personal_auto"] is PERSONAL_AUTO_CONSTRAINT` from both import orders.

Create `schema.py`. In the shared `modules/extraction/schemas.py`, give the base fragments public names by adding `BASE_DECLARATIONS_FIELDS = _BASE_DECLARATIONS_FIELDS`, `BASE_DECLARATIONS_REQUIRED = _BASE_DECLARATIONS_REQUIRED`, `BASE_COVERAGE_ITEM_PROPS = _BASE_COVERAGE_ITEM_PROPS` and `BASE_VEHICLE_ITEM_PROPS = _BASE_VEHICLE_ITEM_PROPS` right after each private definition (do not rename the private ones; other code may reference them). Move the four `PERSONAL_AUTO_*` schema dictionaries into `products/personal_auto/schema.py`, importing the public base names and `CLASSIFICATION_SCHEMA` and `DRIVER_SCHEMA`, and name the composed one `PERSONAL_AUTO_FULL_POLICY_SCHEMA`. In `schemas.py`, change `build_complete_policy_schema` to resolve any registered profile first (import `get_product_profile` inside the function body, as `_get_policy_scope_block` in `prompts.py` already does, to avoid a cycle) and fall back to the commercial schema; delete the `personal_auto` branch. Extend the module `__getattr__` so `PERSONAL_AUTO_POLICY_SCHEMA` still resolves lazily to the moved object for one release, and note in its docstring that it is a compatibility alias. Because the moved dictionaries are built from the same fragments in the same order, `json.dumps(..., sort_keys=True)` is unchanged and the frozen schema hash holds.

Create `prompts.py` with `personal_auto_policy_scope_block()` returning the shared `AUTO_POLICY_SCOPE_BLOCK` unchanged. Then make the shared assembler parameterizable. In `modules/extraction/prompts.py`, add a frozen dataclass `FullPolicyPromptSpec` with fields `confidence_fields: tuple[str, ...]`, `include_compliance: bool`, and `scope_block: str`. Add a module constant `COMMERCIAL_LINES_CONFIDENCE_FIELDS` holding the nine-field list and `PERSONAL_LINES_CONFIDENCE_FIELDS` holding the seven-field list exactly as the strings appear today (indentation and newlines included, since they are interpolated verbatim). Give `get_extract_all_prompt` a keyword-only parameter `spec: FullPolicyPromptSpec | None = None`. When `spec` is None, derive it: ask `get_product_profile(prompt_policy_type)` for a `prompt_spec()` method and use its result when present; otherwise build the generic spec (commercial-lines confidence fields, `include_compliance=True`, scope block from `_get_policy_scope_block`). Replace the three `is_personal_auto` branches with reads from `spec`, and delete the `is_personal_auto` variable and the `personal_auto` branch in `_get_policy_scope_block`. Keep every string literal, including leading spaces and blank lines, exactly as it is; the frozen hashes for both products are the proof.

Create `routing.py` with `PERSONAL_AUTO_SUPPORTED_DOCUMENT_TYPES` (same comprehension as the commercial one), `matches_personal_auto_policy_text(text)` returning True for "personal auto", "personal automobile" or "private passenger auto", and `fallback_personal_auto_policy_text(text)` returning True for "your car" together with "automobile policy" or "automobile insurance". In `product_profiles.py`, add `match_registered_policy_text_fallback(text)` that walks `_PROFILES` looking for a callable `fallback_policy_text_match`. In `document_routing.py`, `infer_policy_type_hint`, delete both personal auto branches and call the fallback helper where the "your car" rule used to be, after the umbrella check. Reorder `_PROFILES` to `commercial_auto` first and add a comment that order is routing priority. The cargo check between the registered matchers and the old personal check stays where it is. Replace the literal set on line 300 of `document_routing.py` with `registered_product_types()`.

Create `profile.py` with `PersonalAutoProductProfile`, a frozen dataclass mirroring the commercial one: `policy_type = "personal_auto"`, `supported_document_types`, `response_schema` (COI and endorsement schemas shared, otherwise `PERSONAL_AUTO_FULL_POLICY_SCHEMA`), `compact_registry_json`, `prompt_scope`, `policy_scope_block`, `prompt_spec()` returning `FullPolicyPromptSpec(PERSONAL_LINES_CONFIDENCE_FIELDS, include_compliance=False, scope_block=personal_auto_policy_scope_block())`, `matches_policy_text`, `fallback_policy_text_match`, `allowed_coverage_families`, `build_prompt` (same shape as commercial, passing `spec=self.prompt_spec()` for `full_policy`), `validate_and_enrich` returning None, `validate_result` returning an empty `ValidationResult` (Milestone 2 replaces this), the verification hooks returning `()` and `None` as today, `verification_metadata` and `cached_verification_metadata` returning their input unchanged, and `evaluation_requirements`. Also add `prompt_spec()` to `CommercialAutoProductProfile` returning the commercial-lines spec with its own scope block, and have its `build_prompt` pass it.

Register `PERSONAL_AUTO_PROFILE` in `_PROFILES`, delete `AutoProductProfile` and its imports from `product_profiles.py`, and add the five new files to `_ASSEMBLY_HASH_FILES` in `cache_version.py`; replace the direct `PERSONAL_AUTO_POLICY_SCHEMA` import there with `json.dumps(PERSONAL_AUTO_FULL_POLICY_SCHEMA, sort_keys=True)` imported from the module. `CACHE_VERSION` will change; that is expected.

Step 1c, verify and document. Run the focused suite, then the closure suite, then Ruff on touched files:

    .\.venv\Scripts\python.exe -m pytest tests/test_product_profiles.py tests/test_cache_version.py tests/test_document_routing.py tests/test_prompt_routing.py tests/test_extraction_invoke.py tests/test_extraction_validation_pipeline.py tests/test_documentation_contracts.py -v
    .\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py
    .\.venv\Scripts\python.exe -m ruff check modules/extraction core/coverage_ontology.py tests/test_product_profiles.py
    .\.venv\Scripts\python.exe -m ruff format --check modules/extraction core/coverage_ontology.py tests/test_product_profiles.py

Expected: both hash tests green with their constants unchanged from Step 1a; `test_auto_product_profiles_are_registered_and_scope_schemas` still asserts the same two product names; `test_personal_auto_does_not_request_unevaluated_verification` still passes; the import-isolation test passes in fresh interpreters. Finally, grep the extraction package for the literal and confirm only auto-family set literals remain:

    .\.venv\Scripts\python.exe -c "import pathlib,re;[print(p,i+1,l.strip()) for p in pathlib.Path('modules/extraction').rglob('*.py') if 'products' not in p.parts for i,l in enumerate(p.read_text(encoding='utf-8').splitlines()) if 'personal_auto' in l]"

Update `docs/EXTRACTION.md` so the product paragraph says both products own their schema, prompt scope, routing hints and ontology, and that only Commercial Auto owns validators and verification until Milestone 2; change the cache-version sentence to "every registered product module". Update `docs/ARCHITECTURE.md` line 122 to "Commercial Auto and Personal Auto are product modules behind `ExtractionProductProfile`". Open a pull request titled "Personal Auto extraction product module (pure move)" and record the merged commit in Progress.

A local smoke check is optional but useful: start the dev server as described in `AGENTS.md`, upload one personal auto declarations page you are allowed to use with Force refresh on, and confirm the result screen shows the same fields as before. Do not paste any extracted value into this plan.

### Milestone 2: Personal Auto gets deterministic validators

At the end of this milestone, a personal auto extraction with an invalid VIN, a date range where expiration precedes effective date, a coverage code unknown to the registry, a cargo coverage, or a duplicated VIN receives findings and therefore a `BLOCK` or `REVIEW` disposition. Commercial Auto findings are unchanged for every case already covered by `tests/test_extraction_validation.py`.

Create `modules/extraction/validation/rules.py` and move the product-neutral functions out of `products/commercial_auto/validators.py` into it with public names: `validate_required_policy_numbers`, `validate_date_ranges`, `validate_vehicles`, `validate_naic`, `validate_coverages`, `validate_vehicle_references`, `validate_duplicate_vins`, `validate_duplicate_coverages` and `validate_product_disagreement`, together with their private helpers and the static message constants. `validate_coverages` currently uses the message "This coverage is not supported for Commercial Auto"; give it a `disallowed_message` parameter and pass the product-specific sentence from each product. Rewrite `validate_commercial_auto` as the same nine calls in the same order with the commercial message. Run `tests/test_extraction_validation.py` and `tests/test_extraction_validation_pipeline.py` unchanged; every assertion must still pass, which proves the refactor preserved findings. Add `rules.py` to `_VERIFICATION_HASH_FILES` in `cache_version.py`.

Create `products/personal_auto/validators.py` with `validate_personal_auto(final_result, context=None, processor=None)` composed from the same nine rules with the message "This coverage is not supported for Personal Auto. Check the coverage selection against the document." The cargo prohibition needs no new code: `is_coverage_allowed_for_policy_type(code, "personal_auto")` already rejects cargo through the forbidden-codes list in `PERSONAL_AUTO_CONSTRAINT`. Do not add personal-only rules in this milestone; if a later need appears (for example, flagging a `compliance` block on a personal policy), add the reason code to `_CODE_ORDER` in `result.py` first and record the decision here. Point `PersonalAutoProductProfile.validate_result` at the new function and add `validators.py` to `_VERIFICATION_HASH_FILES`.

Add `tests/test_personal_auto_validation.py` with provider-free cases built from synthetic values: a valid payload yields zero findings and `PASS`; an invalid VIN yields `INVALID_VIN` with `ERROR`; a `CARGO_LEGAL_LIAB` coverage yields the disallowed-coverage finding; a duplicated VIN yields `DUPLICATE_VIN`; and `derive_system_review_disposition` over each metadata returns the expected disposition. Extend `tests/test_extraction_validation_pipeline.py` with one case where routing scopes `personal_auto` and the assembled result carries an invalid VIN, asserting the pipeline attaches `validation` metadata with one error. Keep `test_personal_auto_does_not_request_unevaluated_verification` passing: verification stays disabled for Personal Auto because there is no evaluation evidence for it yet.

Verification commands:

    .\.venv\Scripts\python.exe -m pytest tests/test_extraction_validation.py tests/test_personal_auto_validation.py tests/test_extraction_validation_pipeline.py tests/test_product_profiles.py tests/test_cache_version.py -v
    .\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py

Update `docs/EXTRACTION.md` to state that both products own deterministic validators and that only Commercial Auto owns targeted verification. Open a pull request titled "Personal Auto deterministic validators" and record it in Progress. After merge, watch the first week of real personal auto uploads for `BLOCK` dispositions and record the observed rate, as a count only, under Surprises & Discoveries.

### Milestone 3: adding a product is a directory and a registry line

At the end of this milestone, the cache version, routing membership and a contract test all derive from `_PROFILES`, and the repository documents the package layout a new product must follow.

In `cache_version.py`, replace the hand-listed Commercial Auto and Personal Auto paths in `_ASSEMBLY_HASH_FILES` and `_VERIFICATION_HASH_FILES` with a helper `_product_module_files()` that returns every `*.py` file under `modules/extraction/products/*/` sorted by path, excluding `__pycache__`. Keep `_ASSEMBLY_HASH_FILES` as a tuple so existing tests that inspect it keep working. Update `test_cache_identity_includes_commercial_auto_module_inputs` in `tests/test_cache_version.py` to assert that every file of every registered product package is hashed, iterating `registered_product_types()`, instead of the fixed five names.

Add `modules/extraction/products/contract.py` or, if a module is lighter, a test-only check in a new `tests/test_product_module_contract.py` that, for each name in `registered_product_types()`, asserts the profile exposes every method named in `ExtractionProductProfile`, that `response_schema("full_policy")` returns a dictionary with a `classification` property, that `compact_registry_json()` is a non-empty string, that `allowed_coverage_families()` is a subset of the registry's families, that `validate_result({})` returns a `ValidationResult`, and that `get_product_profile(name, doc_type)` resolves for every extractable document type and returns None for `quote`. Mark `ExtractionProductProfile` with `typing.runtime_checkable` so `isinstance(profile, ExtractionProductProfile)` is part of the check; Python 3.12 verifies data attributes such as `policy_type` by presence.

Replace the remaining auto-family set literals where doing so is provably a no-op: `document_routing.py` already uses `registered_product_types()` after Milestone 1; leave `extraction_assembly.py`, `legacy_repairs.py`, `coverage_text_candidates.py`, `extraction_response.py` and `core/coverage_extraction_vocabulary.py` alone unless a product beyond the two auto products is being added, because those sets mean "auto family", not "registered product".

Write a short section "Adding a product module" in `docs/EXTRACTION.md` listing the seven files, the registry line in `product_profiles.py`, the `core/coverage_ontology.py` alias, the frozen-hash test pattern, and the rule that a new product must not add product-named conditionals to shared files. Open a pull request titled "Product module registry drives cache version and contract test".

### Milestone 4: a measured baseline for Personal Auto

This milestone depends on the repository owner supplying deidentified personal auto declarations pages with reviewed golden values; the implementer cannot fabricate them. At the end, `tests/accuracy_manifest.json` lists at least five sanitized personal auto fixtures and `tests/accuracy_baseline.json` records a sanitized-tier run, so Milestone 2 behavior and any later prompt change can be measured.

For each reviewed bundle, run the promotion script dry first, then apply:

    .\.venv\Scripts\python.exe scripts\promote_evaluation_fixture.py --bundle <absolute-path> --reviewer <id> --confirm-deidentified
    .\.venv\Scripts\python.exe scripts\promote_evaluation_fixture.py --bundle <absolute-path> --reviewer <id> --confirm-deidentified --apply

Then run the provider-free readiness check, and only with explicit authorization from the repository owner and a positive `ACCURACY_MAX_PROVIDER_COST_USD`, the live sanitized run:

    .\.venv\Scripts\python.exe scripts\run_extraction_evaluation.py
    $env:ACCURACY_ALLOW_LIVE = "1"; $env:ACCURACY_TIER = "sanitized"; .\.venv\Scripts\python.exe scripts\run_extraction_evaluation.py

Record aggregate counts only (case count, field accuracy, critical error count) in Outcomes & Retrospective. Never copy document text or extracted values into this plan or the report. Once a baseline exists, the two deferred prompt questions can be evaluated: moving the UM_BI sentence into the personal scope block, and whether personal auto needs a targeted verification pass at all.

## Validation summary

Milestone 1 is proved by frozen hashes that were committed before the first code change and are unchanged after it, plus the unchanged closure suite. Milestone 2 is proved by the unchanged Commercial Auto validation tests passing against the composed rules and by new synthetic personal auto cases producing the expected dispositions. Milestone 3 is proved by the contract test iterating the registry and by the cache-version test covering every product file without naming any. Milestone 4 is proved by a sanitized-tier evaluation report under `artifacts/` and a tracked baseline. None of these milestones runs a live provider call except the authorized evaluation in Milestone 4.

Revision note, 2026-11-28: folded into `extraction_library.md`, Milestone 3d. Added the status section at the top, and marked Milestone 1a done, because the library's Milestone 1 froze these hashes.
