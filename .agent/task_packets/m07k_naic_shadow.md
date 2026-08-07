# Task Packet — M07k NAIC-Number Shadow

Status: **APPROVED — implementation authorized (2026-08-08).**

## Task identity

- Milestone: M07 — Scalar extractors (slice K; one field per slice per AGENTS.md M07)
- Task: Deterministic in-memory `policy.naic_number` extractor + validator + resolver over the M04 `DocumentRepresentation`, executed as a **seventh** post-baseline shadow under the existing `CANDIDATE_GENERATION_MODE` flag, with value-free match/mismatch telemetry against the Gemini baseline value. No persistence of any kind.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch for Worker cut: `new-extraction-pipeline` tip `47e7abf` (post-M07j merge; docs tip records M07j)
- Integration base (merge target later): `new-extraction-pipeline`
- Milestone branch: `extract/07k-naic-shadow` (create from `new-extraction-pipeline` @ `47e7abf`)
- Authority effect: `shadow` (telemetry-only; baseline output byte-identical)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- **Status: APPROVED — implementation authorized (2026-08-08).**

## Approval gate

- **Approved by:** user (chat: "approved")
- **Approved at:** 2026-08-08
- **Approval evidence:** plan workflow `wfr_0afe8d5a`; user reply approved in parent thread
- **Implementation authorized:** **yes** — Worker may cut `extract/07k-naic-shadow` from NEP @ `47e7abf` and implement this packet only. Persistence (M07l), form/VIN, new flags, and authority promotion remain unauthorized.

## Required reading

