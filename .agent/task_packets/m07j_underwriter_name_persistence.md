# Task Packet — M07j Underwriter-Name Candidate and Evidence Persistence

Status: **APPROVED — implementation authorized (2026-08-07).**

Cut milestone branch `extract/07j-underwriter-name-persistence` from `new-extraction-pipeline` tip `63cc209` (post-M07i merge). Do **not** cut from a stacked hold branch. Worker must not merge to NEP, open authority promotion, or start NAIC/form/VIN/M08.

## Task identity

- Milestone: M07 — Scalar extractors (slice J: save-time persistence for `policy.underwriter_name`, completing the M07i field through the M06c/M07b/M07d/M07f/M07h persistence leg)
- Task: When `CANDIDATE_PERSISTENCE_MODE=shadow` and the document-core writer reports `persisted` in the same save, additionally run the M07i deterministic underwriter-name extractor over the already-parsed representation and durably write a sixth `field_extractor` component run, all underwriter-name candidates (valid and invalid) with validation columns, and evidence rows linked to the freshly written `document_regions` — as the sixth entry of the existing per-field loop, in its own SAVEPOINT and containment boundary, one value-free telemetry event per field, never able to fail the save.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `63cc209`; includes merged M07i)
- Milestone branch: `extract/07j-underwriter-name-persistence`
- Authority effect: `shadow` (persistence-only observation; canonical save semantics unchanged; nothing reads these rows)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Approval gate

- **Approved by:** user (chat: "Approve")
- **Approved at:** 2026-08-07
- **Approval evidence:** plan workflow `wfr_c1414037`; user reply Approve in parent thread
- **Implementation authorized:** **yes** — Worker may cut `extract/07j-underwriter-name-persistence` from NEP @ `63cc209` and implement this packet only.

## Required reading

