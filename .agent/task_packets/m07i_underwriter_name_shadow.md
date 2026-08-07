# Task Packet — M07i Underwriter-Name Shadow

Status: **APPROVED — implementation authorized (2026-08-07).** Cut `extract/07i-underwriter-name-shadow` from `new-extraction-pipeline` tip `f74f454`.

## Task identity

- Milestone: M07 — Scalar extractors (slice I; one field per slice per AGENTS.md M07)
- Task: Deterministic in-memory `policy.underwriter_name` extractor + validator + resolver over the M04 `DocumentRepresentation`, executed as a **sixth** post-baseline shadow under the existing `CANDIDATE_GENERATION_MODE` flag, with value-free match/mismatch telemetry against the Gemini baseline value. No persistence of any kind.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch for Worker cut: `new-extraction-pipeline` tip `f74f454` (M07e–M07h already merged; held stack complete)
- Integration base (merge target later): `new-extraction-pipeline`
- Milestone branch: `extract/07i-underwriter-name-shadow` (create from `new-extraction-pipeline` @ `f74f454`)
- Authority effect: `shadow` (telemetry-only; baseline output byte-identical)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- **Status: PENDING APPROVAL — implementation is NOT authorized by this planner output.**

## Approval gate

- **Approved by:** user (chat: "Approve")
- **Approved at:** 2026-08-07
- **Approval evidence:** plan workflow `wfr_89cbe53a`; explicit Approve in parent thread
- **Implementation authorized:** **yes** — `extract/07i-underwriter-name-shadow` from NEP tip only; no persistence (M07j), no authority promotion

## Required reading