1. `AGENTS.md` — Milestone 7 (scalar extractors), feature flags, security sections
2. Accepted ADR: none new; D-M06-* (policy_number shadow) and D-M07I-* (sixth-shadow wiring) are precedents; decisions below are D-M07K-*
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07k_naic_shadow.md` (created by Worker during this milestone)
4. Clone templates:
   - **Extraction mechanics (digit / single adjacent token):** `.agent/task_packets/m06a_policy_number_shadow_skeleton.md`, `modules/extraction/policy_number_candidates.py`, `core/application/policy_number_shadow.py`, `tests/test_policy_number_shadow.py`
   - **Seventh-shadow service wiring / docs posture:** `.agent/task_packets/m07i_underwriter_name_shadow.md`, `core/extraction_service.py`, `tests/test_effective_date_shadow.py` (multi-runner 6→7), `tests/test_underwriter_name_shadow.py` (containment patterns)
5. Explorer handoff: `M07k-explorer-001` (NEP tip `47e7abf`; recommend shadow-only; persistence → M07l)
6. Domain semantics (reference only; do not import into `modules/extraction`):
   - `utils/naic_utils.py` — `normalize_naic` (strict `\d{5}`; leading zeros preserved; nullish → None)
   - `tests/test_naic_utils.py` — fixtures for alignment tests
   - `modules/extraction/extraction_response.py` — baseline key `data["policy"]["naic_number"]`
7. Relevant implementation files:
   - `core/extraction_service.py` (six field shadows today; gains seventh injectable runner after underwriter)
   - `core/application/candidate_persistence.py` — **out of scope; must not gain naic_number until M07l**
   - `utils/naic_utils.py` — **zero-diff; do not import from modules/extraction; no registry lookup in shadow**
   - `core/telemetry.py` — **zero-diff; do not add `naic_number` to `SENSITIVE_KEYS` in this slice**
8. Database/security docs: `docs/SECURITY.md` (value-free telemetry; allowlist discipline)

## Verified current behavior

- Entry point: `ExtractionService.process_pdf` → baseline `modules/extraction/pipeline.process_pdf` returning `(data, usage_metadata, error)`.
- Baseline field: `data["policy"]["naic_number"]` (not `policy.naic`).
- Existing shadows under `candidate_generation_mode == "shadow"`: policy_number, effective_date, expiration_date, insured_name, carrier_name, underwriter_name — each in its own try/except (`core/extraction_service.py`).
- Existing flags: `DOCUMENT_CORE_MODE`, `CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE`, `DOCUMENT_CORE_PERSISTENCE_MODE`, `CANDIDATE_PERSISTENCE_MODE` — all `disabled|shadow`, default disabled. **No new flags.**
- M07j save-time persistence: `CANDIDATE_PERSISTENCE_SPECS` has six entries through underwriter_name; no NAIC entry.
- Save-time NAIC registry (`resolve_naic_number` / `normalize_policy_naic_fields`) remains separate from shadow extraction.
- Carrier/underwriter extractors treat `naic` as a stop token; dedicated NAIC label extraction is net-new and non-overlapping.
- No `naic_number_candidates` / `naic_number_shadow` / `observe_naic*` / `extract/07k-naic-shadow` / M07k ExecPlan exists at tip `47e7abf`.
- Docs/`.env.example` still say six field shadows; will be updated to seven in this slice.

## Objective

> After a successful Gemini baseline run, when `CANDIDATE_GENERATION_MODE=shadow`, the system additionally produces zero or more in-memory `policy.naic_number` `FieldCandidate`s with in-memory word-region evidence references, validates and resolves them, optionally compares the resolution to the baseline value under `SHADOW_FIELD_COMPARISON_MODE`, and emits exactly one allowlisted `naic_number_shadow_observed` telemetry event — while the returned baseline tuple, canonical save behavior, the six existing field shadows, all persistence, `utils/naic_utils.py`, and save-time NAIC registry resolution remain byte-identical in every flag state and failure mode.

## Implementation steps (for Luna Worker)

1. Confirm branch base: create/checkout `extract/07k-naic-shadow` from `new-extraction-pipeline` tip `47e7abf` (must include six field shadows through underwriter + six-field `CANDIDATE_PERSISTENCE_SPECS`). Abort if `naic_number_candidates` / `naic_number_shadow` already exist.
2. Create `modules/extraction/naic_number_candidates.py` cloning `policy_number_candidates.py` structure (single adjacent value token after label), implementing Expected interfaces / D-M07K-5 and D-M07K-6 (digit NAIC, not date parse, not multi-token name span, not registry lookup).
3. Create `core/application/naic_number_shadow.py` cloning `policy_number_shadow.py`: `observe_naic_number_shadow`, `NaicNumberShadowOutcome`, event `naic_number_shadow_observed`, failure code `naic_number_shadow_failed`, baseline read `baseline_data["policy"]["naic_number"]`, identical metadata allowlist shape, **no values/text**.
4. Wire `core/extraction_service.py`: import + constructor param `naic_number_shadow_runner=observe_naic_number_shadow`; inside existing `candidate_generation_mode == "shadow"` gate, **after** the underwriter-name call, add a **seventh** independent try/except calling the runner with `compare=self.shadow_field_comparison_mode == "shadow"`.
5. Add `tests/test_naic_number_shadow.py` cloned primarily from `tests/test_policy_number_shadow.py` (extractor + shadow + service wiring), with NAIC fixtures; assert normalization agreement with `utils.naic_utils.normalize_naic` on shared fixtures (invalid ↔ `""` mapping per D-M07K-5); assert allowlist/value-free telemetry; assert no `utils.naic_utils` import from `modules/extraction`.
6. Evolve **only** the multi-runner independence tests in `tests/test_effective_date_shadow.py` from 6 → 7 field shadows: rename `test_extraction_service_shadows_all_six_once_and_preserves_baseline_tuple` → `test_extraction_service_shadows_all_seven_once_and_preserves_baseline_tuple` and extend `test_field_shadow_failures_are_independent_and_baseline_preserved` with `naic_number_shadow_runner` (include `naic_number` in baseline policy dict where useful). No other M06/M07a–j test edits required; do not touch `tests/test_candidate_persistence.py` or `tests/test_naic_utils.py` behavior.
7. Docs: create ExecPlan `docs/execplans/insurance_document_intelligence_m07k_naic_shadow.md`; index row in `docs/execplans/README.md`; extend `docs/EXTRACTION.md` §Field candidate shadow skeletons with seventh field; `.env.example` comment-only that `CANDIDATE_GENERATION_MODE` gates seven field shadows; persist this packet at `.agent/task_packets/m07k_naic_shadow.md`.
8. Run verification commands; fill Worker handoff; do not open PR/merge; do not start M07l / form / VIN / M08 / authority promotion.

## Scope

Allowed files/modules:

- `modules/extraction/naic_number_candidates.py` — NEW
- `core/application/naic_number_shadow.py` — NEW
- `core/extraction_service.py` — add `naic_number_shadow_runner` + seventh contained call
- `tests/test_naic_number_shadow.py` — NEW
- `tests/test_effective_date_shadow.py` — ONE permitted evolution: multi-runner independence 6→7 (rename six→seven test)
- `docs/EXTRACTION.md` — seventh shadow skeleton bullet
- `docs/execplans/insurance_document_intelligence_m07k_naic_shadow.md` + `docs/execplans/README.md` index row
- `.agent/task_packets/m07k_naic_shadow.md` (this packet)
- `.env.example` — comment-only clarification (no new variables)

Expected additions or changes: exactly the interfaces specified below; nothing else.

**Explicit zero-diff (do not modify):**

- `core/application/candidate_persistence.py`
- `core/application/extraction_jobs.py`
- `core/application/underwriter_name_shadow.py`
- `core/application/carrier_name_shadow.py`
- `core/application/insured_name_shadow.py`
- `core/application/policy_number_shadow.py`
- `core/application/effective_date_shadow.py`
- `core/application/expiration_date_shadow.py`
- `modules/extraction/underwriter_name_candidates.py`
- `modules/extraction/carrier_name_candidates.py`
- `modules/extraction/insured_name_candidates.py`
- `modules/extraction/policy_number_candidates.py`
- `modules/extraction/effective_date_candidates.py`
- `modules/extraction/expiration_date_candidates.py`
- `modules/extraction/document_routing.py`
- `utils/naic_utils.py`
- `core/telemetry.py`
- `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`
- `tests/test_candidate_persistence.py`
- `tests/test_naic_utils.py` (must remain green without edits; alignment imported only from new NAIC shadow tests)
- any Alembic migration
- `docs/architecture/nep_architecture_alignment.md` / deviation-record (docs-hygiene follow-on)

## Non-goals

Do not:

- persist naic_number candidates, evidence, regions, pages, or component runs (**M07l** appends `CANDIDATE_PERSISTENCE_SPECS`);
- extract or shadow `form_number`, `vin`, `business_name`, or change carrier/underwriter/policy_number extractors;
- call `resolve_naic_number`, `normalize_policy_naic_fields`, carrier/underwriter registry lookup, or any `NAIC_MAPPINGS` path inside the shadow extractor;
- import `utils.naic_utils` from `modules/extraction` (alignment tests may import `normalize_naic` from utils in `tests/` only);
- use `canonical_field_value` string/casefold semantics for NAIC (digits are not names — D-M07K-5);
- add labels beyond the approved minimum (`naic`, `naic #`, `naic no`, `naic num`, `naic number` + compacted forms);
- invent unlabeled / table-embedded / multi-token NAIC heuristics;
- add `naic_number` to `SENSITIVE_KEYS` in this slice (value-free allowlist remains the control);
- add new feature flags or new `RuntimeSettings` fields;
- introduce a multi-field candidate orchestrator, planner, registry, shared digit-extractor abstraction, or shared-representation cache (M08);
- modify other field shadow modules, their telemetry, or M06/M07 persistence tests beyond the one documented multi-runner evolution;
- log or emit NAIC values, matched text, normalized values, or baseline values anywhere;
- add OCR, provider calls, retries, caching, or escalation;
- change canonical save behavior;
- remove the current Gemini baseline;
- promote new-runtime authority;
- plan or implement M07l / form / VIN / M08 / M01;
- merge to NEP (human merge sequencing).