1. `AGENTS.md` — M07 scalars, feature flags, database evolution, security, insurance-domain invariants
2. Accepted ADRs/decisions: ADR-0001 (document identity at save time, inherited); D-M06C-1..11; D-M07B-1..9; D-M07D-1..9; D-M07F-1..10; D-M07H-1..11 (persistence conventions this packet extends); D-M07I-1 (persistence deferred to M07j); D-M07I-3 (dotted field path `policy.underwriter_name`); D-M07I-7 (value-free telemetry); D-M07I-8 (carrier mutual exclusion)
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07j_underwriter_name_persistence.md` (companion; Worker instantiates Progress after approval)
4. Architecture roadmap: §12.4 Phase 3 — "Persist all candidates and evidence in shadow mode; continue using current canonical result"
5. Prior packets (clone structure from M07h):
   - `.agent/task_packets/m07h_carrier_name_persistence.md` — **canonical persistence-slice template**
   - `.agent/task_packets/m07i_underwriter_name_shadow.md` — defers persistence to this slice (line ~459)
6. Explorer handoff: `M07j-explorer-001` (NEP tip `63cc209`; recommend sixth-spec append; NAIC/form/VIN deferred)
7. Relevant implementation files:
   - `core/application/candidate_persistence.py` — **the only runtime file that changes**: `FieldExtractorSpec`, wrapper pattern, five existing specs, `CANDIDATE_PERSISTENCE_SPECS` (5 entries ending `CARRIER_NAME_SPEC`), generic `persist_field_candidates`, thin wrappers
   - `core/application/extraction_jobs.py` — **no changes**: `_maybe_persist_candidates_after_save` iterates `CANDIDATE_PERSISTENCE_SPECS` generically; skip/telemetry already per-spec
   - `core/application/document_core_persistence.py` — **no changes**: `_delete_document_core_rows` deletes all candidates and all `field_extractor` runs unfiltered
   - `modules/extraction/underwriter_name_candidates.py` — M07i module (**no changes**): `extract_underwriter_name_candidates`, `validate_underwriter_name_candidate`, `normalize_underwriter_name`, `UNDERWRITER_NAME_FIELD`, `UNDERWRITER_NAME_EXTRACTOR_NAME`/`_VERSION`, `CONFIGURATION_FINGERPRINT`; evidence-ref `page=<n>;word=<reading_order>` matches writer `_EVIDENCE_REF_RE`; validation codes `parseable_name` / `empty_value` / `too_short` / `too_long` / `implausible_charset`
   - `core/application/underwriter_name_shadow.py`, `core/extraction_service.py` — **out of scope** (in-memory generation already landed in M07i)
   - `core/telemetry.py` — **no changes** (D-M07J-9)
8. Relevant tests: `tests/test_candidate_persistence.py` (M07h carrier_name mirror block ~2518–3081); `tests/test_underwriter_name_shadow.py` (Underwritten/by/United fixtures; must remain untouched)
9. Database/security docs: `docs/DATABASE.md`, `docs/SECURITY.md`, `docs/EXTRACTION.md`

## Verified current behavior

- Branch `new-extraction-pipeline` @ `63cc209`; M07i merged (`6557d8e` + merge docs). VERIFIED.
- `CANDIDATE_PERSISTENCE_SPECS` has exactly five entries ending with `CARRIER_NAME_SPEC`; no `UNDERWRITER_NAME_SPEC`. VERIFIED.
- Hook is fully field-generic: appending a spec is the **only** integration step. VERIFIED.
- M07i module exports everything `FieldExtractorSpec` needs; evidence-ref format matches writer regex. VERIFIED.
- Flags: reuse `CANDIDATE_PERSISTENCE_MODE` only (`disabled|shadow`, default disabled); no new flags. VERIFIED.
- Test coupling — exactly three existing assertions count field totals and must evolve **5→6**:
  1. `test_shadow_save_persists_candidates_and_evidence` :676 — `field_extractor` run count `== 5`;
  2. `test_shadow_save_emits_per_field_telemetry` :1391,:1409 — `len(outcomes) == 5`, run count `== 5`; add `outcomes[5]` underwriter identity;
  3. `test_core_dependency_emits_skip_per_field` :1452–1458 — `len(outcomes) == 5`, five-field name set.
  VERIFIED. Unaffected by design: `test_idempotent_rewrite_clears_all_four_fields`, `test_idempotent_rewrite_clears_all_five_fields` (call wrappers directly / leave unmodified).
- `underwriter_name` is **not** in `SENSITIVE_KEYS`; persistence telemetry must stay value-free via allowlist + forbidden-key tests (same discipline as M07h/M07i). VERIFIED.
- Docs lag: `docs/EXTRACTION.md` persistence section + `.env.example` still say five fields; shadow section already documents six in-memory fields. CONFLICT (Worker must update persistence docs).
- Known limitation this packet resolves: underwriter-name candidates exist only in memory (M07i); D-M07I-1 deferred persistence to M07j.

## Objective

> After a successful job-mediated save with `DOCUMENT_CORE_PERSISTENCE_MODE=shadow` and
> `CANDIDATE_PERSISTENCE_MODE=shadow`, when the document-core writer reports `persisted`,
> the saved document has **six** `pipeline_component_runs` rows of `component_type="field_extractor"`
> (one per extractor implementation), underwriter-name `extraction_candidates` rows (valid and
> invalid, with validation columns) alongside the existing policy-number / effective-date /
> expiration-date / insured-name / carrier-name rows, and `extraction_candidate_evidence` rows
> linked to the just-written regions for every resolvable underwriter-name evidence ref — with
> exactly one value-free `candidate_persistence_observed` event per field (six per save,
> including gated skips), idempotent on re-save, invisible when disabled, and unable to fail
> or alter the save in any flag state or failure mode.

## Implementation steps (for Luna Worker)

1. Confirm base: on/from `new-extraction-pipeline` @ `63cc209`; create `extract/07j-underwriter-name-persistence`. Confirm `modules/extraction/underwriter_name_candidates.py` exists and `UNDERWRITER_NAME_SPEC` does not. Abort if underwriter module missing or `UNDERWRITER_NAME_SPEC` already present.
2. In `core/application/candidate_persistence.py` only:
   - import underwriter_name symbols (mirror carrier_name import block at lines 51–59);
   - add `_underwriter_name_extract` / `_underwriter_name_validate` / `_underwriter_name_normalize` call-time global-lookup wrappers (mirror lines 157–169);
   - add `UNDERWRITER_NAME_SPEC` (mirror `CARRIER_NAME_SPEC` at lines 212–220);
   - append it as **sixth** entry in `CANDIDATE_PERSISTENCE_SPECS` after `CARRIER_NAME_SPEC`;
   - add `persist_underwriter_name_candidates` thin wrapper (mirror lines 391–405).
3. Confirm `git diff -- core/application/extraction_jobs.py` is empty (stop if not). Confirm `git diff -- core/telemetry.py` is empty (stop if not — D-M07J-9). Confirm zero diff on `modules/extraction/underwriter_name_candidates.py`, `core/application/underwriter_name_shadow.py`, `core/extraction_service.py`, `core/application/document_core_persistence.py`, `tests/test_underwriter_name_shadow.py`.
4. Extend `tests/test_candidate_persistence.py`:
   - apply **only** the three documented 5→6 assertion evolutions;
   - add M07h-mirror underwriter_name block (success, empty component-run, invalid too_short, unresolved evidence, tenant mismatch, field independence with underwriter failure, telemetry identity with `underwriter_name` in forbidden keys);
   - add **new** `test_idempotent_rewrite_clears_all_six_fields` (do **not** modify `test_idempotent_rewrite_clears_all_four_fields` or `test_idempotent_rewrite_clears_all_five_fields`);
   - unit fixtures via `_representation_with_words("Underwritten", "by", "United", "Financial", "Casualty", "Company")` (normalized `united financial casualty company`); compact variants `("Underwriter", "United", "Financial")` / `("Underwrittenby:", "United", "Financial")`; invalid `"A"` for too_short.
5. Docs: update `docs/EXTRACTION.md` persistence section heading/content → include M07j / six fields / six events per save / add `underwriter_name_label_extractor` + `policy.underwriter_name`; `.env.example` `CANDIDATE_PERSISTENCE_MODE` comment only (add `policy.underwriter_name`); create ExecPlan `docs/execplans/insurance_document_intelligence_m07j_underwriter_name_persistence.md` + README index row after M07i; persist this packet at `.agent/task_packets/m07j_underwriter_name_persistence.md` after approval recording.
6. Run verification commands; fill Worker handoff; do **not** merge to NEP, open NEP PR, plan NAIC/form/VIN/M08, or promote authority.

## Scope

Allowed files/modules:

- `core/application/candidate_persistence.py` — import M07i module; wrappers; `UNDERWRITER_NAME_SPEC`; append to `CANDIDATE_PERSISTENCE_SPECS`; `persist_underwriter_name_candidates`
- `tests/test_candidate_persistence.py` — underwriter_name mirror cases; exactly three documented assertion evolutions
- `docs/EXTRACTION.md` — persistence section heading/content → include M07j; five→six fields; per-save event count six; mention underwriter legal-entity strings in value columns alongside insured/carrier
- `docs/execplans/insurance_document_intelligence_m07j_underwriter_name_persistence.md` (new) + `docs/execplans/README.md` (index row after M07i)
- `.agent/task_packets/m07j_underwriter_name_persistence.md` (this packet; write on/after approval recording)
- `.env.example` — comment-only: `CANDIDATE_PERSISTENCE_MODE` now persists six fields including `policy.underwriter_name` (no new variables)

Expected additions: exactly the interfaces below; nothing else.

**No changes** to: `core/application/extraction_jobs.py`, `core/application/document_core_persistence.py`, `modules/extraction/underwriter_name_candidates.py`, `core/application/underwriter_name_shadow.py`, `core/extraction_service.py`, `core/telemetry.py`, other field shadow/candidate modules, `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`, `tests/test_underwriter_name_shadow.py`, `tests/test_carrier_name_shadow.py`, stale M07h ExecPlan Outcomes (docs-hygiene follow-on outside this packet).

## Non-goals

Do not:

- extract, shadow, or persist NAIC, form number, VIN, `business_name`, or any other new field;
- reopen or broaden M07i underwriter label rules or M07g/M07h carrier label rules;
- treat carrier/insurer labels as underwriter labels (mutual exclusion stays in extractor; persistence only appends spec);
- write `extracted_fields.selected_candidate_id` or any resolution column (M08);
- add new feature flags, `RuntimeSettings` fields, or platform-config changes;
- modify `extraction_jobs.py` — required hook changes are a **stop condition**;
- modify `core/telemetry.py` / add `underwriter_name` to `SENSITIVE_KEYS` (D-M07J-9);
- change `_delete_document_core_rows`;
- modify the M07i in-memory shadow, its extractor module, telemetry, or `tests/test_underwriter_name_shadow.py`;
- re-parse the document;
- persist region text, matched snippets, or new text columns — only M05 `raw_value`/`normalized_value`;
- invent `region_id` values or synthesize evidence for unresolved refs;
- log or emit `underwriter_name`, raw/normalized values, or underwriter text in telemetry;
- hook the Streamlit direct save path;
- add a migration or alter any table;
- introduce a dynamic registry, shared region-index cache, or multi-field planner (M08);
- add OCR, providers, retries, caching, or escalation;
- change canonical save behavior or remove the Gemini baseline;
- fix stale M07h ExecPlan Outcomes text (out of scope);
- plan NAIC / form / VIN / M08 / authority promotion.

## Architecture invariants

- Provider outputs map into provider-neutral contracts — writer consumes `DocumentRepresentation` and M02 candidate types only.
- Missing evidence does not become invented data — unresolved refs skipped and counted; candidate with zero resolvable refs still persists.
- Competing candidates are preserved — all candidates persist, valid and invalid.
- New behavior defaults to disabled; shadow never alters save result, disposition, message, or policy data.
- Field independence: underwriter-name persist failure never affects the other five fields (separate SAVEPOINTs) — re-proven by tests.
- Previous extraction and policy history remain immutable.
- No external calls; write phase is DB-only over the pre-save parse.
- Tenant boundaries: all rows copy `document.tenant_id`; writer refuses cross-tenant writes per field.
- Old Alembic revisions are immutable (no migration).
- `modules/extraction` gains no `core/application` import.
- Carrier/underwriter mutual exclusion remains extractor-owned (D-M07I-8); persistence must not reopen label rules.

## Expected interfaces

```python
# core/application/candidate_persistence.py — additions only; no existing symbol changes