1. `AGENTS.md` — Milestone 7 (scalar extractors), feature flags, security sections
2. Accepted ADR: none new; D-M07G-1 through D-M07G-10 apply as inverted precedents and are extended below as D-M07I-*
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07i_underwriter_name_shadow.md` (created by Worker during this milestone)
4. Clone templates (canonical multi-token shadow — **M07g**, not M07e):
   - `.agent/task_packets/m07g_carrier_name_shadow.md`
   - `modules/extraction/carrier_name_candidates.py`
   - `core/application/carrier_name_shadow.py`
   - `tests/test_carrier_name_shadow.py` (especially underwriter exclusion tests → invert)
   - `tests/test_effective_date_shadow.py` (multi-runner independence; evolve 5→6)
5. Explorer handoff: `M07i-explorer-001` (NEP tip `f74f454`; recommend shadow-only; persistence → M07j)
6. Domain semantics:
   - `modules/extraction/prompts.py` — `carrier_name` = brand; `underwriter_name` = legal entity / “Underwritten by”
   - `modules/extraction/extraction_response.py` — baseline key `data["policy"]["underwriter_name"]`
7. Relevant implementation files:
   - `core/extraction_service.py` (five field shadows today; gains sixth injectable runner after carrier)
   - `core/application/extraction_corrections.py` (`canonical_field_value` string path — alignment target only; do not import from `modules/extraction`)
   - `core/application/candidate_persistence.py` — **out of scope; must not gain underwriter_name until M07j**
   - `modules/extraction/carrier_name_candidates.py` / `core/application/carrier_name_shadow.py` — **zero-diff; do not weaken carrier underwriter exclusions**
   - `utils/naic_utils.py` — **do not reuse**
8. Database/security docs: `docs/SECURITY.md` (value-free telemetry; `underwriter_name` is not in `SENSITIVE_KEYS` but shadow still emits no values)

## Verified current behavior

- Entry point: `ExtractionService.process_pdf` → baseline `modules/extraction/pipeline.process_pdf` returning `(data, usage_metadata, error)`.
- Baseline field: `data["policy"]["underwriter_name"]`; Gemini distinguishes brand (`carrier_name`) vs legal underwriter (`underwriter_name`).
- Existing shadows under `candidate_generation_mode == "shadow"`: policy_number, effective_date, expiration_date, insured_name, carrier_name — each in its own try/except (`core/extraction_service.py`).
- Existing flags: `DOCUMENT_CORE_MODE`, `CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE`, `DOCUMENT_CORE_PERSISTENCE_MODE`, `CANDIDATE_PERSISTENCE_MODE` — all `disabled|shadow`, default disabled.
- M07h save-time persistence: `CANDIDATE_PERSISTENCE_SPECS` has five entries through carrier_name; no underwriter entry.
- String comparison for corrections uses `canonical_field_value` → whitespace-collapse + strip + casefold for non-date strings (applies to `underwriter_name`).
- No `underwriter_name_candidates` / `underwriter_name_shadow` / `observe_underwriter*` exists (Explorer VERIFIED; Planner reconfirmed ABSENT at `f74f454`).
- M07g deliberately excludes underwriter labels from carrier extraction (`_STOP_TOKENS` underwriter/underwritten; `test_underwriter_labels_are_not_carrier_labels`). M07i inverts labels; carrier modules remain zero-diff.
- `underwriter_name` is **not** in `core/telemetry.py` `SENSITIVE_KEYS`; value-free allowlist still mandatory.
- Held stack complete: Worker cuts from NEP tip `f74f454` (unlike M07g which needed M07f stack).

## Objective

> After a successful Gemini baseline run, when `CANDIDATE_GENERATION_MODE=shadow`, the system additionally produces zero or more in-memory `policy.underwriter_name` `FieldCandidate`s with in-memory word-region evidence references, validates and resolves them, optionally compares the resolution to the baseline value under `SHADOW_FIELD_COMPARISON_MODE`, and emits exactly one allowlisted `underwriter_name_shadow_observed` telemetry event — while the returned baseline tuple, canonical save behavior, the five existing field shadows, carrier mutual-exclusion rules, and all persistence remain byte-identical in every flag state and failure mode.

## Implementation steps (for Luna Worker)

1. Confirm branch base: create/checkout `extract/07i-underwriter-name-shadow` from `new-extraction-pipeline` tip `f74f454` (must include M07e–M07h / five field shadows + five-field `CANDIDATE_PERSISTENCE_SPECS`). Abort if `underwriter_name_candidates` / `underwriter_name_shadow` already exist.
2. Create `modules/extraction/underwriter_name_candidates.py` cloning `carrier_name_candidates.py` structure, implementing the **inverted** multi-token label/stop rules in Expected interfaces / D-M07I-6 and D-M07I-8 (not date parse; not routing; not carrier labels).
3. Create `core/application/underwriter_name_shadow.py` cloning `carrier_name_shadow.py`: `observe_underwriter_name_shadow`, `UnderwriterNameShadowOutcome`, event `underwriter_name_shadow_observed`, failure code `underwriter_name_shadow_failed`, baseline read `baseline_data["policy"]["underwriter_name"]`, identical metadata allowlist shape, **no values/text**.
4. Wire `core/extraction_service.py`: import + constructor param `underwriter_name_shadow_runner=observe_underwriter_name_shadow`; inside existing `candidate_generation_mode == "shadow"` gate, **after** the carrier-name call, add a **sixth** independent try/except calling the runner with `compare=self.shadow_field_comparison_mode == "shadow"`.
5. Add `tests/test_underwriter_name_shadow.py` cloned from `tests/test_carrier_name_shadow.py`, adapted for underwriter fixtures (invert former exclusion cases into positives), carrier-label exclusion, stop-token behavior, bare-header rejection, normalization alignment with `canonical_field_value("underwriter_name", ...)`, and allowlist/value-free assertions.
6. Evolve **only** the multi-runner independence tests in `tests/test_effective_date_shadow.py` from 5 → 6 field shadows: rename `test_extraction_service_shadows_all_five_once_and_preserves_baseline_tuple` → `test_extraction_service_shadows_all_six_once_and_preserves_baseline_tuple` and extend `test_field_shadow_failures_are_independent_and_baseline_preserved` with `underwriter_name_shadow_runner`. No other M06/M07a–h test edits; do not touch `tests/test_candidate_persistence.py` or `tests/test_carrier_name_shadow.py` behavior (carrier underwriter exclusions must still pass).
7. Docs: create ExecPlan `docs/execplans/insurance_document_intelligence_m07i_underwriter_name_shadow.md`; index row in `docs/execplans/README.md`; extend `docs/EXTRACTION.md` §Field candidate shadow skeletons with sixth field; `.env.example` comment-only that `CANDIDATE_GENERATION_MODE` gates six field shadows; persist this packet at `.agent/task_packets/m07i_underwriter_name_shadow.md`.
8. Run verification commands; fill Worker handoff; do not open PR/merge; do not start M07j / NAIC / form / VIN / M08 / authority promotion.

## Scope

Allowed files/modules:

- `modules/extraction/underwriter_name_candidates.py` — NEW
- `core/application/underwriter_name_shadow.py` — NEW
- `core/extraction_service.py` — add `underwriter_name_shadow_runner` + sixth contained call
- `tests/test_underwriter_name_shadow.py` — NEW
- `tests/test_effective_date_shadow.py` — ONE permitted evolution: multi-runner independence 5→6 (rename five→six test)
- `docs/EXTRACTION.md` — sixth shadow skeleton bullet
- `docs/execplans/insurance_document_intelligence_m07i_underwriter_name_shadow.md` + `docs/execplans/README.md` index row
- `.agent/task_packets/m07i_underwriter_name_shadow.md` (this packet)
- `.env.example` — comment-only clarification (no new variables)

Expected additions or changes: exactly the interfaces specified below; nothing else.

**Explicit zero-diff (do not modify):**

- `core/application/candidate_persistence.py`
- `core/application/extraction_jobs.py`
- `core/application/carrier_name_shadow.py`
- `core/application/insured_name_shadow.py`
- `core/application/policy_number_shadow.py`
- `core/application/effective_date_shadow.py`
- `core/application/expiration_date_shadow.py`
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
- `tests/test_carrier_name_shadow.py` (must remain green without edits; if forced touch, only import/wiring shared helpers — prefer zero edits)
- any Alembic migration
- `docs/architecture/nep_architecture_alignment.md` / deviation-record / M07h ExecPlan stale Outcomes (docs-hygiene follow-on)

## Non-goals

Do not:

- persist underwriter_name candidates, evidence, regions, pages, or component runs (**M07j** appends `CANDIDATE_PERSISTENCE_SPECS`);
- extract or shadow `naic_number`, `form_number`, `vin`, `business_name`, or change `carrier_name` / `insured_name` extractors;
- treat carrier / insurer / insurance carrier / insurance company as underwriter labels (remain carrier-only per D-M07G-6/D-M07G-8 inverse);
- add labels beyond the approved minimum (`underwriter`, `underwritten by` + compacted forms) — no `underwriting company`, no `legal entity`;
- invent logo/header bare-name heuristics without an explicit underwriter label (logo-only legal entity → `candidate_missing`);
- reuse `carrier_name_from_early_text`, `carrier_hints.json`, or `utils.naic_utils._normalize_carrier_name`;
- add `underwriter_name` to `SENSITIVE_KEYS` in this slice (defer; M07h did not add `carrier_name`);
- add new feature flags or new `RuntimeSettings` fields;
- introduce a multi-field candidate orchestrator, planner, registry, shared name-extractor abstraction, or shared-representation cache (M08);
- modify other field shadow modules, their telemetry, or M06/M07 persistence tests beyond the one documented multi-runner evolution;
- log or emit underwriter values, matched text, normalized values, or baseline values anywhere;
- add OCR, provider calls, retries, caching, or escalation;
- change canonical save behavior;
- remove the current Gemini baseline;
- promote new-runtime authority;
- plan or implement M07j / NAIC / form / VIN / M08 / M01;
- merge to NEP (human merge sequencing).

## Architecture invariants

- Provider outputs map into provider-neutral contracts — the shadow consumes only `DocumentRepresentation` and M02 candidate types.
- Missing evidence does not become invented data — no label match or no valid underwriter span means zero candidates, never a null-value candidate.
- New behavior is inert when `CANDIDATE_GENERATION_MODE=disabled`; that state remains bit-identical to tip `f74f454` five-field shadow set.
- Previous extraction and policy history remain immutable — nothing is written.
- No external calls; no DB transaction interaction (the shadow takes no session).
- Tenant boundaries: not applicable — no persistence (asserted by test).
- Old Alembic revisions are immutable — no migration in this milestone.
- `modules/extraction/` must not import from `core/application/` (dependency direction); normalization is reimplemented, not imported from `extraction_corrections` (D-M07I-5).
- Carrier and underwriter mutual exclusion is preserved: carrier extractor still rejects underwriter labels; underwriter extractor rejects carrier labels (D-M07I-8).

## Expected interfaces

```python
# modules/extraction/underwriter_name_candidates.py
UNDERWRITER_NAME_FIELD = "policy.underwriter_name"            # D-M07I-3
UNDERWRITER_NAME_EXTRACTOR_NAME = "underwriter_name_label_extractor"
UNDERWRITER_NAME_EXTRACTOR_VERSION = "1.0.0"
CONFIGURATION_FINGERPRINT: str  # sha256 of versioned label/stop/max-token config string

