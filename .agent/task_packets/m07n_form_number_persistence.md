# Task Packet — M07n Form-Number Candidate and Evidence Persistence

Status: **APPROVED — implementation authorized (2026-08-08).** Standing approval for remaining M07.

Cut milestone branch `extract/07n-form-number-persistence` from `new-extraction-pipeline` tip `b2d526c` (post-M07m merge) **only after explicit user Approve**. Do **not** cut from a stacked hold branch. Worker must not merge to NEP, open authority promotion, or start VIN/M08.

## Task identity

- Milestone: M07 — Scalar extractors (slice N: save-time persistence for `endorsement.endorsement_form_number`, completing the M07m field through the M06c/M07b/M07d/M07f/M07h/M07j/M07l persistence leg)
- Task: When `CANDIDATE_PERSISTENCE_MODE=shadow` and the document-core writer reports `persisted` in the same save, additionally run the M07m deterministic form-number extractor over the already-parsed representation and durably write an eighth `field_extractor` component run, all form-number candidates (valid and invalid) with validation columns, and evidence rows linked to the freshly written `document_regions` — as the eighth entry of the existing per-field loop, in its own SAVEPOINT and containment boundary, one value-free telemetry event per field, never able to fail the save.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `b2d526c`; includes merged M07m)
- Milestone branch: `extract/07n-form-number-persistence`
- Authority effect: `shadow` (persistence-only observation; canonical save semantics unchanged; nothing reads these rows)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Approval gate

- **Approved by:** user (standing approval — merge and continue until M07 complete)
- **Approved at:** 2026-08-08
- **Approval evidence:** plan workflow `wfr_4a74eedb`; parent standing approval for remaining M07 slices through VIN
- **Implementation authorized:** **yes** — Worker may cut `extract/07n-form-number-persistence` from NEP @ `b2d526c` and implement this packet only.


## Required reading

