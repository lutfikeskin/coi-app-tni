# Task Packet — M08a Extraction Plan Shadow + Shared Representation Parse

Status: **APPROVED — implementation authorized (2026-08-08).**

Cut milestone branch `extract/08a-extraction-plan-shadow` from `new-extraction-pipeline` tip `f1f1f55` (or documented fast-forward including this approval commit). Worker must not merge to NEP, open authority promotion, start M08b+, or enable `new_runtime_authority`.

## Task identity

- Milestone: M08 — Planner, resolver, and quality gate (**slice A: foundation only**)
- Task: After a successful Gemini baseline, (1) when `EXTRACTION_PLAN_MODE=shadow`, build an in-memory `ExtractionPlan` from the registered deterministic extractor ids and emit one value-free telemetry event; (2) when document-core and/or candidate-generation shadows run, parse `DocumentRepresentation` **once** per `process_pdf` via a request-scoped shared `process=` cache passed into existing shadow runners. No persistence, no resolution-column writes, no OCR, no quality gate, no extractor selection yet.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` tip `f1f1f55` (post-M07p; M07 scalars complete)
- Milestone branch: `extract/08a-extraction-plan-shadow`
- Authority effect: `shadow` (telemetry + in-memory plan only; baseline output byte-identical; canonical save unchanged)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Approval gate

- **Approved by:** user (BB thread `thr_pbj83f8yz2`)
- **Approved at:** 2026-08-08
- **Approval evidence:** plan workflow `wfr_e23ae6d7`; user reply "I approve" in parent thread; approval record `.agent/task_packets/m08a_extraction_plan_shadow_approval.md`
- **Implementation authorized:** **yes** — Worker may cut `extract/08a-extraction-plan-shadow` from NEP @ `f1f1f55` and implement this packet only.

## Required reading

1. `AGENTS.md` — M08 authority disabled/shadow until M11; incremental vertical slices; no silent promotion
2. Accepted ADR: none new. Precedents: M02 contracts (`ExtractionPlan`); M04/M06/M07 shadow containment; Explorer `M08-explorer-001`
3. Active ExecPlan (Worker creates): `docs/execplans/insurance_document_intelligence_m08a_extraction_plan_shadow.md`
4. Architecture: program roadmap §M08; architecture roadmap §6 Extraction planner, §6.1 paths (context only), §12.5 Phase 4 (slice A is foundation only), §12.9 item 5 (M01 measurement may proceed in parallel; D-M01-1 — M01 incomplete does not freeze shadow foundation)
5. Explorer handoff: `M08-explorer-001` (NEP `f1f1f55`; recommends shared parse + in-memory plan before resolution persistence / OCR)
6. Clone / wiring precedents:
   - `.agent/task_packets/m07o_vin_shadow.md` — flag wiring, ExecPlan, telemetry allowlist, service containment
   - `core/application/document_core_shadow.py` — `process=` injection + value-free event pattern
   - `core/application/policy_number_shadow.py` — field shadow `process=` default `process_document_core`
7. Relevant implementation files:
   - `core/extraction_service.py` — hardcoded nine-runner orchestration (primary hook)
   - `core/document_intelligence_contracts.py` — `ExtractionPlan`, `ProcessingBudget` (reuse; no contract shape change unless tests prove needed)
   - `core/platform/config.py`, `runtime.py`, `streamlit_adapter.py`, `.env.example`
   - `modules/extraction/*_candidates.py` — extractor name constants only (read)
8. Relevant tests: `tests/test_document_intelligence_contracts.py`; `tests/test_effective_date_shadow.py` (nine-runner independence); `tests/test_document_core_shadow.py` (flag resolve pattern); `tests/test_candidate_persistence.py` (must keep `selected_candidate_id is None`)
9. Docs: `docs/EXTRACTION.md`, `docs/DATABASE.md` (resolution columns never written), `docs/architecture/nep_shipped_di_schema_map.md` (`extraction_plans` not shipped)

## Verified current behavior

- Entry point: `ExtractionService.process_pdf` → Gemini `process_pdf` baseline tuple; then optional document-core shadow; then nine independent field shadows under `candidate_generation_mode == "shadow"`.
- Each field shadow and document-core shadow calls `process_document_core` independently via default `process=` → up to 10 local parses per extraction when all DI shadows enabled (Explorer R-M08-2).
- `ExtractionPlan` / `QualityDecision` / `CandidateResolver` / `QualityGate` exist as contracts only; unwired.
- Five DI flags today, all `disabled|shadow`, default `disabled`. No `EXTRACTION_PLAN_MODE`.
- `extracted_fields` resolution columns exist; never written (M07 deferred to M08 — **not this slice**).
- `extraction_plans` table not shipped.
- No M08 ExecPlan / packet / `extract/08*` branch at tip `f1f1f55`.

## Objective

> When `EXTRACTION_PLAN_MODE=shadow` after a successful baseline, emit exactly one allowlisted `extraction_plan_shadow_observed` event for an in-memory `ExtractionPlan` listing the registered deterministic extractor ids (empty when candidate generation is disabled); and when document-core and/or candidate-generation shadows run in the same `process_pdf`, invoke the underlying document-core processor **at most once** by injecting a shared `process=` callable — while the baseline return tuple, canonical save, resolution columns, persistence paths, per-field extract/validate/resolve logic, and disabled-flag behavior remain unchanged.

## Implementation steps (for Luna Worker)

1. Confirm base: create/checkout `extract/08a-extraction-plan-shadow` from `new-extraction-pipeline` @ `f1f1f55`. Abort if `EXTRACTION_PLAN_MODE` / `extraction_plan_shadow` / `observe_extraction_plan_shadow` already exist.
2. Persist this packet at `.agent/task_packets/m08a_extraction_plan_shadow.md` with Status/Approval gate filled from recorded approval (keep PENDING until approved).
3. Add `resolve_extraction_plan_mode` + `RuntimeSettings.extraction_plan_mode` in `core/platform/config.py` (`disabled|shadow`, default `disabled`). Wire `RuntimeSettings.from_env`, `core/platform/runtime.py` → `ExtractionService(...)`, and `core/platform/streamlit_adapter.py` (secrets/env only; **never** session state). Document in `.env.example`.
4. Create `core/application/shared_document_representation.py` with `make_shared_process(inner=process_document_core) -> Callable[[SourceDocumentInput], DocumentRepresentation]` — request-scoped cache keyed by `source.sha256` (and optionally content identity); first call runs `inner`, later calls return the same representation object.
5. Create `core/application/extraction_plan_shadow.py`:
   - Constant ordered registry of the nine extractor ids (use existing `*_EXTRACTOR_NAME` constants).
   - `build_shadow_extraction_plan(*, candidate_generation_mode: str) -> ExtractionPlan`: `document_type=None`, `policy_type=None`, `budget=ProcessingBudget()`, `extractor_ids` = full nine-tuple iff `candidate_generation_mode == "shadow"` else `()`.
   - `observe_extraction_plan_shadow(...)` → outcome + emit `extraction_plan_shadow_observed` with fixed allowlist (no values/text/PII). Contained failures → failure outcome; never raise to caller.
6. Wire `core/extraction_service.py`:
   - Constructor: `extraction_plan_mode: str = "disabled"`; injectable `extraction_plan_shadow_runner=observe_extraction_plan_shadow`.
   - After successful baseline: if any of `document_core_mode`, `candidate_generation_mode`, or `extraction_plan_mode` is `"shadow"`, build `shared_process = make_shared_process()` when document-core or candidate-generation will run (plan builder itself needs no parse in M08a).
   - If `extraction_plan_mode == "shadow"`: independent try/except calling plan runner (pass modes needed to build plan).
   - If `document_core_mode == "shadow"`: call existing runner with `process=shared_process`.
   - If `candidate_generation_mode == "shadow"`: call each of the nine runners with `process=shared_process` plus existing `compare=`.
   - Preserve per-runner try/except isolation; plan failure must not skip field shadows and vice versa.
7. Tests — add `tests/test_extraction_plan_shadow.py`:
   - Flag resolve: default disabled; accepts shadow; rejects other values.
   - Plan builder: nine ids when candidate_generation shadow; empty when disabled; uses `ExtractionPlan` contract.
   - Service: `EXTRACTION_PLAN_MODE=disabled` → no plan event; baseline unchanged.
   - Service: plan shadow on → exactly one plan event; baseline tuple preserved; failure of plan runner still returns baseline.
   - Shared parse: with candidate_generation shadow and instrumented `inner` process, **exactly one** inner call across document-core + all nine field shadows when both modes shadow (inject shared process via service path; count `inner` invocations).
   - Telemetry allowlist: no policy values, no source text, no extractor raw strings beyond id codes already in registry names.
   - Config/streamlit: mode not readable from session state (mirror document-core tests).
8. Evolve only what’s required in `tests/test_effective_date_shadow.py` / existing shadow suites if call signatures gain `process=` at the service layer (lambdas already `**kwargs` — prefer zero edits; fix only if a test breaks).
9. Docs: create ExecPlan `docs/execplans/insurance_document_intelligence_m08a_extraction_plan_shadow.md` (State PROPOSED→IMPLEMENTING per Worker progress); index row in `docs/execplans/README.md`; update `docs/EXTRACTION.md` with `EXTRACTION_PLAN_MODE` + shared-parse note; Decision Log entries D-M08A-* below. Do **not** “fix” stale M07 inventory in deviation record beyond a one-line Related pointer if needed — prefer ExecPlan Surprises note; full docs hygiene is a follow-on.
10. Run verification commands; fill Worker handoff; stop. No PR merge, no M08b, no authority promotion.

## Scope

Allowed files/modules:

- `core/application/shared_document_representation.py` — NEW
- `core/application/extraction_plan_shadow.py` — NEW
- `core/extraction_service.py` — plan mode + shared `process=` injection
- `core/platform/config.py` — `EXTRACTION_PLAN_MODE`
- `core/platform/runtime.py` — pass mode into `ExtractionService`
- `core/platform/streamlit_adapter.py` — secrets/env resolve only
- `.env.example` — new flag comment
- `tests/test_extraction_plan_shadow.py` — NEW
- `tests/test_effective_date_shadow.py` / `tests/test_document_core_shadow.py` — **only if** required for flag/service wiring green
- `docs/EXTRACTION.md`
- `docs/execplans/insurance_document_intelligence_m08a_extraction_plan_shadow.md` + `docs/execplans/README.md`
- `.agent/task_packets/m08a_extraction_plan_shadow.md`

Expected additions or changes:

- `EXTRACTION_PLAN_MODE` flag + settings plumbing
- Shared process factory + ExtractionService injection
- In-memory plan observe + telemetry
- Focused tests + ExecPlan/docs

**Explicit zero-diff (do not modify):**

- `modules/extraction/pipeline.py` and Gemini baseline authority
- `modules/extraction/*_candidates.py` extract/validate/resolve bodies (import name constants only)
- `core/application/*_shadow.py` field shadow modules (call sites pass `process=`; do not rewrite field logic)
- `core/application/candidate_persistence.py` / `extraction_jobs.py` (save-time shared index → M08c)
- `core/database.py` / any Alembic migration / `extraction_plans` table
- `extracted_fields.selected_candidate_id` and companion resolution columns (→ M08d)
- Quality gate / cross-field resolver / OCR / pdf-inspector (→ M08e–g)
- `new_runtime_authority` / promotion
- M09 review UI; M10 coverage/table extractors
- Stale deviation-record full rewrite (optional one-line note only)

## Non-goals

Do not:

- implement plan-driven skipping of field extractors (still run all nine when `CANDIDATE_GENERATION_MODE=shadow`);
- persist plans, resolutions, or candidates beyond existing M07 paths;
- write resolution metadata columns;
- add `ocr_fallback`, `targeted_escalation`, or `new_runtime_authority` flags;
- integrate `document_routing.py` or change Gemini routing;
- run pdf-inspector bake-off or add OCR adapters;
- implement `QualityGate` / `CandidateResolver` cross-field logic;
- change canonical save behavior;
- remove the Gemini baseline;
- expand into M08b–h surfaces in this PR.

## Architecture invariants

- Provider outputs map into provider-neutral contracts.
- Missing evidence does not become invented data.
- New behavior defaults to disabled or shadow mode.
- Previous extraction and policy history remains immutable.
- External calls do not occur inside DB transactions (M08a has no new DB writes).
- Tenant boundaries remain enforceable.
- Old Alembic revisions are immutable.
- Gemini remains authoritative; DI remains shadow/telemetry only.

## Expected interfaces

```python
# core/application/shared_document_representation.py
def make_shared_process(
    inner: Callable[[SourceDocumentInput], DocumentRepresentation] = process_document_core,
) -> Callable[[SourceDocumentInput], DocumentRepresentation]:
    """Return a callable that parses once per source.sha256 for this request."""
    ...

# core/application/extraction_plan_shadow.py
REGISTERED_DETERMINISTIC_EXTRACTOR_IDS: tuple[str, ...]  # exactly the nine *_EXTRACTOR_NAME values, stable order

def build_shadow_extraction_plan(*, candidate_generation_mode: str) -> ExtractionPlan:
    ...

@dataclass(frozen=True)
class ExtractionPlanShadowOutcome:
    status: Literal["success", "failure"]
    duration_ms: int
    extractor_id_count: int | None = None
    candidate_generation_mode: str | None = None
    failure_code: str | None = None

def observe_extraction_plan_shadow(
    *,
    candidate_generation_mode: str,
    emit: Callable[..., object] = log_event,
) -> ExtractionPlanShadowOutcome:
    """Build in-memory ExtractionPlan; emit extraction_plan_shadow_observed; never raise."""
    ...

# Telemetry allowlist (success): mode, extractor_id_count, extractor_ids (tuple/list of id strings only),
# candidate_generation_mode, provider_call_count=0, retry_count=0, estimated_cost_usd=0.0
# Failure: mode, failure_code=extraction_plan_shadow_failed
# Never: policy values, PDF text, filenames, sha256, budgets with customer data
```

## Decision Log (packet-locked)

| ID | Decision |
|---|---|
| D-M08A-1 | First M08 slice = shared parse + in-memory plan shadow only; full M08 split into follow-ons |
| D-M08A-2 | Flag name `EXTRACTION_PLAN_MODE` (`disabled\|shadow`); no `extraction_plans` table |
| D-M08A-3 | Plan `extractor_ids` = all nine registered deterministic extractors when `CANDIDATE_GENERATION_MODE=shadow`, else empty; no document_type/policy_type routing yet |
| D-M08A-4 | Shared `process=` cache activates for document-core + field shadows in one `process_pdf`; plan observe does not require a parse |
| D-M08A-5 | M08a does **not** select/skip extractors; run-all field shadows preserved until M08b |
| D-M08A-6 | QualityOutcome vocabulary stays M02 `accept\|review\|escalate`; historical `shadow_accept` names deferred |
| D-M08A-7 | M01 may proceed in parallel; M08a shadow foundation does not wait on evaluation corpus (D-M01-1) |
| D-M08A-8 | Resolution-column writes explicitly deferred to M08d (risk R-M08-3) |

## Database impact

- New migration required: **no**
- Tables: none
- Columns: none
- Constraints / indexes / backfill: none
- Upgrade / downgrade: N/A
- Tenant isolation: N/A (no new rows)
- Binary/artifact handling: none (in-memory representation only; no PDF bytes in DB)

## Feature flags and authority

- Flag: `EXTRACTION_PLAN_MODE`
- Default: `disabled`
- Disabled behavior: no plan observe; existing DI flags unchanged; baseline-only when all DI flags disabled
- Shadow behavior: in-memory `ExtractionPlan` + one telemetry event after successful baseline; shared parse when other DI shadows run
- Existing flags: unchanged semantics; shared `process=` is an implementation detail under their shadow paths
- Promotion not included: `new_runtime_authority` remains absent/disabled; M08a cannot grant authority

## Telemetry

Record for `extraction_plan_shadow_observed`:

- stage/event name; status; duration_ms
- implementation via extractor id count + ordered extractor_ids (registry codes only)
- provider_call_count=0; retry_count=0; estimated_cost_usd=0.0
- candidate_generation_mode echo
- result status; failure_code on failure
- **Never** source text, field values, filenames, or raw PDF metadata beyond allowlist

Shared parse: no separate required event in M08a (latency improvement observable via fewer processor calls in tests / existing shadow durations). Optional future stage metric deferred.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success plan shadow | unit/service | One plan event; `extractor_id_count==9` when candidate_generation shadow; baseline tuple preserved |
| Empty extractor ids | unit | `candidate_generation_mode=disabled` → `extractor_ids==()` / count 0; event still emitted in plan-shadow mode |
| Invalid flag | unit | `EXTRACTION_PLAN_MODE=enabled` raises ValueError at resolve |
| Shared parse once | unit/service | Instrumented inner process called exactly once for doc-core + 9 fields |
| Feature flag disabled | service | No plan event; no shared-process requirement; baseline unchanged |
| Plan runner failure | service | Contained; baseline returned; field shadows still run when enabled |
| Provider failure | N/A | No new provider calls |
| Tenant mismatch | N/A | No persistence |
| Baseline unchanged | service | Return tuple identical; Gemini path still invoked first |
| Evidence integrity | regression | `tests/test_candidate_persistence.py` still asserts resolution columns None |
| Migration | N/A | none |

## Verification commands

```text
pytest tests/test_extraction_plan_shadow.py -v
pytest tests/test_document_intelligence_contracts.py tests/test_document_core_shadow.py tests/test_effective_date_shadow.py tests/test_policy_number_shadow.py -v
pytest tests/test_candidate_persistence.py -v -k "selected_candidate or resolution" 
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
```

Additional commands:

```text
# no migration
# no live accuracy required for M08a
```

## Acceptance criteria

Packet-specific:

- [ ] `EXTRACTION_PLAN_MODE` exists in config/runtime/streamlit/.env.example; default `disabled`; only `disabled|shadow` accepted.
- [ ] `EXTRACTION_PLAN_MODE=shadow` after successful baseline emits exactly one `extraction_plan_shadow_observed` with allowlisted metadata; failure is contained.
- [ ] `build_shadow_extraction_plan` returns nine registered extractor ids iff candidate generation is shadow, else empty; uses `ExtractionPlan` from contracts.
- [ ] With document-core + candidate-generation shadows enabled, underlying document-core processor runs **once** per `process_pdf` via shared `process=`.
- [ ] `EXTRACTION_PLAN_MODE=disabled` preserves prior behavior (no plan event).
- [ ] No Alembic migration; no writes to `selected_candidate_id` / resolution columns; `tests/test_candidate_persistence.py` resolution assertions still pass.
- [ ] ExecPlan + `docs/EXTRACTION.md` + execplans README updated; Worker handoff complete.

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet.
- [ ] Rollback steps below are still accurate after the change.

## Stop conditions

Stop when:

- repository contradicts the packet (e.g. plan/persistence already landed differently);
- an old migration would need editing;
- authority would change or resolution columns would be written;
- scope expands into M08b–h (registry selection, OCR, quality gate, bake-off, save-time index);
- rollback cannot be defined.

## Rollback

1. Set `EXTRACTION_PLAN_MODE=disabled` (default).
2. Revert or disable merge of `extract/08a-extraction-plan-shadow`.
3. Existing DI flags remain independently disableable; Gemini baseline unchanged.
4. No schema rollback (no migration).

## Required final report

1. Summary
2. Files changed
3. Schema impact
4. Feature flags and authority
5. Tests added
6. Commands and outcomes
7. Skipped checks
8. Security/tenant considerations
9. Performance/cost impact (document expected parse-count reduction)
10. Risks
11. Rollback
12. Next bounded task: **M08b — plan-driven field registry / selective extractor invocation** (not authorized by this packet)

## Merge readiness evidence (for Tester/Reviewer after implementation)

- Focused tests + deterministic suite green
- Migration checks: none
- Authority: baseline; plan flag default disabled
- Review gate: no unresolved blocker/high on authority, schema, security
- Human merge to `new-extraction-pipeline` only after Reviewer

---

**APPROVAL GATE:** Cleared 2026-08-08. `task_packet_path=.agent/task_packets/m08a_extraction_plan_shadow.md`; `approval_record_path=.agent/task_packets/m08a_extraction_plan_shadow_approval.md`. Implement workflow authorized for this packet only.