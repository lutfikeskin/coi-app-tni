# Make re-extraction diffs truthful, actionable, and audit-safe

This ExecPlan is a living document and is maintained according to `.agent/PLANS.md`.

## Purpose / Big Picture

A reviewer can now upload an updated insurance policy document and see only changes that can affect the saved policy. Re-uploading an unchanged commercial or personal auto document reports that the policy is unchanged, disables both update actions, and does not create a policy-history version or replace collections. A real deductible or limit adjustment for the same coverage and vehicle appears as one before/after modification rather than an unexplained removal and addition.

The work remains within the existing one-shot Gemini pipeline. It changes only deterministic review, comparison, persistence-boundary, and audit behavior; it does not add a model call, database migration, product, or coverage-ontology rule.

## Progress

- [x] (2026-07-09) Diagnosed the Kimpho false diff: the saved policy and extraction cache held matching 28-row coverage signatures, but the review editor admitted `NaN` values and the current collection snapshot omitted coverages.
- [x] (2026-07-09) Added shared nullish-value, snapshot, and signature helpers for vehicles, drivers, coverages, and additional interests.
- [x] (2026-07-09) Changed history comparison and review editing to use the shared coverage contract; technical `extraction_extras` cannot alone create a history row.
- [x] (2026-07-09) Added truthful saved collection snapshots and unambiguous coverage before/after pairing.
- [x] (2026-07-09) Added idempotent exact-no-op run linking, bounded audit/telemetry events, and disabled review actions.
- [x] (2026-07-09) Restored static coverage `limit_structure` from the registry for ORM-backed flat-limit derivation, eliminating a phantom UM/UIM diff when canonical coverage rows match.
- [x] (2026-07-09) Added regression coverage and verified the focused suite plus the local Kimpho cached payload.
- [x] (2026-07-09) Ran the final full deterministic gate: `571 passed, 3 skipped`; Streamlit started successfully on port 8511 and was stopped after the smoke check.

## Surprises & Discoveries

- Observation: `policy_collection_payload()` only exposed drivers, so the diff screen rendered `Current: None` even when a policy had saved coverage rows.
  Evidence: `core/collection_compare.py` returned only a `drivers` key before this work.

- Observation: Pandas and Streamlit represent blank `data_editor` cells as values such as floating-point `NaN` and `<NA>`. The former review reconstruction preserved them as VINs, limits, and deductibles.
  Evidence: The Kimpho screenshot contained literal `[nan]` coverage values; canonical coverage signatures then compared `nan` to the saved empty value.

- Observation: `Coverage.limit_structure` is a static registry property, not a relational column. ORM-backed UM CSL rows therefore derived an empty display while incoming extraction rows derived `UMOnly: 1,000,000 CSL`, even though their canonical coverage rows matched.
  Evidence: the local Kimpho preview showed only `um_uim_limit` after coverage comparison was corrected; registry enrichment made the preview empty.

- Observation: The current manual-commercial-auto Kimpho cache and saved policy now compare as a no-op: 28 saved rows, 28 incoming rows, zero changed fields.
  Evidence: read-only local preview run on 2026-07-09 after the deterministic repairs.

## Decision Log

- Decision: Missing editor values include Python `None`, floating-point `NaN`, textual `nan`/`null`, and Pandas-style `<NA>`; all normalize to absent before comparison or persistence.
  Rationale: These are UI transport representations, never insurance values.
  Date/Author: 2026-07-09 / Engineering

- Decision: Coverage rows are paired only when one old and one incoming row share `(coverage_code, vehicle_vin)`. Duplicate identities remain explicit additions/removals.
  Rationale: The current schema does not persist enough additional identity fields to safely pair duplicate rows.
  Date/Author: 2026-07-09 / Engineering

- Decision: An exact no-op links its existing durable `ExtractionRun` to the policy and an already-present same-hash `Document`, but creates no document, field provenance snapshot, collection replacement, history version, or policy transaction.
  Rationale: Support and provider-cost traceability must survive no-op review without rewriting policy evidence.
  Date/Author: 2026-07-09 / Product decision

- Decision: `extraction_extras` is technical evidence metadata and cannot by itself trigger a policy update.
  Rationale: Changes to deterministic repair/audit details are not insurance-policy changes.
  Date/Author: 2026-07-09 / Engineering

- Decision: Existing historical rows, including prior false differences, remain untouched.
  Rationale: Policy history is an audit record; any correction requires separately approved remediation.
  Date/Author: 2026-07-09 / Product decision

## Outcomes & Retrospective

Implementation is complete. The regression suite includes a Kimpho-shaped 28-row commercial-auto round trip, nullish editor values, safe duplicate coverage identities, paired deductible modifications, non-persisted UM metadata, idempotent no-op run linkage, and an edit after a no-op. The final deterministic gate passed with `571 passed, 3 skipped`, Streamlit started successfully, and the local Kimpho cache has no deterministic diff when reviewed as commercial auto.