1. `AGENTS.md` — M07 scalars, feature flags, database evolution, security, insurance-domain invariants
2. Accepted ADRs/decisions: ADR-0001 (document identity at save time, inherited); D-M06C-1..11; D-M07B-1..9; D-M07D-1..9; D-M07F-1..10; D-M07H-1..11; D-M07J-1..11; D-M07L-1..11 (persistence conventions this packet extends); D-M07M-1 (persistence deferred to M07n); D-M07M-3 (dotted field path `endorsement.endorsement_form_number`); D-M07M-5 (uppercase + whitespace collapse + identifier charset normalize); D-M07M-7 (value-free telemetry)
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07n_form_number_persistence.md` (companion; Worker instantiates Progress after approval)
4. Architecture roadmap: §12.4 Phase 3 — "Persist all candidates and evidence in shadow mode; continue using current canonical result"
5. Prior packets (clone structure from M07l):
   - `.agent/task_packets/m07l_naic_number_persistence.md` — **canonical persistence-slice template for this packet**
   - `.agent/task_packets/m07j_underwriter_name_persistence.md` — earlier persistence pattern
   - `.agent/task_packets/m07m_form_number_shadow.md` — defers persistence to this slice (D-M07M-1)
6. Explorer handoff: `M07n-explorer-001` (NEP tip `b2d526c`; recommend eighth-spec append; VIN deferred to M07o/p)
7. Relevant implementation files:
   - `core/application/candidate_persistence.py` — **the only runtime file that changes**: `FieldExtractorSpec`, wrapper pattern, seven existing specs, `CANDIDATE_PERSISTENCE_SPECS` (7 entries ending `NAIC_NUMBER_SPEC`), generic `persist_field_candidates`, thin wrappers
   - `core/application/extraction_jobs.py` — **no changes**: `_maybe_persist_candidates_after_save` iterates `CANDIDATE_PERSISTENCE_SPECS` generically; skip/telemetry already per-spec
   - `core/application/document_core_persistence.py` — **no changes**: `_delete_document_core_rows` deletes all candidates and all `field_extractor` runs unfiltered
   - `modules/extraction/form_number_candidates.py` — M07m module (**no changes**): `extract_form_number_candidates`, `validate_form_number_candidate`, `normalize_form_number`, `FORM_NUMBER_FIELD`, `FORM_NUMBER_EXTRACTOR_NAME`/`_VERSION`, `CONFIGURATION_FINGERPRINT`; evidence-ref `page=<n>;word=<reading_order>` matches writer `_EVIDENCE_REF_RE`; validation codes `parseable_form_number` / `empty_value` / `invalid_characters` (**no** `wrong_length`)
   - `core/application/form_number_shadow.py`, `core/extraction_service.py` — **out of scope** (in-memory generation already landed in M07m)
   - `core/telemetry.py` — **no changes** (D-M07N-9)
8. Relevant tests: `tests/test_candidate_persistence.py` (M07l naic_number mirror block ~3724–4391); `tests/test_form_number_shadow.py` (Form/CA/20/01, Form# CA2001, invalid_characters fixtures; must remain untouched)
9. Database/security docs: `docs/DATABASE.md`, `docs/SECURITY.md`, `docs/EXTRACTION.md`

## Verified current behavior

- Branch `new-extraction-pipeline` @ `b2d526c`; M07m merged. VERIFIED (Explorer).
- `CANDIDATE_PERSISTENCE_SPECS` has exactly seven entries ending with `NAIC_NUMBER_SPEC`; no `FORM_NUMBER_SPEC` / `persist_form_number_candidates`. VERIFIED.
- Hook is fully field-generic: appending a spec is the **only** integration step. VERIFIED.
- M07m module exports everything `FieldExtractorSpec` needs; evidence-ref format matches writer regex. VERIFIED.
- Canonical dotted field path is `endorsement.endorsement_form_number`; `policy.form_number` does not exist. VERIFIED.
- Flags: reuse `CANDIDATE_PERSISTENCE_MODE` only (`disabled|shadow`, default disabled); no new flags. VERIFIED.
- Test coupling — exactly three existing assertions count field totals and must evolve **7→8**:
  1. `test_shadow_save_persists_candidates_and_evidence` :690 — `field_extractor` run count `== 7`;
  2. `test_shadow_save_emits_per_field_telemetry` :1405,:1412,:1420,:1427 — `len(outcomes) == 7`, `outcomes[6]` NAIC identity, run count `== 7`; add `outcomes[7]` form identity;
  3. `test_core_dependency_emits_skip_per_field` :1470–1488 — `len(outcomes) == 7`, seven-field name set, `outcomes[6]` NAIC.
  VERIFIED. Unaffected by design: `test_idempotent_rewrite_clears_all_four_fields` … `test_idempotent_rewrite_clears_all_seven_fields` (leave unmodified).
- `endorsement_form_number` / `form_number` are **not** in `SENSITIVE_KEYS`; persistence telemetry must stay value-free via allowlist + forbidden-key tests. VERIFIED.
- Docs lag: `docs/EXTRACTION.md` persistence section + `.env.example` `CANDIDATE_PERSISTENCE_MODE` still say seven fields; generation already documents eight shadows including form_number. CONFLICT (Worker must update persistence docs).
- Known limitation this packet resolves: form-number candidates exist only in memory (M07m); D-M07M-1 deferred persistence to M07n.

## Objective

> After a successful job-mediated save with `DOCUMENT_CORE_PERSISTENCE_MODE=shadow` and
> `CANDIDATE_PERSISTENCE_MODE=shadow`, when the document-core writer reports `persisted`,
> the saved document has **eight** `pipeline_component_runs` rows of `component_type="field_extractor"`
> (one per extractor implementation), form-number `extraction_candidates` rows (valid and
> invalid, with validation columns) alongside the existing policy-number / effective-date /
> expiration-date / insured-name / carrier-name / underwriter-name / naic-number rows, and
> `extraction_candidate_evidence` rows linked to the just-written regions for every resolvable
> form-number evidence ref — with exactly one value-free `candidate_persistence_observed`
> event per field (eight per save, including gated skips), idempotent on re-save, invisible
> when disabled, and unable to fail or alter the save in any flag state or failure mode.

## Implementation steps (for Luna Worker)

1. Confirm base: on/from `new-extraction-pipeline` @ `b2d526c`; create `extract/07n-form-number-persistence`. Confirm `modules/extraction/form_number_candidates.py` exists and `FORM_NUMBER_SPEC` does not. Abort if form module missing or `FORM_NUMBER_SPEC` already present. Abort if tip is not `b2d526c` (or a documented fast-forward of that tip that still has seven-entry specs).
2. In `core/application/candidate_persistence.py` only:
   - import form_number symbols (mirror naic_number import block at lines 87–95);
   - add `_form_number_extract` / `_form_number_validate` / `_form_number_normalize` call-time global-lookup wrappers (mirror `_naic_number_*` at lines 205–217);
   - add `FORM_NUMBER_SPEC` (mirror `NAIC_NUMBER_SPEC` at lines 280–288);
   - append it as **eighth** entry in `CANDIDATE_PERSISTENCE_SPECS` after `NAIC_NUMBER_SPEC`;
   - add `persist_form_number_candidates` thin wrapper (mirror `persist_naic_number_candidates` at lines 495–509).
3. Confirm `git diff -- core/application/extraction_jobs.py` is empty (stop if not). Confirm `git diff -- core/telemetry.py` is empty (stop if not — D-M07N-9). Confirm zero diff on `modules/extraction/form_number_candidates.py`, `core/application/form_number_shadow.py`, `core/extraction_service.py`, `core/application/document_core_persistence.py`, `tests/test_form_number_shadow.py`. Confirm field path is `endorsement.endorsement_form_number` (never invent `policy.form_number`).
4. Extend `tests/test_candidate_persistence.py`:
   - apply **only** the three documented 7→8 assertion evolutions;
   - add M07l-mirror form_number block (success, empty component-run, `invalid_characters`, unresolved evidence, tenant mismatch, field independence with form failure, telemetry identity with `endorsement_form_number` and `form_number` in forbidden keys);
   - add **new** `test_idempotent_rewrite_clears_all_eight_fields` (do **not** modify four-/five-/six-/seven-field idempotency tests);
   - unit success fixtures via `_representation_with_words("Form", "CA2001")` or `("Form#", "CA2001")` → normalized `"CA2001"`; multi-token success via `("Form", "Number", "CA", "20", "01")` → normalized `"CA 20 01"` where useful; invalid via non-identifier chars → `invalid_characters` (do **not** assert `wrong_length`);
   - **Prescribed eight-field idempotency fixture** (≤18 tokens; `_word_page` y-bounds): use compacted labels:
     ```text
     Policy# FIRST-12345
     EffDate 01/15/2024
     ExpDate 01/15/2025
     NamedInsured Alice
     Carrier Progressive
     Underwriter UFCC
     NAIC 24260
     Form# CA2001
     ```
     (16–18 tokens). Second-save twin with distinct values (`SECOND-99999`, later dates, `Bob`, `Geico`, `MMIC`, `01234`, `Form# CA9999`). Adjust only within this test if a compacted label fails an extractor; do not raise the global `_word_page` spacing.
