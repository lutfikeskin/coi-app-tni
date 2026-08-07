# Task Packet — M07p VIN Candidate and Evidence Persistence

Status: **APPROVED — implementation authorized (2026-08-08).** Standing approval for remaining M07.

Cut milestone branch `extract/07p-vin-persistence` from `new-extraction-pipeline` tip `4c66c6b` (post-M07o merge) **only after explicit user Approve**. Do **not** cut from a stacked hold branch. Worker must not merge to NEP, open authority promotion, or start M01/M08.

## Task identity

- Milestone: M07 — Scalar extractors (slice P: save-time persistence for `vehicles[].vin`, completing the M07o field through the M06c/M07b/M07d/M07f/M07h/M07j/M07l/M07n persistence leg; **final M07 scalar slice**)
- Task: When `CANDIDATE_PERSISTENCE_MODE=shadow` and the document-core writer reports `persisted` in the same save, additionally run the M07o deterministic VIN extractor over the already-parsed representation and durably write a ninth `field_extractor` component run, all VIN candidates (valid and invalid) with validation columns, and evidence rows linked to the freshly written `document_regions` — as the ninth entry of the existing per-field loop, in its own SAVEPOINT and containment boundary, one value-free telemetry event per field, never able to fail the save.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `4c66c6b`; includes merged M07o)
- Milestone branch: `extract/07p-vin-persistence`
- Authority effect: `shadow` (persistence-only observation; canonical save semantics unchanged; nothing reads these rows)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Approval gate

- **Approved by:** user (standing approval — merge and continue until M07 complete)
- **Approved at:** 2026-08-08
- **Approval evidence:** plan workflow `wfr_d6321ba9`; parent standing approval for remaining M07 slices through VIN
- **Implementation authorized:** **yes** — Worker may cut `extract/07p-vin-persistence` from NEP @ `4c66c6b` and implement this packet only.


## Required reading

