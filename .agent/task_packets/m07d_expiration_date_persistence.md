# Task Packet — M07d Expiration-Date Candidate and Evidence Persistence

Status: **APPROVED — implementation authorized (2026-08-07).** Rebase milestone branch from current `new-extraction-pipeline` tip (planning tip `7494274` is stale; includes cleanup Packets 1–4).

## Task identity

- Milestone: M07 — Scalar extractors (slice D: save-time persistence for `policy.expiration_date`, completing the M07c field through the M06c/M07b persistence leg)
- Task: When `CANDIDATE_PERSISTENCE_MODE=shadow` and the document-core writer reports `persisted` in the same save, additionally run the M07c deterministic expiration-date extractor over the already-parsed representation and durably write a third `field_extractor` component run, all expiration-date candidates (valid and invalid) with validation columns, and evidence rows linked to the freshly written `document_regions` — as the third entry of the existing per-field loop, in its own SAVEPOINT and containment boundary, one value-free telemetry event per field, never able to fail the save.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `7494274`, includes M07b `7bd5ecb` and M07c `ea78084`; working tree clean at planning)
- Milestone branch: `extract/07d-expiration-date-persistence`
- Authority effect: `shadow` (persistence-only observation; canonical save semantics unchanged; nothing reads these rows)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Required reading