5. Docs: update `docs/EXTRACTION.md` persistence section heading/content → include M07n / eight fields / eight events per save / add `form_number_label_extractor` + `endorsement.endorsement_form_number`; `.env.example` `CANDIDATE_PERSISTENCE_MODE` comment only (add `endorsement.endorsement_form_number`); create ExecPlan `docs/execplans/insurance_document_intelligence_m07n_form_number_persistence.md` + README index row after M07m; persist this packet at `.agent/task_packets/m07n_form_number_persistence.md` after approval recording; update `tests/test_candidate_persistence.py` module docstring to mention M07n.
6. Run verification commands; fill Worker handoff; do **not** merge to NEP, open NEP PR, plan VIN/M08, or promote authority.

## Scope

Allowed files/modules:

- `core/application/candidate_persistence.py` — import M07m module; wrappers; `FORM_NUMBER_SPEC`; append to `CANDIDATE_PERSISTENCE_SPECS`; `persist_form_number_candidates`
- `tests/test_candidate_persistence.py` — form_number mirror cases; exactly three documented assertion evolutions; module docstring M07n mention
- `docs/EXTRACTION.md` — persistence section heading/content → include M07n; seven→eight fields; per-save event count eight; mention form-number identifier strings in value columns
- `docs/execplans/insurance_document_intelligence_m07n_form_number_persistence.md` (new) + `docs/execplans/README.md` (index row after M07m)
- `.agent/task_packets/m07n_form_number_persistence.md` (this packet; write on/after approval recording)
- `.env.example` — comment-only: `CANDIDATE_PERSISTENCE_MODE` now persists eight fields including `endorsement.endorsement_form_number` (no new variables)

