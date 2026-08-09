# Task Packet — Scalar Field Registry Refactor

**State:** `APPROVED_FOR_IMPLEMENTATION`
**Branch:** `extract/scalar-field-registry`
**Base branch:** `new-extraction-pipeline`
**Authority effect:** none; Gemini remains authoritative and the rollback path.

## Approval record

On 2026-08-09 the user approved this packet by replying exactly `Approved`. No approval identifier or separate Plannotator artifact is claimed. The approval covers the objective, scope, required behavior, non-goals, verification, and rollback below as written.

## Objective

Replace the three repeated nine-scalar orchestration lists with one provider-neutral, typed, immutable, ordered scalar-field registry while preserving every current shadow, persistence, injection, exception-containment, flag, telemetry, baseline, and canonical-save behavior.

## Allowed scope and required behavior

Implementation may change only:

- new `core/application/scalar_field_registry.py`;
- `core/application/candidate_persistence.py`;
- `core/extraction_service.py`;
- `core/application/extraction_jobs.py` only for registry/projection import adaptation;
- `core/application/extraction_plan_shadow.py` only so deterministic extractor IDs consume the registry projection;
- focused existing scalar-shadow, candidate-persistence, extraction-plan, and extraction-service tests, plus one new registry contract test;
- this living ExecPlan as implementation evidence.

The neutral registry must import the existing frozen persistence specs and the nine existing shadow observers and expose a frozen `ScalarFieldRegistration` entry type and an immutable tuple in exactly this order:

1. `policy.policy_number`
2. `policy.effective_date`
3. `policy.expiration_date`
4. `policy.insured_name`
5. `policy.carrier_name`
6. `policy.underwriter_name`
7. `policy.naic_number`
8. `endorsement.endorsement_form_number`
9. `vehicles[].vin`

Each entry combines the existing persistence identity/callables with its existing default shadow observer. Reject duplicate, missing, or reordered definitions with import-time private validation or a focused pure validator. Avoid cyclic imports.

`candidate_persistence.py` must retain `FieldExtractorSpec`, all nine frozen spec objects, all public `persist_*` wrappers, and `CANDIDATE_PERSISTENCE_SPECS` as compatibility surfaces. Tests must prove that the compatibility tuple equals the registry persistence-spec projection in exact order.

`ExtractionService` must retain every named shadow-runner constructor parameter. It must build an instance-specific ordered runner tuple from the registry and the injected runners, then execute it in registry order with independent per-field exception containment. Preserve baseline-first execution, early return on unsuccessful baseline, arguments, shared-process behavior, comparison behavior, and the fact that one observer failure does not suppress later observers.

The extraction-job candidate persistence loop and extraction-plan deterministic extractor IDs must consume the registry or explicit immutable projections from it. Preserve per-field persistence containment, telemetry, transactions, and deterministic order.

## Non-goals

- Do not implement M07R-F, save-time/job one-parse work, executor mode parity, cross-request caching, or parse-path redesign.
- Do not change any extractor, validator, normalizer, resolver, comparison, evidence, telemetry, or persistence semantics.
- Do not add, remove, rename, or reorder scalar fields.
- Do not remove or rename existing persistence specs, wrappers, constants, or named service injection parameters.
- Do not add a mutable registration API, plugin discovery, planner selection, quality gating, OCR, provider/model work, or generalized shadow framework.
- Do not add or modify schema, Alembic migrations, ORM models, provider calls, settings, feature flags, defaults, authority, canonical policy saves, or baseline output.
- Do not implement M08/M09/M10/M11 behavior or promote any new-runtime value.
- Do not refactor unrelated code or tests.

## Tests and verification

Focused tests must prove:

- the registry is a frozen typed tuple with the exact nine-entry field and extractor order;
- entries are unique, complete, and bound to the existing spec identities and default observers;
- invalid duplicate, missing, and reordered definitions are rejected;
- `CANDIDATE_PERSISTENCE_SPECS` equals the registry persistence projection;
- extraction-plan deterministic IDs equal the registry ID projection;
- all named runner injections remain accepted and are invoked in order;
- one injected runner failure does not prevent later runners;
- candidate persistence still contains failure per field and preserves telemetry/transaction behavior;
- flags disabled preserve baseline behavior and Gemini's result tuple is unchanged.

Run:

```text
pytest tests/test_scalar_field_registry.py tests/test_candidate_persistence.py tests/test_extraction_plan_shadow.py tests/test_policy_number_shadow.py tests/test_effective_date_shadow.py tests/test_expiration_date_shadow.py tests/test_insured_name_shadow.py tests/test_carrier_name_shadow.py tests/test_underwriter_name_shadow.py tests/test_naic_number_shadow.py tests/test_form_number_shadow.py tests/test_vin_shadow.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py
```

The deterministic suite includes the repository Chromium tests; record pass/fail/skip counts exactly. Run documentation-contract tests when the ExecPlan changes and review `git diff --check`, the final diff, and authority/flag behavior. Live/provider and accuracy checks are skipped because behavior and providers are unchanged.

## Acceptance criteria

All required projections have one source of ordered truth; compatibility imports and injections remain intact; focused and deterministic tests pass; no schema/provider/flag/authority/canonical-save behavior changes; and independent Test Engineer and Reviewer gates close without unresolved blocker/high findings.

## Stop conditions

Stop and report if the registry requires a cyclic import, moving or rewriting persistence/extractor behavior, changing a public compatibility surface, changing order or call semantics, implementing M07R-F, expanding allowed files materially, altering flags/authority/canonical saves, or if an unrelated production regression appears.

## Rollback

Revert the scalar-registry implementation PR/commit. No migration or data rollback exists. If operational containment is needed before revert, keep the existing document-core, candidate-generation, field-comparison, candidate-persistence, and extraction-plan modes `disabled`; Gemini remains authoritative throughout.