1. `AGENTS.md` — M07 scalars, feature flags, database evolution, security, insurance-domain invariants
2. Accepted ADRs/decisions: ADR-0001 (document identity at save time, inherited); D-M06C-1..11; D-M07B-1..9; D-M07D-1..9; D-M07F-1..10; D-M07H-1..11; D-M07J-1..11; D-M07L-1..11; D-M07N-1..11 (persistence conventions this packet extends); D-M07O-1 (persistence deferred to M07p); D-M07O-3 (`field_name='vehicles[].vin'`); D-M07O-5 (exact-17 VIN charset normalize, no check digit); D-M07O-7 (value-free telemetry; `vin` already in `SENSITIVE_KEYS`); D-M07O-8 (no entity_key / collection index in M07)
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07p_vin_persistence.md` (companion; Worker instantiates Progress after approval)
4. Architecture roadmap: §12.4 Phase 3 — "Persist all candidates and evidence in shadow mode; continue using current canonical result"; `docs/architecture/nep_architecture_alignment.md` (M07p = final M07 scalar)
5. Prior packets (clone structure from M07n):
   - `.agent/task_packets/m07n_form_number_persistence.md` — **canonical persistence-slice template for this packet**
   - `.agent/task_packets/m07l_naic_number_persistence.md` — earlier persistence pattern (fixed-length charset kinship)
   - `.agent/task_packets/m07o_vin_shadow.md` — defers persistence to this slice (D-M07O-1); fixes collection identity (D-M07O-3)
6. Explorer handoff: `M07p-explorer-001` (NEP tip `4c66c6b`; recommend ninth-spec append; entity_key deferred)
7. Relevant implementation files:
   - `core/application/candidate_persistence.py` — **the only runtime file that changes**: `FieldExtractorSpec`, wrapper pattern, eight existing specs, `CANDIDATE_PERSISTENCE_SPECS` (8 entries ending `FORM_NUMBER_SPEC`), generic `persist_field_candidates`, thin wrappers
   - `core/application/extraction_jobs.py` — **no changes**: `_maybe_persist_candidates_after_save` iterates `CANDIDATE_PERSISTENCE_SPECS` generically; skip/telemetry already per-spec
   - `core/application/document_core_persistence.py` — **no changes**: `_delete_document_core_rows` deletes all candidates and all `field_extractor` runs unfiltered
   - `modules/extraction/vin_candidates.py` — M07o module (**no changes**): `extract_vin_candidates`, `validate_vin_candidate`, `normalize_vin_candidate`, `VIN_FIELD`, `VIN_EXTRACTOR_NAME`/`_VERSION`, `CONFIGURATION_FINGERPRINT`; evidence-ref `page=<n>;word=<reading_order>` matches writer `_EVIDENCE_REF_RE`; validation codes `parseable_vin` / `empty_value` / `wrong_length` / `invalid_characters`
   - `core/application/vin_shadow.py`, `core/extraction_service.py` — **out of scope** (in-memory generation already landed in M07o)
   - `core/telemetry.py` — **no changes** (`vin` already in `SENSITIVE_KEYS`; D-M07P-9)
8. Relevant tests: `tests/test_candidate_persistence.py` (M07n form_number mirror block ~4404–5090); `tests/test_vin_shadow.py` (extractor/validator/resolver; must remain untouched)
9. Database/security docs: `docs/DATABASE.md`, `docs/SECURITY.md`, `docs/EXTRACTION.md`, `docs/architecture/nep_shipped_di_schema_map.md`

## Verified current behavior

- Branch `new-extraction-pipeline` @ `4c66c6b`; M07o merged. VERIFIED (Explorer + planner re-check).
- `CANDIDATE_PERSISTENCE_SPECS` has exactly eight entries ending with `FORM_NUMBER_SPEC`; no `VIN_SPEC` / `persist_vin_candidates`. VERIFIED (`candidate_persistence.py:324–333`).
- Hook is fully field-generic: appending a spec is the **only** integration step. VERIFIED.
- M07o module exports everything `FieldExtractorSpec` needs; evidence-ref format matches writer regex. VERIFIED.
- Canonical field path is `vehicles[].vin` (array-notation ontology from D-M07O-3); no `entity_key` / `entity_type` columns on `extraction_candidates`. VERIFIED.
- Flags: reuse `CANDIDATE_PERSISTENCE_MODE` only (`disabled|shadow`, default disabled); no new flags. VERIFIED.
- Test coupling — exactly three existing assertions count field totals and must evolve **8→9**:
  1. `test_shadow_save_persists_candidates_and_evidence` :697 — `field_extractor` run count `== 8`;
  2. `test_shadow_save_emits_per_field_telemetry` :1412,:1420,:1429,:1436 — `len(outcomes) == 8`, `outcomes[7]` form identity, run count `== 8`; add `outcomes[8]` VIN identity;
  3. `test_core_dependency_emits_skip_per_field` :1479–1499 — `len(outcomes) == 8`, eight-field name set, `outcomes[7]` form.
  VERIFIED. Unaffected by design: `test_idempotent_rewrite_clears_all_four_fields` … `test_idempotent_rewrite_clears_all_eight_fields` (leave unmodified).
- `vin` is already in `SENSITIVE_KEYS`; persistence telemetry must stay value-free via allowlist + forbidden-key tests including `vin`. VERIFIED.
- Docs lag: `docs/EXTRACTION.md` persistence section + `.env.example` `CANDIDATE_PERSISTENCE_MODE` still say eight fields; generation already documents nine shadows including `vehicles[].vin` and defers VIN persistence to M07p. CONFLICT (Worker must update persistence docs).
- Known limitation this packet resolves: VIN candidates exist only in memory (M07o); D-M07O-1 deferred persistence to M07p.

## Objective

> After a successful job-mediated save with `DOCUMENT_CORE_PERSISTENCE_MODE=shadow` and
> `CANDIDATE_PERSISTENCE_MODE=shadow`, when the document-core writer reports `persisted`,
> the saved document has **nine** `pipeline_component_runs` rows of `component_type="field_extractor"`
> (one per extractor implementation), VIN `extraction_candidates` rows (valid and
> invalid, with validation columns) alongside the existing policy-number / effective-date /
> expiration-date / insured-name / carrier-name / underwriter-name / naic-number /
> form-number rows, and `extraction_candidate_evidence` rows linked to the just-written
> regions for every resolvable VIN evidence ref — with exactly one value-free
> `candidate_persistence_observed` event per field (nine per save, including gated skips),
> idempotent on re-save, invisible when disabled, and unable to fail or alter the save in
> any flag state or failure mode. Collection identity is `field_name="vehicles[].vin"` on
> every VIN candidate row (no `entity_key`, no `vehicles.0.vin`).

## Implementation steps (for Luna Worker)

1. Confirm base: on/from `new-extraction-pipeline` @ `4c66c6b`; create `extract/07p-vin-persistence`. Confirm `modules/extraction/vin_candidates.py` exists and `VIN_SPEC` does not. Abort if VIN module missing or `VIN_SPEC` already present. Abort if tip is not `4c66c6b` (or a documented fast-forward of that tip that still has eight-entry specs).
2. In `core/application/candidate_persistence.py` only:
   - import VIN symbols (mirror form_number import block at lines 96–104);
   - add `_vin_extract` / `_vin_validate` / `_vin_normalize` call-time global-lookup wrappers (mirror `_form_number_*` at lines 229–241); normalize wrapper must call `normalize_vin_candidate` (not `utils.vehicle_utils.normalize_vin`);
   - add `VIN_SPEC` (mirror `FORM_NUMBER_SPEC` at lines 314–322);
   - append it as **ninth** entry in `CANDIDATE_PERSISTENCE_SPECS` after `FORM_NUMBER_SPEC`;
   - add `persist_vin_candidates` thin wrapper (mirror `persist_form_number_candidates` at lines 547–561).
3. Confirm `git diff -- core/application/extraction_jobs.py` is empty (stop if not). Confirm `git diff -- core/telemetry.py` is empty (stop if not — D-M07P-9). Confirm zero diff on `modules/extraction/vin_candidates.py`, `core/application/vin_shadow.py`, `core/extraction_service.py`, `core/application/document_core_persistence.py`, `tests/test_vin_shadow.py`. Confirm `VIN_SPEC.field_name == "vehicles[].vin"` (never invent `policy.vin`, `vehicle_vin`, `vehicles.0.vin`, or entity_key).
4. Extend `tests/test_candidate_persistence.py`:
   - apply **only** the three documented 8→9 assertion evolutions;
   - add M07n-mirror VIN persistence block (success, empty component-run, `invalid_characters` and/or `wrong_length`, unresolved evidence, tenant mismatch, field independence with VIN failure, telemetry identity with `vin` in forbidden keys);
   - add **new** `test_idempotent_rewrite_clears_all_nine_fields` (do **not** modify four-/…/eight-field idempotency tests);
   - unit success fixtures via `_representation_with_words("VIN", "1HGCM82633A004352")` → normalized `"1HGCM82633A004352"`; invalid charset (e.g. contains `I`/`O`/`Q`) → `invalid_characters`; wrong length (e.g. 16 chars) → `wrong_length`; do **not** assert check-digit failures;
   - **Prescribed nine-field idempotency fixture** (≤18 tokens; `_word_page` y-bounds): use compacted labels:
     ```text
     Policy# FIRST-12345
     EffDate 01/15/2024
     ExpDate 01/15/2025
     NamedInsured Alice
     Carrier Progressive
     Underwriter UFCC
     NAIC 24260
     Form# CA2001
     VIN 1HGCM82633A004352
     ```
     (exactly 18 tokens). Second-save twin with distinct values (`SECOND-99999`, later dates, `Bob`, `Geico`, `MMIC`, `01234`, `Form# CA9999`, `VIN 5YJSA1E14HF000001`). Adjust only within this test if a compacted label fails an extractor; do not raise the global `_word_page` spacing.
