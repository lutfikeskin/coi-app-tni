# Task Packet — M07o VIN Shadow

Status: **APPROVED — implementation authorized (2026-08-08).** Standing approval for remaining M07.

## Task identity

- Milestone: M07 — Scalar extractors (slice O; one field per slice per AGENTS.md M07)
- Task: Deterministic in-memory `vehicles[].vin` extractor + validator + resolver over the M04 `DocumentRepresentation`, executed as a **ninth** post-baseline shadow under the existing `CANDIDATE_GENERATION_MODE` flag, with value-free match/mismatch telemetry against the **first non-empty** Gemini baseline vehicle VIN. No persistence of any kind.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch for Worker cut: `new-extraction-pipeline` tip `0fc6f20` (post-M07n merge; docs tip records M07n)
- Integration base (merge target later): `new-extraction-pipeline`
- Milestone branch: `extract/07o-vin-shadow` (create from `new-extraction-pipeline` @ `0fc6f20`)
- Authority effect: `shadow` (telemetry-only; baseline output byte-identical)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- **Status: APPROVED — implementation authorized (2026-08-08).**

## Approval gate

- **Approved by:** user (standing approval — merge and continue until M07 complete)
- **Approved at:** 2026-08-08
- **Approval evidence:** plan workflow `wfr_f65ced35`; parent standing approval for remaining M07 slices through VIN
- **Implementation authorized:** **yes** — Worker may cut `extract/07o-vin-shadow` from NEP @ `0fc6f20` and implement this packet only.


## Required reading

