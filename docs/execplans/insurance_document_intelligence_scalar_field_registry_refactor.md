# Insurance Document Intelligence — Scalar Field Registry Refactor

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). **State: `MERGED_TO_NEW_EXTRACTION_PIPELINE`.** Branch `extract/scalar-field-registry` is based on `new-extraction-pipeline`. Authority effect is `none`: Gemini remains authoritative and the rollback path.

## Purpose / Big Picture

Replace repeated ordered lists for the nine existing scalar observers, persistence specs, and extraction-plan IDs with one provider-neutral frozen registry. The observable result must be behavior preservation: the same fields run in the same order, public compatibility surfaces and named dependency injection remain available, and one field failure remains contained without suppressing later fields.

The approved implementation contract is [`.agent/task_packets/scalar_field_registry_refactor.md`](../../.agent/task_packets/scalar_field_registry_refactor.md).

## Approval record

- **Approved by:** user
- **Approved at:** 2026-08-09
- **Exact response:** `Approved`
- **Scope approved:** the packet objective, allowed scope, required behavior, non-goals, verification, and rollback as written
- **Implementation authorized:** yes; state `APPROVED_FOR_IMPLEMENTATION`
- **Approval identifier:** none claimed
- **Separate Plannotator artifact:** none claimed
- **Authority effect:** none

## Progress

- [x] (2026-08-09) User approved the exact packet by replying `Approved`.
- [x] (2026-08-09) Recorded `APPROVED_FOR_IMPLEMENTATION` and created this living plan on the milestone branch.
- [x] (2026-08-09) Worker implemented the bounded registry refactor and focused tests.
- [x] (2026-08-09) Recovery Worker inspected the inherited diff and re-ran the exact packet-focused suite with the required project interpreter.
- [x] (2026-08-09) Test Engineer independently verified the focused suite and the full deterministic suite, including Chromium E2E coverage.
- [x] (2026-08-09) Reviewer returned `READY` with compatibility, containment, import direction, and authority preservation verified.
- [x] (2026-08-09) Performance and Cost Analyst returned `APPROVE`.
- [x] (2026-08-09) Documentation Steward returned `READY` after remediation; Integration and Release Manager returned `READY`.
- [x] (2026-08-09) Accepted implementation commit `19a1403` and final branch commit `2d865cf` merged to `new-extraction-pipeline` through GitHub PR #28 at integration commit `dca4e8c`; state advanced to `MERGED_TO_NEW_EXTRACTION_PIPELINE`. M07R-F remains deferred and no authority change occurred.

## Plan of Work

1. Add `core/application/scalar_field_registry.py` with frozen typed `ScalarFieldRegistration` entries. Import the existing frozen persistence specs and nine shadow observers. Publish one immutable tuple in exact order: policy number, effective date, expiration date, insured name, carrier name, underwriter name, NAIC number, form number, VIN. Reject duplicate, missing, or reordered definitions without creating an import cycle.
2. Preserve `FieldExtractorSpec`, all existing spec objects, public persistence wrappers, and `CANDIDATE_PERSISTENCE_SPECS` in `candidate_persistence.py`. Prove the compatibility tuple equals the registry persistence projection.
3. Preserve all named `ExtractionService` runner injection parameters. Build an instance ordered runner tuple from the registry and injected runners; loop in exact order with independent exception containment and unchanged arguments/shared-process/baseline semantics.
4. Make the extraction-job persistence loop and extraction-plan deterministic IDs consume the registry or immutable registry projections. Preserve ordering, telemetry, transactions, and per-field containment.
5. Add focused registry, compatibility, order, injection, failure-containment, disabled-flag, and baseline-preservation tests; run the full deterministic suite and update this plan with exact evidence.

## Non-goals

- No M07R-F, save-time/job one-parse work, executor mode parity, cross-request caching, or parse redesign.
- No extractor, validator, normalizer, resolver, comparison, evidence, telemetry, persistence, or transaction semantic change.
- No scalar addition, removal, rename, or reorder; no removal/rename of compatibility specs, wrappers, constants, or named service injection parameters.
- No mutable registration API, plugin discovery, planner selection, quality gate, OCR, provider/model work, or generalized shadow framework.
- No schema, migration, ORM, settings, flag/default, authority, canonical-save, or baseline-output change.
- No M08/M09/M10/M11 implementation and no unrelated refactor.

## Architecture and authority invariants