5. Docs: update `docs/EXTRACTION.md` persistence section heading/content → include M07p / nine fields / nine events per save / add `vin_label_extractor` + `vehicles[].vin`; remove “VIN persistence deferred to M07p”; `.env.example` `CANDIDATE_PERSISTENCE_MODE` comment only (add `vehicles[].vin`); create ExecPlan `docs/execplans/insurance_document_intelligence_m07p_vin_persistence.md` + README index row after M07o; persist this packet at `.agent/task_packets/m07p_vin_persistence.md` after approval recording; update `tests/test_candidate_persistence.py` module docstring to mention M07p.
6. Run verification commands; fill Worker handoff; do **not** merge to NEP, open NEP PR, plan M01/M08, or promote authority.

## Scope

Allowed files/modules:

- `core/application/candidate_persistence.py` — import M07o module; wrappers; `VIN_SPEC`; append to `CANDIDATE_PERSISTENCE_SPECS`; `persist_vin_candidates`
- `tests/test_candidate_persistence.py` — VIN mirror cases; exactly three documented assertion evolutions; module docstring M07p mention
- `docs/EXTRACTION.md` — persistence section heading/content → include M07p; eight→nine fields; per-save event count nine; mention VIN strings in value columns; clear M07p deferral note
- `docs/execplans/insurance_document_intelligence_m07p_vin_persistence.md` (new) + `docs/execplans/README.md` (index row after M07o)
- `.agent/task_packets/m07p_vin_persistence.md` (this packet; write on/after approval recording)
- `.env.example` — comment-only: `CANDIDATE_PERSISTENCE_MODE` now persists nine fields including `vehicles[].vin` (no new variables)