1. `AGENTS.md` — Milestone 7 (scalar extractors), feature flags, security sections
2. Accepted ADR: none new; D-M07K-* (naic_number shadow) is the primary clone precedent; D-M07M-* is eighth-runner wiring precedent; decisions below are D-M07O-*
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07o_vin_shadow.md` (created by Worker during this milestone)
4. Clone templates:
   - **Extraction mechanics (fixed-length charset token / single adjacent token):** `.agent/task_packets/m07k_naic_shadow.md`, `modules/extraction/naic_number_candidates.py`, `core/application/naic_number_shadow.py`, `tests/test_naic_number_shadow.py`
   - **Ninth-shadow service wiring / docs posture:** `.agent/task_packets/m07m_form_number_shadow.md`, `core/extraction_service.py`, `tests/test_effective_date_shadow.py` (multi-runner 8→9)
5. Explorer handoff: `M07o-explorer-001` (NEP tip `0fc6f20`; recommend `vehicles[].vin` + NAIC-style clone; persistence → M07p)
6. Domain semantics (reference only; do **not** import into `modules/extraction`):
   - `utils/vehicle_utils.py` — `normalize_vin` / `VIN_PATTERN` / `NULLISH_VIN_VALUES` (oracle for alignment tests only)
   - `core/constants.py` — `VIN_REGEX` (reference; do not import into candidates module)
   - `modules/extraction/schemas.py` — `vehicles[].vin` nullable string on vehicle item schema
7. Relevant implementation files:
   - `core/extraction_service.py` (eight field shadows today; gains ninth injectable runner after form_number)
   - `core/application/candidate_persistence.py` — **out of scope; must not gain VIN until M07p**
   - `utils/vehicle_utils.py` — **zero-diff; do not import from modules/extraction**
   - `core/telemetry.py` — **zero-diff; `vin` already in `SENSITIVE_KEYS`; no expansion required**
8. Database/security docs: `docs/SECURITY.md` (value-free telemetry; allowlist discipline); `docs/architecture/nep_shipped_di_schema_map.md` (field_name only — no entity_key yet)

## Verified current behavior

- Entry point: `ExtractionService.process_pdf` → baseline `modules/extraction/pipeline.process_pdf` returning `(data, usage_metadata, error)`.
- Baseline VIN shape: `data["vehicles"]` is a list of objects; each item may have `"vin"` (nullable string). There is **no** flat `policy.vin`.
- `vehicle_vin` on coverages is a **coverage→vehicle linkage FK**, not the schedule VIN scalar — must not be used as `FieldCandidate.field_name` or baseline read path.
- Existing shadows under `candidate_generation_mode == "shadow"`: policy_number, effective_date, expiration_date, insured_name, carrier_name, underwriter_name, naic_number, form_number — each in its own try/except (`core/extraction_service.py` L117–191).
- Existing flags: `DOCUMENT_CORE_MODE`, `CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE`, `DOCUMENT_CORE_PERSISTENCE_MODE`, `CANDIDATE_PERSISTENCE_MODE` — all `disabled|shadow`, default disabled. **No new flags.**
- M07n save-time persistence: `CANDIDATE_PERSISTENCE_SPECS` has eight entries through form_number; no VIN entry.
- `normalize_vin` already exists: uppercase; nullish → None; exact 17 chars; charset `[A-HJ-NPR-Z0-9]`; **no check digit**.
- No `vin_candidates` / `vin_shadow` / `observe_vin*` / `extract/07o-vin-shadow` / M07o ExecPlan / M07o task packet exists at tip `0fc6f20`.
- Docs/`.env.example` currently describe eight generation-mode field shadows; will be updated to nine in this slice.
- `vin` is already in `SENSITIVE_KEYS`; shadow events must remain value-free via fixed allowlist (same as prior shadows).

## Objective

> After a successful Gemini baseline run, when `CANDIDATE_GENERATION_MODE=shadow`, the system additionally produces zero or more in-memory `vehicles[].vin` `FieldCandidate`s with in-memory word-region evidence references, validates and resolves them, optionally compares the resolution to the **first non-empty** baseline `vehicles[i].vin` under `SHADOW_FIELD_COMPARISON_MODE`, and emits exactly one allowlisted `vin_shadow_observed` telemetry event — while the returned baseline tuple, canonical save behavior, the eight existing field shadows, all persistence, `utils/vehicle_utils.py`, `core/telemetry.py`, and prior shadow modules remain byte-identical in every flag state and failure mode.

## Implementation steps (for Luna Worker)

1. Confirm branch base: create/checkout `extract/07o-vin-shadow` from `new-extraction-pipeline` tip `0fc6f20` (must include eight field shadows through form_number + eight-field `CANDIDATE_PERSISTENCE_SPECS`). Abort if `vin_candidates` / `vin_shadow` / `observe_vin_shadow` already exist.
2. Persist this packet at `.agent/task_packets/m07o_vin_shadow.md` (update Status/Approval gate only after recorded approval; until then keep PENDING).
3. Create `modules/extraction/vin_candidates.py` cloning `naic_number_candidates.py` structure (single adjacent value token after label), implementing Expected interfaces / D-M07O-5 and D-M07O-6 (17-char VIN charset, not NAIC digits, not form-number multi-token span, no check digit).
4. Create `core/application/vin_shadow.py` cloning `naic_number_shadow.py`: `observe_vin_shadow`, `VinShadowOutcome`, event `vin_shadow_observed`, failure code `vin_shadow_failed`, baseline read via `_baseline_vin` (first non-empty `vehicles[i]["vin"]` in list order), identical metadata allowlist shape, **no values/text**.
5. Wire `core/extraction_service.py`: import + constructor param `vin_shadow_runner=observe_vin_shadow`; inside existing `candidate_generation_mode == "shadow"` gate, **after** the form-number call, add a **ninth** independent try/except calling the runner with `compare=self.shadow_field_comparison_mode == "shadow"`.
6. Add `tests/test_vin_shadow.py` cloned primarily from `tests/test_naic_number_shadow.py` (extractor + shadow + service wiring), with VIN fixtures; assert normalization agreement with `utils.vehicle_utils.normalize_vin` on shared fixtures (invalid ↔ `""` mapping per D-M07O-5); assert allowlist/value-free telemetry (no fixture VIN strings in metadata); assert no `utils.vehicle_utils` import from `modules/extraction`; assert first-non-empty baseline selection; assert `vehicle_vin` / coverage paths are not read.
7. Evolve **only** the multi-runner independence tests in `tests/test_effective_date_shadow.py` from 8 → 9 field shadows: rename `test_extraction_service_shadows_all_eight_once_and_preserves_baseline_tuple` → `test_extraction_service_shadows_all_nine_once_and_preserves_baseline_tuple` and extend `test_field_shadow_failures_are_independent_and_baseline_preserved` with `vin_shadow_runner` (include a `vehicles` list with a VIN in baseline dict where useful). No other M06/M07a–n test edits required; do not touch `tests/test_candidate_persistence.py` or `tests/test_vehicle_utils.py` behavior.
8. Docs: create ExecPlan `docs/execplans/insurance_document_intelligence_m07o_vin_shadow.md`; index row in `docs/execplans/README.md`; extend `docs/EXTRACTION.md` §Field candidate shadow skeletons with ninth field and update heading/count eight→nine for in-memory shadows; `.env.example` comment-only that `CANDIDATE_GENERATION_MODE` gates nine field shadows (persistence comment stays eight until M07p).
9. Run verification commands; fill Worker handoff; do not open PR/merge; do not start M07p / M08 / authority promotion.

## Scope

Allowed files/modules:

- `modules/extraction/vin_candidates.py` — NEW
- `core/application/vin_shadow.py` — NEW
- `core/extraction_service.py` — add `vin_shadow_runner` + ninth contained call
- `tests/test_vin_shadow.py` — NEW
- `tests/test_effective_date_shadow.py` — ONE permitted evolution: multi-runner independence 8→9 (rename eight→nine test)
- `docs/EXTRACTION.md` — ninth shadow skeleton bullet; in-memory count eight→nine
- `docs/execplans/insurance_document_intelligence_m07o_vin_shadow.md` + `docs/execplans/README.md` index row
- `.agent/task_packets/m07o_vin_shadow.md` (this packet)
- `.env.example` — comment-only clarification for generation-mode shadow count (no new variables; do not claim ninth persistence field)

Expected additions or changes: exactly the interfaces specified below; nothing else.

**Explicit zero-diff (do not modify):**

- `core/application/candidate_persistence.py`
- `core/application/extraction_jobs.py`
- `core/application/form_number_shadow.py`
- `core/application/naic_number_shadow.py`
- `core/application/underwriter_name_shadow.py`
- `core/application/carrier_name_shadow.py`
- `core/application/insured_name_shadow.py`
- `core/application/policy_number_shadow.py`
- `core/application/effective_date_shadow.py`
- `core/application/expiration_date_shadow.py`
- `modules/extraction/form_number_candidates.py`
- `modules/extraction/naic_number_candidates.py`
- `modules/extraction/underwriter_name_candidates.py`
- `modules/extraction/carrier_name_candidates.py`
- `modules/extraction/insured_name_candidates.py`
- `modules/extraction/policy_number_candidates.py`
- `modules/extraction/effective_date_candidates.py`
- `modules/extraction/expiration_date_candidates.py`
- `modules/extraction/document_routing.py`
- `modules/extraction/schemas.py` / `extraction_response.py` / `prompts.py`
- `utils/vehicle_utils.py`
- `core/constants.py`
- `core/telemetry.py`
- `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`
- `tests/test_candidate_persistence.py`
- `tests/test_naic_number_shadow.py` / `tests/test_form_number_shadow.py` (must remain green without edits)
- `tests/test_vehicle_utils.py` (must remain green without edits; alignment imported only from new VIN shadow tests)
- any Alembic migration
- `docs/architecture/nep_architecture_alignment.md` / deviation-record / program roadmap (docs-hygiene follow-on)
- `port/coi-ai-vin-from-main` or any main-line COI/VIN-search work

## Non-goals

Do not:

- persist VIN candidates, evidence, regions, pages, or component runs (**M07p** appends `CANDIDATE_PERSISTENCE_SPECS`);
- use `vehicle_vin`, `vehicles.0.vin`, `policy.vin`, or coverage linkage fields as `FieldCandidate.field_name`;
- implement set-comparison, per-vehicle events, or `entity_type`/`entity_key` (deferred; M05 revisit / M07p concern);
- implement VIN check-digit validation;
- extract unlabeled bare 17-char tokens, table-column heuristics, or hyphen/space-split multi-token VIN assembly;
- import `utils.vehicle_utils` from `modules/extraction` (alignment tests may import `normalize_vin` from utils in `tests/` only);
- add labels beyond the approved minimum (see Expected interfaces);
- add new feature flags or new `RuntimeSettings` fields;
- introduce a multi-field candidate orchestrator, planner, registry, shared digit-extractor abstraction, or shared-representation cache (M08);
- modify other field shadow modules, their telemetry, or M06/M07 persistence tests beyond the one documented multi-runner evolution;
- log or emit VIN values, matched text, normalized values, or baseline values anywhere;
- add OCR, provider calls, retries, caching, or escalation;
- change canonical save behavior;
- remove the current Gemini baseline;
- promote new-runtime authority;
- plan or implement M07p / M08 / M01;
- merge to NEP (human merge sequencing);
- “fix” stale program-roadmap / deviation-record inventories in this slice.

## Architecture invariants

- Provider outputs map into provider-neutral contracts — the shadow consumes only `DocumentRepresentation` and M02 candidate types.
- Missing evidence does not become invented data — no label match or no valid 17-char VIN token means zero candidates, never a null-value candidate, never a check-digit “correction”.
- New behavior is inert when `CANDIDATE_GENERATION_MODE=disabled`; that state remains bit-identical to tip `0fc6f20` eight-field shadow set.
- Previous extraction and policy history remain immutable — nothing is written.
- No external calls; no DB transaction interaction (the shadow takes no session).
- Tenant boundaries: not applicable — no persistence (asserted by test).
- Old Alembic revisions are immutable — no migration in this milestone.
- `modules/extraction/` must not import from `core/application/` or `utils.vehicle_utils` (dependency / boundary); VIN normalization is reimplemented (D-M07O-5).
- Collection ontology uses `field_name="vehicles[].vin"` without requiring ORM entity columns in this shadow-only slice.

## Expected interfaces

```python
# modules/extraction/vin_candidates.py
VIN_FIELD = "vehicles[].vin"                         # D-M07O-3
VIN_EXTRACTOR_NAME = "vin_label_extractor"
VIN_EXTRACTOR_VERSION = "1.0.0"
CONFIGURATION_FINGERPRINT: str  # sha256 of versioned label/charset-config string

