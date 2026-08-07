# Task Packet — M07m Form-Number Shadow

Status: **APPROVED — implementation authorized (2026-08-08).** Standing approval: user “merge and continue… repeat until milestone 7 is over”.

## Task identity

- Milestone: M07 — Scalar extractors (slice M; one field per slice per AGENTS.md M07)
- Task: Deterministic in-memory `endorsement.endorsement_form_number` extractor + validator + resolver over the M04 `DocumentRepresentation`, executed as an **eighth** post-baseline shadow under the existing `CANDIDATE_GENERATION_MODE` flag, with value-free match/mismatch telemetry against the Gemini baseline value. No persistence of any kind.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch for Worker cut: `new-extraction-pipeline` tip `dbae41a` (post-M07l merge)
- Integration base (merge target later): `new-extraction-pipeline`
- Milestone branch: `extract/07m-form-number-shadow` (create from `new-extraction-pipeline` @ `dbae41a`)
- Authority effect: `shadow` (telemetry-only; baseline output byte-identical)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- **Status: APPROVED — implementation authorized (2026-08-08).**

## Approval gate

- **Approved by:** user (chat: standing approval — merge and continue until M07 complete)
- **Approved at:** 2026-08-08
- **Approval evidence:** plan workflow `wfr_ba7bd262`; parent standing approval for remaining M07 slices through VIN
- **Implementation authorized:** **yes** — Worker may cut `extract/07m-form-number-shadow` from NEP @ `dbae41a` and implement this packet only. Persistence (M07n), VIN (M07o/p), new flags, and authority promotion remain unauthorized.

## Required reading

