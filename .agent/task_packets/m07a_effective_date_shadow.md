# Task Packet — M07a Effective-Date Shadow\n\n## Task identity

- Milestone: M07 — Scalar extractors (slice A of N; one field per slice per AGENTS.md M07)
- Task: Deterministic in-memory `policy.effective_date` extractor + validator + resolver over the
  M04 `DocumentRepresentation`, executed as a second post-baseline shadow under the existing
  `CANDIDATE_GENERATION_MODE` flag, with value-free match/mismatch telemetry against the Gemini
  baseline value. No persistence of any kind.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `3922bc4` at planning; includes M06a/M06b/M06c)
- Milestone branch: `extract/07a-effective-date-shadow`
- Authority effect: `shadow` (telemetry-only; baseline output byte-identical)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- **Status: APPROVED — user approved 2026-08-07 (with docs restore; restore already merged to NEP). Worker implementation authorized on `extract/07a-effective-date-shadow`.**

## Required reading

1. `AGENTS.md` — Milestone 7 (scalar extractors), feature flags, confidence/review, security sections
2. Accepted ADR: none new; D-M06-1 through D-M06-7 conventions apply and are extended below
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07a_effective_date_shadow.md` (created by this milestone)
4. Architecture roadmap sections: candidate producers → validation → resolution → shadow comparison
5. Relevant implementation files:
   - `modules/extraction/policy_number_candidates.py` (extractor pattern to mirror exactly)
   - `core/application/policy_number_shadow.py` (contained shadow + telemetry allowlist to mirror)
   - `core/extraction_service.py` (post-baseline hook; gains one injectable runner)
   - `core/application/extraction_corrections.py` (`_canonical_date`, `canonical_field_value` — normalization anchor)
   - `modules/extraction/extraction_response.py:156` (baseline location `data["policy"]["effective_date"]`)
   - `core/application/candidate_persistence.py` (M06c writer — out of scope, must remain policy-number-only)
6. Relevant tests: `tests/test_policy_number_shadow.py` (19-test structure to clone)
7. Database/security docs: `docs/SECURITY.md` (telemetry PII rules)

## Verified current behavior

- Entry point: `ExtractionService.process_pdf` → baseline `modules/extraction/pipeline.process_pdf` returning `(data, usage_metadata, error)`.
- Baseline field: `data["policy"]["effective_date"]` (`extraction_response.py:156`); the Gemini prompt requests `YYYY-MM-DD` when parseable, else the string as printed (`prompts.py:114`).
- Existing shadows: `document_core_mode == "shadow"` runs the M04 shadow; `candidate_generation_mode == "shadow"` runs `observe_policy_number_shadow` after baseline success, each in its own try/except (`core/extraction_service.py:54-72`).
- Existing flags: `DOCUMENT_CORE_MODE`, `CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE`, `DOCUMENT_CORE_PERSISTENCE_MODE`, `CANDIDATE_PERSISTENCE_MODE` — all `disabled|shadow`, default disabled, fully threaded (verified by `test_runtime_and_job_executor_propagate_modes`).
- M06c save-time persistence (`persist_policy_number_candidates`) is hardcoded to the policy-number extractor and gated by `CANDIDATE_PERSISTENCE_MODE`; it does not discover other field extractors.
- Canonical date comparison for corrections uses `_canonical_date` (`extraction_corrections.py:19`): `datetime`/`date` → ISO; strings tried against `%Y-%m-%d` then `%m/%d/%Y`; otherwise casefolded text.
- No effective-date candidate extractor exists anywhere (`rg effective_date modules/extraction core/application` shows baseline schema/prompt/response and corrections usage only).

## Objective

> After a successful Gemini baseline run, when `CANDIDATE_GENERATION_MODE=shadow`, the system
> additionally produces zero or more in-memory `policy.effective_date` `FieldCandidate`s with
> in-memory word-region evidence references, validates and resolves them, optionally compares
> the resolution to the baseline value under `SHADOW_FIELD_COMPARISON_MODE`, and emits exactly
> one allowlisted `effective_date_shadow_observed` telemetry event — while the returned baseline
> tuple, canonical save behavior, the policy-number shadow, and all persistence remain
> byte-identical in every flag state and failure mode.

## Scope

Allowed files/modules:

- `modules/extraction/effective_date_candidates.py` — NEW: pure extractor/normalizer/validator/resolver over `DocumentRepresentation`
- `core/application/effective_date_shadow.py` — NEW: contained orchestration + telemetry (mirrors `policy_number_shadow.py`)
- `core/extraction_service.py` — add `effective_date_shadow_runner` parameter and a contained call inside the existing `candidate_generation_mode == "shadow"` gate
- `tests/test_effective_date_shadow.py` — NEW (clone `test_policy_number_shadow.py` structure)
- `docs/EXTRACTION.md` — extend the shadow-skeleton section with the second field
- `docs/execplans/insurance_document_intelligence_m07a_effective_date_shadow.md` + `docs/execplans/README.md` index row
- `.agent/task_packets/m07a_effective_date_shadow.md` (this packet)
- `.env.example` — comment-only clarification that `CANDIDATE_GENERATION_MODE` now gates both field shadows (no new variables)

Expected additions or changes: exactly the interfaces specified below; nothing else.
**No changes** to `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`, `core/application/extraction_jobs.py`, `core/application/policy_number_shadow.py`, `modules/extraction/policy_number_candidates.py`, or `core/application/candidate_persistence.py`.

## Non-goals

Do not:

- persist effective-date candidates, evidence, regions, pages, or component runs (M07b extends the M06c writer under `CANDIDATE_PERSISTENCE_MODE`);
- add `expiration_date` or any other field (each is its own M07 slice);
- add new feature flags or new `RuntimeSettings` fields;
- parse policy-period ranges ("01/01/2024 to 01/01/2025") or multi-token prose dates ("January 15, 2024");
- introduce a multi-field candidate orchestrator, planner, registry, or shared-representation cache;
- modify the policy-number shadow, its telemetry, or M06 tests;
- log or emit date values, matched text, normalized values, or baseline values anywhere;
- add OCR, provider calls, retries, caching, or escalation;
- change canonical save behavior;
- remove the current Gemini baseline;
- add unrelated future architecture.

## Architecture invariants

- Provider outputs map into provider-neutral contracts — the shadow consumes only `DocumentRepresentation` and M02 candidate types.
- Missing evidence does not become invented data — no label match or no parseable date means zero candidates, never a null-value candidate.
- New behavior is inert when `CANDIDATE_GENERATION_MODE=disabled`; that state remains bit-identical to the current NEP tip.
- Previous extraction and policy history remain immutable — nothing is written.
- No external calls; no DB transaction interaction (the shadow takes no session).
- Tenant boundaries: not applicable — no persistence (asserted by test).
- Old Alembic revisions are immutable — no migration in this milestone.
- `modules/extraction/` must not import from `core/application/` (dependency direction); normalization is reimplemented, not imported from `extraction_corrections` (D-M07-5).

## Expected interfaces

```python
# modules/extraction/effective_date_candidates.py
EFFECTIVE_DATE_FIELD = "policy.effective_date"            # D-M07-3
EFFECTIVE_DATE_EXTRACTOR_NAME = "effective_date_label_extractor"
EFFECTIVE_DATE_EXTRACTOR_VERSION = "1.0.0"
CONFIGURATION_FINGERPRINT: str  # sha256 of the versioned label/format config string