# Labels (case-insensitive token windows + compacted single-token forms) — D-M07O-6:
# Longer phrases first:
#   ('vehicle', 'identification', 'number')
#   ('vehicle', 'identification')
#   ('v.i.n.',)          # if tokenizer keeps as one token; also cover compacted
#   ('vin',)
# Compacted single-token: 'vehicleidentificationnumber', 'vehicleidentification',
#   'vinumber' is NOT a label; use 'vin', 'v.i.n.', 'vin#'
# Also accept compacted: 'vin', 'vin#', 'v.i.n.'
#
# Explicitly NOT labels / out of scope:
#   serial number, serial #, id, unit #, unit number, policy number
#   bare 17-char tokens without a VIN label
#   coverage vehicle_vin linkage text

# Value: exactly one adjacent word token after the label (M07k / M06a style).
# After light punctuation trim of leading/trailing ':' '.' '#' '-':
#   raw token validated via normalize_vin_candidate (17-char charset).
# Do NOT join multiple tokens; do not strip internal hyphens across tokens.

def extract_vin_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored single-token extraction from page word regions.

    After a label match, take the next word token only. evidence_refs:
    'page=<n>;word=<reading_order>' covering label + value word (geometry only).
    field_name MUST be VIN_FIELD ('vehicles[].vin') on every candidate."""

def normalize_vin_candidate(value: str) -> str:
    """Reimplement utils.vehicle_utils.normalize_vin charset semantics WITHOUT importing utils
    (D-M07O-5):
      text = str(value or '').strip().upper()
      if text in {'', 'NULL', 'NONE', 'N/A', 'NA', 'NAN', '-'}: return ''
      return text if re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}', text) else ''
    No check-digit validation. Letters I, O, Q are invalid (excluded by charset).
    Test-assert: for fixtures where normalize_vin(x) is str → equal;
                 where normalize_vin(x) is None → normalize_vin_candidate(x) == ''."""

def validate_vin_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff normalize_vin_candidate(raw) is a non-empty 17-char VIN string.
    reason_code in {
      'parseable_vin',       # valid 17-char charset VIN
      'empty_value',         # empty / nullish after strip
      'wrong_length',        # charset-ok chars but len != 17 (after strip/upper)
      'invalid_characters',  # contains I/O/Q, punctuation, spaces, or other non-VIN chars
    }
    Classification guidance (mirror NAIC):
      - empty/nullish → empty_value
      - after strip/upper, if every char is in [A-HJ-NPR-Z0-9] but len != 17 → wrong_length
      - otherwise invalid (incl. I/O/Q, hyphens, spaces mid-token) → invalid_characters
    """

