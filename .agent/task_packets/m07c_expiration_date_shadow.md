# Task Packet — M07c Expiration-Date Shadow

## Task identity

- Milestone: M07 — Scalar extractors (slice C; one field per slice per AGENTS.md M07)
- Task: Deterministic in-memory `policy.expiration_date` extractor + validator + resolver over the
  M04 `DocumentRepresentation`, executed as a third post-baseline shadow under the existing
  `CANDIDATE_GENERATION_MODE` flag, with value-free match/mismatch telemetry against the Gemini
  baseline value. No persistence of any kind.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `e7fb31f` at planning; includes M07a/M07b)
- Milestone branch: `extract/07c-expiration-date-shadow`
- Authority effect: `shadow` (telemetry-only; baseline output byte-identical)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- **Status: APPROVED — user approved 2026-08-07 (Decision Log D-M07C-1 through D-M07C-9). Worker implementation authorized on `extract/07c-expiration-date-shadow`.**

## Required reading

1. `AGENTS.md` — Milestone 7 (scalar extractors), feature flags, confidence/review, security sections
2. Accepted ADR: none new; D-M07-1 through D-M07-8 and D-M07B-1 through D-M07B-9 conventions apply and are extended below
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07c_expiration_date_shadow.md` (created by this milestone)
4. Clone templates:
   - `.agent/task_packets/m07a_effective_date_shadow.md`
   - `modules/extraction/effective_date_candidates.py`
   - `core/application/effective_date_shadow.py`
   - `tests/test_effective_date_shadow.py`
5. Relevant implementation files:
   - `core/extraction_service.py` (post-baseline hooks; gains one injectable runner)
   - `core/application/extraction_corrections.py` (`_canonical_date`, `canonical_field_value` — normalization anchor; `expiration_date` already in `_DATE_FIELDS`)
   - `modules/extraction/extraction_response.py` (baseline location `data["policy"]["expiration_date"]`)
   - `core/application/candidate_persistence.py` (M07b generalized writer — out of scope; must not gain expiration until M07d)
6. Database/security docs: `docs/SECURITY.md` (telemetry PII rules)

## Verified current behavior

- Entry point: `ExtractionService.process_pdf` → baseline `modules/extraction/pipeline.process_pdf` returning `(data, usage_metadata, error)`.
- Baseline field: `data["policy"]["expiration_date"]` (`extraction_response.py`); the Gemini prompt requests `YYYY-MM-DD` when parseable, else the string as printed.
- Existing shadows under `candidate_generation_mode == "shadow"`: `observe_policy_number_shadow` then `observe_effective_date_shadow`, each in its own try/except (`core/extraction_service.py`).
- Existing flags: `DOCUMENT_CORE_MODE`, `CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE`, `DOCUMENT_CORE_PERSISTENCE_MODE`, `CANDIDATE_PERSISTENCE_MODE` — all `disabled|shadow`, default disabled.
- M07b save-time persistence iterates `CANDIDATE_PERSISTENCE_SPECS` for policy_number + effective_date only; expiration is not in that tuple.
- Canonical date comparison for corrections uses `_canonical_date` / `canonical_field_value("expiration_date", ...)`.
- No expiration-date candidate extractor exists (`expiration_date_candidates` / `expiration_date_shadow` absent).

## Objective

> After a successful Gemini baseline run, when `CANDIDATE_GENERATION_MODE=shadow`, the system
> additionally produces zero or more in-memory `policy.expiration_date` `FieldCandidate`s with
> in-memory word-region evidence references, validates and resolves them, optionally compares
> the resolution to the baseline value under `SHADOW_FIELD_COMPARISON_MODE`, and emits exactly
> one allowlisted `expiration_date_shadow_observed` telemetry event — while the returned baseline
> tuple, canonical save behavior, the policy-number and effective-date shadows, and all
> persistence remain byte-identical in every flag state and failure mode.

## Scope

Allowed files/modules:

- `modules/extraction/expiration_date_candidates.py` — NEW: pure extractor/normalizer/validator/resolver over `DocumentRepresentation`
- `core/application/expiration_date_shadow.py` — NEW: contained orchestration + telemetry (mirrors `effective_date_shadow.py`)
- `core/extraction_service.py` — add `expiration_date_shadow_runner` parameter and a contained call inside the existing `candidate_generation_mode == "shadow"` gate
- `tests/test_expiration_date_shadow.py` — NEW (clone `test_effective_date_shadow.py` structure)
- `tests/test_effective_date_shadow.py` — ONE permitted evolution: extend the multi-runner independence test so all three field shadows are each called once (rename/assert as needed); no other M07a/M07b/M06 test changes
- `docs/EXTRACTION.md` — extend the shadow-skeleton section with the third field
- `docs/execplans/insurance_document_intelligence_m07c_expiration_date_shadow.md` + `docs/execplans/README.md` index row
- `.agent/task_packets/m07c_expiration_date_shadow.md` (this packet)
- `.env.example` — comment-only clarification that `CANDIDATE_GENERATION_MODE` now gates three field shadows (no new variables)

Expected additions or changes: exactly the interfaces specified below; nothing else.
**No changes** to `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`, `core/application/extraction_jobs.py`, `core/application/policy_number_shadow.py`, `core/application/effective_date_shadow.py`, `modules/extraction/policy_number_candidates.py`, `modules/extraction/effective_date_candidates.py`, or `core/application/candidate_persistence.py`.

## Non-goals

Do not:

- persist expiration-date candidates, evidence, regions, pages, or component runs (M07d extends `CANDIDATE_PERSISTENCE_SPECS`);
- add `named_insured`, `carrier`, `NAIC`, or any other field;
- add new feature flags or new `RuntimeSettings` fields;
- parse policy-period ranges ("01/01/2024 to 01/01/2025") or multi-token prose dates ("January 15, 2024");
- introduce a multi-field candidate orchestrator, planner, registry, shared date-extractor abstraction, or shared-representation cache;
- modify the policy-number or effective-date shadow modules, their telemetry, or M06/M07b persistence tests beyond the one documented multi-runner evolution;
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
- `modules/extraction/` must not import from `core/application/` (dependency direction); normalization is reimplemented, not imported from `extraction_corrections` (D-M07C-5).

## Expected interfaces

```python
# modules/extraction/expiration_date_candidates.py
EXPIRATION_DATE_FIELD = "policy.expiration_date"            # D-M07C-3
EXPIRATION_DATE_EXTRACTOR_NAME = "expiration_date_label_extractor"
EXPIRATION_DATE_EXTRACTOR_VERSION = "1.0.0"
CONFIGURATION_FINGERPRINT: str  # sha256 of the versioned label/format config string