## Context and Orientation

The Streamlit review form is `views/process_policies_review_form.py`. It turns data-editor tables into an extraction-shaped payload, then obtains a preview through `AppRuntime.policy_review()`. `core/application/policy_query.py` normalizes that payload and asks `core/history_service.py` whether a saved `Policy` would change. `core/collection_compare.py` now owns the canonical collection records and signatures used by both preview and display.

A collection is a policy's vehicles, drivers, coverages, or additional interests. A signature is a normalized tuple used for equality; it is not a stored database value. A no-op is an exact existing-policy match whose scalar and collection preview has no changes after normalization.

## Plan of Work

`core/collection_compare.py` converts UI missing values to `None`, provides record snapshots for ORM rows and incoming dictionaries, includes the coverage's vehicle VIN, and exposes common signatures. `core/history_service.py` delegates collection comparison to those helpers and returns without writing when a preview is unchanged. It does not treat `extraction_extras` as a policy change.

`views/process_policies_review_form.py` removes nullish values while rebuilding coverage rows. A blank editable value clears a previously populated source value; a blank source value remains absent. The view obtains the no-op audit operation through `AppRuntime`, then disables Update and Update & Next until a reviewer makes a real change.

`views/policy_update_diff_display.py` computes multiset deltas, so repeated rows are counted correctly. For coverage rows it removes exact matches first and pairs only a unique shared `(coverage_code, vehicle_vin)` identity. `views/process_policies_review_duplicate.py` renders paired rows in aligned Current and After update columns, with separate added/removed lines.

`PolicyReviewService.record_noop_match()` verifies the exact duplicate status and an unchanged preview before delegating to `ExtractionRunService.record_noop_match()`. The run service links only compatible existing entities and creates one bounded audit action `extraction.noop_matched` and one telemetry event `extraction_noop_matched` per correlation ID and policy. It never creates a `Document` or `ExtractedField` row.

`core/policy_limits.py` rehydrates static registry metadata before deriving display limits from ORM coverages. This keeps non-persisted `limit_structure` behavior consistent with incoming extracted coverage rows.

## Concrete Steps

Run these commands from `C:\Users\Lutfy\Projects\coi-app-tni`:

    .\.venv\Scripts\python.exe -m pytest tests\test_policy_limits.py tests\test_policy_update_diff.py tests\test_policy_update_diff_display.py tests\test_collection_compare.py tests\test_process_policies_review_form.py tests\test_application_services.py tests\test_extraction_runs.py -v

Expected current result: `85 passed`.

Then run the full deterministic gate:

    .\.venv\Scripts\python.exe -m pytest tests\ -v --ignore=tests\test_accuracy.py

Finally smoke-start the UI without a provider call:

    $env:APP_PASSWORD = "123"
    .\.venv\Scripts\python.exe -m streamlit run app.py

## Validation and Acceptance

Upload and save a policy, then upload the same PDF with the same selected policy type. The review screen must show `No changes detected — the extracted document matches the current policy.` Both update actions are disabled. Reopening the review leaves a single `extraction.noop_matched` audit entry and `extraction_noop_matched` telemetry entry for that extraction run. No new policy-history version or extracted-field row is created.

Change one VIN-scoped COMP or COLL deductible in the editor. The screen must show that row in side-by-side Current and After update columns, label it as one modification, and re-enable Update. Add or remove a vehicle coverage and verify the screen shows only the real added or removed row.

## Idempotence and Recovery

No migration is required. Re-rendering a no-op review is safe: existing run links are retained and audit/telemetry queries prevent duplicate no-op events. Existing policy history, document provenance, and extraction runs are never deleted or rewritten. If a regression requires rollback, revert only these application and view changes; do not remove historical records.

## Interfaces and Dependencies

The stable no-op review interface is:

    class PolicyReviewService:
        def record_noop_match(self, extraction_result: dict, policy_id: int) -> None: ...

It verifies the exact policy match and canonical no-op before calling:

    class ExtractionRunService:
        def record_noop_match(self, run_id: int | None, *, policy_id: int, document_id: int | None = None) -> bool: ...

Views use `AppRuntime.policy_review()` and do not construct audit, telemetry, provider, or persistence services directly. Canonical coverage rows remain authoritative; this plan does not change coverage ontology validation, Gemini prompts, schemas, routing, or token usage.

Revised 2026-07-09: implementation added the ORM limit-structure rehydration after live local verification exposed a final UM/UIM display-only false diff despite identical canonical coverage rows. The revision also records the final deterministic and Streamlit smoke evidence.