Expected additions: exactly the interfaces below; nothing else.

**No changes** to: `core/application/extraction_jobs.py`, `core/application/document_core_persistence.py`, `modules/extraction/vin_candidates.py`, `core/application/vin_shadow.py`, `core/extraction_service.py`, `core/telemetry.py`, `utils/vehicle_utils.py`, other field shadow/candidate modules, `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`, `tests/test_vin_shadow.py`, `tests/test_vehicle_utils.py`, stale prior ExecPlan Outcomes (docs-hygiene follow-on outside this packet).

## Non-goals

Do not:

- extract, shadow, or persist any field beyond `vehicles[].vin`;
- invent `policy.vin`, `vehicles.0.vin`, `vehicle_vin`, or coverage→vehicle linkage paths;
- add `entity_type` / `entity_key` columns, indexes, or writer fields;
- reopen or broaden M07o VIN label rules, charset normalize, or validation codes; add check-digit validation;
- import `utils.vehicle_utils` from persistence or `modules/extraction`;
- write `extracted_fields.selected_candidate_id` or any resolution column (M08);
- add new feature flags, `RuntimeSettings` fields, or platform-config changes;
- modify `extraction_jobs.py` — required hook changes are a **stop condition**;
- modify `core/telemetry.py` / alter `SENSITIVE_KEYS` (D-M07P-9; `vin` already present);
- change `_delete_document_core_rows`;
- modify the M07o in-memory shadow, its extractor module, telemetry, or `tests/test_vin_shadow.py`;
- re-parse the document;
- persist region text, matched snippets, or new text columns — only M05 `raw_value`/`normalized_value`;
- invent `region_id` values or synthesize evidence for unresolved refs;
- log or emit `vin`, raw/normalized values, or VIN strings in telemetry metadata keys/values;
- hook the Streamlit direct save path;
- add a migration or alter any table;
- introduce a dynamic registry, shared region-index cache, or multi-field planner (M08);
- add OCR, providers, retries, caching, or escalation;
- change canonical save behavior or remove the Gemini baseline;
- plan M01 / M08 / authority promotion / declare M07 closed in architecture docs beyond this packet’s EXTRACTION/.env/ExecPlan updates.

## Architecture invariants

- Provider outputs map into provider-neutral contracts — writer consumes `DocumentRepresentation` and M02 candidate types only.
- Missing evidence does not become invented data — unresolved refs skipped and counted; candidate with zero resolvable refs still persists.
- Competing candidates are preserved — all candidates persist, valid and invalid; multiple labeled VINs on one document become multiple rows sharing `field_name="vehicles[].vin"`.
- New behavior defaults to disabled; shadow never alters save result, disposition, message, or policy data.
- Field independence: VIN persist failure never affects the other eight fields (separate SAVEPOINTs) — re-proven by tests.
- Previous extraction and policy history remain immutable.
- No external calls; write phase is DB-only over the pre-save parse.
- Tenant boundaries: all rows copy `document.tenant_id`; writer refuses cross-tenant writes per field.
- Old Alembic revisions are immutable (no migration).
- `modules/extraction` gains no `core/application` import.
- VIN semantics remain extractor-owned (D-M07O-5); persistence must not reopen normalize/label/check-digit rules.
- Collection identity remains `vehicles[].vin` without entity_key (D-M07O-3 / D-M07O-8); first `vehicles[]*` `field_name` in the persistence tuple is intentional.

## Expected interfaces