The registry is application-layer orchestration metadata, not a provider or insurance truth authority. It imports the existing frozen persistence specs and existing observers rather than redefining their behavior. Existing public persistence symbols remain the compatibility boundary. Consumers use immutable projections. Gemini executes first and remains the sole authoritative result; new-runtime work remains disabled/shadow-only under unchanged flags. Canonical policy save behavior is untouched.

## Validation

Focused verification:

```text
pytest tests/test_scalar_field_registry.py tests/test_candidate_persistence.py tests/test_extraction_plan_shadow.py tests/test_policy_number_shadow.py tests/test_effective_date_shadow.py tests/test_expiration_date_shadow.py tests/test_insured_name_shadow.py tests/test_carrier_name_shadow.py tests/test_underwriter_name_shadow.py tests/test_naic_number_shadow.py tests/test_form_number_shadow.py tests/test_vin_shadow.py -v
```

Deterministic verification, including repository Chromium tests:

```text
pytest tests/ -v --ignore=tests/test_accuracy.py
```

Documentation and diff verification:

```text
pytest tests/test_documentation_contracts.py -v
git diff --check
git diff --stat
git status --short
```

Independent gate evidence (2026-08-09):

- Focused packet suite: **378 passed**.
- Full deterministic suite, including Chromium: **1481 passed, 14 skipped**; the Chromium E2E subset contributed **42 passed**.
- Reviewer gate: **READY**.
- Performance and Cost Analyst gate: **APPROVE**.
- Documentation Steward gate: **READY** after remediation.
- Integration and Release Manager gate: **READY**.
- Documentation contracts: **16 passed**.
- Live/provider and accuracy checks were not run because this refactor changes neither providers nor extraction behavior.
- Gmail- and PostgreSQL-dependent checks were skipped because their external dependencies were unavailable; these skips do not change shadow-only authority.

## Stop conditions

Stop if implementation requires a cyclic import, public compatibility break, order/call-semantic change, M07R-F work, schema/provider/flag/authority/canonical-save change, material scope expansion, or accommodation of an unrelated production regression.

## Rollback

Post-merge rollback is to revert GitHub PR #28 / integration commit `dca4e8c` from `new-extraction-pipeline`. There is no schema or data rollback. Existing shadow modes may be set to `disabled` for immediate containment; defaults do not change. Gemini remains authoritative before, during, and after rollback.

## Surprises & Discoveries

- The ambient `pytest` executable did not use the repository dependency environment and lacked Playwright and Celery. Re-running bounded verification with `C:\Users\Lutfy\projects\coi-app-tni\.venv\Scripts\python.exe` resolved the harness mismatch.
- The compatibility persistence tuple cannot import the registry without creating the prohibited cycle because the registry intentionally imports the existing spec identities. It remains defined in `candidate_persistence.py`, while runtime consumers use the registry projection and contract tests prove identity and exact-order equality.

## Decision Log

- **D-SFR-1:** One neutral frozen registry owns ordered scalar orchestration metadata; existing extractors and persistence specs retain behavior ownership.
- **D-SFR-2:** Exact order is policy number, effective date, expiration date, insured name, carrier name, underwriter name, NAIC number, form number, VIN.
- **D-SFR-3:** Existing persistence specs/wrappers/constant and named runner injections remain compatibility surfaces and are tested against registry projections.
- **D-SFR-4:** Each observer and persistence operation retains independent failure containment.
- **D-SFR-5:** M07R-F and all schema/provider/flag/authority behavior are explicitly excluded.
- **D-SFR-6:** Preserve the extraction-job monkeypatch seam by importing the registry persistence projection under the existing local `CANDIDATE_PERSISTENCE_SPECS` name.

## Outcomes & Retrospective

Implementation and independent verification confirm that one frozen typed registry now owns ordered scalar field metadata and immutable persistence/extractor/default-observer projections. `ExtractionService` retains all named injections and compatibility attributes, but executes an instance-specific registry-ordered runner tuple with per-field containment. Extraction jobs and extraction-plan shadow consume registry projections without schema, provider, flag, authority, canonical-save, or persistence-semantic changes. Focused and full deterministic/Chromium verification pass; Reviewer, Performance, Documentation, and Integration gates are satisfied. Git ancestry proves accepted implementation commit `19a1403` and final branch commit `2d865cf` merged through GitHub PR #28 at integration commit `dca4e8c`. The plan is `MERGED_TO_NEW_EXTRACTION_PIPELINE`; M07R-F remains deferred, M01-a evaluation protocol remains the next `PROPOSED` bounded slice, and no authority change occurred.