def resolve_vin_candidates(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalize_vin_candidate.
    One distinct value  -> selected, reason 'single_normalized_value'
    Multiple distinct   -> selected=None, reason 'conflicting_candidates'
    Zero valid          -> selected=None, reason 'no_valid_candidates'
    Multi-VIN schedules that yield multiple distinct labeled VINs intentionally conflict
    under this scalar resolver (D-M07O-10); do not invent first-candidate auto-pick."""
```

```python
# core/application/vin_shadow.py
VIN_SHADOW_FAILED = "vin_shadow_failed"

@dataclass(frozen=True)
class VinShadowOutcome:
    # identical field set to NaicNumberShadowOutcome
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

def observe_vin_shadow(
    file_bytes: bytes,
    baseline_data: Mapping[str, Any] | None,
    *,
    compare: bool,
    process: Callable[[SourceDocumentInput], DocumentRepresentation] = process_document_core,
    emit: Callable[..., object] = log_event,
) -> VinShadowOutcome:
    """Fully contained like observe_naic_number_shadow. Baseline read path:
    _baseline_vin(baseline_data) — first non-empty vehicles[i]['vin'] in list order
    (D-M07O-10). match_exact = raw strings equal; match_normalized =
    normalize_vin_candidate() values equal (and both non-empty).
    Emits event 'vin_shadow_observed' with the fixed M06a/M07k metadata allowlist.
    No values, no text, no evidence text. No check digit. No coverage vehicle_vin read."""

def _baseline_vin(baseline_data: Mapping[str, Any] | None) -> Any:
    """Return the first non-empty vehicles[i]['vin'] in list order, else None.
    - baseline_data must be a Mapping
    - vehicles = baseline_data.get('vehicles'); must be a list
    - for each item in list order: if item is Mapping and str(item.get('vin') or '').strip():
        return item.get('vin')  # preserve raw baseline string for match_exact
    - empty list / missing key / all empty → None
    Do NOT read coverage vehicle_vin. Do NOT join/set-compare all VINs."""
```

```python
# core/extraction_service.py — additions only
class ExtractionService:
    def __init__(self, session, *,
                 # ... existing eight field shadow runners unchanged ...
                 form_number_shadow_runner=observe_form_number_shadow,
                 vin_shadow_runner=observe_vin_shadow): ...

    # in process_pdf, inside candidate_generation_mode == "shadow",
    # AFTER the form-number call, in its OWN try/except (D-M07O-2):
    #     try:
    #         self._vin_shadow_runner(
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
- `CANDIDATE_PERSISTENCE_SPECS` remains eight-field (through form_number). **M07p** (separate packet) adds VIN persistence and must address collection identity without assuming entity columns exist yet.
- entity_type / entity_key: **not introduced** in this slice.

## Feature flags and authority

- **No new flags (D-M07O-2).** `CANDIDATE_GENERATION_MODE=shadow` now runs nine field shadows; `SHADOW_FIELD_COMPARISON_MODE` gates baseline comparison for all nine.
- Defaults unchanged: disabled → behavior bit-identical to tip `0fc6f20` eight-field set.
- Behavior change for operators already running `CANDIDATE_GENERATION_MODE=shadow`: one additional value-free telemetry event and one additional local parse per document.
- Disabled behavior: no field runners invoked.
- Shadow behavior: telemetry only; baseline tuple returned unchanged even if any shadow raises.
- Promotion not included: no authority flag exists or is added; auto-accept remains impossible.
- `new_runtime_authority`: disabled / not present; Gemini remains baseline.
- `CANDIDATE_PERSISTENCE_MODE`: unchanged in this shadow-only slice.

## Security

- `vin` is already in `SENSITIVE_KEYS`; still treat shadow telemetry as strictly value-free (M06a allowlist discipline).
- No VIN values, matched text, normalized values, baseline values, snippets, or document bytes in telemetry, logs, or exceptions — fixed metadata allowlist identical in shape to `naic_number_shadow._emit_outcome`.
- Evidence refs carry page number + reading order only, never region text.
- Tests must assert allowlist key-by-key and assert absence of fixture VIN strings in emitted metadata.
- Do not modify `core/telemetry.py` in this slice.
- No new secrets, no provider calls, no raw payload retention, no authorization surface change.

## Cost/latency

- Zero provider calls, zero tokens, `estimated_cost_usd = 0.0` recorded per event.
- One additional local PyMuPDF parse per shadowed document: with all shadows enabled the document is parsed locally up to **ten** times (M04 + nine field shadows). Accepted, bounded, local-only, measured via per-event `duration_ms`. Representation sharing across field shadows remains an M08 planner concern.

## Telemetry

One event `vin_shadow_observed` per shadowed extraction, recording: mode/stage (`shadow`), extractor name/version, configuration fingerprint, processor name/version, duration_ms, provider_call_count (0), retry_count (0), token_count (0), estimated_cost_usd (0.0), candidate/valid/distinct/evidence counts, resolution status + reason code, field-comparison outcome, failure code on failure. Nothing else — especially no VIN strings.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (VIN label) | unit, synthetic in-memory representation | `VIN: 1FTBW2CM5HKA12345` → 1 candidate; resolution `single_normalized_value`; comparison `match_exact` when baseline first VIN identical |
| Success (vehicle identification number) | unit | longer approved phrase extracts adjacent 17-char token |
| Compacted labels | unit | `VIN#…` / compacted forms extract when tokenized as in M07k |
| Normalized match | unit | candidate vs baseline differing only by case/whitespace → `match_normalized` |
| Normalization alignment | unit | `normalize_vin_candidate` agrees with `normalize_vin` across valid, nullish, wrong-length, I/O/Q, alpha fixtures (None↔`''`) — D-M07O-5 |
| Reject wrong length | unit | 16- or 18-char after label → `wrong_length` / no selected resolution |
| Reject invalid charset | unit | token with `I`/`O`/`Q` or hyphen → `invalid_characters` |
| Empty/missing | unit | no VIN label → 0 candidates; resolution `no_valid_candidates`; comparison `candidate_missing` / `both_missing` |
| Bare VIN unlabeled | unit | page with only a 17-char token and no VIN label → 0 candidates |
| First-VIN baseline | unit | `vehicles=[{vin:A},{vin:B}]` → baseline read is A only; match/mismatch vs A |
| Empty vehicles / non-auto | unit | missing/empty vehicles → `baseline_missing` when candidate present; `both_missing` when neither |
| No coverage vehicle_vin read | unit | coverages with `vehicle_vin` but empty vehicles → baseline_missing (not read from coverages) |
| Duplicate/idempotent | unit | same bytes twice → identical outcomes; same VIN on two pages → one distinct normalized value |
| Conflict | unit | two different valid labeled VINs → `conflicting_candidates` |
| Feature flag disabled | unit | `candidate_generation_mode="disabled"` → no field runners; comparison disabled → `field_comparison == "disabled"` |
| Nine-shadow independence | unit | `candidate_generation_mode="shadow"` → all nine runners called once each; any one raising does not prevent the others nor alter the baseline tuple |
| Provider failure | unit | baseline error tuple → no field shadows invoked |
| Tenant mismatch | assertion | shadow takes no session / no ORM/SQL |
| Baseline unchanged | unit | shadow raising/failing → identical baseline tuple object; prior field suites still pass aside from documented multi-runner evolution |
| Evidence integrity | unit | every candidate's refs resolve to real word regions; no telemetry key/value contains fixture VIN strings |
| Value-free allowlist | unit | emitted metadata keys ⊆ fixed allowlist; fixture VIN strings absent from metadata values |
| Persistence untouched | assertion / diff | `candidate_persistence.py` and `tests/test_candidate_persistence.py` unchanged |
| utils/vehicle_utils untouched | assertion / diff | `utils/vehicle_utils.py` zero-diff; `modules/extraction/vin_candidates.py` has no utils import |
| Migration | n/a | none |

## Verification commands

```text
pytest tests/test_vin_shadow.py -v
pytest tests/test_effective_date_shadow.py -v -k 'extraction_service_shadows_all or field_shadow_failures'
pytest tests/test_naic_number_shadow.py tests/test_form_number_shadow.py -v
pytest tests/test_vehicle_utils.py -v
pytest tests/test_candidate_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

Live accuracy intentionally skipped: no provider behavior changes. No migration commands: no schema change.

## Acceptance criteria

Packet-specific:

- [ ] Worker base is `new-extraction-pipeline` @ `0fc6f20` (or later tip that still contains eight field shadows through form_number); milestone branch `extract/07o-vin-shadow`.
- [ ] `CANDIDATE_GENERATION_MODE=disabled` is bit-identical to tip eight-field behavior and tested; no new flags introduced.
- [ ] Extractor/normalizer/validator/resolver are pure functions over M02 contracts; competing candidates preserved through resolution.
- [ ] Field path is `vehicles[].vin`; baseline read is first non-empty `data["vehicles"][i]["vin"]` in list order; `vehicle_vin` / coverages are never read.
- [ ] Extraction is M07k-style single adjacent token after approved VIN labels only; bare unlabeled 17-char tokens produce zero candidates (tested).
- [ ] `normalize_vin_candidate` alignment with `normalize_vin` charset semantics is test-asserted (no check digit); `modules/extraction` gains no `utils.vehicle_utils` / `core/application` import.
- [ ] Every candidate carries ≥1 in-memory evidence ref resolving to a word region.
- [ ] Exactly one allowlisted `vin_shadow_observed` event per shadowed run; no value/text leakage (tested).
- [ ] Field-shadow containment is independent for **nine** runners (tested; eight→nine rename applied).
- [ ] `candidate_persistence.py` and save-time persistence unchanged (eight-field spec); `utils/vehicle_utils.py` and `core/telemetry.py` zero-diff.

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet.
- [ ] Rollback steps above are still accurate after the change.

## Stop conditions

Stop and report when:

- the repository contradicts this packet (e.g. a vin extractor already exists, or base tip lacks eight field shadows);
- any change would require persistence, new flags, config threading, editing an existing migration, importing `utils.vehicle_utils` into `modules/extraction`, or adding entity_type/entity_key columns;
- authority or canonical save behavior would change;
- telemetry cannot be made value-free without losing the comparison signal;
- scope pressure adds set/per-vehicle comparison, check-digit validation, unlabeled table heuristics, multi-token VIN joining, persistence, or a shared extractor abstraction;
- the deterministic suite fails for unrelated reasons (report; do not repair unrelated tests).

## Rollback

- Runtime: set `CANDIDATE_GENERATION_MODE=disabled` (disables all field shadows) or `SHADOW_FIELD_COMPARISON_MODE=disabled` (comparison only). Immediate; env change only.
- Code: revert the milestone branch commits; no schema or data cleanup exists by construction. Reverting restores the eight-field shadow set on NEP tip.
- Baseline: untouched throughout.
- Data: none for shadow-only slice.

## Decision Log (ADR-level, proposed for approval)

- **D-M07O-1 — M07o is `vehicles[].vin` in-memory shadow only, mirroring M07k shadow pairing; save-time persistence for this field is deferred to M07p.** Proven shadow→persist pairing; one field per slice. Sequence after approval of this packet: M07o → M07p (VIN persistence) → M07 closure / M08.
- **D-M07O-2 — Reuse `CANDIDATE_GENERATION_MODE` and `SHADOW_FIELD_COMPARISON_MODE`; when generation is `shadow`, all nine field shadows run, each in its own containment boundary.** No new flags. Accepted consequence: operators already in shadow mode gain one extra value-free event and one extra local parse per document.
- **D-M07O-3 — Canonical FieldCandidate `field_name` is `vehicles[].vin` (array-notation dotted path).** Resolves Explorer Q-M07O-1. Rejects `vehicle_vin` (coverage FK) and `vehicles.0.vin` (lossy first-index ontology). Module/file naming remains `vin_*` while ontology lives in `field_name`. Baseline JSON path remains list walk under `data["vehicles"][i]["vin"]` (comparison read only).
- **D-M07O-4 — Independent module pair mirroring M07k extraction + M07m ninth-runner wiring; no multi-field orchestrator, no shared VIN/digit abstraction, and no shared-representation cache in this slice.** Accepted cost: up to ten local parses with all shadows on, measured via `duration_ms`. Representation sharing is an M08 planner concern.
- **D-M07O-5 — `normalize_vin_candidate` reimplements `utils.vehicle_utils.normalize_vin` charset semantics (strip; uppercase; nullish → `''`; accept only exact `[A-HJ-NPR-Z0-9]{17}`; **no check digit**) inside `modules/extraction`, with a test asserting agreement with `normalize_vin` (None↔`''` for invalid).** Do **not** import `utils.vehicle_utils` from `modules/extraction`.
- **D-M07O-6 — Conservative extraction clones M07k single-adjacent-token label anchoring: labels only `vin` / `v.i.n.` / `vehicle identification` / `vehicle identification number` (+ compacted `vin`, `vin#`, `v.i.n.`); value is one word token validated as 17-char VIN charset; bare unlabeled VINs are out of scope (`candidate_missing`).** Contiguous reading-order only; no multi-token join; no internal hyphen/space reassembly.
- **D-M07O-7 — New value-free telemetry event `vin_shadow_observed`** with the identical fixed allowlist shape as M07k; VIN strings never emitted (reinforced by existing `SENSITIVE_KEYS` + allowlist).
- **D-M07O-8 — Explicitly exclude persistence (M07p), entity_type/entity_key, check-digit validation, set/per-vehicle comparison, unlabeled table heuristics, `core/telemetry.py` edits, M01, M08, and authority promotion.** Natural follow-on: M07p VIN persistence (must address collection identity).
- **D-M07O-9 — Worker base branch is `new-extraction-pipeline` @ `0fc6f20`.** M07n merged; no stacked-branch cut required. Milestone branch name: `extract/07o-vin-shadow`.
- **D-M07O-10 — Baseline comparison scope is first non-empty `vehicles[i].vin` in list order (resolves Explorer Q-M07O-2).** Keeps single-scalar `_compare_field` semantics. Resolver still reports `conflicting_candidates` when multiple distinct valid labeled VINs are extracted (resolves Q-M07O-5 by retaining NAIC conflict semantics). Accepted measurement limitation for multi-vehicle schedules; M07p / entity identity may revisit.

## Known risks

- **R1 (medium):** First-VIN-only comparison + conflict-on-multi-VIN can yield `mismatch` / `conflicting_candidates` on correct multi-vehicle schedules — measurement, not a defect to chase in this slice (D-M07O-10).
- **R2 (medium):** Conservative label-only rules miss unlabeled table-schedule VINs → `candidate_missing` telemetry; acceptable per M07k/M07m precedent.
- **R3 (medium):** Collection `field_name` without entity_key will complicate M07p persistence identity — deferred; do not invent entity columns here.
- **R4 (low):** Tenth local parse when all shadows are enabled (D-M07O-4) — bounded, local, measured.
- **R5 (low):** Operators already running `CANDIDATE_GENERATION_MODE=shadow` see new event volume immediately on deploy (D-M07O-2); confirm acceptable at approval.
- **R6 (low):** `normalize_vin_candidate` reimplementation drift vs `utils.vehicle_utils` — mitigated by shared-fixture alignment tests.
- **R7 (low):** Non-auto / empty `vehicles[]` baselines → `baseline_missing` (symmetric to form_number on non-endorsement docs).

## Documentation contradictions (out of packet scope)

- Docs currently say “eight” in-memory field shadows until this Worker updates EXTRACTION / `.env.example` / ExecPlan index.
- Persistence docs correctly say eight persisted fields; Worker must **not** claim ninth persistence in this slice.
- Architecture roadmap sketches `entity_type`/`entity_key`; NEP ships `field_name` only — do not assume entity columns exist.
- Worker may refresh M07o index row only; do not broaden into unrelated README/alignment cleanup beyond the allowed docs list.

## Done definition (before Tester/Reviewer)

- Focused tests + deterministic suite (ignore accuracy + e2e) green with observed output
- Docs/ExecPlan/README/EXTRACTION/.env.example comment updated
- Packet persisted at `.agent/task_packets/m07o_vin_shadow.md`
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
12. Next bounded task → **M07p `vehicles[].vin` persistence via `CANDIDATE_PERSISTENCE_SPECS` append (mirror M07n; must address collection identity)**

## Follow-on packets (not authorized here)

1. **M07p** — VIN candidate persistence (shadow save-time); must decide how `vehicles[].vin` maps into `extraction_candidates.field_name` without entity_key, or propose a bounded persistence identity strategy
2. **M08+** — planner/registry/shared parse cache as roadmap allows
3. **M01** — evaluation baseline protocol
4. Optional docs-hygiene — nep_architecture_alignment next-slice line after M07o merge
5. Human merge of M07o onto `new-extraction-pipeline` after Tester + Reviewer

---

**APPROVAL GATE:** Explicit user approval recorded 2026-08-08 — implementation authorized for this packet only. Does **not** authorize merge, persistence (M07p), new flags, entity columns, check-digit validation, set/per-vehicle comparison, or authority promotion. Milestone branch: `extract/07o-vin-shadow` from `new-extraction-pipeline` @ `0fc6f20` (or later tip retaining eight prior field shadows).