1. `AGENTS.md` — M07 (scalar extractors), feature flags, database evolution, security, insurance-domain invariants
2. Accepted ADRs/decisions: ADR-0001 (document identity at save time, inherited unchanged); D-M06C-1..11 (writer conventions); D-M07B-1..9 (generalized field-spec writer this packet extends); D-M07C-1 (persistence for this field explicitly deferred to M07d); D-M07C-3 (dotted field path `policy.expiration_date`)
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07d_expiration_date_persistence.md` (companion file; Worker instantiates Progress)
4. Architecture roadmap: §12.4 Phase 3 — "Persist all candidates and evidence in shadow mode; continue using current canonical result"
5. Relevant implementation files:
   - `core/application/candidate_persistence.py` — M07b generalized writer (**the only runtime file that changes**): `FieldExtractorSpec` :58, wrapper-function pattern for call-time global lookup :71–97, `POLICY_NUMBER_SPEC`/`EFFECTIVE_DATE_SPEC` :100–118, `CANDIDATE_PERSISTENCE_SPECS` :120–123, generic `persist_field_candidates` :143, thin wrappers :218–249
   - `core/application/extraction_jobs.py` — **no changes**: `_maybe_persist_candidates_after_save` :1594 iterates `CANDIDATE_PERSISTENCE_SPECS` generically :1610; `_resolve_candidate_persistence_context` :1627 resolves gating once; `_candidate_persistence_outcome_for_spec` :1665 builds per-spec skip outcomes from spec identity; `_emit_candidate_persistence_telemetry` :1689 reads identity from the outcome
   - `core/application/document_core_persistence.py` — **no changes**: `_delete_document_core_rows` :184–224 deletes all candidates (no field filter) and all `field_extractor` runs (no implementation filter)
   - `modules/extraction/expiration_date_candidates.py` — M07c module (**no changes**): `extract_expiration_date_candidates`, `validate_expiration_date_candidate`, `normalize_expiration_date`, `EXPIRATION_DATE_FIELD`, `EXPIRATION_DATE_EXTRACTOR_NAME/_VERSION`, `CONFIGURATION_FINGERPRINT`; evidence-ref format `page=<n>;word=<reading_order>` (:207–208) identical to the writer's `_EVIDENCE_REF_RE`
6. Relevant tests: `tests/test_candidate_persistence.py` (current structure incl. the M07b effective-date mirror tests :851–1480), `tests/test_expiration_date_shadow.py` (fixture conventions for synthetic expiration-date representations)
7. Database/security docs: `docs/DATABASE.md`, `docs/SECURITY.md`, `docs/EXTRACTION.md`

## Verified current behavior

- NEP tip `7494274`; M07b merged (`7bd5cb`→`e7fb31f` confirm), M07c merged (`ea78084`→`7494274` confirm); `git status --short` clean; branch `new-extraction-pipeline`. VERIFIED.
- The candidate-persistence hook is already fully field-generic: flag gate → resolve context once → `for spec in CANDIDATE_PERSISTENCE_SPECS` with per-spec try/except → per-spec skip outcomes carrying spec identity → generic emitter (`extraction_jobs.py:1602–1687`). Appending a spec is the **only** integration step. VERIFIED.
- `persist_field_candidates` is SAVEPOINT-contained (`candidate_persistence.py:189`), returns identity-carrying `CandidatePersistenceOutcome` in every status (`run_not_linked` :162, `tenant_mismatch` :169, `extractor_failed` :181, `persist_failed` :199, `persisted` :206), and never raises to callers. VERIFIED.
- Existing specs use module-level wrapper functions (`_effective_date_extract` etc. :86–97) that perform call-time global lookup so test monkeypatches of `core.application.candidate_persistence.extract_*` attributes work (comment :74; exercised by `test_effective_date_unresolved_evidence_ref_skipped` :1140 and independence tests :1227, :1303). The expiration spec must follow the same pattern. VERIFIED.
- Rewrite idempotency: `_delete_document_core_rows` deletes evidence → all candidates unfiltered by field (:191–214) → all `field_extractor` runs unfiltered by implementation (:216–224) → regions → pages. A third field's rows are cleared on every re-save with zero delete changes (D-M06C-3 working as designed; documented in `docs/EXTRACTION.md:68`). VERIFIED.
- M07c module exports everything a `FieldExtractorSpec` needs; validation reason codes (`parseable_date`/`unparseable_date`/`implausible_year`) fit the existing `validation_reason_code` column; `normalize_expiration_date` yields ISO dates for the two accepted formats. VERIFIED.
- Flags: `CANDIDATE_PERSISTENCE_MODE` (`disabled|shadow`, default disabled) fully threaded since M06c; no platform config changes needed. VERIFIED (`test_candidate_persistence_mode_resolver_and_threading` :257).
- Test coupling that constrains design — exactly three existing assertions count field totals and must evolve 2→3:
  1. `test_shadow_save_persists_candidates_and_evidence` :651–656 — `field_extractor` run count `== 2`;
  2. `test_shadow_save_emits_per_field_telemetry` :1370–1383 — `len(outcomes) == 2`, per-index field/extractor identity, run count `== 2`;
  3. `test_core_dependency_emits_skip_per_field` :1425–1433 — `len(outcomes) == 2`, two-field name set, per-index identity.
  VERIFIED. Also VERIFIED unaffected: `test_core_dependency_skips_regions_missing` (asserts `outcomes[0]` only :741), both field-independence tests (per-field `by_field` lookups and implementation-name-filtered counts :1241–1276, :1317–1334), and `test_idempotent_rewrite_clears_both_fields` (calls the two wrappers directly, not the spec loop :1041–1114).
- Known limitation this packet resolves: expiration-date candidates exist only in memory (M07c shadow); D-M07C-1 explicitly deferred their persistence to this slice.

## Objective

> After a successful job-mediated save with `DOCUMENT_CORE_PERSISTENCE_MODE=shadow` and
> `CANDIDATE_PERSISTENCE_MODE=shadow`, when the document-core writer reports `persisted`,
> the saved document has **three** `pipeline_component_runs` rows of `component_type="field_extractor"`
> (one per extractor implementation), expiration-date `extraction_candidates` rows (valid and
> invalid, with validation columns) alongside the existing policy-number and effective-date rows,
> and `extraction_candidate_evidence` rows linked to the just-written regions for every resolvable
> expiration-date evidence ref — with exactly one value-free `candidate_persistence_observed`
> event per field (three per save, including gated skips), idempotent on re-save, invisible when
> disabled, and unable to fail or alter the save in any flag state or failure mode.

## Scope

Allowed files/modules:

- `core/application/candidate_persistence.py` — import the M07c module; add `_expiration_date_extract/_validate/_normalize` call-time wrappers; add `EXPIRATION_DATE_SPEC`; append it to `CANDIDATE_PERSISTENCE_SPECS`; add `persist_expiration_date_candidates` thin wrapper
- `tests/test_candidate_persistence.py` — extend with expiration-date mirror cases; exactly three documented assertion evolutions (see test matrix notes)
- `docs/EXTRACTION.md` — extend the persistence section heading/content to "(M06c / M07b / M07d)"; "both fields" wording becomes three fields; per-save event count updated
- `docs/execplans/insurance_document_intelligence_m07d_expiration_date_persistence.md` (new) + `docs/execplans/README.md` (index row after the M07c row)
- `.agent/task_packets/m07d_expiration_date_persistence.md` (this packet)
- `.env.example` — comment-only clarification that `CANDIDATE_PERSISTENCE_MODE` now persists three fields (no new variables)

Expected additions or changes: exactly the interfaces below; nothing else.
**No changes** to `core/application/extraction_jobs.py` (verified generic), `core/application/document_core_persistence.py`, `core/application/expiration_date_shadow.py`, `core/application/effective_date_shadow.py`, `core/application/policy_number_shadow.py`, `core/extraction_service.py`, `modules/extraction/expiration_date_candidates.py`, `modules/extraction/effective_date_candidates.py`, `modules/extraction/policy_number_candidates.py`, `core/platform/config.py`, `core/platform/runtime.py`, or `core/platform/streamlit_adapter.py`.

## Non-goals

Do not:

- add `named_insured`, `carrier`, `NAIC`, or any other field (each is its own M07 slice);
- write `extracted_fields.selected_candidate_id` or any resolution column; no resolver output is persisted anywhere (resolution persistence remains M08 territory);
- add new feature flags, `RuntimeSettings` fields, or platform-config changes;
- modify `extraction_jobs.py` — if the append turns out to require hook changes, that is a stop condition, not a scope expansion;
- change `_delete_document_core_rows` (verified unnecessary — D-M07D-6);
- modify the M07c in-memory shadow, its extractor module, telemetry, or tests;
- re-parse the document (reuse the representation already produced pre-save);
- persist region text, matched snippets, or any new text column — candidate `raw_value`/`normalized_value` remain the only value-bearing columns per the accepted M05 schema;
- invent `region_id` values or synthesize evidence for unresolved refs;
- hook the Streamlit direct save path (M06b documented limitation, unchanged);
- add a migration or alter any table;
- introduce a dynamic extractor registry, plugin discovery, shared region-index cache, or multi-field planner (M08);
- parse policy-period ranges or prose dates (M07c non-goal inherited);
- add OCR, providers, retries, caching, or escalation;
- change canonical save behavior;
- remove the current Gemini baseline;
- add unrelated future architecture.

## Architecture invariants

- Provider outputs map into provider-neutral contracts — the writer consumes `DocumentRepresentation` and M02 candidate types only.
- Missing evidence does not become invented data — unresolved refs are skipped and counted; a candidate with zero resolvable refs still persists.
- Competing candidates are preserved — all candidates persist, valid and invalid; conflicting expiration dates become multiple rows, never a merged or dropped value.
- New behavior defaults to disabled; shadow never alters the save result, disposition, message, or policy data.
- Field independence: an expiration-date persist failure never affects the policy-number or effective-date persists, and vice versa (separate SAVEPOINTs, separate containment, separate events) — guaranteed by the existing per-spec loop, re-proven by tests.
- Previous extraction and policy history remain immutable.
- No external calls; the write phase is DB-only over the pre-save parse.
- Tenant boundaries: all rows copy `document.tenant_id`; composite FKs enforce consistency; the writer's existing tenant-mismatch refusal applies per field.
- Old Alembic revisions are immutable (no migration in this packet).
- `modules/extraction` gains no `core/application` import (direction unchanged; the dependency is application → modules, as today).

## Expected interfaces

```python
# core/application/candidate_persistence.py — additions only; no existing symbol changes