def extract_expiration_date_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored extraction from page word regions.

    Label phrases (case-insensitive, mirroring M07a token-window mechanics):
    ('expiration', 'date'), ('exp', 'date'), plus compacted single-token forms
    ('expirationdate', 'expdate'). Bare 'expiration' / bare 'exp' are NOT labels
    (too loose). The value must be the single token following the label (after
    ':' cleanup) and must parse as %m/%d/%Y or %Y-%m-%d.
    evidence_refs: 'page=<n>;word=<reading_order>' covering label + value words
    (geometry only, never text)."""

def normalize_expiration_date(value: str) -> str:
    """Mirror _canonical_date string semantics exactly (D-M07C-5):
    try %Y-%m-%d, then %m/%d/%Y → ISO date string; otherwise strip + casefold.
    Alignment with canonical_field_value('expiration_date', ...) is test-asserted."""

def validate_expiration_date_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff normalization yields an ISO date with 1990 <= year <= 2100.
    reason_code in {'parseable_date', 'unparseable_date', 'implausible_year'}."""

def resolve_expiration_date(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalized ISO value.
    One distinct value  -> selected, reason 'single_normalized_value'
    Multiple distinct   -> selected=None, reason 'conflicting_candidates'
    Zero valid          -> selected=None, reason 'no_valid_candidates'"""
```

```python
# core/application/expiration_date_shadow.py
EXPIRATION_DATE_SHADOW_FAILED = "expiration_date_shadow_failed"

@dataclass(frozen=True)
class ExpirationDateShadowOutcome:
    # identical field set to EffectiveDateShadowOutcome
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

def observe_expiration_date_shadow(
    file_bytes: bytes,
    baseline_data: Mapping[str, Any] | None,
    *,
    compare: bool,
    process: Callable[[SourceDocumentInput], DocumentRepresentation] = process_document_core,
    emit: Callable[..., object] = log_event,
) -> ExpirationDateShadowOutcome:
    """Fully contained like observe_effective_date_shadow. Baseline read path:
    baseline_data['policy']['expiration_date']. match_exact = raw strings equal;
    match_normalized = normalize_expiration_date() values equal.
    Emits event 'expiration_date_shadow_observed' with the fixed M06a/M07a
    metadata allowlist. No values, no text, no evidence text."""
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
                 effective_date_shadow_runner=observe_effective_date_shadow,
                 expiration_date_shadow_runner=observe_expiration_date_shadow): ...

    # in process_pdf, inside the existing candidate_generation_mode == "shadow"
    # gate, after the effective-date call, in its OWN try/except so one field
    # shadow failing never suppresses the others (D-M07C-2):
    #     try:
    #         self._expiration_date_shadow_runner(
    #             file_bytes, baseline_result[0],
    #             compare=self.shadow_field_comparison_mode == "shadow")
    #     except Exception:
    #         pass
```

## Database impact

- New migration required: **no**.
- Tables/columns/constraints/indexes/backfill: none.
- The M05/M06c/M07b tables and writer remain untouched; `CANDIDATE_PERSISTENCE_SPECS` stays two-field. M07d (separate packet) adds expiration persistence.
- Tenant isolation: not applicable — no persistence.

## Feature flags and authority

- **No new flags (D-M07C-2).** `CANDIDATE_GENERATION_MODE=shadow` now runs three field shadows; `SHADOW_FIELD_COMPARISON_MODE` gates baseline comparison for all three.
- Defaults unchanged: disabled → behavior bit-identical to NEP tip `e7fb31f`.
- Behavior change for operators already running `CANDIDATE_GENERATION_MODE=shadow`: one additional value-free telemetry event and one additional local parse per document.
- Disabled behavior: no field runners invoked.
- Shadow behavior: telemetry only; the baseline tuple is returned unchanged even if any shadow raises.
- Promotion not included: no authority flag exists or is added; auto-accept remains impossible.

## Security

- No date values, matched text, normalized values, baseline values, snippets, or document bytes in telemetry, logs, or exceptions — fixed metadata allowlist identical in shape to `effective_date_shadow._emit_outcome`.
- Evidence refs carry page number + reading order only, never region text.
- No new secrets, no provider calls, no raw payload retention, no authorization surface change.

## Cost/latency

- Zero provider calls, zero tokens, `estimated_cost_usd = 0.0` recorded per event.
- One additional local PyMuPDF parse per shadowed document (D-M07C-4): with all shadows enabled the document is parsed locally up to **four** times (M04 + three field shadows). Accepted, bounded, local-only, measured via per-event `duration_ms`. Representation sharing across field shadows remains an M08 planner concern.

## Telemetry

One event `expiration_date_shadow_observed` per shadowed extraction, recording: mode/stage (`shadow`), extractor name/version, configuration fingerprint, processor name/version, duration_ms, provider_call_count (0), retry_count (0), token_count (0), estimated_cost_usd (0.0), candidate/valid/distinct/evidence counts, resolution status + reason code, field-comparison outcome, failure code on failure. Nothing else.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success | unit, synthetic in-memory representation | 'Expiration Date: 01/15/2025' → 1 candidate with evidence refs; resolution `single_normalized_value`; comparison `match_exact` when baseline identical |
| Normalized match | unit | candidate `01/15/2025` vs baseline `2025-01-15` → `match_normalized`; distinct raw formats of the same date dedupe to one normalized value |
| Normalization alignment | unit | `normalize_expiration_date` agrees with `canonical_field_value("expiration_date", ...)` across ISO, US-slash, unparseable-text, and datetime-string fixtures (D-M07C-5) |
| Empty/missing | unit | no label → 0 candidates; resolution `no_valid_candidates`; comparison `candidate_missing` / `both_missing` |
| Invalid | unit | label followed by non-date token → 0 candidates; `13/45/2025` → no candidate (unparseable); year 1889 → invalid `implausible_year`; malformed PDF bytes → contained `failure` outcome with `failure_code` |
| Bare label rejection | unit | bare `expiration` / bare `exp` without `date` → 0 candidates (D-M07C-6) |
| Duplicate/idempotent | unit | same bytes twice → identical outcomes; same date on two pages → one distinct normalized value |
| Conflict | unit | two different parseable dates → `conflicting_candidates`, both candidates counted |
| Feature flag disabled | unit | `candidate_generation_mode="disabled"` → no field runners called; comparison flag disabled → `field_comparison == "disabled"` and baseline data never read |
| Three-shadow independence | unit | `candidate_generation_mode="shadow"` → all three runners called once each; any one raising does not prevent the others nor alter the baseline tuple |
| Provider failure | unit | baseline error tuple → no field shadows invoked (`_baseline_succeeded` gating) |
| Tenant mismatch | assertion | shadow takes no session and performs no ORM/SQL access |
| Baseline unchanged | unit | shadow raising/failing → `process_pdf` returns the identical baseline tuple object; M06/M07a/M07b suites still pass (aside from the one documented multi-runner evolution) |
| Evidence integrity | unit | every candidate's refs resolve to real word regions on the matched page; no telemetry key contains value text (allowlist asserted key-by-key) |
| Migration | n/a | none — no schema change |

## Verification commands

```text
pytest tests/test_expiration_date_shadow.py -v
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
- [ ] `normalize_expiration_date` alignment with `canonical_field_value("expiration_date", ...)` is test-asserted; `modules/extraction` gains no `core/application` import.
- [ ] Every candidate carries ≥1 in-memory evidence ref resolving to a word region.
- [ ] Exactly one allowlisted `expiration_date_shadow_observed` event per shadowed run; no value/text leakage (tested).
- [ ] Field-shadow containment is independent: any shadow failing never affects the others or the baseline tuple (tested for three runners).
- [ ] M04/M06/M07a shadow behavior and M07b persistence remain unchanged except the one documented multi-runner test evolution.
- [ ] Baseline remains available; canonical save behavior unchanged; no persistence added.
- [ ] Focused tests and deterministic suite pass; `docs/EXTRACTION.md`, ExecPlan, and README index updated.
- [ ] Rollback documented.

## Stop conditions

Stop and report when:

- the repository contradicts this packet (e.g. an expiration-date extractor already exists);
- any change would require persistence, new flags, config threading, or editing an existing migration;
- authority or canonical save behavior would change;
- telemetry cannot be made value-free without losing the comparison signal;
- scope pressure adds carrier/NAIC, range parsing, a shared date abstraction, or persistence;
- the deterministic suite fails for unrelated reasons (report; do not repair unrelated tests).

## Rollback

- Runtime: set `CANDIDATE_GENERATION_MODE=disabled` (disables all field shadows — same lever as M06a/M07a) or `SHADOW_FIELD_COMPARISON_MODE=disabled` (comparison only). Immediate; env change only.
- Code: revert the milestone branch commits; no schema or data cleanup exists by construction. Reverting restores the two-field (policy_number + effective_date) shadow.
- Baseline: untouched throughout.

## Decision Log (ADR-level, proposed for approval)

- **D-M07C-1 — M07c is `policy.expiration_date` in-memory shadow only, mirroring M07a; save-time persistence for this field is deferred to M07d.** Keeps the proven shadow→persist pairing; M07b already generalized the writer so M07d is a thin spec add.
- **D-M07C-2 — Reuse `CANDIDATE_GENERATION_MODE` and `SHADOW_FIELD_COMPARISON_MODE`; when generation is `shadow`, all three field shadows run, each in its own containment boundary.** No new flags. Accepted consequence: operators already in shadow mode gain one extra value-free event and one extra local parse per document.
- **D-M07C-3 — Canonical field identifier is the dotted path `policy.expiration_date`**, extending D-M07-3; the baseline JSON key `expiration_date` under `data["policy"]` remains the comparison read path only.
- **D-M07C-4 — Independent module pair mirroring M07a; no multi-field orchestrator, no shared date-extractor abstraction, and no shared-representation cache in this slice.** Accepted cost: up to four local parses with all shadows on, measured via `duration_ms`. Representation sharing is an M08 planner concern.
- **D-M07C-5 — `normalize_expiration_date` reimplements `_canonical_date` string semantics inside `modules/extraction`, with a test asserting agreement with `canonical_field_value("expiration_date", ...)`.** Preserves modules→application dependency direction.
- **D-M07C-6 — Conservative extraction: label-anchored (`expiration date`, `exp date`, compacted `expirationdate`/`expdate`), single value token, two canonical date formats only.** Bare `expiration` / bare `exp` are not labels. Policy-period ranges and prose dates are non-goals; misses surface as `candidate_missing` telemetry.
- **D-M07C-7 — New value-free telemetry event `expiration_date_shadow_observed`** with the identical fixed allowlist shape as M07a; dates are quasi-identifying and never emitted.
- **D-M07C-8 — No shared date-extractor abstraction with M07a.** Intentional per-field module duplication keeps each slice reviewable and revertible.
- **D-M07C-9 — `named_insured`, `carrier`, `NAIC`, and other scalars are excluded from this slice.** Natural follow-ons after M07c + M07d.

## Known risks

- **R1:** Label-anchored, two-format extraction will miss ranges, prose dates, and table-embedded dates → `candidate_missing` telemetry; measurement, not a defect to chase in this slice.
- **R2:** Effective + expiration labels adjacent on declarations may produce wrong anchoring or conflicts; keep conservative two-token labels and focused fixtures.
- **R3:** Fourth local parse when all shadows are enabled (D-M07C-4) — bounded, local, measured.
- **R4:** Operators already running `CANDIDATE_GENERATION_MODE=shadow` see new event volume immediately on deploy (D-M07C-2); confirm acceptable at approval.
- **R5:** Short label token `exp` — only matches as `exp` + `date` pair (or compacted `expdate`); bare `exp` must not match.
