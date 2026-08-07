# Task Packet — M07g Carrier-Name Shadow

Status: **APPROVED — implementation authorized (2026-08-07); Worker implementing on `extract/07g-carrier-name-shadow`.** Cut from `extract/07f-insured-name-persistence` tip `a4d9aa0` (not bare NEP).

## Task identity

- Milestone: M07 — Scalar extractors (slice G; one field per slice per AGENTS.md M07)
- Task: Deterministic in-memory `policy.carrier_name` extractor + validator + resolver over the M04 `DocumentRepresentation`, executed as a fifth post-baseline shadow under the existing `CANDIDATE_GENERATION_MODE` flag, with value-free match/mismatch telemetry against the Gemini baseline value. No persistence of any kind.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch for Worker cut: `extract/07f-insured-name-persistence` tip `a4d9aa0` (includes M07e + M07f; NEP tip `563e894` lacks both — do **not** cut from NEP-only)
- Integration base (merge target later): `new-extraction-pipeline`
- Milestone branch: `extract/07g-carrier-name-shadow` (create from `extract/07f-insured-name-persistence` @ `a4d9aa0`)
- Authority effect: `shadow` (telemetry-only; baseline output byte-identical)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- **Status: PENDING APPROVAL — Worker must not start until this exact packet is approved and an approval record exists.**

## Approval gate

- **Approved by:** user (chat: "Approve")
- **Approved at:** 2026-08-07
- **Approval evidence:** plan workflow `wfr_c3184117`; explicit Approve in parent thread
- **Implementation authorized:** **yes** — `extract/07g-carrier-name-shadow` from M07f tip only; no NEP merge, M07h, underwriter, M08, or authority promotion from Worker

## Required reading