```python
# core/application/candidate_persistence.py — additions only; no existing symbol changes

from modules.extraction.vin_candidates import (
    CONFIGURATION_FINGERPRINT as VIN_CONFIGURATION_FINGERPRINT,
    VIN_EXTRACTOR_NAME,
    VIN_EXTRACTOR_VERSION,
    VIN_FIELD,
    extract_vin_candidates,
    normalize_vin_candidate,
    validate_vin_candidate,
)

def _vin_extract(representation): ...   # call-time global lookup
def _vin_validate(candidate): ...
def _vin_normalize(value): ...          # → normalize_vin_candidate(value)

VIN_SPEC = FieldExtractorSpec(
    field_name=VIN_FIELD,  # "vehicles[].vin"
    extractor_name=VIN_EXTRACTOR_NAME,
    extractor_version=VIN_EXTRACTOR_VERSION,
    configuration_fingerprint=VIN_CONFIGURATION_FINGERPRINT,
    extract=_vin_extract,
    validate=_vin_validate,
    normalize=_vin_normalize,
)

CANDIDATE_PERSISTENCE_SPECS: tuple[FieldExtractorSpec, ...] = (
    POLICY_NUMBER_SPEC,
    EFFECTIVE_DATE_SPEC,
    EXPIRATION_DATE_SPEC,
    INSURED_NAME_SPEC,
    CARRIER_NAME_SPEC,
    UNDERWRITER_NAME_SPEC,
    NAIC_NUMBER_SPEC,
    FORM_NUMBER_SPEC,
    VIN_SPEC,  # ninth (D-M07P-3)
)

def persist_vin_candidates(session, *, document, extraction_run_id, representation):
    """Thin wrapper delegating with VIN_SPEC."""
```

No `extraction_jobs.py` interface changes. No `core/telemetry.py` changes. No `vin_candidates.py` / `vin_shadow.py` changes.

## Database impact

- New migration required: **no** — ninth writer over existing M05 tables (`pipeline_component_runs`, `extraction_candidates`, `extraction_candidate_evidence`).
- Rows per shadowed save (both flags on, core persisted): 9 `field_extractor` component runs; candidates/evidence for all nine fields.
- Delete order: **unchanged** (unfiltered by field/implementation).
- Backfill: none. Upgrade/downgrade: n/a.
- Tenant isolation: identical to M06c/M07n; assert consistency for VIN rows.
- Binary/artifact handling: none.
- **PII note:** `raw_value`/`normalized_value` will durably store VIN strings when shadow is on — accepted M05 pattern (same as policy_number/naic/form_number); retention/access unchanged from other candidate rows. Distinct from any future canonical vehicle entity column.
- **Collection identity:** no `entity_key` column; multiple VIN candidates share `field_name="vehicles[].vin"` (cannot distinguish vehicle index until a future entity_key milestone).

## Feature flags and authority

- Flag: **reuse `CANDIDATE_PERSISTENCE_MODE`** (`disabled|shadow`, default `disabled`); no new flags (D-M07P-2).
- Disabled: no candidate queries/writes/events for any field; save byte-identical to NEP tip `4c66c6b`.
- Shadow: rows written post-save in caller's UoW, one SAVEPOINT per field; save outcome identical whether each writer succeeds/skips/fails.
- Hard dependency: all fields require same-save core `persisted`; else each emits `regions_missing` skip (nine skip events).
- Independent of `CANDIDATE_GENERATION_MODE` (save-time persistence does not require generation shadow).
- Operator-visible delta when already on persistence shadow: one additional value-free event per save + VIN rows on next save.
- Promotion not included: nothing reads these rows; Gemini remains sole authority.

## Security

- VINs are sensitive identifiers. Values stored **only** in M05 `raw_value`/`normalized_value` — nowhere in telemetry, logs, or exception paths.
- Telemetry allowlist unchanged key-for-key; tests must forbid `vin`, `raw_value`, `normalized_value`, `text`, `snippet`, `filename`, `content` in metadata. (`field_name` value `"vehicles[].vin"` is ontology path, not a VIN value — already allowlisted as identity.)
- **D-M07P-9:** do **not** modify `core/telemetry.py` (zero diff). `vin` is already in `SENSITIVE_KEYS`; value-free discipline is enforced by allowlist + forbidden-key tests (extends D-M07O-7 / D-M07N-9 / D-M07L-9).
- No new secrets, providers, artifact reads, retention surface, or authorization change; tenant-scoped rows as all M05 candidates.

## Cost/latency

