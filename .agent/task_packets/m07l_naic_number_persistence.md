# Task Packet — M07l NAIC-Number Candidate and Evidence Persistence

Status: **APPROVED — implementation authorized (2026-08-08).**

Cut milestone branch `extract/07l-naic-persistence` from `new-extraction-pipeline` tip `ed02274` (post-M07k merge) **only after explicit user Approve**. Do **not** cut from a stacked hold branch. Worker must not merge to NEP, open authority promotion, or start form/VIN/M08.

## Task identity

- Milestone: M07 — Scalar extractors (slice L: save-time persistence for `policy.naic_number`, completing the M07k field through the M06c/M07b/M07d/M07f/M07h/M07j persistence leg)
- Task: When `CANDIDATE_PERSISTENCE_MODE=shadow` and the document-core writer reports `persisted` in the same save, additionally run the M07k deterministic NAIC-number extractor over the already-parsed representation and durably write a seventh `field_extractor` component run, all naic-number candidates (valid and invalid) with validation columns, and evidence rows linked to the freshly written `document_regions` — as the seventh entry of the existing per-field loop, in its own SAVEPOINT and containment boundary, one value-free telemetry event per field, never able to fail the save.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `ed02274`; includes merged M07k at `aa4a19a`)
- Milestone branch: `extract/07l-naic-persistence`
- Authority effect: `shadow` (persistence-only observation; canonical save semantics unchanged; nothing reads these rows)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Approval gate

- **Approved by:** user (chat: "Approve")
- **Approved at:** 2026-08-08
- **Approval evidence:** plan workflow `wfr_d7892222`; user reply Approve in parent thread
- **Implementation authorized:** **yes** — Worker may cut `extract/07l-naic-persistence` from NEP @ `ed02274` and implement this packet only. Form/VIN, M08, and authority promotion remain unauthorized.

## Required reading