1. `AGENTS.md` — Milestone 7 (scalar extractors), feature flags, security sections
2. Accepted ADR: none new; D-M07E-1 through D-M07E-9 and M07f persistence conventions apply and are extended below as D-M07G-*
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07g_carrier_name_shadow.md` (created by Worker during this milestone)
4. Clone templates (canonical multi-token shadow):
   - `.agent/task_packets/m07e_insured_name_shadow.md`
   - `modules/extraction/insured_name_candidates.py`
   - `core/application/insured_name_shadow.py`
   - `tests/test_insured_name_shadow.py`
   - `tests/test_effective_date_shadow.py` (multi-runner independence; evolve 4→5)
5. Explorer handoff: `M07g-explorer-001` (stack tip `a4d9aa0`; recommend shadow-only; persistence → M07h)
6. Domain semantics:
   - `modules/extraction/prompts.py` — `carrier_name` = brand; `underwriter_name` = legal entity / “Underwritten by”
   - `modules/extraction/extraction_response.py` — baseline keys `data["policy"]["carrier_name"]`, `data["policy"]["underwriter_name"]`
7. Relevant implementation files:
   - `core/extraction_service.py` (four field shadows today; gains fifth injectable runner)
   - `core/application/extraction_corrections.py` (`canonical_field_value` string path — alignment target only; do not import from `modules/extraction`)
   - `core/application/candidate_persistence.py` — **out of scope; must not gain carrier_name until M07h**
   - `modules/extraction/document_routing.py` (`carrier_name_from_early_text`) — **do not reuse**
   - `utils/naic_utils.py` (`_normalize_carrier_name`) — **do not reuse**
8. Database/security docs: `docs/SECURITY.md` (value-free telemetry rules; note `carrier_name` is not in `SENSITIVE_KEYS` but shadow still emits no values)

## Verified current behavior

- Entry point: `ExtractionService.process_pdf` → baseline `modules/extraction/pipeline.process_pdf` returning `(data, usage_metadata, error)`.
- Baseline field: `data["policy"]["carrier_name"]`; Gemini distinguishes brand (`carrier_name`) vs legal underwriter (`underwriter_name`).
- Existing shadows under `candidate_generation_mode == "shadow"`: policy_number, effective_date, expiration_date, insured_name — each in its own try/except (`core/extraction_service.py`).
- Existing flags: `DOCUMENT_CORE_MODE`, `CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE`, `DOCUMENT_CORE_PERSISTENCE_MODE`, `CANDIDATE_PERSISTENCE_MODE` — all `disabled|shadow`, default disabled.
- M07f save-time persistence: `CANDIDATE_PERSISTENCE_SPECS` has four entries through insured_name; no carrier entry.
- String comparison for corrections uses `canonical_field_value` → whitespace-collapse + strip + casefold for non-date strings.
- No `carrier_name_candidates` / `carrier_name_shadow` / `observe_carrier*` exists (Explorer VERIFIED).
- `carrier_name` is **not** in `core/telemetry.py` `SENSITIVE_KEYS` (unlike `insured_name`); value-free allowlist still mandatory (M07c/M07e precedent).
- Held stack: M07e HOLD unmerged; M07f Reviewer-ready on tip `a4d9aa0`; NEP tip lacks both.

## Objective

> After a successful Gemini baseline run, when `CANDIDATE_GENERATION_MODE=shadow`, the system additionally produces zero or more in-memory `policy.carrier_name` `FieldCandidate`s with in-memory word-region evidence references, validates and resolves them, optionally compares the resolution to the baseline value under `SHADOW_FIELD_COMPARISON_MODE`, and emits exactly one allowlisted `carrier_name_shadow_observed` telemetry event — while the returned baseline tuple, canonical save behavior, the four existing field shadows, and all persistence remain byte-identical in every flag state and failure mode.

## Implementation steps (for Luna Worker)

1. Confirm branch base: create/checkout `extract/07g-carrier-name-shadow` from `extract/07f-insured-name-persistence` tip `a4d9aa0` (must include insured_name candidates/shadow + four-field `CANDIDATE_PERSISTENCE_SPECS`). Abort if `carrier_name_candidates` / `carrier_name_shadow` already exist. Do **not** rebase onto NEP-only tip.
2. Create `modules/extraction/carrier_name_candidates.py` cloning `insured_name_candidates.py` structure, implementing the **multi-token** label/stop rules in Expected interfaces / D-M07G-6 (not date parse; not routing substring matcher).
3. Create `core/application/carrier_name_shadow.py` cloning `insured_name_shadow.py`: `observe_carrier_name_shadow`, `CarrierNameShadowOutcome`, event `carrier_name_shadow_observed`, baseline read `baseline_data["policy"]["carrier_name"]`, identical metadata allowlist shape, **no values/text**.
4. Wire `core/extraction_service.py`: import + constructor param `carrier_name_shadow_runner=observe_carrier_name_shadow`; inside existing `candidate_generation_mode == "shadow"` gate, **after** the insured-name call, add a **fifth** independent try/except calling the runner with `compare=self.shadow_field_comparison_mode == "shadow"`.
5. Add `tests/test_carrier_name_shadow.py` cloned from `tests/test_insured_name_shadow.py`, adapted for carrier fixtures, underwriter-label exclusion, stop-token behavior, bare-header rejection, normalization alignment with `canonical_field_value("carrier_name", ...)`, and allowlist/value-free assertions.
6. Evolve **only** the multi-runner independence tests in `tests/test_effective_date_shadow.py` from 4 → 5 field shadows (same precedent as M07e 3→4). No other M06/M07a–f test edits; do not touch `tests/test_candidate_persistence.py`.
7. Docs: create ExecPlan `docs/execplans/insurance_document_intelligence_m07g_carrier_name_shadow.md`; index row in `docs/execplans/README.md`; extend `docs/EXTRACTION.md` §Field candidate shadow skeletons with fifth field; `.env.example` comment-only that `CANDIDATE_GENERATION_MODE` gates five field shadows; persist this packet at `.agent/task_packets/m07g_carrier_name_shadow.md`.
8. Run verification commands; fill Worker handoff; do not open PR/merge; do not start M07h / underwriter / M08.

## Scope

Allowed files/modules:

- `modules/extraction/carrier_name_candidates.py` — NEW
- `core/application/carrier_name_shadow.py` — NEW
- `core/extraction_service.py` — add `carrier_name_shadow_runner` + fifth contained call
- `tests/test_carrier_name_shadow.py` — NEW
- `tests/test_effective_date_shadow.py` — ONE permitted evolution: multi-runner independence 4→5
- `docs/EXTRACTION.md` — fifth shadow skeleton bullet
- `docs/execplans/insurance_document_intelligence_m07g_carrier_name_shadow.md` + `docs/execplans/README.md` index row
- `.agent/task_packets/m07g_carrier_name_shadow.md` (this packet)
- `.env.example` — comment-only clarification (no new variables)

Expected additions or changes: exactly the interfaces specified below; nothing else.

**Explicit zero-diff (do not modify):**

- `core/application/candidate_persistence.py`
- `core/application/extraction_jobs.py`
- `core/application/policy_number_shadow.py`
- `core/application/effective_date_shadow.py`
- `core/application/expiration_date_shadow.py`
- `core/application/insured_name_shadow.py`
- `modules/extraction/policy_number_candidates.py`
- `modules/extraction/effective_date_candidates.py`
- `modules/extraction/expiration_date_candidates.py`
- `modules/extraction/insured_name_candidates.py`
- `modules/extraction/document_routing.py`
- `utils/naic_utils.py`
- `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`
- `tests/test_candidate_persistence.py`
- any Alembic migration
- `docs/architecture/nep_architecture_alignment.md` / deviation-record stale lines (docs-hygiene follow-on)

## Non-goals

Do not:

- persist carrier_name candidates, evidence, regions, pages, or component runs (**M07h** appends `CANDIDATE_PERSISTENCE_SPECS`);
- extract or shadow `underwriter_name`, `naic_number`, `form_number`, `vin`, `business_name`, or `insured_name`;
- treat “Underwritten by” / underwriter labels as carrier labels (deferred to M07i);
- reuse `carrier_name_from_early_text` or `carrier_hints.json` substring matching;
- reuse `utils.naic_utils._normalize_carrier_name` (different contract);
- invent logo/header bare-name heuristics without an explicit label (logo-only → `candidate_missing`);
- add new feature flags or new `RuntimeSettings` fields;
- introduce a multi-field candidate orchestrator, planner, registry, shared name-extractor abstraction, or shared-representation cache (M08);
- modify other field shadow modules, their telemetry, or M06/M07 persistence tests beyond the one documented multi-runner evolution;
- log or emit carrier values, matched text, normalized values, or baseline values anywhere;
- add OCR, provider calls, retries, caching, or escalation;
- change canonical save behavior;
- remove the current Gemini baseline;
- promote new-runtime authority;
- plan or implement M08 / M01;
- merge M07e/M07f/M07g to NEP (human merge sequencing).

## Architecture invariants

- Provider outputs map into provider-neutral contracts — the shadow consumes only `DocumentRepresentation` and M02 candidate types.
- Missing evidence does not become invented data — no label match or no valid carrier span means zero candidates, never a null-value candidate.
- New behavior is inert when `CANDIDATE_GENERATION_MODE=disabled`; that state remains bit-identical to tip `a4d9aa0` four-field shadow set.
- Previous extraction and policy history remain immutable — nothing is written.
- No external calls; no DB transaction interaction (the shadow takes no session).
- Tenant boundaries: not applicable — no persistence (asserted by test).
- Old Alembic revisions are immutable — no migration in this milestone.
- `modules/extraction/` must not import from `core/application/` (dependency direction); normalization is reimplemented, not imported from `extraction_corrections` (D-M07G-5).

## Expected interfaces

```python
# modules/extraction/carrier_name_candidates.py
CARRIER_NAME_FIELD = "policy.carrier_name"            # D-M07G-3
CARRIER_NAME_EXTRACTOR_NAME = "carrier_name_label_extractor"
CARRIER_NAME_EXTRACTOR_VERSION = "1.0.0"
CONFIGURATION_FINGERPRINT: str  # sha256 of versioned label/stop/max-token config string

