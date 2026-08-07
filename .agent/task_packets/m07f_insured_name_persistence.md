# Task Packet — M07f Insured-Name Candidate and Evidence Persistence

Status: **APPROVED — implementation authorized (2026-08-07).** Cut `extract/07f-insured-name-persistence` from `extract/07e-insured-name-shadow` tip `b6f2ec6` (not bare NEP).

Cut milestone branch `extract/07f-insured-name-persistence` from `extract/07e-insured-name-shadow` tip `b6f2ec6` (feat `45f5aef` + docs `b6f2ec6`). Do **not** cut from `new-extraction-pipeline` (`563e894` lacks M07e extractor). HOLD: do not merge M07e as part of this packet.

## Task identity

- Milestone: M07 — Scalar extractors (slice F: save-time persistence for `policy.insured_name`, completing the M07e field through the M06c/M07b/M07d persistence leg)
- Task: When `CANDIDATE_PERSISTENCE_MODE=shadow` and the document-core writer reports `persisted` in the same save, additionally run the M07e deterministic insured-name extractor over the already-parsed representation and durably write a fourth `field_extractor` component run, all insured-name candidates (valid and invalid) with validation columns, and evidence rows linked to the freshly written `document_regions` — as the fourth entry of the existing per-field loop, in its own SAVEPOINT and containment boundary, one value-free telemetry event per field, never able to fail the save.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `extract/07e-insured-name-shadow` (tip `b6f2ec6`; includes M07e in-memory shadow `45f5aef`; **not** `new-extraction-pipeline`)
- Milestone branch: `extract/07f-insured-name-persistence`
- Authority effect: `shadow` (persistence-only observation; canonical save semantics unchanged; nothing reads these rows)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Required reading

