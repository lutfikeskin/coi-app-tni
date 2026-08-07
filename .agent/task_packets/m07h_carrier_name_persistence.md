# Task Packet — M07h Carrier-Name Candidate and Evidence Persistence

Status: **APPROVED — implementation authorized (2026-08-07).** Cut `extract/07h-carrier-name-persistence` from `extract/07g-carrier-name-shadow` tip `9e7417b` (not bare NEP).

Cut milestone branch `extract/07h-carrier-name-persistence` from `extract/07g-carrier-name-shadow` tip `9e7417bacfe09c312fedf681039960b3036a5b41` (includes M07e+M07f+M07g). Do **not** cut from `new-extraction-pipeline` (`563e894` lacks the held stack). HOLD: do not merge M07e/M07f/M07g/M07h to NEP from Worker.

## Task identity

- Milestone: M07 — Scalar extractors (slice H: save-time persistence for `policy.carrier_name`, completing the M07g field through the M06c/M07b/M07d/M07f persistence leg)
- Task: When `CANDIDATE_PERSISTENCE_MODE=shadow` and the document-core writer reports `persisted` in the same save, additionally run the M07g deterministic carrier-name extractor over the already-parsed representation and durably write a fifth `field_extractor` component run, all carrier-name candidates (valid and invalid) with validation columns, and evidence rows linked to the freshly written `document_regions` — as the fifth entry of the existing per-field loop, in its own SAVEPOINT and containment boundary, one value-free telemetry event per field, never able to fail the save.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `extract/07g-carrier-name-shadow` (tip `9e7417b`; includes M07e/M07f/M07g; **not** `new-extraction-pipeline`)
- Milestone branch: `extract/07h-carrier-name-persistence`
- Authority effect: `shadow` (persistence-only observation; canonical save semantics unchanged; nothing reads these rows)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Approval gate

- **Approved by:** user (chat: "Approve")
- **Approved at:** 2026-08-07
- **Approval evidence:** plan workflow `wfr_7b9f3bae`; explicit Approve in parent thread
- **Implementation authorized:** **yes** — `extract/07h-carrier-name-persistence` from M07g tip only; no NEP merge, M07i, M08, or authority promotion from Worker

## Required reading