1. `AGENTS.md` — Milestone 7 (scalar extractors), feature flags, security sections
2. Accepted ADR: none new; D-M07K-* (naic_number shadow) is the primary wiring precedent; decisions below are D-M07M-*
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07m_form_number_shadow.md` (created by Worker during this milestone)
4. Clone templates:
   - **Shadow wiring / telemetry / containment:** `.agent/task_packets/m07k_naic_shadow.md`, `modules/extraction/naic_number_candidates.py`, `core/application/naic_number_shadow.py`, `tests/test_naic_number_shadow.py`
   - **Label anchoring + identifier charset (not single-token-only value):** `modules/extraction/policy_number_candidates.py`
   - **Eighth-shadow service wiring / docs posture:** `core/extraction_service.py`, `tests/test_effective_date_shadow.py` (multi-runner 7→8)
5. Explorer handoff: `M07m-explorer-001` (NEP tip `dbae41a`; recommend `endorsement.endorsement_form_number`; persistence → M07n)
6. Domain semantics (reference only):
   - `modules/extraction/schemas.py` — `ENDORSEMENT_SCHEMA['properties']['endorsement_form_number']`
   - `modules/extraction/extraction_response.py` — `normalize_endorsement_result` → `data["endorsement"]["endorsement_form_number"]`
   - `modules/extraction/prompts.py` — example `CA 20 01`; routing hint `Form CA 99 10 03 06`
   - `tests/data/generic/ontology_golden.json` — `compliance.doc_endorsements[].form_id` (out of scope for comparison)
7. Relevant implementation files:
   - `core/extraction_service.py` (seven field shadows today; gains eighth injectable runner after naic)
   - `core/application/candidate_persistence.py` — **out of scope; must not gain form_number until M07n**
   - `core/telemetry.py` — **zero-diff; do not add form fields to `SENSITIVE_KEYS` in this slice**
8. Database/security docs: `docs/SECURITY.md` (value-free telemetry; allowlist discipline)

## Verified current behavior

- Entry point: `ExtractionService.process_pdf` → baseline `modules/extraction/pipeline.process_pdf` returning `(data, usage_metadata, error)`.
- Baseline form scalar: `data["endorsement"]["endorsement_form_number"]` on endorsement documents (via `normalize_endorsement_result`). **No** `policy.form_number` in schemas/normalizers.
- Nested declaration path `data["compliance"]["doc_endorsements"][i]["form_id"]` exists but is **out of scope** for M07m comparison.
- Existing shadows under `candidate_generation_mode == "shadow"`: policy_number, effective_date, expiration_date, insured_name, carrier_name, underwriter_name, naic_number — each in its own try/except (`core/extraction_service.py`).
- Existing flags: `DOCUMENT_CORE_MODE`, `CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE`, `DOCUMENT_CORE_PERSISTENCE_MODE`, `CANDIDATE_PERSISTENCE_MODE` — all `disabled|shadow`, default disabled. **No new flags.**
- M07l save-time persistence: `CANDIDATE_PERSISTENCE_SPECS` has seven entries through naic_number; no form entry.
- Name extractors treat `form` as a value STOP token; dedicated form-label extraction is net-new and non-overlapping.
- No `form_number_candidates` / `form_number_shadow` / `observe_form_number*` / `extract/07m-form-number-shadow` / M07m ExecPlan exists at tip `dbae41a`.
- Docs/`.env.example` currently describe seven field shadows; will be updated to eight in this slice.

## Objective

> After a successful Gemini baseline run, when `CANDIDATE_GENERATION_MODE=shadow`, the system additionally produces zero or more in-memory `endorsement.endorsement_form_number` `FieldCandidate`s with in-memory word-region evidence references, validates and resolves them, optionally compares the resolution to the baseline endorsement form-number value under `SHADOW_FIELD_COMPARISON_MODE`, and emits exactly one allowlisted `form_number_shadow_observed` telemetry event — while the returned baseline tuple, canonical save behavior, the seven existing field shadows, all persistence, and prior shadow modules remain byte-identical in every flag state and failure mode.

## Implementation steps (for Luna Worker)

1. Confirm branch base: create/checkout `extract/07m-form-number-shadow` from `new-extraction-pipeline` tip `dbae41a` (must include seven field shadows through naic + seven-field `CANDIDATE_PERSISTENCE_SPECS`). Abort if `form_number_candidates` / `form_number_shadow` already exist.
2. Persist this approved packet at `.agent/task_packets/m07m_form_number_shadow.md` (update Status/Approval gate only after recorded approval).
3. Create `modules/extraction/form_number_candidates.py` cloning `naic_number_candidates.py` / `policy_number_candidates.py` label-anchoring structure, implementing Expected interfaces / D-M07M-5 and D-M07M-6 (**bounded multi-token identifier span**, not NAIC single-token-only, not insured/carrier name stop heuristics).
4. Create `core/application/form_number_shadow.py` cloning `naic_number_shadow.py`: `observe_form_number_shadow`, `FormNumberShadowOutcome`, event `form_number_shadow_observed`, failure code `form_number_shadow_failed`, baseline read `baseline_data["endorsement"]["endorsement_form_number"]`, identical metadata allowlist shape, **no values/text**.
5. Wire `core/extraction_service.py`: import + constructor param `form_number_shadow_runner=observe_form_number_shadow`; inside existing `candidate_generation_mode == "shadow"` gate, **after** the naic-number call, add an **eighth** independent try/except calling the runner with `compare=self.shadow_field_comparison_mode == "shadow"`.
6. Add `tests/test_form_number_shadow.py` cloned primarily from `tests/test_naic_number_shadow.py` (extractor + shadow + service wiring), with form-ID fixtures (`Form`, `CA`, `20`, `01` / edition `CA 99 10 03 06`); assert allowlist/value-free telemetry; assert non-policy baseline read; assert compliance `form_id` is not read.
7. Evolve **only** the multi-runner independence tests in `tests/test_effective_date_shadow.py` from 7 → 8 field shadows: rename `test_extraction_service_shadows_all_seven_once_and_preserves_baseline_tuple` → `test_extraction_service_shadows_all_eight_once_and_preserves_baseline_tuple` and extend `test_field_shadow_failures_are_independent_and_baseline_preserved` with `form_number_shadow_runner`. No other M06/M07a–l test edits required; do not touch `tests/test_candidate_persistence.py`.
8. Docs: create ExecPlan `docs/execplans/insurance_document_intelligence_m07m_form_number_shadow.md`; index row in `docs/execplans/README.md`; extend `docs/EXTRACTION.md` §Field candidate shadow skeletons with eighth field; `.env.example` comment-only that `CANDIDATE_GENERATION_MODE` gates eight field shadows (persistence comment stays seven until M07n).
9. Run verification commands; fill Worker handoff; do not open PR/merge; do not start M07n / VIN / M08 / authority promotion.

## Scope

Allowed files/modules:

- `modules/extraction/form_number_candidates.py` — NEW
- `core/application/form_number_shadow.py` — NEW
- `core/extraction_service.py` — add `form_number_shadow_runner` + eighth contained call
- `tests/test_form_number_shadow.py` — NEW
- `tests/test_effective_date_shadow.py` — ONE permitted evolution: multi-runner independence 7→8 (rename seven→eight test)
- `docs/EXTRACTION.md` — eighth shadow skeleton bullet
- `docs/execplans/insurance_document_intelligence_m07m_form_number_shadow.md` + `docs/execplans/README.md` index row
- `.agent/task_packets/m07m_form_number_shadow.md` (this packet)
- `.env.example` — comment-only clarification for generation-mode shadow count (no new variables; do not claim eighth persistence field)

Expected additions or changes: exactly the interfaces specified below; nothing else.

**Explicit zero-diff (do not modify):**

- `core/application/candidate_persistence.py`
- `core/application/extraction_jobs.py`
- `core/application/naic_number_shadow.py`
- `core/application/underwriter_name_shadow.py`
- `core/application/carrier_name_shadow.py`
- `core/application/insured_name_shadow.py`
- `core/application/policy_number_shadow.py`
- `core/application/effective_date_shadow.py`
- `core/application/expiration_date_shadow.py`
- `modules/extraction/naic_number_candidates.py`
- `modules/extraction/underwriter_name_candidates.py`
- `modules/extraction/carrier_name_candidates.py`
- `modules/extraction/insured_name_candidates.py`
- `modules/extraction/policy_number_candidates.py`
- `modules/extraction/effective_date_candidates.py`
- `modules/extraction/expiration_date_candidates.py`
- `modules/extraction/document_routing.py`
- `modules/extraction/schemas.py` / `extraction_response.py` / `prompts.py`
- `core/telemetry.py`
- `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`
- `tests/test_candidate_persistence.py`
- `tests/test_naic_number_shadow.py` (must remain green without edits)
- any Alembic migration
- `docs/architecture/nep_architecture_alignment.md` / deviation-record / program roadmap (docs-hygiene follow-on)

## Non-goals

Do not:

- persist form-number candidates, evidence, regions, pages, or component runs (**M07n** appends `CANDIDATE_PERSISTENCE_SPECS`);
- invent `policy.form_number` or add it to baseline schemas/normalizers;
- compare or extract `compliance.doc_endorsements[].form_id` (declaration nested path) in this slice;
- extract or shadow `vin`, `business_name`, or change carrier/underwriter/insured/naic/policy_number extractors;
- clone insured/carrier/underwriter **name stop-token** heuristics for the value span;
- use `canonical_field_value` name/casefold path as the sole normalizer (form IDs use uppercase + whitespace collapse + identifier charset — D-M07M-5);
- add labels beyond the approved minimum (`form`, `form #`, `form no`, `form number` + compacted forms);
- invent unlabeled / table-embedded form IDs with no form label;
- add form fields to `SENSITIVE_KEYS` in this slice (value-free allowlist remains the control);
- add new feature flags or new `RuntimeSettings` fields;
- introduce a multi-field candidate orchestrator, planner, registry, shared digit-extractor abstraction, or shared-representation cache (M08);
- modify other field shadow modules, their telemetry, or M06/M07 persistence tests beyond the one documented multi-runner evolution;
- log or emit form-number values, matched text, normalized values, or baseline values anywhere;
- add OCR, provider calls, retries, caching, or escalation;
- change canonical save behavior;
- remove the current Gemini baseline;
- promote new-runtime authority;
- plan or implement M07n / VIN / M08 / M01;
- merge to NEP (human merge sequencing);
- “fix” stale program-roadmap / deviation-record inventories in this slice.