def extract_effective_date_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored extraction from page word regions.

    Label phrases (case-insensitive, mirroring the M06a token-window mechanics):
    ('effective', 'date'), ('eff', 'date'), plus compacted single-token forms
    ('effectivedate', 'effdate'). 'policy effective date' matches via the
    two-token window at offset 1. Bare 'effective' is NOT a label (too loose).
    The value must be the single token following the label (after ':' cleanup)
    and must parse as %m/%d/%Y or %Y-%m-%d. evidence_refs: 'page=<n>;word=<reading_order>'
    covering label + value words (geometry only, never text)."""

def normalize_effective_date(value: str) -> str:
    """Mirror _canonical_date string semantics exactly (D-M07-5):
    try %Y-%m-%d, then %m/%d/%Y → ISO date string; otherwise strip + casefold.
    Alignment with canonical_field_value('effective_date', ...) is test-asserted."""

def validate_effective_date_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff normalization yields an ISO date with 1990 <= year <= 2100.
    reason_code in {'parseable_date', 'unparseable_date', 'implausible_year'}."""

def resolve_effective_date(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalized ISO value.
    One distinct value  -> selected, reason 'single_normalized_value'
    Multiple distinct   -> selected=None, reason 'conflicting_candidates'
    Zero valid          -> selected=None, reason 'no_valid_candidates'"""
```

```python
# core/application/effective_date_shadow.py
EFFECTIVE_DATE_SHADOW_FAILED = "effective_date_shadow_failed"

@dataclass(frozen=True)
class EffectiveDateShadowOutcome:
    # identical field set to PolicyNumberShadowOutcome
    status: Literal["success", "failure"]
    duration_ms: int
    candidate_count: int | None = None
    valid_candidate_count: int | None = None
    distinct_normalized_count: int | None = None
    evidence_region_count: int | None = None
    resolution_status: str | None = None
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

def observe_effective_date_shadow(
    file_bytes: bytes,
    baseline_data: Mapping[str, Any] | None,
    *,
    compare: bool,
    process: Callable[[SourceDocumentInput], DocumentRepresentation] = process_document_core,
    emit: Callable[..., object] = log_event,
) -> EffectiveDateShadowOutcome:
    """Fully contained like observe_policy_number_shadow. Baseline read path:
    baseline_data['policy']['effective_date']. match_exact = raw strings equal;
    match_normalized = normalize_effective_date() values equal (typically
    '01/15/2024' vs '2024-01-15'). Emits event 'effective_date_shadow_observed'
    with the fixed M06a metadata allowlist (counts, statuses, reason codes,
    identities, duration, provider_call_count=0, retry_count=0, token_count=0,
    estimated_cost_usd=0.0). No values, no text, no evidence text."""
```

```python
# core/extraction_service.py — additions only
class ExtractionService:
    def __init__(self, session, *,
                 document_core_mode: str = "disabled",
                 candidate_generation_mode: str = "disabled",
                 shadow_field_comparison_mode: str = "disabled",
                 shadow_runner=observe_document_core_shadow,
                 policy_number_shadow_runner=observe_policy_number_shadow,
                 effective_date_shadow_runner=observe_effective_date_shadow): ...

    # in process_pdf, inside the existing candidate_generation_mode == "shadow"
    # gate, after the policy-number call, in its OWN try/except so one field
    # shadow failing never suppresses the other (D-M07-2):
    #     try:
    #         self._effective_date_shadow_runner(
    #             file_bytes, baseline_result[0],
    #             compare=self.shadow_field_comparison_mode == "shadow")
    #     except Exception:
    #         pass
```

## Database impact

- New migration required: **no**.
- Tables/columns/constraints/indexes/backfill: none.
- The M05/M06c tables are untouched; `candidate_persistence.py` remains policy-number-only. M07b (separate packet) extends save-time persistence to effective-date candidates.
- Tenant isolation: not applicable — no persistence.

## Feature flags and authority

- **No new flags (D-M07-2).** `CANDIDATE_GENERATION_MODE=shadow` now runs both the policy-number and effective-date shadows; `SHADOW_FIELD_COMPARISON_MODE` gates baseline comparison for both.
- Defaults unchanged: both disabled → behavior bit-identical to NEP tip `3922bc4`.
- Behavior change for operators already running `CANDIDATE_GENERATION_MODE=shadow`: one additional value-free telemetry event and one additional local parse per document. This is the flag's documented intent (candidate generation, not a single field) and is called out in `docs/EXTRACTION.md` and `.env.example` comments.
- Disabled behavior: neither field runner is invoked; no new imports execute on the hot path beyond module load.
- Shadow behavior: telemetry only; the baseline tuple is returned unchanged even if either shadow raises.
- Promotion not included: no authority flag exists or is added; auto-accept remains impossible.

## Security

- No date values, matched text, normalized values, baseline values, snippets, or document bytes in telemetry, logs, or exceptions — fixed metadata allowlist identical in shape to `policy_number_shadow._emit_outcome`. Policy dates are quasi-identifying and stay value-free like policy numbers.
- Evidence refs carry page number + reading order only, never region text.
- No new secrets, no provider calls, no raw payload retention, no authorization surface change.

## Cost/latency

- Zero provider calls, zero tokens, `estimated_cost_usd = 0.0` recorded per event.
- One additional local PyMuPDF parse per shadowed document (D-M07-4): with all shadows enabled the document is parsed locally up to three times (M04 + two field shadows). Accepted, bounded, local-only, measured via per-event `duration_ms`. Representation sharing across field shadows is an explicit M08 planner concern, not an M07a abstraction.

## Telemetry

One event `effective_date_shadow_observed` per shadowed extraction, recording: mode/stage (`shadow`), extractor name/version, configuration fingerprint, processor name/version, duration_ms, provider_call_count (0), retry_count (0), token_count (0), estimated_cost_usd (0.0), candidate/valid/distinct/evidence counts, resolution status + reason code, field-comparison outcome, failure code on failure. Nothing else.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success | unit, synthetic in-memory representation | 'Effective Date: 01/15/2024' → 1 candidate with evidence refs; resolution `single_normalized_value`; comparison `match_exact` when baseline identical |
| Normalized match | unit | candidate `01/15/2024` vs baseline `2024-01-15` → `match_normalized`; distinct raw formats of the same date dedupe to one normalized value |
| Normalization alignment | unit | `normalize_effective_date` agrees with `canonical_field_value("effective_date", ...)` across ISO, US-slash, unparseable-text, and datetime-string fixtures (D-M07-5) |
| Empty/missing | unit | no label → 0 candidates; resolution `no_valid_candidates`; comparison `candidate_missing` / `both_missing` |
| Invalid | unit | label followed by non-date token → 0 candidates; `13/45/2024` → no candidate (unparseable); year 1889 → invalid `implausible_year`; malformed PDF bytes → contained `failure` outcome with `failure_code` |
| Duplicate/idempotent | unit | same bytes twice → identical outcomes; same date on two pages → one distinct normalized value |
| Conflict | unit | two different parseable dates → `conflicting_candidates`, both candidates counted |
| Feature flag disabled | unit | `candidate_generation_mode="disabled"` → neither field runner called; comparison flag disabled → `field_comparison == "disabled"` and baseline data never read |
| Both-shadow independence | unit | `candidate_generation_mode="shadow"` → both runners called once each; effective-date runner raising does not prevent the policy-number runner nor alter the baseline tuple (and vice versa) |
| Provider failure | unit | baseline error tuple → neither shadow invoked (`_baseline_succeeded` gating) |
| Tenant mismatch | assertion | shadow takes no session and performs no ORM/SQL access |
| Baseline unchanged | unit | shadow raising/failing → `process_pdf` returns the identical baseline tuple object; M06 policy-number tests still pass unmodified |
| Evidence integrity | unit | every candidate's refs resolve to real word regions on the matched page; no telemetry key contains value text (allowlist asserted key-by-key) |
| Migration | n/a | none — no schema change |

## Verification commands

```text
pytest tests/test_effective_date_shadow.py -v
pytest tests/test_policy_number_shadow.py -v
pytest tests/test_document_core_shadow.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

Live accuracy intentionally skipped: no provider behavior changes. No migration commands: no schema change.

## Acceptance criteria

- [ ] `CANDIDATE_GENERATION_MODE=disabled` is bit-identical to current behavior and tested; no new flags introduced.
- [ ] Extractor/normalizer/validator/resolver are pure functions over M02 contracts; competing candidates preserved through resolution.
- [ ] `normalize_effective_date` alignment with `canonical_field_value("effective_date", ...)` is test-asserted; `modules/extraction` gains no `core/application` import.
- [ ] Every candidate carries ≥1 in-memory evidence ref resolving to a word region.
- [ ] Exactly one allowlisted `effective_date_shadow_observed` event per shadowed run; no value/text leakage (tested).
- [ ] Field-shadow containment is independent: either shadow failing never affects the other or the baseline tuple (tested).
- [ ] M04 and M06 shadow behavior and tests unchanged; M06c persistence untouched.
- [ ] Baseline remains available; canonical save behavior unchanged; no persistence added.
- [ ] Focused tests and deterministic suite pass; `docs/EXTRACTION.md`, ExecPlan, and README index updated.
- [ ] Rollback documented.

## Stop conditions

Stop and report when:

- the repository contradicts this packet (e.g. an effective-date extractor already exists);
- any change would require persistence, new flags, config threading, or editing an existing migration;
- authority or canonical save behavior would change;
- telemetry cannot be made value-free without losing the comparison signal;
- scope pressure adds expiration_date, range parsing, an orchestrator, or persistence;
- the deterministic suite fails for unrelated reasons (report; do not repair unrelated tests).

## Rollback

- Runtime: set `CANDIDATE_GENERATION_MODE=disabled` (disables both field shadows — same lever as M06a) or `SHADOW_FIELD_COMPARISON_MODE=disabled` (comparison only). Immediate; env change only.
- Code: revert the milestone branch commits; no schema or data cleanup exists by construction. Reverting restores exactly the M06a single-field shadow.
- Baseline: untouched throughout.

## Decision Log (ADR-level, proposed for approval)

- **D-M07-1 — M07 proceeds one scalar field per slice; M07a is `policy.effective_date` in-memory shadow only, mirroring M06a; save-time persistence for this field is deferred to M07b.** The M06c writer is policy-number-specific by design; extending persistence is a separate bounded change against `CANDIDATE_PERSISTENCE_MODE`.
- **D-M07-2 — Reuse `CANDIDATE_GENERATION_MODE` and `SHADOW_FIELD_COMPARISON_MODE`; when generation is `shadow`, both field shadows run, each in its own containment boundary.** No new flags or `RuntimeSettings` fields; the flag names already describe candidate generation generally, and per-field flags would proliferate with every M07 slice. Accepted consequence: operators already in shadow mode gain one extra value-free event per document.
- **D-M07-3 — Canonical field identifier is the dotted path `policy.effective_date`**, extending D-M06-2; the baseline JSON key `effective_date` under `data["policy"]` remains the comparison read path only.
- **D-M07-4 — Independent module pair mirroring M06a; no multi-field orchestrator and no shared-representation cache in this slice.** Accepted cost: one additional local parse per shadowed document (up to three with all shadows on), measured via `duration_ms`. Representation sharing is an M08 planner concern.
- **D-M07-5 — `normalize_effective_date` reimplements `_canonical_date` string semantics (`%Y-%m-%d`, then `%m/%d/%Y`, else strip+casefold) inside `modules/extraction`, with a test asserting agreement with `canonical_field_value("effective_date", ...)`.** Importing the private `_canonical_date` would invert the modules→application dependency direction; the alignment test prevents silent drift.
- **D-M07-6 — Conservative extraction: label-anchored ('effective date', 'eff date', compacted forms), single value token, two canonical date formats only.** Policy-period ranges and prose dates are non-goals; misses surface as `candidate_missing` telemetry, which is the desired measurement.
- **D-M07-7 — New value-free telemetry event `effective_date_shadow_observed`** with the identical fixed allowlist shape as M06a; dates are quasi-identifying and never emitted.
- **D-M07-8 — `expiration_date` is excluded from this slice.** It would double extractor/label/test surface and invite policy-period range parsing; it is the natural M07 follow-on slice after M07a review.

## Known risks

- **R1:** Label-anchored, two-format extraction will miss ranges ("01/01/2024 to 01/01/2025"), prose dates, and table-embedded dates → `candidate_missing` telemetry; measurement, not a defect to chase in this slice.
- **R2:** Multiple legitimate effective dates on one document (per-coverage endorsement dates) → `conflicting_candidates`; correct and preserved, but expect a higher conflict rate than policy number.
- **R3:** Third local parse when all shadows are enabled (D-M07-4) — bounded, local, measured.
- **R4:** Operators already running `CANDIDATE_GENERATION_MODE=shadow` see new event volume immediately on deploy (D-M07-2); if per-field opt-in is preferred, decide before approval, not after implementation.


---

# Intended file 2 of 2

**Absolute path:** `/Users/lutfikeskin/Documents/GitHub/coi-app-tni/docs/execplans/insurance_document_intelligence_m07a_effective_date_shadow.md`


# Insurance Document Intelligence — M07a Effective-Date Scalar Extractor (In-Memory Shadow)

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). M07a has authority effect `shadow` (telemetry only): Gemini remains the sole authoritative extraction baseline and rollback path. No candidate, resolution, or comparison result may affect a canonical policy save, policy revision, extraction run semantics, or returned baseline tuple.

## Purpose / Big Picture

Extend the proven M06a walking skeleton to its first M07 scalar field: deterministic in-memory extraction of `policy.effective_date` over the provider-neutral `DocumentRepresentation`, candidate validation, simple resolution, and flag-gated shadow comparison against the Gemini baseline value — telemetry only, no persistence, no new flags, no authority change.

## Scope

- New pure module `modules/extraction/effective_date_candidates.py` (extractor, normalizer, validator, resolver over M02 contracts).
- New contained application function `core/application/effective_date_shadow.py` (`observe_effective_date_shadow`, event `effective_date_shadow_observed`).
- `ExtractionService` gains an injectable `effective_date_shadow_runner` invoked inside the existing `CANDIDATE_GENERATION_MODE=shadow` gate, in its own containment boundary.
- Flags reused, not added: `CANDIDATE_GENERATION_MODE` gates generation of both fields; `SHADOW_FIELD_COMPARISON_MODE` gates comparison. No platform config changes.
- Focused tests in `tests/test_effective_date_shadow.py`; docs updates.

## Explicit non-goals

No persistence (M07b extends the M06c writer separately), no `expiration_date` or other fields, no new flags, no policy-period range or prose-date parsing, no multi-field orchestrator or shared-representation cache, no OCR/provider calls, no canonical save change, no authority.

## Progress

- [ ] Task packet `.agent/task_packets/m07a_effective_date_shadow.md` — **PLANNED, awaiting explicit user approval**
- [ ] Branch `extract/07a-effective-date-shadow` created from `new-extraction-pipeline` (base `3922bc4`)
- [ ] `effective_date_candidates.py` with extractor/normalizer/validator/resolver + fingerprint
- [ ] `effective_date_shadow.py` contained orchestration + allowlisted telemetry
- [ ] `ExtractionService` second-runner hook with disabled-default behavior
- [ ] Focused tests green; M06/M04 suites unchanged; deterministic suite green
- [ ] `docs/EXTRACTION.md` section extended; README index row
- [ ] Independent Tester verification
- [ ] Independent Reviewer approval
- [ ] Commit + merge decision on `new-extraction-pipeline`

## Approval record

- **Packet:** `.agent/task_packets/m07a_effective_date_shadow.md`
- **Approved by:** (pending)
- **Approved at:** (pending)
- **Scope approved:** (pending — includes Decision Log D-M07-1 through D-M07-8)
- **Authority effect:** `shadow` (telemetry only)
- **Implementation authorized:** no

## Surprises & Discoveries

- (planning) Because M06a threaded `CANDIDATE_GENERATION_MODE`/`SHADOW_FIELD_COMPARISON_MODE` through all runtimes, M07a requires no `core/platform` changes at all — only the service hook and the two new modules.
- (planning) The Gemini prompt asks for `YYYY-MM-DD` when parseable (`prompts.py:114`), so `match_normalized` (candidate `01/15/2024` vs baseline `2024-01-15`) is the expected common outcome, and the exact/normalized split is a meaningful signal, not noise.
- (planning) `_canonical_date` is private to `core/application/extraction_corrections.py`; importing it from `modules/extraction` would invert the dependency direction, hence D-M07-5's reimplement-plus-alignment-test approach.

## Decision Log

- Decision (D-M07-1): One scalar field per M07 slice; M07a = `policy.effective_date` in-memory shadow only; persistence deferred to M07b.
  Rationale: Mirrors the proven M06a→M06c staging; the M06c writer is policy-number-specific and extending it is a separate bounded change.
- Decision (D-M07-2): Reuse both existing flags; `CANDIDATE_GENERATION_MODE=shadow` runs both field shadows, each in its own try/except.
  Rationale: The flag names already describe candidate generation generally; per-field flags would proliferate with every slice. Backward compatible; extra event is value-free.
- Decision (D-M07-3): Canonical field identifier is `policy.effective_date` (extends D-M06-2).
  Rationale: Consistent dotted-path convention for `FieldCandidate.field_name` and future candidate rows.
- Decision (D-M07-4): Independent module pair mirroring M06a; no orchestrator; accept one extra local parse (up to three with all shadows on).
  Rationale: Premature multi-field abstraction is an M08 planner concern; cost is local, bounded, and measured per event.
- Decision (D-M07-5): `normalize_effective_date` reimplements `_canonical_date` semantics with a cross-layer alignment test.
  Rationale: Preserves modules→application dependency direction while guaranteeing comparison parity with reviewed-correction canonicalization.
- Decision (D-M07-6): Conservative label-anchored extraction; two canonical date formats; ranges and prose dates out of scope.
  Rationale: Misses surface as `candidate_missing` telemetry — the desired measurement for this slice.
- Decision (D-M07-7): New value-free event `effective_date_shadow_observed` with the M06a allowlist shape.
  Rationale: Dates are quasi-identifying; telemetry stays count/status/identity-only.
- Decision (D-M07-8): `expiration_date` excluded; it is the natural next slice after M07a review.
  Rationale: Keeps the packet reviewable and avoids policy-period range parsing pressure.

## Validation and Acceptance

```text
pytest tests/test_effective_date_shadow.py -v
pytest tests/test_policy_number_shadow.py -v
pytest tests/test_document_core_shadow.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

No migration commands (no schema change). Live accuracy intentionally skipped: no provider behavior changes.

## Rollback

- Runtime: set `CANDIDATE_GENERATION_MODE=disabled` (disables both field shadows) — immediate env change; `SHADOW_FIELD_COMPARISON_MODE=disabled` narrows to comparison only.
- Code: revert milestone branch commits; restores exactly the M06a single-field shadow; no schema or data cleanup exists.
- Gemini baseline untouched throughout.

## Outcomes & Retrospective

(Complete at closure. M07b — effective-date candidate persistence via the M06c writer path — requires a separate approved packet.)


Also required if approved: one new row in `docs/execplans/README.md` under Active plans — `| [insurance_document_intelligence_m07a_effective_date_shadow.md](...) | Extend the in-memory candidate shadow to policy.effective_date with telemetry-only comparison. |`

---

# Handoff envelope

```yaml
handoff:
  id: "m07a-migration_planner-001"
  milestone: "M07a"
  repository: "lutfikeskin/coi-app-tni"
  branch: "new-extraction-pipeline"
  base_branch: "new-extraction-pipeline"
  role: "migration_planner"
  status: "complete"
  timestamp: "2026-08-06T23:59:00+03:00"
objective:
  requested: "One bounded task packet for M07a = policy.effective_date in-memory shadow, per Explorer m07-explorer-001."
  achieved: "Packet + ExecPlan draft produced with full contents and intended absolute paths (workspace read-only this session; no files written). Status PLANNED; implementation not authorized."
authority:
  before: "baseline"
  after: "baseline"   # planning only; the packet's runtime effect, if approved and implemented, is shadow
evidence:
  files:
    - "core/extraction_service.py:54-79 — VERIFIED: existing two-shadow hook and _baseline_succeeded gating"
    - "modules/extraction/extraction_response.py:156 — VERIFIED: baseline path data['policy']['effective_date']"
    - "core/application/extraction_corrections.py:19-28 — VERIFIED: _canonical_date patterns %Y-%m-%d, %m/%d/%Y, casefold fallback"
    - "core/application/candidate_persistence.py:27-35 — VERIFIED: M06c writer is policy-number-specific; gated by CANDIDATE_PERSISTENCE_MODE (config.py:74-77)"
    - "modules/extraction/prompts.py:114 — VERIFIED: baseline requests YYYY-MM-DD when parseable"
  symbols: ["observe_policy_number_shadow", "extract_policy_number_candidates", "canonical_field_value", "persist_policy_number_candidates"]
  migrations: []
  tests: ["tests/test_policy_number_shadow.py — VERIFIED: 19-test structure to clone, incl. mode-threading test making config changes unnecessary"]
  commands: ["git log --oneline -6 — VERIFIED: NEP tip 3922bc4 includes M06c"]
findings:
  - "VERIFIED: flag reuse means zero core/platform changes; M07a is smaller than M06a."
  - "INFERRED: match_normalized will dominate comparisons because the baseline emits ISO while documents print US-slash dates."
changes:
  files_changed: []          # planning only; intended paths listed in packet
  schema_changes: []
  feature_flags: ["none added; CANDIDATE_GENERATION_MODE scope broadens to both field shadows (D-M07-2)"]
verification:
  passed: []
  failed: []
  skipped: ["all — no implementation performed"]
risks:
  - "R4: operators already in shadow mode gain event volume on deploy (D-M07-2) — confirm acceptable at approval"
  - "R2: multi-effective-date documents will raise conflicting_candidates rates vs policy number"
blockers: []
rollback: "If approved work later needs rollback: CANDIDATE_GENERATION_MODE=disabled (runtime) or revert milestone branch (code); no schema exists."
next_recommended_action: "User reviews packet, decides D-M07-1..D-M07-8 (especially D-M07-2 flag reuse, R4), and records explicit approval before any Worker starts on extract/07a-effective-date-shadow."
```\n