# Labels (case-insensitive token windows + compacted single-token forms):
#   ('carrier',)                         # bare 'carrier' IS a label (unlike bare 'insured')
#   ('carrier', 'name')
#   ('insurance', 'carrier')
#   ('insurer',)
#   ('insurance', 'company')
# Compacted: 'carriername', 'insurancecarrier', 'insurancecompany'
#
# Explicitly NOT labels (D-M07G-8):
#   ('underwriter',), ('underwritten', ...), ('underwritten', 'by')
#   bare ('company',) alone — too ambiguous without 'insurance'
#   routing/hints substring brand detection

# Stop tokens (normalized label-token form) that end the value span BEFORE inclusion:
#   underwriter, underwritten, naic, policy, effective, expiration, exp,
#   insured, named, form, vin, premium, address, city, state, zip, street,
#   mailing, mail, dba, trading, vehicle, garaging, coverage, limit, deductible,
#   producer, agency, agent, broker
# Also stop on: max 8 value tokens; end of page words.

# Charset for each value token (after light punctuation trim of leading ':'):
#   must match r"^[A-Za-z0-9][A-Za-z0-9.,'\-&/]*$"
#   Legal-entity suffixes (LLC, Inc., Co., Corp., Ltd.) allowed as value tokens
#   Reject tokens that are pure digits of length >= 5 (zip-like) as stop (do not include).

