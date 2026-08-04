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
- [x] (2026-08-04 16:00Z) Ran syntax and whitespace checks. Focused and deterministic pytest invocations are unavailable because the available `python3` interpreter has no `pytest` module.
- [ ] Obtain independent Reviewer, Security Reviewer, Performance and Cost Analyst, and Documentation Steward review before integration. This Worker plan does not mark the milestone approved or integration-ready.

## Surprises & Discoveries

- Observation: commit `84d7eed` preceded M04 governance and introduced `SourceDocumentInput`, `process_document_core`, and `DOCUMENT_CORE_MODE` parsing.
  Evidence: `git show --stat 84d7eed` names `core/document_intelligence_contracts.py`, `modules/extraction/document_core_processor.py`, and `core/platform/config.py`; the commit remains intact in history below `2ab6951`.

- Observation: the Gemini baseline returns no page count in its public tuple, although its existing `PdfProcessor` supplies the native baseline page fact internally.
  Evidence: `modules/extraction/pipeline.py:97` calls `PdfProcessor.get_page_count()` for baseline telemetry, while `process_pdf` returns only `(data, usage_metadata, error_message)` at `modules/extraction/pipeline.py:426`.

- Observation: the shell has no `python` or `pytest` executable, but `/opt/homebrew/bin/python3` and `/usr/local/bin/python3` exist without the `pytest` module.
  Evidence: preflight commands `python --version` and `pytest --version` exited 127; `python3 -m pytest --version` reported `No module named pytest`.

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

## Outcomes & Retrospective

Implementation establishes a one-way, post-baseline observation boundary. Gemini's public call and tuple semantics remain unchanged, and a no-error baseline is the only condition that can start local processing. The local result exists only while the runner calculates aggregate page counts. The runner does not own a database session or transaction and its only output is a typed safe aggregate outcome; `ExtractionService` ignores that outcome and returns the same baseline tuple.

The work intentionally does not establish accuracy metrics beyond page-count agreement, durable telemetry, OCR, retries, candidate generation, page/region persistence, UI evidence, or any authority path. Independent review and executable test results remain required before M04 may move beyond implementation.

## Context and Orientation

`core/extraction_service.py` is the shared entry point for callers that need the one-shot Gemini pipeline. It delegates to `modules/extraction.pipeline.process_pdf`, which owns Gemini upload, routing, caching, persistence, and the normal result tuple. “Baseline” means that existing Gemini path. “Authoritative” means a result can alter the canonical saved policy; M04 never has that authority.

`core/document_intelligence_contracts.py` contains immutable provider-neutral in-memory document types. `modules/extraction/document_core_processor.py` uses local PyMuPDF parsing to build those types. `core/application/document_core_shadow.py` is the M04 boundary: it has no session argument, calls the existing local `PdfProcessor` only for the aggregate baseline-native page count, calls `process_document_core` once, then emits a safe log-only aggregate event. It catches processing and telemetry failures.

`core/platform/config.py` parses only `disabled` and `shadow`. `core/platform/runtime.py` constructs `ExtractionService` and `ExtractionJobExecutor` with that setting. `core/platform/streamlit_adapter.py` accepts it only from Streamlit secrets or the process environment; no browser session state or UI control selects it. `core/application/extraction_jobs.py` passes the setting through the durable worker's existing baseline service path. That existing job flow has its own durable work, but M04 opens no additional database transaction and performs no persistence.

## Plan of Work

The implementation adds `DocumentCoreShadowOutcome`, a frozen typed aggregate outcome. On success it holds only aggregate page counts, their `match` or `mismatch` comparison, duration, and processor identity/version/configuration fingerprint. It always marks field comparison as unavailable in telemetry. On a local processing failure it returns `failure` with only the stable `document_core_processing_failed` code and duration; it does not preserve or log the exception.

`ExtractionService.process_pdf` first invokes the unchanged baseline exactly once. Only when its exact three-item tuple has `None` in the error position and the injected mode is `shadow` does it call the runner once. The runner is separately contained at the service boundary so an injected or future runner failure cannot alter baseline behavior. `disabled` is the constructor default and does nothing beyond the pre-existing baseline invocation.

Telemetry calls only `core.telemetry.log_event` once per invoked shadow observation. Success metadata is strictly limited to `mode`, `field_comparison`, `baseline_native_page_count`, `document_core_page_count`, `page_count_comparison`, `processor_name`, `processor_version`, `configuration_fingerprint`, `provider_call_count`, `retry_count`, and `estimated_cost_usd`. Its top-level fields are only event name, status, and duration. Failure metadata is only `mode` and `failure_code`; its top-level fields remain status and duration. The runner does not pass correlation IDs. A telemetry exception is ignored.

## Concrete Steps