Expected additions: exactly the interfaces below; nothing else.

**No changes** to: `core/application/extraction_jobs.py`, `core/application/document_core_persistence.py`, `modules/extraction/form_number_candidates.py`, `core/application/form_number_shadow.py`, `core/extraction_service.py`, `core/telemetry.py`, other field shadow/candidate modules, `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`, `tests/test_form_number_shadow.py`, `tests/test_naic_number_shadow.py`, `tests/test_effective_date_shadow.py`, stale prior ExecPlan Outcomes (docs-hygiene follow-on outside this packet).

## Non-goals

Do not:

- extract, shadow, or persist VIN, `business_name`, or any other new field;
- invent `policy.form_number` or touch `compliance.doc_endorsements[].form_id`;
- reopen or broaden M07m form label rules, identifier-span normalize, or validation codes;
- write `extracted_fields.selected_candidate_id` or any resolution column (M08);
- add new feature flags, `RuntimeSettings` fields, or platform-config changes;
- modify `extraction_jobs.py` — required hook changes are a **stop condition**;
- modify `core/telemetry.py` / add `endorsement_form_number` or `form_number` to `SENSITIVE_KEYS` (D-M07N-9);
- change `_delete_document_core_rows`;
- modify the M07m in-memory shadow, its extractor module, telemetry, or `tests/test_form_number_shadow.py`;
- re-parse the document;
- persist region text, matched snippets, or new text columns — only M05 `raw_value`/`normalized_value`;
- invent `region_id` values or synthesize evidence for unresolved refs;
- log or emit `endorsement_form_number`, `form_number`, raw/normalized values, or form ID strings in telemetry;
- hook the Streamlit direct save path;
- add a migration or alter any table;
- introduce a dynamic registry, shared region-index cache, or multi-field planner (M08);
- add OCR, providers, retries, caching, or escalation;
- change canonical save behavior or remove the Gemini baseline;
- plan VIN (M07o/p) / M08 / authority promotion.

## Architecture invariants

- Provider outputs map into provider-neutral contracts — writer consumes `DocumentRepresentation` and M02 candidate types only.
- Missing evidence does not become invented data — unresolved refs skipped and counted; candidate with zero resolvable refs still persists.
- Competing candidates are preserved — all candidates persist, valid and invalid.
- New behavior defaults to disabled; shadow never alters save result, disposition, message, or policy data.
- Field independence: form-number persist failure never affects the other seven fields (separate SAVEPOINTs) — re-proven by tests.
- Previous extraction and policy history remain immutable.
- No external calls; write phase is DB-only over the pre-save parse.
- Tenant boundaries: all rows copy `document.tenant_id`; writer refuses cross-tenant writes per field.
- Old Alembic revisions are immutable (no migration).
- `modules/extraction` gains no `core/application` import.
- Form-number identifier semantics remain extractor-owned (D-M07M-5); persistence must not reopen normalize/label rules.
- `field_name` may be `endorsement.*` (first non-`policy.*` scalar in the persistence tuple); no consumer may assume `policy.*` prefix only.

## Expected interfaces