def extract_carrier_name_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored multi-token extraction from page word regions.

    After a label match, consume contiguous following word tokens until a stop
    token, max 8 tokens, or end of words. Join with single spaces to form value.
    Single-line / contiguous reading-order only — no logo/header bare-name
    heuristics, no vertical stack reconstruction.
    evidence_refs: 'page=<n>;word=<reading_order>' covering label + all value words
    (geometry only, never text)."""

def normalize_carrier_name(value: str) -> str:
    """Mirror canonical_field_value string semantics (D-M07G-5):
    re.sub(r'\\s+', ' ', str(value or '')).strip().casefold()
    Alignment with canonical_field_value('carrier_name', ...) is test-asserted.
    Do NOT call utils.naic_utils._normalize_carrier_name."""

def validate_carrier_name_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff normalized length in [2, 120] and raw joined value non-empty.
    reason_code in {
      'parseable_name',
      'empty_value',
      'too_short',
      'too_long',
      'implausible_charset',
    }"""

def resolve_carrier_name(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalize_carrier_name.
    One distinct value  -> selected, reason 'single_normalized_value'
    Multiple distinct   -> selected=None, reason 'conflicting_candidates'
    Zero valid          -> selected=None, reason 'no_valid_candidates'"""
```

```python
# core/application/carrier_name_shadow.py
CARRIER_NAME_SHADOW_FAILED = "carrier_name_shadow_failed"

@dataclass(frozen=True)
class CarrierNameShadowOutcome:
    # identical field set to InsuredNameShadowOutcome / ExpirationDateShadowOutcome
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

def observe_carrier_name_shadow(
    file_bytes: bytes,
    baseline_data: Mapping[str, Any] | None,
    *,
    compare: bool,
    process: Callable[[SourceDocumentInput], DocumentRepresentation] = process_document_core,
    emit: Callable[..., object] = log_event,
) -> CarrierNameShadowOutcome:
    """Fully contained like observe_insured_name_shadow. Baseline read path:
    baseline_data['policy']['carrier_name']. match_exact = raw strings equal;
    match_normalized = normalize_carrier_name() values equal.
    Emits event 'carrier_name_shadow_observed' with the fixed M06a/M07a/M07c/M07e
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
                 carrier_name_shadow_runner=observe_carrier_name_shadow): ...

    # in process_pdf, inside candidate_generation_mode == "shadow",
    # AFTER the insured-name call, in its OWN try/except (D-M07G-2):
    #     try:
    #         self._carrier_name_shadow_runner(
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
- `CANDIDATE_PERSISTENCE_SPECS` remains four-field (through insured_name). **M07h** (separate packet) adds carrier_name persistence.

## Feature flags and authority

- **No new flags (D-M07G-2).** `CANDIDATE_GENERATION_MODE=shadow` now runs five field shadows; `SHADOW_FIELD_COMPARISON_MODE` gates baseline comparison for all five.
- Defaults unchanged: disabled → behavior bit-identical to tip `a4d9aa0` four-field set.
- Behavior change for operators already running `CANDIDATE_GENERATION_MODE=shadow`: one additional value-free telemetry event and one additional local parse per document.
- Disabled behavior: no field runners invoked.
- Shadow behavior: telemetry only; baseline tuple returned unchanged even if any shadow raises.
- Promotion not included: no authority flag exists or is added; auto-accept remains impossible.
- `new_runtime_authority`: disabled / not present; Gemini remains baseline.
- `CANDIDATE_PERSISTENCE_MODE`: unchanged in this shadow-only slice.

