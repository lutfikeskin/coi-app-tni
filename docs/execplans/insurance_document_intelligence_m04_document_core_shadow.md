# Run M04 post-baseline document-core shadow observation

This ExecPlan is a living document. Maintain it according to [`.agent/PLANS.md`](../../.agent/PLANS.md). M04 has a `shadow` authority effect only: Gemini remains the sole authoritative extraction baseline and rollback path. No document-core representation may affect a canonical policy save, policy revision, extraction run, extracted field, document, page, region, candidate, evidence record, or UI response.

## Purpose / Big Picture

M04 adds a deliberately narrow observation after a successful Gemini extraction. With `DOCUMENT_CORE_MODE=shadow`, the application parses the same PDF once locally into the provider-neutral in-memory representation and logs only a safe aggregate page-count comparison. With the default `disabled` mode, it does not invoke document-core work or emit shadow telemetry. In both modes the caller receives the original Gemini `(data, usage_metadata, error_message)` tuple unchanged.

This makes a native-PDF representation observable without authorizing it to save policy data or replace Gemini. A test can demonstrate the boundary by injecting a successful baseline and a local representation with a matching or mismatching page count, then asserting that one log-only aggregate event is emitted and the exact baseline tuple is returned.

## Progress

- [x] (2026-08-04 14:36Z) Created the M04 governance plan and index row after confirming this milestone branch descends from `new-extraction-pipeline`.
- [x] (2026-08-04 16:52Z) Preserved pre-governance commit `84d7eed` unchanged. It supplied the provider-neutral input contracts, local processor, and strict mode parser; it was not reverted, amended, reset, rebased, or treated as a promotion.
- [x] (2026-08-04 15:55Z) Committed the historical governance documents alone as `2ab6951` before runtime work. The historical governance state correctly recorded that `84d7eed` preceded it.
- [x] (2026-08-04 16:00Z) Implemented the disabled-by-default post-baseline shadow runner, service/runtime/job/Streamlit mode propagation, focused tests, and user-facing documentation in the second reviewable change.
- [x] (2026-08-04 19:20Z) Repaired accepted findings M04-R2 and M04-R3 in a forward-only corrective change: the exact valid configuration-fingerprint telemetry key survives production redaction, and local PyMuPDF parsing now has fixed byte/page/text/word/region/block limits with stable shadow failure containment.
- [x] (2026-08-04 19:30Z) Ran the task-packet focused baseline/runtime/job/telemetry suite with the dedicated interpreter: `114 passed`.
- [x] (2026-08-06 12:50Z) Rebased `extract/04-document-core-shadow` onto `new-extraction-pipeline` tip `58b414d` (pre-rebase tip `e551a58`; post-rebase tip `f60112c`). Deterministic non-accuracy/non-E2E suite: `1013 passed, 14 skipped, 0 failed`. Focused `tests/test_document_core_shadow.py`: `18 passed`. The prior six failures disappeared via rebase alone (NEP suite-green hygiene); no application-code deviation.
- [x] (2026-08-06 12:50Z) Independent review gate updated to the five-role workflow (Tester → Reviewer → human merge). Legacy specialist agent roles are not required.

## Surprises & Discoveries

- Observation: commit `84d7eed` preceded M04 governance and introduced `SourceDocumentInput`, `process_document_core`, and `DOCUMENT_CORE_MODE` parsing.
  Evidence: `git show --stat 84d7eed` names `core/document_intelligence_contracts.py`, `modules/extraction/document_core_processor.py`, and `core/platform/config.py`; the commit remains intact in history below `2ab6951`.

- Observation: the Gemini baseline returns no page count in its public tuple, although its existing `PdfProcessor` supplies the native baseline page fact internally.
  Evidence: `modules/extraction/pipeline.py:97` calls `PdfProcessor.get_page_count()` for baseline telemetry, while `process_pdf` returns only `(data, usage_metadata, error_message)` at `modules/extraction/pipeline.py:426`.

- Observation: generic telemetry redaction correctly treats a 64-hex configuration digest as API-key-shaped and therefore redacts it before the structured production log is emitted.
  Evidence: before M04-R2, `core.telemetry.redact_value` applied `API_KEY_RE` to M04's `configuration_fingerprint`; the focused production `log_event` integration test now proves the exact named valid fingerprint is retained while an identical digest under `unapproved_digest` remains `[REDACTED]`.