# Labels (case-insensitive token windows + compacted single-token forms) — D-M07I-6:
# Longer phrases first:
#   ('underwritten', 'by')
#   ('underwriter',)
# Compacted: 'underwrittenby', 'underwriter'
#
# Explicitly NOT labels (D-M07I-8 — inverse of D-M07G-6/D-M07G-8):
#   ('carrier',), ('carrier', 'name'), ('insurance', 'carrier'),
#   ('insurer',), ('insurance', 'company')
#   ('underwriting', 'company'), ('legal', 'entity')  # unsupported by prompts; out of scope
#   bare ('company',) alone
#   routing/hints substring brand detection
#   logo/header legal-entity text without an underwriter label

# Stop tokens (normalized label-token form) that end the value span BEFORE inclusion:
#   carrier, insurer,                          # NEW vs carrier stop set (mutual exclusion)
#   underwriter, underwritten,                 # second label occurrence ends value (like insured)
#   naic, policy, effective, expiration, exp,
#   insured, named, form, vin, premium, address, city, state, zip, street,
#   mailing, mail, dba, trading, vehicle, garaging, coverage, limit, deductible,
#   producer, agency, agent, broker
# Do NOT stop on: insurance, company  # legal-entity value tokens (e.g. "... Casualty Company")
# Also stop on: max 8 value tokens; end of page words; zip-like pure digits len >= 5.