1. `AGENTS.md` — M07 scalars, feature flags, database evolution, security, insurance-domain invariants
2. Accepted ADRs/decisions: ADR-0001 (document identity at save time, inherited); D-M06C-1..11; D-M07B-1..9; D-M07D-1..9; D-M07F-1..10 (persistence conventions this packet extends); D-M07G-1 (persistence deferred to M07h); D-M07G-3 (dotted field path `policy.carrier_name`); D-M07G-7 (value-free telemetry); D-M07G-8 (underwriter labels excluded)
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07h_carrier_name_persistence.md` (companion; Worker instantiates Progress after approval)
4. Architecture roadmap: §12.4 Phase 3 — "Persist all candidates and evidence in shadow mode; continue using current canonical result"
5. Prior packets (clone structure from M07f):
   - `.agent/task_packets/m07f_insured_name_persistence.md` — **canonical persistence-slice template**
   - `.agent/task_packets/m07g_carrier_name_shadow.md` — defers persistence to this slice
6. Relevant implementation files:
   - `core/application/candidate_persistence.py` — **the only runtime file that changes**: `FieldExtractorSpec`, wrapper pattern, four existing specs, `CANDIDATE_PERSISTENCE_SPECS` (4 entries), generic `persist_field_candidates`, thin wrappers
   - `core/application/extraction_jobs.py` — **no changes**: `_maybe_persist_candidates_after_save` iterates `CANDIDATE_PERSISTENCE_SPECS` generically; skip/telemetry already per-spec
   - `core/application/document_core_persistence.py` — **no changes**: `_delete_document_core_rows` deletes all candidates and all `field_extractor` runs unfiltered
   - `modules/extraction/carrier_name_candidates.py` — M07g module (**no changes**): `extract_carrier_name_candidates`, `validate_carrier_name_candidate`, `normalize_carrier_name`, `CARRIER_NAME_FIELD`, `CARRIER_NAME_EXTRACTOR_NAME`/`_VERSION`, `CONFIGURATION_FINGERPRINT`; evidence-ref `page=<n>;word=<reading_order>` matches writer `_EVIDENCE_REF_RE`
   - `core/application/carrier_name_shadow.py`, `core/extraction_service.py` — **out of scope** (in-memory generation already landed in M07g)
   - `core/telemetry.py` — **no changes** (D-M07H-9)
7. Relevant tests: `tests/test_candidate_persistence.py` (M07f insured_name mirror block ~1977–2504); `tests/test_carrier_name_shadow.py` (Carrier/Name/Progressive fixtures; must remain untouched)
8. Database/security docs: `docs/DATABASE.md`, `docs/SECURITY.md`, `docs/EXTRACTION.md`

## Verified current behavior

- Branch `extract/07g-carrier-name-shadow` @ `9e7417b`; NEP tip `563e894` does **not** contain M07e–M07g. VERIFIED.
- `CANDIDATE_PERSISTENCE_SPECS` has exactly four entries (`POLICY_NUMBER`, `EFFECTIVE_DATE`, `EXPIRATION_DATE`, `INSURED_NAME`); no `CARRIER_NAME_SPEC`. VERIFIED.
- Hook is fully field-generic: appending a spec is the **only** integration step. `git diff a4d9aa0..9e7417b -- core/application/extraction_jobs.py` is empty. VERIFIED.
- M07g module exports everything `FieldExtractorSpec` needs; validation reason codes (`parseable_name` / `empty_value` / `implausible_charset` / `too_short` / `too_long`) fit `validation_reason_code`; `normalize_carrier_name` yields casefolded collapsed strings (e.g. `progressive`). VERIFIED.
- Evidence-ref regex already matches carrier_name format. VERIFIED.
- Flags: reuse `CANDIDATE_PERSISTENCE_MODE` only (`disabled|shadow`, default disabled); no new flags. VERIFIED.
- Test coupling — exactly three existing assertions count field totals and must evolve **4→5**:
  1. `test_shadow_save_persists_candidates_and_evidence` :669 — `field_extractor` run count `== 4`;
  2. `test_shadow_save_emits_per_field_telemetry` :1384,:1400 — `len(outcomes) == 4`, run count `== 4`;
  3. `test_core_dependency_emits_skip_per_field` :1443 — `len(outcomes) == 4`, four-field name set.
  VERIFIED. Unaffected by design: `test_idempotent_rewrite_clears_all_four_fields` (call wrappers directly, not the spec loop), per-field independence tests using `by_field` lookups.
- `carrier_name` is **not** in `SENSITIVE_KEYS`; persistence telemetry must stay value-free via allowlist + forbidden-key tests (same discipline as M07g). VERIFIED.
- Known limitation this packet resolves: carrier-name candidates exist only in memory (M07g); D-M07G-1 deferred persistence to M07h.

## Objective

> After a successful job-mediated save with `DOCUMENT_CORE_PERSISTENCE_MODE=shadow` and
> `CANDIDATE_PERSISTENCE_MODE=shadow`, when the document-core writer reports `persisted`,
> the saved document has **five** `pipeline_component_runs` rows of `component_type="field_extractor"`
> (one per extractor implementation), carrier-name `extraction_candidates` rows (valid and
> invalid, with validation columns) alongside the existing policy-number / effective-date /
> expiration-date / insured-name rows, and `extraction_candidate_evidence` rows linked to the
> just-written regions for every resolvable carrier-name evidence ref — with exactly one
> value-free `candidate_persistence_observed` event per field (five per save, including gated
> skips), idempotent on re-save, invisible when disabled, and unable to fail or alter the
> save in any flag state or failure mode.

## Implementation steps (for Luna Worker)

1. Confirm base: on/from `extract/07g-carrier-name-shadow` @ `9e7417b`; create `extract/07h-carrier-name-persistence`. Confirm `modules/extraction/carrier_name_candidates.py` exists and `CARRIER_NAME_SPEC` does not. Abort if carrier module missing or base lacks M07e–M07g.
2. In `core/application/candidate_persistence.py` only:
   - import carrier_name symbols (mirror insured_name import block);
   - add `_carrier_name_extract` / `_carrier_name_validate` / `_carrier_name_normalize` call-time global-lookup wrappers;
   - add `CARRIER_NAME_SPEC`;
   - append it as **fifth** entry in `CANDIDATE_PERSISTENCE_SPECS`;
   - add `persist_carrier_name_candidates` thin wrapper.
3. Confirm `git diff -- core/application/extraction_jobs.py` is empty (stop if not). Confirm `git diff -- core/telemetry.py` is empty (stop if not — D-M07H-9).
4. Extend `tests/test_candidate_persistence.py`:
   - apply **only** the three documented 4→5 assertion evolutions;
   - add M07f-mirror carrier_name block (success, empty component-run, invalid too_short, unresolved evidence, tenant mismatch, field independence with carrier failure, telemetry identity with `carrier_name` in forbidden keys);
   - add **new** `test_idempotent_rewrite_clears_all_five_fields` (do **not** modify `test_idempotent_rewrite_clears_all_four_fields`);
   - unit fixtures via `_representation_with_words("Carrier", "Name", "Progressive")` or `("Carrier:", "Progressive")` (and invalid/empty variants).
5. Docs: update `docs/EXTRACTION.md` persistence section to include M07h / five fields / five events per save; `.env.example` `CANDIDATE_PERSISTENCE_MODE` comment only (add `policy.carrier_name`); create ExecPlan + README index row; persist this packet at `.agent/task_packets/m07h_carrier_name_persistence.md` after approval recording.
6. Run verification commands; fill Worker handoff; do **not** merge held stack to NEP, open NEP PR, plan M07i/M08, or promote authority.

## Scope

Allowed files/modules:

- `core/application/candidate_persistence.py` — import M07g module; wrappers; `CARRIER_NAME_SPEC`; append to `CANDIDATE_PERSISTENCE_SPECS`; `persist_carrier_name_candidates`
- `tests/test_candidate_persistence.py` — carrier_name mirror cases; exactly three documented assertion evolutions
- `docs/EXTRACTION.md` — persistence section heading/content → include M07h; four→five fields; per-save event count five
- `docs/execplans/insurance_document_intelligence_m07h_carrier_name_persistence.md` (new) + `docs/execplans/README.md` (index row after M07g)
- `.agent/task_packets/m07h_carrier_name_persistence.md` (this packet; write on/after approval recording)
- `.env.example` — comment-only: `CANDIDATE_PERSISTENCE_MODE` now persists five fields including `policy.carrier_name` (no new variables)

Expected additions: exactly the interfaces below; nothing else.

**No changes** to: `core/application/extraction_jobs.py`, `core/application/document_core_persistence.py`, `modules/extraction/carrier_name_candidates.py`, `core/application/carrier_name_shadow.py`, `core/extraction_service.py`, `core/telemetry.py`, other field shadow/candidate modules, `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`, `tests/test_carrier_name_shadow.py`.

## Non-goals

Do not:

- merge M07e/M07f/M07g to NEP or retarget this PR to NEP without the held-stack commits (stacked branch is intentional under HOLD);
- extract, shadow, or persist `underwriter_name` (M07i), `business_name`, NAIC, form, VIN, or any other field;
- treat “Underwritten by” / underwriter labels as carrier labels or broaden M07g extractor rules;
- write `extracted_fields.selected_candidate_id` or any resolution column (M08);
- add new feature flags, `RuntimeSettings` fields, or platform-config changes;
- modify `extraction_jobs.py` — required hook changes are a **stop condition**;
- modify `core/telemetry.py` / add `carrier_name` to `SENSITIVE_KEYS` (D-M07H-9);
- change `_delete_document_core_rows`;
- modify the M07g in-memory shadow, its extractor module, telemetry, or `tests/test_carrier_name_shadow.py`;
- re-parse the document;
- persist region text, matched snippets, or new text columns — only M05 `raw_value`/`normalized_value`;
- invent `region_id` values or synthesize evidence for unresolved refs;
- log or emit `carrier_name`, raw/normalized values, or carrier text in telemetry;
- hook the Streamlit direct save path;
- add a migration or alter any table;
- introduce a dynamic registry, shared region-index cache, or multi-field planner (M08);
- add OCR, providers, retries, caching, or escalation;
- change canonical save behavior or remove the Gemini baseline;
- plan M07i, M08, or authority promotion.

## Architecture invariants

- Provider outputs map into provider-neutral contracts — writer consumes `DocumentRepresentation` and M02 candidate types only.
- Missing evidence does not become invented data — unresolved refs skipped and counted; candidate with zero resolvable refs still persists.
- Competing candidates are preserved — all candidates persist, valid and invalid.
- New behavior defaults to disabled; shadow never alters save result, disposition, message, or policy data.
- Field independence: carrier-name persist failure never affects the other four fields (separate SAVEPOINTs) — re-proven by tests.
- Previous extraction and policy history remain immutable.
- No external calls; write phase is DB-only over the pre-save parse.
- Tenant boundaries: all rows copy `document.tenant_id`; writer refuses cross-tenant writes per field.
- Old Alembic revisions are immutable (no migration).
- `modules/extraction` gains no `core/application` import.

## Expected interfaces

```python
# core/application/candidate_persistence.py — additions only; no existing symbol changes