```python
# core/application/candidate_persistence.py — additions only; no existing symbol changes

from modules.extraction.form_number_candidates import (
    CONFIGURATION_FINGERPRINT as FORM_NUMBER_CONFIGURATION_FINGERPRINT,
    FORM_NUMBER_EXTRACTOR_NAME,
    FORM_NUMBER_EXTRACTOR_VERSION,
    FORM_NUMBER_FIELD,
    extract_form_number_candidates,
    normalize_form_number,
    validate_form_number_candidate,
)

def _form_number_extract(representation): ...   # call-time global lookup
def _form_number_validate(candidate): ...
def _form_number_normalize(value): ...

FORM_NUMBER_SPEC = FieldExtractorSpec(
    field_name=FORM_NUMBER_FIELD,  # "endorsement.endorsement_form_number"
    extractor_name=FORM_NUMBER_EXTRACTOR_NAME,
    extractor_version=FORM_NUMBER_EXTRACTOR_VERSION,
    configuration_fingerprint=FORM_NUMBER_CONFIGURATION_FINGERPRINT,
    extract=_form_number_extract,
    validate=_form_number_validate,
    normalize=_form_number_normalize,
)

CANDIDATE_PERSISTENCE_SPECS: tuple[FieldExtractorSpec, ...] = (
    POLICY_NUMBER_SPEC,
    EFFECTIVE_DATE_SPEC,
    EXPIRATION_DATE_SPEC,
    INSURED_NAME_SPEC,
    CARRIER_NAME_SPEC,
    UNDERWRITER_NAME_SPEC,
    NAIC_NUMBER_SPEC,
    FORM_NUMBER_SPEC,  # eighth (D-M07N-3)
)

def persist_form_number_candidates(session, *, document, extraction_run_id, representation):
    """Thin wrapper delegating with FORM_NUMBER_SPEC."""
```

No `extraction_jobs.py` interface changes. No `core/telemetry.py` changes. No `form_number_candidates.py` / `form_number_shadow.py` changes.

## Database impact

- New migration required: **no** — eighth writer over existing M05 tables (`pipeline_component_runs`, `extraction_candidates`, `extraction_candidate_evidence`).
- Rows per shadowed save (both flags on, core persisted): 8 `field_extractor` component runs; candidates/evidence for all eight fields.
- Delete order: **unchanged** (unfiltered by field/implementation).
- Backfill: none. Upgrade/downgrade: n/a.
- Tenant isolation: identical to M06c/M07l; assert consistency for form_number rows.
- Binary/artifact handling: none.
- **PII/commercial-identifier note:** `raw_value`/`normalized_value` will durably store form ID strings when shadow is on — accepted M05 pattern (same as policy_number/naic); retention/access unchanged from other candidate rows. Distinct from any future canonical endorsement form column.

## Feature flags and authority

- Flag: **reuse `CANDIDATE_PERSISTENCE_MODE`** (`disabled|shadow`, default `disabled`); no new flags (D-M07N-2).
- Disabled: no candidate queries/writes/events for any field; save byte-identical to NEP tip `b2d526c`.
- Shadow: rows written post-save in caller's UoW, one SAVEPOINT per field; save outcome identical whether each writer succeeds/skips/fails.
- Hard dependency: all fields require same-save core `persisted`; else each emits `regions_missing` skip (eight skip events).
- Independent of `CANDIDATE_GENERATION_MODE` (save-time persistence does not require generation shadow).
- Operator-visible delta when already on persistence shadow: one additional value-free event per save + form_number rows on next save.
- Promotion not included: nothing reads these rows; Gemini remains sole authority.

## Security

- Form IDs are commercial identifiers. Values stored **only** in M05 `raw_value`/`normalized_value` — nowhere in telemetry, logs, or exception paths.
- Telemetry allowlist unchanged key-for-key; tests must forbid `endorsement_form_number`, `form_number`, `raw_value`, `normalized_value`, `text`, `snippet`, `filename`, `content` in metadata.
- **D-M07N-9:** do **not** add form-number keys to `core/telemetry.py` `SENSITIVE_KEYS` in this slice (zero `telemetry.py` diff). Value-free discipline is enforced by allowlist + forbidden-key tests (extends D-M07M-7 / D-M07L-9).
- No new secrets, providers, artifact reads, retention surface, or authorization change; tenant-scoped rows as all M05 candidates.