## Architecture invariants

- Provider outputs map into provider-neutral contracts — the shadow consumes only `DocumentRepresentation` and M02 candidate types.
- Missing evidence does not become invented data — no label match or no valid 5-digit token means zero candidates, never a null-value candidate, never a registry-invented NAIC.
- New behavior is inert when `CANDIDATE_GENERATION_MODE=disabled`; that state remains bit-identical to tip `47e7abf` six-field shadow set.
- Previous extraction and policy history remain immutable — nothing is written.
- No external calls; no DB transaction interaction (the shadow takes no session).
- Tenant boundaries: not applicable — no persistence (asserted by test).
- Old Alembic revisions are immutable — no migration in this milestone.
- `modules/extraction/` must not import from `core/application/` or `utils.naic_utils` (dependency / boundary); digit normalization is reimplemented (D-M07K-5).

## Expected interfaces

```python
# modules/extraction/naic_number_candidates.py
NAIC_NUMBER_FIELD = "policy.naic_number"                 # D-M07K-3
NAIC_NUMBER_EXTRACTOR_NAME = "naic_number_label_extractor"
NAIC_NUMBER_EXTRACTOR_VERSION = "1.0.0"
CONFIGURATION_FINGERPRINT: str  # sha256 of versioned label/digit-config string

# Labels (case-insensitive token windows + compacted single-token forms) — D-M07K-6:
# Longer phrases first:
#   ('naic', 'number')
#   ('naic', 'num')
#   ('naic', 'no')
#   ('naic', '#')
#   ('naic',)
# Compacted single-token: 'naicnumber', 'naicnum', 'naicno', 'naic#', 'naic'
#
# Explicitly NOT labels / out of scope:
#   company code, ambest, am best, fein, tax id
#   bare 5-digit tokens without a NAIC label
#   carrier/underwriter name → registry NAIC inference

# Value: exactly one adjacent word token after the label (M06a style).
# After light punctuation trim of leading/trailing ':' '.' '-':
#   raw token must be digits; validation requires exact length 5.
# Leading zeros preserved (e.g. '01234').

def extract_naic_number_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored single-token extraction from page word regions.

    After a label match, take the next word token only. evidence_refs:
    'page=<n>;word=<reading_order>' covering label + value word (geometry only)."""

def normalize_naic_number(value: str) -> str:
    """Reimplement utils.naic_utils.normalize_naic digit semantics WITHOUT importing utils
    (D-M07K-5):
      text = str(value or '').strip()
      if text.upper() in {'', 'NULL', 'NONE', 'N/A', 'NA', 'NAN', '-'}: return ''
      return text if re.fullmatch(r'\\d{5}', text) else ''
    Leading zeros preserved. No uppercase/casefold (digits only).
    Test-assert: for fixtures where normalize_naic(x) is str → equal;
                 where normalize_naic(x) is None → normalize_naic_number(x) == ''."""

def validate_naic_number_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff normalize_naic_number(raw) is a non-empty 5-digit string.
    reason_code in {
      'parseable_naic',      # valid \\d{5}
      'empty_value',         # empty / nullish after strip
      'wrong_length',        # all digits but len != 5
      'invalid_characters',  # non-digit content (after strip)
    }"""

def resolve_naic_number_candidates(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalize_naic_number.
    One distinct value  -> selected, reason 'single_normalized_value'
    Multiple distinct   -> selected=None, reason 'conflicting_candidates'
    Zero valid          -> selected=None, reason 'no_valid_candidates'
    Function name avoids colliding with utils.naic_utils.resolve_naic_number."""
```

