# Task Packet — M07R-A Cardinality-aware VIN/form resolution

Status: **APPROVED — implementation authorized (2026-08-08).**

## Task identity

- Milestone: M07R-A — Cardinality-aware VIN / form_number resolution (remediation after M07 scalar closure + post-M08a)
- Task: Introduce a minimal `FieldCardinality` ontology and make `resolve_vin_candidates` / `resolve_form_number_candidates` cardinality-aware so multiple distinct valid values resolve as a **collection success** (`resolution.multiple_expected`) instead of `conflicting_candidates`; update VIN/form shadow `resolution_status` mapping + tests/docs. No Alembic. No M08b planner. No persistence / authority changes.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch for Worker cut: `new-extraction-pipeline` tip `746eb63` (post-M08a merge docs; post-M07p)
- Integration base (merge target later): `new-extraction-pipeline`
- Milestone branch: `extract/07ra-cardinality-vin-form-resolution` (create from NEP @ `746eb63`)
- Authority effect: `none` (shadow telemetry vocabulary only; baseline / save / flags unchanged)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- Explorer evidence: `M07R-A-explorer-001`

## Approval gate

- **Approved by:** user (BB thread `thr_pbj83f8yz2`)
- **Approved at:** 2026-08-08
- **Approval evidence:** plan workflow `wfr_dbeb6e07`; user reply "Approved"; approval record `.agent/task_packets/m07ra_cardinality_vin_form_resolution_approval.md`
- **Implementation authorized:** **yes** — Worker may cut `extract/07ra-cardinality-vin-form-resolution` from NEP @ `746eb63` and implement this packet only.
- This packet does **not** authorize merge, promotion, M08b, Alembic, or the next milestone

## Required reading

1. `AGENTS.md` — authority, shadow-only rules, no silent promotion
2. Explorer handoff: `M07R-A-explorer-001` (verified current behavior; do not re-litigate unless repo contradicts)
3. Accepted prior decisions being **superseded for VIN/form resolution only**:
   - `.agent/task_packets/m07o_vin_shadow.md` **D-M07O-10** (multi-VIN → `conflicting_candidates`) — superseded by D-M07RA-6 below for **resolver reason_code / resolution_status**; baseline first-VIN comparison retained
   - `.agent/task_packets/m07m_form_number_shadow.md` multi-form conflict semantics — same supersession for form_number resolver
4. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07ra_cardinality_vin_form_resolution.md` (**Worker creates**)
5. Architecture reference only (do **not** reshape M02 contracts to Appendix C):
   - `docs/architecture/insurance_document_intelligence_architecture_roadmap.md` Appendix FieldResolution / quality reason codes
6. Relevant implementation files:
   - `core/document_intelligence_contracts.py` (`FieldResolution` — **read; do not extend shape**)
   - `modules/extraction/vin_candidates.py` (`resolve_vin_candidates`)
   - `modules/extraction/form_number_candidates.py` (`resolve_form_number_candidates`)
   - `core/application/vin_shadow.py` (`_resolution_status`, telemetry allowlist)
   - `core/application/form_number_shadow.py` (`_resolution_status`, telemetry allowlist)
7. Relevant tests:
   - `tests/test_vin_shadow.py` (`test_conflicting_candidates_are_preserved` and related)
   - `tests/test_form_number_shadow.py` (same)
   - `tests/test_candidate_persistence.py` (regression; must stay green without edits)
8. Docs: `docs/EXTRACTION.md` field-candidate shadow section; `docs/execplans/README.md`

## Verified current behavior

- Entry point: shadow observers call `resolve_*` after validate; save-time `candidate_persistence` does **not** call `resolve_*`.
- Current authoritative path: Gemini baseline unchanged; DI remains shadow-only.
- Current persistence: unchanged; writes all candidates regardless of resolver outcome.
- Current feature flags: `CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE` (and unrelated persistence/plan flags) — **no new flags**.
- Current resolver multi-value semantics (VIN + form_number + seven other scalars): N distinct valid → `reason_code="conflicting_candidates"`, `selected=None`.
- Current shadow map: `single_normalized_value`→`resolved`; `conflicting_candidates`→`conflicting_candidates`; else→`no_valid_candidates`.
- Current telemetry: allowlisted counts + `resolution_status` + `resolution_reason_code` + `field_comparison`; value-free.
- Current tests: `test_conflicting_candidates_are_preserved` in VIN and form_number suites **require** multi-distinct → `conflicting_candidates`.
- Known limitations retained: baseline comparison is still scalar-first (first non-empty `vehicles[i].vin`; `endorsement.endorsement_form_number` only). Multi-value collection success with `selected=None` may still yield `candidate_missing` under comparison — measurement limitation, not a defect to “fix” in this packet.
- `FieldResolution` is scalar-shaped (`field_name`, `selected`, `reason_code`); no `selected_values`.
- `CONFIGURATION_FINGERPRINT` for VIN/form covers extractor labels/normalize/validate identity — **not** resolve semantics; do not bump.

## Objective

> On milestone branch `extract/07ra-cardinality-vin-form-resolution` cut from NEP `746eb63`, add `core/field_cardinality.py` and make VIN + form_number resolvers treat those fields as `COLLECTION` so two or more distinct valid normalized values return `FieldResolution(selected=None, reason_code="resolution.multiple_expected")` (not `conflicting_candidates`); map that reason to shadow `resolution_status="multiple_expected"`; keep `FieldResolution` dataclass, flags, persistence, baseline comparison helpers, and the other seven scalar resolvers unchanged; update focused tests and EXTRACTION/ExecPlan docs. Gemini baseline and canonical save remain byte-identical.

## Implementation steps (for Luna Worker)

1. Confirm base: create/checkout `extract/07ra-cardinality-vin-form-resolution` from `new-extraction-pipeline` @ `746eb63`. Abort if `FieldCardinality` / `resolution.multiple_expected` already exist (milestone must be unstarted).
2. Persist this packet at `.agent/task_packets/m07ra_cardinality_vin_form_resolution.md` with Status still reflecting recorded approval (do not invent approval). Create ExecPlan stub `docs/execplans/insurance_document_intelligence_m07ra_cardinality_vin_form_resolution.md` + index row in `docs/execplans/README.md`.
3. Add `core/field_cardinality.py` exactly per **Expected interfaces** / D-M07RA-1..4 (enum, registry, `cardinality_for_field`, `resolve_distinct_normalized`).
4. Add `tests/test_field_cardinality.py` covering: default SCALAR for unknown fields; VIN + form_number COLLECTION; 0/1/N distinct → reason codes; SCALAR N-distinct → `resolution.conflicting_scalar` (unit-only via helper; do not change the seven production scalar resolvers).
5. Edit `modules/extraction/vin_candidates.py` `resolve_vin_candidates`: after building `by_normalized`, call `resolve_distinct_normalized(VIN_FIELD, by_normalized)` (keep local empty/no-valid early returns or fold them through the helper — either is fine if outcomes match Expected interfaces). Update docstring to remove “preserve conflicts” for multi-VIN; state collection semantics.
6. Edit `modules/extraction/form_number_candidates.py` `resolve_form_number_candidates` the same way for `FORM_NUMBER_FIELD`.
7. Edit `core/application/vin_shadow.py` and `core/application/form_number_shadow.py`:
   - Extend `_ResolutionStatus` Literal with `"multiple_expected"`.
   - Update `_resolution_status` mapping per Expected interfaces.
   - **Do not** change `_compare_field`, `_baseline_*`, metadata allowlist keys, extract/validate paths, or event names.
8. Update tests:
   - Replace `tests/test_vin_shadow.py::test_conflicting_candidates_are_preserved` with `test_multiple_distinct_vins_resolve_as_multiple_expected` asserting `reason_code == "resolution.multiple_expected"`, `selected is None`, and (via observe path or direct status helper) `resolution_status == "multiple_expected"` when exercised through shadow.
   - Same replacement in `tests/test_form_number_shadow.py`.
   - Keep duplicate-normalized → `single_normalized_value` tests.
   - Add/adjust any shadow success-path assertion that currently expects `conflicting_candidates` for multi-distinct VIN/form fixtures.
   - Do **not** edit the seven other `test_*_shadow.py` conflicting tests; they must remain green.
9. Docs: update `docs/EXTRACTION.md` shadow section to state VIN + form_number are cardinality `COLLECTION`; multi-distinct valid → `resolution.multiple_expected` / `resolution_status=multiple_expected`; seven scalars still use legacy `conflicting_candidates`; note `resolution.conflicting_scalar` is reserved. Keep Progress/Decision Log current in the ExecPlan (D-M07RA-* below).
10. Run verification commands; fill Worker handoff. Do not open PR/merge; do not start M08b / scalar rename follow-on / authority promotion.

## Scope

Allowed files/modules:

- `core/field_cardinality.py` — NEW
- `modules/extraction/vin_candidates.py` — `resolve_vin_candidates` (+ docstring) only
- `modules/extraction/form_number_candidates.py` — `resolve_form_number_candidates` (+ docstring) only
- `core/application/vin_shadow.py` — `_ResolutionStatus` + `_resolution_status` only
- `core/application/form_number_shadow.py` — `_ResolutionStatus` + `_resolution_status` only
- `tests/test_field_cardinality.py` — NEW
- `tests/test_vin_shadow.py` — conflict→multiple_expected test + related assertions
- `tests/test_form_number_shadow.py` — same
- `docs/EXTRACTION.md` — cardinality / reason-code vocabulary note
- `docs/execplans/insurance_document_intelligence_m07ra_cardinality_vin_form_resolution.md` — NEW
- `docs/execplans/README.md` — index row
- `.agent/task_packets/m07ra_cardinality_vin_form_resolution.md` — this packet

Expected additions or changes: exactly the interfaces below.

**Explicit zero-diff (do not modify):**

- any Alembic migration / `docs/database/*`
- `core/application/candidate_persistence.py`
- `core/application/extraction_plan_shadow.py` / M08a planner modules
- `core/extraction_service.py` (no wiring change required)
- `core/document_intelligence_contracts.py` (do **not** add `selected_values` / `reason_codes` tuple / `entity_key`)
- `core/coverage_ontology.py`
- the seven other `modules/extraction/*_candidates.py` resolvers (`policy_number`, `effective_date`, `expiration_date`, `insured_name`, `carrier_name`, `underwriter_name`, `naic_number`)
- their shadow modules and `test_*_shadow.py` files
- `modules/extraction/schemas.py`, prompts, Gemini pipeline
- feature-flag / `RuntimeSettings` / `.env.example` (no new flags; comments optional only if EXTRACTION text requires a one-line cross-ref — prefer EXTRACTION only)
- `extracted_fields` resolution column writers (M08d)

## Non-goals

Do not:

- add Alembic / schema / persistence / resolution-column writes;
- implement M08b planner, extractor selection, or registry changes;
- extend `FieldResolution` with collection payload fields;
- change baseline comparison to set/subset semantics (follow-on);
- rename seven SCALAR resolvers from `conflicting_candidates` → `resolution.conflicting_scalar` (follow-on packet);
- invent a single “selected” VIN/form when multiple distinct valid values exist;
- change extract/validate/normalize rules or fingerprints;
- change canonical save behavior or remove Gemini baseline;
- promote new-runtime authority;
- expand into other milestones.

## Architecture invariants

- Provider outputs map into provider-neutral contracts.
- Missing evidence does not become invented data.
- New behavior remains shadow-only; flags default disabled; disabled path unchanged.
- Previous extraction and policy history remain immutable.
- External calls do not occur inside DB transactions (no new calls).
- Tenant boundaries unchanged (no persistence edits).
- Old Alembic revisions are immutable.
- `modules/extraction/` must not import from `core/application/`. Importing `core/field_cardinality.py` from `modules/extraction/` is allowed.

## Expected interfaces

```python
# core/field_cardinality.py
from enum import Enum
from core.document_intelligence_contracts import FieldCandidate, FieldResolution

class FieldCardinality(str, Enum):
    SCALAR = "scalar"
    COLLECTION = "collection"

# Explicit registry only (D-M07RA-2). Unknown field_name → SCALAR.
_COLLECTION_FIELDS: frozenset[str] = frozenset({
    "vehicles[].vin",
    "endorsement.endorsement_form_number",
})

def cardinality_for_field(field_name: str) -> FieldCardinality:
    """Return COLLECTION for registered multi-value fields; else SCALAR."""

def resolve_distinct_normalized(
    field_name: str,
    by_normalized: dict[str, FieldCandidate],
) -> FieldResolution:
    """Cardinality-aware resolution over distinct normalized keys.

    0 keys → selected=None, reason_code="no_valid_candidates"
    1 key  → selected=that candidate, reason_code="single_normalized_value"
    N>1 + COLLECTION → selected=None, reason_code="resolution.multiple_expected"
    N>1 + SCALAR     → selected=None, reason_code="resolution.conflicting_scalar"

    Do not auto-pick first/last. Do not invent values.
    """

# Reason-code vocabulary (D-M07RA-3/4):
#   resolution.multiple_expected  — COLLECTION multi-distinct success (VIN/form)
#   resolution.conflicting_scalar — SCALAR multi-distinct conflict (helper only this packet;
#                                   production seven scalars still emit legacy
#                                   "conflicting_candidates" until a follow-on)
# Keep undotted: no_valid_candidates, single_normalized_value
# Legacy undotted conflicting_candidates remains valid on unchanged scalar resolvers.

# modules/extraction/vin_candidates.py — resolve_vin_candidates
# After dedupe into by_normalized, return resolve_distinct_normalized(VIN_FIELD, by_normalized)
# (empty valid set still → no_valid_candidates)

# modules/extraction/form_number_candidates.py — same with FORM_NUMBER_FIELD

# core/application/vin_shadow.py + form_number_shadow.py
_ResolutionStatus = Literal[
    "resolved",
    "multiple_expected",       # NEW
    "conflicting_candidates",  # legacy / SCALAR conflict mapping
    "no_valid_candidates",
]

def _resolution_status(resolution: FieldResolution) -> _ResolutionStatus:
    if resolution.reason_code == "single_normalized_value":
        return "resolved"
    if resolution.reason_code == "resolution.multiple_expected":
        return "multiple_expected"
    if resolution.reason_code in {
        "conflicting_candidates",
        "resolution.conflicting_scalar",
    }:
        return "conflicting_candidates"
    return "no_valid_candidates"

# FieldResolution dataclass: UNCHANGED
# _compare_field / _baseline_*: UNCHANGED (scalar-first; D-M07RA-5)
```

## Database impact

- New migration required: **no**
- Tables / Columns / Constraints / Indexes / Backfill: none
- Upgrade / Downgrade: N/A
- Tenant isolation: N/A (no persistence)
- Binary/artifact handling: none

## Feature flags and authority

- Flag: none new
- Existing flags unchanged (`CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE`, persistence/plan flags)
- Default: disabled remains disabled; no new tables/providers required when disabled
- Disabled behavior: bit-identical to tip except code presence; no shadow runners when generation disabled
- Shadow behavior: VIN/form multi-distinct emit `resolution_reason_code=resolution.multiple_expected` and `resolution_status=multiple_expected` instead of `conflicting_candidates`
- Promotion not included: **yes — explicitly excluded**

## Telemetry

Record (existing allowlists only; no new keys required):

- stage / extractor identity / configuration_fingerprint
- candidate_count, valid_candidate_count, distinct_normalized_count, evidence_region_count
- resolution_status (now may be `multiple_expected`)
- resolution_reason_code (now may be `resolution.multiple_expected`)
- field_comparison (unchanged vocabulary)
- provider_call_count=0, retry_count=0, token_count=0, estimated_cost_usd=0.0

Never emit values, text, VINs, form numbers, snippets, or exception detail.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Ontology registry | unit | `vehicles[].vin` + `endorsement.endorsement_form_number` → COLLECTION; unknown → SCALAR |
| VIN multi-distinct success | unit | 2 valid distinct VINs → `resolution.multiple_expected`, `selected is None` |
| Form multi-distinct success | unit | 2 valid distinct forms → `resolution.multiple_expected`, `selected is None` |
| Single distinct (VIN/form) | unit | still `single_normalized_value` + selected set |
| Empty/missing | unit | still `no_valid_candidates` |
| Duplicate normalized | unit | still dedupe → `single_normalized_value` |
| Helper SCALAR conflict | unit | `resolve_distinct_normalized` on a SCALAR field_name with N>1 → `resolution.conflicting_scalar` |
| Shadow status map | unit | `resolution.multiple_expected` → `resolution_status == "multiple_expected"`; allowlist still value-free |
| Other seven scalars | regression | existing `test_conflicting_candidates_are_preserved` still pass (legacy code) |
| Persistence | regression | `tests/test_candidate_persistence.py` green without edits |
| Feature flag disabled | regression | existing disabled-path tests remain green |
| Baseline unchanged | regression | no Gemini/save behavior change; service wiring untouched |
| Migration | n/a | none |

## Verification commands

```text
.venv/bin/pytest tests/test_field_cardinality.py tests/test_vin_shadow.py tests/test_form_number_shadow.py tests/test_candidate_persistence.py -v
.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
```

Additional commands:

```text
# optional grep guards
rg -n "resolution\\.multiple_expected|FieldCardinality|multiple_expected" core modules tests docs/EXTRACTION.md docs/execplans
# must NOT appear as production emit from the seven other resolvers in this packet:
# (legacy conflicting_candidates remains there)
```

Do **not** run `tests/test_accuracy.py` (no baseline extraction behavior change).

## Acceptance criteria

Packet-specific:

- [ ] `core/field_cardinality.py` exists with `FieldCardinality`, `cardinality_for_field`, `resolve_distinct_normalized` matching Expected interfaces.
- [ ] `resolve_vin_candidates` / `resolve_form_number_candidates` return `resolution.multiple_expected` (not `conflicting_candidates`) for multi-distinct valid inputs; `selected is None`.
- [ ] VIN + form shadow `_resolution_status` maps `resolution.multiple_expected` → `multiple_expected`.
- [ ] Former `test_conflicting_candidates_are_preserved` cases for VIN/form are replaced and assert collection success; focused pytest command above exits 0.
- [ ] Seven other scalar resolvers/tests still emit/expect legacy `conflicting_candidates`.
- [ ] No Alembic; `FieldResolution` dataclass fields unchanged; `candidate_persistence` / `extraction_service` / M08a planner files unchanged.
- [ ] `docs/EXTRACTION.md` + M07R-A ExecPlan Decision Log record D-M07RA-* and supersession of D-M07O-10 conflict-on-multi for VIN/form resolution.

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required.
- [ ] Rollback steps below remain accurate after the change.

## Stop conditions

Stop when:

- repository already contains M07R-A artifacts / contradicts this packet;
- an old migration would need editing;
- authority or save semantics would change;
- Worker would need `FieldResolution` shape changes or set-comparison semantics to “make tests nice”;
- scope expands to M08b, persistence, or seven-scalar rename;
- rollback cannot be defined.

## Decision Log (ADR-level, proposed for approval)

- **D-M07RA-1 — New `core/field_cardinality.py` ontology** (not inside `coverage_ontology.py`; not a FieldResolution shape change). Minimal enum + field registry.
- **D-M07RA-2 — Both `vehicles[].vin` and `endorsement.endorsement_form_number` are `COLLECTION`.** VIN is array-backed; form_number’s singular baseline path is a projection limitation, but the extractor already yields multiple labeled form IDs and M07R-A explicitly remediates false conflicts. `compliance.doc_endorsements[]` remains out of scope for baseline reads.
- **D-M07RA-3 — Keep M02 `FieldResolution` scalar-shaped.** Collection multi-success = `selected=None` + `reason_code="resolution.multiple_expected"`. Distinct count stays in shadow telemetry (`distinct_normalized_count`). No `selected_values` in this packet.
- **D-M07RA-4 — Reason-code vocabulary:** use dotted `resolution.multiple_expected` and reserve `resolution.conflicting_scalar` for SCALAR multi via the shared helper. **Do not** rename the seven production SCALAR resolvers off `conflicting_candidates` here (follow-on).
- **D-M07RA-5 — Shadow `resolution_status` gains `multiple_expected`.** `_compare_field` / baseline readers stay scalar-first (retains D-M07O-10 **comparison** limitation; supersedes only the **resolver conflict** half of D-M07O-10 / M07m multi-conflict).
- **D-M07RA-6 — Explicit supersession:** for VIN + form_number only, multi-distinct valid candidates are **not** conflicts. Telemetry dashboards must treat `multiple_expected` as collection success for these two fields.
- **D-M07RA-7 — No fingerprint bump** for VIN/form `CONFIGURATION_FINGERPRINT` (extractor identity unchanged).
- **D-M07RA-8 — No Alembic, no M08b, no persistence, no authority promotion.**

## Checklist coverage

| Area | Packet answer |
|---|---|
| Schema | none |
| Security | value-free telemetry preserved; no new PII surfaces |
| Cost/latency | no new provider/OCR calls; local resolve only |
| Docs/ExecPlan | EXTRACTION + new M07R-A ExecPlan + README index |
| Authority/flags | none / shadow vocabulary only; baseline remains authoritative |
| Rollback | revert milestone branch; no migration; flags unchanged |
| Merge evidence | focused tests + deterministic suite; Tester then Reviewer; human merge |

## Known risks

- **R1 (medium):** Dashboards expecting `conflicting_candidates` for multi-VIN/form must accept `multiple_expected` (D-M07RA-6).
- **R2 (low):** Scalar-first comparison + `selected=None` on collection success still yields `candidate_missing` often — known measurement limit (D-M07RA-5); follow-on may add set membership comparison.
- **R3 (low):** Dual vocabulary (`conflicting_candidates` vs `resolution.conflicting_scalar`) until scalar-rename follow-on — accepted to keep this packet thin.

## Rollback

1. Delete or abandon branch `extract/07ra-cardinality-vin-form-resolution` (or revert its merge commit on NEP if merged).
2. No feature-flag toggle required (no new flags; no migration).
3. Restores VIN/form multi-distinct → `conflicting_candidates` semantics.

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
12. Next bounded task

## Follow-on packets (NOT authorized here)

1. **M07R-B (optional):** migrate seven SCALAR resolvers + shadows/tests from `conflicting_candidates` → `resolution.conflicting_scalar`.
2. Collection-aware `field_comparison` (baseline value ∈ candidate normalized set) for VIN/form.
3. M08b planner / later `FieldResolution` roadmap alignment — separate milestones.

---

**APPROVAL GATE:** Cleared 2026-08-08. `task_packet_path=.agent/task_packets/m07ra_cardinality_vin_form_resolution.md`; `approval_record_path=.agent/task_packets/m07ra_cardinality_vin_form_resolution_approval.md`. Implement workflow authorized for this packet only.