- Observation: the existing upload security gates already establish a 25 MiB source-byte and 500-page convention, but the initial local PyMuPDF processor had no representation-specific ceilings.
  Evidence: `core/application/pdf_upload.py` defines `DEFAULT_MAX_PDF_BYTES = 25 * 1024 * 1024` and `DEFAULT_MAX_PDF_PAGES = 500`; the original `modules/extraction/document_core_processor.py` iterated every page and retained all native text/word regions.

## Decision Log

- Decision: retain the exact historical governance wording in commit `2ab6951`, then update this living plan in the implementation commit after the parent-session approval.
  Rationale: the first commit had to contain only the existing governance files and accurately state that `84d7eed` preceded governance; the approved forward-only packet now authorizes this bounded implementation without rewriting history or implying that `84d7eed` should be reverted.
  Date/Author: 2026-08-04 / Worker.

- Decision: use `core/application/document_core_shadow.py` as a typed, session-free runner and return `DocumentCoreShadowOutcome` rather than document-core data.
  Rationale: this confines native parsing, comparison, and log-only aggregate telemetry outside the Gemini contract and prevents representation data from reaching callers or persistence services.
  Date/Author: 2026-08-04 / Worker.

- Decision: compare only page counts by using the baseline's existing `modules.extraction.pdf_ops.PdfProcessor` and `len(DocumentRepresentation.pages)`.
  Rationale: baseline field values are authoritative Gemini output and must not be inspected or compared in M04. Page counts are the only approved aggregate fact.
  Date/Author: 2026-08-04 / Worker.

- Decision: emit `core.telemetry.log_event` directly with a fixed metadata allowlist and catch telemetry errors.
  Rationale: M04 requires log-only, non-durable observation. No `persist_event`, session, transaction, correlation ID, source identity, text, geometry, provider payload, or exception detail is passed to telemetry.
  Date/Author: 2026-08-04 / Worker.

- Decision: route the validated setting through `RuntimeSettings`, `AppRuntime.extraction`, `AppRuntime.extraction_job_executor`, and `ExtractionJobExecutor`; Streamlit reads this setting only from secrets/environment.
  Rationale: direct construction defaults to disabled, while shared runtime construction gives Streamlit and production workers identical explicit mode injection without a browser control or session-state setting.
  Date/Author: 2026-08-04 / Worker.

- Decision: allow a configuration fingerprint through telemetry only when metadata uses the exact `configuration_fingerprint` key and the value is a full 64-hex SHA-256 digest.
  Rationale: the processor configuration digest is required to attribute bounded shadow behavior but is not source identity. Exact-key and full-digest checks retain it through real `log_event` redaction without allowing arbitrary hash-shaped metadata or weakening API-key redaction.
  Date/Author: 2026-08-04 / Worker.

- Decision: use M04-local fixed limits of 25 MiB input, 500 pages, 1,000,000 native-text and region-text characters per document (100,000 each per page), 50,000 word regions (10,000 per page), and 10,000 blocks (2,000 per page).
  Rationale: byte/page limits align with the existing secure upload convention. The lower text and geometry ceilings bound the extra in-memory representation, fail before iterating words into regions or retaining a page, and keep shadow work conservative without altering upload or Gemini acceptance policy.
  Date/Author: 2026-08-04 / Worker.

- Decision: keep M04 scoped to expose-only page-count shadow telemetry; defer AGENTS.md Milestone 4 “persist or expose” persistence of pages/regions to a later explicitly approved Path B slice.
  Rationale: the accepted M04 ExecPlan deliberately exposes aggregate page-count observation only. Full document-core persistence would expand authority surface and schema writers beyond this close-out; record the CONFLICT as an explicit deferral rather than claiming AGENTS Milestone 4 fully complete.
  Date/Author: 2026-08-06 / Worker (M04-CLOSE-A).

- Decision: close M04 verification against the five-role Tester/Reviewer workflow after rebasing onto the green NEP tip `58b414d`.
  Rationale: specialist Orchestrator-era roles were removed on NEP; Tester and Reviewer cover independent verification and adversarial review, with human merge ownership.
  Date/Author: 2026-08-06 / Worker (M04-CLOSE-A).

## Outcomes & Retrospective