```python
# core/application/naic_number_shadow.py
NAIC_NUMBER_SHADOW_FAILED = "naic_number_shadow_failed"

@dataclass(frozen=True)
class NaicNumberShadowOutcome:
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

def observe_naic_number_shadow(
    file_bytes: bytes,
    baseline_data: Mapping[str, Any] | None,
    *,
    compare: bool,
    process: Callable[[SourceDocumentInput], DocumentRepresentation] = process_document_core,
    emit: Callable[..., object] = log_event,
) -> NaicNumberShadowOutcome:
    """Fully contained like observe_policy_number_shadow. Baseline read path:
    baseline_data['policy']['naic_number']. match_exact = raw strings equal;
    match_normalized = normalize_naic_number() values equal (and both non-empty).
    Emits event 'naic_number_shadow_observed' with the fixed M06a metadata allowlist.
    No values, no text, no evidence text. No registry resolution."""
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
                 expiration_date_shadow_runner=observe_expiration_date_shadow,
                 insured_name_shadow_runner=observe_insured_name_shadow,
                 carrier_name_shadow_runner=observe_carrier_name_shadow,
                 underwriter_name_shadow_runner=observe_underwriter_name_shadow,
                 naic_number_shadow_runner=observe_naic_number_shadow): ...

    # in process_pdf, inside candidate_generation_mode == "shadow",
    # AFTER the underwriter-name call, in its OWN try/except (D-M07K-2):
    #     try:
    #         self._naic_number_shadow_runner(
    #             file_bytes, baseline_result[0],
    #             compare=self.shadow_field_comparison_mode == "shadow")
    #     except Exception:
    #         pass
```

