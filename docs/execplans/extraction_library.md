# Turn the extraction pipeline into an internal insurance document extraction library with one module per product

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds. It is maintained under [`docs/execplans/PLANS.md`](PLANS.md); read that file before changing this one.

## Purpose / Big Picture

Today the extraction pipeline can only run inside this web application. It reads PDFs of insurance documents (declarations pages, certificates, endorsements, applications), asks an AI model for structured data, checks the answer with deterministic rules, and returns a `PASS`, `REVIEW` or `BLOCK` verdict. But it opens database sessions, writes usage rows, imports the web app's settings and logger, and covers one real line of insurance (Commercial Auto). Nobody outside this repository can install or use it.

After this plan, the same pipeline is a separate Python library, working name `policyextract`, with hard boundaries. It is the company's own library, not a product to sell (see the 2026-11-28 rescope in the Decision Log). Every insurance-related project in the company can install a pinned version of it from a wheel (a built Python package file) and call it in a few lines with its own AI provider credentials.

The library runs inside the calling process, sends the document only to the configured provider, writes nothing to disk unless asked, and returns a typed, versioned result: the extracted policy, the verdict and its reasons, field evidence, token usage and the exact contract identity.

The library is organized one module per insurance product. Each product package (for example `policyextract/products/commercial_auto/`) owns its coverage types, response schema, prompts, routing hints, validators and version. Coverage families shared across products (auto, liability, property and so on) are defined once and referenced, never copied. This matters because many product types and coverage types are still missing. Adding or changing a product must be low-risk, easy and decoupled: a new product is a new package, enabled only when ready, and it can be tested and measured on its own without touching the others. Milestone 3d designs and builds that structure, starting with an investigation.

This web application becomes the library's first consumer. Its behavior does not change while the code moves; frozen hashes and a replay test prove that.

To see it working at the end of Milestone 4, a novice runs, from any folder outside this repository:

    python -m venv demo
    demo\Scripts\python.exe -m pip install <path-to>\policyextract-0.1.0-py3-none-any.whl
    demo\Scripts\python.exe -c "from policyextract.testing import demo_extraction; print(demo_extraction())"

and sees a line such as `disposition=PASS product=commercial_auto document_type=declarations_page coverages=3 provider_calls=1`. That run uses a recorded synthetic response, needs no API key and opens no network connection. With a real Gemini key, the same three-line quickstart in the library README extracts a real PDF.

Scope of "complete". The plan is done when four things hold:

- the library installs and runs outside this repository, and other company projects consume a pinned version of it;
- its boundary with the app is enforced by tests;
- each product is a self-contained module with its own coverage catalog, its own replay oracles and its own evaluation baseline;
- adding a product follows a documented, scaffolded recipe that cannot affect existing products.

Commercial packaging is not planned: licensing, buyer documentation, a public support matrix and signed releases. Covering every line of insurance is not a precondition either. Breadth grows one product at a time as reviewed documents arrive, and that depends on documents only the maintainer can supply, so the plan does not promise a date for it.

## Progress

- [x] (2026-11-27) Surveyed the extraction package, its imports into `core/`, `utils/` and the database, its consumers, the evaluation harness, the Docker build, CI, and the active Personal Auto plan. Findings are under Context and Orientation and Surprises & Discoveries.
- [x] (2026-11-27) Wrote this plan and registered it in `docs/execplans/README.md`.
- [x] (2026-11-27) Milestone 1, first pass: commit `2519b3e2` on branch `feat/extraction-library-m1` (from `origin/main` at `2458b032`) added the `policyextract` skeleton, the runtime import-boundary test, Personal Auto request hashes and four frozen replay cases.
- [x] (2026-11-28) Milestone 1, adversarial review: five independent lenses, each finding checked by two skeptics. The committed oracle caught only 7 of 29 behavior-changing mutations. The boundary guard missed imports in function bodies, directories without `__init__.py`, and the `tests` and `reporting` packages. The hashes held on Python 3.12 and 3.14, on Windows and Linux, and on CRLF and LF checkouts. The full CI-equivalent suite passed on Linux with Python 3.12 (2781 passed, 34 skipped).
- [x] (2026-11-28) Milestone 1, hardening: added per-request digests, frozen usage, the stripped and asserted run id, typed hash encoding, and 26 more replay cases (routing, REVIEW, raw values, text repairs, backfill). The kill rate is now 26 of 29, and the three survivors are equivalent mutants. The boundary test gained a static AST pass, a disk-based completeness check, a first-party name completeness test, and a neutral working directory with `-P`.
- [x] (2026-11-28) Milestone 1, finish: added a carrier-hint replay case, then a fresh-eyes review (verdict: ready to commit) and its fixes: a documented re-freeze procedure, failure messages that name the shared constant, the `REPLAY_DIAGNOSTICS_DIR` dump, reasons kept in tracked comments, and one test parametrized over every case. An agent followed the procedure end to end on a real change in a throwaway worktree. Committed as `d416a1af`. Closure suite: 2857 passed, 36 skipped on Python 3.12.13 and on 3.14.7.
- [x] (2026-11-28) Milestone 1: pushed `feat/extraction-library-m1` and opened https://github.com/lutfikeskin/coi-app-tni/pull/166 at the maintainer's request. It still needs review, green CI, and merging by the maintainer.
- [x] (2026-11-28) Addressed the seven PR #166 code-review findings in commit `837eb9ea` (pushed), with tests passing on Python 3.12 and 3.14 and with `PYTHONPATH=.`.
- [x] (2026-11-28) Surveyed open-source libraries for robustness: six category researchers plus a license critic, licenses checked against primary sources. The condensed notes are in the local-only file `docs/execplans/extraction_library_survey_2026-11.md`. This added Milestones 5b and 5c.
- [x] (2026-11-28) Side work from Milestone 1:
  - The replay oracle found two app defects, fixed in https://github.com/lutfikeskin/coi-app-tni/pull/168, which is stacked on #166.
  - The survey found that the locked pypdf predated 38 advisories; pypdf was upgraded to 7.2.0 in https://github.com/lutfikeskin/coi-app-tni/pull/167, which is independent.
- [x] (2026-11-28) Rescoped the plan to an internal library with one module per product, at the maintainer's request (Decision Log, 2026-11-28 rescope). Added Milestone 3d and folded the Personal Auto plan into it.
- [ ] Milestone 2 (in progress, branch `feat/extraction-library-m2`, stacked on #168, local only, not pushed): move the provider-free insurance knowledge into `policyextract/`, leaving re-export shims at the old paths. Batch A is 15109d2e. The first Batch B and C (e91d57a3, c777b177, 1347c049) were built on the pre-#164 base 27351174 and rolled back on 2026-11-28 at the maintainer's request; they are kept only as reference in the local tag m2-batchBC-pre164-20261128 and must not be cherry-picked. PR #164 (Phase 0 extraction correctness) was fixed, squash-merged to main as ba60d301 on 2026-12-01, and taken by #166 (d78b9f0a, re-freeze dd6f9df6) and #168 (b85c3c0b); Milestone 2 took the stack as merge 404ca6cd. Batch B and C were then redone on 404ca6cd in the detached worktree scratchpad/wtm2, oracle hardening first (see the next entry). Stash 70682bf8 (m2-batchB-orphan-pre164-20261128) is superseded. On 2026-12-01 the maintainer approved the redo and the branch was fast-forwarded to 6a5da2fc (local only, not pushed). Next: the PR "Extraction library: move insurance knowledge (pure move)" is opened after #166 and #168 merge.
- [x] (2026-12-01) Milestone 2, batch B and C redo on 404ca6cd (built in the detached worktree scratchpad/wtm2; on the branch since the 2026-12-01 fast-forward, not pushed). Oracle hardening first, all values frozen on the pre-move code at 404ca6cd: 5aee637d (batch A modules in `_IMPORT_ISOLATION_SCRIPTS`, Milestone 9 marker on two re-exports), 7c302de4 (eleven replay cases for the normalization, limit-display and vehicle rules the oracles missed), 57b01b59 (`tests/library/test_knowledge_pins.py`: content model, NAIC lookup, `coverage_display_order`, fingerprint and hints digest literals), 8ad416dd (bobtail legacy family, bare deadhead alias, two NTL rows, string coverage flags). The moves: 09ab28f8 (batch B, ontology package; `CACHE_VERSION` `v_auto_43e3d132` -> `v_auto_9790c6d4`) and 5d34ff02 (batch C, content model and small utilities in one commit; `v_auto_9790c6d4` -> `v_auto_2bda713d`), then 1c0e64e2 (no network imports outside `policyextract/providers/`). Review follow-ups: 866ee078 (pins for the premium audit floor and ceiling, `parse_currency` suffixes, `parse_premium_parts`, the ORM branch of `coverage_to_dict` and the underwriter NAIC path; each surviving mutant S06, S07, S08, S10, S11 now fails a pin, and the pins pass unchanged on 404ca6cd), 9f60a524 (the Milestone 9 marker sentence on one line in all 23 shims, with a test), 6a5da2fc (docs point at the library). Contract fingerprint `75db43f33b818935`, carrier hints digest `bff43b78d526`, registry JSON, prompts, schemas, request digests and replay result hashes are unchanged on Python 3.12 and 3.14. Oracles (`tests/library`, `tests/test_product_profiles.py`, `tests/test_cache_version.py`): 178 passed on 3.12 and 3.14 at 6a5da2fc (171 before the follow-ups). Full non-browser suite at 6a5da2fc on Python 3.12: 3023 passed, 36 skipped, 2 failed (`test_service_processes_split_loguru_by_level` and `test_pending_ledger_searches_filters_by_waiting_time_and_sorts`, the two that also fail at 404ca6cd and on the unmutated redo head). Ruff clean on the changed files.
- [ ] Milestone 3a (built, local branch `feat/extraction-library-m3a` on 6a5da2fc, not pushed; waiting for the maintainer's review): add host hooks, configuration, library errors, stdlib logging and the PDF sandbox to `policyextract/`. Where the build differs from the plan text, see the Milestone 3a entries in the Decision Log; the Interfaces and Dependencies block shows the signatures as built.
- [x] (2026-12-01) Milestone 3a, build and review. Commits bc0dd25b (library errors, `ExtractorConfig`, `modules/extraction/host_config.py`, the stdlib logging bridge in `core/logger.py`, the `_redaction` key source), 5b76e2b0 and 2cdd221e (the Milestone 2 unknown-coverage-code pin restored unchanged, and how caplog sees library records behind the bridge), 41153fd9 (guards that `web.app`, `worker.celery_app` and `worker.tasks` install the telemetry salt reader), f5135d89 (`policyextract/hooks.py`, the provider move to `policyextract/providers/base.py`, `FileResultCache` behind `ExtractionCache`, `modules/extraction/host_hooks.py`), a2c6aae8 (application hooks renamed `DatabaseUsageMeter`, `DatabaseRunObserver`, `DatabaseRun` as the plan names them), 9102211f (the PDF sandbox and `PdfProcessor` moved to `policyextract/pdf/`), 5a15d7a2 (the two partial PDF shims and the Milestone 3b obligation named), 9e85c0ba (`alembic/env.py` keeps existing loggers). Review follow-ups: fb2da75b (tests for `DatabaseUsageMeter`'s accounting-session rollback and close on success and failure, and for `FileResultCache`'s failed put and corrupt entry; mutants H7, H8, C5 and C8 now fail), 2a20b0c3 (`docs/EXTRACTION.md` points at `policyextract/providers/base.py`). Frozen values unchanged: `CACHE_VERSION` `v_auto_2bda713d`, contract fingerprint `75db43f33b818935`, carrier hints digest `bff43b78d526`, replay result hashes, request digests and usage literals. The pipeline and the Gemini transport do not call the hooks yet. Oracles (`tests/library`, `tests/test_product_profiles.py`, `tests/test_cache_version.py`): 226 passed on Python 3.12.13 and 3.14.7 at 2a20b0c3. Non-browser closure at 2a20b0c3 on Python 3.12.13: 3137 passed, 36 skipped, 0 failed (the time-of-day flake `test_pending_ledger_searches_filters_by_waiting_time_and_sorts` passed on this run). The same closure on Python 3.14.7: 3137 passed, 36 skipped, 0 failed; browser suite (`tests/e2e`, chromium, 3.14): 106 passed. Ruff clean on the 30 changed .py files; import boundary 46 passed.
- [ ] Milestone 3b (built, local branch `feat/extraction-library-m3b` on 2a20b0c3, not pushed; waiting for the maintainer's review and the live dev-server upload check): move the pipeline, routing, prompts, schemas, assembly, validation and product modules into `policyextract/`; `modules/extraction/` becomes the application's adapter layer. Differences from the plan text are in the Milestone 3b Decision Log entries and the "As built" note at the end of the Milestone 3b section.
- [x] (2026-12-02) Milestone 3b, build and review. Commits e20f78f8 (leaf helpers and validation), 2b16e545 (assembly, legacy repairs, VIN binding), 358c47fb (prompting, product registry, Commercial Auto), a054eb77 (routing, knowledge base, hints, invocation), d8250c4f (soft limit, correlation ids, cache keys), ddc97e9a (runner, outcomes, cache version; the cut behind the hooks), 718ef728 (library boundary and no-persistence scan), b15411f7 (host hook test docstring). Review follow-ups: 9900114e (row oracle `tests/library/test_pipeline_rows.py` with rows frozen at 2a20b0c3, soft-limit re-raise tests at five best-effort sites, actor test), dccfcde1 (host hook test docstring says what the run tests compare). Frozen values unchanged: contract fingerprint `75db43f33b818935`, carrier hints digest `bff43b78d526`, replay result hashes, request digests, usage literals, product request hashes, knowledge pins, status_callback strings, the run rows. `CACHE_VERSION` is `v_auto_7718afe2` (was `v_auto_2bda713d` at 2a20b0c3; see the Decision Log). Final verification at dccfcde1 (2026-12-02): oracles (`tests/library`, `tests/test_product_profiles.py`, `tests/test_cache_version.py`) 375 passed on Python 3.12.13 and 3.14.7 (226 at 2a20b0c3); non-browser closure 3286 passed, 36 skipped, 0 failed on Python 3.12.13 and on 3.14.7 (3137 passed, 36 skipped at 2a20b0c3; the +149 are new 3b tests: `tests/library/test_pipeline_rows.py` +56, `test_moved_knowledge.py` +46, `test_runner_without_app.py` +36, `test_no_persistence.py` +9, `test_import_boundary.py` +1, `tests/test_cache_version.py` +1; no test was removed); browser suite (`tests/e2e`, chromium, 3.14) 106 passed; import boundary 47 passed, and its guarded walk imports all 76 modules under `policyextract/` with none skipped; `git grep -i session -- policyextract` finds nothing; ruff check and format clean on the 100 changed .py files. The replay oracle changed only in three docstrings/comments (the knowledge base path); the pin tests changed only retargeted patch paths and the moved `strategy.py` path; `tests/test_product_profiles.py` and `tests/test_cache_version.py` only gained lines. The dev-server upload check was not run (it needs a live Gemini call); pending the maintainer's authorization.
- [ ] Milestone 3c (built, local branch `feat/extraction-library-m3c` on dccfcde1, not pushed; waiting for the maintainer's review and the live dev-server upload check): move the Gemini adapter to `policyextract/providers/gemini.py`, with budget and usage through hooks. Differences from the plan text are in the Milestone 3c Decision Log entries.
- [x] (2026-12-02) Milestone 3c, build and review. Commits adfa6515 (row and log-line oracle `tests/library/test_gemini_rows.py` with seven JSON fixtures in `tests/library/fixtures/gemini_rows/`, frozen on the pre-move code at dccfcde1), c5ae927b (the move: `GeminiProvider` behind `UsageMeter`, `UsageMeter.refused`, `policyextract._logging.log_event`, the partial shim `modules/extraction/gemini_transport.py`, nine retargeted patch strings), c82fbc47 (guard: runner, strategy and app pipeline neither import nor build the adapter), e3163f3a (boundary covers `policyextract.providers.gemini`; library imports without google-genai; `google.genai` is the adapter's only third-party import), c727a1bc (docs point at the moved adapter), fb40e164 (retry totals under a lock, `last_call_retries` per thread, `tests/library/test_gemini_provider.py`). Review follow-ups: f83057b5 (SDK pydantic types built once per process before a provider is shared), 52043cec (a request timeout that is not finite or rounds to 0 ms raises ValueError), 111e3b83 (a meter without `refused()` still refuses), 46ea1b1c (log_event parity test with identifiers in the message). Frozen values unchanged: `CACHE_VERSION` `v_auto_7718afe2` (same at dccfcde1 and at 46ea1b1c on 3.12 and 3.14; no hashed file changed, `providers/gemini.py` and the old `gemini_transport.py` are not hashed), contract fingerprint `75db43f33b818935`, carrier hints digest `bff43b78d526`, replay result hashes, request digests, usage literals, product request hashes, status_callback strings, the run rows (`tests/library/fixtures/rows` and `test_pipeline_rows.py` untouched) and the Gemini rows and log lines (`test_gemini_rows.py`). Final verification at 46ea1b1c (2026-12-02): non-browser closure 3340 passed, 36 skipped, 1 failed on Python 3.12.13 and the same on 3.14.7. The one failure is the known time-of-day flake `test_pending_ledger_searches_filters_by_waiting_time_and_sorts`, which also fails at dccfcde1 at the same time (about 04:00 UTC) and whose code this branch does not touch; counting it, 3341 tests pass where dccfcde1 had 3286 (+55, all new 3c tests: `test_gemini_provider.py` +35, `test_gemini_rows.py` +8, `test_library_host_seams.py` +5, `test_import_boundary.py` +4, `test_moved_knowledge.py` +2, `test_hooks.py` +1; no test was removed). Browser suite (`tests/e2e`, chromium, 3.14): 106 passed. Import boundary with `-P`: 51 passed (47 at dccfcde1). With every `google` module blocked in a fresh `-P` interpreter, `policyextract` and every submodule import except `policyextract.providers.gemini`, which raises ModuleNotFoundError naming the 'gemini' extra, and `policyextract.providers` does not load the adapter. Ruff check and format clean on the 15 changed .py files. No Co-Authored-By or Generated-with line in any commit. The dev-server upload check (Force refresh, a real Gemini call) was not run; pending the maintainer's authorization.
- [ ] Milestone 3d: product modules and coverage catalog. All four phases built (2026-12-03, local branch feat/extraction-library-m3d, not pushed); left unticked until the maintainer reviews the phases and answers or defers the open questions listed after Phase 4.
  - [x] (2026-11-28) Investigation and design note, docs/execplans/extraction_product_design.md (local), built on PR #164 as the maintainer asked. Sources: the IVANS portal, Guidewire, ACORD concepts, NAIC, ISO, aggregator APIs, and our inventory. It recommends option C (a shared catalog plus product packages). Visual summary: https://claude.ai/artifact/45raWBgS3whr9YLGDUzXea. Next, the maintainer reviews the note and answers its open questions.
  - [x] (2026-12-02) Phase 2, prototype on Commercial Auto and Personal Auto, built and reviewed on local branch `feat/extraction-library-m3d` (from 46ea1b1c, not pushed). Commits: 984a16c5 (legacy snapshot `tests/catalog/fixtures/legacy_snapshot.json` frozen on 46ea1b1c, replay cases grouped by product), e0754817 (`tests/catalog` joins the documented oracle command), 518fa0a9 (shared catalog `policyextract/catalog/`, registry builder `policyextract/registry/`, product manifests, generated legacy views), 8ddcc230 (cache identity rotates with the coverage views), 98f57ed3 (Personal Auto package `policyextract/products/personal_auto/`, registry contract test, cross-product AST test, isolation both ways), 05616a2e (product module identity recorded with each result and checked on cache hits), 5e24b991 (write side records the product the cache read resolves; product file digest pinned), 0f670afc (`--product` evaluation against `tests/accuracy_baselines/<product>.json`), e7b75910 (one doc line each in AGENTS.md and docs/EXTRACTION.md), 5829dbe0 (live runner product filter test). Review follow-ups: 3bec925f (other products' names kept out of a product's cache digest), b9bd67a0 (cross-product product-alias conflict refused), e206ea50 (structure, descriptor and constraint-name builder checks pinned), affa509b (version probe derived from the manifest), de7009d5 (known coupling of newly listed codes to the unconstrained types pinned), a3b7e5ca (Phase 2 scope of per-product cache invalidation pinned). The four properties hold: (1) isolation, `tests/products/test_isolation.py` (13 tests); (2) per-product oracles, `CASES_BY_PRODUCT` (CA 33, PA 2) with `test_each_product_replays_its_own_frozen_values` and `tests/test_product_profiles.py::test_each_product_request_contract_matches_its_frozen_hashes`; (3) registry contract, `tests/products/test_registry_contract.py` (43), `tests/catalog/test_registry_builder.py` (37), `tests/products/test_product_boundaries.py` (20, AST with negative probes); (4) per-product evaluation, `scripts/run_extraction_evaluation.py --product <name>` (tests in `tests/test_extraction_evaluation_script.py` and `tests/test_accuracy_harness.py`). Generated legacy views equal the snapshot frozen on 46ea1b1c byte for byte (`tests/catalog/test_registry_parity.py`, 78; the 984a16c5 parity suite also passes on the 46ea1b1c tree, 67 passed on 3.12 and 3.14). Frozen values: contract fingerprint `75db43f33b818935`, carrier hints digest `bff43b78d526`, request digests, usage literals, both parity-hash dicts, the run rows and the Gemini rows are unchanged on 3.12 and 3.14. The 35 replay result hashes were refrozen once (05616a2e) for one added payload key, `product_module` ({product, version, cache_version}); REPLAY_DIAGNOSTICS_DIR dumps at 46ea1b1c and a3b7e5ca differ only by that block in all 35 result files (33 commercial_auto 1.0.0, 2 personal_auto 1.0.0), with requests and usage byte-identical, on both interpreters. `CACHE_VERSION` `v_auto_7718afe2` -> `v_auto_73024668`, the one announced net bump (rotations in the Decision Log). Final verification at a3b7e5ca: oracles (`tests/library tests/catalog tests/products tests/test_product_profiles.py tests/test_cache_version.py`) 662 passed on Python 3.12.13 and 3.14.7; non-browser closure 3599 passed, 36 skipped, 0 failed on 3.12.13 and 3599 passed, 36 skipped, 0 failed on 3.14.7 (3341 passed, 36 skipped at 46ea1b1c; +258, all new or extended tests, none removed: `tests/catalog/test_registry_parity.py` +78, `tests/catalog/test_registry_builder.py` +37, `tests/products/test_registry_contract.py` +43, `tests/products/test_product_cache.py` +34, `tests/products/test_product_boundaries.py` +20, `tests/products/test_isolation.py` +13, `tests/test_extraction_evaluation_script.py` +19, `tests/library/test_pipeline_replay.py` +4, `tests/test_product_profiles.py` +4, `tests/test_cache_version.py` +3, `tests/test_accuracy_harness.py` +2, `tests/library/test_import_boundary.py` +1); browser suite (`tests/e2e`, chromium, 3.14) 106 passed (same as 46ea1b1c); import boundary with `-P` 52 passed, plus `tests/products/test_product_boundaries.py` 20 passed (72 together, on 3.14 and 3.12); ruff check and format clean on the 64 changed .py files; no Co-Authored-By or Generated-with line in any commit. Provider-free evaluation: `--product commercial_auto` and `--product personal_auto` each report 0 sanitized and 0 private fixtures (the tracked manifest has none), product_version 1.0.0, catalog_version 1.0.0; commercial_auto compares against `tests/accuracy_baselines/commercial_auto.json` (baseline_status compared), personal_auto has no baseline (baseline_unavailable); the default invocation is unchanged from 46ea1b1c apart from the cache_version. Open for the maintainer: section G.
  - [x] (2026-12-03) Migrate both auto products: Commercial Auto, and Personal Auto as the first product built under the new design. Built and reviewed on local branch `feat/extraction-library-m3d` (from a3b7e5ca, not pushed), no extraction behaviour change. Commits: 986b77f8 (each product's inputs leave the shared CACHE_VERSION for the product digest, G1), 6f040e32 (write and read of the cache identity resolve the same product, explicit read-side fallback, Q4), 635a5d07 (the shared RENTAL lookup into Commercial Auto is hashed in the shared identity), fd21d3d1 (explicit `unconstrained_vocabulary_codes` listing in the legacy_stubs manifest, G2), 23e3b1f3 (per-product cohort fingerprint, Q5), 0de92f46 (two schemas.py lazy imports in the test_moved_knowledge expected set, Q3), 04083a57 (capability flags and schema_family instead of product names in shared code; no commercial_auto import in the shared ontology), 1f5dc115 (capability lookup pinned in the shared file list), 1b767788 (policy text hints moved into the product packages as data), 380704e7 (legacy stubs' scope blocks moved into their package), 6f8f42b7 (Personal Auto names the validator its digest hashes), c09898da (shared-code product-name test), e3ea5775 and 0e296716 (that test sees relative imports; classifier prose counts pinned), 69b90b15 (both auto validators composed from `policyextract/validation/rules.py`; structured coverage reason codes via CoverageCheck), 8cb5e706 (three more shared-rule behaviours pinned in the frozen validation matrix). Review follow-ups: fa0276c6 (the producing product is recorded under product_module.produced_by when another product reads the result), afeaeeb5 (stub listing edit rotates CACHE_VERSION, pinned), 4d515067 (text hint matcher pinned in the shared file list). Non-e2e closure: 3801 passed, 36 skipped on 3.12 and 3801 passed, 36 skipped on 3.14 (a3b7e5ca: 3599/36; +202, all new tests in ten files). Browser suite (chromium, 3.14): 106 passed (a3b7e5ca: 106). Oracles 861 passed on both interpreters; boundary 72 passed with -P. CACHE_VERSION v_auto_73024668 -> v_auto_fee159f3 (eight rotations inside the phase, each re-measured per commit on 3.12 in the final verification; see the Decision Log); the net production bump for Milestone 3d is v_auto_7718afe2 (46ea1b1c) -> v_auto_fee159f3. Product digests (volatile): commercial_auto v_311d4171 -> v_f6a8956e, personal_auto v_c419728d -> v_4bd59324; both product versions stay 1.0.0. Unchanged on 3.12 and 3.14: contract fingerprint 75db43f33b818935, carrier hints digest bff43b78d526, the 35 replay dumps (requests, results, usage) byte-identical to a3b7e5ca (PA 2, CA 33), the 48 pipeline-row and 7 Gemini-row dumps, the registry parity snapshot, both parity-hash dicts (oracle test files untouched in a3b7e5ca..HEAD). Independently re-checked in the maintainer session on 2026-12-03: 19 commits authored by lutfikeskin with no trailers, oracles 861 passed on 3.14 and 3.12, boundary 72 passed, CACHE_VERSION v_auto_fee159f3, product digests v_f6a8956e and v_4bd59324, fingerprint 75db43f33b818935 and carrier digest bff43b78d526 measured on both interpreters.
  - [x] (2026-12-03) Scaffold script, product contract test and the docs recipe (Phase 4). Built and reviewed on local branch `feat/extraction-library-m3d` (from 4d515067, not pushed); no extraction behaviour change and no library behaviour change (the only library edit is a docstring in policyextract/registry/legacy_views.py, which is not hashed into CACHE_VERSION: measured unchanged). Commits: 896e1b2b (scripts/new_product.py scaffolds a disabled product module; tests/products/test_new_product_scaffold.py), 085a4041 (the scaffold test runs next to a scaffolded example product), c398546e (scaffolded package reads no environment variable), ec58833a (the script names the three pinned tests that fail as soon as a package exists), 479d352f (test_isolation forgets the product digests its in-memory edits cached; pre-existing order dependency), 2bbd5783 (tests/products/package_contract.py: every package under policyextract/products/ checked in one of three states, enabled / legacy_stubs / disabled), 706ca9c0 (product boundary, shared-code-name and reason-text tests derive the product packages from the directory), 4edf6b7b (probe cleanup), bfde4928 (full-policy schema must be an OBJECT, both contract paths), f770f192 ("Adding a product module" in docs/EXTRACTION.md, DEVELOPMENT.md focused-check row), edb2b6d1 (two stale Phase 3 comments; the __pycache__ hashing rule pinned, mutant M3 now killed), b5aa0487 and bb262557 (docs and script: the usage check needs lines; the scaffold Note means test_shared_code_names fails at once), 7880255d (shared-name check before writing, line-of-business ids get the allowlist entry they need), 1befb8c6 (docs: the classifier enum gate, dropped product sections, every enabling pin, the rows oracle, one-to-one OTHER_PRODUCT). Non-e2e closure: 3962 passed, 36 skipped on 3.14.7 and 3962 passed, 36 skipped on 3.12.13 (4d515067: 3801/36; +161, all new tests in six files, none removed: tests/products/test_registry_contract.py +81, tests/products/test_new_product_scaffold.py +76 (new), test_product_boundaries.py +1, test_product_cache.py +1, test_shared_code_names.py +1, test_validation_rules.py +1). Browser suite (chromium, 3.14): 106 passed (4d515067: 106). Oracles 1022 passed on both interpreters (861 at 4d515067); boundary with -P 73 passed on both (72; +1 namespace-package cross-import test). Frozen and unchanged at 4d515067 and 1befb8c6 on 3.14.7 and 3.12.13: CACHE_VERSION v_auto_fee159f3 (net Milestone 3d production bump still v_auto_7718afe2 (46ea1b1c) -> v_auto_fee159f3; Phase 4 adds no rotation), contract fingerprint 75db43f33b818935, carrier hints digest bff43b78d526, product digests commercial_auto v_f6a8956e and personal_auto v_4bd59324 (both 1.0.0), policy text hints JSON sha256 prefix 6613f60a782629e4; REPLAY_DIAGNOSTICS_DIR dumps (105 files = 35 cases x requests/result/usage; CA 33, PA 2), ROWS_ORACLE (48) and GEMINI_ROWS_ORACLE (7) dumps byte-identical across both trees and both interpreters; tests/library, tests/test_product_profiles.py (both parity-hash dicts) and tests/catalog/fixtures untouched, test_registry_parity.py changed in one comment only. Provider-free evaluation unchanged: default rc 0, manifest fingerprint de1c4be67588c64a; --product commercial_auto rc 0, b92c505194b64898, baseline_status compared; --product personal_auto rc 0, 9cab6acbf771eb12, baseline_status baseline_unavailable (product_version 1.0.0, catalog_version 1.0.0, config fingerprint 75db43f33b818935 everywhere). Acceptance: `scripts/new_product.py example_product` in a git-archive copy of 1befb8c6 created 11 files (rc 0); the package imports on both interpreters, stays disabled (enabled ids still personal_auto, commercial_auto; not loaded by the registry; product_module_identity('example_product') is None), passes `test_every_product_package_meets_the_package_contract[example_product]` (contract, shared-name and isolation files 167 passed on both), and moves no frozen value (identity line, replay/rows/Gemini dumps identical to 1befb8c6); oracles in that copy 4 failed (exactly the placeholder test and the three pins the script names), 1019 passed, 1 skipped (git-checkout-only test); copy deleted. Ruff check and format clean on the 11 changed .py files; 15 commits by lutfikeskin with no Co-Authored-By or Generated-with line. Independently re-checked in the maintainer session on 2026-12-03: 15 commits by lutfikeskin with no trailers, clean tree, oracles 1022 passed on 3.14 and 3.12, boundary 73 passed, CACHE_VERSION v_auto_fee159f3, product digests v_f6a8956e and v_4bd59324, fingerprint 75db43f33b818935 and carrier digest bff43b78d526 measured on both interpreters; closure logs 3962/36 on both and e2e 106; `new_product.py example_product` in a scratch copy created 11 files, stayed disabled with the same frozen values on both interpreters, and its placeholder test failed as designed.
  - [x] (2026-12-03) Follow-ups from the maintainer's answers (questions 13 and 14): 6cd5686a renames _MILESTONE_3B_MODULES_WITHOUT_A_PAIR to _LIBRARY_MODULES_WITHOUT_A_PAIR (entries and assertions unchanged; the three package-set pins stay tripwires); fd3b5f23 makes scripts/new_product.py refuse RESERVED_PRODUCT_IDS (con, prn, aux, nul, com0-9, lpt0-9, products) before the library is imported, dry run included, with 76 new tests that fail on the old script, and fixes the docs step 1 table (11 rows) and keyword rule. Oracles 1098 passed and boundary 73 on 3.14 and 3.12; closure 4038 passed, 36 skipped on both; frozen values unchanged (CACHE_VERSION v_auto_fee159f3, v_f6a8956e, v_4bd59324, 75db43f33b818935, bff43b78d526); re-checked in the maintainer session.
- [ ] Milestone 4 (built, local branch `feat/extraction-library-m4` on fd3b5f23, not pushed; AGENTS.md commit b717067a approved on 2026-12-04; waiting for the maintainer's review and the first CI run of the `library` and `library-latest-dependencies` jobs): public API (`Extractor`, `ExtractionResult`), shipped testing helpers, wheel build, isolated-install check in CI, and the distribution decision. Differences from the plan text are in the Milestone 4 Decision Log entries and the "As built" note at the end of the Milestone 4 section.
  - [x] (2026-12-04) Milestone 4, build, review and final verification. Commits: 55eb093d (the library runner gives its `PdfProcessor` the extractor's config: page cap and sandbox limits, the Milestone 3b deferral), 455ff406 (`policyextract/pdf/ops.py` joins the shared hashed files; the old Personal Auto validator path becomes a removable Milestone 9 shim and the profile imports its own validators module), dd0e0a1f (rotation pin tests and the reader-limit tests), 7636bdc3 (public API: `Extractor`, `ExtractionResult`, `result.schema.json`, `InvalidRequestError`), 7ecdaad1 (contract fingerprint gains `LIBRARY_VERSION`, `CATALOG_VERSION`, the enabled products' versions and the classifier policy_type enum; `__version__` 0.1.0), 284f9498 (pin: the app's system review BLOCKs a quote the library REVIEWs), d31e60c1 (`policyextract/testing/`: `ReplayProvider`, `build_text_pdf`, the three fixtures, `demo_extraction`), 998f4ade (`process_pdf` runs through `Extractor`), e1db27f6 (`packaging/policyextract/`, `scripts/build_library.py`, `scripts/check_library_isolated.py`), 4a8ac979 (CI `library` job, Linux and Windows, 3.11-3.13), 2ae56fd4 (docs), b717067a (AGENTS.md amendments, needs maintainer approval). Review repairs: 90d2831d (same routing on a cache hit; each retry counted once), 74f9d9f2 (`process_pdf` returns the runner's tuple when a library error breaks result building), d34e04ef (unconstrained-dependency check and fixture-result comparison against the wheel; CI `library-latest-dependencies`), d5dd39a5 (docs: limits, budgets, disk, releases). Frozen values, both interpreters: `CACHE_VERSION` `v_auto_fee159f3` -> `v_auto_786a1127` at d5dd39a5, `v_auto_b8d93257` after the 2026-12-04 follow-ups (one rotation for a deployment; on the branch it passed through `v_auto_0c9b85a2` at 55eb093d and `v_auto_361c50e3` from 455ff406 to 7636bdc3, then moved again with the fingerprint change at 7ecdaad1 because `contract.py` is hashed); contract fingerprint `75db43f33b818935` -> `cc67e3fbebde2be4` at d5dd39a5, `67359b84c12432e1` after the follow-ups (the classifier's document types joined it); Personal Auto product digest `1.0.0 v_4bd59324` -> `1.0.0 v_2de2e038`; unchanged: Commercial Auto `1.0.0 v_f6a8956e`, carrier hints digest `bff43b78d526`, the 35 replay cases (CA 33, PA 2) with every result hash, request digest and usage literal, the Gemini rows, and the evaluation manifest fingerprints (default `de1c4be67588c64a`, `--product commercial_auto` `b92c505194b64898`, `--product personal_auto` `9cab6acbf771eb12`). The run rows differ from fd3b5f23 only in `config_fingerprint` (48 lines, `75db43f33b818935` -> `cc67e3fbebde2be4`, `67359b84c12432e1` after the follow-ups); the evaluation reports only in `contract.config_fingerprint` and `contract.cache_version`. Final verification at d5dd39a5 (2026-12-04): oracles 1253 passed on Python 3.14.7, 1252 passed and 1 skipped (the jsonschema meta-schema test; jsonschema was not installed then) on 3.12.13 (1098 at fd3b5f23; 1261 passed, 0 skipped on both after the follow-ups); boundary with `-P` 74 passed on both (73); non-browser closure 4357 passed, 36 skipped on 3.14.7 and 4356 passed, 37 skipped on 3.12.13, 0 failed (4366 passed, 36 skipped on both after the follow-ups; 4038 passed, 36 skipped at fd3b5f23; +319 collected, all accounted for by file in the Validation block; one test was removed: the `personal_auto-validation/personal_auto.py` case of `test_editing_any_product_file_moves_its_digest_and_not_the_other_product`); browser suite (`tests/e2e`, chromium, 3.14.7) 106 passed; `scripts/check_library_isolated.py` OK on 3.14.7 and 3.12.13 (181 passed, 62 skipped in the isolated run, 187 passed, 62 skipped after the follow-ups; wheel 123 package files; fixture results equal to the source tree); the Purpose demo in fresh venvs outside the repository printed the expected line on 3.14.7 and 3.12.13. Ruff check and format clean on the 47 changed .py files. No Co-Authored-By or Generated-with line in any commit. Not verified locally: Python 3.11, Linux, the CI jobs themselves, macOS.
  - [x] (2026-12-04) Milestone 4 maintainer follow-ups: answers (3) and (4) of 2026-12-04 built on local branch `feat/extraction-library-m4` (d5dd39a5 -> 0a26ff89, not pushed); answers (1), (2) and (6) needed no code. Commits: 2d90800a (the contract fingerprint also hashes the classifier's `document_type` enum from `CLASSIFICATION_SCHEMA`, sorted; every pin set to the new exact value; 48 `config_fingerprint` values in 47 rows fixtures refrozen), 6fa962e7 (a new or removed document type moves the fingerprint, a reordering does not), 4eb53b5f and f9baa9d7 (docs/EXTRACTION.md), 45a7340c (`jsonschema>=4.18,<5` in requirements-dev.txt; requirements.lock gains only attrs 26.1.0, jsonschema 4.26.0, jsonschema-specifications 2025.9.1, referencing 0.37.0 and rpds-py 2026.9.1), 64b54d5e (result JSON checked by jsonschema's Draft 2020-12 validator with a strict integer type; the meta-schema test no longer skips; the home-grown fallback validator removed), 0a26ff89 (jsonschema stays test-only: isolation import roots, import-boundary forbidden list, packaging test). Frozen values, both interpreters: contract fingerprint `cc67e3fbebde2be4` -> `67359b84c12432e1`; `CACHE_VERSION` `v_auto_786a1127` -> `v_auto_b8d93257` (`contract.py` is hashed); net from fd3b5f23 still one rotation, `v_auto_fee159f3` -> `v_auto_b8d93257`, and one fingerprint change, `75db43f33b818935` -> `67359b84c12432e1`. Unchanged: `__version__` 0.1.0, carrier hints `bff43b78d526`, commercial_auto `1.0.0 v_f6a8956e`, personal_auto `1.0.0 v_2de2e038`, the 105 replay dumps (35 cases; CA 33, PA 2) and the 7 Gemini-row dumps byte-identical to d5dd39a5; the 48 rows dumps differ only in `config_fingerprint` (48 lines in 47 files); evaluation manifest fingerprints default `de1c4be67588c64a`, `--product commercial_auto` `b92c505194b64898`, `--product personal_auto` `9cab6acbf771eb12` (reports differ only in `config_fingerprint` and `cache_version`); the wheel's declared dependencies (pypdf, filelock, `gemini` extra google-genai; no jsonschema). The isolated fixture results move only through `contract.fingerprint`: commercial_auto_coi PASS a5a3f3813b03a7f7 -> aaa4860b2d8f6256, commercial_auto_dec PASS f574baab50b99e82 -> 0fd385129b40eb62, personal_auto_dec PASS 1de063cdf2bc8752 -> 8acd6138beec659e. Final verification at 0a26ff89: oracles 1261 passed on Python 3.14.7 and 3.12.13 (d5dd39a5: 1253 / 1252 + 1 skipped); boundary with `-P` 74 passed on both; non-browser closure 4366 passed, 36 skipped on 3.14.7 and on 3.12.13, 0 failed (d5dd39a5: 4357/36 and 4356/37; +9 collected: tests/library/test_contract_fingerprint.py +6 with one test renamed, tests/library/test_public_api.py +1, tests/test_cache_version.py +1, tests/test_library_packaging.py +1; the 3.12 jsonschema skip is gone); `scripts/check_library_isolated.py` OK on 3.14.7 and 3.12.13 (187 passed, 62 skipped; 181 at d5dd39a5, +6 fingerprint tests; jsonschema is not installed in the isolated venv and test_public_api.py stays skipped there), installed wheel equal to the source tree. Ruff check and format clean on the 47 .py files changed since fd3b5f23. Seven commits by lutfikeskin with no Co-Authored-By or Generated-with line; AGENTS.md changed only in b717067a; nothing under artifacts/ committed. Browser suite not rerun (no web code changed). Not verified locally: Python 3.11, Linux, the CI jobs.
- [ ] Milestone 5 (reduced): internal checks only: data-handling tests, disposition-aware metrics per product, and `pip-audit`. The support matrix, the `UNEVALUATED_ROUTE` default, the customer evaluation command and the buyer documentation are not planned.
- [ ] Milestone 5b (reduced): grounding, form-field and XFA reading, typed normalizers, resource caps with run status, provider-output rules, and a light fuzz and corpus job. The rest is not planned.
- [ ] Milestone 5c (optional prototype): text-first extraction measured against PDF upload. Only if a project needs lower cost or local models.
- [ ] Milestone 6: not planned unless a company project needs another provider.
- [ ] Milestone 7: product breadth, one product module per pull request, built with the Milestone 3d scaffold in the maintainer's chosen order.
- [ ] Milestone 8: document-type breadth (quote, loss run, binder, notice) through a document-goal module seam.
- [ ] Milestone 9 (reduced): internal 1.0. Remove the shims, decide the final package name, tag a release that other projects pin. The commercial release is not planned.

## Surprises & Discoveries

- Observation: the extraction package reaches 41 first-party modules outside itself, including the 2,068-line ORM module `core/database.py`, Alembic and SQLAlchemy, even though only a handful of its own files touch persistence.
  Evidence: an AST import walk over `modules/extraction/**/*.py` (excluding `evaluation/`) listed `core.database`, `core.application.extraction_runs`, `core.application.usage_service`, `core.audit`, `core.platform.production` and 36 others. The direct entry points are `modules/extraction/pipeline.py` lines 12 to 17, `modules/extraction/entry.py` lines 5 to 7 and `modules/extraction/gemini_transport.py` lines 18 to 31.
- Observation: some modules that look like pure domain code drag in the database indirectly. `core/policy_limits.py` imports `core/coverage_persistence.py`, which imports the ORM class `Coverage` from `core/database.py`. `core/telemetry.py` imports `.database` and SQLAlchemy. `core/platform/pdf_sandbox.py` imports `core/application/pdf_upload.py`.
  Evidence: `core/policy_limits.py` line 21 `from core.coverage_persistence import coverage_to_dict`; `core/coverage_persistence.py` line 8 `from core.database import Coverage`.
- Observation: there is an import cycle across the future library boundary. `core/coverage_ontology.py` imports `COMMERCIAL_AUTO_CONSTRAINT` from `modules/extraction/products/commercial_auto/ontology.py`, and many extraction files import `core.coverage_ontology` back. `modules/extraction/__init__.py` resolves `process_pdf` lazily for this reason, and `tests/test_product_profiles.py` has fresh-interpreter import-isolation tests that guard it.
  Evidence: `core/coverage_ontology.py` imports only that module; `_IMPORT_ISOLATION_SCRIPTS` in `tests/test_product_profiles.py`.
- Observation: the evaluation manifest currently lists zero fixtures, while the tracked baseline still describes a five-case sanitized run (field accuracy 0.971, critical scalar accuracy 0.980, estimated cost 0.014 USD for five documents, p95 latency 17.3 s). The fixtures were removed in commit `e67cbdb5` ("remove old testing PDFs"). Accuracy parity of a code move therefore cannot be measured today; only prompt, schema and replay parity can.
  Evidence: `tests/accuracy_manifest.json` has `"fixtures": []`, `"required_release_fixture_count": 40`, `"required_private_holdout_count": 25`; `tests/accuracy_baseline.json` `readiness.sanitized_count` is 5.
- Observation: no end-to-end provider fake exists. Pipeline tests patch about fifteen internals with `unittest.mock`, so they cannot prove that a moved pipeline still produces the same output.
  Evidence: `tests/test_extraction_validation_pipeline.py`, `_common_patches`.
- Observation: nine test files patch extraction or soon-to-move `core` and `utils` internals by string path. Those patches would silently stop working after a move behind a shim, so Milestones 2 and 3 retarget them in the same commit as each move.
  Evidence: a regex search for string targets on `modules.extraction.*`, the moved `core.*` modules and `utils.*` matched `tests/test_extraction_assembly.py`, `test_extraction_local_cache.py`, `test_extraction_strategy.py`, `test_extraction_validation_pipeline.py`, `test_gemini_transport.py`, `test_pdf_sandbox.py`, `test_pipeline_parse_error.py`, `test_policy_search.py` and `test_targeted_verification.py`.
- Observation: the extraction path uses only `pypdf` (BSD licensed) for PDF parsing. `pymupdf` (AGPL licensed, which would be a problem for a closed commercial library) is used elsewhere in the app (`modules/pdf_form.py`, `modules/coi/generator.py`, the daily summary) but never by extraction.
  Evidence: `grep` for `fitz|pymupdf|pypdf` imports; `modules/extraction/pdf_ops.py` and `core/platform/pdf_sandbox_child.py` import `pypdf` only.
- Observation: the production Docker image sets `PYTHONPATH=/app` and copies the whole repository after installing `requirements.txt`. A new top-level package directory at the repository root is importable in production with no Dockerfile or requirements change.
  Evidence: `Dockerfile` lines 4, 15 to 18.
- Observation: the repository has no `LICENSE` file, so the code is unlicensed proprietary code by default. It is mirrored to the company's GitLab, from which the company's IT team deploys production.
  Evidence: `ls LICENSE*` finds nothing; `git remote -v` shows `gitlab` and `origin`.
- Observation: the classifier already knows eight policy types, but only two have product profiles and only Commercial Auto has validators.
  Evidence: `modules/extraction/schemas.py` `CLASSIFICATION_SCHEMA` enum: `personal_auto`, `commercial_auto`, `general_liability`, `bop`, `commercial_package`, `umbrella`, `motor_truck_cargo`, `unknown`; `_PROFILES` in `modules/extraction/product_profiles.py`.

- Observation (Milestone 1): the first replay oracle hashed only the result payload. It did not see the prompt or schema the pipeline sends. Sending the Commercial Auto schema on a Personal Auto request, rewording the verifier prompt, and rewording the classifier prompt all passed it, and also passed the 91 tests in the seven existing extraction suites.
  Evidence: mutants M28, M15 and M18 in the review's mutation run. The fix is per-request digests in `tests/library/test_pipeline_replay.py`, and all three are now killed.
- Observation (Milestone 1): the plan's volatile key `extraction_run_id` did not match the payload's real key `_extraction_run_id`, so a database row id sat inside every frozen hash. It was stable only because each test gets a fresh in-memory database.
  Evidence: a recursive key scan found no `extraction_run_id` anywhere. The key is now stripped and asserted equal to the `ExtractionRun` row id, and a two-runs-on-one-session test proves the hash ignores it.
- Observation (Milestone 1): two possible latent app defects, frozen as observed rather than fixed, because Milestone 1 changes no production code. First, the classifier call's tokens and cost are missing from the returned usage and the run row (`classify_policy` never calls `_record_llm_usage`). Second, a lower-case VIN is upper-cased in `vehicles[].vin` but not in the coverage row's `vehicle_vin`. Validators normalize it, so no finding results. If either is fixed later, the frozen values change on purpose.
  Evidence: the classifier-routed and lower-case-VIN replay cases.
- Observation (Milestone 1): in unpinned runs the payload's `classification` is the model's own classification from the extraction response, not the routing decision. Routing is therefore asserted through `ExtractionRun.routing_source` (`user_pinned`, `text_hints` or `llm`) and the run's resolved policy type, document type and goal.
- Observation (Milestone 1): the maintainer's machine runs the project venv on Python 3.14.7, while CI and AGENTS.md use 3.12. A separate venv, `.venv-ci` (Python 3.12.13, made with uv), exists locally, and every Milestone 1 test was run on both.
- Observation (Milestone 1): `google.genai` ships a nested `google.genai.tests` package, and walking pypdf, filelock and google.genai under the runtime guard hit no forbidden name on 3.12 or 3.14. Adding `tests` to the forbidden list is safe, because the guard matches top-level names only.

- Observation (survey, 2026-11-28): `requirements.lock` pins `pypdf==6.18.0`, which predates a wave of pypdf denial-of-service advisories (memory blowups and infinite loops on crafted PDFs) published in October and November 2026, some fixed only in 7.1.1 and 7.2.0. A separate session is checking and upgrading this. OSV lagged GitHub for the newest advisories, so a clean `pip-audit` alone was not proof of safety.
- Observation (survey): package metadata understates license obligations. `opencv-python-headless` declares Apache-2.0 but its own README says every wheel bundles FFmpeg under LGPL-2.1. A Hugging Face model (NuExtract-2.0-4B) is tagged MIT although its base model is under a research-only license. `unstructured` sends usage pings to its servers by default. Ollama models tagged `-cloud` run off-machine through the local API.
- Observation (survey probes): common parsers guess silently. `python-dateutil` fills missing date parts from today's date. `dateparser` returns clock-dependent dates even in strict mode. `vininfo` passes the placeholder VIN `11111111111111111`. The `zipcodes` package accepts the malformed ZIP+4 `75201-12`. `us.lookup()` maps the English word "or" to Oregon. Each needs a wrapper that fails closed.

- Observation (Milestone 3d Phase 2): The note's inventory figures are stale: on 46ea1b1c there are 32 registry codes in 10 family values (8 family modules), 27 vocabulary entries, 52 aliases to 22 codes, and 35 replay cases (PA 2, CA 33), not 33/9, 28 definitions and 31 cases.
- Observation (Milestone 3d Phase 2): Vocabulary membership overrides constraints: a code whose vocabulary policy_types lists a product stays in that product's vocabulary view even if the constraint forbids it; only unlisted codes follow the constraint. The manifests therefore carry explicit legacy vocabulary listings. PA's forbidden cargo codes are redundant today (cargo is not in PA's families) but are kept verbatim for POLICY_TYPE_CONSTRAINTS parity. The order of PA allowed_families is visible only in the POLICY_TYPE_CONSTRAINTS view, which must keep the legacy order.
- Observation (Milestone 3d Phase 2): Three membership sources per product (family constraint, explicit usages, vocabulary listing) are now explicit and cross-checked at build time; the family-level defaults (PA admits the whole "other" family, CA admits GL and cargo) became visible without changing behaviour.
- Observation (Milestone 3d Phase 2): The family value general_liability equals the legacy stub product id, so the catalog cannot be literally product-name-free; a Phase 3/4 "only products/ may name products" rule must exempt family values.
- Observation (Milestone 3d Phase 2): Commercial Auto edits are not isolated from the legacy stubs: every policy type without a profile gets COMMERCIAL_AUTO_FULL_POLICY_SCHEMA and the CA-flavoured shared default prompt spec. Personal Auto edits are fully isolated from the stubs. This is the note's schema_family capability for Phase 3.
- Observation (Milestone 3d Phase 2): Listing a vocabulary code no product listed before changes the prompt registry of every policy type without a constraint (bop, commercial_package, motor_truck_cargo, umbrella, unknown) through the verbatim default-allow rule (pinned, de7009d5).
- Observation (Milestone 3d Phase 2): A manifest edit reaches requests only through views built once at import and cached by get_cached_registry_json; a real edit needs a re-import (the tests regenerate the views in place).
- Observation (Milestone 3d Phase 2): The VERSION files ship only because the repository is imported from source: read_version_file and product_module_identity read them (and the product .py files, top level only) at import or run time. Milestone 4's wheel must include policyextract/products/*/VERSION and the sources; subpackages under a product would not be hashed today.
- Observation (Milestone 3d Phase 2): With only one tracked manifest of 0 fixtures and no Personal Auto baseline, per-product evaluation is proven on a synthetic two-product corpus plus the byte-split Commercial Auto baseline. The whole-manifest cohort fingerprint couples products: adding a Personal Auto fixture would make a Commercial Auto M07 gate report cohort_fingerprint_mismatch.
- Observation (Milestone 3d Phase 2): Step 1 to 5 verifiers found, and repairs fixed: the parity suite missing from the oracle command (e0754817), no test that the views feed CACHE_VERSION (8ddcc230, mutant M18), the cache identity written from the routing profile so low-confidence classified documents re-extracted on every upload (5e24b991, blocking), no test that the product digest covers product files (5e24b991), no test of the live runner's product filter (5829dbe0). The final review found six more (3bec925f, b9bd67a0, e206ea50, affa509b, de7009d5, a3b7e5ca; details in H).
- Observation (Milestone 3d Phase 2): The 37 skipped tests one step 5 closure reported were not reproduced: the final closure has 36 skipped on both interpreters, the same as 46ea1b1c.
- Observation (Milestone 3d Phase 2): A mutation run on the registry builder found three checks no test failed without: shape_widening's "adds structures" and "allows a limit descriptor" reasons, and the refusal of a legacy constraint naming an unknown family or forbidden code. Each now has a test that isolates it (commit e206ea50). test_a_version_that_differs_from_the_manifest_is_refused hard-coded 1.0.1 and would have broken on the natural next Commercial Auto patch; it now derives the probe from the manifest (commit affa509b, test-setup change, assertion unchanged).
- Observation (Milestone 3d Phase 3): Splitting the cache scope (G1) opened a stale-hit gap the shared version used to hide: without a user selection, routing can scope a run to product A while postprocess adopts the model's policy type B, and the result recorded only B's identity. The parity review found it; product_module.produced_by closes it (fa0276c6).
- Observation (Milestone 3d Phase 3): Some Commercial Auto edits still reach every stub and unscoped run by design (schema_family: the CA full-policy schema and output contract), as do every product's routing inputs and the RENTAL lookup. These three couplings rotate the shared CACHE_VERSION and are pinned by tests.
- Observation (Milestone 3d Phase 3): The cache identity now depends on shipped sources: routing hooks are hashed through inspect.getsource, and the product digest hashes every non-hidden file under the package (rglob, read as UTF-8). A bytecode-only install fails at import, a non-UTF-8 file in a product package raises on every cache read and write, and stray untracked files change a local digest.
- Observation (Milestone 3d Phase 3): The shared-code product-name test is static: it reads string literals and imports, so concatenated strings, startswith prefixes, bytes literals and *_PROFILE attribute access get past it (accepted limits).
- Observation (Milestone 3d Phase 3): has_capability returns False for non-string policy types where the old set-literal sites raised TypeError; only a schema-violating provider response reaches it, and the run still fails one step later.
- Observation (Milestone 3d Phase 3): core.coverage_ontology.__all__ dropped COMMERCIAL_AUTO_CONSTRAINT (still importable) and gained the reason-code names; across the 64 Milestone 9 shims, dir() only gained names.

- Observation (Milestone 3d Phase 4): A product outside the classifier's policy_type enum cannot be enabled: the runner refuses the user selection, the provider's classification cannot name it and replaces a text hint, and tests pin manifests to the enum. Adding an enum value moves every product's request digests, so it is a maintainer decision per product.
- Observation (Milestone 3d Phase 4): Product-specific top-level result sections are requested from the provider and then dropped: apply_parsed_extraction and assemble_extraction_result keep only the shared keys, and validate_and_enrich is never called by the pipeline.
- Observation (Milestone 3d Phase 4): tests/products alone exposed a pre-existing order dependency (test_isolation cached product digests after in-memory edits); fixed with an autouse fixture (479d352f).

- Observation (Milestone 4): `contract.py` is one of the shared hashed files, so any change to the contract fingerprint also rotates `CACHE_VERSION`. Planned change (c) therefore moved `CACHE_VERSION` a second time on the branch (`v_auto_361c50e3` -> `v_auto_786a1127`), although a deployment from fd3b5f23 sees one rotation.
  Evidence: prototype measured `v_auto_361c50e3` -> `v_auto_58f6af5e` with 0.0.0, and the committed change gives `v_auto_786a1127`; values re-measured at fd3b5f23 and d5dd39a5 on 3.12.13 and 3.14.7.

- Observation (Milestone 4): before Milestone 4 the classifier `policy_type` enum reached only `CACHE_VERSION` and the request digests, never the contract fingerprint, so a policy-type addition did not version the contract that evaluation reports and run records name. Adding a document_type enum value still moved `CACHE_VERSION` (`v_auto_48c65c84` in a scratch copy) but not the fingerprint, until the 2026-12-04 follow-up 2d90800a added the sorted document_type enum to it.
  Evidence: scratch copies under m4/rev_api/fp on 3.12.13: new policy type -> fingerprint `25e30e6fdcc61e77`; new document type -> fingerprint unchanged `cc67e3fbebde2be4`.

- Observation (Milestone 4): hatchling looks for a `.gitignore` from the build folder up to the `.git` boundary, applies it and force-includes it in the sdist; `ignore-vcs = true` does not stop the force-include. A local `.gitignore` in the build folder is the workaround.
  Evidence: the first sdist built under `artifacts/library-build/` contained the repository's `.gitignore`.

- Observation (Milestone 4): one `--hash` on a requirements line switches pip into require-hashes mode for the whole install, so a hashed wheel URL with lower-bound dependencies is refused.
  Evidence: `pip install -r` with the old README line printed "In --require-hashes mode, all requirements must have their versions pinned with ==".

- Observation (Milestone 4): `Extractor(usage_meter=...)` only prices tokens; the budget is enforced only by the meter given to `GeminiProvider`. `ExtractorConfig.request_timeout_seconds` and `max_output_tokens` are read by nothing but `GeminiProvider`'s defaults. On Windows the PDF sandbox's memory cap is not enforced (`pdf_sandbox_max_memory_mb=1` still gave PASS; the deadline works). `GeminiProvider.upload_document` writes the PDF to a temporary file. `GOOGLE_GENAI_USE_VERTEXAI=true` silently retargets `GeminiProvider(api_key=...)` to Vertex AI.
  Evidence: reviewer scripts under m4/rev_api and m4/novice (synthetic data, no request sent).

- Observation (Milestone 4): an unpinned install of the wheel today resolves pypdf 7.2.0, filelock 4.3.2 and google-genai 3.7.0 (new majors), while the lock has 6.18.0, 3.32.5 and 2.25.0. The isolated tests and the three fixture results were identical under both sets.
  Evidence: `check_library_isolated.py` and `--unconstrained` on 3.12; the Purpose demo in a fresh 3.14.7 venv installed pypdf 7.2.0 and filelock 4.3.2.

- Observation (Milestone 4): wheels built from the same tree by different interpreters have identical member names, contents and timestamps but different file SHA-256 (the zip bytes differ, likely compression). The release notes' SHA-256 therefore belongs to one specific build.
  Evidence: the 3.14.7 build sha256 ebb0a482... and the 3.12.13 build e10473a5..., 127 members equal in name, bytes and date_time.

- Observation (Milestone 4): with an Extractor-owned cache the routing source could not be recovered from a cached payload: for auto-routed runs `apply_parsed_extraction` replaces the classification with the extraction model's own, whose signals are free text, so hinted and classifier runs look the same.
  Evidence: three hinted replay cases reported "text_hint" fresh and "classifier" from the cache before 90d2831d.

## Decision Log

- Decision (2026-11-28 rescope): the library is internal, not a commercial product. The goal is a separate library with hard boundaries that the company's insurance projects reuse, instead of extraction code buried in the app.
  - **Kept:** Milestones 1 to 4. The new Milestone 3d. The internal parts of Milestone 5b: grounding, form-field and XFA reading, typed normalizers, resource caps with run status, provider-output rules, and a light fuzz and corpus job. Milestones 7 and 8, now built on Milestone 3d.
  - **Reduced:** Milestone 5, to data-handling tests, per-product disposition metrics and `pip-audit`. Milestone 9, to an internal 1.0: remove the shims, settle the name, tag a release.
  - **Optional:** Milestone 5c.
  - **Not planned:** the support matrix and the `UNEVALUATED_ROUTE` default, the customer evaluation command, buyer documentation (model card, procurement data-flow, provider-terms notes), Milestone 6 unless a project needs another provider, the commercial release work (licensing, signed releases, design partners), and maintainer actions 1 to 7.
  - **Superseded earlier entries:** the support-matrix and "supported route" gate (its thresholds remain only as an optional internal quality bar per product); the `UNEVALUATED_ROUTE` default; "no runtime license-key enforcement" (moot); "Vertex AI first" (deferred); the ScanCode wheel scan (kept only if a copyleft dependency is ever considered). Still in force: the ACORD rule, the dependency-license allowlist (permissive licenses keep the library usable in any company project), and the no-Rust and no-MuPDF decision.
  Rationale: the maintainer's words: "all I wanted was to keep this Insurance Documents Extraction pipeline as a separate library I will worry about instead of buried into the app, so I can use this in different insurance related projects we have and have clear boundaries". They confirmed the rescope with "Yes" in a side conversation forked from this session.
  Date/Author: 2026-11-28 / Claude with the maintainer
- Decision: the library is organized one module per product, with a coverage catalog. It is designed and built in a new Milestone 3d, placed after the pure moves of Milestones 2 and 3b and before the Milestone 4 API freeze.
  Rationale: the maintainer's words: "I want to make sure the library is cleanly modularized per each insurance product, and have the coverage types specified cleanly inside it. Because I have missing coverage types, product types and in future, when I want to build them, I need this process to be risk free, easy and decoupled, so I can test each product and their performance individually while iterating."
  - Restructuring during the pure moves would make parity failures impossible to diagnose, so Milestone 3d comes after them.
  - Restructuring after Milestone 4 would break a public API that consumers already pin, so it comes before.
  - The design is not settled ("It will also need some investigation to design how the product, coverage design should be done"), so Milestone 3d opens with an investigation and a prototype.
  Date/Author: 2026-11-28 / Claude with the maintainer
- Decision: distribution, settled in Milestone 4. Now: keep the library in this repository, build a wheel in CI, and let other projects install a pinned version, from a GitHub release asset or from the company GitLab package registry. Later: move the library to its own repository once a second project depends on it and its release pace differs from the app's.
  Rationale: keeping it here avoids two-repository pull requests while the code is still moving, and a pinned wheel already gives consumers a hard boundary. The GitLab registry belongs to the IT team, so using it needs the maintainer's OK and goes through them; until then, GitHub releases work with no IT involvement.
  Date/Author: 2026-11-28 / Claude
- Decision: distribution is a GitHub release wheel. The maintainer answered "From Github release galiba" (Turkish: "from GitHub release, I think"). CI attaches the wheel to a release tagged `policyextract-v<version>`, and other company projects install it by URL with a pinned version. The GitLab package registry is not used for now, so no IT request is needed. Moving the library to its own repository stays the later step.
  Date/Author: 2026-11-28 / the maintainer
- Decision: `docs/execplans/personal_auto_product_module.md` is folded into Milestone 3d. Personal Auto becomes the first product built under the new module layout, using library paths, and that plan's Milestones 1 to 3 run as part of Milestone 3d. Its Milestone 4, a measured baseline, stays blocked on reviewed documents.
  Rationale: building Personal Auto in the old layout and migrating it again would do the same work twice.
  Date/Author: 2026-11-28 / Claude
- Decision: no Rust rewrite, and no clean-room reimplementation of MuPDF. Nobody on this project reads AGPL or GPL source to implement library code.
  Rationale: this pipeline's failures come from the model misreading documents, unusual layouts, scans, and provider outages, none of which a language change fixes. The PDF parsing is already memory-safe pure Python in a sandboxed child process, and run time is dominated by the provider call. A "clean room" in which the same person reads the original code and writes the replacement is not clean, and it would create derivative-work risk for a closed-source product. Permissively licensed engines (pypdfium2 and others) give the same capability.
  Date/Author: 2026-11-28 / Claude with the maintainer
- Decision: Milestone 5b's runtime candidates are pypdf (≥7.2, BSD-3-Clause), pypdfium2 (Apache-2.0 or BSD-3-Clause), Pydantic v2 strict (MIT), python-dateutil (BSD-3-Clause), Babel (BSD-3-Clause), phonenumbers (Apache-2.0), us (BSD-3-Clause), RapidFuzz (MIT, signal only), vininfo (BSD-3-Clause), defusedxml (PSF) and google-re2 (BSD). Optional extras, only after a measured experiment: RapidOCR with PaddleOCR ONNX models (Apache-2.0), Tesseract via tesserocr (Apache-2.0 and MIT), pikepdf/qpdf (MPL-2.0 unmodified, Apache-2.0), Camelot on its default backend (MIT), Docling with offline models (MIT and Apache-2.0 or CDLA-Permissive). Dev and test only: Hypothesis, hypothesis-jsonschema, Atheris, respx, cosmic-ray or mutmut, pip-audit, osv-scanner, pip-licenses, ScanCode Toolkit, cyclonedx-bom, griffe, mypy, pytest-timeout.
  Rationale: each was checked on 2026-11-28 against its LICENSE file or PyPI entry, and each fills a gap the survey found. The rejected candidates and their reasons follow in the next entry.
  Date/Author: 2026-11-28 / Claude, from the verified survey
- Decision: rejected for runtime use:
  - PyMuPDF and borb (AGPL);
  - poppler and the `pdftotext` wrapper (GPL core under an MIT wrapper);
  - Marker and Surya (model weights restricted by company revenue);
  - MinerU (custom license, and AGPL weights for its vision model);
  - Nougat (non-commercial weights);
  - EasyOCR (LGPL dependency, and stale);
  - python-stdnum and nameparser (LGPL);
  - LiteLLM (a 2026 supply-chain compromise, and a proprietary directory in the same repository);
  - `unstructured` (telemetry on by default, and GPL poppler for PDFs);
  - `json-repair` as a data path (it hides truncation);
  - `dateparser` (clock-dependent output).

  HypoFuzz is rejected even for CI, because its license forbids any use in a commercial organization. The OmniDocBench and FUNSD datasets are rejected even for internal evaluation, because their terms are non-commercial.
  Rationale: each is a licensing trap, a supply-chain risk, or behavior that fails open.
  Date/Author: 2026-11-28 / Claude, from the verified survey
- Decision: review authority adds deterministic grounding. A critical identifier the model returns must be found, exactly or after documented normalization, in the document's own text or form values; otherwise it gets `REVIEW`. Model or provider confidence stays advisory metadata. The library enables grounding by default; the app opts out until the maintainer decides.
  Rationale: grounding is the strongest available defense against confident hallucinations, and it fits the AGENTS.md rule that review authority comes from deterministic signals. Making it the default in the app would change the app's dispositions, which a refactoring plan must not do silently.
  Date/Author: 2026-11-28 / Claude
- Decision: the license gate scans built wheel contents with ScanCode Toolkit, in addition to package metadata, and it reads PEP 639 `License-Expression`.
  Rationale: metadata alone misses bundled LGPL code (the opencv and FFmpeg case), and it reports pypdf and google-genai as unknown.
  Date/Author: 2026-11-28 / Claude, from the survey critic

- Decision: the forbidden set is the original list plus `tests` and `reporting`, which are first-party packages importable from the repository root. A completeness test derives the first-party names from `git ls-files` and fails when a new top-level package is missing from the list. A static AST pass over `policyextract/**/*.py` complements the runtime walk. It flags forbidden imports at any depth (function bodies, `TYPE_CHECKING`, module `__getattr__`), literal and computed dynamic imports, relative imports that escape the package, and import-system tampering (`sys.path`, `sys.modules`, file-path loaders, `runpy`), with empty allowlists. The guard runs with `-P` and a neutral working directory, and imports the copy that `importlib.util.find_spec` resolves in the parent, so the Milestone 4 isolated run checks the installed wheel.
  Rationale: the runtime walk cannot see code that runs only at call time, and the code that moves in Milestones 2 and 3 contains such imports (for example inside `ExtractionPipeline.run`). A pure move behind shims keeps such an import working, so neither oracle would notice it.
  Date/Author: 2026-11-28 / Claude, from the verified Milestone 1 review
- Decision: the replay oracle freezes three things per case: a result hash (typed JSON encoding, compact separators, with `_extraction_run_id` and timing keys stripped), one digest per provider request in call order (request type, model, prompt, response schema in the provider's key order, thinking level, MIME type, metadata and document token, without `correlation_id`), and the stripped usage dictionary as a literal, so a failure names the key that changed. Variant cases are built in code from the base fixtures with small named edit functions rather than stored as many JSON files.
  Rationale: the move must keep both what the provider receives and what the app returns. Per-request digests name the request that changed, and code-built variants keep each variant's difference from the base visible.
  Date/Author: 2026-11-28 / Claude, from the verified Milestone 1 review
- Decision: the replay test uses a real `UsageService` on the test SQLite session, not a `MagicMock`.
  Rationale: the pipeline reads `usage_service.PRICING`. A mock would put a nonsense cost of 1.0 into the frozen payload.
  Date/Author: 2026-11-27 / Claude

- Decision: the library lives in this repository as a top-level package directory `policyextract/` at the repository root, next to `core/` and `modules/`. Packaging metadata lives in `packaging/policyextract/` and a build script assembles a staging folder from both.
  Rationale: the app imports it with no install step in development (commands run from the repository root) or in production (`PYTHONPATH=/app`), so the Dockerfile, `requirements.txt` and the IT team's deployment stay untouched. A separate repository would force two-repository pull requests for every move. Splitting out later is a copy of one directory.
  Date/Author: 2026-11-27 / Claude
- Decision: packaging uses a `pyproject.toml` inside `packaging/policyextract/`, never at the repository root, with no `[tool.*]` sections. Ruff stays configured only by `ruff.toml`.
  Rationale: AGENTS.md says "The project has no `pyproject.toml`; do not add one for tooling." Building a wheel needs one, and this file is packaging metadata, not tooling. Under the AGENTS.md "Working with these rules" section, this is proposed openly as a rule clarification in Milestone 4, not worked around silently.
  Date/Author: 2026-11-27 / Claude
- Decision: the working import name is `policyextract`. The final product name is the maintainer's choice (trademark and index availability), and the rename happens once in Milestone 9 with a mechanical search-and-replace.
  Rationale: the code can move now. A name chosen without a trademark search could be wrong, and renaming one top-level package is cheap.
  Date/Author: 2026-11-27 / Claude
- Decision: the dependency direction is one-way: application code may import `policyextract`, and `policyextract` may never import `core`, `modules`, `web`, `worker`, `integrations`, `utils`, `scripts`, `tests` or `reporting`, nor SQLAlchemy, Alembic, FastAPI, Celery, loguru, Redis, boto3 or PyMuPDF. A fresh-interpreter runtime test and a static AST test enforce this from Milestone 1 (see the 2026-11-28 decision below).
  Rationale: this is the property that makes the code a library. A test that fails on the first stray import is cheaper than a later audit.
  Date/Author: 2026-11-27 / Claude
- Decision: every move is a pure move. Old import paths become re-export shims (a module whose whole body is `from policyextract.x import *` plus explicit names), so the 98 test files and the app keep working. Shims are deleted in Milestone 9.
  Rationale: about 11,000 lines move. Moving and rewriting at the same time would make parity failures impossible to diagnose.
  Date/Author: 2026-11-27 / Claude
- Decision: the parity oracle is (a) the existing frozen Commercial Auto prompt and schema hashes in `tests/test_product_profiles.py`, plus the same for Personal Auto, and (b) a new replay test that runs the whole pipeline on a synthetic PDF against a provider fake returning recorded synthetic JSON, freezing a hash of the result with volatile fields removed.
  Rationale: there is no live accuracy baseline to fall back on (zero fixtures). Hashes prove the provider receives identical requests. The replay hash proves assembly, normalization and validation produce identical output.
  Date/Author: 2026-11-27 / Claude
- Decision: the library performs no persistence and no budgeting of its own. Hooks replace them: `UsageMeter` (reserve, settle and release budget), `RunObserver` (run lifecycle and bounded events) and `ResultCache` (optional result cache). The app implements them on top of `UsageService`, `ExtractionRunService`, `persist_event` and `ExtractionCache`. The library ships in-memory defaults: no budget limit unless configured, no observer, no cache.
  Rationale: customers have their own databases and cost controls. Caching extracted policy data to disk by default would surprise a buyer's security review.
  Date/Author: 2026-11-27 / Claude
- Decision: the library logs through the standard `logging` module under the logger name `policyextract` and configures no handlers. The app bridges that logger into loguru in `core/logger.py`.
  Rationale: a library must not take over its host's logging. loguru is an app choice.
  Date/Author: 2026-11-27 / Claude
- Decision: `ExtractionResult` wraps the existing result dictionary (`result.payload`, byte-identical to what `process_pdf` returns today) and adds typed accessors built from it: `disposition`, `findings`, `policy` (the canonical content model), `routing`, `usage`, `contract`.
  Rationale: the app keeps consuming the dictionary, so parity is trivial, and customers get a typed interface. A separate typed pipeline would be a second implementation.
  Date/Author: 2026-11-27 / Claude
- Decision: the canonical content model (`CanonicalPolicyContent` and its parts in `core/canonical_policy/contract.py`, plus `content_from_normalized_payload`) moves into the library. Tenant-bearing drafts, snapshots, projection adapters and the revision writer stay in the app.
  Rationale: the content model is already source-neutral and tenant-free. Tenancy, revisions and the ORM projection belong to the host. This keeps the AGENTS.md Policy Revision and Database rules entirely inside the app.
  Date/Author: 2026-11-27 / Claude
- Decision: "bring your own key" is the only credential model. The library never ships, proxies or meters keys of its own. Providers are objects the caller constructs (`GeminiProvider(api_key=...)` or `GeminiProvider.vertex(project=..., location=...)`), not key strings passed to the extractor.
  Rationale: documents and bills stay between the customer and their provider, and the vendor never processes customer data. That is the strongest privacy position available and simplifies the buyer's vendor-risk review.
  Date/Author: 2026-11-27 / Claude
- Decision: Vertex AI support comes first (Milestone 6) because it uses the same `google-genai` SDK and the same models under Google Cloud enterprise terms and regional processing. A second vendor (for example Anthropic, OpenAI or Azure OpenAI, or a local model) is added only when a named customer requires it, and only after the evaluation shows it meets the gate on that customer's routes.
  Rationale: AGENTS.md says not to add a provider "merely to prove abstraction." A paying customer's compliance requirement is not that, but each provider still multiplies the evaluation work. The plan proposes amending the rule's wording in Milestone 4.
  Date/Author: 2026-11-27 / Claude
- Decision: a route (product, document type, provider model) is `supported` only with at least 40 reviewed sanitized fixtures and 25 private holdout documents from at least 8 distinct carriers, critical-scalar accuracy of at least 0.97, and PASS precision of at least 0.99 on both tiers. PASS precision is the share of `PASS` results whose critical fields are all correct. A route with at least 10 sanitized fixtures is `preview`. Anything else is `unsupported`. These are proposed defaults that the maintainer confirms or changes; the change is recorded here.
  Rationale: 40 and 25 are this repository's existing release counts (`tests/accuracy_manifest.json`). PASS precision is the claim a buyer actually relies on: "if it says PASS, it is right." A field-accuracy average hides that.
  Date/Author: 2026-11-27 / Claude
- Decision: by default the library forces `REVIEW` on routes that are not `supported`, with the new reason code `UNEVALUATED_ROUTE`. The app sets `allow_unevaluated_routes=True` so its behavior does not change during this plan; turning that off in the app is the maintainer's call.
  Rationale: customers get honest defaults. The app, which today returns `PASS` on Commercial Auto with zero fixtures, is not silently changed by a refactor.
  Date/Author: 2026-11-27 / Claude
- Decision: no runtime license-key or "phone home" enforcement in the library. Commercial terms are enforced by contract and by distribution through a private package index with per-customer credentials.
  Rationale: license checks in Python are trivially bypassed, break air-gapped installs, and would add the network call the data-handling guarantee forbids.
  Date/Author: 2026-11-27 / Claude
- Decision: supported Python versions are 3.11, 3.12 and 3.13, enforced by running the isolated library suite on all three in CI. The app stays on 3.12.
  Rationale: enterprise customers lag on Python versions, and a matrix catches 3.12-only syntax that Ruff (target `py312`) will not flag.
  Date/Author: 2026-11-27 / Claude
- Decision: the library never bundles ACORD forms or copies of ACORD forms, in code or in fixtures. Synthetic fixtures are original layouts.
  Rationale: ACORD forms are copyrighted and licensed. Extracting data from a customer's filled form is the customer's business; shipping the form is ours.
  Date/Author: 2026-11-27 / Claude
- Decision (Milestone 2, batch B): `coverage_to_dict`, `coverages_to_dict_list` and `resolve_policy_limits` move to `policyextract/ontology/limits.py`, against the earlier wording that kept them in `core/`. `resolve_limits_from_coverages` is only a call to `resolve_policy_limits`, which reads rows through `coverage_to_dict`, so the listed function could not move without them. All three are duck-typed and import no ORM code. `core/coverage_persistence.py` and `core/policy_limits.py` re-export them. `derive_coverage_flags` (writes ORM attributes), `build_limit_field_diff_changes`, `_normalize_limit_value_for_diff` and the COI row overlay stay in `core/policy_limits.py`. The GL flat-field helpers (`GL_FLAT_REPAIR_FIELDS`, `derive_legacy_gl_flat_fields`, `has_general_liability_from_flat`) also move, because `modules/extraction/gl_flat_limits.py` uses them and `FLAT_LIMIT_POLICY_KEYS` is built from them.
  Rationale: the move must keep the same logic; splitting `resolve_policy_limits` or copying `coverage_to_dict` would have duplicated or restructured code.
  Date/Author: 2026-11-28 / Claude

- Decision (Milestone 2, batch C, redo on the post-#164 base 404ca6cd; supersedes the tag attempt's entry, which passed a pre-decoded `nhtsa_data` and moved the decode before the `str()` coercion): `refine_vehicle_type` is split without moving the NHTSA call. `policyextract._util.vehicle.refine_vehicle_type` keeps the old positional parameters and the `skip_nhtsa` keyword and adds a keyword `decode_vin` (normalized VIN to a flat vPIC Variable-to-Value mapping or None). Its default `_no_vin_decode` never decodes, because the library makes no network calls. The decoder is called at the original point, after the `str()` coercions and `parse_gvw_pounds`, so the call order and every edge case are unchanged (an input whose GVW parse raises, such as `gvw=float('inf')`, still raises before any decode; `test_app_refine_vehicle_type_passes_the_patchable_nhtsa_decoder` checks this). `utils.vehicle_utils.refine_vehicle_type` keeps its signature and passes `decode_vin=decode_vin_nhtsa`, looked up at call time so patches of `utils.vehicle_utils.decode_vin_nhtsa` still apply; `decode_vin_nhtsa`, its `lru_cache` and the network code stay in `utils/`. A diff of the function body against 404ca6cd shows only the parameter and the call name changed. Milestone 3b: when assembly switches to the library import it can call the library function without a decoder; `skip_nhtsa=True` then becomes redundant (the default decoder never decodes) and may be dropped or kept with no behaviour change.
  Rationale: library code outside `policyextract/providers/` may make no network calls, and every caller must keep the same behavior.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 2, batch C redo): accepted side effects of the move. The content dataclasses and `CanonicalPolicyError` now report `__module__` as `policyextract.model.*`, so objects pickled under the old path would not unpickle (nothing pickles them; dataclass repr uses `__qualname__` and is unchanged). Two ruff autofixes touch moved lines: `audit_premium_vs_fleet`'s `Optional[X]` annotations became `X | None`, and `policyextract/model/content.py` imports `Mapping` from `collections.abc` instead of `typing`; no logic changes and nothing introspects those annotations. `parse_currency` keeps its in-function `import re` (the tag attempt's entry said it was hoisted; it is not). Every other moved definition has the same AST as before. Partial shims (`core/canonical_policy/contract.py`, `serialize.py`, `adapters.py`, `_support.py`, `core/collection_compare.py`, `core/premium_metadata.py`, `utils/vehicle_utils.py`, `utils/naic_utils.py`, `utils/text_utils.py`) keep explanatory docstrings, because code still lives in them; the full shims (`utils/policy_number_utils.py`, `utils/premium_audit.py`) use the exact "Compatibility re-export" wording. All 23 shims carry the sentence "Remove in Milestone 9 of the extraction library ExecPlan." on one line (9f60a524; `tests/library/test_moved_knowledge.py` checks it) and list their names in `__all__`. Private names with no remaining outside user (for example `_TEXTUAL_NULLS`, `_NORMALIZED_NAIC_MAPPINGS`, `_FUZZY_NAIC_MAPPINGS`, the `_GVW*` tables) are not re-exported. The fresh-interpreter import-order checks for the moved model and utilities are in `_IMPORT_ISOLATION_SCRIPTS` in the same commit (5d34ff02).
  Rationale: recorded so Milestone 9 and the PR description can point at them.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 2, batch B redo, 09ab28f8): `_ASSEMBLY_HASH_FILES` lists the moved ontology files at their new paths, which also adds `policyextract/ontology/registry.py` and `policyextract/ontology/display.py`; their old paths (`core/coverage_ontology.py`, `core/display_format.py`) were never hashed, although assembly runs them. Cache coverage widens to code assembly already ran. With the new paths this rotates `CACHE_VERSION` from `v_auto_43e3d132` to `v_auto_9790c6d4`, which only invalidates the local result cache. `core/policy_limits.py` leaves the list, because everything extraction used from it now comes from `policyextract/ontology/limits.py`.
  Rationale: the plan says the hashed list includes the moved files at their new paths; hashing only three of the five would have kept a known gap.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 2, batch B redo): the unknown-coverage-code debug line in `policyextract/ontology/normalization.py` logs through `logging.getLogger("policyextract")` with the same message text, instead of loguru, because the library may not import loguru. Until the Milestone 3a bridge in `core/logger.py`, that one debug line does not reach the app's loguru sinks. It is debug level and carries only the code. `test_unknown_coverage_code_logs_through_the_library_logger` pins the logger name and message.
  Rationale: the import boundary forbids loguru; the bridge is planned work in Milestone 3a, not part of a pure move.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 2, batch A): the carrier hints exist twice until Milestone 3b. `CarrierKnowledgeBase` still reads `data/carrier_hints.json`; `static_carrier_hints_digest()`, and so the contract fingerprint, digests the packaged copy `policyextract/resources/carrier_hints.json`. The two must stay byte-identical, or the fingerprint would describe hints the pipeline does not use. `tests/library/test_moved_knowledge.py` checks byte equality, `.gitattributes` pins both to LF, and docs/DEVELOPMENT.md says to edit both together (6a5da2fc). Milestone 3b, when the knowledge base moves, drops the `data/` copy.
  Rationale: the plan copies the file into the package; this records the window in which both copies are live.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 2, batch C redo): placements that differ from the plan text, all following what the moved code calls. (1) `core/collection_compare.py` and `core/premium_metadata.py` do not move to `policyextract/model/`; only the helpers the moved code needs leave them: `is_nullish` and `normalize_nullish_value` to `policyextract/_util/nullish.py`, `parse_premium_parts` to `policyextract/_util/premium.py` (`policyextract/model/_support.py` needs both). The snapshot, signature and provenance code stays in `core/`. (2) `policyextract/model/from_payload.py` takes `content_from_normalized_payload` from `adapters.py` together with what it calls: `_content_from_parts` and the nine `*_from_record` / `*_from_policy` record builders from `serialize.py`. Drafts, snapshots, provenance, tenant checks, serialization, hashing and the projection adapters stay in `core/canonical_policy/`. (3) `policyextract/_util/naic.py` takes `normalize_naic` plus `resolve_naic_number`, `NAIC_MAPPINGS` and the fuzzy carrier registry, because `content_from_normalized_payload` calls `resolve_naic_number`. (4) Cache file lists: `_ASSEMBLY_HASH_FILES` adds `policyextract/_util/vehicle.py`, `premium_audit.py` and `text.py` (`utils/vehicle_utils.py` stays, since assembly calls its wrapper), and `_VERIFICATION_HASH_FILES` adds `policyextract/_util/naic.py` (`normalize_naic`, used by the Commercial and Personal Auto validators). `utils/premium_audit.py` and `utils/text_utils.py` were never hashed before, so cache coverage widens to code assembly already ran; together with the new file contents this rotates `CACHE_VERSION` from `v_auto_9790c6d4` to `v_auto_2bda713d`, which only invalidates the local result cache. (5) The content model and the small utilities are one commit (5d34ff02), not two as "one commit per group" says. `policyextract/model/` imports five of the utility modules (`nullish`, `policy_number`, `premium`, `vehicle`, `naic`), so the model could not move before them; a split would have put the utilities first. The tag attempt combined them the same way (c777b177). Contract fingerprint, carrier hints digest, registry JSON, prompts, schemas, request digests, replay hashes and knowledge pins are unchanged on Python 3.12 and 3.14.
  Rationale: the move must keep the same logic and pass the import boundary at every commit; the PR description and Milestone 9 shim removal should point here.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 2, redo): the per-commit lint step runs on the changed files, not the whole tree. `ruff check policyextract core utils modules/extraction` (line 310) reports about 60 errors in untouched pre-Ruff files, which AGENTS.md says not to mass-fix in unrelated changes; CI's `lint.yml` checks changed files too. Each redo commit ran `ruff check` and `ruff format --check` on its changed `.py` files.
  Rationale: matches AGENTS.md and CI; a tree-wide check cannot pass without unrelated edits.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 3a): the hook protocols in `policyextract/hooks.py` go past the signatures in Interfaces and Dependencies where today's pipeline and transport need more, and Interfaces and Dependencies now shows them as built. (1) `UsageMeter.settle` also takes `error_message: str | None = None` and `latency_ms: int | None = None`, because `GeminiTransport` writes both to `api_usage` on every settled call. (2) `UsageMeter.pricing(model) -> Mapping[str, float]` is new: the pipeline prices a run's usage for the result payload with `UsageService.PRICING`, and the library cannot import that table. `token_cost_usd(pricing, usage)` is the shared formula (cached prompt tokens at the `cached_input` rate). `UnlimitedUsageMeter` and `InMemoryBudgetMeter` take an optional `pricing` table; `InMemoryBudgetMeter` also takes `today` for tests. (3) `RunObserver.step(run, name, status, *, metadata=None, duration_ms=None)`: `record_pipeline_step` stores a status and a duration for every step, which `step(run, name, metadata)` could not carry. (4) `run_finished(run, outcome, *, usage, summary)` and `run_failed(run, error_class, usage)`: `finish_pipeline_run` stores an outcome and usage, `fail_pipeline_run` stores usage, and the pipeline passes no summary on failure. (5) `RunObserver.run_reference(run) -> int | str | None` is new: the pipeline writes the run id to the payload's `_extraction_run_id`, and the handle is opaque to the library. (6) `RunInfo` carries the full `file_sha256` with a `file_sha256_short` property (first 12 characters) instead of a `file_sha256_short` field, because `ExtractionRun.document_sha256` stores the full digest and earlier runs are found by it. It is a digest, not content, so the data-handling rule still holds. `actor_ref` defaults to None.
  Rationale: Milestone 3b must switch the pipeline to these hooks with identical rows in `extraction_runs`, `extraction_run_steps`, `app_events` and `api_usage`; the plan's shapes would have dropped columns the app writes today. `tests/test_host_hooks.py` compares the rows of the current code path and of the hooks on two databases.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 3a): three pieces the plan places in Milestone 3b landed in 3a. (1) `modules/extraction/provider.py` moved verbatim to `policyextract/providers/base.py`, re-exported by `policyextract.providers`; the old path is an identity shim with the Milestone 9 marker. `policyextract/hooks.py` needs `TokenUsage` and may not import app code. (2) `modules/extraction/host_hooks.py` exists with `DatabaseUsageMeter` and `DatabaseRunObserver` (and the run handle `DatabaseRun`), not wired in, so their equivalence with the current code is tested before 3b and 3c depend on them. (3) `app_extractor_config(env=None)` lives in a new `modules/extraction/host_config.py`, not in `host_hooks.py`, because it is configuration, not a hook; also not wired in. `DatabaseUsageMeter(usage_service, *, session_factory=None, daily_limit=None, reserved_cost=None)` takes the session factory as an optional keyword, not positionally: without one it derives a factory from the service session's engine, as `GeminiTransport` does, and the limits default to `DEFAULT_DAILY_BUDGET` and `GEMINI_RESERVED_COST_PER_CALL`.
  Rationale: the library cannot hold `TokenUsage` without the provider move; building the application hooks early lets their behaviour be pinned against today's code. Milestones 3b and 3c build on these names and must not create duplicates.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 3a): two PDF shims are partial, not identity re-exports. `modules/extraction/pdf_ops.PdfProcessor` subclasses `policyextract.pdf.ops.PdfProcessor` and reads through the application's `read_pdf` (keeping the `modules.extraction.pdf_ops.read_pdf` patch target and the environment limits). `core.platform.pdf_sandbox.read_pdf` and `UnsafePdfError` are the application's: `read_pdf` passes `PdfSandboxLimits.from_env`, the whitelisted child environment and `_CHILD_SCRIPT` to the library and turns library errors into the application classes with the same message and no chained exception; `UnsafePdfError` subclasses both the application's `UnsupportedMediaError` and the library's `UnsafePdfError`. `PdfPage`, `SandboxedPdf`, `PAGE_TEXT_CHAR_BUDGET`, `UNSAFE_PDF_MESSAGE` and `_CHILD_SCRIPT` are identity re-exports. Obligation for Milestone 3b: the moved pipeline must be given the application's reader (or its limits, child environment and error translation); building the library `PdfProcessor` with library defaults would drop the environment limits and raise library errors that the 415 handler and the job runner's `invalid_pdf`/`unsafe_pdf` mapping do not catch.
  Rationale: the library reads no environment and cannot import the application's error classes, which those handlers catch. `tests/library/test_moved_knowledge.py` asserts the non-identity and the subclass relations.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 3a): the PDF sandbox child moved to `policyextract/pdf/_sandbox_child.py` and is still started by file path, `sys.executable -I -B <path>`, not with `-m policyextract.pdf._sandbox_child`. Under `-I` the current directory and `PYTHONPATH` are ignored, so `-m` fails whenever the package is not pip-installed (local development and the Docker image run from source) and every PDF would be refused; a file path works from a checkout and from an installed wheel. `core/platform/pdf_sandbox_child.py` has no shim: nothing imports it, it was only ever run by path, and `tests/library/test_moved_knowledge.py` asserts it is gone. Argv, child options, timeout, memory cap and refusal log text are unchanged. The library's `read_pdf` takes the child environment as an argument (`child_environment(mapping)` keeps the PATH/SYSTEMROOT/TMPDIR/TEMP/TMP whitelist plus LANG); with no argument the child gets LANG only.
  Rationale: the plan allows either form; only the file path works in every way the app runs today.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 3a): library errors form a hierarchy. `PageLimitExceeded` and `UnsafePdfError` subclass `UnsupportedMediaError`, which subclasses `ExtractionError`; `ProviderBudgetExceeded` subclasses `ProviderError`. They define no `__init__` and no `code` or `status_code`, so `error_summary` and the recorded error class are unchanged. The application's `UnsupportedMediaError` subclasses `ApplicationError` first and the library's second, so `detail`, `error_code` and the 415 mapping stay as they are.
  Rationale: today's code treats an over-long or unsafe PDF as unsupported media; the hierarchy keeps one `except` clause catching all three.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 3a): `policyextract/_redaction.py` no longer reads `TELEMETRY_HASH_SALT`. `private_hash` asks a key source installed with `set_hash_key_source(source)`; the default key is empty. `core/telemetry.py` installs a reader of `TELEMETRY_HASH_SALT` on import that reads the variable on every call, as before. Tests check that `web.app`, `worker.celery_app` and `worker.tasks` each install it in a fresh interpreter, and that `core/telemetry.py` is the only app module importing `policyextract._redaction` directly.
  Rationale: the library reads no environment variables. An empty default key would make hashes unsalted silently, so the tests guard every app entry point.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 3a): the logging bridge in `core/logger.py` (`install_library_log_bridge`) forwards the `policyextract` logger to loguru with the record's level, calling site and `exc_info`, sets the logger to DEBUG so debug lines reach `app.log`, sets `propagate = False` so Celery and Bitrix bot root handlers do not print lines twice, and sets `disabled = False`. This closes the Milestone 2 gap for the unknown-coverage-code debug line. Outside the plan, `alembic/env.py` now calls `fileConfig(..., disable_existing_loggers=False)`: with the default, a process that had imported `core.logger` and then ran migrations in-process (the PostgreSQL tests) lost the bridged logger, and with it the PDF sandbox refusal warning, which as a loguru call before 3a could not be silenced that way. The setting applies to every stdlib logger that exists before `env.py` runs, not only `policyextract`, and only to in-process migration runs; production migrations run the Alembic CLI in a separate process. The Milestone 2 caplog pin passes unchanged because pytest attaches its capture handler to every non-propagating logger when a test phase starts.
  Rationale: library lines must reach the app's sinks with the same text and format, including after Alembic configures logging.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 3a): there are two `reraise` settings until Milestone 3b. `ExtractorConfig.reraise` (default `()`, `(SoftTimeLimitExceeded,)` from `app_extractor_config`) is what the moved pipeline's `_best_effort` will use; `DatabaseRunObserver(session, *, run_service=None, reraise=(SoftTimeLimitExceeded,))` has its own, because an observer's best-effort writes must not swallow the soft time limit either and the observer does not see the config. Milestone 3b must build the observer from the same tuple as the config (for example `DatabaseRunObserver(session, reraise=config.reraise)`), so the two cannot drift.
  Rationale: recorded so 3b reconciles the two sources rather than adding a third.
  Date/Author: 2026-12-01 / Claude

- Decision (Milestone 3a): three shims carry the Milestone 9 marker but also hold code the application keeps: `core/platform/pdf_sandbox.py` (`PdfSandboxLimits` and its `PDF_SANDBOX_*` environment reads, the child environment, the application's `UnsafePdfError` and the error translation), `modules/extraction/pdf_ops.py` (the `PdfProcessor` subclass that reads through the application's sandbox) and `modules/extraction/extraction_local_cache.py` (`ExtractionCache`, with `EXTRACTION_CACHE_DIR`, the TTL variable and the `CACHE_VERSION` key). Milestone 9 removes only their re-exports and keeps, or moves into the adapter layer, the application-owned parts.
  Rationale: Milestone 9 finds shims with `git grep`; a mechanical removal of these three files would delete code the application still needs.
  Date/Author: 2026-12-01 / Claude, from the Milestone 3a review

- Decision (Milestone 3b): the product registry moved to `policyextract/products/product_profiles.py`, not `policyextract/products/registry.py`. `tests/test_cache_version.py` asserts that a hashed file named `product_profiles.py` exists, and a second hashed `registry.py` would sit next to `policyextract/ontology/registry.py` in the cache hash lists. The old path `modules/extraction/product_profiles.py` is an identity shim that also re-exports `_PROFILES` (module state) and `COMMERCIAL_AUTO_PROFILE` (358c47fb).
  Rationale: keeps an existing assertion unchanged and avoids two hashed files with the same name.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): there is no `app_result_cache()`. `ExtractionCache` (`modules/extraction/extraction_local_cache.py`) stays the application's cache entry point and wraps a `FileResultCache` (as built in 3a) instead of being the plan's "thin subclass of `FileResultCache` that reads the environment". The application's `ExtractionPipeline` reaches it through the `_open_result_cache`, `_cache_get` and `_cache_put` seams with `get(file_hash, scope)` and `save(file_hash, result, scope)`, as before; the library runner's own default is `self._cache` keyed by `result_cache_key(CACHE_VERSION, scope, file_hash)`, skipped when None. A test pins that the library key equals the application key (ddc97e9a, d8250c4f).
  Rationale: every `ExtractionCache` patch, `cache.save` side effect and `assert_not_called` in the tests keeps its meaning; `worker/tasks.py` is unchanged.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): the application's composition lives in the partial shim `modules/extraction/pipeline.py`, and `modules/extraction/entry.py` is unchanged. That module's `ExtractionPipeline` subclasses `policyextract.pipeline.runner.ExtractionPipeline`, keeps the old constructor `ExtractionPipeline(session, *, provider, usage_service=None)` and `run(..., actor_user_id=None, pdf_document=None)`, and wires `app_extractor_config()`, `DatabaseRunObserver(session, reraise=config.reraise)` (one reraise tuple, as the 3a entry asks), `DatabaseUsageMeter(usage_service)`, the application's `PdfProcessor` (the 3a PDF obligation) and `ExtractionCache`. `entry.process_pdf` still builds `GeminiTransport` and this subclass, so its signature and return type are unchanged. The plan's "rewrite entry.py's process_pdf to compose the hooks with the library runner" is superseded: the tests construct `ExtractionPipeline(session=..., usage_service=...)` and patch `modules.extraction.pipeline.ExtractionCache` and `modules.extraction.pipeline.PdfProcessor`, which the subclass looks up in its own module, so moving the subclass elsewhere would mean retargeting those patches without a behaviour reason (ddc97e9a).
  This extends the Milestone 3a partial-shim rule: `modules/extraction/pipeline.py` (the subclass and `process_pdf`), `core/extraction_canonical.py` (`canonicalize_extraction_payload` stays; only the VIN binding re-export goes) and `core/telemetry.py` (only its `_redaction` and `new_correlation_id` re-exports go) carry the Milestone 9 marker but hold code the application keeps. Milestone 9 removes only their re-exports and moves the subclass into the adapter layer (for example `entry.py` or a new `modules/extraction/app_pipeline.py`, retargeting the two patch paths then), never deletes these files mechanically.
  Rationale: a pure move with no patch-target churn; Milestone 9 finds shims with `git grep` and must not delete the application's wiring.
  Date/Author: 2026-12-02 / Claude, from the Milestone 3b review

- Decision (Milestone 3b): `data/carrier_hints.json` is kept, although the Milestone 2 batch A entry says 3b drops it. Since a054eb77 `CarrierKnowledgeBase()` reads the packaged `policyextract/resources/carrier_hints.json` (an explicit `ExtractorConfig.carrier_hints_path` is read as given), so the `data/` copy is no longer read by the pipeline. Removing it needs assertion changes (the byte-equality test in `tests/library/test_moved_knowledge.py` and `REPO_CARRIER_HINTS_PATH` in the replay oracle). Open maintainer decision: remove `data/carrier_hints.json` and those two assertions in a separate change, or keep the copy. Until then docs/DEVELOPMENT.md says to edit both copies together.
  Rationale: no assertion may change inside the move.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): `CarrierKnowledgeBase` no longer creates `data/` or writes `DEFAULT_HINTS` into the working directory, for any path. A process whose working directory had no `data/` used to get `data/carrier_hints.json` written with `DEFAULT_HINTS`; now nothing is written. The hints it uses are the same, because the packaged file holds the same hints as `DEFAULT_HINTS`; a failed read still falls back to `DEFAULT_HINTS`, and a missing explicit file logs the load error before falling back (a054eb77).
  Rationale: the library writes nothing outside its cache hook.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): one log line changed text. `gl_flat_limits` passed a `%s` placeholder with an argument to loguru, which printed "ambiguous policy rows (%s)" literally; through the stdlib library logger and the application bridge the line now shows the policy row count, which the call always meant. The count is an integer, not policy data; no data or status string changed (2b16e545).
  Rationale: the call is kept byte-for-byte; only the logger that formats it changed.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): modules the plan does not name. `policyextract/pipeline/canonical.py` takes `bind_single_vehicle_coverage_vins` and `_VEHICLE_BOUND_FAMILIES` from `core/extraction_canonical.py`, which assembly calls (2b16e545). `policyextract/pipeline/cache_keys.py` takes `extraction_result_cache_scope` and adds the pure `result_cache_key(version, scope, file_hash)`; `policyextract/_util/ids.py` takes `new_correlation_id`; `modules/extraction/host_config.py` now holds the Celery `SoftTimeLimitExceeded` import and its placeholder, so `host_config` and `host_hooks` no longer import the pipeline (d8250c4f). `ExtractionContext` gained `run_handle`.
  Rationale: the moved runner needs these pieces without importing app code.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): the runner's constructor is `ExtractionPipeline(provider, *, usage_meter=None, observer=None, cache=None, config=None)`, defaulting to `UnlimitedUsageMeter`, `NullObserver`, no cache and `ExtractorConfig()`, not the plan's required keywords, and `run()` takes `actor_ref: str | None` instead of `actor_user_id` (the application subclass passes `str(actor_user_id)`). The PDF and cache seams `_open_pdf`, `_open_result_cache`, `_cache_get` and `_cache_put` are methods a host may override (ddc97e9a).
  Rationale: the runner works with only a provider (tests/library/test_runner_without_app.py); the actor is opaque to the library, as `RunInfo.actor_ref` already was in 3a.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): `CACHE_VERSION` rotated once per commit whose hashed files changed: `v_auto_2bda713d` -> `v_auto_ec30eecd` (e20f78f8) -> `v_auto_c88a73d1` (2b16e545) -> `v_auto_627a7ab2` (358c47fb) -> `v_auto_f8a414ff` (a054eb77) -> `v_auto_512206b2` (d8250c4f) -> `v_auto_7718afe2` (ddc97e9a). Each rotation comes from moved hashed files (import lines, ruff fixes, and in ddc97e9a the runner's cut behind the hooks); it only invalidates the local result cache. The review follow-ups changed no hashed file, so the final value is `v_auto_7718afe2`; put it in the pull request notes.
  Rationale: the plan allows the cache version to move only because hashed files moved; this records each step.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): two application files left the cache hash lists. `utils/vehicle_utils.py` is dropped because assembly now calls the library `refine_vehicle_type` (`skip_nhtsa=True`, so the app wrapper never decoded), already hashed as `policyextract/_util/vehicle.py`. `core/extraction_canonical.py` is replaced at the same position by `policyextract/pipeline/canonical.py`, the code assembly calls; the app file also held `canonicalize_extraction_payload`, which assembly never ran (2b16e545). No application file is hashed any more, and a test fails when a hashed path is a shim.
  Rationale: the hash lists must name the code the pipeline runs.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): `modules/extraction/extraction_contract.py` was not moved to `policyextract/pipeline/`. It has been an identity shim of `policyextract.contract` since Milestone 2, so the plan's 3b line naming it is already done; the contract stays at `policyextract/contract.py`.
  Rationale: a second move would only add a second shim.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): the acceptance's local dev-server upload with Force refresh was not run, because it needs a live Gemini call, which this work may not make. In its place, `tests/library/test_pipeline_rows.py` (9900114e) runs the application's `ExtractionPipeline` on every replay case and on failure paths and compares the rows, status messages and endings with values frozen before the move, and the replay oracle pins payloads and requests. A maintainer with credentials should still run the upload check before merge.
  Rationale: no live provider calls without explicit authorization.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): after the move, `test_database_observer_records_a_finished_run_like_the_pipeline` and `..._failed_run_like_the_pipeline` in `tests/test_host_hooks.py` write both databases through `DatabaseRunObserver` (their setup sets `pipeline._observer = DatabaseRunObserver(session)`, because the pipeline no longer holds `run_service`), so they check the pipeline's delegation, not parity with the pre-3b code. No assertion changed. Parity is now carried by `tests/library/test_pipeline_rows.py`, whose frozen rows (extraction_runs with steps_json and quality_flags_json, app_events, api_usage, status messages, how each run ended) were taken at 2a20b0c3 on Python 3.12 and 3.14 and are reproduced by the moved runner; scenarios: all 35 replay cases with an actor, parse error, provider exception, cache hit, failed run start, failed step write, failed cleanup, non-extractable quote, and the soft time limit at the invocation, the cleanup, the orphaned-document event, `_retry_count`, `verification_targets` and the verification call. The same file asserts that each soft-limit scenario raises and leaves the run failed with error_class `SoftTimeLimitExceeded`, and that `run(actor_user_id=...)` stores the actor. Mutants that drop those five re-raises or the actor (they survived the suite at 2a20b0c3 too) now fail. The host hook docstring says this (dccfcde1).
  Rationale: a test that compares a class with itself is not an oracle; the frozen rows are.
  Date/Author: 2026-12-02 / Claude, from the Milestone 3b review

- Decision (Milestone 3b, deferred to Milestone 4): the library runner's default PDF reader ignores `ExtractorConfig.max_pages`, `pdf_sandbox_timeout_seconds` and `pdf_sandbox_max_memory_mb`. `ExtractionPipeline._open_pdf` builds the library `PdfProcessor`, whose `_read_document` calls `read_pdf` with the library defaults (10 pages, 60 s, 1024 MB), so with `ExtractorConfig(max_pages=20)` an 11-page PDF is refused by the sandbox before `validate_page_count(max_pages=config.max_pages)` runs (reproduced on 2026-12-02). The application is not affected: its subclass overrides `_open_pdf` with the application's reader and the application's config uses the same 10 pages. The fix is to give the library `PdfProcessor` the config (for example an optional `config` keyword whose `_read_document` passes `max_pages`, `timeout_seconds` and `max_memory_mb` to `read_pdf`) and to build it with `config=self._config` in the runner. It is deferred because `runner.py` is in `_ASSEMBLY_HASH_FILES`: the one-line runner change would rotate `CACHE_VERSION` for a reason other than a move, which the Milestone 3b rules forbid. Milestone 4, which makes the runner a public API, does it with a test that an 11-page PDF passes with `max_pages=20` and that the sandbox receives the configured timeout and memory cap, and records the new `CACHE_VERSION`.
  Rationale: no library-only caller exists before Milestone 4; the application path already honours its limits.
  Date/Author: 2026-12-02 / Claude, from the Milestone 3b review

- Decision (Milestone 3b): moved files reach other library modules by absolute `policyextract.*` imports, matching the existing library code (`hooks`, `model`, `ontology`); relative imports that were already inside a moved file stay relative. The plan's "keeping relative imports intact" holds for those (e20f78f8).
  Rationale: one import style across the library; the boundary test treats both the same.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): `tests/test_cache_version.py` gained a hash-list guard: every hashed path must exist and must not be a Milestone 9 shim, with two explicit allow-lists, `_APP_HASHED_FILES` (application files still hashed) and `_HASHED_PARTIAL_SHIMS` (marked partial shims still hashed on purpose). Each move shrank them; `_HASHED_PARTIAL_SHIMS` is empty from 2b16e545 and `_APP_HASHED_FILES` from ddc97e9a on. The variables are kept, empty, so a later milestone that must hash an application file has to name it (e20f78f8 to ddc97e9a).
  Rationale: a hashed shim would keep `CACHE_VERSION` from moving when the code the pipeline runs changes.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): shims re-export public names only, plus the private names callers still reach through them. `modules/extraction/validation/result.py` does not re-export `_REGISTERED_PRODUCT_CODES`; code that patches the registry state must patch `policyextract.validation.result`. `modules/extraction/coverage_text_candidates.py` stopped re-exporting `_money_value`, `_page_lines` and `_money_display` in 2b16e545, once no caller reached them through it; the identity test added in e20f78f8 on this branch was changed to assert that the shim no longer has them and the library module does (the only assertion change in 3b, and to a test 3b itself added). `product_profiles.py` re-exports `_PROFILES` and `COMMERCIAL_AUTO_PROFILE`; `core/extraction_canonical.py` gained an `__all__`; `modules/extraction/host_config.py` exports `SoftTimeLimitExceeded`; the adapter `modules/extraction/pipeline.py` re-exports `new_correlation_id` and `extraction_result_cache_scope` (d8250c4f identity tests).
  Rationale: a shim's private re-exports are module-state copies, which mislead patches.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): runner cut details that differ from the plan text. `_rollback_lifecycle_session` was dropped, not folded into the observer's `run_failed`: `DatabaseRunObserver` already rolls back and logs the same warnings in `run_started`, `step`, `run_finished` and `run_failed`. The runner does not wrap `observer.run_started` in a try/except; the `RunObserver` contract makes observers handle their own failures, and `DatabaseRunObserver` logs the same "Extraction run persistence unavailable" warning. `extraction_contract_fingerprint()` is also evaluated at run start to build `RunInfo` (pure; the summary's `config_fingerprint` is unchanged). The runner keeps its `extraction_run_id` guards, so a library observer whose `run_reference` returns None gets no step, finish or fail calls; Milestone 4 should revisit that. `actor_user_id` now travels as `actor_ref=str(actor_user_id)` and back through `int()` in `DatabaseRunObserver`; lossless for every current caller (int or None), but a non-int actor would lose the run row with a logged warning. The failure row records `type(exc).__name__`, which is `SoftTimeLimitExceeded` for billiard's class and for the placeholder; without Celery the placeholder's `__module__` is now `modules.extraction.host_config` (ddc97e9a, d8250c4f).
  Rationale: same rows and messages (pinned by `tests/library/test_pipeline_rows.py`) with the fewest moving parts.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): log lines from moved code now go through the stdlib `policyextract` logger and the Milestone 3a bridge. Text is unchanged (except the `gl_flat_limits` line above), but loguru shows the caller as `policyextract.*` instead of `modules.extraction.*`. The import-time "Extraction cache version: ..." INFO line is dropped when `policyextract.pipeline.cache_version` is imported before `core.logger` installs the bridge (lastResort shows WARNING and up); through `modules.extraction.pipeline` the bridge is installed first and the line still reaches loguru.
  Rationale: logger names and lines are not frozen values; recorded so nobody chases the change.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): test setup changes recorded as the rules require (no assertion changed): `tests/test_host_hooks.py` `_pipeline()` sets `pipeline._observer = DatabaseRunObserver(session)` and `_start_pipeline_run` uses `pipeline._observer.run_service`, and its unused `ExtractionRunService` import was removed (ruff F401); `tests/test_pipeline_classifier_usage.py` picks the patch module per name (the adapter `modules.extraction.pipeline` for `ExtractionCache` and `PdfProcessor`, `policyextract.pipeline.runner` for the rest). All other changes are string patch retargets made in the commit of each move. Of the three retargeted `refine_vehicle_type` monkeypatches in the assembly tests, only `test_assembly_passes_no_network_vehicle_refinement_flag` fails when the patch is aimed elsewhere; the other two pass either way because real refinement gives the asserted values (pre-existing test design).
  Rationale: the 3b rules allow setup changes only where a moved object's attributes changed, and ask for each to be recorded.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3b): known stale text left in hashed or frozen files, for the next milestone that touches them. `policyextract/pipeline/policy_types.py` still says "App-side until the pipeline moves into the library (Milestone 3b ...)"; editing it would rotate `CACHE_VERSION` for a reason other than a move. `policyextract/config.py` mentions `SoftTimeLimitExceeded` in a docstring (text only; `test_no_persistence.py` scans code, not docstrings). `git log --follow policyextract/pipeline/cache_version.py` needs `-C30%` (or `--follow -M30%`) to reach the pre-3b history, because every hashed-path line changed; the other moved files follow with the defaults.
  Rationale: docstring-only edits to hashed files belong with a change that rotates the cache version anyway (Milestone 3d or 4).
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3c): the provider's constructor as built is `GeminiProvider(api_key=None, *, usage_meter=None, request_timeout_seconds=120, max_output_tokens=32768, client=None, daily_budget_usd=None)`, not the plan's required `api_key: str` plus an optional `observer`. The defaults are the `ExtractorConfig()` values. `api_key` may be None only when `client` is injected; otherwise the constructor raises `TypeError("api_key is required when client is not injected")`. `daily_budget_usd` is used only for the amount the budget-refusal message and the `llm_budget_blocked` event report ("STOPS: API Daily Quota Exceeded ($X). ..."). With None the message has no amount. The application shim passes `DatabaseUsageMeter.daily_limit`, so its message is unchanged. `request_timeout_seconds` is validated: a value that is not finite or rounds to 0 ms raises `ValueError`, because google-genai reads a timeout of 0 as no deadline (52043cec). The application's values (1..600 from `gemini_request_timeout_seconds()`) are unchanged.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3c): there is no `observer` argument. Retry telemetry (the application's `app_events` `llm_retry` row: category "llm", status "retrying", count_value 1, metadata model/request_type/attempt/error_class) goes through `GeminiProvider._record_telemetry(event_name, **kwargs)`, which does nothing in the library. The `GeminiTransport` shim overrides it to write the row through `TelemetryService` on a fresh accounting session, best effort, as before. Reason: `RunObserver.event(run, name, ...)` needs a run handle the provider does not have, and it has no `category` or `count_value`, so routing the event through it would change the row or the protocol. The `llm_retry`, `llm_usage`, `llm_failed` and `llm_budget_blocked` log lines still go to the `policyextract` logger through `policyextract._logging.log_event`, so a library caller sees them in its logs. A library caller cannot receive the event as a structured hook without subclassing and overriding a private method. Milestone 4 (API freeze) decides whether to make this a public hook, for example an optional `observer` with an event that takes no run, before the provider becomes public API (c5ae927b).
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3c): `UsageMeter` gained a fifth method, `refused(*, model, request_type, correlation_id, message)`. The provider calls it after `reserve` returns None so the application's `DatabaseUsageMeter` can write the `budget_blocked` `api_usage` row (zero tokens, latency 0, the refusal message) that the pre-move adapter wrote. `UnlimitedUsageMeter` and `InMemoryBudgetMeter` implement it as a no-op. It is optional: the provider calls it only when the meter has it, so a host meter written to the four-method protocol of Milestones 3a and 3b still refuses with `ProviderBudgetExceeded` (`GeminiTransportError`) instead of `AttributeError`. Such a meter is not an instance of the runtime-checkable protocol (111e3b83, c5ae927b).
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3c): `last_call_retries()` is per thread (`threading.local`), not per instance: it reports the calling thread's most recent call, 0 before any call on that thread. The per-correlation totals behind `retries_for` are guarded by a `threading.Lock`. A provider-wide "most recent call" value would give the runner another thread's count when one provider is shared. The application calls and reads on one thread, so its numbers are identical (fb40e164).
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3c): one provider may be shared across threads from its first call. google-genai defers each pydantic type's schema to its first use, and two threads building the same one fail with `AttributeError` (no `__pydantic_core_schema__`). This was reproduced with eight threads on a new provider in a fresh process with `sys.setswitchinterval(1e-6)`, on pydantic 2.13.5 and google-genai 2.25.0. `GeminiProvider.__init__` therefore rebuilds every unbuilt pydantic type in `google.genai.types` once per process under a module lock, which takes about 0.2 s once. A type that fails to build is logged at debug (class names only) and left to build lazily, as before. The application was not affected, because it builds one provider per `process_pdf` call (f83057b5).
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3c): `google-genai` is the optional `gemini` extra of the library. There is no packaging configuration yet: Milestone 4 creates `packaging/policyextract/` and must declare the `gemini` extra (`google-genai`) there. Until then the import is guarded: `policyextract.providers.gemini` raises `ModuleNotFoundError` naming the 'gemini' extra when `google.genai` is missing, `policyextract.providers` never imports it, and the boundary tests check that the library and every other submodule import without google-genai and that `google.genai` is the adapter's only third-party import (e3163f3a).
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3c): rejected review item, recorded for the record. None so far; all five review items of 2026-12-02 were confirmed. The log_event parity test gained a message carrying a synthetic policy number and VIN, because no existing case exercised message redaction (46ea1b1c). The comment in both `core.telemetry.log_event` and `policyextract._logging.log_event` says the second redaction pass "masks a whole identifier-like message such as 'Policy A1234 failed'", but neither copy masks that example, which comes back unchanged. The comment was left as is because it is a verbatim copy of the application's comment. The maintainer may reword both copies together.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3c): the adapter's writes were frozen before the move in `tests/library/test_gemini_rows.py` with JSON fixtures in `tests/library/fixtures/gemini_rows/` (seven scenarios: success with and without usage, retry then success, retries exhausted, non-retryable failure, failure before the provider call, budget refusal), the plan's alternative to inline literals, matching `tests/library/fixtures/rows`. Besides the api_usage and app_events rows and log lines, it freezes the caller session's transaction state, the open accounting transactions during the call, the uploaded bytes and temp-file removal, deletes, the return value, `retries_for`/`last_call_retries` and the absence of other WARNING+ lines. The fixture calls `core.logger.install_library_log_bridge()` (idempotent) so the log lines are seen once `log_event` lives in the library. Rationale: a move-proof oracle taken on dccfcde1. Limits: the request deadline is frozen only for the default 120 s with `GEMINI_REQUEST_TIMEOUT_SECONDS` unset (`google.genai.Client` is patched on the SDK module object, not by path); the explicit-timeout path stays covered by `tests/test_gemini_transport.py`. The budget scenario skips when `EXTRACTION_DAILY_BUDGET` makes the default differ from 2.5, so the '$2.5' message stays byte for byte; CI does not set it. The recorded request config is `GenerateContentConfig.model_dump(mode='json', exclude_none=True)` from the installed google-genai (2.25.0): keep it pinned, and re-baseline after an SDK upgrade only outside a pure move commit.
  Date/Author: 2026-12-02 / Claude.

- Decision (Milestone 3c): `GeminiTransportError` now subclasses `ProviderBudgetExceeded` (so a library caller catches the refusal as the library error) and keeps its name and messages, so the recorded error class in api_usage, app_events and the tests is unchanged. The provider raises it, not a bare `ProviderBudgetExceeded`. Its docstring still says it is also raised when retries run out; that final `raise GeminiTransportError("LLM call failed")` is effectively unreachable (the last error is re-raised first) and was kept as it was. No code in web/, worker/, core/, modules/ or policyextract/ catches ExtractionError, ProviderError or ProviderBudgetExceeded, so HTTP and job mapping are unchanged. Milestone 4 may give the retries case a plain ProviderError.
  Date/Author: 2026-12-02 / Claude.

- Decision (Milestone 3c): the shim `modules/extraction/gemini_transport.py` is a partial shim. `GeminiTransport` subclasses `GeminiProvider`, builds a `DatabaseUsageMeter` from the caller's UsageService and session_factory, reads `GEMINI_REQUEST_TIMEOUT_SECONDS` (only when neither a client nor a deadline is given), `GEMINI_MAX_OUTPUT_TOKENS` and the daily budget amount, and overrides `_record_telemetry` for the app_events retry row. It keeps `__all__ = ["GeminiTransport"]` and marks the re-exports (`GeminiTransportError`, `SYSTEM_INSTRUCTION`, `new_correlation_id`) with named `# noqa: F401`, unlike the Milestone 3a shims that list re-exports in `__all__` (the existing tests assert this `__all__`; PLC0414 forbids `x as x`). `new_correlation_id` now comes from `policyextract._util.ids` (the same object as `core.telemetry`'s). The meter is built before `genai.Client`, with no observable effect. The shim carries the Milestone 9 marker sentence and is in `_MARKED_SHIMS`; it left the adapter-layer list in `tests/library/test_moved_knowledge.py`.
  Date/Author: 2026-12-02 / Claude.

- Decision (Milestone 3c): the `llm_*` log lines come from `policyextract._logging.log_event`, a copy of `core.telemetry.log_event` whose body is identical, through the stdlib bridge that `core.logger` installs at import. The JSON payload and level are identical (parametrized parity test in `tests/test_library_host_seams.py`); only the `{name}:{function}:{line}` prefix in the console and app.log changes, from `core.telemetry:log_event` to `policyextract._logging:log_event`. No sink filters by module name.
  Date/Author: 2026-12-02 / Claude.

- Decision (Milestone 3c): "the library never reads environment variables" covers policyextract's own source (gemini.py uses `os` only for `os.remove` of its temp file). The google-genai SDK may read its own environment variables when a client is built; the shim passes the API key and deadline explicitly.
  Date/Author: 2026-12-02 / Claude.

- Decision (Milestone 3c): test-setup changes, no assertion changed: `tests/test_gemini_transport.py` nine patch strings retargeted from `modules.extraction.gemini_transport.{genai.Client,time.sleep,log_event}` to `policyextract.providers.gemini.*`; `tests/test_architecture_boundaries.py` one scanned path moved to `policyextract/providers/gemini.py`; `tests/library/test_moved_knowledge.py` lost `gemini_transport.py` from the adapter-layer list and gained it in `_MARKED_SHIMS`; `tests/test_host_hooks.py` only its module docstring. Since the move, its three `..._like_the_transport` meter tests compare the meter driven by the provider with the meter driven directly, which is close to a tautology; `test_gemini_rows.py` holds the pre-move literals.
  Date/Author: 2026-12-02 / Claude.

- Decision (Milestone 3c): the old "no Gemini adapter here" guards (`tests/test_architecture_boundaries.py`, `tests/test_extraction_strategy.py`, `test_moved_knowledge.py`) match only the old module name. They were left unchanged and a new test (c82fbc47) parses runner.py, strategy.py and modules/extraction/pipeline.py and fails on any import of `policyextract.providers.gemini` or `modules.extraction.gemini_transport` and any use of `GeminiProvider` or `GeminiTransport`.
  Date/Author: 2026-12-02 / Claude.

- Decision (Milestone 3c): `policyextract/providers/gemini.py` appears in git as an added file, not a rename, because the old path stays as the shim. Its history is reachable with `git log --follow -M30% -- policyextract/providers/gemini.py` (or `-C30%`).
  Date/Author: 2026-12-02 / Claude.

- Decision (Milestone 3c): the lock is proven by a forced-interleaving test that swaps the private `_retries_by_correlation` for a dict subclass that yields inside get(); under the GIL the plain eight-thread test's per-correlation totals pass even without the lock (it fails on the old code only through its per-thread `last_call_retries` assertions). The fresh-process sharing test (f83057b5) relies on google-genai keeping `defer_build`; if a later SDK builds schemas eagerly it still passes but proves nothing. The warm-up builds every unbuilt pydantic type in `google.genai.types` (465 types, about 0.17 s once per process), not only the two config types, because a real call builds request and response types lazily too.
  Date/Author: 2026-12-02 / Claude.

- Decision (Milestone 3c), pre-existing behaviour kept on purpose: `_documents` (the upload reference map) has no lock, and `_retries_by_correlation` grows without bound on a long-lived shared provider (harmless while the app builds one provider per `process_pdf` call); the `Exception` catches in `_record_telemetry` and the retry loop also swallow Celery's SoftTimeLimitExceeded; SYSTEM_INSTRUCTION, temperature and max_output_tokens live in a file `CACHE_VERSION` does not hash. Candidates for Milestone 4 or 5b. No test pins that the budget_blocked api_usage row is written before the `llm_budget_blocked` log line; the code keeps the original order.
  Date/Author: 2026-12-02 / Claude.

- Decision (Milestone 3d Phase 2): Milestone 3d follows option C of the design note (a shared coverage catalog, a registry builder with legacy views and conflict errors, and one manifest per product package).
  Rationale: the maintainer approved option C after reading docs/execplans/extraction_product_design.md. Phase 2 prototyped it on Commercial Auto and Personal Auto and found nothing that stops it (section C).
  Date/Author: 2026-12-02 / Claude (maintainer decision 1)

- Decision (Milestone 3d Phase 2): the cache identity may change once in this milestone, with an announced CACHE_VERSION bump; fingerprint pinning is not built.
  Rationale: design note open question 5. Moving and generating files changes the hashed inputs even when outputs are identical, and one announced bump only invalidates the local result cache. Net bump on the branch: v_auto_7718afe2 (46ea1b1c) -> v_auto_fc03f59d (518fa0a9, the generated coverage views are hashed as data) -> v_auto_21cf0cdf (98f57ed3, the Personal Auto package files) -> v_auto_b0aecaf4 (05616a2e, runner.py) -> v_auto_73024668 (5e24b991, runner.py). No later commit changed a hashed file. Announce v_auto_7718afe2 -> v_auto_73024668 in the pull request.
  Date/Author: 2026-12-02 / Claude (maintainer decision 2)

- Decision (Milestone 3d Phase 2): versions are semver per product. Each product package has a VERSION file; Commercial Auto and Personal Auto start at 1.0.0, and the catalog has its own CATALOG_VERSION, 1.0.0. The legacy stubs package also carries VERSION 1.0.0.
  Rationale: design note open question 9. Semver lets a product's maintainers say whether a change is a fix or a contract change; the registry refuses a VERSION that is not semver or differs from the manifest.
  Date/Author: 2026-12-02 / Claude (maintainer decision 3)

- Decision (Milestone 3d Phase 2): no extra design resources; the design note is the input for Phase 2 (maintainer action A is closed for Milestone 3d).
  Date/Author: 2026-12-02 / Claude (maintainer decision 4)

- Decision (Milestone 3d Phase 2): Personal Auto registers as an enabled product with today's validators (design note open question 1 resolved by PR #164, which merged the validator now at policyextract/validation/personal_auto.py). No result changes.
  Rationale: the "a product without validators cannot register" rule and "zero result changes" no longer collide, because the validators already exist on main.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): design note open questions 2 (shape-variant merges), 3 (GL and cargo as separate lines), 4 (package products), 6 (canonical and DB scope), 7 (clause kinds), 8 (product order) and 10 (MED_PAY split) stay open. Phase 2 transcribes today's codes verbatim, quirks included, changes no code meaning and builds nothing for them (CoverageDefinition.concept is left empty; levels are all POLICY; no GL_MED_EXPENSE).
  Date/Author: 2026-12-02 / Claude


- Decision (Milestone 3d Phase 2): the layout follows design note section 4 instead of the ExecPlan's starting proposal: `policyextract/catalog/` (types.py, shapes.py, families/) instead of `policyextract/coverages/shared/`, `policyextract/registry/` (builder.py, legacy_views.py), and `policyextract/products/<product>/manifest.py` instead of `coverages.py`. Differences from the note itself: no EvaluationConfig/evaluation.py (per-product requirements stay global, section G); terms.py folded into catalog/types.py; families/other.py added for MI_PPI; motorist.py and medical.py each hold two family values; capabilities.py, registry/diff.py and unmapped.py are not built (Phase 3/4).
  Rationale: the task said to follow the note where it differs from the starting proposal; the rest is the minimum Phase 2 needs to prove its four properties.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): manifests are pure data. Hooks are "policyextract.module:attribute" strings (HookRef). The builder checks their syntax and that an enabled product has at least one validator; tests resolve them with importlib (test_manifest_hooks_resolve_to_callables). The library never imports a hook by computed name, so COMPUTED_IMPORT_ALLOWLIST stays empty.
  Rationale: Callables in manifests cycle through registry -> manifest -> validators -> ontology.registry; resolving strings with importlib inside the library would trip the import-boundary computed-import check.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): CoverageDefinition splits the note's aliases into prompt_aliases and normalization_aliases (the source tagging of note step 2), and text_patterns into audit_patterns and named candidate_patterns. Three legacy order indexes (registry, vocabulary, alias) carry today's order, because the alias map's order is part of the snapshot. requires_limit stays a tri-state field on the definition, not per product. LimitShape transcriptions put every term in `optional` with required=(), because validate_coverage requires no limit key today (deductible_only is carried by deductible_required).
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): the builder refuses more than the four conflicts the task lists: duplicate legacy indexes, vocabulary or alias data without a position, hook syntax, duplicate usages and products, usage levels outside the definition, product-alias collisions (within and, from b9bd67a0, across products), unknown constraint families or codes, usages that differ from the codes the legacy constraint admits, invalid vocabulary listings, non-semver product and catalog versions, and a code defined twice identically (not only differently). Each names both modules.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): AUTO_POLICY_TYPES is derived as the enabled products with an "auto" line, in manifest order; a vocabulary entry's policy_types is derived from the manifests' legacy_vocabulary_codes in manifest order. Both equal the snapshot.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): the Commercial Auto manifest is the single source of COMMERCIAL_AUTO_CONSTRAINT; legacy_views reuses that object by product id. policyextract/ontology/registry.py therefore still imports products.commercial_auto.ontology and passes reuse={"commercial_auto": ...}. This departs from note step 4 ("removes the core-to-commercial-auto import") and is left for the Phase 3 capability and "no product names in shared code" work.
  Rationale: keeps the fresh-interpreter identity pins of POLICY_TYPE_CONSTRAINTS["commercial_auto"] green in every import order.
  Date/Author: 2026-12-02 / Claude


- Decision (Milestone 3d Phase 2): a product's prompt pieces are reached through a FullPolicyPromptSpec hook on its profile, resolved from the effective prompt policy type when get_extract_all_prompt runs; Commercial Auto's build_prompt does not pass a spec explicitly. Personal Auto has no policy_scope_block hook (its scope block is a spec field); include_compliance=False is an empty compliance block and note. Commercial Auto's spec values bind the shared _DEFAULT_* constants.
  Rationale: the parity hashes and cache_version call the shared function with only a policy type, and passing CA's spec from CA.build_prompt would change output if user_policy_type ever differed from the profile's own type. Edits must go through names read at call time to be visible to the isolation tests.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): AutoProductProfile becomes an alias of PersonalAutoProductProfile and the generic fallback (an empty ValidationResult for a non-PA AutoProductProfile) is removed. Only AutoProductProfile("personal_auto") was ever constructed, so production behaviour is the same. The private helper _get_policy_scope_block("personal_auto") now returns the generic block; every real request is byte-identical (dump diff 8ddcc230 vs 98f57ed3).
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): the PA manifest's validator reference is policyextract.products.personal_auto.validators:validate_personal_auto (a re-export of the same function object in policyextract/validation/personal_auto.py).
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): cross-product imports are refused by a static AST test (tests/products/test_product_boundaries.py, reusing _dotted, _import_aliases, _package_sources and _write_package from tests/library/test_import_boundary.py, with negative probes for every spelling), not by build_registry at import time. The ExecPlan's property 3 wording ("the registry refuses to build") is met for code conflicts; import isolation is a test, as the Phase 2 step plan listed.
  Date/Author: 2026-12-02 / Claude


- Decision (Milestone 3d Phase 2): the product module identity {product, version, cache_version} is recorded as result["product_module"]; the 35 replay result hashes were refrozen once for this added key (05616a2e). Its cache_version (prefix "v_", not "v_auto_") is volatile in the replays; product and version are hashed.
  Rationale: the ExecPlan's "every result records the product module's VERSION"; an allowed added field under the promotion criteria. Verified at final verification: dumps differ only by this block.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): the cache key does not include the product and version, contrary to the ExecPlan text. Validity is checked on the entry: on a read, the product the hit path resolves (_profile_for_result) must find its current identity in the entry, or it is a miss. The write side records the identity of that same resolution (5e24b991), so an unscoped run whose classification names a registered product is still served again. An entry no product module reads needs no block. Key format, scopes and pinned key tests are unchanged.
  Rationale: the runner reads the cache before routing, so for the auto scope the product is unknown when the key is built; a key-based design would need a classifier call on every hit or a key change pinned by several tests. 05616a2e first recorded the routing profile, which made low-confidence classified documents re-extract on every upload (verifier, blocking); 5e24b991 fixed it with a regression test.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): in Phase 2, per-product cache invalidation is partial. A product's VERSION bump or a manifest change outside the generated coverage views invalidates only that product's entries; an edit to a product's prompt, schema, package files, validators or views still rotates the shared CACHE_VERSION for every product, because tests/test_cache_version.py pins the shared file lists and no decision to replace those assertions was given. See H (first entry) and G.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): the generated coverage views are hashed into CACHE_VERSION as data (_coverage_views_json), because the catalog and manifests are not in the hashed file lists; 8ddcc230 adds three tests that fail if that term is dropped.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): extraction_contract_fingerprint() does not yet include CATALOG_VERSION or the product versions (design note 4.6). Deferred, because it would change 75db43f33b818935.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): core/application/extraction_review.py lists product_module in _KNOWN_TOP_LEVEL_KEYS so the review page does not show it as an unknown field.
  Date/Author: 2026-12-02 / Claude


- Decision (Milestone 3d Phase 2): `--product <name>` filters the sanitized manifest by row policy_type and the private holdout by the golden's _meta.policy_type; the report's cohort block carries product, product_version and catalog_version (added to _TRACKED_COHORT_KEYS), and a top-level baseline_status ("compared" or "baseline_unavailable") appears on product runs only. _find_baseline refuses a candidate whose cohort records another product. Runs without --product make exactly the same calls as before. The script now parses arguments with argparse, so an unknown argument exits 2 (before, every argument was ignored).
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): tests/accuracy_baselines/commercial_auto.json is a byte copy of tests/accuracy_baseline.json, which stays as the default baseline of runs without --product; test_commercial_auto_baseline_is_the_split_milestone_1_baseline pins them equal, so a Commercial Auto refresh must update both or retire the shared file deliberately. The copy records no cohort.product; its first refresh must write it. There is no personal_auto.json: a readiness-only file would fail the schema 4 and privacy check and _find_baseline would refuse it, so a Personal Auto run reports baseline_unavailable and the M07 gate blocks with the existing reason.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): required counts (40 sanitized, 25 private) are the manifest's global numbers applied per product, and cohort.manifest_fingerprint stays the whole-manifest fingerprint. PASS precision and review rate are not reported (they come with Milestone 5).
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): ruff fixes in touched evaluation files (import order, datetime.UTC, an unused import, reformatting cli.py, contract.py, live_runner.py, report.py, accuracy_harness.py); privacy.py and evaluation/__init__.py were not touched and keep their findings. The doc lines for --product are a separate commit, e7b75910, so the maintainer can drop them.
  Date/Author: 2026-12-02 / Claude


- Decision (Milestone 3d Phase 2): the oracle command for Milestone 3d onward adds tests/catalog (and the steps also ran tests/products): `<python> -m pytest tests/library tests/catalog tests/products tests/test_product_profiles.py tests/test_cache_version.py -q -p no:cacheprovider`. docs/DEVELOPMENT.md records tests/catalog (e0754817).
  Rationale: without it the frozen legacy-view parity suite does not run in a step that runs only the oracles (verifier finding, step 1).
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): replay cases stay in tests/library/test_pipeline_replay.py, grouped by product in CASES_BY_PRODUCT (CA 33, PA 2), and the parity hashes stay in tests/test_product_profiles.py grouped by product, instead of the note's tests/products/<p>/replay/, because test_pipeline_rows imports CASES and the shared constants. The snapshot adds a ninth probe policy type, unlisted_policy_type_probe, and an unknown-code probe column to freeze the default-allow path; global structures are pretty typed JSON, per-policy-type JSON minified strings.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): test-setup changes, no assertion weakened: tests/catalog/test_registry_parity.py `_live_alias_map` reads normalization.COVERAGE_ALIAS_MAP after an AST check (the local literal is gone); tests/library/test_moved_knowledge.py lists the new manifests, package inits and PA modules in _MILESTONE_3B_MODULES_WITHOUT_A_PAIR, and its lazy-import expectation for the moved PA code moved from product_profiles to the PA profile module, dropping "policyextract.validation" with the removed fallback branch (maintainer to confirm this counts as a retarget, section G); app shims re-export the new public names (core/coverage_normalization.py COVERAGE_ALIAS_MAP, modules/extraction/prompts.py, modules/extraction/products/commercial_auto/prompts.py, modules/extraction/cache_version.py); tests/products/conftest.py re-exports replay_env with a named noqa F401; three hand-made cached payloads that expect a hit carry the Commercial Auto identity (two in tests/test_extraction_validation_pipeline.py, one in tests/test_targeted_verification.py); tests/test_cache_version.py monkeypatches module views on copies; tests/products/test_product_cache.py imports _edit_manifest and _forbid_code from test_isolation.py and its helpers accept a ReplayCase.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): isolation tests replay the other product's cases once per direction with every edit applied together, and check each edit on its own through the parity hashes with an exact set of moved keys as positive control (about 15 s). Manifest edits rebuild the registry and write the regenerated views into the live dicts in place, keeping the identity pins. Commercial Auto edits are not checked against the legacy stubs, because stubs use the CA schema today (section C).
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2): during the steps the non-e2e closure ran split into two invocations to fit the 10-minute tool limit (same coverage); the final verification ran it as one call per interpreter.
  Date/Author: 2026-12-02 / Claude

- Decision (Milestone 3d Phase 2, review follow-up): In Phase 2, per-product cache invalidation covers a product's VERSION bump and manifest changes outside the generated coverage views only. An edit to a product's prompt, schema, package files, validators or coverage views still rotates the shared CACHE_VERSION and so invalidates every product's cached results.
  Rationale: the shared identity hashes the product files (_ASSEMBLY_HASH_FILES, _VERIFICATION_HASH_FILES), every policy type's full prompt, the product schemas and the coverage views, and tests/test_cache_version.py pins those file lists (the exact Commercial Auto file set, personal_auto.py, product_profiles.py). Moving the product inputs into _product_cache_digest only would replace those assertions, which needs a maintainer decision, and would rotate CACHE_VERSION again. The per-product digest (product_module.cache_version) already covers each product's own inputs, so the move is a removal from the shared lists plus the test change. test_a_product_prompt_edit_still_rotates_the_shared_cache_version pins the current scope. Open for the maintainer: approve the move in Phase 3 (with a recorded CACHE_VERSION rotation), or keep this scope.
  Date/Author: 2026-12-02 / implementer (review follow-up, commit a3b7e5ca).

- Decision (Milestone 3d Phase 2, review follow-up): A product's cache digest hashes a product-neutral projection of its vocabulary slice: each entry without policy_types, plus a boolean "listed" (whether this product lists the code).
  Rationale: policy_types names every product listing a shared code, so a manifest edit in one product on a shared code (MI_PPI) moved the other product's digest and turned its cached results into misses. The vocabulary filter reads nothing of policy_types for a product beyond its own membership. Product digests change value once (unpinned, volatile in the replays): commercial_auto v_d8b45aed -> v_311d4171, personal_auto v_969cb33f -> v_c419728d. CACHE_VERSION unchanged (v_auto_73024668).
  Date/Author: 2026-12-02 / implementer (commit 3bec925f).

- Decision (Milestone 3d Phase 2, review follow-up): Rule 7 of design note 4.2 (two products' product_aliases colliding on different targets) is enforced across products: build_registry keeps the catalog alias targets plus every earlier manifest's product aliases, and refuses a later manifest that sends one to another code, naming both manifest modules. The same alias to the same code in two products stays allowed. Latent today (no usage sets product_aliases); no view or frozen value changes.
  Date/Author: 2026-12-02 / implementer (commit b9bd67a0).

- Decision (Milestone 3d Phase 2, review follow-up): The default-allow rule of _allowed_for_policy_type stays verbatim and is recorded as known cross-product coupling for Phase 3: listing a vocabulary code no product listed before, in either product's manifest, drops its aliases from the prompt registry of every policy type without a constraint (bop, commercial_package, motor_truck_cargo, umbrella and the unscoped "unknown" registry used by auto-scope extractions). The registered products' request contracts are unaffected. test_listing_an_unlisted_code_reaches_the_policy_types_without_a_constraint pins it so a change is visible. Phase 3 should decide whether the unconstrained types get an explicit vocabulary rule (for example a stub manifest listing) instead of "allowed while nobody lists it".
  Date/Author: 2026-12-02 / implementer (commit de7009d5).

- Decision (Milestone 3d, maintainer answer to open question 1, 2026-12-02): per-product cache invalidation is completed in Phase 3. Each product's inputs (package files, product-scoped prompt variants, schema, coverage views) move out of the shared CACHE_VERSION file lists into the product digest (`product_module.cache_version`), so editing one product invalidates only that product's cache entries. The pinned file lists in tests/test_cache_version.py change for this, and `test_a_product_prompt_edit_still_rotates_the_shared_cache_version` (a3b7e5ca) is replaced by its opposite. CACHE_VERSION rotates once more; because Milestone 3d ships as one change, production sees a single announced bump.
  Date/Author: 2026-12-02 / Claude (maintainer decision)

- Decision (Milestone 3d, maintainer answer to open question 2, 2026-12-02): the policy types without a constraint (bop, commercial_package, motor_truck_cargo, umbrella, unknown) get an explicit code listing in the legacy_stubs manifest in Phase 3, frozen to today's output byte for byte, replacing the 'allowed while no product lists it' rule. Listing a code in Commercial Auto or Personal Auto then no longer changes those types; adding a code to them is a deliberate stub manifest edit. `test_listing_an_unlisted_code_reaches_the_policy_types_without_a_constraint` (de7009d5) is replaced by its opposite.
  Date/Author: 2026-12-02 / Claude (maintainer decision)

- Decision (Milestone 3d, maintainer answer to open question 5): Phase 3 makes the cohort fingerprint per product (the product's subset of the manifest), so one product's new fixture does not trip another product's M07 gate. Per-product required counts, critical fields and fixture tiers (the note's evaluation.py) come with the Milestone 5 per-product metrics.
  Date/Author: 2026-12-02 / Claude (maintainer decision)

- Decision (Milestone 3d, maintainer answer to open question 6): the `--product` doc lines of e7b75910 (AGENTS.md, docs/EXTRACTION.md) stay. tests/accuracy_baseline.json stays the default baseline of runs without --product and is retired at the first Commercial Auto baseline refresh, which writes cohort.product into tests/accuracy_baselines/commercial_auto.json.
  Date/Author: 2026-12-02 / Claude (maintainer decision)

- Decision (Milestone 3d, maintainer answer to open question 8): extraction_contract_fingerprint() gains CATALOG_VERSION and the product versions in Milestone 4, with the public API freeze, not in Milestone 3d, so 75db43f33b818935 stays a parity oracle through the Phase 3 migration.
  Date/Author: 2026-12-02 / Claude (maintainer decision)

- Decision (Milestone 3d, open questions 3, 4 and 7, decided without the maintainer as implementation details): (3) the test_moved_knowledge lazy-import expectation moving to the Personal Auto profile module is a retarget for moved code; Phase 3 also adds the two new lazy imports of schemas.py to the expected set. (4) Phase 3 makes the cache read side's policy-type fallback explicit and tests that write and read resolve the same product. (7) cross-product imports stay refused by the static AST test; the registry stays data-only, and the Phase 4 scaffold generates packages that pass that test.
  Date/Author: 2026-12-02 / Claude (implementation detail)

- Decision (Milestone 3d, open question 9): the design note's questions 2, 3, 4, 6, 7, 8 and 10 stay open. Phase 3 transcribes today's codes verbatim and does not need them; they must be answered before Milestone 7 adds products.
  Date/Author: 2026-12-02 / Claude (status)

- Decision (Milestone 3d Phase 3, G1): each product package's files (every non-hidden, non-bytecode file under products/<id>/, subpackages included, plus a product's external_hash_files) and its product-scoped prompt variants, schema and coverage views leave the shared CACHE_VERSION and are hashed only in product_module.cache_version. The shared identity hashes the rendered outputs of the non-product policy types (stub prompts, schemas, registry JSON, constraints, vocabulary projection) rather than product data. test_a_product_prompt_edit_still_rotates_the_shared_cache_version is replaced by test_a_product_prompt_edit_leaves_the_shared_cache_version; tests/test_cache_version.py's two pinned-list tests became test_commercial_auto_module_inputs_are_in_its_product_digest and test_personal_auto_validation_is_in_its_product_digest_and_profiles_stay_shared (plus test_no_product_module_file_is_in_the_shared_file_lists).
  Rationale: maintainer decision G1 (2026-12-02). Three couplings stay deliberately shared and are named in the cache_version docstring: (1) the Commercial Auto full-policy schema and output contract (schema_family; every stub and unscoped run is sent them), pinned by _EDITS_THE_SHARED_REQUESTS_SEE / test_a_product_edit_rotates_the_shared_version_only_with_the_shared_requests; (2) routing inputs (CA routing.py, the profile routing hook sources, supported_document_types), pinned by test_routing_inputs_of_every_product_stay_in_the_shared_identity and test_a_routing_hook_edit_rotates_the_shared_cache_version; (3) shared normalization's candidate_patterns_for_code("RENTAL", "commercial_auto") (_SHARED_CROSS_PRODUCT_LOOKUPS, 635a5d07), pinned by test_a_product_edit_that_drops_a_code_shared_normalization_reads_rotates_the_shared_version and the AST test test_every_cross_product_lookup_in_shared_code_is_in_the_shared_identity. _routing_inputs_json uses inspect.getsource, so the Milestone 4 wheel must ship sources. CACHE_VERSION v_auto_73024668 -> v_auto_24a92d0f (986b77f8) -> v_auto_d3174240 (6f040e32, runner.py hashed) -> v_auto_8be1d1eb (635a5d07).
  Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 3, Q4): the cache read side resolves the policy type explicitly (_cached_result_policy_type: the user selection, then result.classification.policy_type, then "unknown"; never the run's routing classification, which the write side used to fall back to and a later read does not have) and test_write_and_read_resolve_the_same_product and test_a_result_without_a_classified_policy_type_records_what_a_read_checks pin it.
  Rationale: maintainer decision Q4. No reachable payload change: every assembled result carries classification.policy_type today. Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 3, G2): the policy types without a constraint get a new manifest field, unconstrained_vocabulary_codes, in the legacy_stubs manifest (not more legacy_vocabulary_codes, which generates the policy_types key of COVERAGE_EXTRACTION_VOCABULARY and would change the snapshot). A policy type no manifest names (e.g. the parity probe unlisted_policy_type_probe) carries the 'unknown' listing, equal to today's output. Every manifest without a constraint must have a listing; this is enforced in build_unconstrained_vocabulary_codes (legacy view builder, run at import), not in build_registry. The view is private (_UNCONSTRAINED_VOCABULARY_CODES) so the app shim gains no name. test_listing_an_unlisted_code_reaches_the_policy_types_without_a_constraint (de7009d5) is replaced by test_listing_a_new_code_in_a_product_leaves_the_policy_types_without_a_constraint_unchanged, with test_the_policy_types_without_a_constraint_are_the_stub_listings, test_the_stub_listing_decides_the_vocabulary_of_a_policy_type_without_a_constraint and test_a_stub_listing_edit_rotates_the_shared_cache_version (afeaeeb5).
  Rationale: maintainer decision G2; enforcing in build_registry would have needed a test-setup change to the shared _manifest helper. Test-setup change: tests/products/test_isolation.py::_edit_manifest also writes the regenerated listing view into the live view (not into the returned 'changed' dict). CACHE_VERSION v_auto_8be1d1eb -> v_auto_c431a400 (fd21d3d1, vocabulary.py hashed).
  Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 3, Q5): `--product` runs fingerprint the product's own subset of accuracy_harness.load_accuracy_manifest() plus the product name and the manifest's non-fixture settings (schema_version, required counts); runs without --product keep the whole-file fingerprint (de1c4be67588c64a). Unreadable or unparsable manifest falls back to the whole-file fingerprint. Today: commercial_auto b92c505194b64898, personal_auto 9cab6acbf771eb12. Tests: test_a_personal_auto_fixture_does_not_change_the_commercial_auto_cohort_fingerprint, test_a_personal_auto_fixture_does_not_trip_the_commercial_auto_cohort_check, test_a_run_without_product_fingerprints_the_whole_manifest_file.
  Rationale: maintainer decision Q5; per-product required counts and critical fields wait for Milestone 5. Test-setup change: tests/test_extraction_evaluation_script.py::_configure_authorized_m07_main also stubs _product_manifest_fingerprint (as it already stubbed _manifest_fingerprint); the file imports hashlib. Known consequence: the tracked baselines record manifest_fingerprint 67178f5926b73a80 (already different from the whole-file value before this change), so a CA --product M07 gate reports cohort_fingerprint_mismatch until an authorized live re-measure.
  Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 3, Q3): test_moved_knowledge's schemas.py expected lazy imports add policyextract.products.product_profiles and policyextract.products.personal_auto (0de92f46). _MILESTONE_3B_MODULES_WITHOUT_A_PAIR gains personal_auto.routing_hints, legacy_stubs.routing, legacy_stubs.prompts and validation.rules, and personal_auto.validators' reason becomes "moved out of validation".
  Rationale: maintainer decision Q3; retargets for moved or new code. Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 3, design note step 5): shared code asks capability flags (policyextract/registry/capabilities.py: has_capability, schema_family, lines_kinds) declared in the manifests instead of product names. Flags beyond the note's list were needed by the inventory: coi_auto_line, coi_general_liability_line, covered_auto_symbols, gl_backfill_from_flat_limits, premium_fleet_audit; 'vehicle_schedule' gates the local-text coverage candidates. schema_family covers the full-policy schema and the prompt output contract (the _DEFAULT_* literals moved byte-identical into products/commercial_auto/prompts.py as COMMERCIAL_AUTO_*). A consequence: a CA output-contract edit now rotates the shared CACHE_VERSION through the stubs (the same coupling the CA schema had). ontology/registry.py no longer imports Commercial Auto; legacy_views.build_policy_type_constraints keeps its reuse= parameter because test_commercial_auto_constraint_reuse_must_equal_the_manifest pins its errors. core/coverage_ontology.py drops COMMERCIAL_AUTO_CONSTRAINT from __all__ (attribute access unchanged; only star-imports lose it). require_schema_families() runs in default_registry(), not build_registry. has_capability returns False for non-strings (an unhashable policy type used to raise TypeError at the set-literal sites; unreachable). Tests: tests/products/test_capabilities.py, four builder tests, test_cache_identity_includes_capability_lookup (1f5dc115).
  Rationale: design note section 5 step 5; one commit so one rotation. CACHE_VERSION v_auto_c431a400 -> v_auto_f203a20b (04083a57). Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 3, "no product names in shared code"): built in Phase 3 rather than Phase 4: tests/products/test_shared_code_names.py reads string literals and product-package imports (absolute and relative) in shared library code, against an allowlist keyed by (file, owner) with pinned counts (no unlimited entries). Allowlisted: the RENTAL lookup and _SHARED_CROSS_PRODUCT_LOOKUPS, the schemas.__getattr__ compatibility names, policyextract/validation/personal_auto.py, registry manifest discovery, a model/_support.py error-message example, and the classifier prose in CLASSIFY_POLICY_PROMPT and get_extract_all_prompt (counts pinned). Identifiers, docstrings and comments are not read, so public names such as apply_commercial_auto_audits keep their names. Policy text hints moved to products as declarative PolicyTextHint data (PA in personal_auto/routing_hints.py, not routing.py, because tests pin PA's routing_module None; stubs in legacy_stubs/routing.py); the ordered chain lives in products/product_profiles.py; registry/text_hints.py is the matcher. The stubs' scope blocks moved to legacy_stubs/prompts.SCOPE_BLOCKS (shared prompts.py imports it lazily and directly). Family values (general_liability) are exempt because the check reads only product ids in literals and imports, with allowlisted owners.
  Rationale: design note step 5/6; the Phase 2 correction that family values must be exempt. Test-setup change: the modules/extraction/product_profiles.py shim re-exports POLICY_LINE_HINTS, match_policy_text_hint, policy_text_hints_json. CACHE_VERSION v_auto_f203a20b -> v_auto_094f2b2f (1b767788 only). Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 3, design note step 6): both auto validators compose policyextract/validation/rules.py through private ProductRules objects (9 parameters plus policy_type; coverage_shape_checks_when_present covers two #164 differences). validate_coverage returns CoverageCheck, a tuple subclass with .reason_code, so (is_valid, message) callers see no change; seven COVERAGE_REASON_* codes. Because rejected rows keep only message text in extraction_audit.rejected_coverages (adding a code would change replay hashes), the ontology reads codes back from stored text (coverage_rejection_reason_code with COVERAGE_REJECTION_REASON_MARKERS, legacy first-match order); a round-trip test proves each message reads back as its code. Findings are frozen by a 19,428-case matrix (tests/products/test_validation_rules.py, digests frozen on 0e296716 on 3.12 and 3.14, CA bbc2460a..., PA 6bfe99f1...). policyextract/validation/personal_auto.py is a 3-line re-export without the Milestone 9 marker and not in the shim list (the PA profile lazily imports it, PA's external_hash_files hashes it, and hashed files may not carry the marker). rules.py joins the shared _VERIFICATION_HASH_FILES (so a rules edit rotates CACHE_VERSION for every type). products/commercial_auto/verification.py keeps its own '"forbidden limit keys" in reason' check (switching would change results). Test-setup changes: test_shared_code_names re-keys the PA validator allowlist entry to '<module>'; core/coverage_ontology.py re-exports the new public ontology names.
  Rationale: PA findings must stay identical (PR #164); storing reason codes in the payload is design note step 7. CACHE_VERSION v_auto_094f2b2f -> v_auto_1af9c5a7 (69b90b15; cause ontology/registry.py and validation/rules.py). Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 3, step granularity): the phase landed as 19 commits rather than one per note step, so each CACHE_VERSION rotation has one recorded cause; during the steps only oracles, focused suites, boundary and ruff ran; the final verification ran the full closure once per interpreter and the browser suite.
  Date/Author: 2026-12-03 / Claude.

- CACHE_VERSION rotation record for Phase 3 (identical on 3.12 and 3.14): a3b7e5ca v_auto_73024668; 986b77f8 v_auto_24a92d0f; 6f040e32 v_auto_d3174240; 635a5d07 v_auto_8be1d1eb; fd21d3d1 v_auto_c431a400; 04083a57 v_auto_f203a20b; 1b767788 v_auto_094f2b2f; 69b90b15 v_auto_1af9c5a7; fa0276c6 v_auto_fee159f3 (HEAD). Net Milestone 3d production bump: v_auto_7718afe2 -> v_auto_fee159f3.

- Decision (2026-12-03, Milestone 3d Phase 3 review): a result produced under one
  product module's scope and read as another policy type records the producer too.
  Without a user selection, routing can scope a run to product A (A's prompt, schema
  extras and validators) while postprocess adopts the model's policy type B (another
  product or a legacy stub). After G1 the shared CACHE_VERSION no longer hashes A's
  inputs and the result recorded only B's identity (or none for a stub), so an edit to
  A served the stale result. The runner now records A's identity under
  product_module.produced_by when A is a product module other than the reader, and a
  cache hit requires it to be current. Nothing extra is recorded when A equals the
  reader or routing left the run unscoped, so no current replay payload changes and
  current entries are still served. A product_module block holding only produced_by
  stands for a result no product module reads. The alternative (record an identity that
  always misses) was rejected because it would turn today's cache hits for these runs
  into provider calls. Deviation: a new nested payload key, product_module.produced_by,
  appears only on such runs; the review page already treats product_module as
  metadata. CACHE_VERSION v_auto_1af9c5a7 -> v_auto_fee159f3 (runner.py is hashed).
  Commit fa0276c6.

- Decision (2026-12-03, Milestone 3d Phase 3 review): the stubs' vocabulary listings
  stay hashed through both terms of _coverage_views_json (each shared policy type's
  prompt registry JSON and its vocabulary projection); they are redundant for the
  listings, and a new test (tests/products/test_isolation.py::
  test_a_stub_listing_edit_rotates_the_shared_cache_version) pins that a listing edit
  rotates CACHE_VERSION. Neither term was dropped, so CACHE_VERSION did not move.
  Commit afeaeeb5.

- Decision (2026-12-03, Milestone 3d Phase 3 review): registry/text_hints.py (the
  policy-text matcher) is pinned in the shared file list by
  tests/test_cache_version.py::test_cache_identity_includes_the_policy_text_hint_matcher,
  together with every policyextract.registry module products/product_profiles.py
  imports on the hint path. A full import-closure check of policyextract.routing was not
  added: its closure includes modules that are hashed as data or never were (for
  example pdf/ops.py, _logging.py), which would need decisions outside Phase 3.
  Commit 4d515067.

- CACHE_VERSION rotations in this follow-up: v_auto_1af9c5a7 (8cb5e706) ->
  v_auto_fee159f3 (fa0276c6, runner.py). The net announced bump for Milestone 3d stays
  one bump from v_auto_7718afe2, now to v_auto_fee159f3.

- Decision (Milestone 3d Phase 4, review fix, scaffold shared-name check): scripts/new_product.py checks shared string literals for the id before it writes anything, so --dry-run shows the Note too. An id whose only hits are the catalog's own value definitions (CATALOG_VALUE_OWNERS: ("catalog/types.py", "LineOfBusiness"); today that is only workers_comp, since general_liability and other are refused for other reasons and property/auto have prose hits) is told which ALLOWED entry tests/products/test_shared_code_names.py needs, with a reason like _FAMILY's; any other hit still says "choose another id". The script does not refuse such ids, as before. Reason: workers_comp is a likely Milestone 7 product and the old Note told the developer to drop it. Tests: test_a_dry_run_notes_an_id_shared_code_already_uses, test_a_line_of_business_id_is_noted_with_the_allowlist_entry_it_needs (fail on the old script).

- Decision (Milestone 3d Phase 4, review fix, docs): the recipe now says enabling a product outside the classifier policy_type enum is blocked until the maintainer adds it to the enum (runner.py refuses a user policy type outside POLICY_TYPE_ENUM; the app's SUPPORTED_POLICY_TYPE_OVERRIDES is the enum; the provider's classification cannot name the product and replaces a hinted type unless it answers unknown or nothing; tests/catalog/test_registry_builder.py and tests/products/test_shared_code_names.py pin manifests == enum). The scaffold's next steps put this first. Nothing was decided: the enum is unchanged.

- Decision (Milestone 3d Phase 4, review fix, docs): step 4 says only the shared top-level result sections (policy, compliance, coverages, vehicles, drivers, coi_summary) reach the stored result; apply_parsed_extraction and assemble_extraction_result drop any other section, and no profile hook can keep it (validate_and_enrich is defined on the profiles but the pipeline never calls it). The scaffolded schema.py docstring says the same. Nothing was changed in the pipeline.

- Decision (Milestone 3d Phase 4, review fix, docs): step 7.4 lists every pin that enabling a product fails (measured in a scratch copy with a scaffolded product enabled: 28 oracle failures before any other recipe step, all now named in the docs or in step 1), and step 8 adds the rows-oracle fixture and the per-product case count in test_cases_by_product_partition_the_cases_exactly. The pinned tuples were NOT derived from the registry, as one reviewer suggested: that would loosen existing assertions (repository rule: never weaken an existing test). Step 2 names the pins a new code in an existing family fails (measured with a synthetic cargo code: 29 failures; CA digest moved, PA digest, replay hashes and parity hashes did not).

- Decision (Milestone 3d Phase 4, review fix, docs): OTHER_PRODUCT in tests/products/test_isolation.py and tests/products/test_product_cache.py stays one-to-one for the two products. The docs now say so and that the change adding a third product (Milestone 7) turns these into every-pair checks; the isolation test is not restructured now, because that changes existing assertions (set(OTHER_PRODUCT) == registered) for no gain with two products. The docs also require at least three EDITS per product.

- Decision (Milestone 3d Phase 4, disabled registration): a scaffolded product is disabled by not being listed: it is enabled only when its manifest module is in default_manifest_sources() (policyextract/registry/__init__.py) and its <PRODUCT>_PROFILE in policyextract/products/product_profiles.py. The scaffold edits neither and no library code discovers packages, so no 'disabled' ProductManifest status was added (option (a), not option (b)). The generated manifest carries status="enabled", the value it has once listed; its docstring says listing is what enables it.
  Rationale: smallest design; no library file changes, so CACHE_VERSION and the product digests cannot move; the scaffold only creates files ("refuse to overwrite anything"); option (b) would touch builder/types and every consumer of registry.manifests. Consequence recorded: a future mechanism that discovered packages and filtered by status would treat a scaffolded package as enabled; the package contract's 'disabled' state proves the package is unlisted, unimported and unreferenced instead. Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 4, scaffold contents): scripts/new_product.py <product_id> [--dry-run] [--root PATH] [--replace-legacy-stub] writes 11 files (8 in the package: __init__.py (docstring only), VERSION 0.1.0, manifest.py, schema.py, prompts.py, routing.py, profile.py, validators.py; no verification.py; 3 under tests/products/<id>/: __init__.py, test_validators.py, replay_cases.py with REPLAY_CASE_IDS = ()). Manifest: no lines and LegacyConstraint(allowed_families=()) (admits no coverage, rather than the default-allow / unknown-listing fallback). Skeleton validator: one WARNING finding VALIDATORS_NOT_WRITTEN (registered with register_validation_code), so the disposition is REVIEW, never PASS. Placeholder test: fails while that finding is emitted, with a message telling the author to replace it. Templates live in the script in our own words (no ACORD/ISO text). Writes with exclusive create and rolls back a partial scaffold; UTF-8, LF; stdlib + policyextract only.
  Rationale: ExecPlan Phase 4 scaffold bullet; fail-closed defaults until the author fills the package in. Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 4, product id rules): lowercase snake_case, ASCII, identifier, not a keyword or soft keyword, at most 40 characters; refuses the unscoped policy type, enabled products, catalog family values, classifier policy types and legacy stub ids (the latter only allowed with --replace-legacy-stub), and any existing package, module, test directory or planned file. Ids that shared string literals already use are noted, not refused (since 7880255d the check runs before anything is written, dry run included, and an id whose only hits are catalog LineOfBusiness values is told which ALLOWED entry it needs).
  Rationale: refusing could block a legitimate id that classifier prose mentions; the shared-code-name test fails at once in that case, so it is not silent. Known gaps (not fixed): Windows device names (con, aux, prn, com1-9, lpt1-9) and the id 'products' pass; very long ids produce lines ruff reformats. Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 4, pinned tests left failing on a new package): the three tests that pin the package set or module inventory (test_product_boundaries::test_the_product_packages_are_the_registered_products_and_the_legacy_stubs, test_registry_builder::test_manifests_import_only_the_catalog_types, test_moved_knowledge::test_every_moved_library_module_has_an_identity_test) keep failing as soon as a package is scaffolded; they are not taught to tolerate a disabled package. The script lists them (PINNED_TESTS) before the numbered next steps, the docs list them in step 1, and a test checks the named tests exist.
  Rationale: never weaken an existing test; a tripwire on a new package is wanted. Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 4, product contract over every package): tests/products/package_contract.py (stdlib-only imports at top, also runnable as `python -P tests/products/package_contract.py <root> <packages...>`, printing JSON) discovers every directory under policyextract/products/ holding a non-__pycache__ file (namespace packages included, and refused) and assigns exactly one state: enabled (manifest module listed once, all manifests enabled, <PRODUCT_ID>_PROFILE is the listed profile), legacy_stubs (listed once, all stubs, no profile), disabled (unlisted; manifest status 'enabled'; id not an enabled product or 'unknown'; no listed profile; no hint in POLICY_LINE_HINTS; not imported by the library after loading the registry and profiles; no static reference from library code outside the package). No hand-kept list of known disabled packages. Every package: docstring-only __init__.py, semver VERSION equal to every manifest's version, manifest imports only __future__ and policyextract.catalog.types, non-empty MANIFESTS with no duplicate product, every code in the catalog, hook references resolve, routing modules declarative (module level only imports, assignments and function definitions; every PolicyTextHint in a routing module, routing to a declared product, non-empty lowercase phrase groups). Products additionally: one manifest named after the directory, the four product files plus a routing module, at least one validator, a profile passing the hook, schema (OBJECT at top, schema_problems, JSON-serializable) and validator checks; enabled products run the full contract_problems; disabled ones must build into a valid would-be registry. contract_problems and helpers moved there with identical messages; test_registry_contract re-imports them under the old names. Unlisted packages are checked in a subprocess so their validation codes never register in the test session.
  Rationale: Phase 4 "product contract test that covers every product package"; the subprocess keeps disabled packages out of the session; the three-state rule lets a fresh scaffold pass in its disabled state. Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 4, generalised discoveries): test_product_boundaries.product_packages, test_shared_code_names.unexpected_names (adds disabled_package_ids by default; product_ids() unchanged because it is compared to the classifier enum) and test_validation_rules (reason_text_readers over every package's validators.py, old three still required) derive packages from the directory. tests/catalog was not edited; its two hard-coded package tests are covered by the package contract.
  Rationale: a new package (or one without __init__.py) must not escape the cross-product, shared-name and reason-text checks. Test-setup changes recorded; no assertion changed. Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 4, test-setup changes, none weakening an assertion): test_isolation gains autouse fixture forget_product_digests (clears cache_version._product_cache_digest after each test; fixes a pre-existing order dependency where tests/products alone failed test_new_product_scaffold::test_the_copy_matches_this_checkout, also at ec58833a); test_registry_contract writes an in-process probe package from the scaffold templates into tmp_path and extends policyextract.products.__path__ via monkeypatch (cleaned up after each test; the probe's validator uses a literal code); scripts/new_product.py is loaded as module 'new_product_script' by importlib in two test modules; the scaffold test imports private helpers from six existing test modules (_environment_reads included) and probes a copied library in `python -P` subprocesses; new module constant _SCHEMA_CONSTANT in test_registry_contract. Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 4, docs deviations): "adding coverages (shared or product-owned)": the registry reads definitions only from catalog family modules, so product-owned definitions (design note option C 4.1) do not exist; the docs say a new code goes into a family module as a deliberate shared change (rotates CACHE_VERSION, changes the snapshot, forces other products allowing that family to use or forbid it; measured in a scratch copy: CA digest moved, PA, replay and parity hashes did not). No snapshot regeneration command is documented, because none exists. The classifier enum step is presented as the maintainer's decision. The usages-equal-admitted check runs only when a manifest declares lines (builder.py `if manifest.lines:`), documented rather than changed.
  Rationale: document what exists; behaviour changes wait for the maintainer. Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d Phase 4, Phase 3 leftovers): fixed the stale comment in tests/catalog/test_registry_parity.py, the build_unconstrained_vocabulary_codes docstring in policyextract/registry/legacy_views.py (not a hashed file: CACHE_VERSION unchanged, measured), and pinned the __pycache__ exclusion with test_no_file_under_a_bytecode_cache_directory_is_hashed (kills mutant M3). The legacy_stubs manifest comment (product file, volatile digest) was left alone so no product digest moves.
  Rationale: comment/test-only; avoids touching any hashed file. Date/Author: 2026-12-03 / Claude.

- Decision (Milestone 3d, maintainer answers to open questions 1-16, 2026-12-03): the maintainer accepted every recommendation:
  1. produced_by is accepted as built (fa0276c6).
  2. The Personal Auto validation re-export becomes a removable shim (profile imports .validators, external_hash_files dropped, test_moved_knowledge and the name allowlist updated), but only bundled with the next planned change that moves the Personal Auto digest; never as a rotation of its own.
  3. Stored-reason text matching (rejected_coverages first-match, hash-seed-dependent key order, CA verification substring check) waits for design note step 7 (stored reason codes, sorted key sets, contract bump).
  4. The live Commercial Auto baseline re-measure and the dev-server upload check run before the stacked PRs are opened; each still needs the maintainer's explicit go-ahead with a cost cap at that time.
  5. pdf/ops.py joins the shared hashed files, bundled with the next planned CACHE_VERSION rotation; never as a rotation of its own.
  6. Routing the legacy stub scope blocks through product_profiles waits for Milestone 7.
  7. Design note open questions 2, 3, 4, 6, 7, 8 and 10 stay open until Milestone 7.
  8. Classifier enum gate: each new product that does not replace a legacy stub is added to CLASSIFICATION_SCHEMA's policy_type enum as its own reviewed change, approved per product; Milestone 4's versioned contract fingerprint decides how that change is versioned.
  9. Product-specific result sections: Milestone 4 reserves an optional per-product section in the public result shape; filling it (a shared assembly hook) waits for the first product that needs it.
  10. The first third product turns OTHER_PRODUCT in test_isolation.py and test_product_cache.py into every-pair checks.
  11. "Disabled" stays "not listed" (no 'disabled' ProductManifest status); revisit only if package discovery by status is ever added.
  12. build_registry's usages-equal-admitted check stays skipped for manifests with no lines (documented); revisit in Milestone 4, checking the legacy stubs first.
  13. The three package-set pins stay tripwires; _MILESTONE_3B_MODULES_WITHOUT_A_PAIR is renamed to a neutral name (follow-up commit on feat/extraction-library-m3d).
  14. The scaffold also refuses Windows reserved device names (con, prn, aux, nul, com0-9, lpt0-9) and 'products'; ids that shared literals use keep the Note (follow-up commit on feat/extraction-library-m3d).
  15. The package contract's limits (statement-type routing check, library-only "disabled" proof) are accepted as documented.
  16. The wheel excludes scripts/new_product.py and tests/products/package_contract.py; the package contract stays an internal test helper for now.
  Date/Author: 2026-12-03 / maintainer (recommendations by Claude).

- Decision (Milestone 4, step 1): the library runner passes its limits to the reader through an optional keyword-only `config` on `PdfProcessor(file_bytes, *, document=None, config=None)`; None means `ExtractorConfig()`, whose `max_pages=10`, `pdf_sandbox_timeout_seconds=60` and `pdf_sandbox_max_memory_mb=1024` equal `read_pdf`'s defaults. `ExtractionPipeline._open_pdf` passes `self._config`.
  Rationale: the shape the Milestone 3b deferral entry suggests; a caller that passes no config reads exactly as before.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 1): the application's `PdfProcessor` subclass (`modules/extraction/pdf_ops.py`) ignores the library config and keeps reading with `PDF_SANDBOX_*` and `DEFAULT_MAX_PDF_PAGES`.
  Rationale: the web application's behaviour must not change, and the app already overrides `_open_pdf`.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 1, maintainer answer 5): `policyextract/pdf/ops.py` joins `_ASSEMBLY_HASH_FILES` (the shared set), not a product digest, bundled into the same rotation as the runner fix.
  Rationale: its page text feeds routing hints, carrier matching, strategy signals and assembly's text repairs for every product, and its limits decide which PDFs are read.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 1, maintainer answer 2): `policyextract/validation/personal_auto.py` becomes a removable Milestone 9 shim. The Personal Auto profile imports `policyextract.products.personal_auto.validators` directly and its `external_hash_files` was dropped, so the shim is in no digest. The Personal Auto product digest moves `v_4bd59324` -> `v_2de2e038`. The `external_hash_files` profile hook itself stays in `cache_version`, with its own test (`test_a_profile_can_still_name_code_outside_its_package`).
  Rationale: removing the hook was not planned, and a future product may run code from outside its package.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 1): expectations moved to new exact values because of planned change (b), none weakened: in `tests/library/test_moved_knowledge.py` the Personal Auto profile's lazy import is now `policyextract.products.personal_auto.validators` (was `policyextract.validation.personal_auto`); in `tests/products/test_product_cache.py` `validation/personal_auto.py` is now `not in` the Personal Auto hash files (was `in`); in `tests/test_cache_version.py` the subset check `{personal_auto.py, validators.py, profile.py} <= files` became equality with the exact package file set `{VERSION, __init__.py, manifest.py, profile.py, prompts.py, routing_hints.py, schema.py, validators.py}`; in `tests/products/test_shared_code_names.py` the allowlist reason for `validation/personal_auto.py` was reworded (count still 1). The parametrized case `personal_auto-validation/personal_auto.py` of `test_editing_any_product_file_moves_its_digest_and_not_the_other_product` is no longer generated (the file left the digest); this is the only test id removed in Milestone 4.
  Rationale: the plan's rule that a planned change updates an expectation to its new exact value and records it.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 1): the rotation pin tests check `CACHE_VERSION not in {old values}` and that the Personal Auto digest is not `v_4bd59324`, not equality with the new values; the exact new values are in the commit bodies and a comment.
  Rationale: follows the existing M8, M9 and M12 pin tests; the exact `CACHE_VERSION` is already checked against `_compute_cache_version()`.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, planned change (c) and maintainer answer 8): `extraction_contract_fingerprint()` hashes, after the five Milestone 1 inputs, `LIBRARY_VERSION`, `CATALOG_VERSION`, the enabled products as `id=version` sorted by id and joined by commas, and the classifier `policy_type` enum in its order joined by commas. Payload order: `EXTRACTION_CONTRACT_VERSION | ROUTING_MODEL | EXTRACTION_MODEL | THINKING_LEVEL | carrier hints digest | LIBRARY_VERSION | CATALOG_VERSION | "commercial_auto=1.0.0,personal_auto=1.0.0" | policy_type enum`. The catalog, registry and schema are imported inside a helper (`_catalog_and_product_versions`) to avoid an import cycle. The fingerprint moves `75db43f33b818935` -> `cc67e3fbebde2be4` (with `__version__` 0.0.0 it would have been `cd3ffa9e35e77749`). The document_type enum is not included (superseded by maintainer answer (3) of 2026-12-04: it joined the fingerprint in 2d90800a, `67359b84c12432e1`).
  Rationale: the plan asks for `LIBRARY_VERSION` in the fingerprint and answer 8 for the catalog and product versions. Question 8 (how a classifier-enum addition is versioned): before this change the enum reached only `CACHE_VERSION` and the request digests, not the fingerprint, so the recommended premise did not hold; hashing the enum directly makes a new policy type change the fingerprint whether or not it comes with an enabled product, and a new enabled product also changes it through its `id=version` entry (pinned by `tests/library/test_contract_fingerprint.py`). Question 8 is about policy types, so the document_type enum stays out; the maintainer may add it before release in the same rotation.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4): planned change (c) is applied even though it moves `CACHE_VERSION` a second time on the branch (`v_auto_361c50e3` -> `v_auto_786a1127`), because `contract.py` is in `_ASSEMBLY_HASH_FILES`. The branch is unreleased, so a deployment sees one rotation, `v_auto_fee159f3` -> `v_auto_786a1127`. The fingerprint work is its own commit (7ecdaad1), so it can be dropped.
  Rationale: the plan and answer 8 require the fingerprint change and the cache move follows from it alone. Rejected: a second, unhashed fingerprint module (still edits `contract.py` or needs monkeypatching) and dropping `contract.py` from the hashed files (also rotates and weakens the cache identity).
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4): `__version__` (and `LIBRARY_VERSION`) is `0.1.0`, the version in the Purpose demo, set with the fingerprint change rather than in the packaging step.
  Rationale: `LIBRARY_VERSION` is part of the fingerprint; a later bump in Milestone 4 would have moved the fingerprint a second time.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4): mapping from the runner's `PipelineReturn.error` strings to `Extractor.extract` outcomes, as implemented in `policyextract/api.py` (`classify_pipeline_error`). A raised error's `str()` is always exactly the runner's string.
    "Invalid policy type"                         -> raises InvalidRequestError
    "Invalid document type"                       -> raises InvalidRequestError
    "The PDF has no readable pages."              -> raises UnsupportedMediaError
    "The PDF could not be parsed."                -> raises UnsupportedMediaError
    "Encrypted PDFs are not accepted."            -> raises UnsupportedMediaError
    "This PDF contains N pages. The maximum is M pages. ..." -> raises PageLimitExceeded
    UNSAFE_PDF_MESSAGE                            -> raises UnsafePdfError
    "Extraction Error: <class>[ <code>]"          -> raises ProviderBudgetExceeded when the provider raised a ProviderBudgetExceeded (GeminiTransportError), ProviderError for any other provider exception, else ExtractionError; the provider's exception is __cause__ (a fresh library error, not the provider's own exception re-raised)
    "Extraction Parse Error"                      -> returns REVIEW, extractable=False, reason EXTRACTION_PARSE_ERROR
    "Unknown Policy Type"                         -> returns REVIEW, extractable=False, reason UNKNOWN_POLICY_TYPE
    no error, data extractable False (quote etc.) -> returns REVIEW, extractable=False, reason NON_EXTRACTABLE, payload = runner data
    any other string                              -> raises ExtractionError
  Exceptions the runner raises instead of returning (the `reraise` types, an observer failing in `run_started`, `OSError` from the reader) propagate unchanged. Before the runner starts, `extract` raises `TypeError("pdf_bytes must be bytes")` for a non-bytes argument, `TypeError` for a None provider (at construction), and `UnsupportedMediaError("PDFs are limited to N bytes.")` when `len(pdf_bytes) > config.max_file_bytes` (the previously unused config field; worded like the app's upload check).
  Rationale: the plan says failures raise a library error, the expected non-extractable outcomes return REVIEW, and the mapping must be recorded; keeping `str(exc)` equal to the runner's string lets `process_pdf` restore today's error strings exactly.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4): new `InvalidRequestError(ExtractionError, ValueError)` for "Invalid policy type" and "Invalid document type". Deviation from the plan's error hierarchy.
  Rationale: the plan says failures raise a library error; a bad argument is conventionally a ValueError, and the double base satisfies both.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4): "unknown product" in the plan's list of REVIEW outcomes is read as the runner's "Unknown Policy Type" (the model could not determine the product). A caller naming an unregistered product gets `InvalidRequestError`. `product="unknown"` is accepted (it is in POLICY_TYPE_ENUM and app jobs forward `requested_policy_type` unvalidated) and reports `product_source="fallback"`, not "user".
  Rationale: refusing "unknown" could change app error strings; only the label changed.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, open for the maintainer): non-extractable documents (quote) return disposition REVIEW as the plan says, while the validation runtime's `derive_system_review_from_payload`, and so the app's system review, gives BLOCK with NON_EXTRACTABLE for the same payload. Pinned by a test (284f9498) and documented in docs/EXTRACTION.md.
  Rationale: the public result follows the plan text; the maintainer decides whether it should say BLOCK before the API is frozen.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4): `ExtractionResult` as built: `payload, extractable, disposition, findings, routing, usage, contract, policy=None, product_data=None`, plus `to_dict()` and `ExtractionResult.from_dict()`. `policy` is `content_from_normalized_payload(payload)` for the `full_policy` goal, and None when that raises TypeError/ValueError on a malformed payload rather than failing the extraction. `to_dict()` returns the plan's keys plus `extractable` and the reserved `product_data`; `schema_version` is `policyextract-result/v1`. `result_json_schema()` builds the schema and `policyextract/resources/result.schema.json` is the checked-in copy, compared by a test.
  Rationale: without `extractable` a parse-error REVIEW cannot be told from an ordinary REVIEW in JSON and `from_dict` could not round-trip.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, maintainer answer 9): the per-product section is reserved as `ExtractionResult.product_data` (default None) and `"product_data": null` in `to_dict()` and the schema; nothing fills it yet. Filling it waits for a shared assembly hook and the first product that needs it.
  Rationale: answer 9.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4): findings are the payload's validation findings in stored order. When the system review reports VALIDATION_METADATA_UNAVAILABLE or VALIDATION_METADATA_MALFORMED (no product validator ran, for example legacy stubs or endorsement_summary), findings are one system Finding with severity WARNING and a static message. REVIEW-without-data results carry one WARNING finding with their reason code. Disposition comes from `derive_system_review_from_payload`.
  Rationale: the plan says findings and disposition come from the validation metadata already attached; the static messages carry no document data.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4): `RoutingInfo` fields. `product` = the classification policy_type, None when unset or "unknown". `product_source`: "user" = a known product passed by the caller; "text_hint" = text_hints routing, or user_pinned with no product; "classifier" = llm routing with a set routed policy type; "fallback" = a `defaulted_unknown_policy_type` signal, a caller product that is "unknown", or llm routing whose routed policy type is unset while the final product is set by the extraction model. UNKNOWN_POLICY_TYPE results with the classifier saying unknown still report "classifier". `goal` comes from the routing step, else the taxonomy of the document type, None for non-extractable. `classifier_disagreement` is true when `model_policy_type` is set, a `document_type_disagreement` signal is present (this can come from text hints, with no classifier call), or there are classification warnings. On a cache hit an Extractor that owns its cache stores the fresh run's product source as one extra top-level key `_policyextract_product_source` on a copy of the cached value and strips it on read, so the runner and the payload never see it; an entry without the key falls back to the signal-based guess. The application (cache=None, its own `ExtractionCache`) stores exactly what it did.
  Rationale: the payload cannot carry the source without moving the replay hashes; a separate sidecar entry would double the entries. Before the repair three hinted cases reported "text_hint" fresh and "classifier" from the cache.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4): `Usage`. `provider_calls` counts `generate_structured` requests, failed ones included. Tokens come from the run context's usage metadata (`prompt_tokens`, `output_tokens`, `cached_content_tokens`). `retries` is the runner's own `ctx.usage_metadata["llm_retries"]` (`last_call_retries()` after each response received); a request that failed after retrying adds none. `latency_ms` is the wall-clock time of the whole `extract()` call, not the runner's `duration_ms`. The provider wrapper makes no accounting calls of its own on the provider.
  Rationale: a first fix that called `retries_for` from the wrapper changed the frozen row scenario `soft_limit_in_retry_count`; the runner's value is what the app already records, and the fd3b5f23 call pattern on the provider is kept.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4): public names in `policyextract/__init__.py` load lazily (PEP 562 `__getattr__`, static imports only). `__all__` (29 names): DEFAULT_CACHE_TTL_HOURS, LIBRARY_VERSION, ContractIdentity, Disposition, ExtractionError, ExtractionResult, Extractor, ExtractorConfig, FileResultCache, Finding, InMemoryBudgetMeter, InvalidRequestError, NullObserver, PageLimitExceeded, Pricing, ProviderBudgetExceeded, ProviderError, ResultCache, RoutingInfo, RunInfo, RunObserver, UnlimitedUsageMeter, UnsafePdfError, UnsupportedMediaError, Usage, UsageMeter, __version__, result_json_schema, token_cost_usd.
  Rationale: importing the package stays cheap and side-effect free; the boundary AST pass forbids computed dynamic imports; the package-contract subprocess and boundary tests import `policyextract` before products are set up.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, Milestone 3c deferral): no public provider observer hook. `GeminiProvider` keeps the private `_record_telemetry` override that the app shim uses.
  Rationale: smallest design; no app `llm_retry` row changes; retry counts reach callers through `Usage.retries`; an optional keyword-only hook can be added later in a minor version, while a public hook frozen now could not be removed.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, question 12): `build_registry`'s usages-equal-admitted check stays skipped for manifests with no lines.
  Rationale: checked against the legacy stubs first, as answer 12 asked: unconditional, it refuses all 6 legacy stubs (0 usages against 4 or 32 admitted codes).
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 3): the shipped fixtures are the three of the Milestone 1 text (commercial_auto_dec, commercial_auto_coi, personal_auto_dec), moved (not copied) to `policyextract/testing/fixtures/`. The two later fixtures stay in `tests/library/fixtures/replay/`. The library also ships each fixture's synthetic PDF lines, request type and pinned product and document type (`ReplayFixture`), read from the fixture's own JSON `classification` block; the replay oracle takes `CA_DEC_LINES`, `CA_COI_LINES` and `PA_DEC_LINES` from it. Deviation: the plan names only the fixtures.
  Rationale: `demo_extraction` needs the commercial PDF lines and one source avoids drift; product-id literals are not allowed in shared code (`tests/products/test_shared_code_names.py`), so the values come from the JSON. A test pins the lines against the old literals; the shipped texts are byte-identical to fd3b5f23.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 3): `policyextract.testing` also exports `demo_result(*, usage_meter=None)` and `summarize(result)` beyond `demo_extraction()`. `demo_result` raises RuntimeError if the provider was asked for anything unrecorded or a recorded response went unused. The demo pins product and document type from the fixture, so no classifier call is made (`product_source="user"`). The demo line's fields are `disposition.value`, `routing.product`, `routing.document_type`, `len(payload["coverages"])` and `usage.provider_calls`.
  Rationale: lets a test prove the demo is the frozen replay case (its payload hash equals `FROZEN["commercial_auto_dec"]` under the production pricing meter).
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 3, question 16): `tests/library/support/replay_provider.py` and `synthetic_pdf.py` stay as Milestone 9 shims outside the app shim inventory (`_MARKED_SHIMS` scans core/modules/utils only); `tests/library/test_testing_helpers.py` checks their marker and re-exports. The package contract (`tests/products/package_contract.py`) is not in `policyextract/testing`, and the testing package imports nothing from `tests/`.
  Rationale: answer 16.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 4): `Extractor` has two protected host seams, `_new_pipeline(provider)` and `_run_pipeline(pipeline, pdf_bytes, progress, **options)`, not public and not covered by semver. The app's `_ProcessPdfExtractor` overrides them to run its runner subclass (sandboxed reader, per-run `ExtractionCache`, `actor_user_id`, `pdf_document`) and keep the runner's raw usage dict in `.returned`. Step recording wraps the bound `_record_run_step` of the per-call runner instance instead of subclassing.
  Rationale: process_pdf must keep the app's runner subclass and the full usage dict; protected seams keep anything frozen out of the public API before Milestone 9 moves the app adapter.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 4): the app's `ExtractionPipeline` gains optional keyword-only `config`, `usage_meter` and `observer`, each defaulting to exactly the object built before. The app cache is not passed as `Extractor(cache=...)`: `_open_result_cache` still builds `ExtractionCache()` per run.
  Rationale: `ExtractionCache` uses a `get/save(file_hash, scope)` API, not the `ResultCache` key protocol; tests patch `modules.extraction.pipeline.ExtractionCache`; building it earlier would change when the environment is read and the directory created.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 4): deviation from the plan text: `process_pdf` returns the plain `(data, usage, error)` tuple, not a `PipelineReturn` dataclass. `usage` is the runner's own usage dict, not rebuilt from `result.usage` (None for Unknown Policy Type and Extraction Error, as before).
  Rationale: the plan says the return type stays the same; today's callers unpack a plain tuple and `PipelineReturn` is not iterable; the app stores the full usage dict.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 4): `process_pdf` sets `allow_unevaluated_routes=True` with `dataclasses.replace` in `entry.py`, not inside `app_extractor_config()`, and `max_file_bytes = max(app config value, len(file_bytes))` per call, so it never refuses a PDF by size.
  Rationale: `test_app_config_without_settings_is_the_default_plus_the_soft_time_limit` pins `app_extractor_config({})`; the flag has no effect before Milestone 5; `WEB_EXTRACTION_UPLOAD_MAX_BYTES` allows up to 100 MB and the evaluation runner reads corpus files directly, so the 25 MB cap would add an error string the app never returned.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 4 and repair 74f9d9f2): `process_pdf` converts a raised `ExtractionError` to `(None, usage, str(exc))` only when the runner returned and `str(exc)` equals the runner's error string. Any other failure after the runner returned (an error while building the typed result) logs the exception class name at warning and returns the runner's tuple unchanged. `config.reraise` types (Celery `SoftTimeLimitExceeded`) propagate; exceptions raised before the runner returns propagate unchanged, as today. A non-bytes `file_bytes` still raises TypeError, now from the Extractor's check; a bytearray is converted to bytes.
  Rationale: result building is new code on the production path and must not fail extractions that succeed today, nor replace the runner's error string on the REVIEW paths.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 4): the expectation `pipeline_cls.assert_called_once_with(session, provider=<Gemini adapter>, usage_service)` in `tests/test_extraction_entry.py` changed: the runner now gets the Extractor's per-call recording wrapper plus `config`, `usage_meter` and `observer`. The new test asserts more; no assertion was weakened.
  Rationale: consequence of the planned rewrite of `process_pdf`.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 5): `packaging/policyextract/pyproject.toml` has one tool table, `[tool.hatch.version] path = "policyextract/__init__.py"`, pinned by a test. It declares `license = "LicenseRef-Proprietary"`, `license-files = ["LICENSE"]` and the classifier `Private :: Do Not Upload`; `requires-python = ">=3.11"`; dependencies `filelock>=3.32.5`, `pypdf>=6.18.0`; extras `gemini = ["google-genai>=2.25.0"]`, `eval = []`; build backend `hatchling>=1.27`.
  Rationale: hatchling needs the table for the dynamic version (build-backend metadata, not linter configuration); PEP 639 license fields; PyPI refuses uploads with that classifier, which guards against publishing by accident (the plan did not ask for it).
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 5): `scripts/build_library.py` writes a local `.gitignore` (`dist/`) into `artifacts/library-build/` and leaves out hidden files and `*.pyc`/`*.pyo` as well as `__pycache__`. Deviation: the sdist contains this two-line `.gitignore`.
  Rationale: hatchling searches up to the `.git` boundary for a `.gitignore`, applies it and force-includes it in the sdist; without the local file the repository's whole `.gitignore` shipped. `ignore-vcs = true` did not stop the force-include. The exclusion rule equals `cache_version._is_package_file`, so the wheel holds exactly the files the digests hash.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 5): the isolated tests are copied to `artifacts/library-tests/tests/library/` (deviation from the plan path) with an empty `tests/__init__.py` and a stub `pytest.ini`; pytest runs with `-P` and without `PYTHONPATH`, `PYTHONHOME`, `PYTHONSTARTUP`, `PYTHONSAFEPATH`, with `PYTHONNOUSERSITE=1`.
  Rationale: several modules import `tests.library.*`; the stub `pytest.ini` stops pytest's config search so the repository's `pytest.ini` and conftests play no part.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 5): app-dependent library tests are skipped in isolation by a conftest list of 7 whole modules that import the app at import time and a `needs_app` marker (54 tests in `test_moved_knowledge.py`); the condition is that `<repo>/core/__init__.py` is absent, not an import failure. A static test (`tests/library/test_isolation_markers.py`) keeps the list and markers in step with the imports. `test_public_api`, `test_runner_without_app`, `test_testing_helpers` and `test_pipeline_replay` are among the skipped modules; in isolation the end-to-end coverage is the demo plus the fixture-result comparison. Deviation from "passes the library test suite": 181 passed, 62 skipped.
  Rationale: an import-based skip would silently skip in the repository if an app dependency broke; the path condition never skips in a checkout. Moving CASES, FROZEN and `_replay_hash` into an app-free module would restructure the frozen replay oracle; left as a follow-up.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 5 and repair d34e04ef): the isolated install is constrained by `requirements.lock` (`pip -c`); `--unconstrained` installs the newest versions the lower bounds allow. The probe compares the installed wheel with the source tree using the venv's interpreter for both (CACHE_VERSION, product digests, fingerprint, hints digest, version) and runs the three shipped fixtures through the installed `Extractor`, requiring the same disposition and 16-hex sha256 of `to_dict()` (latency removed): commercial_auto_coi PASS a5a3f3813b03a7f7, commercial_auto_dec PASS f574baab50b99e82, personal_auto_dec PASS 1de063cdf2bc8752. The demo runs with socket `connect`, `connect_ex`, `create_connection` and `getaddrinfo` replaced by a function that raises.
  Rationale: reproducible CI that tests the declared lower bounds; an unconstrained leg shows a new dependency major version before consumers hit it; the fixture comparison covers the public API against the wheel until the replay oracle is app-free; the socket block proves the demo needs no network (not asked by the plan).
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 5): `requirements.lock` gained only the build-related hunks of `uv pip compile requirements-dev.txt --python-version 3.12 --universal --output-file requirements.lock --no-header`: `build==1.6.1`, `pyproject-hooks==1.3.3`, the `via build` annotations and the colorama marker `os_name == 'nt' or sys_platform == 'win32'`. The same command on the unchanged base also drops `tiktoken==0.14.0` and `regex==2026.9.29` (left from the OpenAI removal, #161) and rewraps one jiter comment; those hunks were left out. `requirements-dev.txt` gains `build>=1.2,<2`. The CI library jobs install only `build` (constrained by the lock), not the dev requirements.
  Rationale: keep the change on topic; the lock is used only as constraints, so the omitted removals change no install; the jobs check the library apart from the app.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 5): CI jobs in `.github/workflows/extraction-quality.yml`: `library` (ubuntu-latest and windows-latest, Python 3.11, 3.12, 3.13, `fail-fast: false`, skipped on schedule) and `library-latest-dependencies` (ubuntu-latest, Python 3.13, `--unconstrained`). macOS is left out, with a comment. `scripts/run_ci_locally.sh` gains both jobs on the venv's 3.12.
  Rationale: the sandbox's resource limits were never verified on macOS (the memory cap is a Linux rlimit, the CPU limit POSIX, and Windows has only the deadline); the local runner should mirror the pull-request jobs.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, distribution; deviation from "Build the wheel in CI and attach it to a GitHub release"): no CI job publishes or uploads the wheel. Releases are cut by hand by the maintainer: build with `scripts/build_library.py`, then `gh release create policyextract-v<version> <wheel>` with the wheel's SHA-256 in the notes. The README pin line has no `--hash` (pip's require-hashes mode would refuse the unpinned dependencies); readers check the wheel's SHA-256 with `python -m pip hash` against the release notes, or lock the whole environment with `--generate-hashes`. The README uses `<owner>/<repo>` and host placeholders because no release exists yet. The GitLab package registry is not used (it needs the IT team's OK). The Proprietary LICENSE placeholder stays. (Superseded on 2026-12-04 by the maintainer's answer (5): releases are published from a version tag by `library-release.yml`, 40a240de.)
  Rationale: a release job needs a maintainer decision about tags and tokens; the documented install line must actually work.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, repair d5dd39a5): `ExtractorConfig.request_timeout_seconds` and `max_output_tokens` are documented as the defaults of `GeminiProvider(request_timeout_seconds=..., max_output_tokens=...)` only, and `Extractor(usage_meter=...)` as pricing only; budgets are enforced by the meter given to the provider, so the examples pass the same meter to both. The docs narrow other claims instead of changing code: `GeminiProvider` writes the PDF to a temporary file for the upload and deletes it; google-genai reads its own environment variables (`GOOGLE_GENAI_USE_VERTEXAI`, proxies); the memory cap applies on Linux only and the CPU limit on POSIX; unconfigured hosts see WARNING lines on stderr through Python's last-resort handler; `CanonicalPolicyContent` (`result.policy`) is not yet stable (payload and `to_dict()` are); two results with the same fingerprint share a contract only with the packaged carrier hints. `tests/test_library_docs.py` checks each claim against the code and runs the documented budget examples with sockets refused.
  Rationale: hardening (in-memory upload, `vertexai=False`, a NullHandler, passing config to the provider) changes behaviour the app shares and needs its own record.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 6, AGENTS.md, needs maintainer approval): the amendments are in one commit (b717067a) in the three planned places. Deviations: the Linting text says the packaging `pyproject.toml` "holds no tool configuration beyond the build backend's version source" (the plain wording would be false) and adds "do not add a `pyproject.toml` anywhere else"; the Code map entry adds that the app reaches the library through `modules/extraction/` and points at `docs/EXTRACTION.md`. The amendments are pinned by tests in `tests/test_documentation_contracts.py` inside the same commit, so reverting it also removes the tests. `ruff.toml`'s header comment was updated (comment only; the plan did not name the file). CLAUDE.md is unchanged.
  Rationale: accuracy and a revertable commit.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, step 6): docs/EXTRACTION.md's "Library public API" section was replaced by "Using the library" (the anchor `#library-public-api` had no inbound links); the docs are checked against the code by `tests/test_library_docs.py`. `tests/library/test_errors_config_logging.py`'s `LIBRARY_ROOT` follows the imported package (identical in the repository) and asserts more than 100 files were scanned.
  Rationale: the docs restate frozen values and must not go stale; the logging test must also scan the installed wheel.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, open, left for the maintainer): the jsonschema meta-schema test (`test_the_schema_is_a_valid_draft_2020_12_schema`) is skipped wherever the lock is installed (.venv-ci, CI, the isolated venv); instance validation still runs through a fallback checker. Adding jsonschema (and attrs, referencing, rpds-py, jsonschema-specifications) to requirements-dev.txt and the lock was not done (done after maintainer answer (4) of 2026-12-04, 45a7340c..0a26ff89).
  Rationale: generating the lock entries needs downloads outside the milestone's allowed set.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, maintainer answers of 2026-12-04 to the open questions before Milestone 5): (1) the three AGENTS.md amendments in b717067a are approved as written, including the two small wording additions. (2) Non-extractable documents (quote, parse error, unknown product) stay REVIEW with extractable=False and a reason code in the public result; the application's own system review keeps BLOCK NON_EXTRACTABLE, pinned by 284f9498. (3) The classifier's document_type enum joins the contract fingerprint before release, folded into the same unreleased rotation (follow-up on the same branch). (4) jsonschema becomes a development dependency in requirements-dev.txt and requirements.lock so the meta-schema test runs in CI and .venv-ci (follow-up on the same branch). (6) The CI jobs `library` and `library-latest-dependencies` stay as built (including the policy that the latest-dependencies job fails a pull request when an upstream release breaks the library); they are first observed on the first push; macOS stays out until the PDF reader's limits are checked there. (5) Releases are cut automatically: pushing a tag `policyextract-v<version>` runs a CI job that checks the tag against `policyextract.__version__`, runs the isolated check, builds the wheel and sdist in a clean runner and attaches them, with their SHA-256 sums, to a GitHub release; nothing is published without a tag.
  Rationale: the maintainer's answers in the session of 2026-12-04.
  Date/Author: 2026-12-04 / maintainer, recorded by Claude.

- Decision (Milestone 4, maintainer answers of 2026-12-04): the contract fingerprint also hashes the classifier's `document_type` enum, read from `CLASSIFICATION_SCHEMA` (the schema the classifier is sent), sorted and joined by commas, after the `policy_type` enum (2d90800a, 6fa962e7). A new or removed document type moves the fingerprint; a reordering does not, though it still moves `CACHE_VERSION` and the request digests because the schema is sent as written. The `policy_type` enum stays hashed in its sent order. Measured on 3.12.13 and 3.14.7: fingerprint `cc67e3fbebde2be4` -> `67359b84c12432e1`; `CACHE_VERSION` `v_auto_786a1127` -> `v_auto_b8d93257` (`contract.py` is a shared hashed file); product digests, carrier hints, replay results, request digests, usage and Gemini rows unchanged; the 48 rows `config_fingerprint` values and every fingerprint pin set to the new exact value. A deployment from fd3b5f23 sees one rotation, `v_auto_fee159f3` -> `v_auto_b8d93257`, and one fingerprint change, `75db43f33b818935` -> `67359b84c12432e1`.
  Rationale: answer (3) asks for the enum before release, folded into the same unreleased rotation. `CLASSIFICATION_SCHEMA` is where the `policy_type` input is already read and is what the classifier receives (`taxonomy.DOCUMENT_TYPES` and the validation lists are not). Sorting keeps an editorial reorder from versioning the contract; the `policy_type` order was kept because changing it would move the fingerprint for a reason outside this answer.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, maintainer answers of 2026-12-04): jsonschema is a development dependency: `jsonschema>=4.18,<5` in requirements-dev.txt (4.18 is the first release built on referencing and rpds-py), and requirements.lock gains only attrs 26.1.0, jsonschema 4.26.0, jsonschema-specifications 2025.9.1, referencing 0.37.0 and rpds-py 2026.9.1 plus a `referencing` via line under typing-extensions (+17 lines, no deletions; 45a7340c). The resolver's full output also dropped tiktoken and regex, which it does on the unchanged requirements too, so only the new blocks were copied into the lock. The meta-schema test now runs wherever the dev requirements are installed (.venv, .venv-ci, the CI 3.12 jobs); test_public_api.py validates results with jsonschema's Draft 2020-12 validator, extended so an integer must be a Python int (a float or bool is refused, pinned by a new test), in place of the home-grown fallback (64b54d5e). The isolated wheel run does not install jsonschema: `jsonschema` is in `APP_IMPORT_ROOTS`, so test_public_api.py stays skipped there, and it is in the import boundary's forbidden list and a packaging test, so the library never depends on it at run time (0a26ff89); the wheel's declared dependencies are unchanged. .venv-ci has no pip; the new packages were installed with `uv pip install -c requirements.lock -r requirements-dev.txt`, as `scripts/run_ci_locally.sh --sync` does.
  Rationale: answer (4). Copying only the new blocks keeps the lock change to what jsonschema needs; the tiktoken/regex drift is left for a deliberate lock refresh. Removing the fallback validator is safe because jsonschema checks every keyword the schema uses at least as strictly, and the one stricter rule (integers) is kept.
  Date/Author: 2026-12-04 / Claude.

- Decision (Milestone 4, maintainer answer (5) of 2026-12-04): releases are published by `.github/workflows/library-release.yml`, triggered only by pushing a tag `policyextract-v*`. It runs `scripts/check_release_tag.py` (the tag must be exactly `policyextract-v` + `policyextract.__version__`, otherwise exit 1 and nothing is built), then `scripts/check_library_isolated.py`, and attaches the wheel and sdist that check built and installed, plus `SHA256SUMS.txt`, to a GitHub release of the tag (`gh release create --verify-tag`, job permission `contents: write` only). The README and docs/EXTRACTION.md describe the tag release; `tests/test_library_docs.py::test_only_a_version_tag_publishes_the_library` pins that only this workflow publishes, only on such a tag and only after both checks; `tests/test_check_release_tag.py` (9 tests) covers the tag check (40a240de). Checked locally: YAML parses, the tag script accepts `policyextract-v0.1.0` and refuses `policyextract-v0.2.0`; the workflow itself first runs on the first pushed tag. Re-verified at 40a240de: closure 4375 passed, 36 skipped on Python 3.14.7 and 3.12.13; oracles 1261 and boundary 74 on both; isolated check OK on both (187 passed, 62 skipped); values 0.1.0, `v_auto_b8d93257`, `67359b84c12432e1`, `bff43b78d526`, `v_f6a8956e`, `v_2de2e038`.
  Rationale: every release is built and checked in the same clean runner, and nothing is published without a tag the maintainer pushes.
  Date/Author: 2026-12-04 / maintainer decision, built by Claude.

- Decision (live checks authorized by the maintainer on 2026-12-04): (1) The local dev-server upload check through Process Policies, the Milestone 3b acceptance carried to Milestones 3c, 3d and 4, ran and PASSED. Two local servers, origin/main (ba60d301) and feat/extraction-library-m4 (40a240de), both on Python 3.14.7 with scratch SQLite, inline jobs and no DATABASE_URL, REDIS_URL or WEB_S3_*, received the same synthetic Commercial Auto declarations PDF (the shipped `policyextract.testing` fixture rendered by `build_text_pdf`) through the real UI with Commercial Auto selected and Force refresh on. Both jobs succeeded with disposition PASS and no reason codes; the same 13 run steps; the same 1 vehicle, 0 drivers, 3 coverages (AUTO_LIAB_CSL, UM_BI, COMP), the same filled and empty fields (20 of 48 review fields filled) and every shared payload value equal (184 keys). The only payload difference is the `product_module` block the library adds (Milestone 3d). Run rows record config_fingerprint 75db43f33b818935 -> 67359b84c12432e1 and cache keys v_auto_05a5e452 -> v_auto_b8d93257, as expected. A second upload without Force refresh was a cache hit on both servers with no provider call. Spend: 2 live calls (gemini-3.1-flash-lite, user-pinned so no classifier call), $0.00371 in total against a $0.25 cap. An independent verifier recomputed spend from the scratch databases, confirmed no real database was used, the key is in no file and no process or worktree was left behind. Evidence is under the session scratchpad `live/upload/`. (2) The live Commercial Auto baseline re-measure could not run: `tests/accuracy_manifest.json` has had no fixtures since e67cbdb5 (2026-09-10, "remove old testing PDFs"), so `--product commercial_auto` with ACCURACY_ALLOW_LIVE=1 found 0 cases and made no call ($0). The tracked baselines (`tests/accuracy_baseline.json`, `tests/accuracy_baselines/commercial_auto.json`, 5 cases) were measured on fixtures that no longer exist; the deleted PDFs were deliberately not restored. A re-measure needs new deidentified fixtures promoted with `scripts/promote_evaluation_fixture.py` or a private corpus under `EXTRACTION_PRIVATE_ACCURACY_ROOT`.
  Rationale: the maintainer authorized the live checks; a synthetic document keeps customer data out of the provider call; the cap was enforced in the launcher and by the evaluation script.
  Date/Author: 2026-12-04 / Claude.

- Decision (live Commercial Auto measurement on the private corpus, authorized by the maintainer on 2026-12-07): with EXTRACTION_PRIVATE_ACCURACY_ROOT set to the maintainer's private corpus, 16 commercial_auto cases (11 in the carrier folders, plus the 5 former repository fixtures that the tracked baselines measured) ran once on origin/main (ba60d301) and once on feat/extraction-library-m4 (40a240de). Result: no regression. Every quality metric is identical (16 cases, passed 5, field accuracy 0.923729, critical scalars 0.978022, collections 0.952381, coverage precision 0.942857, recall 0.963636). Every per-case result is identical except the `product_module` provenance block and the expected config_fingerprint (75db43f33b818935 -> 67359b84c12432e1) and cache version (v_auto_05a5e452 -> v_auto_b8d93257). Spend: $0.065728 in total against a $0.25 cap; 10 cases per tree reached the provider, and 6 carrier cases (19 to 94 pages) were refused by the 10-page preflight at $0. An independent verifier recomputed spend and per-case results without live calls, confirmed the corpus is unmodified, no corpus file was copied into any worktree and the key is in no file. Not re-baselined: the tracked baselines (`tests/accuracy_baseline.json`, `tests/accuracy_baselines/commercial_auto.json`) describe the sanitized manifest cohort (67178f5926b73a80, contract 2026.07.09.1), which now has 0 fixtures. Golden candidates for the maintainer to check against the PDFs (codes only): three former repository goldens are probably incomplete (flat goldens with no coverages, or only COMP/COLL, while both trees return AUTO_LIAB_CSL, CARGO_LEGAL_LIAB and more); two carrier cases have UM_CSL extracted where the golden says UM_BI, plus an underwriter_name disagreement; value disagreements on PIP per-person, TOWING and APD deductibles; the repository cohort double-counts one PDF; one case returns no validation block (REVIEW VALIDATION_METADATA_UNAVAILABLE, already on origin/main). The case id to PDF map is in the session scratchpad (`live/ca_private/case_ids_to_pdfs.txt`), not in the repository. Re-baseline after the maintainer reviews the goldens and decides where the Commercial Auto baseline cohort lives (restored sanitized fixtures, or a formal private-tier baseline).
  Rationale: the maintainer warned that the goldens may come from the old pipeline and miss coverages, so the measurement compares old and new code first and lists golden gaps separately instead of counting extra coverages as errors.
  Date/Author: 2026-12-07 / Claude.

- Decision (Commercial Auto coverage fix on main, ported to the stack, maintainer approval 2026-12-07/08): the 2026-12-07 measurement traced the Commercial Auto misses to the provider output on main, not to the library. The fix went to main first as PR #171 (branch fix/ca-coverage-prompt-rules, ec2a7d9f on ba60d301): Commercial Auto prompt rules (deductibles including schedule APD and towing, PIP/Med Pay per_person, statutory-only UM/UIM, amount-less limit wording, "X as Coverholder for Y", NTL occurrence plus aggregate), a required nullable deductible in the Commercial Auto coverage schema, the statutory UM/UIM CSL -> BI recode in assembly, the matching signal-audit rule, and text candidates that match a VIN-less row only on single-vehicle policies. Live on the 10 runnable private cases: main 250/259 checks, PR 257/257 (9 PASS, 1 REVIEW that main also has). On 2026-12-08 the maintainer approved porting it to the stack: one commit 9d7507ef on feat/extraction-library-m4 (on 40a240de), applied with the PR's patch rewritten to the policyextract paths; the core.coverage_normalization shim re-exports the new helper. The rendered prompt and full-policy schema for every policy type are byte-identical to PR #171's. Replay oracle: three Commercial Auto request digests refrozen (REQ_CA_DEC_PINNED, REQ_CA_DEC_UNPINNED, REQ_CA_DEC_PINNED_CARRIER_HINT); no result or usage value moved. CACHE_VERSION v_auto_b8d93257 -> v_auto_5e90a478, Commercial Auto digest v_f6a8956e -> v_a9f37efc; Personal Auto v_2de2e038 and fingerprint 67359b84c12432e1 unchanged (3.12 and 3.14). A second commit 04d3694a refreezes the legacy schema snapshot (only the complete_policy_schema entry of the eight non-Personal-Auto types, documented in tests/catalog/test_registry_parity.py) and the Commercial Auto scope block digest ab6709f84123e815 -> c315a789a7defdd7. Verified on 04d3694a: closure 4399 passed / 36 skipped on 3.12 and 3.14, e2e 106 passed, check_library_isolated OK on both (187 passed / 62 skipped). Not pushed.
  Rationale: the fix is product behavior that main needs regardless of the library, so it ships on main first; porting it on the top of the stack keeps the earlier stacked branches untouched and means the stacked PRs, rebased after #166/#168/#171 merge, carry it already. When the stack is rebased onto a main that contains #171, keep the stack's shims for the moved app files (#171 edits their main-side implementations) and keep 9d7507ef's library versions.
  Date/Author: 2026-12-08 / Claude.
- Decision (statutory wording review fix and the #171 merge, 2026-12-08): the first Claude review of PR #171 found that is_amountless_statutory_row also matched "Non-statutory", amount-bearing wording such as "Statutory $1,000,000", and rejected or waived coverage. Fixed on the PR as 02a09d0d (word-boundary match, no digits, no "non-statutory", no reject/waive/declin/not purchased|carried|elected wording; five negative tests that fail on the old helper) and ported to M4 as 390fef59 (policyextract/ontology/normalization.py). CACHE_VERSION v_auto_5e90a478 -> v_auto_6d51e86f; Commercial Auto digest v_a9f37efc, Personal Auto v_2de2e038 and fingerprint 67359b84c12432e1 unchanged. The second review was clean. Verified: #171 closure 2986/36 and M4 closure 4404/36 on 3.12 and 3.14, M4 e2e 106, isolated check OK. CI chromium-e2e on 02a09d0d failed twice (test_single_bulk_switching_downloads_and_records_current_holders, download wait 20 s) and passed on the third attempt; it passed locally every time, so it is treated as a flake. PR #171 squash-merged into main as 39f2cb66. When the stack is rebased onto main, keep the stack shims and the library versions from 9d7507ef and 390fef59.
  Rationale: the user asked to merge #171 once CI and the Claude reviews were clean; both held on 02a09d0d.
  Date/Author: 2026-12-08 / Claude.
- Decision (stack rebased onto main after #166 and #171, user go-ahead 2026-12-08): the old stack sat on b85c3c0b, whose tree equals main fcc1cbac (#166 squash), so the only new base content was #171. The rebased stack is on local branches r/m2..r/m4 (120 commits on 39f2cb66, all linear; the old #164/#168 merge commits are gone and 15109d2e plus its merge 404ca6cd became one commit 92b3f596). #171 is carried at the commits that move its files: 09ab28f8 (normalization + core shim re-exports), e20f78f8 (signal audit, text candidates), 2b16e545 (assembly), 358c47fb (Commercial Auto prompts, schema); only import blocks conflicted and were resolved to policyextract imports. M2, M3a, M3b and M3c each equal their old tip plus exactly #171 (checked line by line). M3d library/core delta equals the old M4 port delta; 04d3694a moved to the M3d tip as cdef2e90 (reworded: no longer a port). The port commits 9d7507ef and 390fef59 are dropped; M4 gains c90f6c92 (Commercial Auto cache pins). M4 code is identical to the old 390fef59 (only comments differ, AST-checked). New tips: m2 b130c03e, m3a db5270bb, m3b 6b5483c3, m3c b0ca5fa9, m3d cdef2e90, m4 c90f6c92. Values: M3d CACHE_VERSION v_auto_fee159f3 -> v_auto_1b5ab935, Commercial Auto digest v_f6a8956e -> v_a9f37efc, Personal Auto v_4bd59324 and fingerprint 75db43f33b818935 unchanged; M4 unchanged from 390fef59 (v_auto_6d51e86f, v_a9f37efc, v_2de2e038, 67359b84c12432e1). Verified closure on 3.14 and 3.12: m2 3053, m3a 3165, m3b 3314, m3c 3369, m3d 4066, m4 4404 passed (36 skipped each); M4 e2e 106 and check_library_isolated OK on both. Old tips are kept as tags backup/lib-<milestone>-pre-rebase; the feat/extraction-library-* branches still point at the old commits (M2 is checked out in the main checkout). Pitfall: a worktree checked out before .gitattributes gained eol=lf for policyextract/resources/*.json keeps CRLF bytes and shifts the carrier hints digest and fingerprint; re-checkout the file. Pushed on the user's go-ahead (2026-12-08) as feat/extraction-library-m2..m4 and opened as stacked PRs #172 (M2, base main), #173 (M3a), #174 (M3b), #175 (M3c), #176 (M3d), #177 (M4); squash-merge in order and rebase each next PR onto main after the previous one merges. Nothing went to GitLab.
  Rationale: the stacked PRs need a base that already has #166 and #171, and each milestone must keep #171 so that merging the PRs in order never reverts it on main.
  Date/Author: 2026-12-08 / Claude.

## Outcomes & Retrospective

At the end of each milestone, record what merged (pull request link), which tests proved it, measured counts where relevant (never document values), and what remains.

Milestone 1 (2026-11-28, branch `feat/extraction-library-m1`, commits `2519b3e2` and `d416a1af`, not yet pushed). No production code changed. The parity oracle covers 21 replay cases. Each case freezes a result hash, one digest per provider request, and the usage dictionary. Measured against 29 behavior-changing mutations of the code this plan moves, it kills 26; the 3 survivors are equivalent mutants. Hashes are identical on Python 3.12 and 3.14, on Windows and Linux, and on CRLF and LF checkouts, under any hash seed and test order. The import boundary is guarded at runtime (fresh interpreter, `-P`, neutral working directory, completeness against the files on disk) and statically (AST scan at any depth), with negative probes for every check. Lessons: the first oracle looked thorough but froze only outputs. The review's mutation run was what showed that the provider requests and the usage dictionary were unguarded. Future milestones should run a mutation check before they trust an oracle. Remaining: push and pull request, on the maintainer's go-ahead.

## Context and Orientation

This section describes the repository before any work on this plan. A reader needs nothing else.

The repository is a FastAPI web application for an insurance agency. Insurance staff upload PDFs; the app extracts structured policy data, lets a reviewer correct it, saves it as versioned policy history, and generates certificates and notices. Python 3.12, virtual environment `.\.venv`, commands run from the repository root as `.\.venv\Scripts\python.exe -m ...`. Ruff (`ruff.toml`) is the only linter and formatter. GitHub Flow: one short-lived branch and pull request into `main` per milestone. Commits and pull requests carry no Co-Authored-By trailer and no "generated with" footer. Production runs on the company's own servers, deployed by the company IT team from a GitLab mirror. Nothing in this plan pushes there. Never paste policy numbers, VINs, names, addresses or raw provider responses into code, tests, docs or tickets; tests use synthetic values such as the VIN `1HGCM82633A004352`.

The extraction pipeline is the package `modules/extraction/` (about 10,900 lines). Its production entry point is `process_pdf` in `modules/extraction/entry.py`. That function opens a database session if none is given, builds a `UsageService` (database-backed cost accounting in `core/application/usage_service.py`), a `GeminiTransport` (the Gemini adapter in `modules/extraction/gemini_transport.py`) and an `ExtractionPipeline` (`modules/extraction/pipeline.py`), and calls `ExtractionPipeline.run`. A run does PDF preflight, a local result cache lookup, document upload to the provider, routing (deciding the product and document type from the user's choice, early-page text hints or a classifier call), one structured extraction call, JSON parsing and post-processing, assembly into a canonical payload with field evidence, deterministic validation, at most one targeted verification call, validation again, cache save and cleanup. The return value is a `PipelineReturn(data, usage, error)` dataclass defined in `modules/extraction/extraction_outcomes.py`, where `data` is a plain dictionary.

Terms used throughout. A product is a line of insurance, such as commercial auto. A product profile is the object that tells the pipeline how to handle one product: the `ExtractionProductProfile` protocol in `modules/extraction/product_profiles.py`, with hooks for response schema, prompt, routing hints, ontology constraints, validators, verification and evaluation requirements. Registered profiles live in the dictionary `_PROFILES` in that file; `registered_product_types()` returns its keys. Commercial Auto is the only full product module (`modules/extraction/products/commercial_auto/`: `schema.py`, `prompts.py`, `routing.py`, `ontology.py`, `validators.py`, `verification.py`, `profile.py`). Personal Auto is a generic placeholder `AutoProductProfile` with no validators. A document type is the kind of document (`declarations_page`, `renewal_declarations`, `certificate_of_insurance`, `memorandum`, `application`, `endorsement`, `quote`, `unknown`, all defined in `core/document_taxonomy.py`). A goal is the extraction shape a document type maps to (`full_policy`, `coi_summary`, `endorsement_summary`, or none for `quote`). A disposition is the system verdict, `PASS`, `REVIEW` or `BLOCK`, derived by `derive_system_review_disposition` in `modules/extraction/validation/result.py` from validation findings. Each finding has a severity and a reason code from the fixed registry `_CODE_ORDER` in that file; new codes must be added there or they are rejected. The coverage ontology is the registry of coverage codes and families and the per-product allowed families (`core/coverage_ontology.py`, `COVERAGE_REGISTRY` and `POLICY_TYPE_CONSTRAINTS`). The contract identity is the set of model names and version strings in `core/extraction_contract.py` (`gemini-3.1-flash-lite`, contract version `2026.09.30.1`, thinking level `minimal`, and a fingerprint that includes a digest of `data/carrier_hints.json`). The cache version is an MD5 over prompts, schemas and selected source files in `modules/extraction/cache_version.py`; changing it only rotates the local cache.

The neutral provider boundary already exists in `modules/extraction/provider.py`: `StructuredGenerationRequest` (model, prompt, response schema, optional document reference, thinking level, `request_type` such as `classification`, `correlation_id`, metadata), `StructuredGenerationResult` (text, `TokenUsage`, provider request id, model, latency), `OpaqueDocumentReference`, and the protocol `ExtractionProvider` with `generate_structured`, `upload_document`, `delete_document`, `retries_for` and `last_call_retries`. Gemini SDK types are confined to `gemini_transport.py`. That file also enforces the daily budget (`DEFAULT_DAILY_BUDGET` in `core/constants.py`) through `UsageService.reserve_usage`, `settle_usage` and `release_usage`, and reads the request timeout from `core/platform/config.py`.

These are the places where extraction depends on the application, and each one must be cut. `pipeline.py` imports `ExtractionRunService` (durable `ExtractionRun` rows), `UsageService`, `validate_pdf_page_count` and `DEFAULT_MAX_PDF_PAGES` (the 10-page cap in `core/application/pdf_upload.py`), `UnsupportedMediaError`, loguru's `logger` from `core/logger.py`, and `persist_event` from `core/telemetry.py`, and it catches Celery's `SoftTimeLimitExceeded`. `extraction_outcomes.py` passes a database session to every outcome function to persist events. `extraction_local_cache.py` reads `EXTRACTION_CACHE_DIR` and `EXTRACTION_CACHE_TTL_HOURS` from the environment. `document_routing.py` and `extraction_postprocess.py` import `is_unset_policy_type` from `core/application/policy_normalization.py`. `pdf_ops.py` and `entry.py` use the PDF sandbox in `core/platform/pdf_sandbox.py` and `core/platform/pdf_sandbox_child.py` (parsing in a child process with a deadline and, where the OS supports it, CPU and memory limits). That sandbox imports `core/application/errors.py` and `pdf_upload.py`. Assembly, normalization and validators import `core/coverage_ontology.py`, `core/coverage_normalization.py`, `core/coverage_extraction_vocabulary.py`, `core/policy_limits.py` (for `apply_derived_limit_display`), `core/extraction_canonical.py`, `core/display_format.py`, `core/collection_compare.py`, `core/premium_metadata.py` and the helpers `utils/vehicle_utils.py`, `utils/naic_utils.py`, `utils/policy_number_utils.py`, `utils/text_utils.py` and `utils/premium_audit.py`. The pure redaction helpers `short_hash`, `private_hash`, `error_summary`, `redact_value` and `redact_payload` sit in `core/telemetry.py` next to database-backed event writers.

Code outside the package uses extraction in these places: `core/extraction_service.py` (wraps `process_pdf`), `core/application/extraction_jobs.py` (job runner; imports `CLASSIFICATION_SCHEMA` and validation types), `core/application/extraction_review.py`, `core/application/policy_factory.py` and `core/application/policy_normalization.py` (coverage backfill, product profiles, validation types), `core/application/evaluation_corpus.py`, `core/coverage_ontology.py`, `worker/tasks.py` (`ExtractionCache`), `web/presenters/process_policies.py` and `process_policies_decision.py`, and `scripts/run_extraction_evaluation.py`. 98 test files import `modules.extraction`.

The evaluation harness is `modules/extraction/evaluation/` (`cli.py`, `contract.py`, `live_runner.py`, `m07_gate.py`, `privacy.py`, `report.py`), run with `.\.venv\Scripts\python.exe scripts\run_extraction_evaluation.py`. Without `ACCURACY_ALLOW_LIVE=1` it only checks fixture inventory. Fixtures are listed in `tests/accuracy_manifest.json` and promoted with `scripts/promote_evaluation_fixture.py`. The sanitized tier is reviewed, de-identified documents tracked in the repository. The private holdout tier is real documents kept outside the repository in the folder named by `EXTRACTION_PRIVATE_ACCURACY_ROOT`, never committed. Reports go to the ignored `artifacts/` folder and contain aggregate metrics only: field accuracy, critical-scalar accuracy, collection accuracy, coverage precision and recall, estimated cost and p95 latency.

An active, local-only plan, `docs/execplans/personal_auto_product_module.md`, turns Personal Auto into a full product module in four milestones: a pure move with frozen hashes, deterministic validators built from shared rules in a new `modules/extraction/validation/rules.py`, registry-driven cache version plus a product-contract test, and a measured baseline. It has not started. This plan's Milestone 7 depends on that work and absorbs it: if Personal Auto is still unstarted when Milestone 3b lands, do it inside `policyextract/products/personal_auto/` instead of `modules/extraction/products/personal_auto/`, following the same steps with library paths.

Continuous integration runs in `.github/workflows/`: `lint.yml` (Ruff on changed files), `extraction-quality.yml` (closure suite, browser suite, PostgreSQL migrations, provider-free evaluation readiness) and `image-smoke.yml` (Docker build). The Docker image sets `PYTHONPATH=/app` and copies the repository after installing `requirements.txt`.

## Plan of Work

The work is nine numbered milestones, plus the robustness Milestone 5b and the prototype Milestone 5c. Milestones 1 to 5 and 5b are engineering that only needs this repository and makes the app itself better; they can start now. Milestones 5c and 6 to 8 need reviewed documents and authorized provider runs from the maintainer. Milestone 9 needs the maintainer's legal and business decisions. Each milestone is one or more pull requests into `main`, each leaving the closure suite green.

### Milestone 1: freeze the oracles and guard the boundary

At the end of this milestone, nothing has moved, but three tests exist that make every later move safe: Personal Auto prompt and schema hashes next to the existing Commercial Auto ones, an end-to-end replay test with a frozen output hash, and an import-boundary test for a still-empty `policyextract` package.

Create `policyextract/__init__.py` containing only a module docstring ("Insurance document extraction library. Public API is defined in later milestones.") and `__version__ = "0.0.0"`. Create `policyextract/py.typed` (an empty marker file that tells type checkers the package ships type hints).

Create `tests/library/__init__.py` (empty) and `tests/library/test_import_boundary.py`. Its test `test_library_imports_without_application_modules` runs `sys.executable -P -c <script>` in a fresh interpreter, with a neutral working directory and the package location resolved by `importlib.util.find_spec` passed explicitly. (As built on 2026-11-28: the original wording used the repository root as the working directory, which would check the source tree instead of an installed wheel.) The script installs a `sys.meta_path` finder (an object Python consults before importing a module) whose `find_spec` raises `ImportError("forbidden import: <name>")` for any top-level name in `{"core", "modules", "web", "worker", "integrations", "utils", "scripts", "tests", "reporting", "sqlalchemy", "alembic", "fastapi", "celery", "loguru", "redis", "boto3", "fitz", "pymupdf"}`. A completeness check then compares the imported modules with the `.py` files on disk, and a static AST test in the same file scans every source file for imports at any depth. It then imports `policyextract` and walks every submodule with `pkgutil.walk_packages`, skipping `policyextract.providers.*` modules whose optional third-party dependency is missing, and imports each one. The test asserts exit code 0 and prints the forbidden name on failure. Write it so later milestones need no change to it.

Add Personal Auto parity hashes to `tests/test_product_profiles.py` exactly as step 1a of the Personal Auto plan describes: a constant `EXPECTED_PERSONAL_AUTO_PARITY_HASHES` and the test `test_personal_auto_request_contract_hashes_remain_frozen`, hashing `get_extract_all_prompt("__REGISTRY_PLACEHOLDER__", scoped_policy_type="personal_auto", unreliable_fields=["__UNRELIABLE_FIELD__"])`, the same call with `user_policy_type="personal_auto"` and `carrier_hints_suffix="__HINT__"`, `get_product_profile("personal_auto").response_schema("full_policy")` and `get_cached_registry_json("personal_auto")`, with the same `_sha256_text` and `_sha256_json` helpers the commercial test uses. Fill placeholders, run once, copy the observed values from the failure diff, run green. If the Personal Auto plan already added this test, skip this step.

Create the replay harness in `tests/library/support/`. `synthetic_pdf.py` defines `build_text_pdf(lines: list[str]) -> bytes`, which writes a minimal valid one-page PDF by hand: a catalog, a pages tree, one page with a `/Helvetica` Type1 font resource and a content stream with one `BT /F1 10 Tf 40 <y> Td (<escaped line>) Tj ET` per line, followed by a correct cross-reference table and trailer. Escape `(`, `)` and `\` in each line. Include a self-test asserting that `pypdf.PdfReader(io.BytesIO(pdf)).pages[0].extract_text()` contains every line. `replay_provider.py` defines `ReplayProvider`, implementing every method of `ExtractionProvider` from `modules/extraction/provider.py`. It is constructed with a mapping from `request_type` to a list of response texts. `generate_structured` pops the next text for the request's `request_type` (raising `AssertionError` naming the type if none is left), records the request in `self.requests`, and returns `StructuredGenerationResult(text=..., usage=TokenUsage(input_tokens=1000, output_tokens=200, total_tokens=1200), model=request.model, latency_ms=5)`. `upload_document` returns `OpaqueDocumentReference("replay-doc-1")`; `delete_document` appends to `self.deleted`; `retries_for` and `last_call_retries` return 0. Read `_EXTRACTION_DISPATCH` in `modules/extraction/extraction_invoke.py` and `TARGETED_VERIFICATION_REQUEST_TYPE` in `modules/extraction/products/commercial_auto/verification.py` to learn the exact `request_type` strings the pipeline uses; `document_routing.py` uses `classification`.

Create `tests/library/fixtures/replay/commercial_auto_dec.json`: a synthetic extraction response for a commercial auto declarations page, written by hand to match `COMMERCIAL_AUTO_FULL_POLICY_SCHEMA` (synthetic carrier "Example Mutual", policy number "CA-0000001", effective date 2026-01-01, expiration date 2027-01-01, named insured "Example Trucking LLC", one vehicle with VIN `1HGCM82633A004352`, three coverages: auto liability combined single limit 1,000,000, uninsured motorist bodily injury, physical damage comprehensive with a deductible). Add one more for a certificate (`coi_summary`) and one for Personal Auto. Add `tests/library/test_pipeline_replay.py`. For each fixture it builds a synthetic PDF whose lines make routing deterministic (for example "COMMERCIAL AUTO DECLARATIONS", "Example Mutual Insurance Company", "Policy Number CA-0000001") and passes `user_policy_type` and `user_document_type` so no classifier call is needed. It runs `ExtractionPipeline(session=mock_db_session, provider=ReplayProvider(...), usage_service=<a MagicMock with reserve_usage returning 1>)` with the `mock_db_session` fixture from `tests/conftest.py`, and `force_refresh=True` and a temporary `EXTRACTION_CACHE_DIR` set with `monkeypatch`, so the local cache is not read. It asserts that `data` is not None, `error` is None, the disposition is `PASS` for the clean fixture, and that the SHA-256 of `json.dumps(_strip_volatile(data), sort_keys=True, default=str)` equals a frozen constant. `_strip_volatile` removes every key, at any depth, whose name is in `{"correlation_id", "duration_ms", "latency_ms", "cache_version", "created_at", "started_at", "finished_at", "extraction_run_id", "timestamp"}`. Extend the set only when a run-to-run difference proves a field is volatile, and record that under Surprises & Discoveries. Run the test twice to confirm the hash is stable, then freeze it. Add one negative case: the same commercial fixture with the VIN changed to `INVALIDVIN`, asserting disposition `BLOCK` and reason code `INVALID_VIN`.

Commit the oracles alone first ("Freeze extraction parity oracles"), so later diffs can be checked against them. Run:

    .\.venv\Scripts\python.exe -m pytest tests/library tests/test_product_profiles.py -v
    .\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py

Acceptance: all new tests pass, the import-boundary test passes trivially (empty package), and the closure suite is unchanged. Open the pull request "Extraction library: parity oracles and import boundary".

### Milestone 2: move the insurance knowledge

At the end of this milestone, the provider-free knowledge every product needs lives in `policyextract/` and imports nothing from the application. The old modules are shims, and every frozen hash and the replay hash are unchanged.

Move these into the library, one commit per group, running the oracles after each commit.

Taxonomy and contract go to `policyextract/taxonomy.py` (from `core/document_taxonomy.py`) and `policyextract/contract.py` (from `core/extraction_contract.py`). In `contract.py`, replace the repository-root path to `data/carrier_hints.json` with a packaged resource: copy the file to `policyextract/resources/carrier_hints.json` and read it with `importlib.resources.files("policyextract.resources")`. Keep `static_carrier_hints_digest()` returning the digest of the hints actually in effect, so the fingerprint is unchanged when the bytes are unchanged. Add `LIBRARY_VERSION = __version__` but do not add it to the fingerprint until Milestone 4, because it would change the fingerprint now.

Ontology goes to `policyextract/ontology/`: `registry.py` (from `core/coverage_ontology.py`), `vocabulary.py` (from `core/coverage_extraction_vocabulary.py`), `normalization.py` (from `core/coverage_normalization.py`), `display.py` (from `core/display_format.py`) and `limits.py` (only the database-free part of `core/policy_limits.py`). That part is `apply_derived_limit_display`, `derive_policy_limit_display`, `resolve_limits_from_coverages`, `format_policy_limits`, `numeric_limit_amount`, `derive_limit_fields_for_diff`, their private helpers, and the `LimitSlot` and `PolicyLimitView` types. `coverages_to_dict_list`, `resolve_policy_limits`, `build_limit_field_diff_changes` and anything else that touches `coverage_to_dict` or ORM objects stay in `core/policy_limits.py`, which then imports the moved names from the library. The product ontology `modules/extraction/products/commercial_auto/ontology.py` moves to `policyextract/products/commercial_auto/ontology.py` in this milestone, because the registry imports it. Keep the rule that product ontology files import nothing.

The content model goes to `policyextract/model/`: `content.py` gets `CanonicalPolicyIdentity`, `CanonicalPolicyTerm`, `CanonicalNamedInsured`, `CanonicalPremium`, `CanonicalVehicle`, `CanonicalDriver`, `CanonicalCoverage`, `CanonicalAdditionalInterest` and `CanonicalPolicyContent` from `core/canonical_policy/contract.py`, with the helpers they need from `_support.py`. `from_payload.py` gets `content_from_normalized_payload` from `adapters.py`. `CanonicalPolicyDraft`, `CanonicalPolicySnapshot`, `SourceProvenance`, the tenant checks and every projection adapter stay in `core/canonical_policy/` and import the content types from the library. `core/collection_compare.py` and `core/premium_metadata.py` move to `policyextract/model/` only if `_support.py`'s content helpers need them; otherwise they stay.

Utilities go to `policyextract/_util/`: `vehicle.py` (`VIN_PATTERN`, `normalize_vin`, `refine_vehicle_type` and their helpers from `utils/vehicle_utils.py`), `naic.py` (`normalize_naic`, and `resolve_naic_number` with its carrier registry; see the batch C redo placement entry), `policy_number.py` and `text.py` (only what the moved code uses), and `premium_audit.py` (`audit_premium_vs_fleet`). Functions the app uses that the library does not need stay in `utils/`. The moved ones are re-exported from `utils/` so app call sites do not change.

Redaction goes to `policyextract/_redaction.py`: `short_hash`, `private_hash`, `error_summary`, `redact_value`, `redact_payload` and their private helpers from `core/telemetry.py`. `core/telemetry.py` re-exports them.

`modules/extraction/policy_types.py` (new) gets `is_unset_policy_type`, copied from `core/application/policy_normalization.py`. The app module imports it from there. It moves into the library with the pipeline in Milestone 3b.

For each moved module, the old file becomes a shim: a docstring "Compatibility re-export; the implementation lives in `policyextract.<path>`. Remove in Milestone 9 of the extraction library ExecPlan." (keep that sentence on one line; Milestone 9 finds the shims with grep), explicit imports of every public name, and the private names that tests or other modules reference (find them with `grep`). Watch for module-level state that must stay a single object. For example, `POLICY_TYPE_CONSTRAINTS["commercial_auto"] is COMMERCIAL_AUTO_CONSTRAINT` is asserted with `is`, and `lru_cache` functions must not be duplicated. A shim re-exports the same objects and never copies them. Update `_IMPORT_ISOLATION_SCRIPTS` in `tests/test_product_profiles.py` to import from both the shim path and the library path.

Update `modules/extraction/cache_version.py` so its hashed file list includes the moved files at their new paths. `CACHE_VERSION` changes, which only rotates the local cache.

Validation for each commit:

    .\.venv\Scripts\python.exe -m pytest tests/library tests/test_product_profiles.py tests/test_cache_version.py -v
    .\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py
    .\.venv\Scripts\python.exe -m ruff check <changed .py files>
    .\.venv\Scripts\python.exe -m ruff format --check <changed .py files>

Acceptance: the boundary test now covers `policyextract.taxonomy`, `policyextract.contract`, `policyextract.ontology.*`, `policyextract.model.*`, `policyextract._util.*` and `policyextract._redaction` and passes. Both product hash tests and the replay hash are unchanged from Milestone 1. The closure suite has the same pass count. Pull request: "Extraction library: move insurance knowledge (pure move)".

### Milestone 3a: host hooks, configuration, errors, logging and the PDF sandbox

At the end of this milestone, the library has the seams the pipeline needs to run without the app: hook protocols, a configuration object, its own exceptions, stdlib logging and the PDF sandbox. The pipeline has not moved yet; it calls the new seams through app-side implementations, with identical behavior.

Create `policyextract/hooks.py` with three protocols and their defaults; exact signatures are under Interfaces and Dependencies. `UsageMeter` has `reserve(*, model, request_type, correlation_id) -> object | None` (None means the budget is exhausted and nothing is sent), `settle(reservation, *, model, usage, request_type, correlation_id, status)` and `release(reservation)`. `UnlimitedUsageMeter` reserves always and records nothing, and `InMemoryBudgetMeter(daily_limit_usd, cost_per_call_usd)` is a simple per-process guard. `RunObserver` has `run_started(info) -> object`, `step(run, name, metadata)`, `event(run, name, *, status, level, duration_ms, metadata, message)`, `run_finished(run, summary)` and `run_failed(run, error_class, summary)`, plus `NullObserver`. `ResultCache` has `get(key) -> dict | None` and `put(key, value)`, plus `FileResultCache(directory, ttl_hours=24.0)` moved from `modules/extraction/extraction_local_cache.py`. The class keeps `filelock`, but takes its directory and TTL only as arguments; the environment variables are read by the app.

Create `policyextract/config.py` with a frozen dataclass `ExtractorConfig`: `max_pages: int = 10`, `max_file_bytes: int = 25 * 1024 * 1024`, `pdf_sandbox_timeout_seconds`, `pdf_sandbox_max_memory_mb` (default values copied from `core/platform/pdf_sandbox.py`), `request_timeout_seconds` (default copied from `core/platform/config.py`), `max_output_tokens` (from `core/constants.py`), `carrier_hints_path: str | None = None`, `allow_unevaluated_routes: bool = False` (used in Milestone 5), and `reraise: tuple[type[BaseException], ...] = ()`. The last one replaces the Celery import: `_best_effort` in the pipeline re-raises any exception that is an instance of a type in `reraise`, and the app passes `(SoftTimeLimitExceeded,)`. The library never reads environment variables.

Create `policyextract/errors.py`: `ExtractionError` (base), `UnsupportedMediaError`, `PageLimitExceeded`, `UnsafePdfError`, `ProviderBudgetExceeded`, `ProviderError`. In the app, make `core/application/errors.py`'s `UnsupportedMediaError` a subclass of the library's, so existing `except` clauses keep catching it.

Create `policyextract/_logging.py` with `logger = logging.getLogger("policyextract")`. In `core/logger.py`, add an intercept handler (a `logging.Handler` subclass whose `emit` forwards the record to loguru with the right level and depth) attached to the `policyextract` logger, with `propagate = False`, so library log lines still reach the app's sinks with the same format.

Move `core/platform/pdf_sandbox.py` and `pdf_sandbox_child.py` to `policyextract/pdf/sandbox.py` and `policyextract/pdf/_sandbox_child.py`. The child must be started with `sys.executable -m policyextract.pdf._sandbox_child`, or by file path, so it works from an installed wheel. Replace its imports of `core.application.errors` and `pdf_upload` with library errors and `ExtractorConfig` values. Keep `core/platform/pdf_sandbox.py` as a shim that reads the existing environment variables and calls the library with them. Move `modules/extraction/pdf_ops.py` to `policyextract/pdf/ops.py`. The provider definitions (`modules/extraction/provider.py` to `policyextract/providers/base.py`) and the application hooks (`modules/extraction/host_hooks.py`, plus `modules/extraction/host_config.py`) moved forward from Milestone 3b into this milestone; see the Decision Log.

Acceptance: the replay hash is unchanged. `tests/library/test_hooks.py` covers each default (the in-memory budget refuses the call after the limit; `FileResultCache` round-trips and expires). The existing sandbox tests pass through the shim. The boundary test passes.

### Milestone 3b: move the pipeline and product modules

At the end of this milestone, `policyextract/` contains the whole provider-neutral pipeline and runs with only hooks and a provider object. `modules/extraction/` keeps `entry.py`, a new `host_hooks.py`, the Gemini adapter (until 3c), the evaluation harness (until Milestone 5) and shims.

Move these, keeping relative imports intact: `provider.py` to `policyextract/providers/base.py`; `document_routing.py` to `policyextract/routing.py`; `prompts.py`, `schemas.py`, `coverage_registry_minify.py`, `extraction_hints.py` and `knowledge_base.py` to `policyextract/prompting/`; `extraction_invoke.py`, `extraction_response.py`, `extraction_postprocess.py`, `extraction_assembly.py`, `extraction_evidence.py`, `coverage_backfill.py`, `coverage_text_candidates.py`, `coverage_signal_audit.py`, `gl_flat_limits.py`, `memo_*.py`, `legacy_repairs.py`, `strategy.py` and `extraction_types.py` to `policyextract/pipeline/`; `validation/` to `policyextract/validation/`; `product_profiles.py` to `policyextract/products/registry.py`; the rest of `products/commercial_auto/` to `policyextract/products/commercial_auto/`; `cache_version.py`, `extraction_contract.py` and `extraction_outcomes.py` to `policyextract/pipeline/`; and `pipeline.py` to `policyextract/pipeline/runner.py`. `CarrierKnowledgeBase` takes its path from `ExtractorConfig.carrier_hints_path` and falls back to the packaged resource.

Then cut the app dependencies inside the moved runner. The constructor becomes `ExtractionPipeline(provider, *, usage_meter, observer, cache, config)`. Every `self.session`, `ExtractionRunService` and `persist_event` call becomes an `observer` call with the same event name, status, level, duration and metadata. Every outcome function in `extraction_outcomes.py` takes `observer` instead of `session`. `_rollback_lifecycle_session` becomes part of the app observer's `run_failed`. `UsageService` usage becomes `usage_meter`. `validate_pdf_page_count` becomes a check against `config.max_pages` that raises `PageLimitExceeded`. `ExtractionCache()` becomes `self.cache`, skipped when it is None. `logger` becomes the stdlib library logger. Keep every `status_callback` message string exactly as it is, leading spaces included, because the app shows them.

Create `modules/extraction/host_hooks.py` with the app implementations. `DatabaseRunObserver(session)` wraps `ExtractionRunService` and `persist_event` and reproduces today's write order. `DatabaseUsageMeter(usage_service, session_factory)` wraps `reserve_usage`, `settle_usage` and `release_usage` with `DEFAULT_DAILY_BUDGET`. `app_result_cache()` returns `FileResultCache(os.environ.get("EXTRACTION_CACHE_DIR") or <today's default>, ttl_hours=cache_ttl_hours())`. `app_extractor_config()` builds `ExtractorConfig` from today's environment variables and constants with `reraise=(SoftTimeLimitExceeded,)` when Celery is importable. Rewrite `modules/extraction/entry.py`'s `process_pdf` to compose these with the library runner. Its signature and return type stay the same. Turn every moved module path under `modules/extraction/` into a shim. `worker/tasks.py` keeps importing `ExtractionCache` from the shim, which now aliases a thin subclass of `FileResultCache` that reads the environment.

Existing tests patch names by string path, for example `patch("modules.extraction.pipeline.ExtractionCache", ...)`. `unittest.mock.patch` replaces the name in the module it is given. After a move, the code looks the name up in its new module, so patching the shim silently stops affecting it, and the test may still pass for the wrong reason. In the same commit as each move, retarget every string patch path to the module where the calling code now lives (for the runner, `policyextract.pipeline.runner.<name>`). On 2026-11-27 the files with such string targets on code this plan moves were `tests/test_extraction_assembly.py`, `tests/test_extraction_local_cache.py`, `tests/test_extraction_strategy.py`, `tests/test_extraction_validation_pipeline.py`, `tests/test_gemini_transport.py`, `tests/test_pdf_sandbox.py`, `tests/test_pipeline_parse_error.py`, `tests/test_policy_search.py` and `tests/test_targeted_verification.py`. Re-run the search before each move, because new tests may have appeared:

    git grep -lE '[''"](modules\.extraction|core\.(coverage_|policy_limits|document_taxonomy|extraction_contract|canonical_policy|telemetry|platform\.pdf_sandbox)|utils\.)[a-z_.]*\.[A-Za-z_]+[''"]' -- tests

(That is PowerShell quoting: inside a single-quoted string, `''` is one literal single quote.)

The same rule applies to the Milestone 2 moves (for example a test patching `core.coverage_ontology.<name>`). Do not change any assertion. If a retargeted test fails, the move changed behavior; fix the move, not the test.

Acceptance: the replay hash and all product hashes are unchanged. The closure suite has the same pass count. The boundary test now walks the whole `policyextract` package (except the Gemini provider, which does not exist yet) and passes. A grep over `policyextract/` for `session` finds no database session use. A local dev-server upload of a synthetic or permitted declarations page with Force refresh shows the same fields and disposition as before. Pull request: "Extraction library: pipeline behind host hooks (pure move)".

As built (2026-12-02), where the text above was wrong against the code:

- "Move these ...: `provider.py` to `policyextract/providers/base.py`" and "Create `modules/extraction/host_hooks.py` with the app implementations": both already done in Milestone 3a (see its Decision Log entry); 3b only wired `DatabaseRunObserver(session, reraise=config.reraise)` and `DatabaseUsageMeter(usage_service)` into the application subclass.
- "`product_profiles.py` to `policyextract/products/registry.py`" -> `policyextract/products/product_profiles.py`.
- "`cache_version.py`, `extraction_contract.py` and `extraction_outcomes.py` to `policyextract/pipeline/`" -> `extraction_contract.py` already lives at `policyextract/contract.py` since Milestone 2 and was not moved again.
- Also moved, not listed: `policy_types.py`, `memo_text.py`, `memo_cargo_reefer.py`, `memo_physical_damage.py` (covered by `memo_*.py`), the VIN binding to `policyextract/pipeline/canonical.py`, `new_correlation_id` to `policyextract/_util/ids.py`, `extraction_result_cache_scope` plus the new `result_cache_key` to `policyextract/pipeline/cache_keys.py`.
- "The constructor becomes `ExtractionPipeline(provider, *, usage_meter, observer, cache, config)`" -> all four keywords are optional with library defaults; `run()` takes `actor_ref`.
- "`validate_pdf_page_count` becomes a check against `config.max_pages` that raises `PageLimitExceeded`" -> the runner calls `policyextract.pdf.sandbox.validate_page_count(page_count, max_pages=self._config.max_pages)`; the default library PDF reader does not yet pass the config limits to the sandbox (deferred to Milestone 4, see above).
- "`app_result_cache()` returns `FileResultCache(...)`" and "`worker/tasks.py` keeps importing `ExtractionCache` from the shim, which now aliases a thin subclass of `FileResultCache`" -> no `app_result_cache()`; `ExtractionCache` stays the application's wrapper around `FileResultCache` (as built in 3a) and the subclass reaches it through the cache seams.
- "Rewrite `modules/extraction/entry.py`'s `process_pdf` to compose these with the library runner" -> not done; the composition lives in the partial shim `modules/extraction/pipeline.py` (see above).
- "`CarrierKnowledgeBase` takes its path from `ExtractorConfig.carrier_hints_path` and falls back to the packaged resource" -> as built, and it never writes; `data/carrier_hints.json` stays until the maintainer decides (see above).
- Acceptance "The closure suite has the same pass count" -> the same tests pass and none was removed; the count grew by 149 new 3b tests (3137 -> 3286 passed, 36 skipped). "The boundary test now walks the whole `policyextract` package (except the Gemini provider ...)" -> it walks all 76 modules; nothing is excluded or skipped.

### Milestone 3c: the Gemini adapter becomes a library provider

Move `modules/extraction/gemini_transport.py` to `policyextract/providers/gemini.py` as `GeminiProvider`. Its constructor takes `api_key: str`, `usage_meter: UsageMeter`, `request_timeout_seconds: float` and `max_output_tokens: int`, and optionally a pre-built `genai.Client`, which tests use to inject a fake. Remove its imports of `UsageService`, `core.database`, `core.constants`, `core.platform.config` and `core.telemetry`. Budget refusal raises `ProviderBudgetExceeded` after the meter returns None, with the same status strings and events today's code emits (events go through an optional `observer` argument). Guard the per-correlation retry counters with a `threading.Lock`, so one `GeminiProvider` can be shared across threads, and add `tests/library/test_gemini_provider.py` with a fake client covering retry counting from eight threads, budget refusal (no SDK call made), timeout propagation and document cleanup. `google-genai` becomes an optional dependency (extra `gemini`). `policyextract/providers/__init__.py` must not import `gemini.py`.

`modules/extraction/gemini_transport.py` becomes a shim whose `GeminiTransport(api_key, usage_service, session_factory)` builds a `GeminiProvider` with a `DatabaseUsageMeter`, so `entry.py` and the tests keep working.

Acceptance: replay and hash tests unchanged; the new provider tests pass; the boundary test passes with `policyextract.providers.gemini` included (its only third-party import is `google.genai`). Pull request: "Extraction library: Gemini provider".

As built (2026-12-02), with the reasons in the Milestone 3c Decision Log entries:

Move `modules/extraction/gemini_transport.py` to `policyextract/providers/gemini.py` as `GeminiProvider(api_key=None, *, usage_meter=None, request_timeout_seconds=120, max_output_tokens=32768, client=None, daily_budget_usd=None)`; `api_key` is required unless a pre-built `genai.Client` (tests inject a fake) is passed, and a timeout that is not finite or rounds to 0 ms raises ValueError. Its imports of `UsageService`, `core.database`, `core.constants`, `core.platform.config` and `core.telemetry` are gone. Budget refusal raises `GeminiTransportError`, a `ProviderBudgetExceeded`, after the meter returns None, with the same status strings and events; the meter's optional `refused()` writes the budget_blocked row. There is no `observer` argument: retry telemetry goes through the overridable `_record_telemetry` (a library no-op) and the log lines through `policyextract._logging`. The per-correlation retry totals are under a `threading.Lock`, `last_call_retries()` is per thread, and the SDK's pydantic types are built once per process, so one provider can be shared across threads from its first call. `tests/library/test_gemini_provider.py` (35 tests) uses a fake client and covers retry counting from eight threads, forced interleaving, fresh-process sharing, budget refusal (no SDK call, with and without `refused()`), timeout propagation and validation, and document cleanup. `google-genai` is the optional `gemini` extra, declared in Milestone 4's packaging; until then the import is guarded and raises ModuleNotFoundError naming the extra. `policyextract/providers/__init__.py` does not import `gemini.py`.

The shim also reads `GEMINI_REQUEST_TIMEOUT_SECONDS`, `GEMINI_MAX_OUTPUT_TOKENS` and the daily budget amount, writes the app_events retry row, and re-exports `GeminiTransportError`, `SYSTEM_INSTRUCTION` and `new_correlation_id`; it carries the Milestone 9 marker.

Acceptance "replay and hash tests unchanged" -> held, plus the pre-move Gemini row oracle. "The boundary test passes with policyextract.providers.gemini included" -> the guarded walk imports it (no skip), a static test checks `google.genai` is its only third-party import, and a fresh interpreter with google blocked imports the rest of the library. The closure count grew by 55 new tests (3286 -> 3341 passing).

### Milestone 3d: product modules and coverage catalog

At the end of this milestone, each insurance product is a self-contained package with its own coverage types, schema, prompts, routing hints, validators and version. Shared coverage families are defined once. Changing or adding one product provably cannot change another product's behavior, and each product can be tested and measured on its own.

The milestone comes after the pure moves (Milestones 2 and 3b), so the code it restructures already lives in `policyextract/`. It comes before the Milestone 4 API freeze, so no consumer depends on the old layout. Milestone 3c, the Gemini adapter move, is independent and may land before or after it.

The milestone has four phases. The design is not settled, so the first phase is an investigation, and nothing is migrated until a prototype proves the design on the two auto products.

#### Phase 1: investigation and design note

Start by asking the maintainer where they have put their resources on product and coverage design. The suggested location is the gitignored `work/product-design/`. Read everything there first.

Then research how lines of business and coverages are modeled, from primary sources:

- the NAIC Property and Casualty Product Coding Matrix and the NAIC Annual Statement lines of business, a public taxonomy of product types;
- ISO (Verisk) coverage parts and forms, for example the commercial auto, general liability and commercial property coverage forms, as a vocabulary of coverage parts and limit structures;
- ACORD's data model, as concepts only. ACORD licensing forbids embedding its forms, layouts, XML schemas or code lists, so none of them may enter the repository;
- open insurance data models (for example openIDL/openIDS), if their licenses allow use;
- how mature extraction projects structure product or template plugins (Docling's format-to-pipeline options, invoice2data templates, GROBID's cascade of shared field models). The 2026-11-28 survey notes in `docs/execplans/extraction_library_survey_2026-11.md` already summarize these.

Inventory the current state, with counts and names only:

- every entry of `COVERAGE_REGISTRY` and `POLICY_TYPE_CONSTRAINTS` (today in `core/coverage_ontology.py`, in `policyextract/ontology/` after Milestone 2), grouped by family and product;
- `core/coverage_extraction_vocabulary.py` (aliases and text patterns per code);
- the classifier's product enum in `CLASSIFICATION_SCHEMA`, which knows eight policy types while only two have profiles;
- every product-specific branch in shared code. The known ones:
  - `apply_auto_liability_rules` in `extraction_assembly.py`;
  - `_AUTO_POLICY_TYPES` in `legacy_repairs.py`;
  - the auto-family sets in `coverage_text_candidates.py`, `extraction_response.py` and `coverage_extraction_vocabulary.py`;
  - the `is_personal_auto` branches in `prompts.py`;
  - the `personal_auto` branch in `build_complete_policy_schema`;
  - the product literals in `document_routing.py`;
  - the hand-listed product files in `cache_version.py`.

  Find the rest with `git grep -nE "personal_auto|commercial_auto|general_liability|motor_truck_cargo" -- policyextract modules core`.

Looking at production data, for example which coverage codes and product types actually occur, needs the maintainer's explicit go-ahead, and reports counts only.

Write the findings as a local design note, `docs/execplans/extraction_product_design.md`. It covers:

- the options considered;
- how each maps the inventory and the external taxonomies;
- the recommendation;
- open questions for the maintainer.

The questions that note must answer:

- What is a product (a NAIC line, a carrier program, or a document family)?
- How are coverages that appear under several products handled? Uninsured motorist, for example, appears on personal and commercial auto, and liability on many products.
- How do product, document type and document goal combine?
- How are a coverage code and a product versioned?
- How are today's codes migrated without changing any extraction result?

Stop and review the note with the maintainer before Phase 2.

#### Phase 2: prototype on the two auto products

The target design below is the starting proposal. The design note may change it, and any change is recorded in the Decision Log.

- **One package per product:** `policyextract/products/<product>/`, with:
  - `coverages.py`: the product's coverage definitions, or references to shared ones;
  - `schema.py`, `prompts.py`, `routing.py`, `validators.py`, an optional `verification.py`, and `profile.py`;
  - a `VERSION` file holding the module's own version string.
- **Shared families, defined once:** in `policyextract/coverages/shared/`, one module per family (for example `auto.py`, `liability.py`, `property.py`). Products reference these definitions and never copy them.
- **What a coverage definition carries:** code, family, display name, limit structure (for example combined single limit, split per-person and per-accident, aggregate, deductible-only), aliases, and text patterns for local candidates. It is a frozen dataclass. Each definition lives in exactly one place.
- **A derived global registry:** `COVERAGE_REGISTRY` and `POLICY_TYPE_CONSTRAINTS` become views built from the registered modules. The library fails to import, with a clear error naming both modules, if two modules define the same code differently.
- **No product names in shared code.** Product-specific branches move out of shared code into product hooks: the auto liability rules, the legacy repairs, the text candidates, the response repairs and the vocabulary. A test fails if any file outside `policyextract/products/` and `policyextract/coverages/` names a registered product.
- **No cross-product imports.** Product modules may import shared coverages and library utilities, but never another product. This is enforced statically with the AST helpers in `tests/library/test_import_boundary.py`, with a negative probe.
- **Explicit registration:** a product module is enabled only when listed in the registry. A new product starts disabled, and a product without validators cannot register, because otherwise every result would `PASS`.

Build only enough of this to prove it on Commercial Auto and Personal Auto. Then prove four properties with tests:

1. **Isolation.** Changing one product leaves every other product's replay hashes and request digests unchanged. The test edits a Personal Auto prompt in memory and asserts that every Commercial Auto frozen value still matches, then does the same the other way round.
2. **Per-product oracles.** Each product has its own replay cases and request-contract hashes. These are the Milestone 1 cases, grouped by product.
3. **A registry contract test.** For every registered product it checks that every hook exists, that the schema compiles, that `coverages.py` codes resolve, that the validators exist, that every extractable document type resolves, and that the `VERSION` file parses.
4. **Per-product evaluation.** `scripts/run_extraction_evaluation.py --product <name>` runs only that product's fixtures against its own baseline file, `tests/accuracy_baselines/<product>.json`, and reports that product's metrics, including PASS precision and review rate from Milestone 5.

Every result also records the product module's `VERSION`. The local result cache key includes the product and its module version, so changing one product invalidates only that product's cache entries.

Promotion criteria: all four properties hold, and the Milestone 1 frozen values are unchanged, apart from added fields such as the product module version, each recorded with a reason. If the prototype shows the design does not work, revise the design note and repeat Phase 2.

As built (2026-12-02): Phase 2 was built on 2026-12-02 (local branch feat/extraction-library-m3d) following design note section 4 (option C), which changes the starting proposal below as recorded in the Decision Log: the shared families live in `policyextract/catalog/families/` (types in `catalog/types.py`, shapes in `catalog/shapes.py`, `CATALOG_VERSION` in `catalog/__init__.py`); `policyextract/registry/` builds a `ProductRegistry` from the catalog and the manifests and generates today's structures in `registry/legacy_views.py`; each product package has `manifest.py` (a frozen `ProductManifest`, pure data with hook reference strings) instead of `coverages.py`, plus `VERSION`. Personal Auto has `manifest.py`, `schema.py`, `prompts.py`, `profile.py`, `validators.py` and `VERSION`; Commercial Auto gained `manifest.py` and `VERSION`; `products/legacy_stubs/` holds the manifests of the six types without a profile. `routing.py` per product, `capabilities.py`, `registry/diff.py`, the unmapped path and the "no product names in shared code" test are Phase 3 or 4.

Corrections inside the Phase 2 text:

- "The library fails to import, with a clear error naming both modules, if two modules define the same code differently": as built, `RegistryConflictError` is raised by `build_registry`, which `default_registry()` runs at import, so the library fails to import. A code defined twice identically is also refused.
- "No product names in shared code ... A test fails if any file outside ...": not built in Phase 2 (Phase 3); shared code still names commercial_auto in `ontology/registry.py` and the "auto" line id in `legacy_views.py`.
- "No cross-product imports ... enforced statically": built as `tests/products/test_product_boundaries.py` with negative probes.
- Property 3: the contract test is `tests/products/test_registry_contract.py`; it checks manifest codes (not `coverages.py`) against the catalog.
- Property 4: "reports that product's metrics, including PASS precision and review rate from Milestone 5": as built, product runs report readiness, the cohort (product, product_version, catalog_version) and baseline_status; the Milestone 5 metrics come with Milestone 5. Personal Auto has no baseline file yet.
- "The local result cache key includes the product and its module version, so changing one product invalidates only that product's cache entries": as built, the key is unchanged and the entry carries the product module identity, checked on read. Only VERSION bumps and manifest changes outside the views are per product; product file edits still rotate the shared CACHE_VERSION until the maintainer decides (section G).
- Promotion criteria: met with the added `product_module` field (35 replay hashes refrozen for it) and the one announced CACHE_VERSION bump v_auto_7718afe2 -> v_auto_73024668.

Phase 3 text additions (to carry the Phase 2 findings):

- Move the product inputs out of the shared CACHE_VERSION file lists if the maintainer approves (G1).
- Give the unconstrained policy types an explicit vocabulary rule instead of "allowed while nobody lists it" (G2).
- Replace `reuse={"commercial_auto": ...}` and the CA import in `ontology/registry.py`, and the stubs' use of the CA schema and CA-flavoured default prompt spec, with capability flags (schema_family).
- Exempt family values such as general_liability from the "no product names" rule.

Open questions for the maintainer before Phase 3:

1. (Answered 2026-12-02: move to the product digest in Phase 3; see the Decision Log.) Cache invalidation scope: move each product's inputs (files, prompt, schema, views) out of the shared CACHE_VERSION into the product digest, which replaces the pinned file lists in tests/test_cache_version.py and rotates CACHE_VERSION once more, or keep the Phase 2 scope (a product file edit invalidates every product's cache).
2. (Answered 2026-12-02: explicit stub listing in Phase 3; see the Decision Log.) Unconstrained policy types: give bop, commercial_package, motor_truck_cargo, umbrella and unknown an explicit vocabulary rule (for example a stub manifest listing), or keep "allowed while no product lists it".
3. (2026-12-02: decided as a retarget; see the Decision Log.) Confirm that the test_moved_knowledge lazy-import expectation moved to the PA profile module (and dropping "policyextract.validation" with the removed fallback) is a retarget for moved code, not a weakened test. Optionally add the two new lazy imports of schemas.py to that expected set.
4. (2026-12-02: decided: explicit fallback in Phase 3; see the Decision Log.) Write and read sides of the cache identity: a write that falls back to ctx.policy_type when the result lacks classification.policy_type sees the run's classification while the read side sees "unknown"; today every assembled result carries classification.policy_type. Accept, or make the read side's fallback explicit.
5. (2026-12-02: answered: per-product cohort fingerprint in Phase 3, the rest with Milestone 5; see the Decision Log.) Per-product evaluation requirements: per-product required counts, critical fields and fixture tier (the note's evaluation.py), and a per-product cohort fingerprint so one product's new fixture does not trip another's M07 gate. Personal Auto needs reviewed fixtures and a measured baseline.
6. (2026-12-02: answered: keep the lines; retire the shared baseline at the first CA refresh; see the Decision Log.) Keep or drop the doc lines of e7b75910 (AGENTS.md, docs/EXTRACTION.md), and whether tests/accuracy_baseline.json stays as the default or is retired in favour of the per-product files.
7. (2026-12-02: decided: static test only; see the Decision Log.) Whether cross-product imports should also be refused by the registry or the scaffold at build time, not only by the static test.
8. (2026-12-02: answered: Milestone 4; see the Decision Log.) Whether extraction_contract_fingerprint() should include CATALOG_VERSION and the product versions (note 4.6); it would change 75db43f33b818935.
9. Still open from the design note: 2 (shape-variant merges), 3 (GL and cargo as separate lines), 4 (package products), 6 (canonical and DB scope), 7 (clause kinds), 8 (product order for Milestone 7), 10 (MED_PAY split).
10. The live dev-server upload check (Force refresh, a real Gemini call) was not run; it needs the maintainer's authorization.

#### Phase 3: migrate the auto products

- **Commercial Auto.** Migrate it fully into the proven layout.
- **Personal Auto.** Build it as the first product under the new design, following the folded plan `docs/execplans/personal_auto_product_module.md`, with library paths and the new layout:
  - a pure move with frozen hashes;
  - deterministic validators from shared rules, so an invalid VIN is no longer reported as `PASS`;
  - registry-driven cache and routing.

  That plan's measured baseline stays blocked on reviewed documents.
- **The classifier enum.** It stays as it is. Products the classifier knows but the registry does not still route conservatively, as today.

As built (2026-12-03): Phase 3 changed no extraction behaviour (replays, rows, parity hashes, snapshot, fingerprint and carrier digest unchanged). Commercial Auto and Personal Auto are fully in their packages: each owns its manifest (with capability flags), schema, prompts, profile, validators (composed from validation/rules.py), routing data (CA routing.py; PA routing_hints.py), and its cache digest covers the whole package. The legacy stubs own their vocabulary listing, scope blocks and text hints. Shared code asks capabilities (registry/capabilities.py) and schema_family instead of product names, and tests/products/test_shared_code_names.py enforces that with a pinned allowlist. "Deterministic validators from shared rules, so an invalid VIN is no longer reported as PASS": the PA validator already did this from PR #164; Phase 3 recomposed both validators from shared rules with identical findings (frozen matrix). "Registry-driven cache and routing": per-product cache scope (G1) with three named shared couplings, produced_by for results scoped to one product and read as another, and routing hints declared in the product packages. Not done (by decision, design note step 7 / Phase 4 / Milestone 4): unmapped path, fail-closed stubs, typed terms, declared REASON_CODES stored in the payload, the scaffold and docs recipe, contract fingerprint with versions.
Correction to the Phase 2 "Corrections" bullet on "No product names in shared code": now built in Phase 3 (see above); the Phase 4 progress line should drop "the shared-code product-name test".
Correction to the Phase 2 bullet on the cache key: product file edits no longer rotate the shared CACHE_VERSION except through the three named shared couplings.

Open questions for the maintainer before Phase 4:

1. produced_by (fa0276c6) adds a nested result key on runs routed to product A and classified as B with no user selection; accept it, or prefer treating such runs as misses / accepting the gap? On a fresh run those results are still validated with A's profile but a cache hit validates with B's (pre-existing).
2. policyextract/validation/personal_auto.py stays a marker-less re-export because the PA profile imports it and PA's digest hashes it; repoint the profile to .validators and drop external_hash_files (changing the test_moved_knowledge expectation and the name allowlist) so it becomes a removable shim?
3. Stored-reason text matching: the first-match reading of rejected_coverages text, the PYTHONHASHSEED-dependent key order in "Forbidden limit keys" messages, and CA verification.py's own substring check are kept verbatim; confirm they wait for design note step 7 (stored reason codes, sorted key sets, contract bump).
4. Re-measure the Commercial Auto baseline in an authorized live run (cohort fingerprint mismatch b92c505194b64898 vs recorded 67178f5926b73a80), and authorize the live dev-server upload check.
5. pdf/ops.py (text extraction feeding routing hints) is not in the shared hashed files (pre-existing); hash it or accept?
6. Optional: shared prompts.py imports legacy_stubs.prompts directly; route stub scope blocks through product_profiles like the hints?
7. Design note open questions 2, 3, 4, 6, 7, 8 and 10 remain open (transcribed verbatim, no code meaning changed).

Minor items still open after Phase 3 (comment or test-only; none changes behaviour):

- tests/catalog/test_registry_parity.py lines 57-58 still say the probe freezes the "default-allow path"; it now freezes the fallback to the unknown listing (same output).
- policyextract/registry/legacy_views.py build_unconstrained_vocabulary_codes docstring says "in manifest order" but returns frozensets.
- policyextract/products/legacy_stubs/manifest.py: the _UNSCOPED_VOCABULARY comment sits above _SCHEMA_FAMILY (product file, volatile digest only).
- Mutant survivor M3 (dropping the __pycache__ exclusion in _is_package_file) still survives: the derived-list fixture puts only .pyc files in __pycache__.
- _product_manifest_fingerprint falls back only on OSError/ValueError (a non-dict fixture row raises AttributeError, as manifest_readiness does).
- No test freezes the policy-text hint phrases themselves (pre-existing; optional SHA-256 of policy_text_hints_json()).
- _product_hash_files hashes untracked files in a product package (editor backups change the local digest only).
- Pre-existing ruff findings in modules/extraction/evaluation/__init__.py and privacy.py (untouched files).

#### Phase 4: the recipe for adding a product

- **Scaffold.** Add `scripts/new_product.py <product>`. It creates the package from a template: every file listed above, `VERSION` at `0.1.0`, a disabled registration, a skeleton validator module with one failing placeholder test, and an empty replay-case list.
- **Documentation.** Add "Adding a product module" to `docs/EXTRACTION.md`, covering the scaffold, enabling the product, adding coverages (shared or product-owned), writing validators, freezing hashes, and per-product evaluation.

Milestone 7 then adds products one at a time with this recipe.

Acceptance:

- the isolation, contract and shared-code-name tests pass;
- `run_extraction_evaluation.py --product commercial_auto` and `--product personal_auto` each run provider-free readiness against their own baseline files;
- `scripts/new_product.py example_product` creates a package that imports, stays disabled, and changes no other product's frozen values. Delete it afterwards;
- the closure suite is green on Python 3.12 and 3.14, and the app's results are unchanged except for the recorded, intended additions.

As built (2026-12-03): Phase 4 changed no extraction or library behaviour (one docstring in policyextract/registry/legacy_views.py, which is not hashed). scripts/new_product.py scaffolds a disabled product: 11 files, VERSION 0.1.0, a manifest that admits no coverage, a skeleton validator that always gives REVIEW (VALIDATORS_NOT_WRITTEN) with one placeholder test that fails until it is replaced, an empty replay-case list (tests/products/<id>/replay_cases.py). "A disabled registration" is built as "not listed": nothing lists or imports the package until default_manifest_sources() and product_profiles.py name it; no 'disabled' manifest status exists. The product contract (tests/products/package_contract.py, run by tests/products/test_registry_contract.py) covers every package directory under policyextract/products/ in one of three states and checks a disabled package's would-be registry; the boundary, shared-code-name and reason-text tests derive the packages from the directory. docs/EXTRACTION.md "Adding a product module" has ten steps plus Versioning and names every pin that scaffolding (4) and enabling (step 7.4) fail. A fresh scaffold fails exactly four tests until the change that adds it updates them (the placeholder and three pinned package/inventory tests), by design.
Corrections:
- The Phase 4 progress line drops "the shared-code product-name test" (built in Phase 3), as the Phase 3 correction said.
- The ExecPlan's "every file listed above" for the scaffold: no verification.py (targeted verification is optional and off by default); routing data in routing.py (PA's routing_hints.py name is also accepted by the contract).
- The acceptance "creates a package that ... stays disabled" holds with four expected test failures in the tree that holds the package; the failures are the documented tripwires, not a moved value.
- Enabling a product is not exercised end to end in the repository (scratch copies only: 28 oracle failures for an enabled scaffold, all named in step 7.4; some pins only reached after hints, lines or replay cases are added come from reading code). Milestone 7's first product is the real test of steps 7 and 8.
- Remaining Phase 3 minor items not addressed by Phase 4: the legacy_stubs manifest comment, _product_manifest_fingerprint fallback, no freeze of hint phrases themselves, untracked files hashed in a product package, pre-existing ruff findings in modules/extraction/evaluation.

Milestone 3d parent line: All four phase lines are now done (Phase 1 design note, Phase 2 prototype, Phase 3 migration, Phase 4 recipe). Ticking the parent is the maintainer's call; what still stands against calling Milestone 3d finished: - Nothing is pushed or reviewed by the maintainer: feat/extraction-library-m3d is local, stacked on the unmerged 3a/3b/3c branches (and those on #166/#168 and the Milestone 2 branch). - The Phase 3 open questions 1-7 (below, verbatim) are unanswered, including design note open questions 2, 3, 4, 6, 7, 8, 10. - The live checks (Commercial Auto baseline re-measure, dev-server upload check) wait for authorization. - Design note section 5 step 7 (unmapped path, fail-closed stubs, typed terms, stored REASON_CODES, Alembic) was deliberately not done; confirm it belongs to a later milestone rather than to 3d. Recommendation: tick only after the maintainer accepts the four phases and answers (or defers in writing) the open questions; until then leave it "[ ]" with a note "all phases built, waiting for maintainer review".

Open questions for the maintainer before Milestone 7:

1. Classifier enum: every new product that does not replace a legacy stub needs a CLASSIFICATION_SCHEMA policy_type value before it can be enabled; adding one moves every product's full-policy and COI request digests, all parity hashes, the legacy snapshot (a new policy type) and LEGACY_SCHEMA_FAMILY. Approve per product, or decide a different gate (for example a registry-derived enum, which is itself a request-contract change)?
2. Product-specific result sections: a product's own top-level schema section is requested and dropped. Should Milestone 7 add a shared assembly hook that keeps declared product sections (a result-shape change), or must products fit their data into the shared sections?
3. Isolation tests with a third product: confirm that the first Milestone 7 product turns OTHER_PRODUCT into every-pair checks in test_isolation.py and test_product_cache.py.

Open questions for the maintainer before Milestone 4 (all answered on 2026-12-03 with the recommended options; see the Decision Log entry "maintainer answers to open questions 1-16"):

Carried over from Phase 3, verbatim:

1. produced_by (fa0276c6) adds a nested result key on runs routed to product A and classified as B with no user selection; accept it, or prefer treating such runs as misses / accepting the gap? On a fresh run those results are still validated with A's profile but a cache hit validates with B's (pre-existing).
2. policyextract/validation/personal_auto.py stays a marker-less re-export because the PA profile imports it and PA's digest hashes it; repoint the profile to .validators and drop external_hash_files (changing the test_moved_knowledge expectation and the name allowlist) so it becomes a removable shim?
3. Stored-reason text matching: the first-match reading of rejected_coverages text, the PYTHONHASHSEED-dependent key order in "Forbidden limit keys" messages, and CA verification.py's own substring check are kept verbatim; confirm they wait for design note step 7 (stored reason codes, sorted key sets, contract bump).
4. Re-measure the Commercial Auto baseline in an authorized live run (cohort fingerprint mismatch b92c505194b64898 vs recorded 67178f5926b73a80), and authorize the live dev-server upload check.
5. pdf/ops.py (text extraction feeding routing hints) is not in the shared hashed files (pre-existing); hash it or accept?
6. Optional: shared prompts.py imports legacy_stubs.prompts directly; route stub scope blocks through product_profiles like the hints?
7. Design note open questions 2, 3, 4, 6, 7, 8 and 10 remain open (transcribed verbatim, no code meaning changed).

New from Phase 4:

8. Classifier enum gate (also listed above for Milestone 7): approve adding each new product to CLASSIFICATION_SCHEMA's policy_type enum (moves every product's request digests, parity hashes, the snapshot and LEGACY_SCHEMA_FAMILY), or choose another gate? Milestone 4's contract fingerprint with versions should decide how this is versioned.
9. Product-specific result sections are requested and dropped (apply_parsed_extraction / assemble_extraction_result keep only shared keys; validate_and_enrich is never called). Add a shared assembly hook (result-shape change, Milestone 4 public ExtractionResult shape) or require products to fit the shared sections?
10. OTHER_PRODUCT in test_isolation.py and test_product_cache.py becomes every-pair checks with the first third product: confirm.
11. Disabled = "not listed" (no 'disabled' status): accept, or add an explicit status before the Milestone 4 public API freezes ProductManifest?
12. build_registry skips the usages-equal-admitted check for a manifest with no lines (a constraint can admit families while the manifest selects nothing). Make the check unconditional (registry behaviour change) or keep it documented?
13. Should the three package-set pins tolerate a disabled package (e.g. via the package contract's states) instead of failing as soon as a package is scaffolded? And rename _MILESTONE_3B_MODULES_WITHOUT_A_PAIR to a neutral exemption list for future products?
14. Scaffold id rules: also refuse Windows device names (con, aux, prn, nul, com1-9, lpt1-9), 'products' and other names of library/products-level modules, and ids shared literals already use (today a Note)?
15. Package contract limits: "declarative routing" checks statement types only (an assignment can call arbitrary code; decorators pass), and the "disabled" proof scans only the library, not app code (modules, core, web, worker). Tighten, or accept as documented limits?

Known Phase 4 limits (not fixed): one-letter ids pass the id rules (Windows device names and 'products' are refused since fd3b5f23); ids near 40 characters produce lines ruff reformats; nothing stops enabling a product with the generic scaffold schema and prompts except the placeholder test and the always-REVIEW validator; the mutation sweeps ran on 3.14 only; tests/products/package_contract.py is about 800 lines.

### Milestone 4: public API, testing helpers and a wheel

Scope after the 2026-11-28 rescope. This milestone also settles distribution. Build the wheel in CI and attach it to a GitHub release tagged `policyextract-v<version>`. Other company projects install it by URL with a pinned version, or from the company GitLab package registry if the maintainer gets the IT team's OK. Write the install and pinning steps in the library README. The "Proprietary" `LICENSE` placeholder stays, as an internal notice. The rest of this milestone stands.

At the end of this milestone, someone outside this repository can install a wheel and run an extraction. The app's `process_pdf` is a thin wrapper over the public API.

Define the public API in `policyextract/__init__.py` (exact types under Interfaces and Dependencies): `Extractor`, `ExtractorConfig`, `ExtractionResult`, `Disposition`, `Finding`, `RoutingInfo`, `Usage`, `ContractIdentity`, `__version__`, and the hook protocols and defaults. `Extractor(provider, *, config=None, usage_meter=None, observer=None, cache=None)` holds no per-call state and is safe to share across threads. `Extractor.extract(pdf_bytes, *, product=None, document_type=None, force_refresh=False, correlation_id=None, progress=None) -> ExtractionResult` runs the pipeline. On failure it raises a library error instead of returning `error`, except for the expected non-extractable outcomes (`quote`, parse error, unknown product), which return a result with `disposition=REVIEW`, `extractable=False` and a reason code. Record the exact mapping from today's `PipelineReturn.error` strings to errors or results in the Decision Log as it is implemented.

`ExtractionResult` holds `payload` (today's `data` dictionary, unchanged) and computes its typed fields from it. `policy` is `content_from_normalized_payload(payload)` for the `full_policy` goal and None otherwise. `findings` and `disposition` come from the validation metadata the pipeline already attaches. `to_dict()` returns `{"schema_version": "policyextract-result/v1", "library_version": ..., "contract": ..., "routing": ..., "disposition": ..., "findings": [...], "usage": ..., "payload": ...}`. `policyextract.result_json_schema()` returns a JSON Schema for that dictionary, checked into `policyextract/resources/result.schema.json` and verified by a test that generates it and compares. Now add `LIBRARY_VERSION` to the contract fingerprint (this changes the fingerprint once; record it).

Ship `policyextract/testing/`: `ReplayProvider` (moved from `tests/library/support/`), `build_text_pdf`, the three synthetic replay fixtures as package resources, and `demo_extraction()`, which runs the commercial fixture through an `Extractor` and returns the one-line summary string shown in Purpose. The test suite then imports these from the library.

Rewrite `modules/extraction/entry.py` so `process_pdf` builds an `Extractor` with the app's hooks and `allow_unevaluated_routes=True`, calls `extract`, and converts back to `PipelineReturn(data=result.payload, usage=..., error=...)`. The `error` strings must be exactly today's; the mapping test asserts that.

Packaging. Create `packaging/policyextract/pyproject.toml` with the `hatchling` build backend, `name = "policyextract"`, a dynamic version read from `policyextract/__init__.py`, `requires-python = ">=3.11"`, dependencies `pypdf` and `filelock` with lower bounds matching `requirements.lock`, and optional extras `gemini = ["google-genai>=<locked version>"]` and `eval = []` (empty, reserved for Milestone 5). Add a `README.md` with the quickstart and a placeholder `LICENSE` reading "Proprietary. All rights reserved. License terms to be provided by the copyright holder." until Milestone 9. Create `scripts/build_library.py`. It deletes and recreates `artifacts/library-build/`, copies `policyextract/` (excluding `__pycache__`), the packaging files, and `README.md` and `LICENSE` into it, runs `python -m build --wheel --sdist` there, and prints the wheel path. Add `build` to `requirements-dev.txt`. Create `scripts/check_library_isolated.py`. It builds the wheel, creates a fresh virtual environment under `artifacts/library-venv/`, installs the wheel with the `gemini` extra plus `pytest`, copies `tests/library/` to `artifacts/library-tests/` (outside the repository's import path), and runs pytest there with the working directory set to that folder. It then runs `demo_extraction()` and checks the output starts with `disposition=PASS`.

Add a `library` job to `.github/workflows/extraction-quality.yml` that runs `python scripts/check_library_isolated.py` on Python 3.11, 3.12 and 3.13, on `ubuntu-latest` and `windows-latest`. Add `macos-latest` only if the sandbox's resource limits behave there; record the finding.

AGENTS.md amendments, in a separate commit that the maintainer must approve in the pull request: in "Code map", add `policyextract/` (the library: no imports from `core`, `modules`, `web`, `worker`, `integrations`, `utils`; enforced by `tests/library/test_import_boundary.py`). In "Linting and Formatting", change "The project has no `pyproject.toml`; do not add one for tooling" to say that the only `pyproject.toml` is the packaging manifest in `packaging/policyextract/`, that it holds no tool configuration, and that Ruff stays configured only by `ruff.toml`. In "Provider boundary", change "Do not add another provider merely to prove abstraction" to add that a provider is added when a customer requirement needs it and the evaluation shows it meets the release gate on the customer's routes. Do not touch the Database or Security sections.

Acceptance:

    .\.venv\Scripts\python.exe scripts\check_library_isolated.py

prints the test summary from the isolated run (all passed) and `disposition=PASS product=commercial_auto document_type=declarations_page ...`. The closure suite passes. The replay hash is unchanged, because the payload is unchanged. Pull request: "Extraction library: public API and wheel".

Carried in from Milestone 3d (maintainer decisions of 2026-12-03, Decision Log "maintainer answers to open questions 1-16"):

- Reserve an optional per-product section in the public `ExtractionResult` shape (and `result.schema.json`) for product-specific data; do not fill it yet (question 9).
- Decide how a classifier-enum addition for a new product is versioned in the contract fingerprint (question 8).
- Revisit build_registry's skipped usages-equal-admitted check for manifests with no lines, checking the legacy stubs first (question 12).
- The wheel ships product sources but excludes `scripts/new_product.py` and `tests/products/package_contract.py`; `policyextract/testing/` does not ship the package contract (question 16).
- Bundle with the next planned rotation, not on their own: `pdf/ops.py` into the shared hashed files (question 5) and the Personal Auto validation re-export as a removable shim (question 2).

As built (2026-12-04, local branch `feat/extraction-library-m4` from fd3b5f23, HEAD d5dd39a5, then the maintainer follow-ups to 0a26ff89, not pushed). Differences from the text above, with the Decision Log entries that explain them:

- Carried in from Milestone 3b and 3d: the library runner gives its `PdfProcessor` the extractor config (page cap, deadline, memory cap); `pdf/ops.py` is a shared hashed file; the Personal Auto validator re-export is a removable Milestone 9 shim outside every digest. Questions 2, 5, 8, 9, 12 and 16 are settled as recorded. The application's reader still uses `PDF_SANDBOX_*` and `DEFAULT_MAX_PDF_PAGES`.
- Public API: as specified, plus `InvalidRequestError(ExtractionError, ValueError)`, `ExtractionResult.product_data` (reserved, always None), `ExtractionResult.from_dict()`, the `extractable` key in `to_dict()`, and `RunInfo`, `DEFAULT_CACHE_TTL_HOURS`, `LIBRARY_VERSION`, `NullObserver`, `Pricing`, `token_cost_usd` and the error classes in `__all__`. Names load lazily. `__version__` is 0.1.0. The error mapping is in the Decision Log and the `policyextract/api.py` module docstring. Non-extractable documents return REVIEW, unlike the app's system review (BLOCK); the maintainer kept REVIEW on 2026-12-04.
- The contract fingerprint hashes `LIBRARY_VERSION`, `CATALOG_VERSION`, the enabled products' versions, the classifier policy_type enum in its order and, since the 2026-12-04 follow-up, its document_type enum sorted (`75db43f33b818935` -> `cc67e3fbebde2be4` -> `67359b84c12432e1`). Because `contract.py` is hashed, this rotated `CACHE_VERSION` too; the net change from fd3b5f23 is one rotation, `v_auto_fee159f3` -> `v_auto_b8d93257`.
- Testing helpers: `policyextract.testing` ships `ReplayProvider`, `build_text_pdf`, the three fixtures (moved, with their PDF lines as `ReplayFixture`), `demo_extraction()`, `demo_result()` and `summarize()`. The old `tests/library/support` modules are Milestone 9 shims.
- `process_pdf` builds an `_ProcessPdfExtractor` (protected seams `_new_pipeline` / `_run_pipeline`) with the app's hooks, `allow_unevaluated_routes=True` and a per-call `max_file_bytes` that never refuses, and returns the plain `(data, usage, error)` tuple with today's strings, data, usage and rows; `tests/test_extraction_entry_library.py` proves this against the old composition and the frozen oracles for all 35 replay cases and every rows scenario.
- Packaging: `packaging/policyextract/` (pyproject with one `[tool.hatch.version]` table, README, LICENSE placeholder), `scripts/build_library.py`, `scripts/check_library_isolated.py [--unconstrained] [pytest args]`. The wheel holds 123 package files (sources, VERSION files, resources, testing fixtures) and excludes `scripts/new_product.py`, `tests/products/package_contract.py`, `__pycache__` and bytecode. The isolated run copies the tests to `artifacts/library-tests/tests/library/` and skips app-dependent tests (187 passed, 62 skipped at 0a26ff89; 181 at d5dd39a5), compares fixture results with the source tree and runs the demo with sockets refused.
- CI: `library` (ubuntu-latest and windows-latest, 3.11/3.12/3.13) and `library-latest-dependencies` (ubuntu, 3.13, unconstrained); macOS left out. Releases: at first cut by hand; after the maintainer's answer (5) of 2026-12-04 the `library-release.yml` workflow publishes the wheel and sdist when a `policyextract-v<version>` tag is pushed (40a240de).
- AGENTS.md: amended in one commit (b717067a) in the three planned places, with two small wording additions recorded in the Decision Log; awaiting the maintainer's approval in the pull request.
- Not verified locally: Python 3.11, Linux, the CI jobs themselves, macOS, and the dev-server upload through Process Policies (needs a live Gemini call).

Open questions for the maintainer before Milestone 5:

1. Approve the three AGENTS.md amendments (commit b717067a): Code map entry for `policyextract/` (with the two added clauses: the app reaches it through `modules/extraction/`, and the pointer to docs/EXTRACTION.md); Provider boundary ("a provider is added when a customer requirement needs it and the evaluation shows it meets the release gate on the customer's routes"); Linting ("holds no tool configuration beyond the build backend's version source", "do not add a `pyproject.toml` anywhere else"). The commit can be reverted on its own, with its tests.
2. CI that could not run locally: the `library` job (ubuntu-latest and windows-latest x Python 3.11, 3.12, 3.13) and `library-latest-dependencies` (ubuntu-latest, 3.13, unconstrained). Python 3.11 and Linux were never run; only a ruff py311 syntax pass and a grep for 3.12-only APIs. Accept the policy that `library-latest-dependencies` fails pull requests when an upstream major release breaks the library? Add macOS later?
3. Non-extractable documents: should the public result say BLOCK (as the app's system review does) instead of the plan's REVIEW? Decide before the API is frozen.
4. Add the document_type enum to the contract fingerprint? If yes, do it before release in the same rotation.
5. Accept that planned change (c) moved CACHE_VERSION twice on the branch (net one rotation for a deployment), or drop 7ecdaad1?
6. jsonschema: add it (and attrs, referencing, rpds-py, jsonschema-specifications) to requirements-dev.txt and the lock so the meta-schema test runs in CI and .venv-ci?
7. Releases: answered 2026-12-04, a tag-triggered release job (built in 40a240de). Still open: the IT team's OK for the GitLab package registry, if it is wanted.
8. Follow-up: move CASES, FROZEN, `_replay_hash` and a pricing table into an app-free module so the replay oracle and `test_public_api` run against the installed wheel (today 62 tests are skipped in isolation).
9. GeminiProvider hardening, each changing shared app behaviour and needing its own record: upload from memory instead of a temporary file, pass `vertexai=False`, add a `NullHandler` to the `policyextract` logger, apply `ExtractorConfig.request_timeout_seconds` / `max_output_tokens` to the provider.
10. Carrier hints: fold a custom `carrier_hints_path`'s digest into the cache scope and the reported contract (today neither reflects it)?
11. The dev-server upload check through Process Policies (Force refresh, a real Gemini call) for Milestones 3b to 4 still needs the maintainer's authorization.
12. `CanonicalPolicyContent` (`result.policy`): declare `policyextract.model.content` public, or keep `policy` documented as unstable until Milestone 9?

### Milestone 5: trust features for commercial use

Scope after the 2026-11-28 rescope. Only three parts are planned:

- the data-handling tests (no network outside the provider, no sensitive values in logs or observer events, no disk writes by default);
- the disposition-aware metrics (PASS precision, review rate, silent critical errors), reported per product for Milestone 3d's per-product evaluation;
- `pip-audit` in CI.

Not planned: the support matrix and the `UNEVALUATED_ROUTE` default, the `policyextract-eval` customer command, the buyer documentation set (model card, procurement data-flow, provider-terms notes), and the SBOM and license-gate tooling beyond `pip-audit`. The text below is kept for reference.

At the end of this milestone, the library makes only claims it can back. It knows which routes are measured, forces review elsewhere, proves its data-handling promises with tests, lets customers evaluate it on their own documents, and ships the documents a buyer's security and procurement teams ask for.

Support matrix. Create `policyextract/support.py` with `RouteKey(product, document_type, provider_model)`, `SupportStatus` (`SUPPORTED`, `PREVIEW`, `UNSUPPORTED`) and `support_matrix() -> Mapping[RouteKey, SupportEntry]`, read from the packaged resource `policyextract/resources/support_matrix.json`. Each entry records status, sanitized and private case counts, carrier count, critical-scalar accuracy, PASS precision, review rate, the evaluation report's fingerprint and the library version it was measured on. The file is generated only by the evaluation command below from real reports, never by hand; a test checks that every `SUPPORTED` entry meets the gate thresholds in `policyextract/evaluation/gates.py`. Ship it with every route `UNSUPPORTED` until reports exist. Today that is all of them, because the manifest is empty.

The `UNEVALUATED_ROUTE` rule. Add the reason code `UNEVALUATED_ROUTE` (severity `WARNING`) to `_CODE_ORDER` in `policyextract/validation/result.py`. After final validation, the pipeline looks up the effective route. If the route is not `SUPPORTED` and `config.allow_unevaluated_routes` is False, it appends that finding, which turns a `PASS` into `REVIEW`. Add tests for both settings. The app keeps `True`, so its behavior is unchanged, and this is stated in the pull request.

Disposition-aware metrics. Extend `policyextract/evaluation/report.py` (moved from `modules/extraction/evaluation/` in this milestone, with `scripts/run_extraction_evaluation.py` and `core/application/evaluation_corpus.py` pointing at it) with `pass_precision`, `review_rate`, `block_rate` and `silent_critical_error_count`: the number of documents with disposition `PASS` and at least one wrong critical field, which is the number a buyer cares about most. Report them per route. Keep reports aggregate-only, as today. The harness must take the manifest path, the fixture root and the private corpus root as arguments with today's repository paths as defaults, so a customer can point it at their own folders.

Customer evaluation command. Add a console entry point `policyextract-eval` (in `pyproject.toml` under `[project.scripts]`, implemented in `policyextract/evaluation/cli.py`) with subcommands `init <dir>`, which writes an empty manifest and a README explaining the golden-file format; `check <dir>`, which validates the manifest and goldens with no provider calls; and `run <dir> --provider gemini --max-cost-usd <n>`, which refuses to run without `--max-cost-usd` and writes an aggregate report to `<dir>/reports/`. The goldens are the customer's own reviewed values and never leave their machine.

Data-handling tests in `tests/library/test_data_handling.py`. (1) No network except the provider: patch `socket.socket.connect` and `socket.create_connection` to raise, run `demo_extraction()` and the replay fixtures, and assert success. (2) No sensitive values in logs or events: run the replay fixtures with synthetic sentinel values (for example the policy number `SENTINEL-PN-7731`, the VIN `1HGCM82633A004352`, the name `Sentinel Insured LLC`, the address `77 Sentinel Way`). Capture every record on the `policyextract` logger at DEBUG level and every argument passed to a recording `RunObserver`, and assert that no sentinel string appears in any of them. (3) No disk writes by default: run with `cache=None` in a temporary working directory and assert that no new files appear anywhere except the sandbox child's own temporary files, which must be gone at the end.

Documentation. Create `packaging/policyextract/docs/` with: `quickstart.md`; `providers.md` (Gemini API keys must be on a paid tier, because Google's terms let it use unpaid-tier content to improve its products; Vertex AI is recommended for enterprises; link the provider's terms by name, without quoting them); `data-flow.md` (what leaves the process, when, to whom; that the library itself stores and sends nothing else; that identifier redaction is not included and what that means); `support-matrix.md` (generated from the JSON); `evaluation.md` (method, tiers, gate, how to run `policyextract-eval`, what a finite corpus does and does not prove); `results.md` (the result schema and disposition semantics); `versioning.md` (semantic versioning: a major version for breaking API or result-schema changes, a minor version for new routes or providers, a patch for fixes; a deprecation period of at least one minor release; a contract-version bump whenever prompts or models change, with release notes saying which routes were re-measured); `security.md` (how to report a vulnerability, supported versions, and the PDF sandbox and its per-OS limits); and `model-card.md` (intended use, which is extracting data for human-reviewed workflows; out-of-scope uses, such as automated underwriting or claims decisions without human review; known limitations; evaluation summary). Wording about insurance regulation goes into the maintainer's legal-review list, not into code.

Supply chain. Add a CI step that generates a CycloneDX SBOM (a machine-readable list of every dependency and version, which buyers' security teams ask for) for the wheel's dependency set, runs `pip-audit` on it, and runs a license check that fails on any copyleft license (GPL, AGPL, LGPL, SSPL) in the library's runtime dependencies. Add the tools to `requirements-dev.txt` and record the pinned versions in the Decision Log.

Acceptance: the new tests pass. `policyextract-eval init` followed by `check` in a temporary folder succeeds with zero cases. The library CI job produces an SBOM artifact and a clean audit. Pull request(s): "Extraction library: support matrix and unevaluated-route review", "Extraction library: data-handling guarantees", "Extraction library: customer evaluation command and docs".

### Milestone 5b: robustness hardening

Scope after the 2026-11-28 rescope. Five parts are planned:

- pull request 1, the resource caps, input gate and run status;
- pull request 2, only the form-field and XFA reading and the shared text normalization;
- pull request 3, the typed normalizers;
- pull request 4, grounding and provenance;
- pull request 5, the provider-output rules.

Pull request 6 shrinks to a light job: property tests for the normalizers, the advisory regression fixtures, and a small fetched corpus run without a provider.

Not planned: the second PDF engine and the engine comparison, the hidden-text and active-content signals, the Windows Job Object memory limit (production runs on Linux), Atheris fuzzing, nightly mutation testing, and the ScanCode wheel scan. The text below is kept for reference.

This milestone defines "robust" in a way that can be measured, and then builds to that definition. No extraction system handles every document correctly: carriers keep producing layouts nobody has seen. So the guarantee is narrower and testable. Every input ends in a defined outcome within fixed time and memory limits: a correct `PASS`, a `REVIEW` or `BLOCK` with a reason code, or one of the documented library errors. An input must never cause a crash, a hang, an unbounded allocation, a network call outside the provider, or a confident wrong answer. The measure is the share of files in public hostile-PDF collections that end in a defined outcome. The target is 100%. Each crash class found is fixed and kept as a permanent regression fixture.

The design draws on a survey of open-source projects done on 2026-11-28. Its condensed notes are in the local-only file `docs/execplans/extraction_library_survey_2026-11.md`. This section repeats everything an implementer needs. Only ideas were borrowed. No code from copyleft projects may be read for implementation or copied, and no library under GPL, AGPL, LGPL, SSPL, BUSL or non-commercial terms may become a runtime dependency. Library versions and licenses below were checked on 2026-11-28 against each project's LICENSE file or PyPI entry. Re-check them when you start, because licenses change (Marker, MinerU and Surya all relicensed in 2026).

The work is six pull requests, in this order, each with the closure suite and the Milestone 1 oracles green.

Pull request 1, the outcome contract and input gate.

- **Run status.** Add `RunStatus` (`SUCCESS`, `PARTIAL`, `FAILURE`, `SKIPPED`) to `ExtractionResult` next to `Disposition`, following Docling's and Apache Tika's split between run status and verdict. Any status other than `SUCCESS` forces `REVIEW` (for `PARTIAL`) or `BLOCK`, so a run that timed out after the provider answered can never return `PASS` with partial fields.
- **Structured findings.** Extend `Finding` with `component` (`preflight`, `router`, `provider`, `validator`, `verifier`, `canonicalizer`, `user_input`) and `category` (`POLICY`, `CAPACITY`, `TIMEOUT`, `BACKEND_FAILURE`, `INFERENCE_FAILURE`, `INTERNAL`, `UNKNOWN`).
- **Pre-parse gate.** Add `policyextract/pdf/gate.py`, which runs before any parser. It checks the size cap and sniffs magic bytes: `%PDF-` must appear within the first 1024 bytes, and a ZIP local header at offset 0, an HTML document, or a PDF/ZIP polyglot is rejected with its own reason code. This gate needs no third-party package.
- **Named caps.** Make every resource limit a named constant in `policyextract/config.py`, each overridable through `ExtractorConfig`: bytes, pages, PDF objects, decompressed stream bytes, image pixels, native-text characters, wall-clock time per stage and for the whole run. Test each cap at its limit minus one, at the limit, and at the limit plus one.
- **Windows memory limit.** Today the sandbox child gets `RLIMIT_AS` on Linux only, and Windows has no memory limit at all. On Windows, put the child in a Job Object with a memory limit using `ctypes`, with no new dependency, and test it with a synthetic allocation bomb.
- **Image bomb guard.** Before any rasterization, set Pillow's `Image.MAX_IMAGE_PIXELS` explicitly and turn `DecompressionBombWarning` into an error.

Pull request 2, a second PDF engine and every content source.

- **Second engine.** Add `pypdfium2` (5.15.2; Apache-2.0 or BSD-3-Clause, a binding to Google's PDFium) inside the same sandbox child as pypdf, one document per child process. PDFium is native code and not thread-safe, so it must never run in the host process or in threads.
- **No JavaScript.** Ship only the default non-V8 build, and add a test asserting that JavaScript and XFA execution are unavailable.
- **Engine comparison.** Compare the two engines on page count, encryption state, native-text presence and per-page text length. A disagreement beyond a documented tolerance is a `REVIEW` finding, `ENGINE_DISAGREEMENT`, and the outcome must not depend on which engine ran first.
- **Shared text normalization.** Normalize text the same way for both engines, in `policyextract/pdf/text.py`: CRLF to LF (PDFium emits CRLF), NFKC for ligatures, removal of soft hyphens and zero-width characters, and flagging of mixed-script tokens.
- **Content sources kept apart.** Read text from three sources separately and record which source each value came from: content-stream text, AcroForm widget values (`/V`), and XFA XML. A filled ACORD-25-style certificate with `NeedAppearances` set can carry almost no content-stream text, so its values exist only in form fields. Parse XFA and XMP with `defusedxml` (PSF license).
- **Hidden-text and active-content signals.** Record bounded signals without executing or following anything. Hidden text (render mode 3, white text, text outside the CropBox) is a `REVIEW` finding, `HIDDEN_TEXT_PRESENT`, because it can be a prompt-injection channel. Active-content keys (`/JavaScript`, `/Launch`, `/OpenAction`, `/AA`, `/EmbeddedFiles`, `/XFA`, `/OCProperties`) are recorded as signals.
- **Option, adopt only if measured.** A `pikepdf`/qpdf structure pass (MPL-2.0 used unmodified, plus Apache-2.0) that reports clean, repaired or unrecoverable. Adopt it only if an experiment shows the repaired copy improves outcomes on damaged files. Caches and fingerprints always key on the original bytes.

Pull request 3, shared typed field parsers. Put them in `policyextract/normalize/`, one module per value type, each with the same interface, an idea taken from python-stdnum but none of its LGPL code: `compact()`, `validate()`, `is_valid()` and `format()`, raising typed errors (`InvalidFormat`, `InvalidLength`, `InvalidChecksum`, `InvalidComponent`). Each error maps to one reason code. Follow libphonenumber's two levels: "possible" (the structure is plausible) and "valid" (it passes every check). A value that is possible but not valid goes to `REVIEW`. A parser never returns a guessed value without a status, and an exception never contains the raw value.

- **Amounts and limits.** A domain tokenizer runs first and understands `$1,000,000 CSL`, `100/300/100`, `$25,000 each person/$50,000 each accident`, `1M`, `1MM`, `500K`, `Statutory`, `Included`, `Not Covered`, and accounting negatives such as `(1,234.56)`. Plain numbers then go to `babel.numbers.parse_decimal(strict=True, locale="en_US")` (Babel 2.19.0, BSD-3-Clause). Strict mode rejects `1.000.000` and reports `1,23` as ambiguous.
- **Dates.** Use `python-dateutil` 4.0.0 (BSD-3-Clause) only through a wrapper:
  - Parse twice with two different default dates. Any component that differs between the two results was missing from the text, so the date goes to `REVIEW`. Without this, dateutil silently fills the gap with today's date: "March 2025" becomes 2025-03-28.
  - Do not swap day and month silently. A day greater than 12 in the month position means the date is not month-first, so it goes to `REVIEW`.
  - Reject relative phrases ("today", "in 2 days") and placeholder expirations ("12/31/9999", "Until Cancelled").
  - Split policy-period sentences into their dates before parsing.
  - Do not use `dateparser`: even in strict mode it returns clock-dependent dates.
- **VINs.**
  - Implement the 49 CFR 565 rules from the regulation itself: transliteration table, position weights, and the position-9 check digit.
  - The check digit is mandatory for North American manufacturer codes. Elsewhere a failed check digit is `REVIEW`, not `BLOCK`.
  - Block placeholder, repeated and sequential VINs such as `11111111111111111`, which passes the check digit.
  - Resolve the position-10 model-year cycle against position 7 and the policy dates.
  - `vininfo` 2.0.0 (BSD-3-Clause) may supply offline manufacturer-code lookups.
- **States, phones and names.**
  - States and ZIPs use exact two-letter codes or full names only, with `us` 4.0.0 (BSD-3-Clause). Its permissive `lookup()` reads English words such as "or" and "La" as states, so never use it on free text.
  - Validate ZIP format with our own `^\d{5}(-\d{4})?$` pattern.
  - Phones use `phonenumbers` 9.0.44 (Apache-2.0); only `is_valid` counts, never `is_possible`.
  - Name similarity uses `RapidFuzz` 3.14.6 (MIT) as a signal only. A legal-suffix mismatch (LLC against Inc) caps the result at `REVIEW`.
- **FEIN and NAIC.** The FEIN prefix list comes from the IRS's published list of valid EIN prefixes. NAIC code tables are loaded from a file the customer supplies; we ship the loader and its schema, never NAIC or ACORD data.
- **ReDoS guard.** Bound every regex: limit input length before matching, and use `google-re2` (BSD) wherever a pattern runs on document text, so an adversarial string cannot cause super-linear matching.

Pull request 4, grounding and per-field provenance. This is the strongest protection against a confident wrong answer.

- **Provenance object.** Add `FieldEvidence(source, page, bbox, char_start, char_end, matched_text_digest, status)`. Coordinates use an explicit origin and page box, following Docling and LlamaExtract.
- **Grounding statuses.** `status` takes one of `EXACT`, `NORMALIZED_EXACT`, `FUZZY`, `UNGROUNDED` and `NOT_GROUNDABLE`, after Google LangExtract's alignment statuses.
- **The check.** After extraction and normalization, locate each critical value in the document's own text or form values, using the normalizers above. The critical values are: policy number, VIN, NAIC, effective and expiration dates, coverage limits, and named insured.
- **Strict matching for identifiers.** For identifiers only `EXACT` and `NORMALIZED_EXACT` count. A fuzzy match such as O against 0 is `UNGROUNDED`.
- **Outcomes.** An ungrounded critical identifier is a `REVIEW` finding, `UNGROUNDED_CRITICAL_FIELD`. A page with no usable text is `NOT_GROUNDABLE`; it is stated explicitly and never counted as a pass.
- **Repeated values.** When a value appears several times, the first occurrence in reading order is recorded deterministically.
- **Sentinel guard.** Any example values in prompts use sentinels (for example policy number `EXAMPLE-0000` and a VIN that fails its check digit). A validator blocks any output that contains a sentinel, because models sometimes copy values from the prompt's examples.
- **Configuration.** Grounding becomes `ExtractorConfig.require_grounding`, default `True` for library customers. The app sets it to `False` until the maintainer decides, so this plan does not silently change the app's dispositions.

Pull request 5, robust handling of provider output.

- **Truncation.** Inspect the provider's finish reason and output token count. Output cut off at the token limit is `BLOCK` with `OUTPUT_TRUNCATED`, never a shorter valid result. Do not use `json-repair` on data: it silently completes truncated arrays.
- **Malformed JSON.** JSON wrapped in markdown fences, with a byte-order mark, with trailing prose, or as two concatenated objects follows one documented rule with a reason code.
- **Schema strictness.** Properties not in the schema are rejected. Every field may be null, and the schema distinguishes "not on the document" from "unreadable", so the model is never forced to invent a value.
- **One shared budget.** A single cap per run on provider calls, tokens and wall-clock time covers transport retries and the verifier together, so SDK retries and our own retries cannot multiply.
- **Fault tests.** Add `respx` (BSD-3-Clause, dev only) tests that inject faults under the real `google-genai` SDK through its httpx transport: 429 with and without Retry-After, 500, 503, 504, connect and read timeouts, a connection reset mid-body, a safety block, and an empty candidate. Each test asserts the mock was actually hit, so a transport change in an SDK upgrade cannot silently bypass it. Do not record real provider traffic (no vcrpy cassettes); keep the synthetic replay fixtures.

Pull request 6, fuzzing, corpora and gates in CI.

- **Property tests.** Add `Hypothesis` and `hypothesis-jsonschema` (MPL-2.0, dev only) property tests for every normalizer, validator and the canonical model. Use a derandomized CI profile, and pin every shrunk counterexample as an `@example`. The core property: any input produces `PASS`, `REVIEW` or `BLOCK`, or a documented library error.
- **Schema-driven fuzzing.** Generate provider responses from the same response schema the pipeline sends, so everything after the provider is fuzzed with responses that are valid but adversarial. This needs a small converter from Gemini's OpenAPI-style schema to JSON Schema, with its own test.
- **Coverage-guided fuzzing.** Add `Atheris` (Apache-2.0) fuzz targets for the pre-parse gate, the preflight, the response parser and the normalizers. They run in nightly Linux CI only, since Atheris does not run on Windows. Every crash class found becomes a small committed synthetic fixture.
- **Hostile corpora.** Add `scripts/fetch_hostile_corpus.py`. It downloads the pdf.js test PDFs, a sample of the SafeDocs UNSAFE-DOCS corpus and the veraPDF corpus into the ignored `artifacts/hostile-corpus/`, checked against a committed SHA-256 manifest. These files are never committed, never shipped, and never sent to any AI provider; only provider-free preflight and validation may run on them. Some public crawl corpora contain private content.
- **Robustness report.** Add `scripts/run_robustness_report.py`, which runs every corpus file through the provider-free path with fixed caps and reports pass, timeout, crash and defined-status rates. The gate is 100% defined status. Borrow pdf_oxide's way of presenting the metric, but not its numbers.
- **Advisory fixtures.** Turn every published pypdf security advisory into a synthetic fixture that must end in `BLOCK` or `REVIEW` within the caps.
- **Mutation testing.** Run `cosmic-ray` (MIT) or `mutmut` (BSD-3-Clause, Linux only) nightly on changed modules, and record surviving and equivalent mutants. This repeats the Milestone 1 lesson: an oracle that looked thorough killed only 7 of 29 mutants.
- **Supply-chain gates.**
  - The Milestone 5 license gate must read the PEP 639 `License-Expression` field. pypdf and google-genai declare their license nowhere else, so a classifier-only check reports them as unknown.
  - Scan the built wheels' contents with ScanCode Toolkit (Apache-2.0, dev only), because package metadata understates bundled code. `opencv-python-headless`, for example, declares Apache-2.0 but bundles LGPL FFmpeg.
  - Use hash-locked installs, `pip-audit` plus `osv-scanner`, a `griffe check` of the public API against the last release, and a diff of the frozen output JSON Schema.

Acceptance. These must all hold:

- the robustness report shows 100% defined outcomes on the fetched corpora, within the caps, on Linux and Windows;
- the fault-injection, property, normalizer and grounding tests pass on Python 3.11 to 3.13;
- the nightly fuzz job runs for its configured time without a new crash class;
- the Milestone 1 replay oracles are unchanged, except for values changed on purpose and recorded with a reason, such as new findings on the hidden-text case;
- the app's dispositions are unchanged with `require_grounding=False`.

### Milestone 5c: prototype, text-first extraction

Scope after the 2026-11-28 rescope: optional. Run it only if a company project needs lower cost, lower latency or local models.

This is a bounded experiment, the kind AGENTS.md explicitly allows. The question: does sending the document's text, instead of the PDF file, win on accuracy, cost, latency or data exposure? Today the pipeline uploads the whole PDF to Gemini. The alternative sends only what Milestone 5b extracts: normalized native text with page markers, form-field values, and, for scanned pages, OCR text. The same response schema is used either way.

For scanned pages, the experiment runs two OCR engines as an optional `ocr` extra:

- `RapidOCR` 3.10.0, PaddleOCR models on ONNX Runtime, CPU only. Code and models are Apache-2.0. Choose the English/Latin recognition model explicitly, ship the model files with pinned SHA-256 hashes, and never download at run time.
- `tesserocr` 2.13.0 (MIT) with Tesseract 5 (Apache-2.0).

A disagreement between the two engines on a critical field is a `REVIEW` finding. Before relying on the extra:

- keep OpenCV out of the dependency tree, or get a legal read on its bundled LGPL FFmpeg;
- check that the `rtl` extra and `python-bidi` (LGPL) are absent.

If tables turn out to be the failure point, add Camelot 2.2.0 (MIT) on its default pdfium backend, with the `ghostscript` and poppler extras forbidden. Docling (MIT code; Apache-2.0 or CDLA-Permissive model weights) is the heavier fallback, used with offline model files only.

Run both strategies on the same sanitized and private-holdout cases, with the maintainer's authorization and a cost cap. Compare critical-scalar accuracy, PASS precision, review rate, cost, p95 latency, and the bytes sent to the provider.

Promote text-first only if all of these hold:

- PASS precision is not worse on either tier;
- critical-scalar accuracy is within noise or better;
- it is cheaper or faster, or sends materially less data.

Otherwise discard it and record the numbers here. Either way the experiment informs Milestone 6, because a text path is what lets on-premises customers use local models that cannot read PDFs. One such option is NuExtract3 (Apache-2.0 weights, based on Qwen3.5-4B); allowlist models by exact model ID and revision, because Hugging Face license tags can be wrong.

### Milestone 6: enterprise provider endpoints

Scope after the 2026-11-28 rescope: not planned. Revisit only if a company project needs another provider or Vertex AI.

Add `GeminiProvider.vertex(*, project: str, location: str, credentials=None, usage_meter=None, ...)`. It builds `genai.Client(vertexai=True, project=project, location=location, credentials=credentials)`. Vertex AI does not use the Gemini Files API the same way, so verify the upload path. If file upload is unavailable, send the PDF inline as a part with MIME type `application/pdf` (the PDF is at most 25 MiB and 10 pages), and record the behavior and any size limit under Surprises & Discoveries. Add fake-client tests for both modes. A live smoke test (`tests/library/test_live_vertex.py`, marked and skipped without `POLICYEXTRACT_LIVE_VERTEX=1`) runs one synthetic PDF, only with the maintainer's explicit authorization and a cost cap.

Every provider model is its own route in the support matrix. Being supported on the Gemini API does not make a route supported on Vertex until the evaluation runs there, even with the same model name. Record the reasoning if the maintainer decides otherwise.

A second vendor adapter is out of scope until a named customer requires it. When one does, the work is: implement `ExtractionProvider` in `policyextract/providers/<vendor>.py` (an optional extra; upload returns a local reference holding the bytes when the vendor takes PDFs inline); add fake-client tests; check that the vendor's structured-output feature accepts the library's response schemas; and run the evaluation on that customer's routes. The adapter ships as `preview` until the gate is met.

### Milestone 7: product breadth

Scope after the 2026-11-28 rescope. Products are added with the Milestone 3d recipe (`scripts/new_product.py`, the per-product package layout, shared coverage families, per-product oracles and evaluation). Where the text below differs from the design settled in Milestone 3d, the design note `docs/execplans/extraction_product_design.md` wins. Personal Auto is built in Milestone 3d itself.

Each new product is one pull request that adds a directory under `policyextract/products/<product>/` with `schema.py`, `prompts.py`, `routing.py`, `ontology.py`, `validators.py`, optionally `verification.py`, and `profile.py`; one registry line in `policyextract/products/registry.py`; frozen request hashes; synthetic validator tests; and fixture promotions as documents arrive. Shared code must not gain product-named branches; the product-contract test from the Personal Auto plan (`tests/test_product_module_contract.py`, iterating the registry) enforces the module shape. A product without validators may not be registered, because without them every result would be `PASS`, and that is the failure the Personal Auto plan found.

Order: Personal Auto first, following that plan's Milestones 1 to 3 with library paths. Then the maintainer's priority order. The proposed default, closest to existing code first, is General Liability (`gl_flat_limits.py` and a `general_liability` ontology constraint already exist), Motor Truck Cargo and Commercial Umbrella (already in the classifier), Businessowners, Commercial Package, Workers' Compensation, Commercial Property and Homeowners.

Products beyond auto need schedules the content model does not have, such as locations and buildings, class codes and payroll, or scheduled items. Add them as typed, product-owned sections. `CanonicalPolicyContent` gains `sections: Mapping[str, tuple[Mapping[str, Any], ...]]` keyed `"<product>.<section>"`, and each product module declares its section dataclasses and a JSON schema for them. Vehicles and drivers stay first-class fields for compatibility. Extending the content model is a minor release with a result-schema minor version bump (`policyextract-result/v1.1`). How the app persists new sections is out of scope: the app maps them into its existing `product_extensions` until an app-side plan with a proper migration decides otherwise, under the AGENTS.md Database rules.

A product reaches `preview` on its first ten sanitized fixtures and `supported` when the gate is met. Each product's pull request description reports aggregate counts only.

### Milestone 8: document-type breadth

Document type and product are separate concepts. Today the goal for a document type is chosen in `core/document_taxonomy.py`, and goal-specific schemas and prompts are dispatched in `extraction_invoke.py`. Add a document-goal module seam mirroring products: `policyextract/goals/<goal>/` with `schema.py`, `prompts.py`, `validators.py` and `goal.py`, registered in `policyextract/goals/registry.py`. Move the existing `coi_summary` and `endorsement_summary` behind it as a pure move with frozen hashes first.

Then add goals in the maintainer's priority order. The proposed default order is `quote_summary`: quotes and proposals, today explicitly skipped. The result must carry `bound=False`, and validators must block any attempt to treat it as a policy. Then `loss_run_summary`: claims history by policy term, often requested by agencies and underwriters. Then `binder_summary` and `notice_summary` (cancellation, non-renewal, reinstatement). Each goal follows the same evaluation gate per product.

### Milestone 9: release engineering and version 1.0

Scope after the 2026-11-28 rescope: internal 1.0 only. It covers removing the shims once their callers have moved, settling the package name (no trademark search needed for an internal name), a `CHANGELOG.md`, and tagging the release that consumers pin. Not planned: the license text, the `NOTICE` file, Sigstore signing, a private index, and design partners. The text below is kept for reference.

This milestone needs the maintainer's actions 1 to 6 below. Rename the package to the final name with a scripted search-and-replace over `policyextract/`, `tests/`, `packaging/`, the app shims and the docs, followed by the full suite and the isolated check. Delete the app shims whose callers have all moved (find them with `git grep -n "Milestone 9" -- core modules utils`; every shim carries the one-line sentence "Remove in Milestone 9 of the extraction library ExecPlan.", which `tests/library/test_moved_knowledge.py` enforces), updating imports in app code and tests. Replace the placeholder `LICENSE` with the maintainer's license text and add a `NOTICE` file listing third-party licenses from the SBOM. Add a `release` workflow, triggered by a version tag, that builds the wheel and source distribution, attaches the SBOM, signs the artifacts with Sigstore using GitHub's built-in OIDC identity (which needs no stored signing key), and publishes to the maintainer's private index with a token stored as a GitHub Actions secret. Write `CHANGELOG.md`. Version 1.0.0 ships when at least one route is `SUPPORTED`, all Milestone 5 tests pass on all supported Python versions and operating systems, and a design partner (a first customer who agrees to try early versions and give feedback) has installed it and run `policyextract-eval` on their own documents.

## Concrete Steps

All commands run from the repository root, `C:\Users\Lutfy\Projects\coi-app-tni`, in PowerShell.

Before each milestone, create a branch from an up-to-date `main`:

    git switch main
    git pull
    git switch -c feat/extraction-library-m<N>

Oracles and boundary, which must pass after every commit from Milestone 1 on:

    .\.venv\Scripts\python.exe -m pytest tests/library tests/test_product_profiles.py tests/test_cache_version.py -v

Expected tail once Milestone 1 lands (counts grow later):

    tests/library/test_import_boundary.py::test_library_imports_without_application_modules PASSED
    tests/library/test_pipeline_replay.py::test_commercial_auto_declarations_replay_hash_is_frozen PASSED
    tests/library/test_pipeline_replay.py::test_invalid_vin_replay_blocks PASSED
    tests/test_product_profiles.py::test_personal_auto_request_contract_hashes_remain_frozen PASSED

A boundary failure looks like this and names the stray import:

    AssertionError: forbidden import: core (while importing policyextract.pipeline.runner)

Closure suite and lint, before opening each pull request:

    .\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py
    .\.venv\Scripts\python.exe -m ruff check .
    .\.venv\Scripts\python.exe -m ruff format --check policyextract tests/library

Isolated library check, from Milestone 4 on:

    .\.venv\Scripts\python.exe scripts\check_library_isolated.py

Expected tail:

    ===== N passed in X.XXs =====
    disposition=PASS product=commercial_auto document_type=declarations_page coverages=3 provider_calls=1
    library isolated check: OK

Provider-free evaluation readiness, unchanged throughout:

    .\.venv\Scripts\python.exe scripts\run_extraction_evaluation.py

Live evaluation only with the maintainer's explicit go-ahead in chat and a cost cap:

    $env:ACCURACY_ALLOW_LIVE = "1"; $env:ACCURACY_TIER = "sanitized"; $env:ACCURACY_MAX_PROVIDER_COST_USD = "2"; .\.venv\Scripts\python.exe scripts\run_extraction_evaluation.py

Update this section with any command that turned out different in practice.

Found in practice (Milestone 3b, 2026-12-02):

- Closure on Windows (the CI interpreter is `.venv-ci`, Python 3.12; `.venv` is 3.14): `.\.venv-ci\Scripts\python.exe -m pytest tests -q -p no:cacheprovider -m "not e2e and not e2e_slow" --ignore=tests/test_accuracy.py --ignore=tests/e2e --basetemp=<private dir>`. Set `$env:APP_LOG_DIR` to a private directory first: when another local process (a dev uvicorn or worker) holds `%TEMP%\coi-app-logs\app.log` open and the file has reached loguru's 10 MB rotation size, three `tests/test_log_streams.py` tests fail with WinError 32 on rotation (environmental; identical on the unchanged base).
- Browser suite separately: `.\.venv\Scripts\python.exe -m pytest tests/e2e -m e2e --browser chromium`; its live server stops with the session.
- Boundary test with `-P`, so the working directory is not on `sys.path`: `.\.venv\Scripts\python.exe -P -m pytest tests/library/test_import_boundary.py`.
- Ruff on the changed files, not the whole tree (most of it predates Ruff): `git diff --name-only --diff-filter=ACMR <base>..HEAD -- '*.py'` piped to `ruff check` and `ruff format --check`.
- History of a moved hashed file with rewritten path lines: `git log --follow -C30% -- policyextract/pipeline/cache_version.py`.

Found in practice (Milestone 3c, 2026-12-02):

- `pytest-repeat` is not installed; repeat a test N times with a shell loop.
- Check that the library imports without google-genai: in a fresh `-P` interpreter, insert a `sys.meta_path` finder that raises ModuleNotFoundError for `google` and `google.*`, then walk `policyextract` with `pkgutil.walk_packages`; only `policyextract.providers.gemini` may fail (also what `test_library_imports_without_google_genai` does).
- History of the moved adapter (the old path stays as a shim, so git shows an add): `git log --follow -M30% -- policyextract/providers/gemini.py`.
- `test_pending_ledger_searches_filters_by_waiting_time_and_sorts` fails around 04:00 UTC (07:00 local) on the base as well; rerun it alone at another hour or compare with the base before treating it as a regression.

Found in practice (Milestone 3d Phase 2, 2026-12-02):

- Oracles from Milestone 3d on: `.\.venv\Scripts\python.exe -m pytest tests/library tests/catalog tests/products tests/test_product_profiles.py tests/test_cache_version.py -q -p no:cacheprovider` (662 tests at a3b7e5ca).
- Boundary with the product boundary test: `.\.venv\Scripts\python.exe -P -m pytest tests/library/test_import_boundary.py tests/products/test_product_boundaries.py`.
- Per-product provider-free evaluation: `.\.venv\Scripts\python.exe scripts\run_extraction_evaluation.py --product commercial_auto` (and `--product personal_auto`). The script writes under the ignored `artifacts/`.
- Prove a result hash change is only an added field: run `test_every_case_matches_its_frozen_values` with `REPLAY_DIAGNOSTICS_DIR` on both trees and compare the dumps with the added key stripped.
- Prove the snapshot was frozen on the base: run the step 1 version of `tests/catalog` (984a16c5) on a `git archive 46ea1b1c` tree.
- The non-e2e closure takes about 12 minutes on 3.12; a single call per interpreter fits a background run but not the 10-minute foreground tool limit.

Found in practice (Milestone 3d Phase 3, 2026-12-03):

- Phase 3 oracle count grew 662 -> 861 (both interpreters); boundary stays 72.
- The note's "one file per commit" for step 5 and "one step per area" became 19 commits as listed.
- Validation focused suites used: tests/test_extraction_validation.py, tests/test_extraction_validation_pipeline.py, tests/test_targeted_verification.py, tests/products/test_validation_rules.py (about 28 s per interpreter).
- Evaluation readiness (provider-free) at HEAD: default run fingerprint de1c4be67588c64a, sanitized 0/40, private 0/25; --product commercial_auto b92c505194b64898, baseline_status compared; --product personal_auto 9cab6acbf771eb12, baseline_status baseline_unavailable.

Found in practice (Milestone 3d Phase 4, 2026-12-03):

- Oracle count grew 861 -> 1022 (both interpreters); boundary 72 -> 73.
- Try the scaffold only in a scratch copy (`git archive HEAD | tar -x -C <dir>`), never in the worktree; with example_product present, the oracles there give exactly 4 failures (placeholder + 3 pins) and 1 skip (the git-checkout-only test in test_import_boundary.py).
- Run tests/products alone as a check of order independence (it exposed the cached product digest in test_isolation).
- Evaluation: set ACCURACY_OUTPUT_DIR outside the repository to keep artifacts/ out of the worktree.
- The scaffold test takes about 6-8 s (it copies the library and runs subprocesses); the in-process contract probes need policyextract.products.__path__ cleanup.
- Frozen-value comparison base vs head: REPLAY_DIAGNOSTICS_DIR, ROWS_ORACLE_DIAGNOSTICS_DIR and GEMINI_ROWS_ORACLE_DIAGNOSTICS_DIR on a `git archive <base>` tree and on HEAD, both interpreters, then `diff -r`.

Found in practice (Milestone 4, 2026-12-04):

- Oracle count grew 1098 -> 1253 on 3.14.7; on 3.12.13 it was 1252 passed and 1 skipped (`test_the_schema_is_a_valid_draft_2020_12_schema` needed jsonschema, which only .venv had). After the 2026-12-04 follow-ups jsonschema is a locked dev dependency and the oracles give 1261 passed, 0 skipped on both. Boundary 73 -> 74.
- Isolated check: `.\.venv\Scripts\python.exe scripts\check_library_isolated.py --basetemp=<private dir>` (and the same with `.venv-ci`). It builds through build isolation (downloads hatchling) and installs the wheel's dependencies from the package index. Run the interpreters one after another: both use `artifacts/library-build`, `artifacts/library-venv` and `artifacts/library-tests`. Add `--unconstrained` to install without `requirements.lock`.
- The Purpose demo outside the repository: `python -m venv demo`, `demo\Scripts\python.exe -m pip install <wheel>`, then the `demo_extraction` one-liner; clear `PYTHONPATH` first. Without the lock it installs the newest pypdf and filelock.
- Frozen-value comparison: a `git archive fd3b5f23` tree and HEAD, each with `REPLAY_DIAGNOSTICS_DIR`, `ROWS_ORACLE_DIAGNOSTICS_DIR` and `GEMINI_ROWS_ORACLE_DIAGNOSTICS_DIR` on `tests/library/test_pipeline_replay.py tests/library/test_pipeline_rows.py tests/library/test_gemini_rows.py` (153 tests on both trees), then `diff -r`; expected difference only `config_fingerprint` in the 48 rows files.
- Values probe with `python -P` and `PYTHONPATH=<tree>;<tree>\tests`: `CACHE_VERSION`, `extraction_contract_fingerprint()`, `static_carrier_hints_digest()`, `product_module_identity(<product>)` (it returns a dict).
- Evaluation readiness with `ACCURACY_OUTPUT_DIR` outside the worktree and no `GEMINI_API_KEY`: the reports differ from fd3b5f23 only in `contract.config_fingerprint` and `contract.cache_version` (and the output paths).
- Count differences by file: `pytest tests/ -m "not e2e and not e2e_slow" --ignore=tests/test_accuracy.py --collect-only -q` on both trees, then compare node ids per file.
- The non-e2e closure takes about 10 minutes on 3.14 and 11 on 3.12; both run in parallel as background processes with separate `APP_LOG_DIR` and `--basetemp`.

## Validation and Acceptance

The plan is done when all of the following can be observed.

First, a wheel built by `scripts/build_library.py`, installed into a fresh virtual environment outside the repository on Python 3.11, 3.12 and 3.13 on Linux and Windows, passes the library test suite and prints a `PASS` demo line with no API key and no network access. CI shows this as the `library` job.

Second, with a real paid-tier Gemini key (or a Vertex project) and the maintainer's authorization, the README quickstart on a permitted declarations page returns an `ExtractionResult` whose `to_dict()` validates against `result.schema.json`, whose `contract` names the library version and models, and whose `disposition` is `REVIEW` with `UNEVALUATED_ROUTE` on any route the support matrix does not list as `SUPPORTED`.

Third, the web application behaves exactly as before: the replay hash, both products' request hashes and the closure suite are unchanged from Milestone 1 through Milestone 4, and an upload through Process Policies on the dev server shows the same fields and disposition.

Fourth, the data-handling tests prove that the library opens no sockets except through the provider object, leaves no files by default, and never writes the sentinel values into logs or observer events.

Fifth, `policyextract-eval init`, `check` and `run` work on a customer folder, and the generated support matrix lists every route with its measured counts and status, with every `SUPPORTED` route meeting the gate.

Finally, version 1.0.0 is published to the private index, signed, with an SBOM, a license, the documentation set and a changelog, and a design partner has run it.

Milestone 4 results (2026-12-04, HEAD d5dd39a5; values re-measured at 0a26ff89 after the maintainer follow-ups are given in brackets):

- `scripts/check_library_isolated.py`, Python 3.14.7 and 3.12.13 on Windows, tail:

      181 passed, 62 skipped in 14.49s   [0a26ff89: 187 passed, 62 skipped]
      disposition=PASS product=commercial_auto document_type=declarations_page coverages=3 provider_calls=1
      library isolated check: OK

  (18.15s on 3.12.13.) The 62 skipped tests need the application (7 whole modules and 54 `needs_app` tests); "all passed" in the acceptance text is read as "no failure". Earlier: `--unconstrained` on 3.12 and the locked check on 3.13.14 also passed (reported by the implementer, not re-run here).
- Installed wheel equals the source tree: CACHE_VERSION `v_auto_786a1127` [`v_auto_b8d93257`], fingerprint `cc67e3fbebde2be4` [`67359b84c12432e1`], hints `bff43b78d526`, commercial_auto `1.0.0 v_f6a8956e`, personal_auto `1.0.0 v_2de2e038`, version 0.1.0, fixture results commercial_auto_coi PASS a5a3f3813b03a7f7 [aaa4860b2d8f6256], commercial_auto_dec PASS f574baab50b99e82 [0fd385129b40eb62], personal_auto_dec PASS 1de063cdf2bc8752 [8acd6138beec659e] (they hash `result.to_dict()`, which carries the fingerprint).
- Purpose demo in fresh venvs outside the repository (3.14.7 and 3.12.13, no API key): `disposition=PASS product=commercial_auto document_type=declarations_page coverages=3 provider_calls=1`.
- Closure: 4357 passed, 36 skipped (3.14.7); 4356 passed, 37 skipped (3.12.13; the extra skip is the jsonschema test); 0 failed. [0a26ff89: 4366 passed, 36 skipped on both; +9 collected in tests/library/test_contract_fingerprint.py +6, tests/library/test_public_api.py +1, tests/test_cache_version.py +1, tests/test_library_packaging.py +1.] fd3b5f23: 4038 passed, 36 skipped on both. +319 collected: tests/test_extraction_entry_library.py +109, tests/library/test_public_api.py +103, tests/test_library_packaging.py +31, tests/test_library_docs.py +21, tests/library/test_testing_helpers.py +20, tests/library/test_isolation_markers.py +11, tests/library/test_contract_fingerprint.py +10, tests/test_cache_version.py +5, tests/library/test_runner_without_app.py +3, tests/test_documentation_contracts.py +3, tests/library/test_pdf_sandbox_library.py +2, tests/library/test_errors_config_logging.py +1, tests/library/test_import_boundary.py +1, tests/products/test_product_cache.py -1 (the dropped `personal_auto-validation/personal_auto.py` case).
- Oracles 1253 (3.14.7) / 1252 + 1 skipped (3.12.13); boundary 74 on both. [0a26ff89: oracles 1261 passed, 0 skipped on both; boundary 74.]
- Browser suite (`tests/e2e`, chromium, 3.14.7): 106 passed, 0 failed (106 at fd3b5f23); no server or browser process left running.
- Replay hash, both products' request hashes and the Gemini rows unchanged from fd3b5f23; run rows changed only in `config_fingerprint` (planned change (c), then the document_type follow-up: `75db43f33b818935` -> `cc67e3fbebde2be4` -> `67359b84c12432e1`).
- In the "First" paragraph, the `library` CI job and Python 3.11 / Linux are not yet observed; they run on the first push.

## Idempotence and Recovery

Every milestone is additive until its last commit: code moves behind shims, so any commit can be reverted alone without breaking callers. If a parity oracle fails after a move, do not update the frozen constant. Diff the generated prompt, schema or payload against the previous commit's (print both to files under `artifacts/` and compare), find the changed byte, and fix the move. Update a frozen constant only for an intentional, recorded change (for example the fingerprint change in Milestone 4), in its own commit, with the reason in the Decision Log.

`scripts/build_library.py` and `scripts/check_library_isolated.py` delete and recreate their folders under the ignored `artifacts/`, so they can be rerun freely. If the isolated check fails only on one operating system, record it under Surprises & Discoveries and fix or narrow the claim; never mark that platform as supported in the docs.

`CACHE_VERSION` changes in Milestones 2 and 3 rotate the local extraction cache once. That costs one fresh provider call per re-uploaded document and is otherwise harmless. Mention it in the pull request.

No step touches the database schema, Alembic migrations, production configuration or the GitLab mirror. If a step seems to need any of those, stop and record why in the Decision Log before continuing.

## Artifacts and Notes

The dependency evidence that motivated the boundary test, abbreviated from the survey (an AST walk of `modules/extraction`):

    non-extraction first-party modules reached: 41
      core.application.extraction_runs (562 lines) <- ['modules.extraction.pipeline']
      core.application.usage_service (323 lines) <- ['modules.extraction.entry', 'modules.extraction.gemini_transport', 'modules.extraction.pipeline']
      core.database (2068 lines) <- ['core.application.extraction_runs', 'core.application.usage_service', 'core.audit']
      core.policy_limits (419 lines) <- ['core.application.policy_normalization', 'core.extraction_canonical', 'modules.extraction.extraction_assembly']
    third-party reached includes: alembic, celery, sqlalchemy, loguru, google, pypdf, filelock

The last tracked sanitized baseline, for scale (five documents, Commercial Auto, now stale because the fixtures were removed):

    field_accuracy 0.971429, critical_scalars.accuracy 0.979592, coverage precision 0.9 recall 1.0,
    estimated_cost 0.014114 USD for 5 documents, p95_duration_ms 17304

The target three-line quickstart for the README:

    from policyextract import Extractor
    from policyextract.providers.gemini import GeminiProvider
    result = Extractor(GeminiProvider(api_key=KEY)).extract(open("dec.pdf", "rb").read(), product="commercial_auto")

## Interfaces and Dependencies

Runtime dependencies of the library: `pypdf` (BSD-3-Clause, 6.18.0 installed today) and `filelock` (MIT, 3.32.5). Optional extra `gemini`: `google-genai` (Apache-2.0, 2.25.0). Licenses were read from the installed package metadata on 2026-11-27; the Milestone 5 license check keeps them honest. Nothing else at runtime. Development and CI only: `build`, `pytest`, the SBOM generator, `pip-audit` and a license checker, all in `requirements-dev.txt`.

In `policyextract/hooks.py` (as built in Milestone 3a; the Decision Log says why these go past the first draft):

    Pricing = Mapping[str, float]     # USD per token: "input", "output", optional "cached_input"

    def token_cost_usd(pricing: Pricing, usage: TokenUsage | None) -> float: ...

    class UsageMeter(Protocol):
        def reserve(self, *, model: str, request_type: str, correlation_id: str | None) -> object | None: ...
        def settle(self, reservation: object, *, model: str, usage: TokenUsage | None,
                   request_type: str, correlation_id: str | None, status: str,
                   error_message: str | None = None, latency_ms: int | None = None) -> None: ...
        def release(self, reservation: object) -> None: ...
        def refused(self, *, model: str, request_type: str, correlation_id: str | None,
                    message: str) -> None: ...   # Milestone 3c; optional, called only when present
        def pricing(self, model: str) -> Pricing: ...

    class UnlimitedUsageMeter:   # __init__(self, *, pricing: Mapping[str, Pricing] | None = None)
    class InMemoryBudgetMeter:   # __init__(self, daily_limit_usd, cost_per_call_usd, *, pricing=None, today=<UTC date>)

    class RunObserver(Protocol):
        def run_started(self, info: RunInfo) -> object: ...
        def run_reference(self, run: object) -> int | str | None: ...
        def step(self, run: object, name: str, status: str, *,
                 metadata: Mapping[str, Any] | None = None, duration_ms: int | None = None) -> None: ...
        def event(self, run: object, name: str, *, status: str, level: str = "info",
                  duration_ms: int | None = None, metadata: Mapping[str, Any] | None = None,
                  message: str | None = None) -> None: ...
        def run_finished(self, run: object, outcome: str, *,
                         usage: Mapping[str, Any] | None, summary: Mapping[str, Any]) -> None: ...
        def run_failed(self, run: object, error_class: str, usage: Mapping[str, Any] | None) -> None: ...

    class ResultCache(Protocol):
        def get(self, key: str) -> dict | None: ...
        def put(self, key: str, value: dict) -> None: ...

    class FileResultCache:       # __init__(self, directory, ttl_hours=DEFAULT_CACHE_TTL_HOURS)  (24.0)

    @dataclass(frozen=True)
    class RunInfo:
        correlation_id: str
        file_sha256: str              # the document's SHA-256 hex digest, never the document
        user_product: str | None
        user_document_type: str | None
        contract_fingerprint: str
        actor_ref: str | None = None  # opaque host value, e.g. the app's user id as a string
        @property
        def file_sha256_short(self) -> str: ...   # first 12 hex characters, for events and logs

In `policyextract/config.py`: the frozen `ExtractorConfig` as the Milestone 3a text describes it, with defaults `max_pages=10`, `max_file_bytes=25 * 1024 * 1024`, `pdf_sandbox_timeout_seconds=60`, `pdf_sandbox_max_memory_mb=1024`, `request_timeout_seconds=120`, `max_output_tokens=32768`, `carrier_hints_path=None`, `allow_unevaluated_routes=False`, `reraise=()`.

In `policyextract/errors.py`: `ExtractionError` > `UnsupportedMediaError` > (`PageLimitExceeded`, `UnsafePdfError`); `ExtractionError` > `ProviderError` > `ProviderBudgetExceeded`.

In the application (`modules/extraction/host_hooks.py`, `modules/extraction/host_config.py`, added in Milestone 3a and wired in by 3b and 3c):

    class DatabaseUsageMeter:    # UsageMeter over UsageService and api_usage
        def __init__(self, usage_service: UsageService, *, session_factory: Callable[[], Session] | None = None,
                     daily_limit: float | None = None, reserved_cost: float | None = None) -> None: ...

    class DatabaseRunObserver:   # RunObserver over ExtractionRunService and persist_event; handle DatabaseRun(run_id, correlation_id)
        def __init__(self, session: Session, *, run_service: ExtractionRunService | None = None,
                     reraise: tuple[type[BaseException], ...] = (SoftTimeLimitExceeded,)) -> None: ...

    def app_extractor_config(env: Mapping[str, str] | None = None) -> ExtractorConfig: ...

Every metadata mapping passed to a hook contains only bounded, non-sensitive values: counts, codes, statuses, hashes and durations. The data-handling test enforces this.

In `policyextract/__init__.py`, the public surface:

    class Disposition(str, Enum): PASS = "PASS"; REVIEW = "REVIEW"; BLOCK = "BLOCK"

    @dataclass(frozen=True)
    class Finding:
        code: str; severity: str; field_path: str | None; entity_key: str | None; message: str

    @dataclass(frozen=True)
    class RoutingInfo:
        product: str | None; document_type: str; goal: str | None
        product_source: str           # "user", "text_hint", "classifier", "fallback"
        classifier_disagreement: bool

    @dataclass(frozen=True)
    class Usage:
        provider_calls: int; input_tokens: int; output_tokens: int; cached_input_tokens: int
        retries: int; latency_ms: int

    @dataclass(frozen=True)
    class ContractIdentity:
        library_version: str; contract_version: str; routing_model: str; extraction_model: str
        thinking_level: str; fingerprint: str

    @dataclass(frozen=True)
    class ExtractionResult:
        payload: Mapping[str, Any]
        extractable: bool
        disposition: Disposition
        findings: tuple[Finding, ...]
        routing: RoutingInfo
        usage: Usage
        contract: ContractIdentity
        policy: CanonicalPolicyContent | None
        def to_dict(self) -> dict[str, Any]: ...

    class Extractor:
        def __init__(self, provider: ExtractionProvider, *, config: ExtractorConfig | None = None,
                     usage_meter: UsageMeter | None = None, observer: RunObserver | None = None,
                     cache: ResultCache | None = None) -> None: ...
        def extract(self, pdf_bytes: bytes, *, product: str | None = None,
                    document_type: str | None = None, force_refresh: bool = False,
                    correlation_id: str | None = None,
                    progress: Callable[[str], None] | None = None) -> ExtractionResult: ...

    def result_json_schema() -> dict[str, Any]: ...
    def support_matrix() -> Mapping[RouteKey, SupportEntry]: ...   # from Milestone 5

Added in Milestone 5b (`ExtractionResult` gains `run_status` and `evidence`; `Finding` gains `component` and `category`):

    class RunStatus(str, Enum): SUCCESS = "SUCCESS"; PARTIAL = "PARTIAL"; FAILURE = "FAILURE"; SKIPPED = "SKIPPED"

    class GroundingStatus(str, Enum):
        EXACT = "EXACT"; NORMALIZED_EXACT = "NORMALIZED_EXACT"; FUZZY = "FUZZY"
        UNGROUNDED = "UNGROUNDED"; NOT_GROUNDABLE = "NOT_GROUNDABLE"

    @dataclass(frozen=True)
    class FieldEvidence:
        field_path: str                  # e.g. "vehicles[0].vin"
        source: str                      # "content_text" | "form_field" | "xfa" | "ocr"
        page: int | None
        bbox: tuple[float, float, float, float] | None   # left, top, right, bottom
        coord_origin: str | None         # "top_left" or "bottom_left", relative to page_box
        page_box: str | None             # "CropBox" or "MediaBox"
        char_start: int | None           # into the original, not the normalized, page text
        char_end: int | None
        status: GroundingStatus

    # policyextract/normalize/<type>.py, one module per value type (vin, money, limits,
    # dates, zip, state, phone, fein, naic):
    def compact(raw: str) -> str: ...
    def validate(raw: str) -> NormalizedValue: ...    # raises InvalidFormat / InvalidLength /
                                                      # InvalidChecksum / InvalidComponent
    def is_valid(raw: str) -> bool: ...
    def format(value: NormalizedValue) -> str: ...

    @dataclass(frozen=True)
    class NormalizedValue:
        value: Any                       # never a guess
        level: str                       # "possible" | "valid"
        reason_code: str | None          # set when level is "possible"
        normalizer_version: str          # also covers any reference-data version used

New `ExtractorConfig` fields: `require_grounding: bool = True` and the named resource caps (`max_pdf_objects`, `max_decompressed_stream_bytes`, `max_image_pixels`, `max_native_text_chars`, per-stage and whole-run deadlines).

In `policyextract/providers/gemini.py` (as built in Milestone 3c; needs the `gemini` extra):

    class GeminiTransportError(ProviderBudgetExceeded): ...   # budget refusal and exhausted retries

    class GeminiProvider:   # implements ExtractionProvider
        def __init__(self, api_key: str | None = None, *, usage_meter: UsageMeter | None = None,
                     request_timeout_seconds: float = 120, max_output_tokens: int = 32768,
                     client: Any = None, daily_budget_usd: float | None = None) -> None: ...
                     # api_key required unless client is injected; timeout must be >= 0.001 s
        def retries_for(self, correlation_id: str) -> int: ...
        def last_call_retries(self) -> int: ...        # the calling thread's most recent call
        def _record_telemetry(self, event_name: str, **kwargs) -> None: ...  # no-op; host override
        # plus upload_document, delete_document, provider_file_name, generate_structured
        @classmethod   # Milestone 6, not built yet
        def vertex(cls, *, project: str, location: str, credentials: Any = None, **kwargs) -> "GeminiProvider": ...

No public observer hook (Milestone 4 decision); `_record_telemetry` stays a private host override.

The names `ExtractionProvider`, `StructuredGenerationRequest`, `StructuredGenerationResult`, `TokenUsage` and `OpaqueDocumentReference` keep their current definitions, moved to `policyextract/providers/base.py` and re-exported from `policyextract.providers`.

In `policyextract/catalog/types.py` (Milestone 3d Phase 2; frozen dataclasses):

    class AttachLevel(StrEnum)            # POLICY is the only level used today
    class LimitTermKind(StrEnum)
    class LimitTerm:        kind: LimitTermKind; unit: "money" | "percent" | "days" | "count" = "money"; legacy_key: str | None
    class LimitShape:       name; legacy_structure; required: tuple[LimitTerm, ...]; optional: tuple[LimitTerm, ...];
                            legacy_allowed_structures; descriptor_allowed; deductible_required; rules
                            terms(), legacy_allowed_limits(), accepted_structures()
    class CoverageDefinition: code; family; display_name; shape: LimitShape; line_tag; legacy_registry_index;
                            concept=""; kind="coverage"; prompt_aliases; normalization_aliases; audit_patterns;
                            candidate_patterns; requires_limit: bool | None; default_levels; superseded_by;
                            presentation_key; legacy_vocabulary_index; legacy_alias_index
    HookRef = str           # "policyextract.module:attribute"
    class CoverageUsage:    code; levels; shape_override: LimitShape | None; product_aliases
    class LineUsage:        line_id; lines_kind: "personal" | "commercial"; risk_units; coverages: tuple[CoverageUsage, ...]
    class LegacyConstraint: allowed_families; forbidden_codes; as_legacy_dict()
    class ProductManifest:  product_id; version; status: "enabled" | "legacy_stub";
                            composition: "monoline" | "package" | "bundle"; lines; capabilities; validators: tuple[HookRef, ...];
                            verifier: HookRef | None; naic_toi_hint; legacy_constraint; legacy_vocabulary_codes; usages()
    def parse_semver(text: str) -> tuple[int, int, int]
    def read_version_file(package: str) -> str

In `policyextract/catalog/__init__.py`: `CATALOG_VERSION = "1.0.0"`, `iter_families() -> tuple[(module name, definitions), ...]`. Shapes in `policyextract/catalog/shapes.py`; definitions in `policyextract/catalog/families/<family>.py` as `DEFINITIONS`.

In `policyextract/registry/` (`__init__.py`, `builder.py`, `legacy_views.py`):

    class RegistryConflictError(ValueError)   # message names both modules; .modules
    class ProductRegistry:   definition(code), manifest(product_id), enabled_product_ids()
    def build_registry(families, manifest_sources, *, catalog_version) -> ProductRegistry
    def default_manifest_sources()            # personal_auto, commercial_auto, legacy_stubs
    def default_registry() -> ProductRegistry # lru_cache; built at import of the ontology
    build_coverage_registry, build_policy_type_constraints, build_auto_policy_types,
    build_extraction_vocabulary, build_alias_map    # legacy views, equal to the 46ea1b1c snapshot

Per product: `policyextract/products/<product>/manifest.py` exports `PRODUCT_ID`, `MANIFEST`, `MANIFESTS`; `VERSION` holds the semver. Profiles gain `full_policy_prompt_spec() -> FullPolicyPromptSpec` (`policyextract/prompting/prompts.py`).

In `policyextract/pipeline/cache_version.py`:

    PRODUCT_MODULE_KEY = "product_module"
    def product_module_identity(product_id: str | None) -> dict[str, str] | None   # {product, version, cache_version}

Evaluation: `scripts/run_extraction_evaluation.py [--product <registered product>]`; baselines `tests/accuracy_baselines/<product>.json`.

No new runtime dependencies.

Milestone 3d Phase 3 additions:

- policyextract/registry/capabilities.py: has_capability(policy_type, flag) -> bool, schema_family(policy_type) -> str | None, lines_kinds(policy_type) -> frozenset[str]; unknown flags refused at build.
- ProductManifest gains capabilities, schema_family (stubs), unconstrained_vocabulary_codes (stubs).
- policyextract/registry/text_hints.py (PolicyTextHint, matcher); products/product_profiles.py: POLICY_LINE_HINTS, match_policy_text_hint, policy_text_hints_json (re-exported by the app shim).
- policyextract/products/legacy_stubs/prompts.py (SCOPE_BLOCKS), legacy_stubs/routing.py, personal_auto/routing_hints.py.
- policyextract/validation/rules.py (ProductRules and shared rules); ontology: CoverageCheck, COVERAGE_REASON_* (7), COVERAGE_REJECTION_REASON_MARKERS, coverage_rejection_reason_code.
- policyextract/pipeline/cache_version.py: PRODUCED_BY_KEY ("produced_by", re-exported by modules/extraction/cache_version.py), _SHARED_CROSS_PRODUCT_LOOKUPS; result payload may carry product_module.produced_by (only on runs routed to one product module and classified as another without a user selection; no replay case does).
- modules/extraction/evaluation/contract.py: _product_manifest_fingerprint(product).
- Milestone 4 dependency: the wheel must ship product sources (file hashing and inspect.getsource of routing hooks).

Milestone 3d Phase 4 additions:

- scripts/new_product.py (app-side tooling; stdlib + policyextract only; the library never imports it):
  `python scripts/new_product.py <product_id> [--dry-run] [--root PATH] [--replace-legacy-stub]`; rc 0 on success, non-zero with "new_product: refused: ..." on stderr when refused. Module API: INITIAL_VERSION = "0.1.0", MAX_PRODUCT_ID_LENGTH = 40, PLACEHOLDER_REASON_CODE = "VALIDATORS_NOT_WRITTEN", PINNED_TESTS, CATALOG_VALUE_OWNERS, product_id_syntax_problems(id) -> list[str], product_id_problems(id, known, *, replace_legacy_stub=False) -> list[str], KnownNames.from_library(), shared_literal_hits(library_dir, id), shared_name_note(library_dir, id, *, dry_run), planned_files(id) -> dict[str, str], existing_targets(root, id), check_root(root), load_library(root), write_files(root, id, files), next_steps(id, known, *, replace_legacy_stub), scaffold(...), main(argv) -> int.
- tests/products/package_contract.py (test helper, stdlib imports at top; CLI `python -P tests/products/package_contract.py <root> <packages...>` prints JSON {package: {state, problems}}): STATES = ("enabled", "legacy_stubs", "disabled"), discover_product_packages(products_dir), package_contract(...), run_package_contract(root, packages, python=sys.executable) -> dict, contract_problems(product, profile, registry), schema_problems, response_schema_problems, hook_problems, validator_problems, profile_problems, resolve_hook, minimal_payload, REQUIRED_HOOKS, RESULT_VERIFICATION_HOOKS, routing_module_problems, static_problems, outside_references, routing_hint_problems.
- tests/products/test_shared_code_names.py: disabled_package_ids(products_dir) -> frozenset[str]; unexpected_names() includes disabled ids by default. tests/products/test_validation_rules.py: reason_text_readers(library_root). tests/products/test_product_boundaries.py: product_packages() delegates to discover_product_packages.
- Product package convention now enforced: profile.py exports <PRODUCT_ID upper>_PROFILE; VERSION is semver and equals every manifest version.
- No new manifest status, registry function or library module; no new runtime dependency.

Milestone 4 as built (where this differs from the public surface described above, this text is the as-built one):

In `policyextract/errors.py` (Milestone 4): `ExtractionError` > `InvalidRequestError` (also a `ValueError`); `ExtractionError` > `UnsupportedMediaError` > (`PageLimitExceeded`, `UnsafePdfError`); `ExtractionError` > `ProviderError` > `ProviderBudgetExceeded`.

In `policyextract/result.py` (re-exported from `policyextract`):

    class Disposition(str, Enum): PASS = "PASS"; REVIEW = "REVIEW"; BLOCK = "BLOCK"

    @dataclass(frozen=True)
    class Finding:
        code: str; severity: str; field_path: str | None; entity_key: str | None; message: str
        def to_dict(self) -> dict[str, str | None]: ...

    @dataclass(frozen=True)
    class RoutingInfo:
        product: str | None; document_type: str; goal: str | None
        product_source: str           # "user", "text_hint", "classifier", "fallback" (definitions in the Decision Log)
        classifier_disagreement: bool
        def to_dict(self) -> dict[str, Any]: ...

    @dataclass(frozen=True)
    class Usage:
        provider_calls: int; input_tokens: int; output_tokens: int; cached_input_tokens: int
        retries: int; latency_ms: int
        def to_dict(self) -> dict[str, int]: ...

    @dataclass(frozen=True)
    class ContractIdentity:
        library_version: str; contract_version: str; routing_model: str; extraction_model: str
        thinking_level: str; fingerprint: str
        def to_dict(self) -> dict[str, str]: ...

    def contract_identity() -> ContractIdentity: ...

    @dataclass(frozen=True)
    class ExtractionResult:
        payload: Mapping[str, Any]
        extractable: bool
        disposition: Disposition
        findings: tuple[Finding, ...]
        routing: RoutingInfo
        usage: Usage
        contract: ContractIdentity
        policy: CanonicalPolicyContent | None = None      # not yet a stable type
        product_data: Mapping[str, Any] | None = None     # reserved (answer 9), always None
        def to_dict(self) -> dict[str, Any]: ...
            # {"schema_version": "policyextract-result/v1", "library_version", "contract",
            #  "routing", "disposition", "extractable", "findings", "usage", "payload", "product_data"}
        @classmethod
        def from_dict(cls, data: Mapping[str, Any]) -> ExtractionResult: ...

    def result_json_schema() -> dict[str, Any]: ...   # checked in as policyextract/resources/result.schema.json

In `policyextract/api.py`:

    class Extractor:
        def __init__(self, provider: ExtractionProvider, *, config: ExtractorConfig | None = None,
                     usage_meter: UsageMeter | None = None, observer: RunObserver | None = None,
                     cache: ResultCache | None = None) -> None: ...   # TypeError when provider is None
        @property
        def config(self) -> ExtractorConfig: ...
        def extract(self, pdf_bytes: bytes, *, product: str | None = None,
                    document_type: str | None = None, force_refresh: bool = False,
                    correlation_id: str | None = None,
                    progress: Callable[[str], None] | None = None) -> ExtractionResult: ...
        # host seams, not public, not covered by semver:
        def _new_pipeline(self, provider: ExtractionProvider) -> ExtractionPipeline: ...
        def _run_pipeline(self, pipeline: ExtractionPipeline, pdf_bytes: bytes,
                          progress: Callable[[str], None] | None, **options: Any
                          ) -> tuple[dict | None, dict | None, str | None]: ...

    @dataclass(frozen=True)
    class PipelineOutcome:
        error_class: type[ExtractionError] | None = None; reason_code: str | None = None
    def classify_pipeline_error(error: str) -> PipelineOutcome: ...

`usage_meter` on `Extractor` prices tokens only; budgets are enforced by the meter given to the provider. `ExtractorConfig.request_timeout_seconds` and `max_output_tokens` are only `GeminiProvider`'s defaults; `max_file_bytes` is enforced by `Extractor.extract`.

In `policyextract/pdf/ops.py`: `PdfProcessor(file_bytes: bytes, *, document: SandboxedPdf | None = None, config: ExtractorConfig | None = None)`; the first read uses `config.max_pages`, `pdf_sandbox_timeout_seconds` and `pdf_sandbox_max_memory_mb`.

In `policyextract/contract.py`: `extraction_contract_fingerprint()` = first 16 hex of sha256 of `EXTRACTION_CONTRACT_VERSION | ROUTING_MODEL | EXTRACTION_MODEL | THINKING_LEVEL | static_carrier_hints_digest() | LIBRARY_VERSION | CATALOG_VERSION | "<id>=<version>,..." (enabled products sorted) | classifier policy_type enum joined by commas | classifier document_type enum sorted and joined by commas` (`67359b84c12432e1` at 0.1.0).

In `policyextract/testing/` (shipped):

    REPLAY_DOCUMENT_TOKEN, REPLAY_LATENCY_MS, REPLAY_TOKEN_USAGE
    class ReplayProvider            # moved from tests/library/support/replay_provider.py
    def build_text_pdf(lines) -> bytes   # moved from tests/library/support/synthetic_pdf.py
    REPLAY_FIXTURE_NAMES = ("commercial_auto_dec", "commercial_auto_coi", "personal_auto_dec")  (order as in replay_fixtures.py)
    @dataclass(frozen=True) class ReplayFixture   # pdf_lines, request type, pinned product and document type, response
    def replay_fixture(name: str) -> ReplayFixture: ...
    def replay_fixture_text(file_name: str) -> str: ...
    DEMO_FIXTURE
    def demo_result(*, usage_meter: UsageMeter | None = None) -> ExtractionResult: ...
    def summarize(result: ExtractionResult) -> str: ...
    def demo_extraction() -> str: ...   # "disposition=PASS product=commercial_auto document_type=declarations_page coverages=3 provider_calls=1"

In the application: `modules/extraction/pipeline.ExtractionPipeline.__init__(self, session, *, provider, usage_service=None, config=None, usage_meter=None, observer=None)`; `modules/extraction/entry.process_pdf(...)` signature unchanged, returns the plain `(data, usage, error)` tuple.

Packaging: `packaging/policyextract/pyproject.toml` (hatchling>=1.27; `requires-python = ">=3.11"`; `filelock>=3.32.5`, `pypdf>=6.18.0`; extras `gemini = ["google-genai>=2.25.0"]`, `eval = []`; `license = "LicenseRef-Proprietary"`; classifier `Private :: Do Not Upload`; `[tool.hatch.version] path = "policyextract/__init__.py"`). Scripts: `python scripts/build_library.py` (prints the wheel path), `python scripts/check_library_isolated.py [--unconstrained] [pytest args]`. Development dependency: `build>=1.2,<2` (lock `build==1.6.1`, `pyproject-hooks==1.3.3`). No new runtime dependency.

## Maintainer actions (manual, outside the code)

These are the steps only the repository owner can take. The pure-move milestones (2, 3a, 3b and 3c) do not wait for them. Milestone 3d and the per-product evaluation do.

Needed now, after the 2026-11-28 rescope:

A. Put your product and coverage design resources somewhere I can read them, and tell me where. The suggestion is the gitignored `work/product-design/`. Milestone 3d starts by reading them.
B. Done (2026-11-28): other company projects get the library from a GitHub release wheel.
C. If the design work should look at production data (for example which coverage codes and product types actually occur), say so explicitly. Only counts are reported.
D. Name the next products after the two auto products, in order, so the design note covers them.

Not planned after the rescope: the business and legal items that were 1 to 6 (code ownership for sale, commercial license, product name and trademark, a customer distribution channel, a lawyer's review of buyer-facing wording, security questionnaires). Item 7 stays as a standing rule: never put ACORD forms, or close copies of them, into fixtures or the library.

Documents and evaluation, needed before a product's quality can be measured (this is the largest time cost):

8. Get authorization to use real documents for evaluation: the company's permission, and confirmation that this use fits your customers' privacy notices. Private holdout documents stay in the folder named by `EXTRACTION_PRIVATE_ACCURACY_ROOT`, outside the repository.
9. (Optional internal quality bar after the rescope.) For each route you want supported, collect at least 40 documents to de-identify for the sanitized tier and 25 real documents for the private holdout, from at least 8 carriers. Review the golden values (the correct answers) for each, and promote the sanitized ones with `scripts/promote_evaluation_fixture.py` (dry run first, then `--apply`). As a rough estimate, de-identifying and reviewing one document takes 20 to 40 minutes, so one route takes about 25 to 45 hours of your time. Start with Commercial Auto declarations pages, which has the most existing code.
10. (Optional after the rescope; there is no public gate.) Confirm or change the proposed release gate (40 plus 25 documents, 8 carriers, critical-scalar accuracy at least 0.97, PASS precision at least 0.99), and say whether the app should keep `allow_unevaluated_routes=True` after the library lands.
11. Authorize each live evaluation run in chat, with a cost cap (`ACCURACY_MAX_PROVIDER_COST_USD`), and supply a paid-tier Gemini key. For Milestone 6, supply a Google Cloud project with Vertex AI enabled, its region, and a service account. At the last measured rate of about 0.003 USD per document, a 65-document run costs well under one dollar per model. (After the rescope, the Vertex AI project is no longer needed: Milestone 6 is not planned.)
12. Choose the product order for Milestone 7 and the document-type order for Milestone 8, or accept the proposed defaults.

Repository and process:

13. Approve, or reject with a reason, the three AGENTS.md amendments in the Milestone 4 pull request: the packaging `pyproject.toml`, the provider rule wording, and the code map entry.
14. Review and merge each milestone's pull request. Syncing `main` to the GitLab mirror (which deploys production) stays your explicit go-ahead, as it is today. The plan is designed so the IT team's Docker build needs no change; if that ever turns out to be wrong, the request to IT goes through you.
15. (Not planned after the rescope.) Find one or two design partners, agencies or insurers willing to trial a pre-1.0 version on their own documents under a pilot agreement. Their routes, providers and document types should drive the Milestone 7 and 8 order.

Robustness work (Milestones 5b and 5c):

16. Decide whether the app should adopt grounding (`require_grounding=True`) once Milestone 5b lands. It will move some results that pass today to `REVIEW`; the robustness report and a dry run on recent uploads will show how many.
17. Approve downloading public hostile-PDF corpora (pdf.js test files, SafeDocs UNSAFE-DOCS, the veraPDF corpus) onto a disposable Linux CI runner. They are never committed, never shipped, and never sent to an AI provider.
18. (Only if Milestone 5c runs.) Decide whether scanned-page OCR (an optional `ocr` extra with RapidOCR and Tesseract) is in scope for version 1.0. If it is, get a legal read on any LGPL code bundled in OCR or imaging wheels (for example FFmpeg inside OpenCV wheels) before adopting it.
19. Before shipping any offline VIN decoding data: NHTSA's vPIC database download states no license, so get written confirmation from NHTSA that it may be redistributed, or ship only a downloader that customers run themselves.
20. (Low priority for an internal library.) Ask your lawyer whether reading data from a customer's already-licensed, filled ACORD forms needs anything beyond the customer's own ACORD license. The library will never ship ACORD forms, layouts or code lists.

Revision note, 2026-11-27: first version of this plan, written from a survey of the current `main`-based working tree, at the maintainer's request for a plan to turn the extraction pipeline into a commercially usable library, ending with the manual steps the maintainer must take.

Revision note, 2026-11-28: the maintainer asked to make the library as robust as possible and to learn from other open-source projects. This revision adds Milestone 5b (robustness hardening, defined as 100% defined outcomes within fixed caps), Milestone 5c (a measured text-first prototype with optional two-engine OCR), the run-status, grounding, provenance and normalizer interfaces, the library choices and rejections with reasons, the survey's surprises, and maintainer actions 16 to 20. It also records the decisions not to rewrite in Rust and not to reimplement MuPDF. Earlier on the same day, Milestone 1 progress, the review results and the PR were recorded.

Revision note, 2026-11-28 (rescope): the maintainer clarified, in a side conversation forked from this session, that the library is for the company's own insurance projects, not for sale, and that it must be cleanly modular per product, with coverage types defined inside it. The revision:
- rewrote the title, Purpose and scope of "complete";
- reduced Milestones 5, 5b and 9, made 5c optional, and marked Milestone 6, the commercial work and maintainer actions 1 to 6 as not planned;
- added Milestone 3d (product modules and coverage catalog), which opens with an investigation and a prototype on the two auto products;
- recorded the distribution recommendation (a GitHub release wheel now, the GitLab registry only with the IT team's OK, a separate repository later);
- folded the Personal Auto plan into Milestone 3d;
- replaced the maintainer's first actions with what Milestone 3d needs now (items A to D).
Milestone 2 stays a pure move and resumes unchanged.