# Charset for each value token (after light punctuation trim of leading ':'):
#   must match r"^[A-Za-z0-9][A-Za-z0-9.,'\-&/]*$"
#   Legal-entity suffixes (LLC, Inc., Co., Corp., Ltd.) allowed as value tokens
#   Reject tokens that are pure digits of length >= 5 (zip-like) as stop (do not include).

def extract_underwriter_name_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored multi-token extraction from page word regions.

    After a label match, consume contiguous following word tokens until a stop
    token, max 8 tokens, or end of words. Join with single spaces to form value.
    Single-line / contiguous reading-order only — no logo/header bare-name
    heuristics, no vertical stack reconstruction.
    evidence_refs: 'page=<n>;word=<reading_order>' covering label + all value words
    (geometry only, never text)."""

def normalize_underwriter_name(value: str) -> str:
    """Mirror canonical_field_value string semantics (D-M07I-5):
    re.sub(r'\\s+', ' ', str(value or '')).strip().casefold()
    Alignment with canonical_field_value('underwriter_name', ...) is test-asserted.
    Do NOT call utils.naic_utils._normalize_carrier_name."""

def validate_underwriter_name_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff normalized length in [2, 120] and raw joined value non-empty.
    reason_code in {
      'parseable_name',
      'empty_value',
      'too_short',
      'too_long',
      'implausible_charset',
    }"""

