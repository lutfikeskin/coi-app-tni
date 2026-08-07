# Task Packet — M07e Insured-Name Shadow

Status: **APPROVED — implementation authorized (2026-08-07).** Rebase milestone branch from current `new-extraction-pipeline` tip (planning tip `18068d1`).

## Task identity

- Milestone: M07 — Scalar extractors (slice E; one field per slice per AGENTS.md M07)
- Task: Deterministic in-memory `policy.insured_name` extractor + validator + resolver over the M04 `DocumentRepresentation`, executed as a fourth post-baseline shadow under the existing `CANDIDATE_GENERATION_MODE` flag, with value-free match/mismatch telemetry against the Gemini baseline value. No persistence of any kind.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `18068d1` at planning; includes M07a–M07d + cleanup COMPLETE)
- Milestone branch: `extract/07e-insured-name-shadow`
- Authority effect: `shadow` (telemetry-only; baseline output byte-identical)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- **Status: APPROVED — Worker authorized for this exact packet only (2026-08-07).**

## Approval gate

- **Approved by:** user (chat: "Approve")
- **Approved at:** 2026-08-07
- **Approval evidence:** explicit Approve after plan workflow `wfr_cf97afdb`
- **Implementation authorized:** yes — `extract/07e-insured-name-shadow` only; no merge/authority promotion from Worker

## Required reading