1. `AGENTS.md` — M07 scalars, feature flags, database evolution, security, insurance-domain invariants
2. Accepted ADRs/decisions: ADR-0001 (document identity at save time, inherited); D-M06C-1..11; D-M07B-1..9; D-M07D-1..9; D-M07F-1..10; D-M07H-1..11; D-M07J-1..11 (persistence conventions this packet extends); D-M07K-1 (persistence deferred to M07l); D-M07K-3 (dotted field path `policy.naic_number`); D-M07K-5 (digit normalize; no registry import in extractor); D-M07K-7 (value-free telemetry)
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07l_naic_number_persistence.md` (companion; Worker instantiates Progress after approval)
4. Architecture roadmap: §12.4 Phase 3 — "Persist all candidates and evidence in shadow mode; continue using current canonical result"
5. Prior packets (clone structure from M07j):
   - `.agent/task_packets/m07j_underwriter_name_persistence.md` — **canonical persistence-slice template for this packet**
   - `.agent/task_packets/m07h_carrier_name_persistence.md` — earlier persistence pattern
   - `.agent/task_packets/m07k_naic_shadow.md` — defers persistence to this slice (D-M07K-1)
6. Explorer handoff: `M07l-explorer-001` (NEP tip `ed02274`; recommend seventh-spec append; form/VIN deferred)
7. Relevant implementation files:
   - `core/application/candidate_persistence.py` — **the only runtime file that changes**: `FieldExtractorSpec`, wrapper pattern, six existing specs, `CANDIDATE_PERSISTENCE_SPECS` (6 entries ending `UNDERWRITER_NAME_SPEC`), generic `persist_field_candidates`, thin wrappers
   - `core/application/extraction_jobs.py` — **no changes**: `_maybe_persist_candidates_after_save` iterates `CANDIDATE_PERSISTENCE_SPECS` generically; skip/telemetry already per-spec
   - `core/application/document_core_persistence.py` — **no changes**: `_delete_document_core_rows` deletes all candidates and all `field_extractor` runs unfiltered
   - `modules/extraction/naic_number_candidates.py` — M07k module (**no changes**): `extract_naic_number_candidates`, `validate_naic_number_candidate`, `normalize_naic_number`, `NAIC_NUMBER_FIELD`, `NAIC_NUMBER_EXTRACTOR_NAME`/`_VERSION`, `CONFIGURATION_FINGERPRINT`; evidence-ref `page=<n>;word=<reading_order>` matches writer `_EVIDENCE_REF_RE`; validation codes `parseable_naic` / `empty_value` / `wrong_length` / `invalid_characters`
   - `core/application/naic_number_shadow.py`, `core/extraction_service.py` — **out of scope** (in-memory generation already landed in M07k)
   - `utils/naic_utils.py` — **no changes / no imports from candidate_persistence** (save-time registry path stays separate; D-M07L-11)
   - `core/telemetry.py` — **no changes** (D-M07L-9)
8. Relevant tests: `tests/test_candidate_persistence.py` (M07j underwriter_name mirror block ~3095–3710); `tests/test_naic_number_shadow.py` (NAIC/Number/24260 fixtures; must remain untouched)
9. Database/security docs: `docs/DATABASE.md`, `docs/SECURITY.md`, `docs/EXTRACTION.md`

## Verified current behavior

- Branch `new-extraction-pipeline` @ `ed02274`; M07k merged (`aa4a19a` + docs merge). VERIFIED (Explorer).
- `CANDIDATE_PERSISTENCE_SPECS` has exactly six entries ending with `UNDERWRITER_NAME_SPEC`; no `NAIC_NUMBER_SPEC` / `persist_naic_number_candidates`. VERIFIED.
- Hook is fully field-generic: appending a spec is the **only** integration step. VERIFIED.
- M07k module exports everything `FieldExtractorSpec` needs; evidence-ref format matches writer regex. VERIFIED.
- Flags: reuse `CANDIDATE_PERSISTENCE_MODE` only (`disabled|shadow`, default disabled); no new flags. VERIFIED.
- Test coupling — exactly three existing assertions count field totals and must evolve **6→7**:
  1. `test_shadow_save_persists_candidates_and_evidence` :683 — `field_extractor` run count `== 6`;
  2. `test_shadow_save_emits_per_field_telemetry` :1398,:1418 — `len(outcomes) == 6`, run count `== 6`; add `outcomes[6]` NAIC identity;
  3. `test_core_dependency_emits_skip_per_field` :1461–1477 — `len(outcomes) == 6`, six-field name set.
  VERIFIED. Unaffected by design: `test_idempotent_rewrite_clears_all_four_fields`, `test_idempotent_rewrite_clears_all_five_fields`, `test_idempotent_rewrite_clears_all_six_fields` (leave unmodified).
- `naic_number` is **not** in `SENSITIVE_KEYS`; persistence telemetry must stay value-free via allowlist + forbidden-key tests (same discipline as M07j/M07k). VERIFIED.
- Docs lag: `docs/EXTRACTION.md` persistence section + `.env.example` still say six fields; shadow section already documents seven in-memory fields including `policy.naic_number`. CONFLICT (Worker must update persistence docs).
- Known limitation this packet resolves: naic-number candidates exist only in memory (M07k); D-M07K-1 deferred persistence to M07l.

## Objective

> After a successful job-mediated save with `DOCUMENT_CORE_PERSISTENCE_MODE=shadow` and
> `CANDIDATE_PERSISTENCE_MODE=shadow`, when the document-core writer reports `persisted`,
> the saved document has **seven** `pipeline_component_runs` rows of `component_type="field_extractor"`
> (one per extractor implementation), naic-number `extraction_candidates` rows (valid and
> invalid, with validation columns) alongside the existing policy-number / effective-date /
> expiration-date / insured-name / carrier-name / underwriter-name rows, and
> `extraction_candidate_evidence` rows linked to the just-written regions for every resolvable
> naic-number evidence ref — with exactly one value-free `candidate_persistence_observed`
> event per field (seven per save, including gated skips), idempotent on re-save, invisible
> when disabled, and unable to fail or alter the save in any flag state or failure mode.

## Implementation steps (for Luna Worker)

1. Confirm base: on/from `new-extraction-pipeline` @ `ed02274`; create `extract/07l-naic-persistence`. Confirm `modules/extraction/naic_number_candidates.py` exists and `NAIC_NUMBER_SPEC` does not. Abort if NAIC module missing or `NAIC_NUMBER_SPEC` already present.
2. In `core/application/candidate_persistence.py` only:
   - import naic_number symbols (mirror underwriter_name import block at lines 78–86);
   - add `_naic_number_extract` / `_naic_number_validate` / `_naic_number_normalize` call-time global-lookup wrappers (mirror lines 181–193);
   - add `NAIC_NUMBER_SPEC` (mirror `UNDERWRITER_NAME_SPEC` at lines 246–254);
   - append it as **seventh** entry in `CANDIDATE_PERSISTENCE_SPECS` after `UNDERWRITER_NAME_SPEC`;
   - add `persist_naic_number_candidates` thin wrapper (mirror lines 443–457).
3. Confirm `git diff -- core/application/extraction_jobs.py` is empty (stop if not). Confirm `git diff -- core/telemetry.py` is empty (stop if not — D-M07L-9). Confirm zero diff on `modules/extraction/naic_number_candidates.py`, `core/application/naic_number_shadow.py`, `core/extraction_service.py`, `core/application/document_core_persistence.py`, `utils/naic_utils.py`, `tests/test_naic_number_shadow.py`. Confirm `candidate_persistence.py` has **no** `utils.naic_utils` import.
4. Extend `tests/test_candidate_persistence.py`:
   - apply **only** the three documented 6→7 assertion evolutions;
   - add M07j-mirror naic_number block (success, empty component-run, invalid `wrong_length` and/or `invalid_characters`, unresolved evidence, tenant mismatch, field independence with naic failure, telemetry identity with `naic_number` in forbidden keys);
   - add **new** `test_idempotent_rewrite_clears_all_seven_fields` (do **not** modify four-/five-/six-field idempotency tests);
   - unit fixtures via `_representation_with_words("NAIC", "Number", "24260")` (normalized `"24260"`); leading-zero `"01234"` preserved; invalid short `"1234"` → `wrong_length`; invalid `"ABCDE"` → `invalid_characters`.
5. Docs: update `docs/EXTRACTION.md` persistence section heading/content → include M07l / seven fields / seven events per save / add `naic_number_label_extractor` + `policy.naic_number`; `.env.example` `CANDIDATE_PERSISTENCE_MODE` comment only (add `policy.naic_number`); create ExecPlan `docs/execplans/insurance_document_intelligence_m07l_naic_number_persistence.md` + README index row after M07k; persist this packet at `.agent/task_packets/m07l_naic_number_persistence.md` after approval recording; update `tests/test_candidate_persistence.py` module docstring to mention M07l.
6. Run verification commands; fill Worker handoff; do **not** merge to NEP, open NEP PR, plan form/VIN/M08, or promote authority.

## Scope

Allowed files/modules:

- `core/application/candidate_persistence.py` — import M07k module; wrappers; `NAIC_NUMBER_SPEC`; append to `CANDIDATE_PERSISTENCE_SPECS`; `persist_naic_number_candidates`
- `tests/test_candidate_persistence.py` — naic_number mirror cases; exactly three documented assertion evolutions; module docstring M07l mention
- `docs/EXTRACTION.md` — persistence section heading/content → include M07l; six→seven fields; per-save event count seven; mention NAIC digit strings in value columns alongside policy_number
- `docs/execplans/insurance_document_intelligence_m07l_naic_number_persistence.md` (new) + `docs/execplans/README.md` (index row after M07k)
- `.agent/task_packets/m07l_naic_number_persistence.md` (this packet; write on/after approval recording)
- `.env.example` — comment-only: `CANDIDATE_PERSISTENCE_MODE` now persists seven fields including `policy.naic_number` (no new variables)

Expected additions: exactly the interfaces below; nothing else.

**No changes** to: `core/application/extraction_jobs.py`, `core/application/document_core_persistence.py`, `modules/extraction/naic_number_candidates.py`, `core/application/naic_number_shadow.py`, `core/extraction_service.py`, `core/telemetry.py`, `utils/naic_utils.py`, other field shadow/candidate modules, `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`, `tests/test_naic_number_shadow.py`, `tests/test_underwriter_name_shadow.py`, stale prior ExecPlan Outcomes (docs-hygiene follow-on outside this packet).

## Non-goals

Do not:

- extract, shadow, or persist form number, VIN, `business_name`, or any other new field;
- reopen or broaden M07k NAIC label rules, digit normalize, or registry behavior;
- call `utils.naic_utils.normalize_policy_naic_fields` / `resolve_naic_number` from candidate persistence (registry path stays separate; divergence vs label-only candidates is intentional measurement — R5);
- write `extracted_fields.selected_candidate_id` or any resolution column (M08);
- add new feature flags, `RuntimeSettings` fields, or platform-config changes;
- modify `extraction_jobs.py` — required hook changes are a **stop condition**;
- modify `core/telemetry.py` / add `naic_number` to `SENSITIVE_KEYS` (D-M07L-9);
- change `_delete_document_core_rows`;
- modify the M07k in-memory shadow, its extractor module, telemetry, or `tests/test_naic_number_shadow.py`;
- re-parse the document;
- persist region text, matched snippets, or new text columns — only M05 `raw_value`/`normalized_value`;
- invent `region_id` values or synthesize evidence for unresolved refs;
- log or emit `naic_number`, raw/normalized values, or NAIC digit strings in telemetry;
- hook the Streamlit direct save path;
- add a migration or alter any table;
- introduce a dynamic registry, shared region-index cache, or multi-field planner (M08);
- add OCR, providers, retries, caching, or escalation;
- change canonical save behavior or remove the Gemini baseline;
- plan form / VIN / M08 / authority promotion.

## Architecture invariants

- Provider outputs map into provider-neutral contracts — writer consumes `DocumentRepresentation` and M02 candidate types only.
- Missing evidence does not become invented data — unresolved refs skipped and counted; candidate with zero resolvable refs still persists.
- Competing candidates are preserved — all candidates persist, valid and invalid.
- New behavior defaults to disabled; shadow never alters save result, disposition, message, or policy data.
- Field independence: naic-number persist failure never affects the other six fields (separate SAVEPOINTs) — re-proven by tests.
- Previous extraction and policy history remain immutable.
- No external calls; write phase is DB-only over the pre-save parse.
- Tenant boundaries: all rows copy `document.tenant_id`; writer refuses cross-tenant writes per field.
- Old Alembic revisions are immutable (no migration).
- `modules/extraction` gains no `core/application` import; `candidate_persistence` gains no `utils.naic_utils` import.
- NAIC digit semantics remain extractor-owned (D-M07K-5); persistence must not reopen normalize/registry rules.

## Expected interfaces

```python
# core/application/candidate_persistence.py — additions only; no existing symbol changes

