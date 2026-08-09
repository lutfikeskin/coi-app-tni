# Scalar field registry refactor — implementation task packet

## Task identity

- Milestone: scalar orchestration stabilization (not M07R-F)
- Task: replace repeated nine-field wiring with one typed immutable ordered registry
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` at `ebe8142`
- Milestone branch: `extract/scalar-field-registry`
- Authority effect: `none` (existing shadow behavior only)
- Approval: user/operator answered exactly `Approved` on 2026-08-09 to the bounded packet restated by the Orchestrator. No separate approval identifier or Plannotator artifact is claimed.

## Required reading

1. `AGENTS.md`
2. `docs/EXTRACTION.md`
3. `docs/DEVELOPMENT.md`
4. `docs/execplans/insurance_document_intelligence_scalar_field_registry_refactor.md`
5. `core/extraction_service.py`
6. `core/application/candidate_persistence.py`
7. `core/application/extraction_jobs.py`
8. `core/application/extraction_plan_shadow.py`
9. The nine scalar shadow tests and `tests/test_candidate_persistence.py`

## Verified current behavior

`ExtractionService` injects and invokes nine scalar shadow runners manually in this order: policy number, effective date, expiration date, insured name, carrier name, underwriter name, NAIC number, form number, VIN. Each call is independently contained. Candidate persistence already loops the same ordered frozen `FieldExtractorSpec` tuple. The extraction-plan registry repeats the extractor order. Gemini runs first and remains authoritative. All relevant flags default disabled.

## Objective

Create one frozen typed ordered scalar registry that is the orchestration source for shadow execution, candidate persistence iteration, and extraction-plan deterministic extractor identity, without changing any outcome, call order, failure containment, telemetry, transaction, flag, provider, or authority behavior.

## Implementation steps

1. Add `core/application/scalar_field_registry.py` with a frozen typed `ScalarFieldRegistration`, exact nine-field `SCALAR_FIELD_REGISTRY`, projections for persistence specs and deterministic extractor IDs, and validation for exact order, uniqueness, non-empty identity, and spec/field agreement.
2. Compose registrations from the existing `FieldExtractorSpec` instances and existing `observe_*_shadow` functions. Do not move extractor/validator/normalizer behavior or break call-time monkeypatch seams.
3. Preserve `CANDIDATE_PERSISTENCE_SPECS` and all public `persist_*_candidates` wrappers as compatibility APIs; prove its tuple equals the registry persistence projection.
4. Make `ExtractionService` preserve every named shadow-runner constructor parameter, build an ordered effective runner tuple paired to registry entries, and replace the nine repeated calls with a loop that retains one `try/except` per field and identical arguments/order.
5. Make `ExtractionJobService` consume the registry persistence projection. Make extraction-plan deterministic IDs consume the registry ID projection. Do not otherwise change these components.
6. Add focused registry/order/uniqueness/compatibility tests and behavior-equivalence tests for order, flags, failed baseline, compare argument, shared process, and one-field failure not suppressing later fields.
7. Update this plan and extraction documentation only as needed to describe the internal registry boundary.

## Scope

Allowed runtime files: new registry; `core/extraction_service.py`; `core/application/candidate_persistence.py`; `core/application/extraction_jobs.py`; `core/application/extraction_plan_shadow.py`. Allowed tests are focused registry, scalar shadow, candidate persistence, and extraction-plan tests. Allowed documentation is this packet, its ExecPlan/index, `docs/EXTRACTION.md`, and status closeout.

## Non-goals

Do not change extractor algorithms, normalizers, validators, resolver/cardinality behavior, telemetry event schemas, database schema/migrations, transaction boundaries, feature-flag names/defaults, providers, canonical save, or authority. Do not implement M07R-F save-time/job one-parse, OCR, planner selection, quality gating, M01 evaluation, or unrelated refactors.

## Architecture invariants

Gemini remains the sole authoritative baseline. New behavior remains disabled/shadow-only. Baseline failure returns before shadows. Existing public constructor injection and persistence wrapper APIs remain compatible. Field order and independent exception containment are observable contracts. No source values enter new telemetry. Tenant and evidence behavior are unchanged.

## Expected interfaces

```python
@dataclass(frozen=True)
class ScalarFieldRegistration:
    field_name: str
    persistence_spec: FieldExtractorSpec
    shadow_runner: Callable[..., object]

SCALAR_FIELD_REGISTRY: tuple[ScalarFieldRegistration, ...]
SCALAR_PERSISTENCE_SPECS: tuple[FieldExtractorSpec, ...]
REGISTERED_DETERMINISTIC_EXTRACTOR_IDS: tuple[str, ...]
```

Exact names may follow repository convention, but there must be one authoritative ordered registry and typed immutable projections.

## Database / flags / telemetry

No migration, table, column, constraint, index, backfill, provider, artifact, or tenant-boundary change. All flag defaults and disabled behavior remain identical. Existing value-free field telemetry, component IDs, timing, reason codes, retries, tokens, and cost semantics remain identical.

## Test matrix

| Case | Expected result |
|---|---|
| Registry success | exact nine unique fields and extractor IDs in established order |
| Duplicate/mismatch/empty | deterministic validation failure in pure focused tests |
| Flags disabled | no scalar shadow runner invocation; baseline unchanged |
| Baseline failure | no registry runner invocation |
| Shadow success | all nine called once with identical arguments and order |
| One runner raises | remaining fields still run; baseline tuple unchanged |
| Persistence | registry projection equals compatibility tuple; outcomes/telemetry unchanged |
| Plan | deterministic extractor IDs equal registry projection |

## Verification commands

```text
pytest tests/test_scalar_field_registry.py tests/test_candidate_persistence.py tests/test_extraction_plan_shadow.py tests/test_policy_number_shadow.py tests/test_effective_date_shadow.py tests/test_expiration_date_shadow.py tests/test_insured_name_shadow.py tests/test_carrier_name_shadow.py tests/test_underwriter_name_shadow.py tests/test_naic_number_shadow.py tests/test_form_number_shadow.py tests/test_vin_shadow.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --browser chromium
```

Also run documentation contracts and `git diff --check`. Live accuracy/provider checks are skipped because extraction semantics and providers do not change.

## Acceptance criteria

- Registry is frozen, typed, exact-order, unique, and validated.
- Shadow, persistence, and extraction-plan orchestration consume registry projections.
- All named injection parameters and persistence wrappers remain compatible.
- Baseline, flags, call order, per-field containment, telemetry, transactions, and authority are unchanged.
- Focused and deterministic suites pass; documentation and ExecPlan are current.

## Stop conditions

Stop if a cycle requires behavior relocation, public compatibility cannot be preserved, field order/semantics change, an old migration must change, M07R-F or provider work becomes necessary, authority would change, or rollback cannot remain a PR revert.

## Rollback

Revert the milestone PR. Existing disabled/shadow flags and Gemini baseline require no data or schema rollback.