1. `AGENTS.md` — M07 scalars, feature flags, database evolution, security, insurance-domain invariants
2. Accepted ADRs/decisions: ADR-0001 (document identity at save time, inherited); D-M06C-1..11; D-M07B-1..9; D-M07D-1..9 (persistence conventions this packet extends); D-M07E-1 (persistence deferred to M07f); D-M07E-3 (dotted field path `policy.insured_name`); D-M07E-7 (PII / value-free telemetry)
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07f_insured_name_persistence.md` (companion; Worker instantiates Progress after approval)
4. Architecture roadmap: §12.4 Phase 3 — "Persist all candidates and evidence in shadow mode; continue using current canonical result"
5. Prior packets (clone structure from M07d):
   - `.agent/task_packets/m07d_expiration_date_persistence.md` — **canonical persistence-slice template**
   - `.agent/task_packets/m07e_insured_name_shadow.md` — defers persistence to this slice
6. Relevant implementation files:
   - `core/application/candidate_persistence.py` — **the only runtime file that changes**: `FieldExtractorSpec`, wrapper pattern, three existing specs, `CANDIDATE_PERSISTENCE_SPECS` (3 entries), generic `persist_field_candidates`, thin wrappers
   - `core/application/extraction_jobs.py` — **no changes**: `_maybe_persist_candidates_after_save` iterates `CANDIDATE_PERSISTENCE_SPECS` generically; skip/telemetry already per-spec
   - `core/application/document_core_persistence.py` — **no changes**: `_delete_document_core_rows` deletes all candidates and all `field_extractor` runs unfiltered
   - `modules/extraction/insured_name_candidates.py` — M07e module (**no changes**): `extract_insured_name_candidates`, `validate_insured_name_candidate`, `normalize_insured_name`, `INSURED_NAME_FIELD`, `INSURED_NAME_EXTRACTOR_NAME`/`_VERSION`, `CONFIGURATION_FINGERPRINT`; evidence-ref `page=<n>;word=<reading_order>` matches writer `_EVIDENCE_REF_RE`
   - `core/application/insured_name_shadow.py`, `core/extraction_service.py` — **out of scope** (in-memory generation already landed in M07e)
7. Relevant tests: `tests/test_candidate_persistence.py` (M07d mirror block ~1494–1963); `tests/test_insured_name_shadow.py` (Named Insured / stop-token fixtures)
8. Database/security docs: `docs/DATABASE.md`, `docs/SECURITY.md`, `docs/EXTRACTION.md`

## Verified current behavior

- Branch `extract/07e-insured-name-shadow` @ `b6f2ec6`; NEP tip `563e894` does **not** contain M07e code. VERIFIED.
- `CANDIDATE_PERSISTENCE_SPECS` has exactly three entries (`POLICY_NUMBER`, `EFFECTIVE_DATE`, `EXPIRATION_DATE`); no `INSURED_NAME_SPEC`. VERIFIED.
- Hook is fully field-generic: appending a spec is the **only** integration step. VERIFIED.
- M07e module exports everything `FieldExtractorSpec` needs; validation reason codes (`parseable_name` / `empty_value` / `implausible_charset` / `too_short` / `too_long`) fit `validation_reason_code`; `normalize_insured_name` yields casefolded collapsed strings. VERIFIED.
- Evidence-ref regex already matches insured_name format. VERIFIED.
- Flags: reuse `CANDIDATE_PERSISTENCE_MODE` only (`disabled|shadow`, default disabled); no new flags. VERIFIED.
- Test coupling — exactly three existing assertions count field totals and must evolve **3→4**:
  1. `test_shadow_save_persists_candidates_and_evidence` :662 — `field_extractor` run count `== 3`;
  2. `test_shadow_save_emits_per_field_telemetry` :1377,:1391 — `len(outcomes) == 3`, run count `== 3`;
  3. `test_core_dependency_emits_skip_per_field` :1434 — `len(outcomes) == 3`, three-field name set.
  VERIFIED. Unaffected by design: `test_idempotent_rewrite_clears_both_fields`, `test_idempotent_rewrite_clears_all_three_fields` (call wrappers directly, not the spec loop), per-field independence tests using `by_field` lookups.
- `insured_name` is in `SENSITIVE_KEYS`; persistence telemetry must stay value-free (same allowlist as M06c/M07d). VERIFIED.
- Known limitation this packet resolves: insured-name candidates exist only in memory (M07e); D-M07E-1 deferred persistence to M07f.

## Objective

> After a successful job-mediated save with `DOCUMENT_CORE_PERSISTENCE_MODE=shadow` and
> `CANDIDATE_PERSISTENCE_MODE=shadow`, when the document-core writer reports `persisted`,
> the saved document has **four** `pipeline_component_runs` rows of `component_type="field_extractor"`
> (one per extractor implementation), insured-name `extraction_candidates` rows (valid and
> invalid, with validation columns) alongside the existing policy-number / effective-date /
> expiration-date rows, and `extraction_candidate_evidence` rows linked to the just-written
> regions for every resolvable insured-name evidence ref — with exactly one value-free
> `candidate_persistence_observed` event per field (four per save, including gated skips),
> idempotent on re-save, invisible when disabled, and unable to fail or alter the save in
> any flag state or failure mode.

## Implementation steps (for Luna Worker)

1. Confirm base: on/from `extract/07e-insured-name-shadow` @ `b6f2ec6`; create `extract/07f-insured-name-persistence`. Confirm `modules/extraction/insured_name_candidates.py` exists and `INSURED_NAME_SPEC` does not.
2. In `core/application/candidate_persistence.py` only:
   - import insured_name symbols (mirror expiration import block);
   - add `_insured_name_extract` / `_insured_name_validate` / `_insured_name_normalize` call-time global-lookup wrappers;
   - add `INSURED_NAME_SPEC`;
   - append it as **fourth** entry in `CANDIDATE_PERSISTENCE_SPECS`;
   - add `persist_insured_name_candidates` thin wrapper.
3. Confirm `git diff -- core/application/extraction_jobs.py` is empty (stop if not).
4. Extend `tests/test_candidate_persistence.py`:
   - apply **only** the three documented 3→4 assertion evolutions;
   - add M07d-mirror insured_name block (success, empty component-run, invalid, unresolved evidence, tenant mismatch, field independence, telemetry identity with `insured_name` in forbidden keys);
   - add **new** `test_idempotent_rewrite_clears_all_four_fields` (do **not** modify `test_idempotent_rewrite_clears_all_three_fields`);
   - unit fixtures via `_representation_with_words("Named", "Insured", "Jane", "Doe")` (and invalid/empty variants).
5. Docs: update `docs/EXTRACTION.md` persistence section to include M07f / four fields; `.env.example` `CANDIDATE_PERSISTENCE_MODE` comment only; create ExecPlan + README index row; record this packet path after approval.
6. Run verification commands; fill Worker handoff; do **not** merge M07e, open NEP PR, plan M08, or promote authority.

## Scope

Allowed files/modules:

- `core/application/candidate_persistence.py` — import M07e module; wrappers; `INSURED_NAME_SPEC`; append to `CANDIDATE_PERSISTENCE_SPECS`; `persist_insured_name_candidates`
- `tests/test_candidate_persistence.py` — insured_name mirror cases; exactly three documented assertion evolutions
- `docs/EXTRACTION.md` — persistence section heading/content → include M07f; three→four fields; per-save event count
- `docs/execplans/insurance_document_intelligence_m07f_insured_name_persistence.md` (new) + `docs/execplans/README.md` (index row after M07e)
- `.agent/task_packets/m07f_insured_name_persistence.md` (this packet; write on/after approval recording)
- `.env.example` — comment-only: `CANDIDATE_PERSISTENCE_MODE` now persists four fields (no new variables)

Expected additions: exactly the interfaces below; nothing else.

**No changes** to: `core/application/extraction_jobs.py`, `core/application/document_core_persistence.py`, `modules/extraction/insured_name_candidates.py`, `core/application/insured_name_shadow.py`, `core/extraction_service.py`, other field shadow/candidate modules, `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`.

## Non-goals

Do not:

- merge M07e to NEP or retarget this PR to NEP without the M07e commits (stacked branch is intentional under HOLD);
- add `business_name`, carrier, NAIC, form, VIN, or any other field;
- write `extracted_fields.selected_candidate_id` or any resolution column (M08);
- add new feature flags, `RuntimeSettings` fields, or platform-config changes;
- modify `extraction_jobs.py` — required hook changes are a **stop condition**;
- change `_delete_document_core_rows`;
- modify the M07e in-memory shadow, its extractor module, telemetry, or `tests/test_insured_name_shadow.py`;
- re-parse the document;
- persist region text, matched snippets, or new text columns — only M05 `raw_value`/`normalized_value`;
- invent `region_id` values or synthesize evidence for unresolved refs;
- log or emit `insured_name`, raw/normalized values, or name text in telemetry;
- hook the Streamlit direct save path;
- add a migration or alter any table;
- introduce a dynamic registry, shared region-index cache, or multi-field planner (M08);
- add OCR, providers, retries, caching, or escalation;
- change canonical save behavior or remove the Gemini baseline;
- plan M08 or authority promotion.

## Architecture invariants

- Provider outputs map into provider-neutral contracts — writer consumes `DocumentRepresentation` and M02 candidate types only.
- Missing evidence does not become invented data — unresolved refs skipped and counted; candidate with zero resolvable refs still persists.
- Competing candidates are preserved — all candidates persist, valid and invalid.
- New behavior defaults to disabled; shadow never alters save result, disposition, message, or policy data.
- Field independence: insured-name persist failure never affects the other three fields (separate SAVEPOINTs) — re-proven by tests.
- Previous extraction and policy history remain immutable.
- No external calls; write phase is DB-only over the pre-save parse.
- Tenant boundaries: all rows copy `document.tenant_id`; writer refuses cross-tenant writes per field.
- Old Alembic revisions are immutable (no migration).
- `modules/extraction` gains no `core/application` import.

## Expected interfaces

```python
# core/application/candidate_persistence.py — additions only; no existing symbol changes