## Database impact

- New migration required: **no**
- Tables/columns/constraints/indexes/backfill: none
- Upgrade/downgrade/rollback: n/a (no schema)
- Tenant isolation: not applicable — no persistence
- Binary/artifact handling: none — local parse of caller-provided bytes only; no storage
- `CANDIDATE_PERSISTENCE_SPECS` remains six-field (through underwriter_name). **M07l** (separate packet) adds naic_number persistence.

## Feature flags and authority

- **No new flags (D-M07K-2).** `CANDIDATE_GENERATION_MODE=shadow` now runs seven field shadows; `SHADOW_FIELD_COMPARISON_MODE` gates baseline comparison for all seven.
- Defaults unchanged: disabled → behavior bit-identical to tip `47e7abf` six-field set.
- Behavior change for operators already running `CANDIDATE_GENERATION_MODE=shadow`: one additional value-free telemetry event and one additional local parse per document.
- Disabled behavior: no field runners invoked.
- Shadow behavior: telemetry only; baseline tuple returned unchanged even if any shadow raises.
- Promotion not included: no authority flag exists or is added; auto-accept remains impossible.
- `new_runtime_authority`: disabled / not present; Gemini remains baseline.
- `CANDIDATE_PERSISTENCE_MODE`: unchanged in this shadow-only slice.

## Security

- Even though `naic_number` is not in `SENSITIVE_KEYS`, treat shadow telemetry as value-free (M06a allowlist discipline).
- No NAIC values, matched text, normalized values, baseline values, snippets, or document bytes in telemetry, logs, or exceptions — fixed metadata allowlist identical in shape to `policy_number_shadow._emit_outcome`.
- Evidence refs carry page number + reading order only, never region text.
- Tests must assert allowlist key-by-key and assert absence of fixture NAIC digit strings in emitted metadata.
- Do not add `naic_number` to `SENSITIVE_KEYS` in this slice.
- No new secrets, no provider calls, no raw payload retention, no authorization surface change.

## Cost/latency

- Zero provider calls, zero tokens, `estimated_cost_usd = 0.0` recorded per event.
- One additional local PyMuPDF parse per shadowed document: with all shadows enabled the document is parsed locally up to **eight** times (M04 + seven field shadows). Accepted, bounded, local-only, measured via per-event `duration_ms`. Representation sharing across field shadows remains an M08 planner concern.

## Telemetry