from modules.extraction.carrier_name_candidates import (
    CONFIGURATION_FINGERPRINT as CARRIER_NAME_CONFIGURATION_FINGERPRINT,
    CARRIER_NAME_EXTRACTOR_NAME,
    CARRIER_NAME_EXTRACTOR_VERSION,
    CARRIER_NAME_FIELD,
    extract_carrier_name_candidates,
    normalize_carrier_name,
    validate_carrier_name_candidate,
)

def _carrier_name_extract(representation): ...   # call-time global lookup
def _carrier_name_validate(candidate): ...
def _carrier_name_normalize(value): ...

CARRIER_NAME_SPEC = FieldExtractorSpec(
    field_name=CARRIER_NAME_FIELD,
    extractor_name=CARRIER_NAME_EXTRACTOR_NAME,
    extractor_version=CARRIER_NAME_EXTRACTOR_VERSION,
    configuration_fingerprint=CARRIER_NAME_CONFIGURATION_FINGERPRINT,
    extract=_carrier_name_extract,
    validate=_carrier_name_validate,
    normalize=_carrier_name_normalize,
)

CANDIDATE_PERSISTENCE_SPECS: tuple[FieldExtractorSpec, ...] = (
    POLICY_NUMBER_SPEC,
    EFFECTIVE_DATE_SPEC,
    EXPIRATION_DATE_SPEC,
    INSURED_NAME_SPEC,
    CARRIER_NAME_SPEC,  # fifth (D-M07H-3)
)