- Zero provider calls; `estimated_cost_usd = 0.0`.
- No additional parse: extractor runs over representation already produced pre-save.
- Incremental cost: one pure-function VIN extraction + ninth region-index build (M07b/M07j/M07l/M07n R5 carry-over; consolidation = M08) + inserts. Measured via per-field `duration_ms`.

## Telemetry

One `candidate_persistence_observed` event **per field** per shadow attempt (**nine** per save; none when disabled), including gated skips. Allowlist identical to M06c/M07n. Emission failures swallowed. **Behavior delta vs M07n:** nine events per shadowed save instead of eight.

## Docs / ExecPlan

- Update `docs/EXTRACTION.md` persistence section: heading adds M07p; eight→nine extractor implementations and field list (include `vehicles[].vin`); “all eight fields” → “all nine fields”; “eight per shadowed save” → “nine”; note VIN strings in value columns; remove deferral-to-M07p sentence.
- Update `.env.example` comment for `CANDIDATE_PERSISTENCE_MODE` to list `vehicles[].vin` (generation comment already lists vin — leave generation as-is).
- Create living ExecPlan with Progress, Approval record (after Approve), Decision Log D-M07P-1..11, Validation, Rollback, Related.
- Add README index row after M07o.
- Do **not** rewrite prior ExecPlan Outcomes staleness or close M07 in architecture roadmaps in this packet (docs-hygiene / human merge follow-on).

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (both flags shadow) | integration | 9 `field_extractor` runs with distinct identities; candidates + evidence for fields present on PDF; nine events; save unchanged |
| Direct-writer success | unit | `persist_vin_candidates` writes component run (VIN identity), candidates with normalized 17-char VINs, region-linked evidence; `field_name == "vehicles[].vin"` |
| Empty/missing (no VIN label) | unit | VIN outcome `persisted` with `candidate_count == 0`; component run exists; other fields unaffected |
| Invalid candidate (`invalid_characters` / `wrong_length`) | unit | invalid row persisted with matching `validation_reason_code`; competing values persist as separate rows; no check-digit assertion |
| Duplicate/idempotent (re-save) | unit | **new** `test_idempotent_rewrite_clears_all_nine_fields` using prescribed compacted fixture; shared delete clears all nine; second-save values present; **zero delete-order code change**; leave four-/…/eight-field idempotency tests unmodified |
| Feature flag disabled | integration | zero candidate writes/events; existing disabled test passes untouched |
| Core-persist dependency | integration | core ≠ `persisted` → nine skip events (`regions_missing`) with per-field identity (evolution 3) |
| Field independence | integration | injected VIN extractor failure → its outcome `failed`, SAVEPOINT rolled back, zero VIN rows/run; other eight fields + save unaffected |
| Unresolved evidence ref | unit | monkeypatch `extract_vin_candidates`; unresolved ref skipped/counted; candidate persists; no invented `region_id` |
| Tenant mismatch | unit | refuse rows; outcome carries VIN identity |
| Baseline unchanged | regression | save disposition/message/policy_id identical; M07o shadow tests untouched |
| Evidence integrity / value-free telemetry | assertion | evidence resolves via (page, word, reading_order); `test_telemetry_identity_from_vin_outcome` forbids `vin` + value keys; allowlist unchanged; `SENSITIVE_KEYS` unchanged |
| Migration | n/a | no schema change |

**Exactly three permitted evolutions of existing assertions** (list in PR description; anything further is a stop condition):
1. `test_shadow_save_persists_candidates_and_evidence` (:697): run count `8` → `9`.
2. `test_shadow_save_emits_per_field_telemetry` (:1412–1436): `len(outcomes)` `8` → `9`; add ninth-position VIN field/extractor identity (`outcomes[8]`); run count `8` → `9`; leave `outcomes[7]` as form_number.
3. `test_core_dependency_emits_skip_per_field` (:1479–1499): `len(outcomes)` `8` → `9`; field-name set and per-index identity gain `vehicles[].vin` / `VIN_FIELD` at `outcomes[8]`.

No other existing test in `tests/test_candidate_persistence.py` (or M04/M06/M07 suites, including `tests/test_vin_shadow.py`) may be modified or weakened. Re-grep line numbers at Worker start if file shifted; pattern identical to M07n.

## Verification commands