One event `naic_number_shadow_observed` per shadowed extraction, recording: mode/stage (`shadow`), extractor name/version, configuration fingerprint, processor name/version, duration_ms, provider_call_count (0), retry_count (0), token_count (0), estimated_cost_usd (0.0), candidate/valid/distinct/evidence counts, resolution status + reason code, field-comparison outcome, failure code on failure. Nothing else — especially no NAIC digit strings.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (NAIC number) | unit, synthetic in-memory representation | `NAIC Number: 24260` → 1 candidate `24260`; resolution `single_normalized_value`; comparison `match_exact` when baseline identical |
| Success (NAIC # / no / num) | unit | each approved label phrase extracts the adjacent 5-digit token |
| Leading zeros | unit | `NAIC: 01234` → value `01234` preserved after normalize |
| Compacted labels | unit | `NAIC#24260` / `naicno 24260` compacted forms extract when tokenized as in M06a |
| Normalized match | unit | candidate vs baseline with surrounding whitespace → `match_normalized` |
| Normalization alignment | unit | `normalize_naic_number` agrees with `normalize_naic` across 5-digit, leading-zero, nullish, wrong-length, alpha fixtures (None↔`''`) — D-M07K-5 |
| Reject non-5-digit | unit | `1234`, `123456`, `abcde` after label → invalid reason codes; no selected resolution |
| Empty/missing | unit | no NAIC label → 0 candidates; resolution `no_valid_candidates`; comparison `candidate_missing` / `both_missing` |
| Bare digits unlabeled | unit | page with only `24260` and no NAIC label → 0 candidates |
| No registry inference | unit | carrier/underwriter text present without NAIC label → 0 candidates (never invent from mappings) |
| Duplicate/idempotent | unit | same bytes twice → identical outcomes; same NAIC on two pages → one distinct normalized value |
| Conflict | unit | two different valid NAICs → `conflicting_candidates` |
| Feature flag disabled | unit | `candidate_generation_mode="disabled"` → no field runners; comparison disabled → `field_comparison == "disabled"` |
| Seven-shadow independence | unit | `candidate_generation_mode="shadow"` → all seven runners called once each; any one raising does not prevent the others nor alter the baseline tuple |
| Provider failure | unit | baseline error tuple → no field shadows invoked |
| Tenant mismatch | assertion | shadow takes no session / no ORM/SQL |
| Baseline unchanged | unit | shadow raising/failing → identical baseline tuple object; prior field suites still pass aside from documented multi-runner evolution |
| Evidence integrity | unit | every candidate's refs resolve to real word regions; no telemetry key/value contains fixture NAIC digits |
| Value-free allowlist | unit | emitted metadata keys ⊆ fixed allowlist; fixture strings absent from metadata values |
| Persistence untouched | assertion / diff | `candidate_persistence.py` and `tests/test_candidate_persistence.py` unchanged |
| utils/naic_utils untouched | assertion / diff | `utils/naic_utils.py` zero-diff; `modules/extraction/naic_number_candidates.py` has no utils import |
| Migration | n/a | none |

## Verification commands

```text
pytest tests/test_naic_number_shadow.py -v
pytest tests/test_effective_date_shadow.py -v -k 'extraction_service_shadows_all or field_shadow_failures'
pytest tests/test_policy_number_shadow.py tests/test_underwriter_name_shadow.py -v
pytest tests/test_naic_utils.py -v
pytest tests/test_candidate_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

Live accuracy intentionally skipped: no provider behavior changes. No migration commands: no schema change.

## Acceptance criteria

Packet-specific:

- [ ] Worker base is `new-extraction-pipeline` @ `47e7abf` (or later tip that still contains six field shadows through underwriter); milestone branch `extract/07k-naic-shadow`.
- [ ] `CANDIDATE_GENERATION_MODE=disabled` is bit-identical to tip six-field behavior and tested; no new flags introduced.
- [ ] Extractor/normalizer/validator/resolver are pure functions over M02 contracts; competing candidates preserved through resolution.
- [ ] Field path is `policy.naic_number`; baseline read is `data["policy"]["naic_number"]` (not `policy.naic`).
- [ ] Extraction is M06a-style single adjacent token after approved NAIC labels only; bare unlabeled digits and registry inference produce zero candidates (tested).
- [ ] `normalize_naic_number` alignment with `normalize_naic` digit semantics is test-asserted; `modules/extraction` gains no `utils.naic_utils` / `core/application` import; no `resolve_naic_number` use.
- [ ] Every candidate carries ≥1 in-memory evidence ref resolving to a word region.
- [ ] Exactly one allowlisted `naic_number_shadow_observed` event per shadowed run; no value/text leakage (tested).
- [ ] Field-shadow containment is independent for **seven** runners (tested; six→seven rename applied).
- [ ] `candidate_persistence.py` and save-time persistence unchanged (six-field spec); `utils/naic_utils.py` zero-diff.

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet.
- [ ] Rollback steps above are still accurate after the change.

## Stop conditions

Stop and report when:

- the repository contradicts this packet (e.g. a naic_number extractor already exists, or base tip lacks six field shadows);
- any change would require persistence, new flags, config threading, editing an existing migration, or importing `utils.naic_utils` into `modules/extraction`;
- authority or canonical save behavior would change;
- telemetry cannot be made value-free without losing the comparison signal;
- scope pressure adds form/VIN, registry inference, multi-token NAIC spans, `SENSITIVE_KEYS` edits, persistence, or a shared digit abstraction;
- the deterministic suite fails for unrelated reasons (report; do not repair unrelated tests).

## Rollback

- Runtime: set `CANDIDATE_GENERATION_MODE=disabled` (disables all field shadows) or `SHADOW_FIELD_COMPARISON_MODE=disabled` (comparison only). Immediate; env change only.
- Code: revert the milestone branch commits; no schema or data cleanup exists by construction. Reverting restores the six-field shadow set on NEP tip.
- Baseline: untouched throughout.
- Data: none for shadow-only slice.

## Decision Log (ADR-level, proposed for approval)

- **D-M07K-1 — M07k is `policy.naic_number` in-memory shadow only, mirroring M06a shadow pairing; save-time persistence for this field is deferred to M07l.** Proven shadow→persist pairing; one field per slice. Sequence after approval of this packet: M07k → M07l → form → VIN.
- **D-M07K-2 — Reuse `CANDIDATE_GENERATION_MODE` and `SHADOW_FIELD_COMPARISON_MODE`; when generation is `shadow`, all seven field shadows run, each in its own containment boundary.** No new flags. Accepted consequence: operators already in shadow mode gain one extra value-free event and one extra local parse per document.
- **D-M07K-3 — Canonical field identifier is the dotted path `policy.naic_number`** (not `policy.naic`), extending D-M06-2 / D-M07I-3. Baseline JSON key under `data["policy"]["naic_number"]` remains the comparison read path only. Resolves user wording vs code CONFLICT in favor of existing canonical key.
- **D-M07K-4 — Independent module pair mirroring M06a extraction + M07i seventh-runner wiring; no multi-field orchestrator, no shared digit-extractor abstraction, and no shared-representation cache in this slice.** Accepted cost: up to eight local parses with all shadows on, measured via `duration_ms`. Representation sharing is an M08 planner concern.
- **D-M07K-5 — `normalize_naic_number` reimplements `utils.naic_utils.normalize_naic` digit semantics (strip; nullish → `''`; accept only exact `\d{5}`; preserve leading zeros) inside `modules/extraction`, with a test asserting agreement with `normalize_naic` (None↔`''` for invalid).** Do **not** use `canonical_field_value` casefold string path. Do **not** import `utils.naic_utils` from `modules/extraction`. Do **not** call registry `resolve_naic_number`.
- **D-M07K-6 — Conservative extraction clones M06a single-adjacent-token label anchoring (not M07a date tokens, not M07i multi-token names): labels only `naic` / `naic #` / `naic no` / `naic num` / `naic number` (+ compacted); value is one word token validated as `\d{5}`; bare unlabeled digits are out of scope (`candidate_missing`).** Contiguous reading-order only.
- **D-M07K-7 — New value-free telemetry event `naic_number_shadow_observed`** with the identical fixed allowlist shape as M06a; NAIC digit strings never emitted even though not in `SENSITIVE_KEYS`.
- **D-M07K-8 — Explicitly exclude form/VIN, persistence (M07l), registry inference, `SENSITIVE_KEYS` expansion, carrier/underwriter label edits, M01, M08, and authority promotion.** Natural follow-ons: M07l naic_number persistence → form shadow → VIN shadow.
- **D-M07K-9 — Worker base branch is `new-extraction-pipeline` @ `47e7abf`.** M07j merged; no stacked-branch cut required. Milestone branch name: `extract/07k-naic-shadow`.
- **D-M07K-10 — Clone-source clarification:** user wording “M07a/policy_number” maps to **M06a** `policy_number` digit/label pattern; M07a in-repo is effective_date. Packet anchors extraction to M06a files listed above.

## Known risks

- **R1 (medium):** Conservative label-only rules miss table-embedded / unlabeled NAIC codes → `candidate_missing` telemetry; measurement, not a defect to chase in this slice.
- **R2 (medium):** Gemini may emit NAIC filled via save-time registry semantics while shadow only sees explicit labeled codes → intentional `mismatch` / `candidate_missing`; acceptable shadow measurement.
- **R3 (low):** Eighth local parse when all shadows are enabled (D-M07K-4) — bounded, local, measured.
- **R4 (low):** Operators already running `CANDIDATE_GENERATION_MODE=shadow` see new event volume immediately on deploy (D-M07K-2); confirm acceptable at approval.
- **R5 (low):** Value-free telemetry mandatory even though `naic_number` not in `SENSITIVE_KEYS`.
- **R6 (low):** REV-004 e2e chromium failures remain a separate Integration track; not a DI-field blocker.

## Documentation contradictions (out of packet scope)

- Docs currently say “six” field shadows until this Worker updates EXTRACTION / `.env.example` / ExecPlan index.
- Worker may refresh M07k index row only; do not broaden into unrelated README/alignment cleanup beyond the allowed docs list.

## Done definition (before Tester/Reviewer)

- Focused tests + deterministic suite (ignore accuracy + e2e) green with observed output
- Docs/ExecPlan/README/EXTRACTION/.env.example comment updated
- Packet persisted at `.agent/task_packets/m07k_naic_shadow.md`
- Worker handoff filled per HANDOFF_CONTRACT
- Authority still baseline; flags default disabled; no persistence added
- No PR merge / no next milestone started by Worker

## Required final report

1. Summary
2. Files changed
3. Schema impact
4. Feature flags and authority
5. Tests added
6. Commands and outcomes
7. Skipped checks
8. Security/tenant considerations
9. Performance/cost impact
10. Risks
11. Rollback
12. Next bounded task → **M07l `policy.naic_number` persistence via `CANDIDATE_PERSISTENCE_SPECS` append (mirror M07j)**

## Follow-on packets (not authorized here)

1. **M07l** — naic_number candidate persistence (shadow save-time)
2. Further M07 scalars — form → VIN (each shadow then persist)
3. **M01** — evaluation baseline protocol
4. **M08+** — planner/registry/shared parse cache as roadmap allows
5. Optional docs-hygiene — nep_architecture_alignment next-slice line after M07k merge
6. Human merge of M07k onto `new-extraction-pipeline` after Tester + Reviewer

---

**APPROVAL GATE:** Explicit user approval is required before any Worker run. This packet does **not** authorize implementation, merge, persistence, form/VIN, new flags, or authority promotion. On Approve, cut `extract/07k-naic-shadow` from `new-extraction-pipeline` @ `47e7abf` only.
