# Implementation Task Packet — M06a Policy-Number Shadow Skeleton

## Task identity

- Milestone: M06 — First walking skeleton (slice A of two; slice B = persistence after Path B)
- Task: Deterministic in-memory policy-number extractor + validator + resolver over the M04
  `DocumentRepresentation`, with flag-gated post-baseline shadow execution and safe
  match/mismatch telemetry against the Gemini baseline value. No persistence of any kind.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `45c0777`, Alembic head `p2q3r4s5t6u7` at planning)
- Milestone branch: `extract/06-policy-number-walking-skeleton`
- Authority effect: `shadow` (telemetry-only; baseline output byte-identical)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- **Status: APPROVED FOR IMPLEMENTATION (2026-08-06, explicit user approval of D-M06-1 through D-M06-7 including D-M06-2)**

## Required reading

1. `AGENTS.md` — Milestone 6, feature flags, confidence/review, security sections
2. Accepted ADR: none new; M04/M05 Decision Log conventions apply
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m06_policy_number_walking_skeleton.md` (created by this milestone)
4. Architecture roadmap sections: candidate producers → validation → resolution → shadow comparison
5. Relevant implementation files:
   - `core/document_intelligence_contracts.py` (`FieldCandidate`, `CandidateValidation`, `FieldResolution`, `DocumentRepresentation`)
   - `core/application/document_core_shadow.py` (containment + telemetry-allowlist pattern to mirror)
   - `modules/extraction/document_core_processor.py` (`process_document_core`)
   - `modules/extraction/coverage_text_candidates.py` (conservative deterministic-extractor precedent)
   - `core/extraction_service.py`, `core/platform/config.py`, `core/platform/runtime.py`,
     `core/platform/streamlit_adapter.py`, `core/application/extraction_jobs.py` (flag threading precedent)
6. Relevant tests: `tests/test_document_core_shadow.py` (structure to mirror)
7. Database/security docs: `docs/SECURITY.md` (telemetry PII rules)

## Verified current behavior

- Entry point: `ExtractionService.process_pdf` (UI + job executor) → `modules/extraction/pipeline.process_pdf` → `GeminiExtractionPipeline.run` returning `(data, usage_metadata, error)`.
- Baseline field: `data["policy"]["policy_number"]` (`gl_flat_limits.py:221`).
- Current shadow: `document_core_mode == "shadow"` triggers `observe_document_core_shadow` after baseline success; page-count comparison only; `field_comparison: "unavailable"` in telemetry.
- Current flags: `DOCUMENT_CORE_MODE` (`disabled|shadow`) only.
- M05 tables exist but have no writers; `extraction_candidate_evidence.region_id` is NOT NULL and FKs to `document_regions`, which is empty (no Path B writer).
- Document rows are created only at save time via `DocumentProvenanceService.persist_extraction_document` called from `policy_persistence.py` — there is no `document_id` at extraction time.
- `GeminiBaselineAdapter` exists and remains intentionally unwired; `ExtractionService` calls the pipeline directly. Unchanged in this milestone.

## Objective

> After a successful Gemini baseline run, when `CANDIDATE_GENERATION_MODE=shadow`, the system
> deterministically produces zero or more in-memory policy-number `FieldCandidate`s with
> in-memory word-region evidence references, validates and resolves them, optionally compares
> the resolution to the baseline value, and emits exactly one allowlisted telemetry event —
> while the returned baseline tuple, canonical save behavior, and all persistence remain
> byte-identical in every flag state and failure mode.

## Scope

Allowed files/modules:

- `modules/extraction/policy_number_candidates.py` — NEW: pure extractor/validator/resolver over `DocumentRepresentation`
- `core/application/policy_number_shadow.py` — NEW: contained orchestration + telemetry (mirrors `document_core_shadow.py`)
- `core/extraction_service.py` — add gated post-baseline call (parallel to M04 hook)
- `core/platform/config.py` — `resolve_candidate_generation_mode`, `resolve_shadow_field_comparison_mode`, two `RuntimeSettings` fields
- `core/platform/runtime.py`, `core/application/extraction_jobs.py`, `core/platform/streamlit_adapter.py` — thread the two settings (mirror `document_core_mode` threading exactly)
- `.env.example` — two documented, default-disabled entries
- `tests/test_policy_number_shadow.py` — NEW
- `docs/EXTRACTION.md` — short shadow-skeleton section
- `docs/execplans/insurance_document_intelligence_m06_policy_number_walking_skeleton.md` + `docs/execplans/README.md` index row
- `.agent/task_packets/m06a_policy_number_shadow_skeleton.md` (this packet)

Expected additions or changes: exactly the interfaces specified below; nothing else.

## Non-goals

Do not:

- persist candidates, evidence, regions, pages, or component runs (M06b, after Path B);
- create `Document` rows at extraction time or alter document-identity semantics;
- implement M04 Path B region persistence;
- wire `GeminiBaselineAdapter` into the runtime;
- add any second field beyond `policy.policy_number`;
- add OCR, provider calls, retries, caching, or escalation;
- log or emit policy-number values, matched text, normalized values, or baseline values anywhere;
- modify `observe_document_core_shadow`, its telemetry, or M04 tests;
- change canonical save behavior;
- remove the current Gemini baseline;
- add unrelated future architecture (planner, quality gate, review UI).

## Architecture invariants

- Provider outputs map into provider-neutral contracts — the skeleton consumes only `DocumentRepresentation` and M02 candidate types.
- Missing evidence does not become invented data — no label match means zero candidates, never a null-value candidate.
- New behavior defaults to disabled; both flags off preserves today's behavior with no new imports executed on the hot path beyond module load.
- Previous extraction and policy history remain immutable — nothing is written.
- No external calls; no DB transaction interaction (the shadow takes no session).
- Tenant boundaries: not applicable — no persistence (asserted by test).
- Old Alembic revisions are immutable — no migration in this milestone.

## Expected interfaces

```python
# modules/extraction/policy_number_candidates.py
POLICY_NUMBER_FIELD = "policy.policy_number"          # D-M06-2
POLICY_NUMBER_EXTRACTOR_NAME = "policy_number_label_extractor"
POLICY_NUMBER_EXTRACTOR_VERSION = "1.0.0"
CONFIGURATION_FINGERPRINT: str  # sha256 of the versioned label-pattern/charset config string