Implementation establishes a one-way, post-baseline observation boundary. Gemini's public call and tuple semantics remain unchanged, and a no-error baseline is the only condition that can start local processing. The local result exists only while the runner calculates aggregate page counts. The runner does not own a database session or transaction and its only output is a typed safe aggregate outcome; `ExtractionService` ignores that outcome and returns the same baseline tuple.

The corrected processor now loads pages by bounded index rather than unbounded document iteration. It checks input bytes and page count before page loading; checks native text before requesting words; checks word and region-text counts before constructing `DocumentRegion` objects; checks block count before retaining `DocumentPage`; and best-effort closes the PyMuPDF document. Any parser/limit/close-adjacent failure is reduced to `DocumentCoreProcessorError` and then to the existing `document_core_processing_failed` shadow outcome. The processor fingerprint covers this exact bounded configuration and production `log_event` retains it only under the exact valid named key.

M04-CLOSE-A (2026-08-06): rebased onto `new-extraction-pipeline` `58b414d`. Focused shadow tests `18 passed`; deterministic suite `1013 passed, 14 skipped, 0 failed`. Persistence of pages/regions remains deferred (Path B). Independent Tester and Reviewer must still confirm before human merge; this Worker does not merge or force-push.

The work intentionally does not establish accuracy metrics beyond page-count agreement, durable telemetry, OCR, retries, candidate generation, page/region persistence, UI evidence, or any authority path.

## Context and Orientation

`core/extraction_service.py` is the shared entry point for callers that need the one-shot Gemini pipeline. It delegates to `modules/extraction.pipeline.process_pdf`, which owns Gemini upload, routing, caching, persistence, and the normal result tuple. “Baseline” means that existing Gemini path. “Authoritative” means a result can alter the canonical saved policy; M04 never has that authority.

`core/document_intelligence_contracts.py` contains immutable provider-neutral in-memory document types. `modules/extraction/document_core_processor.py` uses local PyMuPDF parsing to build those types. It takes no runtime input configuration: M04 constants limit input to 25 MiB and 500 pages, native text and word-region text to 1,000,000 characters each per document and 100,000 each per page, word regions to 50,000 per document and 10,000 per page, and blocks to 10,000 per document and 2,000 per page. `core/application/document_core_shadow.py` is the M04 boundary: it has no session argument, calls the existing local `PdfProcessor` only for the aggregate baseline-native page count, calls the bounded `process_document_core` once, then emits a safe log-only aggregate event. It catches processing and telemetry failures.

`core/platform/config.py` parses only `disabled` and `shadow`. `core/platform/runtime.py` constructs `ExtractionService` and `ExtractionJobExecutor` with that setting. `core/platform/streamlit_adapter.py` accepts it only from Streamlit secrets or the process environment; no browser session state or UI control selects it. `core/application/extraction_jobs.py` passes the setting through the durable worker's existing baseline service path. That existing job flow has its own durable work, but M04 opens no additional database transaction and performs no persistence.

## Plan of Work

The implementation adds `DocumentCoreShadowOutcome`, a frozen typed aggregate outcome. On success it holds only aggregate page counts, their `match` or `mismatch` comparison, duration, and processor identity/version/configuration fingerprint. It always marks field comparison as unavailable in telemetry. On a local processing failure it returns `failure` with only the stable `document_core_processing_failed` code and duration; it does not preserve or log the exception.

`ExtractionService.process_pdf` first invokes the unchanged baseline exactly once. Only when its exact three-item tuple has `None` in the error position and the injected mode is `shadow` does it call the runner once. The runner is separately contained at the service boundary so an injected or future runner failure cannot alter baseline behavior. `disabled` is the constructor default and does nothing beyond the pre-existing baseline invocation.

Telemetry calls only `core.telemetry.log_event` once per invoked shadow observation. Success metadata is strictly limited to `mode`, `field_comparison`, `baseline_native_page_count`, `document_core_page_count`, `page_count_comparison`, `processor_name`, `processor_version`, `configuration_fingerprint`, `provider_call_count`, `retry_count`, and `estimated_cost_usd`. Its top-level fields are only event name, status, and duration. The processor computes `configuration_fingerprint` as a 64-hex SHA-256 of its non-sensitive parser/limit configuration. `core.telemetry.redact_value` preserves it only for that exact key and digest shape; no generic hash key or invalid configuration value receives this exception. Failure metadata is only `mode` and `failure_code`; its top-level fields remain status and duration. The runner does not pass correlation IDs. A telemetry exception is ignored.