## Architecture invariants

- Provider outputs map into provider-neutral contracts — the shadow consumes only `DocumentRepresentation` and M02 candidate types.
- Missing evidence does not become invented data — no label match or no valid identifier span means zero candidates, never a null-value candidate.
- New behavior is inert when `CANDIDATE_GENERATION_MODE=disabled`; that state remains bit-identical to tip `dbae41a` seven-field shadow set.
- Previous extraction and policy history remain immutable — nothing is written.
- No external calls; no DB transaction interaction (the shadow takes no session).
- Tenant boundaries: not applicable — no persistence (asserted by test).
- Old Alembic revisions are immutable — no migration in this milestone.
- `modules/extraction/` must not import from `core/application/` (dependency / boundary).

## Expected interfaces

```python
# modules/extraction/form_number_candidates.py
FORM_NUMBER_FIELD = "endorsement.endorsement_form_number"   # D-M07M-3
FORM_NUMBER_EXTRACTOR_NAME = "form_number_label_extractor"
FORM_NUMBER_EXTRACTOR_VERSION = "1.0.0"
CONFIGURATION_FINGERPRINT: str  # sha256 of versioned label/span-config string

# Labels (case-insensitive token windows + compacted single-token forms) — D-M07M-6:
# Longer phrases first:
#   ('form', 'number')
#   ('form', 'no')
#   ('form', '#')
#   ('form',)
# Compacted single-token: 'formnumber', 'formno', 'form#', 'form'
#
# Explicitly NOT labels / out of scope:
#   endorsement title without 'form'
#   bare form IDs with no form label
#   'schedule', 'endorsement' alone, MCS-90 prose without a form label
#   compliance.doc_endorsements form_id nesting

# Value span after label (NOT name stop-heuristics) — D-M07M-6:
#   Take 1..MAX_VALUE_TOKENS contiguous reading-order word tokens where each cleaned
#   token matches identifier charset ^[A-Za-z0-9][A-Za-z0-9.\-/]*$
#   MAX_VALUE_TOKENS = 6  # covers "CA 99 10 03 06"
#   Stop at first non-matching token, page end, or max tokens.
#   Accept span if:
#     - len(tokens) >= 2, OR
#     - len(tokens) == 1 and token contains at least one letter AND one digit
#       (compacted forms like CA2001 / CA20-01)
#   Join accepted raw tokens with single spaces for candidate.value before normalize.
#   Edition digit pairs (e.g. 03 06) ARE included when they continue the identifier stream.
#   Do NOT use insured/carrier/underwriter _STOP_TOKENS lists.

def extract_form_number_candidates(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    """Conservative label-anchored identifier-span extraction from page word regions.

    evidence_refs: 'page=<n>;word=<reading_order>' covering label + all value words
    (geometry only)."""

def normalize_form_number(value: str) -> str:
    """D-M07M-5:
      text = str(value or '').strip()
      if text.upper() in {'', 'NULL', 'NONE', 'N/A', 'NA', 'NAN', '-'}: return ''
      text = re.sub(r'\\s+', ' ', text).strip().upper()
      # Reject if empty after collapse, or if any non-identifier char remains
      # outside spaces (allow A-Z 0-9 . / - and single spaces between parts).
      if not text: return ''
      if not re.fullmatch(r'[A-Z0-9][A-Z0-9.\\-/]*(?: [A-Z0-9][A-Z0-9.\\-/]*)*', text):
          return ''
      # Require either >=2 space-separated parts, or a single part with letter+digit.
      parts = text.split(' ')
      if len(parts) >= 2:
          return text
      if re.search(r'[A-Z]', parts[0]) and re.search(r'\\d', parts[0]):
          return text
      return ''"""

def validate_form_number_candidate(candidate: FieldCandidate) -> CandidateValidation:
    """valid iff normalize_form_number(raw) is non-empty.
    reason_code in {
      'parseable_form_number',  # valid normalized identifier
      'empty_value',            # empty / nullish after strip
      'invalid_characters',     # fails identifier / span rules
    }"""

def resolve_form_number_candidates(
    validations: tuple[CandidateValidation, ...],
) -> FieldResolution:
    """Dedupe valid candidates by normalize_form_number.
    One distinct value  -> selected, reason 'single_normalized_value'
    Multiple distinct   -> selected=None, reason 'conflicting_candidates'
    Zero valid          -> selected=None, reason 'no_valid_candidates'"""
```