def resolve_underwriter_name(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalize_underwriter_name.
    One distinct value  -> selected, reason 'single_normalized_value'
    Multiple distinct   -> selected=None, reason 'conflicting_candidates'
    Zero valid          -> selected=None, reason 'no_valid_candidates'"""
```

```python
# core/application/underwriter_name_shadow.py
UNDERWRITER_NAME_SHADOW_FAILED = "underwriter_name_shadow_failed"

@dataclass(frozen=True)
class UnderwriterNameShadowOutcome:
    # identical field set to CarrierNameShadowOutcome / InsuredNameShadowOutcome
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

def observe_underwriter_name_shadow(
    file_bytes: bytes,
    baseline_data: Mapping[str, Any] | None,
    *,
    compare: bool,
    process: Callable[[SourceDocumentInput], DocumentRepresentation] = process_document_core,
    emit: Callable[..., object] = log_event,
) -> UnderwriterNameShadowOutcome:
    """Fully contained like observe_carrier_name_shadow. Baseline read path:
    baseline_data['policy']['underwriter_name']. match_exact = raw strings equal;
    match_normalized = normalize_underwriter_name() values equal.
    Emits event 'underwriter_name_shadow_observed' with the fixed M06a/M07a/M07c/M07e/M07g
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
                 expiration_date_shadow_runner=observe_expiration_date_shadow,
                 insured_name_shadow_runner=observe_insured_name_shadow,
                 carrier_name_shadow_runner=observe_carrier_name_shadow,
                 underwriter_name_shadow_runner=observe_underwriter_name_shadow): ...

    # in process_pdf, inside candidate_generation_mode == "shadow",
    # AFTER the carrier-name call, in its OWN try/except (D-M07I-2):
    #     try:
    #         self._underwriter_name_shadow_runner(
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
- `CANDIDATE_PERSISTENCE_SPECS` remains five-field (through carrier_name). **M07j** (separate packet) adds underwriter_name persistence.

## Feature flags and authority

- **No new flags (D-M07I-2).** `CANDIDATE_GENERATION_MODE=shadow` now runs six field shadows; `SHADOW_FIELD_COMPARISON_MODE` gates baseline comparison for all six.
- Defaults unchanged: disabled → behavior bit-identical to tip `f74f454` five-field set.
- Behavior change for operators already running `CANDIDATE_GENERATION_MODE=shadow`: one additional value-free telemetry event and one additional local parse per document.
- Disabled behavior: no field runners invoked.
- Shadow behavior: telemetry only; baseline tuple returned unchanged even if any shadow raises.
- Promotion not included: no authority flag exists or is added; auto-accept remains impossible.
- `new_runtime_authority`: disabled / not present; Gemini remains baseline.
- `CANDIDATE_PERSISTENCE_MODE`: unchanged in this shadow-only slice.

## Security

- Even though `underwriter_name` is not in `SENSITIVE_KEYS`, treat shadow telemetry as value-free (M07c/M07e/M07g allowlist discipline).
- No underwriter values, matched text, normalized values, baseline values, snippets, or document bytes in telemetry, logs, or exceptions — fixed metadata allowlist identical in shape to `carrier_name_shadow._emit_outcome`.
- Evidence refs carry page number + reading order only, never region text.
- Tests must assert allowlist key-by-key and assert absence of fixture underwriter substrings in emitted metadata.
- Do not add `underwriter_name` to `SENSITIVE_KEYS` in this slice (persistence PII rules deferred to M07j if needed; M07h did not add `carrier_name`).
- No new secrets, no provider calls, no raw payload retention, no authorization surface change.

## Cost/latency

- Zero provider calls, zero tokens, `estimated_cost_usd = 0.0` recorded per event.
- One additional local PyMuPDF parse per shadowed document (extends D-M07G-4): with all shadows enabled the document is parsed locally up to **seven** times (M04 + six field shadows). Accepted, bounded, local-only, measured via per-event `duration_ms`. Representation sharing across field shadows remains an M08 planner concern.