from modules.extraction.naic_number_candidates import (
    CONFIGURATION_FINGERPRINT as NAIC_NUMBER_CONFIGURATION_FINGERPRINT,
    NAIC_NUMBER_EXTRACTOR_NAME,
    NAIC_NUMBER_EXTRACTOR_VERSION,
    NAIC_NUMBER_FIELD,
    extract_naic_number_candidates,
    normalize_naic_number,
    validate_naic_number_candidate,
)

def _naic_number_extract(representation): ...   # call-time global lookup
def _naic_number_validate(candidate): ...
def _naic_number_normalize(value): ...

NAIC_NUMBER_SPEC = FieldExtractorSpec(
    field_name=NAIC_NUMBER_FIELD,
    extractor_name=NAIC_NUMBER_EXTRACTOR_NAME,
    extractor_version=NAIC_NUMBER_EXTRACTOR_VERSION,
    configuration_fingerprint=NAIC_NUMBER_CONFIGURATION_FINGERPRINT,
    extract=_naic_number_extract,
    validate=_naic_number_validate,
    normalize=_naic_number_normalize,
)

CANDIDATE_PERSISTENCE_SPECS: tuple[FieldExtractorSpec, ...] = (
    POLICY_NUMBER_SPEC,
    EFFECTIVE_DATE_SPEC,
    EXPIRATION_DATE_SPEC,
    INSURED_NAME_SPEC,
    CARRIER_NAME_SPEC,
    UNDERWRITER_NAME_SPEC,
    NAIC_NUMBER_SPEC,  # seventh (D-M07L-3)
)