```python
# core/application/form_number_shadow.py
FORM_NUMBER_SHADOW_FAILED = "form_number_shadow_failed"

@dataclass(frozen=True)
class FormNumberShadowOutcome:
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

def observe_form_number_shadow(
    file_bytes: bytes,
    baseline_data: Mapping[str, Any] | None,
    *,
    compare: bool,
    process: Callable[[SourceDocumentInput], DocumentRepresentation] = process_document_core,
    emit: Callable[..., object] = log_event,
) -> FormNumberShadowOutcome:
    """Fully contained like observe_naic_number_shadow. Baseline read path:
    baseline_data['endorsement']['endorsement_form_number']
    (NOT policy.*; NOT compliance.doc_endorsements).
    match_exact = raw strings equal;
    match_normalized = normalize_form_number() values equal (and both non-empty).
    Emits event 'form_number_shadow_observed' with the fixed M06a/M07k metadata allowlist.
    No values, no text, no evidence text."""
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
                 naic_number_shadow_runner=observe_naic_number_shadow,
                 form_number_shadow_runner=observe_form_number_shadow): ...

    # in process_pdf, inside candidate_generation_mode == "shadow",
    # AFTER the naic-number call, in its OWN try/except (D-M07M-2):
    #     try:
    #         self._form_number_shadow_runner(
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
- `CANDIDATE_PERSISTENCE_SPECS` remains seven-field (through naic_number). **M07n** (separate packet) adds form-number persistence.

## Feature flags and authority

- **No new flags (D-M07M-2).** `CANDIDATE_GENERATION_MODE=shadow` now runs eight field shadows; `SHADOW_FIELD_COMPARISON_MODE` gates baseline comparison for all eight.
- Defaults unchanged: disabled → behavior bit-identical to tip `dbae41a` seven-field set.
- Behavior change for operators already running `CANDIDATE_GENERATION_MODE=shadow`: one additional value-free telemetry event and one additional local parse per document.
- Disabled behavior: no field runners invoked.
- Shadow behavior: telemetry only; baseline tuple returned unchanged even if any shadow raises.
- Promotion not included: no authority flag exists or is added; auto-accept remains impossible.
- `new_runtime_authority`: disabled / not present; Gemini remains baseline.
- `CANDIDATE_PERSISTENCE_MODE`: unchanged in this shadow-only slice (still seven persisted fields when enabled).

## Security

- Treat shadow telemetry as value-free (M06a/M07k allowlist discipline) even if form fields are not in `SENSITIVE_KEYS`.
- No form-number values, matched text, normalized values, baseline values, snippets, or document bytes in telemetry, logs, or exceptions — fixed metadata allowlist identical in shape to `naic_number_shadow._emit_outcome`.
- Evidence refs carry page number + reading order only, never region text.
- Tests must assert allowlist key-by-key and assert absence of fixture form strings (e.g. `CA 20 01`, `CA2001`) in emitted metadata.
- Do not add form fields to `SENSITIVE_KEYS` in this slice.
- No new secrets, no provider calls, no raw payload retention, no authorization surface change.

## Cost/latency

- Zero provider calls, zero tokens, `estimated_cost_usd = 0.0` recorded per event.
- One additional local PyMuPDF parse per shadowed document: with all shadows enabled the document is parsed locally up to **nine** times (M04 + eight field shadows). Accepted, bounded, local-only, measured via per-event `duration_ms`. Representation sharing across field shadows remains an M08 planner concern.

## Telemetry

One event `form_number_shadow_observed` per shadowed extraction, recording: mode/stage (`shadow`), extractor name/version, configuration fingerprint, processor name/version, duration_ms, provider_call_count (0), retry_count (0), token_count (0), estimated_cost_usd (0.0), candidate/valid/distinct/evidence counts, resolution status + reason code, field-comparison outcome, failure code on failure. Nothing else — especially no form-number strings.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (Form CA 20 01) | unit, synthetic words | `Form` + `CA` `20` `01` → 1 candidate `CA 20 01`; resolution `single_normalized_value`; comparison `match_exact` when baseline identical |
| Success (Form number / Form # / Form no) | unit | each approved label phrase extracts the following identifier span |
| Edition suffix in | unit | `Form CA 99 10 03 06` → normalized `CA 99 10 03 06` (≤6 tokens) |
| Compacted labels / value | unit | `Form#CA2001` / compacted label forms extract when tokenized as in M06a; single-token letter+digit accepted |
| Normalized match | unit | candidate vs baseline differing only by case/extra spaces → `match_normalized` |
| Reject name-like span | unit | `Form Schedule of Forms` / non-identifier continuation stops; no selected name prose |
| Empty/missing | unit | no form label → 0 candidates; resolution `no_valid_candidates`; comparison `candidate_missing` / `both_missing` |
| Bare unlabeled ID | unit | page with only `CA 20 01` and no form label → 0 candidates |
| Non-endorsement baseline | unit | baseline with `policy` but no `endorsement` → `baseline_missing` when candidates resolve (or `both_missing` if none) |
| Compliance form_id ignored | unit | baseline with only `compliance.doc_endorsements[0].form_id` and no endorsement key → still `baseline_missing` (path not read) |
| Duplicate/idempotent | unit | same bytes twice → identical outcomes; same form on two pages → one distinct normalized value |
| Conflict | unit | two different valid form IDs → `conflicting_candidates` |
| Feature flag disabled | unit | `candidate_generation_mode="disabled"` → no field runners; comparison disabled → `field_comparison == "disabled"` |
| Eight-shadow independence | unit | `candidate_generation_mode="shadow"` → all eight runners called once each; any one raising does not prevent the others nor alter the baseline tuple |
| Provider failure | unit | baseline error tuple → no field shadows invoked |
| Tenant mismatch | assertion | shadow takes no session / no ORM/SQL |
| Baseline unchanged | unit | shadow raising/failing → identical baseline tuple object; prior field suites still pass aside from documented multi-runner evolution |
| Evidence integrity | unit | every candidate's refs resolve to real word regions; no telemetry key/value contains fixture form strings |
| Value-free allowlist | unit | emitted metadata keys ⊆ fixed allowlist; fixture strings absent from metadata values |
| Persistence untouched | assertion / diff | `candidate_persistence.py` and `tests/test_candidate_persistence.py` unchanged |
| Migration | n/a | none |