from modules.extraction.expiration_date_candidates import (
    CONFIGURATION_FINGERPRINT as EXPIRATION_DATE_CONFIGURATION_FINGERPRINT,
    EXPIRATION_DATE_EXTRACTOR_NAME,
    EXPIRATION_DATE_EXTRACTOR_VERSION,
    EXPIRATION_DATE_FIELD,
    extract_expiration_date_candidates,
    normalize_expiration_date,
    validate_expiration_date_candidate,
)

def _expiration_date_extract(representation): ...   # call-time global lookup so
def _expiration_date_validate(candidate): ...       # monkeypatches of the module
def _expiration_date_normalize(value): ...          # attributes work (D-M07D-4)

EXPIRATION_DATE_SPEC = FieldExtractorSpec(
    field_name=EXPIRATION_DATE_FIELD,
    extractor_name=EXPIRATION_DATE_EXTRACTOR_NAME,
    extractor_version=EXPIRATION_DATE_EXTRACTOR_VERSION,
    configuration_fingerprint=EXPIRATION_DATE_CONFIGURATION_FINGERPRINT,
    extract=_expiration_date_extract,
    validate=_expiration_date_validate,
    normalize=_expiration_date_normalize,
)

CANDIDATE_PERSISTENCE_SPECS: tuple[FieldExtractorSpec, ...] = (
    POLICY_NUMBER_SPEC,        # order preserved (D-M07B-4);
    EFFECTIVE_DATE_SPEC,       # expiration appended third (D-M07D-3)
    EXPIRATION_DATE_SPEC,
)