## Security

- Even though `carrier_name` is not in `SENSITIVE_KEYS`, treat shadow telemetry as value-free (M07c/M07e allowlist discipline).
- No carrier values, matched text, normalized values, baseline values, snippets, or document bytes in telemetry, logs, or exceptions — fixed metadata allowlist identical in shape to `insured_name_shadow._emit_outcome`.
- Evidence refs carry page number + reading order only, never region text.
- Tests must assert allowlist key-by-key and assert absence of fixture carrier substrings in emitted metadata.
- Do not add `carrier_name` to `SENSITIVE_KEYS` in this slice (persistence PII rules apply at M07h if needed).
- No new secrets, no provider calls, no raw payload retention, no authorization surface change.

## Cost/latency

- Zero provider calls, zero tokens, `estimated_cost_usd = 0.0` recorded per event.
- One additional local PyMuPDF parse per shadowed document (extends D-M07E-4): with all shadows enabled the document is parsed locally up to **six** times (M04 + five field shadows). Accepted, bounded, local-only, measured via per-event `duration_ms`. Representation sharing across field shadows remains an M08 planner concern.

## Telemetry

One event `carrier_name_shadow_observed` per shadowed extraction, recording: mode/stage (`shadow`), extractor name/version, configuration fingerprint, processor name/version, duration_ms, provider_call_count (0), retry_count (0), token_count (0), estimated_cost_usd (0.0), candidate/valid/distinct/evidence counts, resolution status + reason code, field-comparison outcome, failure code on failure. Nothing else — especially no carrier name strings.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success | unit, synthetic in-memory representation | `Carrier: Progressive` → 1 candidate `Progressive` with evidence refs; resolution `single_normalized_value`; comparison `match_exact` when baseline identical |
| Multi-token + suffix | unit | `Insurance Company: United Financial Casualty Company` → multi-token value ≤8 tokens including legal suffixes |
| Label variants | unit | `Carrier Name`, `Insurance Carrier`, `Insurer`, `Insurance Company` (+ compacted) each extract |
| Normalized match | unit | candidate `GEICO` vs baseline `geico` → `match_normalized` |
| Normalization alignment | unit | `normalize_carrier_name` agrees with `canonical_field_value("carrier_name", ...)` across spaced, cased, empty fixtures (D-M07G-5); disagrees with naic_utils semantics intentionally |
| Underwriter exclusion | unit | `Underwritten by: United Financial Casualty Company` → 0 carrier candidates (not a carrier label) |
| Stop at underwriter/NAIC | unit | `Carrier: Progressive Underwriter …` / `Carrier: GEICO NAIC 12345` → value stops before underwriter/naic |
| Empty/missing / logo-only | unit | no label (bare header brand text without label) → 0 candidates; resolution `no_valid_candidates`; comparison `candidate_missing` / `both_missing` |
| Bare company rejection | unit | bare `Company: Foo` without `Insurance` → 0 candidates (D-M07G-6) |
| Invalid / too short | unit | label with empty/whitespace value → no valid candidate; single-letter token → `too_short` |
| Max tokens | unit | >8 value tokens truncated at 8; still validates if length OK |
| Duplicate/idempotent | unit | same bytes twice → identical outcomes; same carrier on two pages → one distinct normalized value |
| Conflict | unit | two different valid carriers → `conflicting_candidates` |
| Feature flag disabled | unit | `candidate_generation_mode="disabled"` → no field runners; comparison disabled → `field_comparison == "disabled"` |
| Five-shadow independence | unit | `candidate_generation_mode="shadow"` → all five runners called once each; any one raising does not prevent the others nor alter the baseline tuple |
| Provider failure | unit | baseline error tuple → no field shadows invoked |
| Tenant mismatch | assertion | shadow takes no session / no ORM/SQL |
| Baseline unchanged | unit | shadow raising/failing → identical baseline tuple object; prior field suites still pass aside from documented multi-runner evolution |
| Evidence integrity | unit | every candidate's refs resolve to real word regions; no telemetry key/value contains fixture carrier text |
| Value-free allowlist | unit | emitted metadata keys ⊆ fixed allowlist; fixture strings absent from metadata values |
| Persistence untouched | assertion / diff | `candidate_persistence.py` and `tests/test_candidate_persistence.py` unchanged |
| Migration | n/a | none |