## Concrete Steps

From `/private/tmp/coi-app-tni-m04-document-core-shadow`, inspect the two commits and changed paths:

    git log --oneline -3
    git show --stat 2ab6951
    git diff 2ab6951..HEAD --check

Run focused M04 coverage with the dedicated temporary interpreter:

    /private/tmp/coi-app-tni-m04-venv/bin/python -m pytest tests/test_document_core_shadow.py tests/test_document_intelligence_contracts.py tests/test_platform_runtime.py tests/test_application_services.py tests/test_extraction_jobs.py tests/test_telemetry.py -v

Then run the documented deterministic non-accuracy/non-E2E suite when browser E2E is not part of this no-UI change:

    /private/tmp/coi-app-tni-m04-venv/bin/python -m pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e

Use `python3 -m py_compile` only as a syntax check when `pytest` is unavailable; it is not a substitute for executing tests. Do not run live accuracy or provider checks: they are unnecessary for this shadow-only behavior and no approved live credential/fixture invocation is part of M04.

## Validation

Focused tests must prove all of the following: disabled mode makes exactly one baseline call and zero shadow calls; shadow mode preserves the exact baseline tuple while making one post-success local observation; baseline errors make no observation; local or telemetry failures do not alter the tuple; matching and mismatching page counts have no field comparison; configuration rejects values other than `disabled`/`shadow`; Streamlit ignores session state for this control; runtime and job executor propagate the setting; local processor geometry remains normalized; and success/failure telemetry has the fixed privacy allowlist.

The deterministic suite is the closing gate. This change requires no migration verification because it changes no schema, ORM model, table, index, durable telemetry record, or migration. It requires no browser smoke because it adds no UI workflow or user-facing control. It requires no live/provider or accuracy test because M04 must not call a provider beyond the existing baseline and performs no extraction-authority change.

Validation record (2026-08-04): pre-correction `python3 -m py_compile core/application/document_core_shadow.py core/extraction_service.py core/platform/runtime.py core/platform/streamlit_adapter.py core/application/extraction_jobs.py tests/test_document_core_shadow.py` and `git diff --check` passed. The historical system interpreter had no pytest module, so its focused/deterministic invocations were unavailable; this is superseded for corrective verification by the dedicated temporary interpreter. The initial corrective command `/private/tmp/coi-app-tni-m04-venv/bin/python -m pytest tests/test_document_core_shadow.py tests/test_telemetry.py -v` passed `26 passed` in 7.47 seconds (15 existing datetime deprecation warnings). The final required focused command `/private/tmp/coi-app-tni-m04-venv/bin/python -m pytest tests/test_document_core_shadow.py tests/test_document_intelligence_contracts.py tests/test_platform_runtime.py tests/test_application_services.py tests/test_extraction_jobs.py tests/test_telemetry.py -v` passed `114 passed` in 2.56 seconds (890 existing datetime deprecation warnings); a final `py_compile` and `git diff --check` passed with no output. Together they prove: a production `log_event` sink retains the valid named configuration SHA-256; the same digest at `unapproved_digest` is redacted; input/page/text/word limits stop before later extraction/region retention; malformed local processing becomes the fixed failure event; the default `ExtractionService` shadow entry uses the bounded processor while preserving its baseline tuple; and runtime/job propagation and disabled/baseline behavior remain unchanged. `ruff` was not run because `/private/tmp/coi-app-tni-m04-venv/bin/python -m ruff` reported `No module named ruff`.

The final non-accuracy/non-E2E command `/private/tmp/coi-app-tni-m04-venv/bin/python -m pytest tests/ -q --ignore=tests/test_accuracy.py --ignore=tests/e2e` completed in 26.93 seconds with `1006 passed, 14 skipped, 6 failed, 5066 warnings`. It is not claimed as passing. The failures are outside M04-R2/R3 and predate this corrective diff: `tests/test_documentation_contracts.py` expects root-agent-guide wording/links and two active-plan index rows that are absent from the already checked-out guides/index; `tests/test_stamp_alembic_head.py::test_schema_matches_head_requires_extraction_runs` still expects `n0o1p2q3r4s5` although the established M03 migration head is `o1p2q3r4s5t6`. The corrective diff changes neither those tests, root guides/index, migrations, nor Alembic configuration. Per scope and stop conditions, they require separate owner triage rather than a broad documentation/schema repair here. Live/provider and accuracy checks are intentionally skipped: M04 has no approved live provider exercise and must not promote authority. Browser E2E is skipped because M04 changes no UI workflow and the deterministic command explicitly excludes `tests/e2e` under `docs/DEVELOPMENT.md`.