## Cost/latency

- Zero provider calls; `estimated_cost_usd = 0.0`.
- No additional parse: extractor runs over representation already produced pre-save.
- Incremental cost: one pure-function form_number extraction + eighth region-index build (M07b/M07j/M07l R5 carry-over; consolidation = M08) + inserts. Measured via per-field `duration_ms`.

## Telemetry

One `candidate_persistence_observed` event **per field** per shadow attempt (**eight** per save; none when disabled), including gated skips. Allowlist identical to M06c/M07l. Emission failures swallowed. **Behavior delta vs M07l:** eight events per shadowed save instead of seven.

## Docs / ExecPlan

- Update `docs/EXTRACTION.md` persistence section: heading adds M07n; seven→eight extractor implementations and field list (include `endorsement.endorsement_form_number`); “all seven fields” → “all eight fields”; “seven per shadowed save” → “eight”; note form ID strings in value columns.
- Update `.env.example` comment for `CANDIDATE_PERSISTENCE_MODE` to list `endorsement.endorsement_form_number` (generation comment already lists form_number — leave generation as-is unless a one-line consistency touch is needed).
- Create living ExecPlan with Progress, Approval record (after Approve), Decision Log D-M07N-1..11, Validation, Rollback, Related.
- Add README index row after M07m.
- Do **not** rewrite prior ExecPlan Outcomes staleness in this packet.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (both flags shadow) | integration | 8 `field_extractor` runs with distinct identities; candidates + evidence for fields present on PDF; eight events; save unchanged |
| Direct-writer success | unit | `persist_form_number_candidates` writes component run (form identity), candidates with normalized form IDs (e.g. `CA2001`, `CA 20 01`), region-linked evidence |
| Empty/missing (no Form label) | unit | form outcome `persisted` with `candidate_count == 0`; component run exists; other fields unaffected |
| Invalid candidate (`invalid_characters`) | unit | invalid row persisted with `validation_reason_code == "invalid_characters"`; competing values persist as separate rows |
| Duplicate/idempotent (re-save) | unit | **new** `test_idempotent_rewrite_clears_all_eight_fields` using prescribed compacted fixture; shared delete clears all eight; second-save values present; **zero delete-order code change**; leave four-/five-/six-/seven-field idempotency tests unmodified |
| Feature flag disabled | integration | zero candidate writes/events; existing disabled test passes untouched |
| Core-persist dependency | integration | core ≠ `persisted` → eight skip events (`regions_missing`) with per-field identity (evolution 3) |
| Field independence | integration | injected form extractor failure → its outcome `failed`, SAVEPOINT rolled back, zero form rows/run; other seven fields + save unaffected |
| Unresolved evidence ref | unit | monkeypatch `extract_form_number_candidates`; unresolved ref skipped/counted; candidate persists; no invented `region_id` |
| Tenant mismatch | unit | refuse rows; outcome carries form identity |
| Baseline unchanged | regression | save disposition/message/policy_id identical; M07m shadow tests untouched |
| Evidence integrity / value-free telemetry | assertion | evidence resolves via (page, word, reading_order); `test_telemetry_identity_from_form_number_outcome` forbids `endorsement_form_number` + `form_number` + value keys; allowlist unchanged; `SENSITIVE_KEYS` unchanged |
| Migration | n/a | no schema change |

**Exactly three permitted evolutions of existing assertions** (list in PR description; anything further is a stop condition):
1. `test_shadow_save_persists_candidates_and_evidence` (:690): run count `7` → `8`.
2. `test_shadow_save_emits_per_field_telemetry` (:1405–1427): `len(outcomes)` `7` → `8`; add eighth-position form field/extractor identity (`outcomes[7]`); run count `7` → `8`; leave `outcomes[6]` as NAIC.
3. `test_core_dependency_emits_skip_per_field` (:1470–1488): `len(outcomes)` `7` → `8`; field-name set and per-index identity gain `endorsement.endorsement_form_number` / `FORM_NUMBER_FIELD` at `outcomes[7]`.