def persist_expiration_date_candidates(session, *, document, extraction_run_id, representation):
    """Thin wrapper delegating with EXPIRATION_DATE_SPEC (mirrors the two existing wrappers)."""
```

No `extraction_jobs.py` interface changes: the hook loop, context resolver, per-spec skip construction, and emitter are already spec-driven (verified at :1610, :1665–1687).

## Database impact

- New migration required: **no** — third writer implementation over existing M05 tables.
- Rows per shadowed save (both flags on, core persisted): 3 `field_extractor` component runs (one per extractor implementation), candidates and evidence for all three fields.
- Constraints exercised: composite tenant FKs; `uq_candidate_evidence_candidate_region` (existing per-candidate dedupe reused); NOT NULL `region_id` honored by skipping unresolved refs.
- Delete order: **unchanged.** VERIFIED that `_delete_document_core_rows` deletes all candidates unfiltered by field and all `field_extractor` runs unfiltered by implementation.
- Backfill: none. Upgrade/downgrade: n/a.
- Tenant isolation: identical to M06c/M07b; the per-field writer refuses cross-tenant writes; tests assert consistency for expiration-date rows.
- Binary/artifact handling: none — representation reused; no new artifact reads.

## Feature flags and authority

- Flag: **reuse `CANDIDATE_PERSISTENCE_MODE`** (`disabled|shadow`, default `disabled`); no new flags, resolvers, or threading (D-M07D-2, extending D-M07B-2/D-M07-2).
- Disabled behavior: no candidate queries, writes, or events for any field; save byte-identical to current NEP tip. The M06c documented exception stands: the shared delete clears previously written candidate rows (now all three fields) whenever `DOCUMENT_CORE_PERSISTENCE_MODE=shadow` triggers a rewrite.
- Shadow behavior: rows written post-save in the caller's unit of work, one SAVEPOINT per field; save outcome identical whether each field's writer succeeds, skips, or fails, in any combination.
- Hard dependency (inherits D-M06C-2): all fields require a `persisted` document-core outcome in the same save; otherwise each field emits a `regions_missing` skip event and writes nothing (three skip events per gated save).
- Operator-visible change when already running `CANDIDATE_PERSISTENCE_MODE=shadow`: one additional value-free event per save and expiration-date rows appear on next save. Documented in `docs/EXTRACTION.md` and `.env.example` comments.
- Promotion not included: nothing reads these rows; no resolution columns written; Gemini remains sole authority.

## Security

- Expiration dates are quasi-identifying (same class as M07a/M07c dates). Raw/normalized values are stored **only** in the accepted M05 `raw_value`/`normalized_value` columns — exactly as the two existing fields — and appear nowhere else: telemetry, logs, and exception paths carry only counts, statuses, reason codes, identities, and durations, asserted key-by-key in tests.
- No document text, snippets, filenames, or PII in any telemetry field; the metadata allowlist is unchanged key-for-key.
- No new secrets, providers, artifact reads, retention surface, or authorization change; candidate rows follow the same tenant-scoped access as all M05 rows; retention/deletion propagation unchanged (candidate chain deletes before regions).

## Cost/latency

- Zero provider calls, zero tokens, `estimated_cost_usd = 0.0` per event.
- No additional parse: the extractor runs over the representation the save already produced. Incremental cost per shadowed save: one pure-function expiration-date extraction, a third region-index query set (index rebuilt per field — accepted M07b R5 carry-over; consolidation remains an M08 planner concern), and the expiration-date row inserts. Measured via per-field `duration_ms`.
- Telemetry now provides per-field evidence-coverage measurement for the third scalar.

## Telemetry

One `candidate_persistence_observed` event **per field** per shadow attempt (three per save; none when the flag is disabled), including gated skips — no emitter changes; identity comes from the outcome as built by the existing generic hook. Metadata allowlist identical key-for-key to M06c/M07b: `stage="candidate_persistence"`, `mode="shadow"`, `reason_code`, `field_name`, `candidate_count`, `valid_candidate_count`, `evidence_link_count`, `unresolved_evidence_count`, `extractor_name`, `extractor_version`, `configuration_fingerprint`, `provider_call_count=0`, `retry_count=0`, `estimated_cost_usd=0.0`. Emission failures swallowed. **Behavior delta vs M07b:** three events per shadowed save instead of two (and three skip events on gated saves instead of two) — value-free, documented.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (both flags shadow, doc has all three fields) | integration (in-memory DB) | 3 `field_extractor` runs with distinct implementation identities; candidates + region-linked evidence for all three fields; three events with correct per-field identity; save result unchanged |
| Direct-writer success | unit | `persist_expiration_date_candidates` writes its component run (expiration identity), candidates with `normalized_value` ISO date, region-linked evidence; outcome carries expiration identity |
| Empty/missing (no expiration label) | unit | expiration outcome `persisted` with `candidate_count == 0`; its component run exists; other fields unaffected |
| Invalid candidate (implausible year, e.g. 1889) | unit | expiration candidate persisted with `validation_status="invalid"`, reason `implausible_year`; conflicting dates persist as competing rows |
| Duplicate/idempotent (re-save) | unit | shared delete clears all three fields' rows; second-save values present, first-save values absent, for all three fields; **no delete-order code change (assert current delete suffices)** |
| Feature flag disabled | integration | zero candidate queries/writes/events for any field; save byte-identical; existing disabled test passes untouched |
| Core-persist dependency | integration | core outcome ≠ `persisted` → three skip events (`regions_missing`), each carrying its field identity; no rows (evolution 3) |
| Field independence | integration | injected expiration extractor failure → its outcome `failed`, SAVEPOINT rolled back, zero expiration rows/run; policy-number and effective-date rows and events unaffected; save succeeds. Existing both-direction M07b independence tests pass unmodified (verified: per-field lookups) |
| Unresolved evidence ref | unit | expiration ref not matching a persisted region → skipped, counted; candidate persists; no invented `region_id` (monkeypatch `extract_expiration_date_candidates` — requires the call-time wrapper, D-M07D-4) |
| Tenant mismatch | unit | `persist_expiration_date_candidates` refuses rows when run tenant ≠ document tenant; outcome carries expiration identity |
| Baseline unchanged | regression | save disposition/message/policy_id identical across flag states; M07c shadow tests untouched |
| Evidence integrity | assertion | every expiration evidence row resolves via (page_number, 'word', reading_order); telemetry identity-from-outcome test mirrors `test_telemetry_identity_from_effective_date_outcome` with expiration constants; allowlist key set unchanged |
| Migration | n/a | no schema change; M05 schema tests still green |

**Exactly three permitted evolutions of existing assertions** (list them in the PR description; anything further is a stop condition):
1. `test_shadow_save_persists_candidates_and_evidence` (:651–656): `field_extractor` run count `2` → `3`.
2. `test_shadow_save_emits_per_field_telemetry` (:1370–1383): `len(outcomes)` `2` → `3`; add third-position expiration field/extractor identity assertions; run count `2` → `3`.
3. `test_core_dependency_emits_skip_per_field` (:1425–1433): `len(outcomes)` `2` → `3`; field-name set and per-index identity gain expiration.

No other existing test in `tests/test_candidate_persistence.py` (or any M04/M06/M07 suite) may be modified or weakened. In particular `test_idempotent_rewrite_clears_both_fields`, `test_core_dependency_skips_regions_missing`, and both field-independence tests are verified to pass unmodified.

## Verification commands

```text
pytest tests/test_candidate_persistence.py -v
pytest tests/test_expiration_date_shadow.py tests/test_effective_date_shadow.py tests/test_policy_number_shadow.py tests/test_document_core_persistence.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