M04-CLOSE-A validation (2026-08-06): after rebase onto `58b414d`, `/Users/lutfikeskin/Documents/GitHub/coi-app-tni/.venv/bin/pytest tests/test_document_core_shadow.py -v` → `18 passed`; `/Users/lutfikeskin/Documents/GitHub/coi-app-tni/.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e -q` → `1013 passed, 14 skipped, 0 failed`. The six historical failures resolved via NEP suite-green hygiene inherited by rebase; no application-code edits were required for green. Live accuracy and browser E2E remain intentionally skipped for the same reasons as above. Remote force-push of the rebased branch is reserved for human authorization (`--force-with-lease`).

## Rollback

The runner is per baseline invocation and has no durable state, retry, cache, provider, or OCR side effect. A duplicate delivery follows the existing baseline job's idempotency and retry policy; M04 adds no shadow retry. To stop all document-core activity immediately, set `DOCUMENT_CORE_MODE=disabled` (or remove it, which resolves to disabled) and restart the relevant Streamlit/worker process. The code remains deployed but makes neither a document-core invocation nor shadow telemetry. Rollback of the code change is a normal forward/revert deployment of the second implementation commit only; do not rewrite or revert `84d7eed` or the governance commit merely to disable M04.

## Artifacts and Notes

Preflight recorded this exact worktree and branch:

    /private/tmp/coi-app-tni-m04-document-core-shadow
    extract/04-document-core-shadow
    git merge-base --is-ancestor new-extraction-pipeline HEAD: exit 0
    preserved pre-governance commit: 84d7eed
    governance-only commit: 2ab6951

No PDF bytes, source text, source-document SHA-256, filename, policy data, identifiers, provider payload, exception class/text, region/dimension detail, correlation ID, credentials, or customer fixture belongs in this plan, source control, or M04 telemetry. The only allowed digest is the non-sensitive processor-configuration fingerprint named above.

## Interfaces and Dependencies

`observe_document_core_shadow(file_bytes: bytes, *, process, emit) -> DocumentCoreShadowOutcome` is the narrow M04 interface. Its injected `process` and `emit` arguments make tests deterministic; production defaults are `modules.extraction.document_core_processor.process_document_core` and `core.telemetry.log_event`. It never imports or calls Gemini, OCR, a database session, `persist_event`, an ORM model, or a transaction helper. Every production entry point still reaches that same bounded default through `ExtractionService`; runtime and job construction inject only the `disabled`/`shadow` mode, not a replacement processor.

`ExtractionService(session, *, document_core_mode="disabled", shadow_runner=observe_document_core_shadow)` is explicitly injected with a disabled default. `RuntimeSettings.document_core_mode` accepts only `disabled` or `shadow`; `AppRuntime` passes it to both interactive extraction and the production job executor. No dependency, migration, provider model, Gemini prompt, routing rule, cache behavior, or retry policy is changed.

## Change Note

2026-08-04: The governance-only commit `2ab6951` was intentionally made before this implementation work and contains only the M04 plan/index files. It records the factual pre-governance `84d7eed` chronology. This revision records the later parent-session approval, the forward-only bounded M04 implementation, its explicit telemetry allowlist, runtime propagation, test plan, verification limitation, and rollback. It does not rewrite history or imply that `84d7eed` should be reverted.

2026-08-04: Accepted review repairs M04-R2 and M04-R3 add exact-key, valid-SHA-256 configuration-fingerprint telemetry handling and fixed local PyMuPDF resource limits/failure containment. They do not add persistence, schema, OCR, provider calls, retries, UI controls, authority, or canonical-save behavior. The temporary dedicated test interpreter is outside the repository and is not an artifact of this change.

2026-08-06: M04-CLOSE-A rebases onto green NEP tip `58b414d`, records deterministic suite green evidence, replaces specialist review wording with Tester/Reviewer, and defers persist-or-expose Path B. No runtime authority change.