from modules.extraction.insured_name_candidates import (
    CONFIGURATION_FINGERPRINT as INSURED_NAME_CONFIGURATION_FINGERPRINT,
    INSURED_NAME_EXTRACTOR_NAME,
    INSURED_NAME_EXTRACTOR_VERSION,
    INSURED_NAME_FIELD,
    extract_insured_name_candidates,
    normalize_insured_name,
    validate_insured_name_candidate,
)

def _insured_name_extract(representation): ...   # call-time global lookup
def _insured_name_validate(candidate): ...
def _insured_name_normalize(value): ...

INSURED_NAME_SPEC = FieldExtractorSpec(
    field_name=INSURED_NAME_FIELD,
    extractor_name=INSURED_NAME_EXTRACTOR_NAME,
    extractor_version=INSURED_NAME_EXTRACTOR_VERSION,
    configuration_fingerprint=INSURED_NAME_CONFIGURATION_FINGERPRINT,
    extract=_insured_name_extract,
    validate=_insured_name_validate,
    normalize=_insured_name_normalize,
)

CANDIDATE_PERSISTENCE_SPECS: tuple[FieldExtractorSpec, ...] = (
    POLICY_NUMBER_SPEC,
    EFFECTIVE_DATE_SPEC,
    EXPIRATION_DATE_SPEC,
    INSURED_NAME_SPEC,  # fourth (D-M07F-3)
)