From `/private/tmp/coi-app-tni-m04-document-core-shadow`, inspect the two commits and changed paths:

    git log --oneline -3
    git show --stat 2ab6951
    git diff 2ab6951..HEAD --check

Run focused M04 coverage with the project interpreter when it has dependencies installed:

    python -m pytest tests/test_document_core_shadow.py tests/test_document_intelligence_contracts.py tests/test_platform_runtime.py tests/test_application_services.py tests/test_extraction_jobs.py tests/test_telemetry.py -v

Then run the required deterministic suite:

    python -m pytest tests/ -v --ignore=tests/test_accuracy.py

Use `python3 -m py_compile` only as a syntax check when `pytest` is unavailable; it is not a substitute for executing tests. Do not run live accuracy or provider checks: they are unnecessary for this shadow-only behavior and no approved live credential/fixture invocation is part of M04.

## Validation

Focused tests must prove all of the following: disabled mode makes exactly one baseline call and zero shadow calls; shadow mode preserves the exact baseline tuple while making one post-success local observation; baseline errors make no observation; local or telemetry failures do not alter the tuple; matching and mismatching page counts have no field comparison; configuration rejects values other than `disabled`/`shadow`; Streamlit ignores session state for this control; runtime and job executor propagate the setting; local processor geometry remains normalized; and success/failure telemetry has the fixed privacy allowlist.

The deterministic suite is the closing gate. This change requires no migration verification because it changes no schema, ORM model, table, index, durable telemetry record, or migration. It requires no browser smoke because it adds no UI workflow or user-facing control. It requires no live/provider or accuracy test because M04 must not call a provider beyond the existing baseline and performs no extraction-authority change.

Validation record (2026-08-04): `python3 -m py_compile core/application/document_core_shadow.py core/extraction_service.py core/platform/runtime.py core/platform/streamlit_adapter.py core/application/extraction_jobs.py tests/test_document_core_shadow.py` passed with no output. `git diff --check` passed with no output. The focused command and `python3 -m pytest tests/ -v --ignore=tests/test_accuracy.py` both exited `1` before collection with `/Library/Frameworks/Python.framework/Versions/3.13/bin/python3: No module named pytest`; neither test suite is claimed as passed. Live/provider and accuracy checks were intentionally skipped: M04 has no approved live provider exercise and must not promote authority.

## Rollback

The runner is per baseline invocation and has no durable state, retry, cache, provider, or OCR side effect. A duplicate delivery follows the existing baseline job's idempotency and retry policy; M04 adds no shadow retry. To stop all document-core activity immediately, set `DOCUMENT_CORE_MODE=disabled` (or remove it, which resolves to disabled) and restart the relevant Streamlit/worker process. The code remains deployed but makes neither a document-core invocation nor shadow telemetry. Rollback of the code change is a normal forward/revert deployment of the second implementation commit only; do not rewrite or revert `84d7eed` or the governance commit merely to disable M04.

## Artifacts and Notes

Preflight recorded this exact worktree and branch:

    /private/tmp/coi-app-tni-m04-document-core-shadow
    extract/04-document-core-shadow
    git merge-base --is-ancestor new-extraction-pipeline HEAD: exit 0
    preserved pre-governance commit: 84d7eed
    governance-only commit: 2ab6951

No PDF bytes, source text, SHA-256, filename, policy data, identifiers, provider payload, exception class/text, region/dimension detail, correlation ID, credentials, or customer fixture belongs in this plan, source control, or M04 telemetry.

## Interfaces and Dependencies

`observe_document_core_shadow(file_bytes: bytes, *, process, emit) -> DocumentCoreShadowOutcome` is the narrow M04 interface. Its injected `process` and `emit` arguments make tests deterministic; production defaults are `modules.extraction.document_core_processor.process_document_core` and `core.telemetry.log_event`. It never imports or calls Gemini, OCR, a database session, `persist_event`, an ORM model, or a transaction helper.

`ExtractionService(session, *, document_core_mode="disabled", shadow_runner=observe_document_core_shadow)` is explicitly injected with a disabled default. `RuntimeSettings.document_core_mode` accepts only `disabled` or `shadow`; `AppRuntime` passes it to both interactive extraction and the production job executor. No dependency, migration, provider model, Gemini prompt, routing rule, cache behavior, or retry policy is changed.

## Change Note

2026-08-04: The governance-only commit `2ab6951` was intentionally made before this implementation work and contains only the M04 plan/index files. It records the factual pre-governance `84d7eed` chronology. This revision records the later parent-session approval, the forward-only bounded M04 implementation, its explicit telemetry allowlist, runtime propagation, test plan, verification limitation, and rollback. It does not rewrite history or imply that `84d7eed` should be reverted.