## Verification commands

```text
pytest tests/test_form_number_shadow.py -v
pytest tests/test_effective_date_shadow.py -v -k 'extraction_service_shadows_all or field_shadow_failures'
pytest tests/test_naic_number_shadow.py -v
pytest tests/test_candidate_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

Live accuracy intentionally skipped: no provider behavior changes. No migration commands: no schema change.

## Acceptance criteria

Packet-specific:

- [ ] Worker base is `new-extraction-pipeline` @ `dbae41a` (or later tip that still contains seven field shadows through naic); milestone branch `extract/07m-form-number-shadow`.
- [ ] `CANDIDATE_GENERATION_MODE=disabled` is bit-identical to tip seven-field behavior and tested; no new flags introduced.
- [ ] Extractor/normalizer/validator/resolver are pure functions over M02 contracts; competing candidates preserved through resolution.
- [ ] Field path is `endorsement.endorsement_form_number`; baseline read is `data["endorsement"]["endorsement_form_number"]` (not `policy.form_number`; not compliance `form_id`).
- [ ] Extraction is label-anchored 1–6 identifier-token span after approved form labels only; bare unlabeled IDs and name-stop heuristics produce zero / truncated non-name candidates as specified (tested).
- [ ] Edition suffixes within the 6-token budget are included; normalize uppercases and collapses whitespace (tested).
- [ ] Every candidate carries ≥1 in-memory evidence ref resolving to a word region.
- [ ] Exactly one allowlisted `form_number_shadow_observed` event per shadowed run; no value/text leakage (tested).
- [ ] Field-shadow containment is independent for **eight** runners (tested; seven→eight rename applied).
- [ ] `candidate_persistence.py` and save-time persistence unchanged (seven-field spec).

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet.
- [ ] Rollback steps above are still accurate after the change.

## Stop conditions

Stop and report when:

- the repository contradicts this packet (e.g. a form_number extractor already exists, or base tip lacks seven field shadows);
- any change would require persistence, new flags, config threading, editing an existing migration, inventing `policy.form_number`, or reading compliance `form_id`;
- authority or canonical save behavior would change;
- telemetry cannot be made value-free without losing the comparison signal;
- scope pressure adds VIN, name-stop cloning, dual-path baseline, persistence, or a shared digit abstraction;
- the deterministic suite fails for unrelated reasons (report; do not repair unrelated tests).

## Rollback

- Runtime: set `CANDIDATE_GENERATION_MODE=disabled` (disables all field shadows) or `SHADOW_FIELD_COMPARISON_MODE=disabled` (comparison only). Immediate; env change only.
- Code: revert the milestone branch commits; no schema or data cleanup exists by construction. Reverting restores the seven-field shadow set on NEP tip.
- Baseline: untouched throughout.
- Data: none for shadow-only slice.

## Decision Log (ADR-level, proposed for approval)

- **D-M07M-1 — M07m is `endorsement.endorsement_form_number` in-memory shadow only, mirroring M07k shadow pairing; save-time persistence for this field is deferred to M07n.** Proven shadow→persist pairing; one field per slice. Sequence after approval of this packet: M07m → M07n → VIN shadow/persist.
- **D-M07M-2 — Reuse `CANDIDATE_GENERATION_MODE` and `SHADOW_FIELD_COMPARISON_MODE`; when generation is `shadow`, all eight field shadows run, each in its own containment boundary.** No new flags. Accepted consequence: operators already in shadow mode gain one extra value-free event and one extra local parse per document.
- **D-M07M-3 — Canonical FieldCandidate `field_name` is the dotted path `endorsement.endorsement_form_number`.** Baseline JSON read path is `data["endorsement"]["endorsement_form_number"]`. Resolves user wording `policy.form_number` CONFLICT: that key does not exist; inventing it is out of scope for a shadow-only slice.
- **D-M07M-4 — Independent module pair mirroring M07k extraction + eighth-runner wiring; no multi-field orchestrator, no shared digit-extractor abstraction, and no shared-representation cache in this slice.** Accepted cost: up to nine local parses with all shadows on, measured via `duration_ms`. Representation sharing is an M08 planner concern.
- **D-M07M-5 — `normalize_form_number` uppercases, collapses whitespace, rejects nullish/empty, and accepts only identifier charset with either ≥2 parts or a single letter+digit compacted part.** Do **not** use name `canonical_field_value` as the sole path. Do **not** import utils helpers into `modules/extraction` for this.
- **D-M07M-6 — Conservative extraction: labels only `form` / `form #` / `form no` / `form number` (+ compacted); value is 1–6 contiguous identifier-charset tokens (edition digit pairs included when contiguous); bare unlabeled form IDs are out of scope (`candidate_missing`).** Not NAIC single-token-only; not insured/carrier multi-token name stop lists.
- **D-M07M-7 — New value-free telemetry event `form_number_shadow_observed`** with the identical fixed allowlist shape as M07k; form strings never emitted.
- **D-M07M-8 — Explicitly exclude `compliance.doc_endorsements[].form_id` comparison, `policy.form_number` invention, VIN, persistence (M07n), `SENSITIVE_KEYS` expansion, prior shadow module edits, M01, M08, and authority promotion.** Natural follow-ons: M07n form-number persistence → VIN shadow → VIN persist.
- **D-M07M-9 — Worker base branch is `new-extraction-pipeline` @ `dbae41a`.** M07l merged; no stacked-branch cut required. Milestone branch name: `extract/07m-form-number-shadow`.
- **D-M07M-10 — Module/runner/event naming uses `form_number_*` while the FieldCandidate path remains `endorsement.endorsement_form_number`.** Short milestone-aligned names; dotted path carries ontology truth.