def persist_insured_name_candidates(session, *, document, extraction_run_id, representation):
    """Thin wrapper delegating with INSURED_NAME_SPEC."""
```

No `extraction_jobs.py` interface changes.

## Database impact

- New migration required: **no** — fourth writer over existing M05 tables.
- Rows per shadowed save (both flags on, core persisted): 4 `field_extractor` component runs; candidates/evidence for all four fields.
- Delete order: **unchanged** (unfiltered by field/implementation).
- Backfill: none. Upgrade/downgrade: n/a.
- Tenant isolation: identical to M06c/M07d; assert consistency for insured_name rows.
- Binary/artifact handling: none.
- **PII note:** `raw_value`/`normalized_value` will durably store names when shadow is on — accepted M05 pattern; higher sensitivity than dates; retention/access unchanged from other candidate rows.

## Feature flags and authority

- Flag: **reuse `CANDIDATE_PERSISTENCE_MODE`** (`disabled|shadow`, default `disabled`); no new flags (D-M07F-2).
- Disabled: no candidate queries/writes/events for any field; save byte-identical to M07e tip.
- Shadow: rows written post-save in caller's UoW, one SAVEPOINT per field; save outcome identical whether each writer succeeds/skips/fails.
- Hard dependency: all fields require same-save core `persisted`; else each emits `regions_missing` skip (four skip events).
- Independent of `CANDIDATE_GENERATION_MODE` (save-time persistence does not require generation shadow).
- Operator-visible delta when already on persistence shadow: one additional value-free event per save + insured_name rows on next save.
- Promotion not included: nothing reads these rows; Gemini remains sole authority.

## Security

- `insured_name` is PII. Values stored **only** in M05 `raw_value`/`normalized_value` — nowhere in telemetry, logs, or exception paths.
- Telemetry allowlist unchanged key-for-key; tests must forbid `insured_name`, `raw_value`, `normalized_value`, `text`, `snippet`, `filename`, `content` in metadata.
- No new secrets, providers, artifact reads, retention surface, or authorization change; tenant-scoped rows as all M05 candidates.

## Cost/latency

- Zero provider calls; `estimated_cost_usd = 0.0`.
- No additional parse: extractor runs over representation already produced pre-save.
- Incremental cost: one pure-function insured_name extraction + fourth region-index build (M07b R5 carry-over; consolidation = M08) + inserts. Measured via per-field `duration_ms`.

## Telemetry

One `candidate_persistence_observed` event **per field** per shadow attempt (**four** per save; none when disabled), including gated skips. Allowlist identical to M06c/M07d. Emission failures swallowed. **Behavior delta vs M07d:** four events per shadowed save instead of three.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (both flags shadow) | integration | 4 `field_extractor` runs with distinct identities; candidates + evidence for fields present on PDF; four events; save unchanged |
| Direct-writer success | unit | `persist_insured_name_candidates` writes component run (insured identity), candidates with normalized casefold name (e.g. `jane doe`), region-linked evidence |
| Empty/missing (no Named Insured label) | unit | insured outcome `persisted` with `candidate_count == 0`; component run exists; other fields unaffected |
| Invalid candidate (too_short / implausible_charset) | unit | invalid row persisted with correct `validation_reason_code`; competing names persist as separate rows |
| Duplicate/idempotent (re-save) | unit | **new** `test_idempotent_rewrite_clears_all_four_fields`; shared delete clears all four; second-save values present; **zero delete-order code change**; leave `test_idempotent_rewrite_clears_all_three_fields` unmodified |
| Feature flag disabled | integration | zero candidate writes/events; existing disabled test passes untouched |
| Core-persist dependency | integration | core ≠ `persisted` → four skip events (`regions_missing`) with per-field identity (evolution 3) |
| Field independence | integration | injected insured extractor failure → its outcome `failed`, SAVEPOINT rolled back, zero insured rows/run; other three fields + save unaffected |
| Unresolved evidence ref | unit | monkeypatch `extract_insured_name_candidates`; unresolved ref skipped/counted; candidate persists; no invented `region_id` |
| Tenant mismatch | unit | refuse rows; outcome carries insured identity |
| Baseline unchanged | regression | save disposition/message/policy_id identical; M07e shadow tests untouched |
| Evidence integrity / PII telemetry | assertion | evidence resolves via (page, word, reading_order); `test_telemetry_identity_from_insured_name_outcome` forbids `insured_name` + value keys; allowlist unchanged |
| Migration | n/a | no schema change |

**Exactly three permitted evolutions of existing assertions** (list in PR description; anything further is a stop condition):
1. `test_shadow_save_persists_candidates_and_evidence` (:662): run count `3` → `4`.
2. `test_shadow_save_emits_per_field_telemetry` (:1377–1391): `len(outcomes)` `3` → `4`; add fourth-position insured field/extractor identity; run count `3` → `4`.
3. `test_core_dependency_emits_skip_per_field` (:1434–1444): `len(outcomes)` `3` → `4`; field-name set and per-index identity gain insured_name.

No other existing test in `tests/test_candidate_persistence.py` (or M04/M06/M07 suites) may be modified or weakened.

## Verification commands

```text
pytest tests/test_candidate_persistence.py -v
pytest tests/test_insured_name_shadow.py tests/test_expiration_date_shadow.py tests/test_effective_date_shadow.py tests/test_policy_number_shadow.py tests/test_document_core_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
git diff -- core/application/extraction_jobs.py   # must be empty
```

No migration commands. Live accuracy intentionally skipped.

## Acceptance criteria

- [ ] `persist_insured_name_candidates` writes its own `field_extractor` component run (insured-name identity), all candidates with validation columns, and region-linked evidence, only when the same save's core outcome is `persisted`.
- [ ] `core/application/extraction_jobs.py` has **zero diff**.
- [ ] Policy-number, effective-date, and expiration-date behavior invisible to the change: wrappers/specs/existing unit tests pass unmodified (except the three documented evolutions).
- [ ] Per-field independence proven for the new field; existing independence tests pass unmodified.
- [ ] One event per field in every shadow attempt (four per save), including gated skips; identity field-correct; allowlist unchanged; **no** `insured_name`/value/text leakage (tested).
- [ ] Re-save idempotency for all four fields with **zero** changes to `_delete_document_core_rows`.
- [ ] No `extracted_fields` resolution column written; no new flags; no migration.
- [ ] Only the three documented existing-assertion evolutions occur.
- [ ] Milestone branch based on M07e tip (`b6f2ec6` / `45f5aef`), not bare NEP.
- [ ] Baseline Gemini path remains available; canonical save unchanged.
- [ ] Focused tests and deterministic suite pass; `docs/EXTRACTION.md`, ExecPlan, README index, `.env.example` comment updated.
- [ ] Rollback steps below remain accurate.

## Stop conditions

Stop and report when:

- repository contradicts this packet (spec already exists, hook needs changes, delete filters by field, evidence-ref formats diverge, M07e module missing on base);
- an old migration would need editing, or any schema change becomes necessary;
- authority would change (anything reads candidate rows for canonical decisions);
- append cannot be absorbed without modifying existing tests beyond the three documented evolutions;
- scope pressure adds another field, registry, region-index sharing, resolution persistence, review UI, M08, or M07e merge work;
- rollback cannot be defined.

## Rollback

- Runtime: set `CANDIDATE_PERSISTENCE_MODE=disabled` — disables persistence for **all four** fields (single lever; D-M07F-8).
- Data: inert shadow rows; optional FK-order delete unchanged from M06c.
- Code: revert milestone branch; restores three-field spec tuple. Stale insured rows cleared by next re-save shared delete.
- Gemini baseline untouched throughout.
- No migration to reverse.

## Decision Log (proposed for approval)

- **D-M07F-1 — Pure spec append; zero hook changes.** Required `extraction_jobs.py` diff is a stop condition. (Mirrors D-M07D-1.)
- **D-M07F-2 — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save `persisted` core outcome.** No new flags.
- **D-M07F-3 — Append order: insured_name fourth**, after policy number, effective date, expiration date. Skip/event ordering follows tuple order.
- **D-M07F-4 — Call-time global-lookup wrappers** (`_insured_name_extract/_validate/_normalize`) so monkeypatches of `core.application.candidate_persistence.extract_insured_name_candidates` work.
- **D-M07F-5 — One event per field including gated skips → four events per shadowed save.** Value-free delta vs M07d's three.
- **D-M07F-6 — Zero changes to `_delete_document_core_rows`.** Unfiltered deletes already cover a fourth field.
- **D-M07F-7 — Extend `tests/test_candidate_persistence.py`; exactly three documented 3→4 evolutions; add new four-field idempotency test; leave `test_idempotent_rewrite_clears_all_three_fields` unmodified.** (Mirrors M07d's add-not-mutate pattern.)
- **D-M07F-8 — No per-field rollback lever.** Disabling the flag disables all four fields.
- **D-M07F-9 — PII-safe persistence:** durable storage only in M05 value columns; telemetry/tests forbid `insured_name` and value keys (extends D-M07E-7).
- **D-M07F-10 — Branch base is M07e tip under HOLD.** Milestone branch from `extract/07e-insured-name-shadow` @ `b6f2ec6`; merge sequencing of M07e vs stacked M07f is a human decision outside this packet; Worker does not merge either branch.

## Known risks

- **R1 (high):** Names durably stored in `extraction_candidates` when persistence shadow on — accepted M05 pattern; document at approval; shadow-only authority.
- **R2:** Telemetry leakage of PII — mitigated by allowlist + forbidden-key assertions including `insured_name`.
- **R3:** Stacked PR on unmerged M07e — mitigated by D-M07F-10; human chooses merge order.
- **R4:** Three permitted test evolutions could mask regression — Reviewer diffs against exactly those three.
- **R5:** Operators already on `CANDIDATE_PERSISTENCE_MODE=shadow` see a fourth event + name rows immediately — confirm at approval.
- **R6:** Region index built four times per save — accepted M07b R5 carry-over; M08 concern.
- **R7:** Multi-token name fixtures differ from date PDFs — use `_representation_with_words("Named","Insured","Jane","Doe")`; integration save tests need not require name on PDF for run-count assertions (empty component runs still count).

## Approval gate

- **Approved by:** user (chat: "approve")
- **Approved at:** 2026-08-07
- **Approval evidence:** plan workflow `wfr_509930b1`; explicit Approve in parent thread
- **Implementation authorized:** yes — `extract/07f-insured-name-persistence` cut from M07e tip only; do not merge M07e/M07f to NEP from Worker; no authority promotion

Follow-ons (not in this packet): human merge sequencing for M07e/M07f → NEP; remaining M07 scalars; M08 resolver persistence; authority promotion.