No migration commands (no schema change). Live accuracy intentionally skipped: no provider behavior changes.

## Acceptance criteria

- [ ] `persist_expiration_date_candidates` writes its own `field_extractor` component run (expiration-date implementation identity), all candidates with validation columns, and region-linked evidence, only when the same save's core outcome is `persisted`.
- [ ] `core/application/extraction_jobs.py` has **zero diff** (the append is absorbed by the existing generic loop).
- [ ] Policy-number and effective-date behavior invisible to the change: their wrappers, specs, and all existing unit tests pass unmodified.
- [ ] Per-field independence proven for the new field (failure-injection test); existing both-direction tests pass unmodified.
- [ ] One event per field in every shadow attempt (three per save), including gated skips; identity values field-correct; allowlist unchanged key-for-key; no value/text leakage (tested).
- [ ] Re-save idempotency for all three fields with **zero** changes to `_delete_document_core_rows`.
- [ ] No `extracted_fields` resolution column written; no new flags; no migration.
- [ ] Only the three documented existing-assertion evolutions occur.
- [ ] Baseline remains available; canonical save behavior unchanged.
- [ ] Focused tests and deterministic suite pass; `docs/EXTRACTION.md`, ExecPlan, README index, and `.env.example` comment updated.
- [ ] Rollback documented.