1. `AGENTS.md` — Milestone 7 (scalar extractors), feature flags, confidence/review, security sections
2. Accepted ADR: none new; D-M07-1 through D-M07C-9 and M07d persistence conventions apply and are extended below as D-M07E-*
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07e_insured_name_shadow.md` (created by Worker during this milestone)
4. Clone templates:
   - `.agent/task_packets/m07c_expiration_date_shadow.md`
   - `modules/extraction/expiration_date_candidates.py`
   - `core/application/expiration_date_shadow.py`
   - `tests/test_expiration_date_shadow.py`
   - `tests/test_effective_date_shadow.py` (multi-runner independence ~408–498)
5. Explorer handoff: `M07e-explorer-001` (NEP tip `18068d1`; recommend shadow-only; persistence → M07f)
6. Relevant implementation files:
   - `core/extraction_service.py` (post-baseline hooks; gains one injectable runner)
   - `core/application/extraction_corrections.py` (`canonical_field_value` — string path: whitespace-collapse + strip + casefold)
   - `modules/extraction/extraction_response.py` / `prompts.py` (baseline `data["policy"]["insured_name"]`; DBA → `business_name` split is Gemini semantics, out of M07e persistence)
   - `core/telemetry.py` (`insured_name` in `SENSITIVE_KEYS`)
   - `core/application/candidate_persistence.py` — **out of scope; must not gain insured_name until M07f**
7. Database/security docs: `docs/SECURITY.md` (telemetry PII rules)

## Verified current behavior

- Entry point: `ExtractionService.process_pdf` → baseline `modules/extraction/pipeline.process_pdf` returning `(data, usage_metadata, error)`.
- Baseline field: `data["policy"]["insured_name"]` (`extraction_response.py`); Gemini prompt requests named insured exactly as printed (`prompts.py`).
- Existing shadows under `candidate_generation_mode == "shadow"`: policy_number, effective_date, expiration_date — each in its own try/except (`core/extraction_service.py:77–106`).
- Existing flags: `DOCUMENT_CORE_MODE`, `CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE`, `DOCUMENT_CORE_PERSISTENCE_MODE`, `CANDIDATE_PERSISTENCE_MODE` — all `disabled|shadow`, default disabled.
- M07d save-time persistence iterates `CANDIDATE_PERSISTENCE_SPECS` for three fields only; insured_name is not in that tuple.
- String comparison for corrections uses `canonical_field_value` → `re.sub(r"\s+", " ", value).strip().casefold()` for non-date strings.
- No insured_name / named_insured candidate extractor exists.
- `insured_name` is classified sensitive telemetry (`SENSITIVE_KEYS`).

## Objective

> After a successful Gemini baseline run, when `CANDIDATE_GENERATION_MODE=shadow`, the system additionally produces zero or more in-memory `policy.insured_name` `FieldCandidate`s with in-memory word-region evidence references, validates and resolves them, optionally compares the resolution to the baseline value under `SHADOW_FIELD_COMPARISON_MODE`, and emits exactly one allowlisted `insured_name_shadow_observed` telemetry event — while the returned baseline tuple, canonical save behavior, the three existing field shadows, and all persistence remain byte-identical in every flag state and failure mode.

## Implementation steps (for Luna Worker)

1. Confirm branch base: create/checkout `extract/07e-insured-name-shadow` from latest `new-extraction-pipeline` (expect tip `18068d1` or later containing M07d). Abort if an `insured_name_candidates` / `insured_name_shadow` module already exists.
2. Create `modules/extraction/insured_name_candidates.py` cloning the structure of `expiration_date_candidates.py`, but implementing the **multi-token** value capture rules in Expected interfaces / D-M07E-6 (not single-token date parse).
3. Create `core/application/insured_name_shadow.py` cloning `expiration_date_shadow.py`: `observe_insured_name_shadow`, `InsuredNameShadowOutcome`, event `insured_name_shadow_observed`, baseline read `baseline_data["policy"]["insured_name"]`, identical metadata allowlist shape, **no values/text**.
4. Wire `core/extraction_service.py`: import + constructor param `insured_name_shadow_runner=observe_insured_name_shadow`; inside existing `candidate_generation_mode == "shadow"` gate, after expiration-date call, add a **fourth** independent try/except calling the runner with `compare=self.shadow_field_comparison_mode == "shadow"`.
5. Add `tests/test_insured_name_shadow.py` cloned from `tests/test_expiration_date_shadow.py`, adapted for name fixtures, stop-token behavior, DBA stop, bare-label rejection, normalization alignment with `canonical_field_value("insured_name", ...)`, and allowlist/PII assertions.
6. Evolve **only** the multi-runner independence tests in `tests/test_effective_date_shadow.py` from 3 → 4 field shadows (same precedent as M07c 2→3). No other M06/M07a–d test edits.
7. Docs: create ExecPlan `docs/execplans/insurance_document_intelligence_m07e_insured_name_shadow.md`; index row in `docs/execplans/README.md`; extend `docs/EXTRACTION.md` §Field candidate shadow skeletons with fourth field; `.env.example` comment-only that `CANDIDATE_GENERATION_MODE` gates four field shadows; persist this packet at `.agent/task_packets/m07e_insured_name_shadow.md`.
8. Run verification commands; fill Worker handoff; do not open PR/merge; do not start M07f.

## Scope

Allowed files/modules:

- `modules/extraction/insured_name_candidates.py` — NEW
- `core/application/insured_name_shadow.py` — NEW
- `core/extraction_service.py` — add `insured_name_shadow_runner` + fourth contained call
- `tests/test_insured_name_shadow.py` — NEW
- `tests/test_effective_date_shadow.py` — ONE permitted evolution: multi-runner independence 3→4
- `docs/EXTRACTION.md` — fourth shadow skeleton bullet
- `docs/execplans/insurance_document_intelligence_m07e_insured_name_shadow.md` + `docs/execplans/README.md` index row
- `.agent/task_packets/m07e_insured_name_shadow.md` (this packet)
- `.env.example` — comment-only clarification (no new variables)

Expected additions or changes: exactly the interfaces specified below; nothing else.

**Explicit zero-diff (do not modify):**

- `core/application/candidate_persistence.py`
- `core/application/extraction_jobs.py`
- `core/application/policy_number_shadow.py`
- `core/application/effective_date_shadow.py`
- `core/application/expiration_date_shadow.py`
- `modules/extraction/policy_number_candidates.py`
- `modules/extraction/effective_date_candidates.py`
- `modules/extraction/expiration_date_candidates.py`
- `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`
- any Alembic migration
- `docs/architecture/insurance_document_intelligence_nep_deviation_record.md` (stale M07d status is a separate docs-hygiene follow-on)

## Non-goals

Do not:

- persist insured_name candidates, evidence, regions, pages, or component runs (**M07f** appends `CANDIDATE_PERSISTENCE_SPECS`);
- extract or shadow `business_name`, `carrier_name`/`underwriter`, `naic_number`, `form_number`, or `vin`;
- reconstruct stacked/multi-line named-insured blocks that are not contiguous in reading-order word tokens after the label;
- add new feature flags or new `RuntimeSettings` fields;
- introduce a multi-field candidate orchestrator, planner, registry, shared name-extractor abstraction, or shared-representation cache (M08);
- modify other field shadow modules, their telemetry, or M06/M07 persistence tests beyond the one documented multi-runner evolution;
- log or emit name values, matched text, normalized values, or baseline values anywhere;
- use `duplicate_detection._normalize_name` (strips non-alphanumeric) — align with `canonical_field_value` only;
- add OCR, provider calls, retries, caching, or escalation;
- change canonical save behavior;
- remove the current Gemini baseline;
- promote new-runtime authority;
- plan or implement M08 / M01.

## Architecture invariants

- Provider outputs map into provider-neutral contracts — the shadow consumes only `DocumentRepresentation` and M02 candidate types.
- Missing evidence does not become invented data — no label match or no valid name span means zero candidates, never a null-value candidate.
- New behavior is inert when `CANDIDATE_GENERATION_MODE=disabled`; that state remains bit-identical to NEP tip `18068d1`.
- Previous extraction and policy history remain immutable — nothing is written.
- No external calls; no DB transaction interaction (the shadow takes no session).
- Tenant boundaries: not applicable — no persistence (asserted by test).
- Old Alembic revisions are immutable — no migration in this milestone.
- `modules/extraction/` must not import from `core/application/` (dependency direction); normalization is reimplemented, not imported from `extraction_corrections` (D-M07E-5).

## Expected interfaces

```python
# modules/extraction/insured_name_candidates.py
INSURED_NAME_FIELD = "policy.insured_name"            # D-M07E-3; NOT named_insured
INSURED_NAME_EXTRACTOR_NAME = "insured_name_label_extractor"
INSURED_NAME_EXTRACTOR_VERSION = "1.0.0"
CONFIGURATION_FINGERPRINT: str  # sha256 of versioned label/stop/max-token config string