## Verification commands

```text
pytest tests/test_carrier_name_shadow.py -v
pytest tests/test_effective_date_shadow.py tests/test_expiration_date_shadow.py tests/test_policy_number_shadow.py tests/test_insured_name_shadow.py -v
pytest tests/test_document_core_shadow.py -v
pytest tests/test_candidate_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

Live accuracy intentionally skipped: no provider behavior changes. No migration commands: no schema change.

## Acceptance criteria

Packet-specific:

- [ ] Worker base is `extract/07f-insured-name-persistence` @ `a4d9aa0` (or later tip that still contains M07e+M07f); milestone branch `extract/07g-carrier-name-shadow`; no NEP-only cut.
- [ ] `CANDIDATE_GENERATION_MODE=disabled` is bit-identical to tip four-field behavior and tested; no new flags introduced.
- [ ] Extractor/normalizer/validator/resolver are pure functions over M02 contracts; competing candidates preserved through resolution.
- [ ] Field path is `policy.carrier_name`; baseline read is `data["policy"]["carrier_name"]`.
- [ ] Multi-token capture respects max-8 + stop-token rules; underwriter/underwritten labels produce zero carrier candidates; bare `company` is not a label; logo/header without labels → `candidate_missing` (tested).
- [ ] `normalize_carrier_name` alignment with `canonical_field_value("carrier_name", ...)` is test-asserted; `modules/extraction` gains no `core/application` import; `naic_utils` / `carrier_name_from_early_text` unused.
- [ ] Every candidate carries ≥1 in-memory evidence ref resolving to a word region.
- [ ] Exactly one allowlisted `carrier_name_shadow_observed` event per shadowed run; no value/text leakage (tested).
- [ ] Field-shadow containment is independent for **five** runners (tested).
- [ ] `candidate_persistence.py` and save-time persistence unchanged (four-field spec).

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet.
- [ ] Rollback steps above are still accurate after the change.

## Stop conditions

Stop and report when:

- the repository contradicts this packet (e.g. a carrier_name extractor already exists, or base tip lacks M07e/M07f);
- any change would require persistence, new flags, config threading, or editing an existing migration;
- authority or canonical save behavior would change;
- telemetry cannot be made value-free without losing the comparison signal;
- scope pressure adds `underwriter_name`, NAIC/form/VIN, logo heuristics, routing/hints matcher, naic_utils normalization, a shared name abstraction, or persistence;
- the deterministic suite fails for unrelated reasons (report; do not repair unrelated tests).

## Rollback

- Runtime: set `CANDIDATE_GENERATION_MODE=disabled` (disables all field shadows) or `SHADOW_FIELD_COMPARISON_MODE=disabled` (comparison only). Immediate; env change only.
- Code: revert the milestone branch commits; no schema or data cleanup exists by construction. Reverting restores the four-field shadow set on the held stack.
- Baseline: untouched throughout.
- Data: none for shadow-only slice.

## Decision Log (ADR-level, proposed for approval)

- **D-M07G-1 — M07g is `policy.carrier_name` in-memory shadow only, mirroring M07e; save-time persistence for this field is deferred to M07h.** Proven shadow→persist pairing; one field per slice. Program wording “carrier/underwriter” is split: underwriter is a later pair (M07i shadow / M07j persist).
- **D-M07G-2 — Reuse `CANDIDATE_GENERATION_MODE` and `SHADOW_FIELD_COMPARISON_MODE`; when generation is `shadow`, all five field shadows run, each in its own containment boundary.** No new flags. Accepted consequence: operators already in shadow mode gain one extra value-free event and one extra local parse per document.
- **D-M07G-3 — Canonical field identifier is the dotted path `policy.carrier_name`**, extending D-M07-3 / D-M07E-3. Baseline JSON key under `data["policy"]` remains the comparison read path only.
- **D-M07G-4 — Independent module pair mirroring M07e; no multi-field orchestrator, no shared name-extractor abstraction, and no shared-representation cache in this slice.** Accepted cost: up to six local parses with all shadows on, measured via `duration_ms`. Representation sharing is an M08 planner concern.
- **D-M07G-5 — `normalize_carrier_name` reimplements `canonical_field_value` string semantics (whitespace-collapse + strip + casefold) inside `modules/extraction`, with a test asserting agreement with `canonical_field_value("carrier_name", ...)`.** Do not use `utils.naic_utils._normalize_carrier_name`. Preserves modules→application dependency direction.
- **D-M07G-6 — Conservative extraction: labels `carrier` / `carrier name` / `insurance carrier` / `insurer` / `insurance company` (+ compacted forms); multi-token value span with max 8 tokens; stop before underwriter/underwritten/naic/policy/date/insured/form/vin/address tokens; bare `company` is not a label; logo/header without labels is out of scope (`candidate_missing`).** Contiguous reading-order only.
- **D-M07G-7 — New value-free telemetry event `carrier_name_shadow_observed`** with the identical fixed allowlist shape as M07e; carrier strings never emitted even though not in `SENSITIVE_KEYS`.
- **D-M07G-8 — Explicitly exclude `underwriter_name` and underwriter labels (`underwriter`, `underwritten by`).** Brand-vs-legal intentional mismatches vs Gemini are acceptable shadow measurement until M07i.
- **D-M07G-9 — Explicitly exclude routing/hints substring matcher (`carrier_name_from_early_text` / `carrier_hints.json`) and NAIC/form/VIN/business_name, M01, M08, and authority promotion.** Natural follow-ons: M07h carrier persistence → M07i underwriter shadow → M07j underwriter persistence → NAIC → form → VIN (each shadow then persist).
- **D-M07G-10 — Worker base branch is the held stack tip `extract/07f-insured-name-persistence` @ `a4d9aa0`, not NEP-only.** Same stacking precedent as M07f on M07e. Human merge sequencing of M07e→M07f→M07g remains outside Worker scope.

## Known risks

- **R1 (medium):** Conservative label-only rules miss logo/header-only carrier layouts → `candidate_missing` telemetry; measurement, not a defect to chase in this slice.
- **R2 (medium):** Gemini brand/legal split may increase intentional `mismatch` vs a deterministic legal-looking span under a carrier label until underwriter slice exists — acceptable for shadow measurement.
- **R3 (low):** Sixth local parse when all shadows are enabled (D-M07G-4) — bounded, local, measured.
- **R4 (low):** Operators already running `CANDIDATE_GENERATION_MODE=shadow` see new event volume immediately on deploy (D-M07G-2); confirm acceptable at approval.
- **R5 (medium):** Held-stack merge sequencing — M07g inherits M07e HOLD; NEP-only cut would break stack coherence (mitigated by D-M07G-10).

## Documentation contradictions (out of packet scope)

- `docs/architecture/nep_architecture_alignment.md` Phase 3 row still says “M05–M07d shipped” while M07e/M07f exist only on stacked branch — **docs-hygiene follow-on**.
- `docs/execplans/README.md` M07f row may lag ExecPlan completion status — Worker may refresh M07g index row only; do not broaden into unrelated README cleanup unless touching the M07g row.
- Deviation-record stale M07d line — still a separate docs-hygiene follow-on.

## Done definition (before Tester/Reviewer)

- Focused tests + deterministic suite (ignore accuracy + e2e) green with observed output
- Docs/ExecPlan/README/EXTRACTION/.env.example comment updated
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
12. Next bounded task → **M07h `policy.carrier_name` persistence via `CANDIDATE_PERSISTENCE_SPECS` append (mirror M07f)**

## Follow-on packets (not authorized here)

1. **M07h** — carrier_name candidate persistence (shadow save-time)
2. **M07i** — underwriter_name in-memory shadow
3. **M07j** — underwriter_name persistence
4. Further M07 scalars — NAIC → form → VIN (each shadow then persist)
5. **M01** — evaluation baseline protocol
6. **M08+** — planner/registry/shared parse cache as roadmap allows
7. Optional docs-hygiene — alignment Phase 3 row / deviation-record stale lines
8. Human merge sequencing — M07e then M07f (then M07g) onto `new-extraction-pipeline`

---

**APPROVAL GATE (mandatory):** This packet is plan-only. Parent must present it for explicit user choice (`Approve packet` / `Request changes` / `Block`) and record approval before any Worker spawn. Implementation is **not** authorized by this planner output.