## Telemetry

One event `underwriter_name_shadow_observed` per shadowed extraction, recording: mode/stage (`shadow`), extractor name/version, configuration fingerprint, processor name/version, duration_ms, provider_call_count (0), retry_count (0), token_count (0), estimated_cost_usd (0.0), candidate/valid/distinct/evidence counts, resolution status + reason code, field-comparison outcome, failure code on failure. Nothing else — especially no underwriter name strings.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (Underwritten by) | unit, synthetic in-memory representation | `Underwritten by: United Financial Casualty Company` → 1 candidate with that legal name; resolution `single_normalized_value`; comparison `match_exact` when baseline identical |
| Success (Underwriter) | unit | `Underwriter United Financial Casualty Company` → same value extraction |
| Multi-token + suffix | unit | legal-entity multi-token value ≤8 tokens including Company/Inc./LLC suffixes |
| Label variants | unit | `Underwriter`, `Underwritten by` (+ compacted `underwrittenby`) each extract |
| Carrier-label exclusion | unit | `Carrier: Progressive` / `Insurance Company: Foo` / `Insurer: Bar` → 0 underwriter candidates |
| Normalized match | unit | candidate vs baseline case/whitespace variants → `match_normalized` |
| Normalization alignment | unit | `normalize_underwriter_name` agrees with `canonical_field_value("underwriter_name", ...)` across spaced, cased, empty fixtures (D-M07I-5); disagrees with naic_utils semantics intentionally |
| Stop at carrier/NAIC | unit | `Underwriter: United Financial Carrier …` / `Underwriter: Foo NAIC 12345` → value stops before carrier/naic |
| Empty/missing / logo-only | unit | no underwriter label (bare legal-entity header text without label) → 0 candidates; resolution `no_valid_candidates`; comparison `candidate_missing` / `both_missing` |
| Invalid / too short | unit | label with empty/whitespace value → no valid candidate; single-letter token → `too_short` |
| Max tokens | unit | >8 value tokens truncated at 8; still validates if length OK |
| Duplicate/idempotent | unit | same bytes twice → identical outcomes; same underwriter on two pages → one distinct normalized value |
| Conflict | unit | two different valid underwriters → `conflicting_candidates` |
| Feature flag disabled | unit | `candidate_generation_mode="disabled"` → no field runners; comparison disabled → `field_comparison == "disabled"` |
| Six-shadow independence | unit | `candidate_generation_mode="shadow"` → all six runners called once each; any one raising does not prevent the others nor alter the baseline tuple |
| Provider failure | unit | baseline error tuple → no field shadows invoked |
| Tenant mismatch | assertion | shadow takes no session / no ORM/SQL |
| Baseline unchanged | unit | shadow raising/failing → identical baseline tuple object; prior field suites still pass aside from documented multi-runner evolution |
| Carrier suite regression | unit | `tests/test_carrier_name_shadow.py` still green (underwriter labels remain non-carrier) |
| Evidence integrity | unit | every candidate's refs resolve to real word regions; no telemetry key/value contains fixture underwriter text |
| Value-free allowlist | unit | emitted metadata keys ⊆ fixed allowlist; fixture strings absent from metadata values |
| Persistence untouched | assertion / diff | `candidate_persistence.py` and `tests/test_candidate_persistence.py` unchanged |
| Migration | n/a | none |

## Verification commands