def extract_policy_number_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored extraction from page native text.

    Labels (case-insensitive): 'policy number', 'policy no', 'policy #', 'policy num'.
    The value token following the label must match the plausibility charset.
    evidence_refs: opaque in-memory refs 'page=<n>;word=<reading_order>' resolving to
    word regions on the matched page (geometry only, never text).
    """

def normalize_policy_number(value: str) -> str:
    """strip → uppercase → collapse internal whitespace. Nothing else (D-M06-5)."""

def validate_policy_number_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff 5 <= len(normalized) <= 30 and charset is A-Z 0-9 - / . space.
    reason_code in {'plausible_format', 'too_short', 'too_long', 'invalid_characters'}."""

def resolve_policy_number(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalized value.
    One distinct value  -> selected, reason 'single_normalized_value'
    Multiple distinct   -> selected=None, reason 'conflicting_candidates'
    Zero valid          -> selected=None, reason 'no_valid_candidates'"""
```

```python
# core/application/policy_number_shadow.py
@dataclass(frozen=True)
class PolicyNumberShadowOutcome:
    status: Literal["success", "failure"]
    duration_ms: int
    candidate_count: int | None = None
    valid_candidate_count: int | None = None
    distinct_normalized_count: int | None = None
    evidence_region_count: int | None = None
    resolution_status: str | None = None      # resolved | conflicting_candidates | no_valid_candidates
    resolution_reason_code: str | None = None
    field_comparison: str | None = None       # match_exact | match_normalized | mismatch |
                                              # baseline_missing | candidate_missing |
                                              # both_missing | disabled
    extractor_name: str | None = None
    extractor_version: str | None = None
    configuration_fingerprint: str | None = None
    processor_name: str | None = None
    processor_version: str | None = None
    failure_code: str | None = None

def observe_policy_number_shadow(
    file_bytes: bytes,
    baseline_data: Mapping[str, Any] | None,
    *,
    compare: bool,
    process: Callable[[SourceDocumentInput], DocumentRepresentation] = process_document_core,
    emit: Callable[..., object] = log_event,
) -> PolicyNumberShadowOutcome:
    """Fully contained like observe_document_core_shadow: any internal failure yields a
    'failure' outcome; telemetry emission failures are swallowed; callers always keep the
    baseline tuple. Emits event 'policy_number_shadow_observed' with a fixed metadata
    allowlist (counts, statuses, reason codes, identities, duration, provider_call_count=0,
    retry_count=0, estimated_cost_usd=0.0). No values, no text, no evidence text."""
```

```python
# core/extraction_service.py — additions only
class ExtractionService:
    def __init__(self, session, *,
                 document_core_mode: str = "disabled",
                 candidate_generation_mode: str = "disabled",
                 shadow_field_comparison_mode: str = "disabled",
                 shadow_runner=observe_document_core_shadow,
                 policy_number_shadow_runner=observe_policy_number_shadow): ...

    # in process_pdf, after the existing M04 block, same containment pattern:
    # if self.candidate_generation_mode == "shadow" and _baseline_succeeded(baseline_result):
    #     try:
    #         self._policy_number_shadow_runner(
    #             file_bytes, baseline_result[0],
    #             compare=self.shadow_field_comparison_mode == "shadow")
    #     except Exception:
    #         pass
```

## Database impact

- New migration required: **no**.
- Tables/columns/constraints/indexes/backfill: none.
- The dormant M05 tables remain dormant; this milestone exercises the M02 in-memory contracts, deliberately not the M05 schema (D-M06-1).
- Tenant isolation: not applicable — no persistence.

## Feature flags and authority

- Flag 1: `CANDIDATE_GENERATION_MODE` ∈ {`disabled`, `shadow`}; **default `disabled`**; invalid values raise (mirror `resolve_document_core_mode`). Gates the whole skeleton.
- Flag 2: `SHADOW_FIELD_COMPARISON_MODE` ∈ {`disabled`, `shadow`}; **default `disabled`**. Effective only when flag 1 is `shadow`; when disabled, telemetry reports `field_comparison: "disabled"` and never inspects baseline data.
- Both resolved from environment (and Streamlit secrets, never session state — mirror `DOCUMENT_CORE_MODE` handling in `streamlit_adapter.py`).
- Disabled behavior: `process_pdf` output and side effects identical to today; the shadow runner is never invoked.
- Shadow behavior: telemetry only; the baseline tuple is returned unchanged even if the shadow raises.
- Promotion not included: no authority flag exists or is added; auto-accept remains impossible.

## Security

- No policy-number values, matched text, normalized values, baseline values, snippets, or document bytes in telemetry, logs, or exceptions — fixed metadata allowlist, mirroring `_emit_outcome` in `document_core_shadow.py`.
- Evidence refs carry page number + reading order only (geometry pointers), never region text.
- No new secrets, no provider calls, no raw payload retention, no authorization surface change.

## Cost/latency

- Zero provider calls, zero tokens, `estimated_cost_usd = 0.0` recorded per event.
- Local PyMuPDF parse per shadowed document; `duration_ms` recorded.
- Accepted trade-off (D-M06-4): when both `DOCUMENT_CORE_MODE=shadow` and `CANDIDATE_GENERATION_MODE=shadow`, the document is parsed locally twice. Independence between M04 and M06 flags is worth the measurable, local-only cost; unification is a candidate M06b/M08 cleanup.

## Telemetry

One event `policy_number_shadow_observed` per shadowed extraction, recording: stage (`shadow`), extractor name/version, configuration fingerprint, processor name/version, duration_ms, retries (0), tokens/cost (0), candidate/valid/distinct/evidence counts, resolution status + reason code, field-comparison outcome, failure code on failure. Nothing else.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success | unit, synthetic in-memory representation | label + plausible value → ≥1 candidate with evidence refs; resolution `single_normalized_value`; comparison `match_exact`; metadata allowlist asserted key-by-key |
| Empty/missing | unit | no label in text → 0 candidates; resolution `no_valid_candidates`; comparison `candidate_missing` (or `both_missing` when baseline value also absent) |
| Invalid | unit | malformed PDF bytes → contained `failure` outcome with `failure_code`; caller still receives baseline tuple |
| Duplicate/idempotent | unit | same bytes twice → identical outcomes; identical values on two pages dedupe to one distinct normalized value |
| Conflict | unit | two different plausible values → resolution `conflicting_candidates`, both candidates counted (competing candidates preserved) |
| Feature flag disabled | unit | `candidate_generation_mode="disabled"` → runner never called; comparison flag disabled → `field_comparison == "disabled"` and baseline data never read |
| Provider failure | unit | baseline error tuple → shadow never invoked (reuses `_baseline_succeeded`) |
| Tenant mismatch | assertion | shadow takes no session and performs no ORM/SQL access (test asserts no session attribute use) |
| Baseline unchanged | unit | shadow raising/failing → `process_pdf` returns the identical baseline tuple object |
| Evidence integrity | unit | every candidate's refs resolve to real word regions on the matched page; no telemetry key contains value text |
| Config/threading | unit | invalid mode strings raise; `RuntimeSettings.from_env` defaults; Streamlit secrets-not-session-state; `AppRuntime` and job executor propagate both modes (mirror `test_document_core_shadow.py`) |
| Migration | n/a | none — no schema change |

## Verification commands

```text
pytest tests/test_policy_number_shadow.py -v
pytest tests/test_document_core_shadow.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

Live accuracy intentionally skipped: no provider behavior changes. No migration commands: no schema change.

## Acceptance criteria

- [ ] Both flags default disabled; disabled state is bit-identical to current behavior and tested.
- [ ] Extractor/validator/resolver are pure functions over M02 contracts; competing candidates preserved through resolution.
- [ ] Every candidate carries ≥1 in-memory evidence ref resolving to a word region.
- [ ] Exactly one allowlisted telemetry event per shadowed run; no value/text leakage (tested).
- [ ] Shadow failure of any kind never alters the returned baseline tuple (tested).
- [ ] M04 shadow behavior and tests unchanged.
- [ ] Baseline remains available; canonical save behavior is unchanged; no persistence added.
- [ ] Focused tests and deterministic suite pass; `docs/EXTRACTION.md`, ExecPlan, and README index updated.
- [ ] Rollback documented.

## Stop conditions

Stop and report when:

- the repository contradicts this packet (e.g. a policy-number candidate extractor already exists);
- any change would require persistence, `Document` creation, or editing an existing migration;
- authority or canonical save behavior would change;
- telemetry cannot be made value-free without losing the comparison signal;
- scope pressure adds a second field, OCR, persistence, or planner logic;
- the deterministic suite fails for unrelated reasons (report; do not repair unrelated tests).

## Rollback

- Runtime: set `CANDIDATE_GENERATION_MODE=disabled` (and/or `SHADOW_FIELD_COMPARISON_MODE=disabled`) — immediate, no deploy required beyond env change.
- Code: revert the milestone branch commits; no schema or data cleanup exists by construction.
- Baseline: untouched throughout.

## Decision Log (ADR-level, proposed for approval)

- **D-M06-1 — Split M06 into M06a (this packet, in-memory/telemetry-only) and M06b (persistence).** DB evidence requires persisted regions (M05 D6, risk R1) and candidates require a `document_id` that does not exist at extraction time (documents are save-time creations via `DocumentProvenanceService`). Persisting evidence is structurally blocked; do not broaden the milestone.
- **D-M06-2 — Canonical field identifier is the dotted path `policy.policy_number`** for `FieldCandidate.field_name` and future `extraction_candidates.field_name` values, per AGENTS.md M06; the un-namespaced `policy_number` remains a baseline-JSON key only. Comparison reads `baseline_data["policy"]["policy_number"]`.
- **D-M06-3 — Two independent mode flags** (`CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE`), both `disabled|shadow`, defaulting disabled, following the `DOCUMENT_CORE_MODE` resolution/threading pattern exactly. AGENTS.md requires candidate generation and shadow comparison to be independently controllable.
- **D-M06-4 — Reuse `process_document_core` for the representation; keep the M06 shadow independent of the M04 shadow module.** Accepted cost: a second local parse when both shadows are enabled (measurable via `duration_ms`; unification deferred).
- **D-M06-5 — Conservative normalization** (strip, uppercase, collapse whitespace) with comparison distinguishing `match_exact` from `match_normalized`, so normalization can never silently mask a real disagreement.
- **D-M06-6 — Baseline is the comparison target, not a candidate producer.** No `GeminiBaselineAdapter` wiring; the deterministic extractor is the only producer in M06a.
- **D-M06-7 — Hook point is `ExtractionService.process_pdf` after baseline success**, as a second contained post-baseline block parallel to the M04 hook, preserving `_baseline_succeeded` gating and the outer try/except boundary.

## Known risks

- **R1:** Label-anchored extraction will miss unlabeled or table-embedded policy numbers → shows up as `candidate_missing` telemetry, which is the desired measurement, not a defect to chase in this slice.
- **R2:** Double local parse when both shadows are enabled (D-M06-4) — bounded, local, measured.
- **R3:** `field_name` value convention (D-M06-2) constrains M06b rows; if the user prefers `policy_number`, decide before approval, not after implementation.