## Known risks

- **R1 (medium):** Conservative label-only rules miss unlabeled header form IDs → `candidate_missing` telemetry; measurement, not a defect to chase in this slice.
- **R2 (medium):** Non-endorsement baselines lack `endorsement` → systematic `baseline_missing` on declarations/COIs; acceptable and symmetric to existing policy.* shadows on endorsements.
- **R3 (low):** Ninth local parse when all shadows are enabled (D-M07M-4) — bounded, local, measured.
- **R4 (low):** Operators already running `CANDIDATE_GENERATION_MODE=shadow` see new event volume immediately on deploy (D-M07M-2); confirm acceptable at approval.
- **R5 (low):** Value-free telemetry mandatory even if form fields are not in `SENSITIVE_KEYS`.
- **R6 (low):** Edition vs short form (`CA 99 10` vs `CA 99 10 03 06`) may yield intentional `mismatch` / `match_normalized` variance vs Gemini; acceptable shadow measurement.
- **R7 (low):** REV-004 e2e chromium failures remain a separate Integration track; not a DI-field blocker.

## Documentation contradictions (out of packet scope)

- Docs currently say “seven” field shadows until this Worker updates EXTRACTION / `.env.example` / ExecPlan index.
- `docs/architecture/insurance_document_intelligence_nep_deviation_record.md` §5 and program roadmap L160 are stale vs NEP through M07l — do not treat as implementation truth; do not broaden this packet into hygiene rewrites.
- Worker may refresh M07m index row only; do not broaden into unrelated README/alignment cleanup beyond the allowed docs list.