No other existing test in `tests/test_candidate_persistence.py` (or M04/M06/M07 suites, including `tests/test_form_number_shadow.py`) may be modified or weakened.

## Verification commands

```text
pytest tests/test_candidate_persistence.py -v
pytest tests/test_form_number_shadow.py tests/test_naic_number_shadow.py tests/test_underwriter_name_shadow.py tests/test_carrier_name_shadow.py tests/test_insured_name_shadow.py tests/test_expiration_date_shadow.py tests/test_effective_date_shadow.py tests/test_policy_number_shadow.py tests/test_document_core_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
git diff -- core/application/extraction_jobs.py   # must be empty
git diff -- core/telemetry.py                     # must be empty
git diff -- modules/extraction/form_number_candidates.py  # must be empty
git diff -- core/application/form_number_shadow.py        # must be empty
git diff -- core/extraction_service.py                    # must be empty
```

No migration commands. Live accuracy intentionally skipped.

## Acceptance criteria

Packet-specific:

- [ ] `persist_form_number_candidates` writes its own `field_extractor` component run (form-number identity), all candidates with validation columns, and region-linked evidence, only when the same save's core outcome is `persisted`.
- [ ] `FORM_NUMBER_SPEC.field_name == "endorsement.endorsement_form_number"` (not `policy.form_number`).
- [ ] `core/application/extraction_jobs.py` has **zero diff**.
- [ ] `core/telemetry.py` has **zero diff** (no `SENSITIVE_KEYS` change).
- [ ] `modules/extraction/form_number_candidates.py`, `core/application/form_number_shadow.py`, `core/extraction_service.py`, and `tests/test_form_number_shadow.py` have **zero diff**.
- [ ] Policy-number through naic-number behavior invisible to the change: wrappers/specs/existing unit tests pass unmodified (except the three documented evolutions).
- [ ] Per-field independence proven for the new field; existing independence tests pass unmodified.
- [ ] One event per field in every shadow attempt (eight per save), including gated skips; identity field-correct; allowlist unchanged; **no** `endorsement_form_number`/`form_number`/value/text leakage (tested).
- [ ] Re-save idempotency for all eight fields with **zero** changes to `_delete_document_core_rows`.
- [ ] No `extracted_fields` resolution column written; no new flags; no migration; VIN untouched.
- [ ] Only the three documented existing-assertion evolutions occur.
- [ ] Milestone branch based on NEP tip `b2d526c` (`extract/07n-form-number-persistence`).

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet (`docs/EXTRACTION.md`, ExecPlan, README index, `.env.example` comment).
- [ ] Rollback steps below remain accurate after the change.

## Stop conditions

Stop and report when:

- repository contradicts this packet (`FORM_NUMBER_SPEC` already exists, hook needs changes, delete filters by field, evidence-ref formats diverge, M07m module missing on base, tip is not post-M07m `b2d526c`);
- an old migration would need editing, or any schema change becomes necessary;
- authority would change (anything reads candidate rows for canonical decisions);
- append cannot be absorbed without modifying existing tests beyond the three documented evolutions;
- scope pressure adds VIN, another field, `policy.form_number`, region-index sharing, resolution persistence, review UI, M08, SENSITIVE_KEYS expansion, or form label-rule edits;
- `extraction_jobs.py`, `telemetry.py`, `form_number_candidates.py`, or `form_number_shadow.py` would need a non-empty diff;
- eight-field idempotency cannot stay within `_word_page` bounds without changing the helper globally;
- rollback cannot be defined.

## Rollback

- Runtime: set `CANDIDATE_PERSISTENCE_MODE=disabled` — disables persistence for **all eight** fields (single lever; D-M07N-8).
- Data: inert shadow rows; optional FK-order delete unchanged from M06c.
- Code: revert milestone branch; restores seven-field spec tuple. Stale form rows cleared by next re-save shared delete.
- Gemini baseline untouched throughout.
- No migration to reverse.