def persist_naic_number_candidates(session, *, document, extraction_run_id, representation):
    """Thin wrapper delegating with NAIC_NUMBER_SPEC."""
```

No `extraction_jobs.py` interface changes. No `core/telemetry.py` changes. No `utils/naic_utils.py` changes.

## Database impact

- New migration required: **no** — seventh writer over existing M05 tables (`pipeline_component_runs`, `extraction_candidates`, `extraction_candidate_evidence`).
- Rows per shadowed save (both flags on, core persisted): 7 `field_extractor` component runs; candidates/evidence for all seven fields.
- Delete order: **unchanged** (unfiltered by field/implementation).
- Backfill: none. Upgrade/downgrade: n/a.
- Tenant isolation: identical to M06c/M07j; assert consistency for naic_number rows.
- Binary/artifact handling: none.
- **PII/commercial-identifier note:** `raw_value`/`normalized_value` will durably store NAIC digit strings when shadow is on — accepted M05 pattern (same as policy_number); retention/access unchanged from other candidate rows. Distinct from `policies.naic_number` registry-resolved column.

## Feature flags and authority

- Flag: **reuse `CANDIDATE_PERSISTENCE_MODE`** (`disabled|shadow`, default `disabled`); no new flags (D-M07L-2).
- Disabled: no candidate queries/writes/events for any field; save byte-identical to NEP tip `ed02274`.
- Shadow: rows written post-save in caller's UoW, one SAVEPOINT per field; save outcome identical whether each writer succeeds/skips/fails.
- Hard dependency: all fields require same-save core `persisted`; else each emits `regions_missing` skip (seven skip events).
- Independent of `CANDIDATE_GENERATION_MODE` (save-time persistence does not require generation shadow).
- Operator-visible delta when already on persistence shadow: one additional value-free event per save + naic_number rows on next save.
- Promotion not included: nothing reads these rows; Gemini remains sole authority.

## Security

- NAIC codes are commercial identifiers. Values stored **only** in M05 `raw_value`/`normalized_value` — nowhere in telemetry, logs, or exception paths.
- Telemetry allowlist unchanged key-for-key; tests must forbid `naic_number`, `raw_value`, `normalized_value`, `text`, `snippet`, `filename`, `content` in metadata.
- **D-M07L-9:** do **not** add `naic_number` to `core/telemetry.py` `SENSITIVE_KEYS` in this slice (zero `telemetry.py` diff). Value-free discipline is enforced by allowlist + forbidden-key tests (extends D-M07K-7 / D-M07J-9).
- No new secrets, providers, artifact reads, retention surface, or authorization change; tenant-scoped rows as all M05 candidates.

## Cost/latency

- Zero provider calls; `estimated_cost_usd = 0.0`.
- No additional parse: extractor runs over representation already produced pre-save.
- Incremental cost: one pure-function naic_number extraction + seventh region-index build (M07b R5 / M07j R5 carry-over; consolidation = M08) + inserts. Measured via per-field `duration_ms`.

## Telemetry

One `candidate_persistence_observed` event **per field** per shadow attempt (**seven** per save; none when disabled), including gated skips. Allowlist identical to M06c/M07j. Emission failures swallowed. **Behavior delta vs M07j:** seven events per shadowed save instead of six.

## Docs / ExecPlan

- Update `docs/EXTRACTION.md` persistence section: heading adds M07l; six→seven extractor implementations and field list; “all six fields” → “all seven fields”; “six per shadowed save” → “seven”; note NAIC digit strings in value columns.
- Update `.env.example` comment for `CANDIDATE_PERSISTENCE_MODE` to list `policy.naic_number`.
- Create living ExecPlan with Progress, Approval record (after Approve), Decision Log D-M07L-1..11, Validation, Rollback, Related.
- Add README index row after M07k.
- Do **not** rewrite prior ExecPlan Outcomes staleness in this packet.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (both flags shadow) | integration | 7 `field_extractor` runs with distinct identities; candidates + evidence for fields present on PDF; seven events; save unchanged |
| Direct-writer success | unit | `persist_naic_number_candidates` writes component run (NAIC identity), candidates with normalized digits (e.g. `24260`, leading-zero `01234`), region-linked evidence |
| Empty/missing (no NAIC label) | unit | naic outcome `persisted` with `candidate_count == 0`; component run exists; other fields unaffected |
| Invalid candidate (`wrong_length` / `invalid_characters`) | unit | invalid row persisted with correct `validation_reason_code`; competing values persist as separate rows |
| Duplicate/idempotent (re-save) | unit | **new** `test_idempotent_rewrite_clears_all_seven_fields`; shared delete clears all seven; second-save values present; **zero delete-order code change**; leave four-/five-/six-field idempotency tests unmodified |
| Feature flag disabled | integration | zero candidate writes/events; existing disabled test passes untouched |
| Core-persist dependency | integration | core ≠ `persisted` → seven skip events (`regions_missing`) with per-field identity (evolution 3) |
| Field independence | integration | injected naic extractor failure → its outcome `failed`, SAVEPOINT rolled back, zero naic rows/run; other six fields + save unaffected |
| Unresolved evidence ref | unit | monkeypatch `extract_naic_number_candidates`; unresolved ref skipped/counted; candidate persists; no invented `region_id` |
| Tenant mismatch | unit | refuse rows; outcome carries naic identity |
| Baseline unchanged | regression | save disposition/message/policy_id identical; M07k shadow tests untouched |
| Evidence integrity / value-free telemetry | assertion | evidence resolves via (page, word, reading_order); `test_telemetry_identity_from_naic_number_outcome` forbids `naic_number` + value keys; allowlist unchanged; `SENSITIVE_KEYS` unchanged |
| Migration | n/a | no schema change |

**Exactly three permitted evolutions of existing assertions** (list in PR description; anything further is a stop condition):
1. `test_shadow_save_persists_candidates_and_evidence` (:683): run count `6` → `7`.
2. `test_shadow_save_emits_per_field_telemetry` (:1398–1418): `len(outcomes)` `6` → `7`; add seventh-position NAIC field/extractor identity (`outcomes[6]`); run count `6` → `7`.
3. `test_core_dependency_emits_skip_per_field` (:1461–1477): `len(outcomes)` `6` → `7`; field-name set and per-index identity gain `policy.naic_number` / `NAIC_NUMBER_FIELD`.

No other existing test in `tests/test_candidate_persistence.py` (or M04/M06/M07 suites, including `tests/test_naic_number_shadow.py`) may be modified or weakened.

## Verification commands

```text
pytest tests/test_candidate_persistence.py -v
pytest tests/test_naic_number_shadow.py tests/test_underwriter_name_shadow.py tests/test_carrier_name_shadow.py tests/test_insured_name_shadow.py tests/test_expiration_date_shadow.py tests/test_effective_date_shadow.py tests/test_policy_number_shadow.py tests/test_document_core_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
git diff -- core/application/extraction_jobs.py   # must be empty
git diff -- core/telemetry.py                     # must be empty
git diff -- modules/extraction/naic_number_candidates.py  # must be empty
git diff -- core/application/naic_number_shadow.py        # must be empty
git diff -- core/extraction_service.py                    # must be empty
git diff -- utils/naic_utils.py                           # must be empty
```

No migration commands. Live accuracy intentionally skipped.

## Acceptance criteria

Packet-specific:

- [ ] `persist_naic_number_candidates` writes its own `field_extractor` component run (naic-number identity), all candidates with validation columns, and region-linked evidence, only when the same save's core outcome is `persisted`.
- [ ] `core/application/extraction_jobs.py` has **zero diff**.
- [ ] `core/telemetry.py` has **zero diff** (no `SENSITIVE_KEYS` change).
- [ ] `utils/naic_utils.py` has **zero diff**; `candidate_persistence.py` has no `utils.naic_utils` import.
- [ ] Policy-number, effective-date, expiration-date, insured-name, carrier-name, and underwriter-name behavior invisible to the change: wrappers/specs/existing unit tests pass unmodified (except the three documented evolutions).
- [ ] Per-field independence proven for the new field; existing independence tests pass unmodified.
- [ ] One event per field in every shadow attempt (seven per save), including gated skips; identity field-correct; allowlist unchanged; **no** `naic_number`/value/text leakage (tested).
- [ ] Re-save idempotency for all seven fields with **zero** changes to `_delete_document_core_rows`.
- [ ] No `extracted_fields` resolution column written; no new flags; no migration; form/VIN untouched.
- [ ] Only the three documented existing-assertion evolutions occur.
- [ ] Milestone branch based on NEP tip `ed02274` (`extract/07l-naic-persistence`).

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet (`docs/EXTRACTION.md`, ExecPlan, README index, `.env.example` comment).
- [ ] Rollback steps below remain accurate after the change.

## Stop conditions

Stop and report when:

- repository contradicts this packet (`NAIC_NUMBER_SPEC` already exists, hook needs changes, delete filters by field, evidence-ref formats diverge, M07k module missing on base);
- an old migration would need editing, or any schema change becomes necessary;
- authority would change (anything reads candidate rows for canonical decisions);
- append cannot be absorbed without modifying existing tests beyond the three documented evolutions;
- scope pressure adds form/VIN, another field, registry lookup from persistence, region-index sharing, resolution persistence, review UI, M08, SENSITIVE_KEYS expansion, or NAIC label-rule edits;
- `extraction_jobs.py`, `telemetry.py`, or `utils/naic_utils.py` would need a non-empty diff;
- rollback cannot be defined.

## Rollback

- Runtime: set `CANDIDATE_PERSISTENCE_MODE=disabled` — disables persistence for **all seven** fields (single lever; D-M07L-8).
- Data: inert shadow rows; optional FK-order delete unchanged from M06c.
- Code: revert milestone branch; restores six-field spec tuple. Stale NAIC rows cleared by next re-save shared delete.
- Gemini baseline untouched throughout.
- No migration to reverse.

## Decision Log (proposed for approval)

- **D-M07L-1 — Pure spec append; zero hook changes.** Required `extraction_jobs.py` diff is a stop condition. (Mirrors D-M07J-1.)
- **D-M07L-2 — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save `persisted` core outcome.** No new flags.
- **D-M07L-3 — Append order: naic_number seventh**, after policy number, effective date, expiration date, insured name, carrier name, underwriter name. Skip/event ordering follows tuple order.
- **D-M07L-4 — Call-time global-lookup wrappers** (`_naic_number_extract/_validate/_normalize`) so monkeypatches of `core.application.candidate_persistence.extract_naic_number_candidates` work.
- **D-M07L-5 — One event per field including gated skips → seven events per shadowed save.** Value-free delta vs M07j's six.
- **D-M07L-6 — Zero changes to `_delete_document_core_rows`.** Unfiltered deletes already cover a seventh field.
- **D-M07L-7 — Extend `tests/test_candidate_persistence.py`; exactly three documented 6→7 evolutions; add new seven-field idempotency test; leave `test_idempotent_rewrite_clears_all_four_fields`, `test_idempotent_rewrite_clears_all_five_fields`, and `test_idempotent_rewrite_clears_all_six_fields` unmodified.** (Mirrors M07j's add-not-mutate pattern.)
- **D-M07L-8 — No per-field rollback lever.** Disabling the flag disables all seven fields.
- **D-M07L-9 — Value-free persistence telemetry without `SENSITIVE_KEYS` change:** durable storage only in M05 value columns; telemetry/tests forbid `naic_number` and value keys; `core/telemetry.py` remains zero-diff (extends D-M07K-7 / D-M07J-9).
- **D-M07L-10 — Branch base is NEP tip `ed02274`.** Milestone branch `extract/07l-naic-persistence` cut directly from `new-extraction-pipeline` (M07k already merged; no stacked-branch hold). Worker does not merge to NEP.
- **D-M07L-11 — No registry lookup from candidate persistence; form/VIN remain out of scope.** Persistence must not import `utils.naic_utils` or reopen M07k label/digit rules (extends D-M07K-5 / D-M07K-8). Save-time `policies.naic_number` registry resolution may diverge from label-only candidates — intentional measurement, not a defect to fix here.

## Known risks

- **R1:** NAIC digit strings durably stored in `extraction_candidates` when persistence shadow on — accepted M05 pattern; document at approval; shadow-only authority.
- **R2:** Telemetry leakage — mitigated by allowlist + forbidden-key assertions including `naic_number` (without SENSITIVE_KEYS membership).
- **R3:** Three permitted test evolutions could mask regression — Reviewer diffs against exactly those three.
- **R4:** Operators already on `CANDIDATE_PERSISTENCE_MODE=shadow` see a seventh event + naic rows immediately — confirm at approval.
- **R5:** Save-time registry-resolved `policies.naic_number` vs label-only extractor candidates may diverge — intentional; do not “fix” by calling registry from persistence.
- **R6:** Region index built seven times per save — accepted M07b/M07j R5 carry-over; M08 concern.
- **R7:** Integration PDFs without NAIC labels still yield empty seventh component run — count-based assertions remain valid (M07j empty-underwriter precedent).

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
12. Next bounded task → **form-number in-memory shadow** (not authorized here)

Follow-ons (not in this packet): human merge of M07l → NEP; form shadow → form persistence; VIN; M08 resolver persistence; authority promotion.

---

**APPROVAL GATE (parent):** AskUserQuestion — `Approve packet` / `Request changes` / `Block`. On Approve only: write `.agent/task_packets/m07l_naic_number_persistence.md` + ExecPlan companion, record `approval_record_path`, then spawn Worker. **Implementation authorized: no** until that gate clears.