# Labels (case-insensitive token windows + compacted single-token forms):
#   ('named', 'insured'), ('insured', 'name')
#   compacted: 'namedinsured', 'insuredname'
# Bare 'insured' alone is NOT a label (D-M07E-6).

# Stop tokens (normalized label-token form) that end the value span BEFORE inclusion:
#   address, city, state, zip, street, mailing, mail,
#   policy, effective, expiration, exp, carrier, underwriter, naic, form, premium,
#   dba, trading,  # "DBA" / "trading as" — leave business_name to Gemini; do not capture
#   vehicle, garaging, coverage, limit, deductible, insured  # trailing 'insured' after value unlikely; still stop
# Also stop on: max 8 value tokens; end of page words.

# Charset for each value token (after light punctuation trim of leading ':'):
#   must match r"^[A-Za-z0-9][A-Za-z0-9.,'\-&/]*$" OR common suffix tokens like "LLC"/"Inc."
#   Reject tokens that are pure digits of length >= 5 (zip-like) as stop (do not include).

def extract_insured_name_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored multi-token extraction from page word regions.

    After a label match, consume contiguous following word tokens until a stop
    token, max 8 tokens, or end of words. Join with single spaces to form value.
    Single-line / contiguous reading-order only — no vertical stack reconstruction.
    evidence_refs: 'page=<n>;word=<reading_order>' covering label + all value words
    (geometry only, never text)."""

def normalize_insured_name(value: str) -> str:
    """Mirror canonical_field_value string semantics (D-M07E-5):
    re.sub(r'\\s+', ' ', str(value or '')).strip().casefold()
    Alignment with canonical_field_value('insured_name', ...) is test-asserted."""

def validate_insured_name_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff normalized length in [2, 120] and raw joined value non-empty.
    reason_code in {
      'parseable_name',
      'empty_value',
      'too_short',
      'too_long',
      'implausible_charset',  # if joined value fails charset after join
    }"""