```text
pytest tests/test_underwriter_name_shadow.py -v
pytest tests/test_effective_date_shadow.py -v -k 'extraction_service_shadows_all or field_shadow_failures'
pytest tests/test_carrier_name_shadow.py tests/test_insured_name_shadow.py tests/test_expiration_date_shadow.py tests/test_policy_number_shadow.py -v
pytest tests/test_document_core_shadow.py -v
pytest tests/test_candidate_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

Live accuracy intentionally skipped: no provider behavior changes. No migration commands: no schema change.

## Acceptance criteria

Packet-specific:

- [ ] Worker base is `new-extraction-pipeline` @ `f74f454` (or later tip that still contains M07e–M07h five-field shadows); milestone branch `extract/07i-underwriter-name-shadow`.
- [ ] `CANDIDATE_GENERATION_MODE=disabled` is bit-identical to tip five-field behavior and tested; no new flags introduced.
- [ ] Extractor/normalizer/validator/resolver are pure functions over M02 contracts; competing candidates preserved through resolution.
- [ ] Field path is `policy.underwriter_name`; baseline read is `data["policy"]["underwriter_name"]`.
- [ ] Multi-token capture respects max-8 + stop-token rules; labels are only `underwriter` / `underwritten by` (+ compacted); carrier/insurer/insurance-company labels produce zero underwriter candidates; logo/header without underwriter labels → `candidate_missing` (tested).
- [ ] `normalize_underwriter_name` alignment with `canonical_field_value("underwriter_name", ...)` is test-asserted; `modules/extraction` gains no `core/application` import; `naic_utils` / routing unused.
- [ ] Every candidate carries ≥1 in-memory evidence ref resolving to a word region.
- [ ] Exactly one allowlisted `underwriter_name_shadow_observed` event per shadowed run; no value/text leakage (tested).
- [ ] Field-shadow containment is independent for **six** runners (tested; five→six rename applied).
- [ ] `candidate_persistence.py` and save-time persistence unchanged (five-field spec); carrier modules zero-diff and carrier suite still green.

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet.
- [ ] Rollback steps above are still accurate after the change.

## Stop conditions

Stop and report when:

- the repository contradicts this packet (e.g. an underwriter_name extractor already exists, or base tip lacks M07e–M07h);
- any change would require persistence, new flags, config threading, or editing an existing migration;
- authority or canonical save behavior would change;
- telemetry cannot be made value-free without losing the comparison signal;
- scope pressure adds NAIC/form/VIN, logo heuristics, extra label phrases (`underwriting company` / `legal entity`), carrier module edits, a shared name abstraction, or persistence;
- the deterministic suite fails for unrelated reasons (report; do not repair unrelated tests).

## Rollback

- Runtime: set `CANDIDATE_GENERATION_MODE=disabled` (disables all field shadows) or `SHADOW_FIELD_COMPARISON_MODE=disabled` (comparison only). Immediate; env change only.
- Code: revert the milestone branch commits; no schema or data cleanup exists by construction. Reverting restores the five-field shadow set on NEP tip.
- Baseline: untouched throughout.
- Data: none for shadow-only slice.

## Decision Log (ADR-level, proposed for approval)

- **D-M07I-1 — M07i is `policy.underwriter_name` in-memory shadow only, mirroring M07g; save-time persistence for this field is deferred to M07j.** Proven shadow→persist pairing; one field per slice. Sequence after approval of this packet: M07i → M07j → NAIC → form → VIN.
- **D-M07I-2 — Reuse `CANDIDATE_GENERATION_MODE` and `SHADOW_FIELD_COMPARISON_MODE`; when generation is `shadow`, all six field shadows run, each in its own containment boundary.** No new flags. Accepted consequence: operators already in shadow mode gain one extra value-free event and one extra local parse per document.
- **D-M07I-3 — Canonical field identifier is the dotted path `policy.underwriter_name`**, extending D-M07-3 / D-M07G-3. Baseline JSON key under `data["policy"]` remains the comparison read path only.
- **D-M07I-4 — Independent module pair mirroring M07g; no multi-field orchestrator, no shared name-extractor abstraction, and no shared-representation cache in this slice.** Accepted cost: up to seven local parses with all shadows on, measured via `duration_ms`. Representation sharing is an M08 planner concern.
- **D-M07I-5 — `normalize_underwriter_name` reimplements `canonical_field_value` string semantics (whitespace-collapse + strip + casefold) inside `modules/extraction`, with a test asserting agreement with `canonical_field_value("underwriter_name", ...)`.** Do not use `utils.naic_utils._normalize_carrier_name`. Preserves modules→application dependency direction.
- **D-M07I-6 — Conservative extraction: labels only `underwriter` / `underwritten by` (+ compacted `underwriter` / `underwrittenby`); multi-token value span with max 8 tokens; stop before carrier/insurer/naic/policy/date/insured/form/vin/address/producer tokens and before a second underwriter/underwritten token; do not stop on `insurance` or `company` (legal-entity value tokens); logo/header without underwriter labels is out of scope (`candidate_missing`).** Contiguous reading-order only. Do not add `underwriting company` or `legal entity` labels in this slice.
- **D-M07I-7 — New value-free telemetry event `underwriter_name_shadow_observed`** with the identical fixed allowlist shape as M07g; underwriter strings never emitted even though not in `SENSITIVE_KEYS`.
- **D-M07I-8 — Explicit mutual exclusion with carrier:** underwriter extractor rejects carrier/insurer/insurance-carrier/insurance-company labels; carrier extractor remains unchanged and continues to reject underwriter/underwritten labels (D-M07G-8). Brand-vs-legal intentional mismatches vs Gemini are acceptable shadow measurement.
- **D-M07I-9 — Explicitly exclude NAIC/form/VIN/business_name, carrier_name changes, persistence, M01, M08, and authority promotion.** Natural follow-ons: M07j underwriter persistence → NAIC → form → VIN (each shadow then persist).
- **D-M07I-10 — Worker base branch is `new-extraction-pipeline` @ `f74f454`.** Held stack M07e–M07h is merged; no stacked-branch cut required (unlike M07g D-M07G-10).

## Known risks

- **R1 (medium):** Conservative label-only rules miss legal-entity text without underwriter label → `candidate_missing` telemetry; measurement, not a defect to chase in this slice.
- **R2 (medium):** Gemini brand/legal split may produce intentional `mismatch` vs deterministic underwriter span until both shadows coexist in measurement — acceptable.
- **R3 (low):** Seventh local parse when all shadows are enabled (D-M07I-4) — bounded, local, measured.
- **R4 (low):** Operators already running `CANDIDATE_GENERATION_MODE=shadow` see new event volume immediately on deploy (D-M07I-2); confirm acceptable at approval.
- **R5 (medium):** Label overlap ambiguity with carrier phrases — mitigated by D-M07I-8 mutual exclusion and zero-diff on carrier modules.
- **R6 (low):** Value-free telemetry mandatory even though `underwriter_name` not in `SENSITIVE_KEYS`.

## Documentation contradictions (out of packet scope)

- `docs/execplans/insurance_document_intelligence_m07h_carrier_name_persistence.md` Outcomes/header staleness — **docs-hygiene follow-on**.
- `docs/architecture/insurance_document_intelligence_nep_deviation_record.md` still lists M07d as Planned — **docs-hygiene follow-on**.
- Worker may refresh M07i index row only; do not broaden into unrelated README/alignment cleanup.

## Done definition (before Tester/Reviewer)

- Focused tests + deterministic suite (ignore accuracy + e2e) green with observed output
- Docs/ExecPlan/README/EXTRACTION/.env.example comment updated
- Packet persisted at `.agent/task_packets/m07i_underwriter_name_shadow.md`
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
12. Next bounded task → **M07j `policy.underwriter_name` persistence via `CANDIDATE_PERSISTENCE_SPECS` append (mirror M07h)**

## Follow-on packets (not authorized here)

1. **M07j** — underwriter_name candidate persistence (shadow save-time)
2. Further M07 scalars — NAIC → form → VIN (each shadow then persist)
3. **M01** — evaluation baseline protocol
4. **M08+** — planner/registry/shared parse cache as roadmap allows
5. Optional docs-hygiene — M07h ExecPlan Outcomes / deviation-record stale lines
6. Human merge of M07i onto `new-extraction-pipeline` after Tester + Reviewer

---

**APPROVAL GATE (mandatory):** This packet is plan-only. Parent must present it for explicit user choice (`Approve packet` / `Request changes` / `Block`) and record approval before any Worker spawn. Implementation is **not** authorized by this planner output.