from modules.extraction.underwriter_name_candidates import (
    CONFIGURATION_FINGERPRINT as UNDERWRITER_NAME_CONFIGURATION_FINGERPRINT,
    UNDERWRITER_NAME_EXTRACTOR_NAME,
    UNDERWRITER_NAME_EXTRACTOR_VERSION,
    UNDERWRITER_NAME_FIELD,
    extract_underwriter_name_candidates,
    normalize_underwriter_name,
    validate_underwriter_name_candidate,
)

def _underwriter_name_extract(representation): ...   # call-time global lookup
def _underwriter_name_validate(candidate): ...
def _underwriter_name_normalize(value): ...

UNDERWRITER_NAME_SPEC = FieldExtractorSpec(
    field_name=UNDERWRITER_NAME_FIELD,
    extractor_name=UNDERWRITER_NAME_EXTRACTOR_NAME,
    extractor_version=UNDERWRITER_NAME_EXTRACTOR_VERSION,
    configuration_fingerprint=UNDERWRITER_NAME_CONFIGURATION_FINGERPRINT,
    extract=_underwriter_name_extract,
    validate=_underwriter_name_validate,
    normalize=_underwriter_name_normalize,
)

CANDIDATE_PERSISTENCE_SPECS: tuple[FieldExtractorSpec, ...] = (
    POLICY_NUMBER_SPEC,
    EFFECTIVE_DATE_SPEC,
    EXPIRATION_DATE_SPEC,
    INSURED_NAME_SPEC,
    CARRIER_NAME_SPEC,
    UNDERWRITER_NAME_SPEC,  # sixth (D-M07J-3)
)