def resolve_insured_name(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalize_insured_name.
    One distinct value  -> selected, reason 'single_normalized_value'
    Multiple distinct   -> selected=None, reason 'conflicting_candidates'
    Zero valid          -> selected=None, reason 'no_valid_candidates'"""
```

```python
# core/application/insured_name_shadow.py
INSURED_NAME_SHADOW_FAILED = "insured_name_shadow_failed"

@dataclass(frozen=True)
class InsuredNameShadowOutcome:
    # identical field set to ExpirationDateShadowOutcome / EffectiveDateShadowOutcome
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

def observe_insured_name_shadow(
    file_bytes: bytes,
    baseline_data: Mapping[str, Any] | None,
    *,
    compare: bool,
    process: Callable[[SourceDocumentInput], DocumentRepresentation] = process_document_core,
    emit: Callable[..., object] = log_event,
) -> InsuredNameShadowOutcome:
    """Fully contained like observe_expiration_date_shadow. Baseline read path:
    baseline_data['policy']['insured_name']. match_exact = raw strings equal;
    match_normalized = normalize_insured_name() values equal.
    Emits event 'insured_name_shadow_observed' with the fixed M06a/M07a/M07c
    metadata allowlist. No values, no text, no evidence text. PII-critical."""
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
                 insured_name_shadow_runner=observe_insured_name_shadow): ...

    # in process_pdf, inside candidate_generation_mode == "shadow",
    # AFTER the expiration-date call, in its OWN try/except (D-M07E-2):
    #     try:
    #         self._insured_name_shadow_runner(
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
- `CANDIDATE_PERSISTENCE_SPECS` remains three-field. **M07f** (separate packet) adds insured_name persistence.

## Feature flags and authority

- **No new flags (D-M07E-2).** `CANDIDATE_GENERATION_MODE=shadow` now runs four field shadows; `SHADOW_FIELD_COMPARISON_MODE` gates baseline comparison for all four.
- Defaults unchanged: disabled → behavior bit-identical to NEP tip `18068d1`.
- Behavior change for operators already running `CANDIDATE_GENERATION_MODE=shadow`: one additional value-free telemetry event and one additional local parse per document.
- Disabled behavior: no field runners invoked.
- Shadow behavior: telemetry only; baseline tuple returned unchanged even if any shadow raises.
- Promotion not included: no authority flag exists or is added; auto-accept remains impossible.
- `new_runtime_authority`: disabled / not present; Gemini remains baseline.

## Security

- `insured_name` is in `SENSITIVE_KEYS` — treat as PII-critical.
- No name values, matched text, normalized values, baseline values, snippets, or document bytes in telemetry, logs, or exceptions — fixed metadata allowlist identical in shape to `expiration_date_shadow._emit_outcome`.
- Evidence refs carry page number + reading order only, never region text.
- Tests must assert allowlist key-by-key and assert absence of fixture name substrings in emitted metadata.
- No new secrets, no provider calls, no raw payload retention, no authorization surface change.

## Cost/latency

- Zero provider calls, zero tokens, `estimated_cost_usd = 0.0` recorded per event.
- One additional local PyMuPDF parse per shadowed document (D-M07E-4): with all shadows enabled the document is parsed locally up to **five** times (M04 + four field shadows). Accepted, bounded, local-only, measured via per-event `duration_ms`. Representation sharing across field shadows remains an M08 planner concern.

## Telemetry

One event `insured_name_shadow_observed` per shadowed extraction, recording: mode/stage (`shadow`), extractor name/version, configuration fingerprint, processor name/version, duration_ms, provider_call_count (0), retry_count (0), token_count (0), estimated_cost_usd (0.0), candidate/valid/distinct/evidence counts, resolution status + reason code, field-comparison outcome, failure code on failure. Nothing else — especially no insured name strings.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success | unit, synthetic in-memory representation | `Named Insured: John Smith` → 1 candidate `John Smith` with evidence refs; resolution `single_normalized_value`; comparison `match_exact` when baseline identical |
| Multi-token + suffix | unit | `Insured Name: ACME TRUCKING LLC` → value includes `LLC` (≤8 tokens) |
| Normalized match | unit | candidate `John   Smith` vs baseline `john smith` → `match_normalized` |
| Normalization alignment | unit | `normalize_insured_name` agrees with `canonical_field_value("insured_name", ...)` across spaced, cased, empty, and punctuation fixtures (D-M07E-5) |
| DBA stop | unit | `Named Insured: John Smith DBA Smith Trucking` → candidate value `John Smith` only (stops before `DBA`); does not invent `business_name` |
| Stop at address | unit | `Named Insured: Jane Doe Address 123 Main` → `Jane Doe` |
| Empty/missing | unit | no label → 0 candidates; resolution `no_valid_candidates`; comparison `candidate_missing` / `both_missing` |
| Bare label rejection | unit | bare `insured` without `named`/`name` → 0 candidates (D-M07E-6) |
| Invalid / too short | unit | label with empty/whitespace value → no valid candidate; single-letter token → `too_short` |
| Max tokens | unit | >8 value tokens truncated at 8; still validates if length OK |
| Duplicate/idempotent | unit | same bytes twice → identical outcomes; same name on two pages → one distinct normalized value |
| Conflict | unit | two different valid names → `conflicting_candidates` |
| Feature flag disabled | unit | `candidate_generation_mode="disabled"` → no field runners; comparison disabled → `field_comparison == "disabled"` |
| Four-shadow independence | unit | `candidate_generation_mode="shadow"` → all four runners called once each; any one raising does not prevent the others nor alter the baseline tuple |
| Provider failure | unit | baseline error tuple → no field shadows invoked |
| Tenant mismatch | assertion | shadow takes no session / no ORM/SQL |
| Baseline unchanged | unit | shadow raising/failing → identical baseline tuple object; prior field suites still pass aside from documented multi-runner evolution |
| Evidence integrity | unit | every candidate's refs resolve to real word regions; no telemetry key/value contains fixture name text |
| PII allowlist | unit | emitted metadata keys ⊆ fixed allowlist; fixture strings absent from metadata values |
| Migration | n/a | none |

## Verification commands

```text
pytest tests/test_insured_name_shadow.py -v
pytest tests/test_effective_date_shadow.py tests/test_expiration_date_shadow.py tests/test_policy_number_shadow.py -v
pytest tests/test_document_core_shadow.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

Live accuracy intentionally skipped: no provider behavior changes. No migration commands: no schema change.

## Acceptance criteria

Packet-specific:

- [ ] `CANDIDATE_GENERATION_MODE=disabled` is bit-identical to tip behavior and tested; no new flags introduced.
- [ ] Extractor/normalizer/validator/resolver are pure functions over M02 contracts; competing candidates preserved through resolution.
- [ ] Field path is `policy.insured_name` (not `named_insured`); baseline read is `data["policy"]["insured_name"]`.
- [ ] Multi-token capture respects max-8 + stop-token rules; DBA/`trading` stops before inclusion; bare `insured` is not a label (tested).
- [ ] `normalize_insured_name` alignment with `canonical_field_value("insured_name", ...)` is test-asserted; `modules/extraction` gains no `core/application` import.
- [ ] Every candidate carries ≥1 in-memory evidence ref resolving to a word region.
- [ ] Exactly one allowlisted `insured_name_shadow_observed` event per shadowed run; no value/text/PII leakage (tested).
- [ ] Field-shadow containment is independent for **four** runners (tested).
- [ ] `candidate_persistence.py` and save-time persistence unchanged (three-field spec).

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet.
- [ ] Rollback steps above are still accurate after the change.

## Stop conditions

Stop and report when:

- the repository contradicts this packet (e.g. an insured_name extractor already exists);
- any change would require persistence, new flags, config threading, or editing an existing migration;
- authority or canonical save behavior would change;
- telemetry cannot be made value-free without losing the comparison signal;
- scope pressure adds `business_name`, carrier/NAIC/VIN, stacked-layout reconstruction, a shared name abstraction, or persistence;
- the deterministic suite fails for unrelated reasons (report; do not repair unrelated tests).

## Rollback

- Runtime: set `CANDIDATE_GENERATION_MODE=disabled` (disables all field shadows) or `SHADOW_FIELD_COMPARISON_MODE=disabled` (comparison only). Immediate; env change only.
- Code: revert the milestone branch commits; no schema or data cleanup exists by construction. Reverting restores the three-field shadow set.
- Baseline: untouched throughout.
- Data: none for shadow-only slice.

## Decision Log (ADR-level, proposed for approval)

- **D-M07E-1 — M07e is `policy.insured_name` in-memory shadow only, mirroring M07c; save-time persistence for this field is deferred to M07f.** Proven shadow→persist pairing; one field per slice.
- **D-M07E-2 — Reuse `CANDIDATE_GENERATION_MODE` and `SHADOW_FIELD_COMPARISON_MODE`; when generation is `shadow`, all four field shadows run, each in its own containment boundary.** No new flags. Accepted consequence: operators already in shadow mode gain one extra value-free event and one extra local parse per document.
- **D-M07E-3 — Canonical field identifier is the dotted path `policy.insured_name`**, extending D-M07-3. Program-roadmap wording “named insured” is terminology only; runtime identity is `insured_name`. Baseline JSON key under `data["policy"]` remains the comparison read path only.
- **D-M07E-4 — Independent module pair mirroring M07c; no multi-field orchestrator, no shared name-extractor abstraction, and no shared-representation cache in this slice.** Accepted cost: up to five local parses with all shadows on, measured via `duration_ms`. Representation sharing is an M08 planner concern.
- **D-M07E-5 — `normalize_insured_name` reimplements `canonical_field_value` string semantics (whitespace-collapse + strip + casefold) inside `modules/extraction`, with a test asserting agreement with `canonical_field_value("insured_name", ...)`.** Do not use `duplicate_detection._normalize_name`. Preserves modules→application dependency direction.
- **D-M07E-6 — Conservative extraction: labels `named insured` / `insured name` (+ compacted forms); multi-token value span with max 8 tokens; stop before address/policy/carrier/date/DBA/`trading` tokens; bare `insured` is not a label.** Contiguous reading-order only; stacked multi-line layouts are non-goals and surface as `candidate_missing`.
- **D-M07E-7 — New value-free telemetry event `insured_name_shadow_observed`** with the identical fixed allowlist shape as M07c; names are PII and never emitted.
- **D-M07E-8 — Explicitly exclude `business_name`.** DBA/`trading as` is a stop boundary for the insured_name span only; no second field extractor in this slice.
- **D-M07E-9 — Carrier, NAIC, form, VIN, M01, M08, and authority promotion are excluded.** Natural follow-ons: M07f persistence, then remaining M07 scalars per program roadmap, then M01, then M08+.

## Known risks

- **R1:** Conservative stop/max-token rules will miss stacked/multi-line named-insured layouts and unusual label phrasings → `candidate_missing` telemetry; measurement, not a defect to chase in this slice.
- **R2 (high):** PII leakage if any value reaches telemetry/logs — mitigated by allowlist tests and `SENSITIVE_KEYS` precedent.
- **R3:** Fifth local parse when all shadows are enabled (D-M07E-4) — bounded, local, measured.
- **R4:** Operators already running `CANDIDATE_GENERATION_MODE=shadow` see new event volume immediately on deploy (D-M07E-2); confirm acceptable at approval.
- **R5:** Gemini DBA split vs deterministic stop-at-DBA may increase intentional `mismatch` / partial-span cases vs baseline for `"X DBA Y"` documents — acceptable for shadow measurement.

## Documentation contradictions (out of packet scope)

- `docs/architecture/insurance_document_intelligence_nep_deviation_record.md` §5 still lists M07d as planned despite merge — **docs-hygiene follow-on**, not Worker scope for M07e.
- Program roadmap “named insured” vs code `insured_name` — pinned by D-M07E-3 in this packet’s Decision Log / ExecPlan.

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
12. Next bounded task → **M07f `policy.insured_name` persistence via `CANDIDATE_PERSISTENCE_SPECS` append (mirror M07d)**

## Follow-on packets (not authorized here)

1. **M07f** — insured_name candidate persistence (shadow save-time)
2. Further M07 scalars — carrier → NAIC → form → VIN (each shadow then persist)
3. **M01** — evaluation baseline protocol
4. **M08+** — planner/registry/shared parse cache as roadmap allows
5. Optional docs-hygiene — deviation-record M07d status stale line