## Decision Log (proposed for approval)

- **D-M07N-1 — Pure spec append; zero hook changes.** Required `extraction_jobs.py` diff is a stop condition. (Mirrors D-M07L-1.)
- **D-M07N-2 — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save `persisted` core outcome.** No new flags.
- **D-M07N-3 — Append order: form_number eighth**, after policy number, effective date, expiration date, insured name, carrier name, underwriter name, naic number. Skip/event ordering follows tuple order.
- **D-M07N-4 — Call-time global-lookup wrappers** (`_form_number_extract/_validate/_normalize`) so monkeypatches of `core.application.candidate_persistence.extract_form_number_candidates` work.
- **D-M07N-5 — One event per field including gated skips → eight events per shadowed save.** Value-free delta vs M07l's seven.
- **D-M07N-6 — Zero changes to `_delete_document_core_rows`.** Unfiltered deletes already cover an eighth field.
- **D-M07N-7 — Extend `tests/test_candidate_persistence.py`; exactly three documented 7→8 evolutions; add new eight-field idempotency test; leave `test_idempotent_rewrite_clears_all_four_fields` … `test_idempotent_rewrite_clears_all_seven_fields` unmodified.** (Mirrors M07l's add-not-mutate pattern.)
- **D-M07N-8 — No per-field rollback lever.** Disabling the flag disables all eight fields.
- **D-M07N-9 — Value-free persistence telemetry without `SENSITIVE_KEYS` change:** durable storage only in M05 value columns; telemetry/tests forbid `endorsement_form_number`, `form_number`, and value keys; `core/telemetry.py` remains zero-diff (extends D-M07M-7 / D-M07L-9).
- **D-M07N-10 — Branch base is NEP tip `b2d526c`.** Milestone branch `extract/07n-form-number-persistence` cut directly from `new-extraction-pipeline` (M07m already merged; no stacked-branch hold). Worker does not merge to NEP.
- **D-M07N-11 — Field path remains `endorsement.endorsement_form_number`; VIN and `policy.form_number` remain out of scope.** Persistence must not reopen M07m label/normalize rules (extends D-M07M-3 / D-M07M-5 / D-M07M-8). First `endorsement.*` persistence field is intentional.

## Known risks

- **R1:** Form ID strings durably stored in `extraction_candidates` when persistence shadow on — accepted M05 pattern; document at approval; shadow-only authority.
- **R2:** Telemetry leakage — mitigated by allowlist + forbidden-key assertions including `endorsement_form_number` / `form_number` (without SENSITIVE_KEYS membership).
- **R3:** Three permitted test evolutions could mask regression — Reviewer diffs against exactly those three.
- **R4:** Operators already on `CANDIDATE_PERSISTENCE_MODE=shadow` see an eighth event + form rows immediately — confirm at approval.
- **R5:** Region index built eight times per save — accepted M07b/M07j/M07l R5 carry-over; M08 concern.
- **R6:** Eight-field idempotency token budget — mitigated by prescribed compacted fixture (`Policy#`/`EffDate`/`ExpDate`/`NamedInsured`/`Form#`); Worker may micro-adjust within that test only.
- **R7:** Integration PDFs without Form labels still yield empty eighth component run — count-based assertions remain valid (M07l empty-NAIC precedent).
- **R8:** First `endorsement.*` `field_name` in persistence — no schema constraint found; Reviewer confirms no `policy.*`-prefix assumption in persistence path.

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
12. Next bounded task → **VIN in-memory shadow (M07o)** (not authorized here)

Follow-ons (not in this packet): human merge of M07n → NEP; VIN shadow → VIN persistence (M07o/p); M08 resolver persistence; authority promotion.

---

**APPROVAL GATE (parent):** AskUserQuestion — `Approve packet` / `Request changes` / `Block`. On Approve only: write `.agent/task_packets/m07n_form_number_persistence.md` + ExecPlan companion, record `approval_record_path`, then spawn Worker. **Implementation authorized: no** until that gate clears.