def persist_underwriter_name_candidates(session, *, document, extraction_run_id, representation):
    """Thin wrapper delegating with UNDERWRITER_NAME_SPEC."""
```

No `extraction_jobs.py` interface changes. No `core/telemetry.py` changes.

## Database impact

- New migration required: **no** — sixth writer over existing M05 tables (`pipeline_component_runs`, `extraction_candidates`, `extraction_candidate_evidence`).
- Rows per shadowed save (both flags on, core persisted): 6 `field_extractor` component runs; candidates/evidence for all six fields.
- Delete order: **unchanged** (unfiltered by field/implementation).
- Backfill: none. Upgrade/downgrade: n/a.
- Tenant isolation: identical to M06c/M07h; assert consistency for underwriter_name rows.
- Binary/artifact handling: none.
- **PII/commercial-identifier note:** `raw_value`/`normalized_value` will durably store underwriter legal-entity strings when shadow is on — accepted M05 pattern (same as carrier_name); retention/access unchanged from other candidate rows.

## Feature flags and authority

- Flag: **reuse `CANDIDATE_PERSISTENCE_MODE`** (`disabled|shadow`, default `disabled`); no new flags (D-M07J-2).
- Disabled: no candidate queries/writes/events for any field; save byte-identical to NEP tip `63cc209`.
- Shadow: rows written post-save in caller's UoW, one SAVEPOINT per field; save outcome identical whether each writer succeeds/skips/fails.
- Hard dependency: all fields require same-save core `persisted`; else each emits `regions_missing` skip (six skip events).
- Independent of `CANDIDATE_GENERATION_MODE` (save-time persistence does not require generation shadow).
- Operator-visible delta when already on persistence shadow: one additional value-free event per save + underwriter_name rows on next save.
- Promotion not included: nothing reads these rows; Gemini remains sole authority.

## Security

- Underwriter legal-entity names are commercial identifiers (less sensitive than personal `insured_name`). Values stored **only** in M05 `raw_value`/`normalized_value` — nowhere in telemetry, logs, or exception paths.
- Telemetry allowlist unchanged key-for-key; tests must forbid `underwriter_name`, `raw_value`, `normalized_value`, `text`, `snippet`, `filename`, `content` in metadata.
- **D-M07J-9:** do **not** add `underwriter_name` to `core/telemetry.py` `SENSITIVE_KEYS` in this slice (zero `telemetry.py` diff). Value-free discipline is enforced by allowlist + forbidden-key tests (extends D-M07I-7 / D-M07H-9; mirrors M07h persistence-slice pattern of not expanding redaction registry).
- No new secrets, providers, artifact reads, retention surface, or authorization change; tenant-scoped rows as all M05 candidates.

## Cost/latency

- Zero provider calls; `estimated_cost_usd = 0.0`.
- No additional parse: extractor runs over representation already produced pre-save.
- Incremental cost: one pure-function underwriter_name extraction + sixth region-index build (M07b R5 carry-over; consolidation = M08) + inserts. Measured via per-field `duration_ms`.

## Telemetry

One `candidate_persistence_observed` event **per field** per shadow attempt (**six** per save; none when disabled), including gated skips. Allowlist identical to M06c/M07h. Emission failures swallowed. **Behavior delta vs M07h:** six events per shadowed save instead of five.

## Docs / ExecPlan

- Update `docs/EXTRACTION.md` persistence section: heading adds M07j; five→six extractor implementations and field list; “all five fields” → “all six fields”; “five per shadowed save” → “six”; note underwriter legal-entity strings in value columns.
- Update `.env.example` comment for `CANDIDATE_PERSISTENCE_MODE` to list `policy.underwriter_name`.
- Create living ExecPlan with Progress, Approval record (after Approve), Decision Log D-M07J-1..11, Validation, Rollback, Related.
- Add README index row after M07i.
- Do **not** rewrite M07h Outcomes staleness in this packet.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (both flags shadow) | integration | 6 `field_extractor` runs with distinct identities; candidates + evidence for fields present on PDF; six events; save unchanged |
| Direct-writer success | unit | `persist_underwriter_name_candidates` writes component run (underwriter identity), candidates with normalized casefold name (e.g. `united financial casualty company`), region-linked evidence |
| Empty/missing (no Underwriter label) | unit | underwriter outcome `persisted` with `candidate_count == 0`; component run exists; other fields unaffected |
| Invalid candidate (too_short / implausible_charset) | unit | invalid row persisted with correct `validation_reason_code`; competing names persist as separate rows |
| Duplicate/idempotent (re-save) | unit | **new** `test_idempotent_rewrite_clears_all_six_fields`; shared delete clears all six; second-save values present; **zero delete-order code change**; leave four- and five-field idempotency tests unmodified |
| Feature flag disabled | integration | zero candidate writes/events; existing disabled test passes untouched |
| Core-persist dependency | integration | core ≠ `persisted` → six skip events (`regions_missing`) with per-field identity (evolution 3) |
| Field independence | integration | injected underwriter extractor failure → its outcome `failed`, SAVEPOINT rolled back, zero underwriter rows/run; other five fields + save unaffected |
| Unresolved evidence ref | unit | monkeypatch `extract_underwriter_name_candidates`; unresolved ref skipped/counted; candidate persists; no invented `region_id` |
| Tenant mismatch | unit | refuse rows; outcome carries underwriter identity |
| Baseline unchanged | regression | save disposition/message/policy_id identical; M07i shadow tests untouched |
| Evidence integrity / value-free telemetry | assertion | evidence resolves via (page, word, reading_order); `test_telemetry_identity_from_underwriter_name_outcome` forbids `underwriter_name` + value keys; allowlist unchanged; `SENSITIVE_KEYS` unchanged |
| Migration | n/a | no schema change |

**Exactly three permitted evolutions of existing assertions** (list in PR description; anything further is a stop condition):
1. `test_shadow_save_persists_candidates_and_evidence` (:676): run count `5` → `6`.
2. `test_shadow_save_emits_per_field_telemetry` (:1391–1409): `len(outcomes)` `5` → `6`; add sixth-position underwriter field/extractor identity (`outcomes[5]`); run count `5` → `6`.
3. `test_core_dependency_emits_skip_per_field` (:1452–1458): `len(outcomes)` `5` → `6`; field-name set and per-index identity gain `policy.underwriter_name` / `UNDERWRITER_NAME_FIELD`.

No other existing test in `tests/test_candidate_persistence.py` (or M04/M06/M07 suites, including `tests/test_underwriter_name_shadow.py`) may be modified or weakened.

## Verification commands

```text
pytest tests/test_candidate_persistence.py -v
pytest tests/test_underwriter_name_shadow.py tests/test_carrier_name_shadow.py tests/test_insured_name_shadow.py tests/test_expiration_date_shadow.py tests/test_effective_date_shadow.py tests/test_policy_number_shadow.py tests/test_document_core_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
git diff -- core/application/extraction_jobs.py   # must be empty
git diff -- core/telemetry.py                     # must be empty
git diff -- modules/extraction/underwriter_name_candidates.py  # must be empty
git diff -- core/application/underwriter_name_shadow.py        # must be empty
git diff -- core/extraction_service.py                         # must be empty
```

No migration commands. Live accuracy intentionally skipped.

## Acceptance criteria

Packet-specific:

- [ ] `persist_underwriter_name_candidates` writes its own `field_extractor` component run (underwriter-name identity), all candidates with validation columns, and region-linked evidence, only when the same save's core outcome is `persisted`.
- [ ] `core/application/extraction_jobs.py` has **zero diff**.
- [ ] `core/telemetry.py` has **zero diff** (no `SENSITIVE_KEYS` change).
- [ ] Policy-number, effective-date, expiration-date, insured-name, and carrier-name behavior invisible to the change: wrappers/specs/existing unit tests pass unmodified (except the three documented evolutions).
- [ ] Per-field independence proven for the new field; existing independence tests pass unmodified.
- [ ] One event per field in every shadow attempt (six per save), including gated skips; identity field-correct; allowlist unchanged; **no** `underwriter_name`/value/text leakage (tested).
- [ ] Re-save idempotency for all six fields with **zero** changes to `_delete_document_core_rows`.
- [ ] No `extracted_fields` resolution column written; no new flags; no migration; NAIC/form/VIN untouched.
- [ ] Only the three documented existing-assertion evolutions occur.
- [ ] Milestone branch based on NEP tip `63cc209` (`extract/07j-underwriter-name-persistence`).

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet (`docs/EXTRACTION.md`, ExecPlan, README index, `.env.example` comment).
- [ ] Rollback steps below remain accurate after the change.

## Stop conditions

Stop and report when:

- repository contradicts this packet (`UNDERWRITER_NAME_SPEC` already exists, hook needs changes, delete filters by field, evidence-ref formats diverge, M07i module missing on base);
- an old migration would need editing, or any schema change becomes necessary;
- authority would change (anything reads candidate rows for canonical decisions);
- append cannot be absorbed without modifying existing tests beyond the three documented evolutions;
- scope pressure adds NAIC/form/VIN, another field, registry, region-index sharing, resolution persistence, review UI, M08, SENSITIVE_KEYS expansion, or carrier/underwriter label-rule edits;
- `extraction_jobs.py` or `telemetry.py` would need a non-empty diff;
- rollback cannot be defined.

## Rollback

- Runtime: set `CANDIDATE_PERSISTENCE_MODE=disabled` — disables persistence for **all six** fields (single lever; D-M07J-8).
- Data: inert shadow rows; optional FK-order delete unchanged from M06c.
- Code: revert milestone branch; restores five-field spec tuple. Stale underwriter rows cleared by next re-save shared delete.
- Gemini baseline untouched throughout.
- No migration to reverse.

## Decision Log (proposed for approval)

- **D-M07J-1 — Pure spec append; zero hook changes.** Required `extraction_jobs.py` diff is a stop condition. (Mirrors D-M07H-1.)
- **D-M07J-2 — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save `persisted` core outcome.** No new flags.
- **D-M07J-3 — Append order: underwriter_name sixth**, after policy number, effective date, expiration date, insured name, carrier name. Skip/event ordering follows tuple order.
- **D-M07J-4 — Call-time global-lookup wrappers** (`_underwriter_name_extract/_validate/_normalize`) so monkeypatches of `core.application.candidate_persistence.extract_underwriter_name_candidates` work.
- **D-M07J-5 — One event per field including gated skips → six events per shadowed save.** Value-free delta vs M07h's five.
- **D-M07J-6 — Zero changes to `_delete_document_core_rows`.** Unfiltered deletes already cover a sixth field.
- **D-M07J-7 — Extend `tests/test_candidate_persistence.py`; exactly three documented 5→6 evolutions; add new six-field idempotency test; leave `test_idempotent_rewrite_clears_all_four_fields` and `test_idempotent_rewrite_clears_all_five_fields` unmodified.** (Mirrors M07h's add-not-mutate pattern.)
- **D-M07J-8 — No per-field rollback lever.** Disabling the flag disables all six fields.
- **D-M07J-9 — Value-free persistence telemetry without `SENSITIVE_KEYS` change:** durable storage only in M05 value columns; telemetry/tests forbid `underwriter_name` and value keys; `core/telemetry.py` remains zero-diff (extends D-M07I-7 / D-M07H-9; does not expand redaction registry in this slice).
- **D-M07J-10 — Branch base is NEP tip `63cc209`.** Milestone branch `extract/07j-underwriter-name-persistence` cut directly from `new-extraction-pipeline` (M07i already merged; no stacked-branch hold). Worker does not merge to NEP.
- **D-M07J-11 — Carrier/underwriter mutual exclusion remains extractor-owned; NAIC/form/VIN remain out of scope.** Persistence must not reopen label rules or broaden underwriter extraction (extends D-M07I-8 / D-M07H-11).

## Known risks

- **R1:** Underwriter legal-entity strings durably stored in `extraction_candidates` when persistence shadow on — accepted M05 pattern; document at approval; shadow-only authority.
- **R2:** Telemetry leakage — mitigated by allowlist + forbidden-key assertions including `underwriter_name` (without SENSITIVE_KEYS membership).
- **R3:** Three permitted test evolutions could mask regression — Reviewer diffs against exactly those three.
- **R4:** Operators already on `CANDIDATE_PERSISTENCE_MODE=shadow` see a sixth event + underwriter rows immediately — confirm at approval.
- **R5:** Region index built six times per save — accepted M07b R5 carry-over; M08 concern.
- **R6:** Carrier/underwriter conflation — M07i extractor already excludes carrier labels; M07j must not reopen that surface (D-M07J-11).
- **R7:** Integration PDFs without underwriter labels still yield empty sixth component run — count-based assertions remain valid (M07h empty-carrier precedent).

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
12. Next bounded task → **NAIC in-memory shadow** (not authorized here)

Follow-ons (not in this packet): human merge of M07j → NEP; NAIC shadow → NAIC persistence; form; VIN; M08 resolver persistence; authority promotion; optional M07h ExecPlan Outcomes hygiene.