def persist_carrier_name_candidates(session, *, document, extraction_run_id, representation):
    """Thin wrapper delegating with CARRIER_NAME_SPEC."""
```

No `extraction_jobs.py` interface changes. No `core/telemetry.py` changes.

## Database impact

- New migration required: **no** — fifth writer over existing M05 tables (`pipeline_component_runs`, `extraction_candidates`, `extraction_candidate_evidence`).
- Rows per shadowed save (both flags on, core persisted): 5 `field_extractor` component runs; candidates/evidence for all five fields.
- Delete order: **unchanged** (unfiltered by field/implementation).
- Backfill: none. Upgrade/downgrade: n/a.
- Tenant isolation: identical to M06c/M07f; assert consistency for carrier_name rows.
- Binary/artifact handling: none.
- **PII/commercial-identifier note:** `raw_value`/`normalized_value` will durably store carrier brand strings when shadow is on — accepted M05 pattern; retention/access unchanged from other candidate rows.

## Feature flags and authority

- Flag: **reuse `CANDIDATE_PERSISTENCE_MODE`** (`disabled|shadow`, default `disabled`); no new flags (D-M07H-2).
- Disabled: no candidate queries/writes/events for any field; save byte-identical to M07g tip.
- Shadow: rows written post-save in caller's UoW, one SAVEPOINT per field; save outcome identical whether each writer succeeds/skips/fails.
- Hard dependency: all fields require same-save core `persisted`; else each emits `regions_missing` skip (five skip events).
- Independent of `CANDIDATE_GENERATION_MODE` (save-time persistence does not require generation shadow).
- Operator-visible delta when already on persistence shadow: one additional value-free event per save + carrier_name rows on next save.
- Promotion not included: nothing reads these rows; Gemini remains sole authority.

## Security

- Carrier brand names are commercial identifiers (less sensitive than personal `insured_name`). Values stored **only** in M05 `raw_value`/`normalized_value` — nowhere in telemetry, logs, or exception paths.
- Telemetry allowlist unchanged key-for-key; tests must forbid `carrier_name`, `raw_value`, `normalized_value`, `text`, `snippet`, `filename`, `content` in metadata.
- **D-M07H-9:** do **not** add `carrier_name` to `core/telemetry.py` `SENSITIVE_KEYS` in this slice (zero `telemetry.py` diff). Value-free discipline is enforced by allowlist + forbidden-key tests (extends D-M07G-7; mirrors M07f persistence-slice pattern of not expanding redaction registry).
- No new secrets, providers, artifact reads, retention surface, or authorization change; tenant-scoped rows as all M05 candidates.

## Cost/latency

- Zero provider calls; `estimated_cost_usd = 0.0`.
- No additional parse: extractor runs over representation already produced pre-save.
- Incremental cost: one pure-function carrier_name extraction + fifth region-index build (M07b R5 carry-over; consolidation = M08) + inserts. Measured via per-field `duration_ms`.

## Telemetry

One `candidate_persistence_observed` event **per field** per shadow attempt (**five** per save; none when disabled), including gated skips. Allowlist identical to M06c/M07f. Emission failures swallowed. **Behavior delta vs M07f:** five events per shadowed save instead of four.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (both flags shadow) | integration | 5 `field_extractor` runs with distinct identities; candidates + evidence for fields present on PDF; five events; save unchanged |
| Direct-writer success | unit | `persist_carrier_name_candidates` writes component run (carrier identity), candidates with normalized casefold name (e.g. `progressive`), region-linked evidence |
| Empty/missing (no Carrier label) | unit | carrier outcome `persisted` with `candidate_count == 0`; component run exists; other fields unaffected |
| Invalid candidate (too_short / implausible_charset) | unit | invalid row persisted with correct `validation_reason_code`; competing names persist as separate rows |
| Duplicate/idempotent (re-save) | unit | **new** `test_idempotent_rewrite_clears_all_five_fields`; shared delete clears all five; second-save values present; **zero delete-order code change**; leave `test_idempotent_rewrite_clears_all_four_fields` unmodified |
| Feature flag disabled | integration | zero candidate writes/events; existing disabled test passes untouched |
| Core-persist dependency | integration | core ≠ `persisted` → five skip events (`regions_missing`) with per-field identity (evolution 3) |
| Field independence | integration | injected carrier extractor failure → its outcome `failed`, SAVEPOINT rolled back, zero carrier rows/run; other four fields + save unaffected |
| Unresolved evidence ref | unit | monkeypatch `extract_carrier_name_candidates`; unresolved ref skipped/counted; candidate persists; no invented `region_id` |
| Tenant mismatch | unit | refuse rows; outcome carries carrier identity |
| Baseline unchanged | regression | save disposition/message/policy_id identical; M07g shadow tests untouched |
| Evidence integrity / value-free telemetry | assertion | evidence resolves via (page, word, reading_order); `test_telemetry_identity_from_carrier_name_outcome` forbids `carrier_name` + value keys; allowlist unchanged; `SENSITIVE_KEYS` unchanged |
| Migration | n/a | no schema change |

**Exactly three permitted evolutions of existing assertions** (list in PR description; anything further is a stop condition):
1. `test_shadow_save_persists_candidates_and_evidence` (:669): run count `4` → `5`.
2. `test_shadow_save_emits_per_field_telemetry` (:1384–1400): `len(outcomes)` `4` → `5`; add fifth-position carrier field/extractor identity; run count `4` → `5`.
3. `test_core_dependency_emits_skip_per_field` (:1443–1455): `len(outcomes)` `4` → `5`; field-name set and per-index identity gain `policy.carrier_name`.

No other existing test in `tests/test_candidate_persistence.py` (or M04/M06/M07 suites, including `tests/test_carrier_name_shadow.py`) may be modified or weakened.

## Verification commands

```text
pytest tests/test_candidate_persistence.py -v
pytest tests/test_carrier_name_shadow.py tests/test_insured_name_shadow.py tests/test_expiration_date_shadow.py tests/test_effective_date_shadow.py tests/test_policy_number_shadow.py tests/test_document_core_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
git diff -- core/application/extraction_jobs.py   # must be empty
git diff -- core/telemetry.py                     # must be empty
```

No migration commands. Live accuracy intentionally skipped.

## Acceptance criteria

Packet-specific:

- [ ] `persist_carrier_name_candidates` writes its own `field_extractor` component run (carrier-name identity), all candidates with validation columns, and region-linked evidence, only when the same save's core outcome is `persisted`.
- [ ] `core/application/extraction_jobs.py` has **zero diff**.
- [ ] `core/telemetry.py` has **zero diff** (no `SENSITIVE_KEYS` change).
- [ ] Policy-number, effective-date, expiration-date, and insured-name behavior invisible to the change: wrappers/specs/existing unit tests pass unmodified (except the three documented evolutions).
- [ ] Per-field independence proven for the new field; existing independence tests pass unmodified.
- [ ] One event per field in every shadow attempt (five per save), including gated skips; identity field-correct; allowlist unchanged; **no** `carrier_name`/value/text leakage (tested).
- [ ] Re-save idempotency for all five fields with **zero** changes to `_delete_document_core_rows`.
- [ ] No `extracted_fields` resolution column written; no new flags; no migration; underwriter untouched.
- [ ] Only the three documented existing-assertion evolutions occur.
- [ ] Milestone branch based on M07g tip (`9e7417b`), not bare NEP.

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet (`docs/EXTRACTION.md`, ExecPlan, README index, `.env.example` comment).
- [ ] Rollback steps below remain accurate after the change.

## Stop conditions

Stop and report when:

- repository contradicts this packet (spec already exists, hook needs changes, delete filters by field, evidence-ref formats diverge, M07g module missing on base);
- an old migration would need editing, or any schema change becomes necessary;
- authority would change (anything reads candidate rows for canonical decisions);
- append cannot be absorbed without modifying existing tests beyond the three documented evolutions;
- scope pressure adds underwriter, another field, registry, region-index sharing, resolution persistence, review UI, M08, SENSITIVE_KEYS expansion, or held-stack merge work;
- `extraction_jobs.py` or `telemetry.py` would need a non-empty diff;
- rollback cannot be defined.

## Rollback

- Runtime: set `CANDIDATE_PERSISTENCE_MODE=disabled` — disables persistence for **all five** fields (single lever; D-M07H-8).
- Data: inert shadow rows; optional FK-order delete unchanged from M06c.
- Code: revert milestone branch; restores four-field spec tuple. Stale carrier rows cleared by next re-save shared delete.
- Gemini baseline untouched throughout.
- No migration to reverse.

## Decision Log (proposed for approval)

- **D-M07H-1 — Pure spec append; zero hook changes.** Required `extraction_jobs.py` diff is a stop condition. (Mirrors D-M07F-1.)
- **D-M07H-2 — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save `persisted` core outcome.** No new flags.
- **D-M07H-3 — Append order: carrier_name fifth**, after policy number, effective date, expiration date, insured name. Skip/event ordering follows tuple order.
- **D-M07H-4 — Call-time global-lookup wrappers** (`_carrier_name_extract/_validate/_normalize`) so monkeypatches of `core.application.candidate_persistence.extract_carrier_name_candidates` work.
- **D-M07H-5 — One event per field including gated skips → five events per shadowed save.** Value-free delta vs M07f's four.
- **D-M07H-6 — Zero changes to `_delete_document_core_rows`.** Unfiltered deletes already cover a fifth field.
- **D-M07H-7 — Extend `tests/test_candidate_persistence.py`; exactly three documented 4→5 evolutions; add new five-field idempotency test; leave `test_idempotent_rewrite_clears_all_four_fields` unmodified.** (Mirrors M07f's add-not-mutate pattern.)
- **D-M07H-8 — No per-field rollback lever.** Disabling the flag disables all five fields.
- **D-M07H-9 — Value-free persistence telemetry without `SENSITIVE_KEYS` change:** durable storage only in M05 value columns; telemetry/tests forbid `carrier_name` and value keys; `core/telemetry.py` remains zero-diff (extends D-M07G-7; does not expand redaction registry in this slice).
- **D-M07H-10 — Branch base is M07g tip under HOLD.** Milestone branch from `extract/07g-carrier-name-shadow` @ `9e7417b`; merge sequencing of M07e→M07f→M07g→M07h is a human decision outside this packet; Worker does not merge any branch to NEP.
- **D-M07H-11 — Underwriter remains out of scope.** No `underwriter_name` extraction/persistence (M07i); do not broaden carrier labels.

## Known risks

- **R1:** Carrier brand strings durably stored in `extraction_candidates` when persistence shadow on — accepted M05 pattern; document at approval; shadow-only authority.
- **R2:** Telemetry leakage — mitigated by allowlist + forbidden-key assertions including `carrier_name` (without SENSITIVE_KEYS membership).
- **R3:** Stacked PR on unmerged M07e–M07g — mitigated by D-M07H-10; human chooses merge order.
- **R4:** Three permitted test evolutions could mask regression — Reviewer diffs against exactly those three.
- **R5:** Operators already on `CANDIDATE_PERSISTENCE_MODE=shadow` see a fifth event + carrier rows immediately — confirm at approval.
- **R6:** Region index built five times per save — accepted M07b R5 carry-over; M08 concern.
- **R7:** Underwriter conflation — M07g extractor already excludes underwriter labels; M07h must not reopen that surface (D-M07H-11).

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
12. Next bounded task → **M07i `policy.underwriter_name` in-memory shadow** (not authorized here)

Follow-ons (not in this packet): human merge sequencing for held M07e–M07h stack → NEP; M07i underwriter shadow; M08 resolver persistence; authority promotion.