## Done definition (before Tester/Reviewer)

- Focused tests + deterministic suite (ignore accuracy + e2e) green with observed output
- Docs/ExecPlan/README/EXTRACTION/.env.example comment updated
- Packet persisted at `.agent/task_packets/m07m_form_number_shadow.md`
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
12. Next bounded task → **M07n form-number persistence via `CANDIDATE_PERSISTENCE_SPECS` append (mirror M07l; field path `endorsement.endorsement_form_number`)**

## Follow-on packets (not authorized here)

1. **M07n** — form-number candidate persistence (shadow save-time)
2. Further M07 scalars — VIN shadow then persist (M07o/p)
3. **M01** — evaluation baseline protocol
4. **M08+** — planner/registry/shared parse cache as roadmap allows
5. Optional docs-hygiene — deviation-record / program-roadmap inventory refresh after M07m merge
6. Human merge of M07m onto `new-extraction-pipeline` after Tester + Reviewer

---

**APPROVAL GATE:** Explicit user approval is required before any Worker run. This packet does **not** authorize implementation, merge, persistence, VIN, new flags, dual-path compliance comparison, `policy.form_number` invention, or authority promotion. On Approve, cut `extract/07m-form-number-shadow` from `new-extraction-pipeline` @ `dbae41a` only.