```text
pytest tests/test_candidate_persistence.py -v
pytest tests/test_vin_shadow.py tests/test_form_number_shadow.py tests/test_naic_number_shadow.py tests/test_underwriter_name_shadow.py tests/test_carrier_name_shadow.py tests/test_insured_name_shadow.py tests/test_expiration_date_shadow.py tests/test_effective_date_shadow.py tests/test_policy_number_shadow.py tests/test_document_core_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
git diff -- core/application/extraction_jobs.py   # must be empty
git diff -- core/telemetry.py                     # must be empty
git diff -- modules/extraction/vin_candidates.py  # must be empty
git diff -- core/application/vin_shadow.py        # must be empty
git diff -- core/extraction_service.py            # must be empty
git diff -- utils/vehicle_utils.py                # must be empty
```

No migration commands. Live accuracy intentionally skipped.

## Acceptance criteria

Packet-specific:

- [ ] `persist_vin_candidates` writes its own `field_extractor` component run (VIN identity), all candidates with validation columns, and region-linked evidence, only when the same save's core outcome is `persisted`.
- [ ] `VIN_SPEC.field_name == "vehicles[].vin"` (not `policy.vin` / `vehicle_vin` / `vehicles.0.vin`); no `entity_key` introduced.
- [ ] `core/application/extraction_jobs.py` has **zero diff**.
- [ ] `core/telemetry.py` has **zero diff** (no `SENSITIVE_KEYS` change).
- [ ] `modules/extraction/vin_candidates.py`, `core/application/vin_shadow.py`, `core/extraction_service.py`, `utils/vehicle_utils.py`, and `tests/test_vin_shadow.py` have **zero diff**.
- [ ] Policy-number through form-number behavior invisible to the change: wrappers/specs/existing unit tests pass unmodified (except the three documented evolutions).
- [ ] Per-field independence proven for the new field; existing independence tests pass unmodified.
- [ ] One event per field in every shadow attempt (nine per save), including gated skips; identity field-correct; allowlist unchanged; **no** `vin`/value/text leakage (tested).
- [ ] Re-save idempotency for all nine fields with **zero** changes to `_delete_document_core_rows`.
- [ ] No `extracted_fields` resolution column written; no new flags; no migration; no check-digit; no entity_key.
- [ ] Only the three documented existing-assertion evolutions occur.
- [ ] Milestone branch based on NEP tip `4c66c6b` (`extract/07p-vin-persistence`).

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet (`docs/EXTRACTION.md`, ExecPlan, README index, `.env.example` comment).
- [ ] Rollback steps below remain accurate after the change.

## Stop conditions

Stop and report when:

- repository contradicts this packet (`VIN_SPEC` already exists, hook needs changes, delete filters by field, evidence-ref formats diverge, M07o module missing on base, tip is not post-M07o `4c66c6b`);
- an old migration would need editing, or any schema change becomes necessary;
- authority would change (anything reads candidate rows for canonical decisions);
- append cannot be absorbed without modifying existing tests beyond the three documented evolutions;
- scope pressure adds check-digit, entity_key, another field, region-index sharing, resolution persistence, review UI, M01/M08, SENSITIVE_KEYS edits, or VIN label-rule edits;
- `extraction_jobs.py`, `telemetry.py`, `vin_candidates.py`, or `vin_shadow.py` would need a non-empty diff;
- nine-field idempotency cannot stay within `_word_page` bounds without changing the helper globally;
- rollback cannot be defined.

## Rollback

- Runtime: set `CANDIDATE_PERSISTENCE_MODE=disabled` — disables persistence for **all nine** fields (single lever; D-M07P-8).
- Data: inert shadow rows; optional FK-order delete unchanged from M06c.
- Code: revert milestone branch; restores eight-field spec tuple. Stale VIN rows cleared by next re-save shared delete.
- Gemini baseline untouched throughout.
- No migration to reverse.

## Decision Log (proposed for approval)