## Stop conditions

Stop and report when:

- the repository contradicts this packet (e.g. an expiration-date spec or wrapper already exists, `extraction_jobs.py` turns out to require changes, the delete order filters by field, or evidence-ref formats diverge);
- an old migration would need editing, or any schema change becomes necessary;
- authority would change (anything starts reading candidate rows for canonical decisions, or resolution columns get written);
- the append cannot be absorbed without modifying existing tests beyond the three documented evolutions;
- scope pressure adds another field, a registry, region-index sharing, resolution persistence, or review UI;
- rollback cannot be defined.

## Rollback

- Runtime: set `CANDIDATE_PERSISTENCE_MODE=disabled` — immediate; disables persistence for **all three** fields (same single lever as M06c/M07b; no per-field rollback by design, D-M07D-8). No reader depends on the rows.
- Data: inert shadow rows; if removal desired, delete in FK order `extraction_candidate_evidence` → `extraction_candidates` → `pipeline_component_runs` (`component_type='field_extractor'`) — unchanged from M06c.
- Code: revert the milestone branch commits; restores exactly the M07b two-field spec tuple. Stale expiration rows left behind are cleared by the next re-save's shared delete (which never filtered by field).
- Gemini baseline untouched throughout.

## Decision Log (proposed for approval)

- **D-M07D-1 — Pure spec append; zero hook changes.** Evidence: `_maybe_persist_candidates_after_save` iterates `CANDIDATE_PERSISTENCE_SPECS` generically, builds per-spec skip outcomes from spec identity, and the emitter reads identity from the outcome (`extraction_jobs.py:1610–1687`). The M07b generalization means M07d touches exactly one runtime file. A required `extraction_jobs.py` diff is a stop condition.
- **D-M07D-2 — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save `persisted` core outcome** (inherits D-M06C-2/D-M07B-2). No new flags or threading.
- **D-M07D-3 — Append order: expiration third**, after policy number and effective date (extends D-M07B-4). Skip/event ordering follows tuple order; evolved tests assert third-position identity.
- **D-M07D-4 — Call-time global-lookup wrapper functions** (`_expiration_date_extract/_validate/_normalize`) mirroring the existing pattern (`candidate_persistence.py:71–97`) so test monkeypatches of `core.application.candidate_persistence.extract_expiration_date_candidates` work, matching how M07b tests inject failures and unresolved refs.
- **D-M07D-5 — One event per field including gated skips → three events per shadowed save** (extends D-M07B-5). Accepted delta: gated saves emit three skip events where M07b emitted two — value-free.
- **D-M07D-6 — Zero changes to `_delete_document_core_rows`.** RE-VERIFIED at `document_core_persistence.py:191–224`: candidates deleted unfiltered by field, `field_extractor` runs unfiltered by implementation (D-M06C-3 role-level design).
- **D-M07D-7 — Extend `tests/test_candidate_persistence.py` (not a sibling file)**, reusing its module-private job/save fixtures (D-M07B-7 precedent); exactly three documented existing-assertion evolutions (the three field-count assertions listed in the test matrix).
- **D-M07D-8 — No per-field rollback lever.** Disabling `CANDIDATE_PERSISTENCE_MODE` disables all three fields (D-M07-2/D-M07B-9 precedent: flag scope is the capability, not the field). Decide otherwise at approval, not after implementation.
- **D-M07D-9 — This completes the shadow→persist pairing for the third scalar.** `named_insured`, `carrier`, `NAIC`, and further scalars remain separate future slices; the spec tuple stays a static ordered constant, not a registry.

## Known risks

- **R1:** Declarations pages with adjacent effective/expiration labels can yield wrong-anchored or conflicting candidates (M07c R2); persistence correctly stores them as competing rows — measurement, not a defect to chase here.
- **R2:** The three permitted test evolutions could mask a regression if the Worker exceeds them — the Reviewer must diff `tests/test_candidate_persistence.py` against exactly the three documented changes.
- **R3:** Operators already running `CANDIDATE_PERSISTENCE_MODE=shadow` see a third event per save and new expiration rows immediately on deploy (D-M07D-5/D-M07D-8); confirm acceptable at approval.
- **R4:** Region index built three times per save (once per field) — accepted carry-over of M07b R5; consolidation deferred to the M08 planner, noted in the ExecPlan.
- **R5:** `tests/test_candidate_persistence.py` is ~1,480 lines and will grow toward ~1,900; acceptable under the D-M07B-7 fixture-reuse rationale, but flag a future split (per-field test modules with shared fixtures) as an M08-era cleanup candidate — do not restructure it in this slice.