- **D-M07P-1 — Pure spec append; zero hook changes.** Required `extraction_jobs.py` diff is a stop condition. (Mirrors D-M07N-1.)
- **D-M07P-2 — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save `persisted` core outcome.** No new flags.
- **D-M07P-3 — Append order: VIN ninth**, after policy number, effective date, expiration date, insured name, carrier name, underwriter name, naic number, form number. Skip/event ordering follows tuple order.
- **D-M07P-4 — Call-time global-lookup wrappers** (`_vin_extract/_validate/_normalize`) so monkeypatches of `core.application.candidate_persistence.extract_vin_candidates` work; normalize calls `normalize_vin_candidate`.
- **D-M07P-5 — One event per field including gated skips → nine events per shadowed save.** Value-free delta vs M07n's eight.
- **D-M07P-6 — Zero changes to `_delete_document_core_rows`.** Unfiltered deletes already cover a ninth field.
- **D-M07P-7 — Extend `tests/test_candidate_persistence.py`; exactly three documented 8→9 evolutions; add new nine-field idempotency test; leave `test_idempotent_rewrite_clears_all_four_fields` … `test_idempotent_rewrite_clears_all_eight_fields` unmodified.** (Mirrors M07n's add-not-mutate pattern.)
- **D-M07P-8 — No per-field rollback lever.** Disabling the flag disables all nine fields.
- **D-M07P-9 — Value-free persistence telemetry without `SENSITIVE_KEYS` change:** durable storage only in M05 value columns; telemetry/tests forbid `vin` and value keys; `core/telemetry.py` remains zero-diff (`vin` already in `SENSITIVE_KEYS`; extends D-M07O-7 / D-M07N-9).
- **D-M07P-10 — Branch base is NEP tip `4c66c6b`.** Milestone branch `extract/07p-vin-persistence` cut directly from `new-extraction-pipeline` (M07o already merged; no stacked-branch hold). Worker does not merge to NEP.
- **D-M07P-11 — Collection identity ratified: `field_name="vehicles[].vin"` without entity_key.** Closes M07o Q-M07O-1 / D-M07O-3 for persistence; does not reopen check-digit, unlabeled VIN heuristics, coverage `vehicle_vin`, or entity indexing (extends D-M07O-5 / D-M07O-8). First `vehicles[]*` persistence field is intentional. Completing this slice closes the M07 scalar sequence (form + VIN done).

## Known risks

- **R1:** VIN strings durably stored in `extraction_candidates` when persistence shadow on — accepted M05 pattern; document at approval; shadow-only authority.
- **R2:** Telemetry leakage — mitigated by allowlist + forbidden-key assertions including `vin` (already in `SENSITIVE_KEYS`; no telemetry.py diff).
- **R3:** Three permitted test evolutions could mask regression — Reviewer diffs against exactly those three.
- **R4:** Operators already on `CANDIDATE_PERSISTENCE_MODE=shadow` see a ninth event + VIN rows immediately — confirm at approval.
- **R5:** Region index built nine times per save — accepted M07b/M07j/M07l/M07n R5 carry-over; M08 concern.
- **R6:** Nine-field idempotency token budget — mitigated by prescribed compacted fixture (`Policy#`/`EffDate`/`ExpDate`/`NamedInsured`/`Form#`/`VIN`); 18 tokens at `_word_page` boundary; Worker may micro-adjust within that test only.
- **R7:** Integration PDFs without VIN labels still yield empty ninth component run — count-based assertions remain valid (M07n empty-form precedent).
- **R8:** First `vehicles[]*` `field_name` without entity_key — multiple VINs indistinguishable by vehicle index; accepted for M07 scalar closure; Reviewer confirms no persistence-path assumption requiring scalar-only prefixes.

## Merge-readiness evidence (for Tester/Reviewer after implementation)

- Focused: `pytest tests/test_candidate_persistence.py -v` exits 0
- Related shadows/core: listed verification commands exit 0
- Deterministic suite: `pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e` exits 0
- Migration checks: n/a (none)
- Review gate: zero unresolved blocker/high; authority still shadow; rollback accurate

## Required final report (Worker)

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
12. Next bounded task → **human merge of M07p → NEP; then M07 complete → M01 → M08** (not authorized here)

Follow-ons (not in this packet): human merge of M07p → NEP; M07 closure docs hygiene; M01; M08 resolver persistence; authority promotion; entity_key for vehicle collection identity.

---

**APPROVAL GATE (parent):** AskUserQuestion — `Approve packet` / `Request changes` / `Block`. On Approve only: write `.agent/task_packets/m07p_vin_persistence.md` + ExecPlan companion, record `approval_record_path`, then spawn Worker. **Implementation authorized: no** until that gate clears.
