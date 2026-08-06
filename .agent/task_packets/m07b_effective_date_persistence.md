# Task Packet — M07b Effective-Date Candidate and Evidence Persistence

Status: **APPROVED FOR IMPLEMENTATION (2026-08-07)**

## Task identity

- Milestone: M07 — Scalar extractors (slice B: save-time persistence for `policy.effective_date`, completing the M07a field through the M06c persistence leg)
- Task: When `CANDIDATE_PERSISTENCE_MODE=shadow` and the document-core writer reports `persisted` in the same save, additionally run the M07a deterministic effective-date extractor over the already-parsed representation and durably write a second `field_extractor` component run, all effective-date candidates (valid and invalid) with validation columns, and evidence rows linked to the freshly written `document_regions` — sequentially after the policy-number persist, each field in its own SAVEPOINT and containment boundary, one value-free telemetry event per field, never able to fail the save.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `35088a7`, includes M07a `ad56cf4`; working tree clean at planning)
- Milestone branch: `extract/07b-effective-date-persistence`
- Authority effect: `shadow` (persistence-only observation; canonical save semantics unchanged; nothing reads these rows)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Required reading

1. `AGENTS.md` — M07 (scalar extractors), feature flags, database evolution, security, insurance-domain invariants
2. Accepted ADRs/decisions: ADR-0001 (document identity at save time, inherited unchanged); D-M06C-1..11 (M06c writer conventions, extended here); D-M07-1 (persistence for this field explicitly deferred to M07b); D-M07-3 (dotted field path `policy.effective_date`)
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07b_effective_date_persistence.md` (draft below; Worker instantiates)
4. Architecture roadmap: §12.4 Phase 3 — "Persist all candidates and evidence in shadow mode; continue using current canonical result" (`docs/architecture/insurance_document_intelligence_architecture_roadmap.md:709–716`)
5. Relevant implementation files:
   - `core/application/candidate_persistence.py` — M06c writer to generalize; `_write_candidates_and_evidence` :123 (policy-number injection points: extract :88, validate :167, normalize :173, field name :182, identity constants :138–142); field-agnostic helpers `_build_word_region_index` :227, `_parse_evidence_ref` :251
   - `core/application/extraction_jobs.py` — hook chain `_maybe_persist_candidates_after_save` :1598 → `_candidate_persistence_outcome_after_save` :1621 (gating + run/document resolution) → writer; `_emit_candidate_persistence_telemetry` :1670 (hardcoded policy-number identity to generalize); call sites :880 and :979
   - `core/application/document_core_persistence.py` — `_delete_document_core_rows` :184–224 (**no changes**; already deletes all candidates and all `field_extractor` runs unfiltered)
   - `modules/extraction/effective_date_candidates.py` — M07a module (**no changes**): `extract_effective_date_candidates`, `validate_effective_date_candidate`, `normalize_effective_date`, `EFFECTIVE_DATE_FIELD`, `EFFECTIVE_DATE_EXTRACTOR_NAME/_VERSION`, `CONFIGURATION_FINGERPRINT`; evidence-ref format `page=<n>;word=<reading_order>` (:206–207) identical to the M06c parser's regex
6. Relevant tests: `tests/test_candidate_persistence.py` (13 tests; structure to extend), `tests/test_effective_date_shadow.py` (fixture conventions for synthetic effective-date PDFs/representations)
7. Database/security docs: `docs/DATABASE.md`, `docs/SECURITY.md`, `docs/EXTRACTION.md`

## Verified current behavior

- NEP tip `35088a7`; M07a merged (`ad56cf4`); `git status --short` clean. VERIFIED.
- Save hook: both call sites (`extraction_jobs.py:880, :979`) already pass `core_outcome` + `representation` into `_maybe_persist_candidates_after_save`; it returns immediately unless `candidate_persistence_mode == "shadow"`, resolves the run/document once, then calls `persist_policy_number_candidates` and emits exactly one `candidate_persistence_observed` event (including on gated skips `regions_missing`/`run_not_linked`). VERIFIED.
- Writer: `persist_policy_number_candidates` is SAVEPOINT-contained (`session.begin_nested()` :97), returns `CandidatePersistenceOutcome` (counts-only dataclass :43–53), never raises to callers for extractor/persist failures. The write body is generic except the five policy-number injection points. VERIFIED.
- Rewrite idempotency: `_delete_document_core_rows` deletes evidence → **all** candidates for the document (no field filter, :191–214) → **all** `component_type="field_extractor"` runs (no implementation filter, :216–224) → regions → pages → document-processor runs. Effective-date rows written by M07b are therefore cleared on every re-save with zero delete-order changes. VERIFIED (this was the express design intent of D-M06C-3).
- Telemetry: `_emit_candidate_persistence_telemetry` hardcodes `POLICY_NUMBER_FIELD`, extractor name/version/fingerprint (:1678, :1683–1685); event allowlist is value-free and asserted key-by-key in `test_telemetry_allowlist_excludes_values`. VERIFIED.
- M07a module exports everything needed, and its `CandidateValidation` reason codes (`parseable_date`/`unparseable_date`/`implausible_year`) fit the existing `validation_reason_code` column. `normalize_effective_date` yields ISO dates for the two accepted formats. VERIFIED.
- Flags: `CANDIDATE_PERSISTENCE_MODE` (`disabled|shadow`, default disabled) fully threaded since M06c (`config.py`, `runtime.py`, `streamlit_adapter.py`, `test_candidate_persistence_mode_resolver_and_threading`). **No platform config changes needed.** VERIFIED.
- Test coupling that constrains design: `test_shadow_save_persists_candidates_and_evidence` asserts `field_extractor` run count == 1 (:631–636) and monkeypatches the emitter with a single-argument shim (:605); `test_core_dependency_skips_regions_missing` captures single-argument outcomes and asserts `outcomes[0]`; `test_telemetry_allowlist_excludes_values` constructs a counts-only outcome. VERIFIED — drives D-M07B-3/D-M07B-7.
- Known limitation this packet resolves: effective-date candidates exist only in memory (M07a shadow); D-M07-1 explicitly deferred their persistence to this slice.

## Objective

> After a successful job-mediated save with `DOCUMENT_CORE_PERSISTENCE_MODE=shadow` and
> `CANDIDATE_PERSISTENCE_MODE=shadow`, when the document-core writer reports `persisted`,
> the saved document has **two** `pipeline_component_runs` rows of `component_type="field_extractor"`
> (one per extractor implementation), effective-date `extraction_candidates` rows (valid and
> invalid, with validation columns) alongside the existing policy-number rows, and
> `extraction_candidate_evidence` rows linked to the just-written regions for every resolvable
> effective-date evidence ref — with exactly one value-free `candidate_persistence_observed`
> event per field, idempotent on re-save, invisible when disabled, and unable to fail or alter
> the save in any flag state or failure mode.

## Scope

Allowed files/modules:

- `core/application/candidate_persistence.py` — generalize: frozen `FieldExtractorSpec`, spec constants, `persist_field_candidates`, thin wrappers; identity fields added to `CandidatePersistenceOutcome`
- `core/application/extraction_jobs.py` — per-field loop in the candidate-persistence hook; emitter reads identity from the outcome instead of policy-number constants
- `tests/test_candidate_persistence.py` — extend with effective-date and per-field cases; exactly two documented assertion evolutions (see test matrix notes)
- `docs/EXTRACTION.md` — extend the M06c section heading/content to "(M06c / M07b)" covering both fields, mirroring how the shadow section covers M06a/M07a
- `docs/execplans/insurance_document_intelligence_m07b_effective_date_persistence.md` (new) + `docs/execplans/README.md` (index row)
- `.agent/task_packets/m07b_effective_date_persistence.md` (this packet)
- `.env.example` — comment-only clarification that `CANDIDATE_PERSISTENCE_MODE` now persists both fields (no new variables)

Expected additions or changes: exactly the interfaces below; nothing else.
**No changes** to `core/platform/config.py`, `core/platform/runtime.py`, `core/platform/streamlit_adapter.py`, `core/application/document_core_persistence.py`, `core/application/effective_date_shadow.py`, `core/application/policy_number_shadow.py`, `core/extraction_service.py`, `modules/extraction/effective_date_candidates.py`, or `modules/extraction/policy_number_candidates.py`.

## Non-goals

Do not:

- add `expiration_date` or any other field (each is its own M07 slice);
- write `extracted_fields.selected_candidate_id` or any resolution column; no resolver output is persisted anywhere (resolution persistence remains M08 territory);
- add new feature flags, `RuntimeSettings` fields, or platform-config changes;
- change `_delete_document_core_rows` (verified unnecessary — see D-M07B-6);
- modify the M07a in-memory shadow, its extractor module, telemetry, or tests;
- re-parse the document (reuse the representation already produced pre-save);
- persist region text, matched snippets, or any new text column — candidate `raw_value`/`normalized_value` JSON remain the only value-bearing columns per the accepted M05 schema;
- invent `region_id` values or synthesize evidence for unresolved refs;
- hook the Streamlit direct save path (M06b documented limitation, unchanged);
- add a migration or alter any table;
- introduce a dynamic extractor registry, plugin discovery, or multi-field planner (the ordered spec tuple is a static constant; planner is M08);
- add OCR, providers, retries, caching, or escalation;
- change canonical save behavior;
- remove the current Gemini baseline;
- add unrelated future architecture.

## Architecture invariants

- Provider outputs map into provider-neutral contracts — the writer consumes `DocumentRepresentation` and M02 candidate types only.
- Missing evidence does not become invented data — unresolved refs are skipped and counted; a candidate with zero resolvable refs still persists.
- Competing candidates are preserved — all candidates persist, valid and invalid; conflicting effective dates become multiple rows, never a merged or dropped value.
- New behavior defaults to disabled; shadow never alters the save result, disposition, message, or policy data.
- Field independence: an effective-date persist failure never affects the policy-number persist, and vice versa (separate SAVEPOINTs, separate containment, separate events).
- Previous extraction and policy history remain immutable.
- No external calls; the write phase is DB-only over the pre-save parse.
- Tenant boundaries: all rows copy `document.tenant_id`; composite FKs enforce consistency; the writer's existing tenant-mismatch refusal applies per field.
- Old Alembic revisions are immutable (no migration in this packet).

## Expected interfaces

```python
# core/application/candidate_persistence.py

@dataclass(frozen=True)
class FieldExtractorSpec:
    field_name: str
    extractor_name: str
    extractor_version: str
    configuration_fingerprint: str
    extract: Callable[[DocumentRepresentation], tuple[FieldCandidate, ...]]
    validate: Callable[[FieldCandidate], CandidateValidation]
    normalize: Callable[[str], str]

POLICY_NUMBER_SPEC: FieldExtractorSpec      # from modules.extraction.policy_number_candidates
EFFECTIVE_DATE_SPEC: FieldExtractorSpec     # from modules.extraction.effective_date_candidates
CANDIDATE_PERSISTENCE_SPECS: tuple[FieldExtractorSpec, ...] = (
    POLICY_NUMBER_SPEC,        # order preserved: policy number first (D-M07B-4)
    EFFECTIVE_DATE_SPEC,
)

@dataclass(frozen=True)
class CandidatePersistenceOutcome:
    status: str                  # "persisted" | "skipped" | "failed"   (unchanged)
    reason_code: str | None      # unchanged vocabulary
    candidate_count: int = 0
    valid_candidate_count: int = 0
    evidence_link_count: int = 0
    unresolved_evidence_count: int = 0
    duration_ms: int | None = None
    # NEW — identity carried on the outcome so the emitter stays single-argument
    # and existing capture shims survive (D-M07B-3):
    field_name: str | None = None
    extractor_name: str | None = None
    extractor_version: str | None = None
    configuration_fingerprint: str | None = None

def persist_field_candidates(
    session: Session,
    *,
    spec: FieldExtractorSpec,
    document: Document,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> CandidatePersistenceOutcome:
    """Generalized body of today's persist_policy_number_candidates: same run/tenant
    guards, same SAVEPOINT, same component-run row shape (component_type stays
    'field_extractor'; implementation identity from the spec), same region-index
    evidence resolution and (candidate, region) dedupe. Outcome carries the spec's
    identity fields in every status, including skips and failures."""

def persist_policy_number_candidates(session, *, document, extraction_run_id, representation):
    """Signature-identical thin wrapper delegating with POLICY_NUMBER_SPEC.
    Existing unit tests keep passing unmodified."""

def persist_effective_date_candidates(session, *, document, extraction_run_id, representation):
    """Thin wrapper delegating with EFFECTIVE_DATE_SPEC."""
```

```python
# core/application/extraction_jobs.py — reshape, additions only in behavior

# _maybe_persist_candidates_after_save:
#   - unchanged flag gate (returns with zero queries/events when mode != "shadow")
#   - resolves gating + run/document ONCE (today's logic in
#     _candidate_persistence_outcome_after_save, refactored into a context resolver)
#   - then iterates CANDIDATE_PERSISTENCE_SPECS in order; per spec, inside its own
#     try/except (one field's unexpected error never suppresses the other):
#       * gated skip (regions_missing / run_not_linked): construct the skip outcome
#         WITH that spec's identity fields and emit it — one event per field
#       * otherwise call persist_field_candidates(spec=spec, ...) and emit
#
# _emit_candidate_persistence_telemetry(outcome):
#   - signature unchanged (static, single argument)
#   - field_name / extractor_name / extractor_version / configuration_fingerprint
#     now read from the outcome; the policy-number constant imports used only for
#     telemetry are removed
#   - metadata key set is UNCHANGED (allowlist identical key-for-key)
```

## Database impact

- New migration required: **no** — second writer for existing M05 tables; second `field_extractor` implementation in `pipeline_component_runs`.
- Rows per shadowed save (both flags on, core persisted): 2 `field_extractor` component runs (one per extractor implementation), candidates and evidence for both fields.
- Constraints exercised: composite tenant FKs; `uq_candidate_evidence_candidate_region` (existing per-candidate dedupe reused); NOT NULL `region_id` honored by skipping unresolved refs.
- Delete order: **unchanged.** VERIFIED that `_delete_document_core_rows` already deletes all candidates unfiltered by field and all `field_extractor` runs unfiltered by implementation, so re-save rewrites both fields atomically with the regions.
- Backfill: none. Upgrade/downgrade: n/a.
- Tenant isolation: identical to M06c; the per-field writer refuses cross-tenant writes; tests assert consistency for effective-date rows.
- Binary/artifact handling: none — representation reused; no new artifact reads.

## Feature flags and authority

- Flag: **reuse `CANDIDATE_PERSISTENCE_MODE`** (`disabled|shadow`, default `disabled`); no new flags, resolvers, or threading (D-M07B-2). This mirrors D-M07-2's reuse of `CANDIDATE_GENERATION_MODE` for both in-memory shadows.
- Disabled behavior: no candidate queries, writes, or events for either field; save byte-identical to current NEP tip. The M06c documented exception stands unchanged: the shared delete clears previously written candidate rows (now both fields) whenever `DOCUMENT_CORE_PERSISTENCE_MODE=shadow` triggers a rewrite.
- Shadow behavior: rows written post-save in the caller's unit of work, one SAVEPOINT per field; save outcome identical whether each field's writer succeeds, skips, or fails, in any combination.
- Hard dependency (inherits D-M06C-2): both fields require a `persisted` document-core outcome in the same save; otherwise each field emits a `regions_missing` skip event and writes nothing.
- Operator-visible change when already running `CANDIDATE_PERSISTENCE_MODE=shadow`: one additional value-free event per save and effective-date rows appear on next save. Documented in `docs/EXTRACTION.md` and `.env.example` comments.
- Promotion not included: nothing reads these rows; no resolution columns written; Gemini remains sole authority.

## Security

- Effective dates are quasi-identifying (M07a D-M07-7). Raw/normalized date values are stored **only** in the accepted M05 `raw_value`/`normalized_value` columns — exactly as policy numbers are — and appear nowhere else: telemetry, logs, and exception paths carry only counts, statuses, reason codes, identities, and durations, asserted key-by-key in tests.
- No document text, snippets, filenames, or PII in any telemetry field.
- No new secrets, providers, artifact reads, retention surface, or authorization change; candidate rows follow the same tenant-scoped access as all M05 rows. Retention/deletion propagation is unchanged (candidate chain deletes before regions — already the documented order).

## Cost/latency

- Zero provider calls, zero tokens, `estimated_cost_usd = 0.0` per event.
- No additional parse: both extractors run over the representation the save already produced. Incremental cost per shadowed save: one pure-function effective-date extraction, one additional region-index query set (the index is rebuilt per field — accepted; sharing it is a trivial later optimization and not worth widening the writer contract now), and the effective-date row inserts. Measured via per-field `duration_ms`.
- Telemetry now provides per-field evidence-coverage measurement (`unresolved_evidence_count`) for the M07 scalar program.

## Telemetry

One `candidate_persistence_observed` event **per field** per shadow attempt (two per save; none when the flag is disabled) — including gated skips, so per-field observability is symmetric. Identical metadata allowlist to M06c, with identity values now field-specific: `stage="candidate_persistence"`, `mode="shadow"`, `reason_code`, `field_name`, `candidate_count`, `valid_candidate_count`, `evidence_link_count`, `unresolved_evidence_count`, `extractor_name`, `extractor_version`, `configuration_fingerprint`, `provider_call_count=0`, `retry_count=0`, `estimated_cost_usd=0.0`. Emission failures swallowed. **Behavior delta vs M06c:** a gated skip now emits two skip events (one per field) instead of one — value-free, documented.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (both flags shadow, doc has both fields) | integration (in-memory DB) | 2 `field_extractor` runs with distinct implementation identities; policy-number and effective-date candidates + region-linked evidence; two events with correct per-field identity; save result unchanged |
| Empty/missing (no effective-date label) | integration | effective-date outcome `persisted` with candidate_count 0; its component run exists; policy-number rows unaffected |
| Invalid candidate (implausible year, e.g. 1889) | integration | effective-date candidate persisted with `validation_status="invalid"`, reason `implausible_year`; conflicting dates persist as competing rows |
| Duplicate/idempotent (re-save) | integration | shared delete clears both fields' rows; counts stable across saves; no unique/FK errors; **no delete-order code change needed (assert current delete suffices)** |
| Feature flag disabled | integration | zero candidate queries/writes/events for either field; save byte-identical; existing disabled test still passes untouched |
| Core-persist dependency | integration | core outcome ≠ `persisted` → two skip events (`regions_missing`), each carrying its field identity; no rows |
| Field independence | integration | injected effective-date extractor/persist failure → its outcome `failed`, SAVEPOINT rolled back; policy-number rows and event unaffected; save succeeds (and the mirror case) |
| Unresolved evidence ref | unit | effective-date ref not matching a persisted region → skipped, counted; candidate persists; no invented region_id |
| Tenant mismatch | unit | `persist_effective_date_candidates` refuses rows when run tenant ≠ document tenant |
| Baseline unchanged | regression | save disposition/message/policy_id identical across all flag states; M07a shadow tests untouched |
| Evidence integrity | assertion | every effective-date evidence row resolves via (page_number, 'word', reading_order); telemetry payload asserted key-by-key value-free with per-field identity |
| Migration | n/a | no schema change; M05 schema tests still green |

**Exactly two permitted evolutions of existing assertions** (list them in the PR description; anything further is a stop condition):
1. `test_shadow_save_persists_candidates_and_evidence`: `field_extractor` run count `1` → `2` (intentional behavior extension).
2. `test_telemetry_allowlist_excludes_values`: outcome construction gains the identity fields and asserts the emitted identity values come from the outcome (the key set assertion is unchanged).

No other existing test in `tests/test_candidate_persistence.py` (or any M04/M06/M07a suite) may be modified or weakened.

## Verification commands

```text
pytest tests/test_candidate_persistence.py -v
pytest tests/test_document_core_persistence.py tests/test_effective_date_shadow.py tests/test_policy_number_shadow.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

No migration commands (no schema change). Live accuracy intentionally skipped: no provider behavior changes.

## Acceptance criteria

- [ ] `persist_effective_date_candidates` writes its own `field_extractor` component run (effective-date implementation identity), all candidates with validation columns, and region-linked evidence, only when the same save's core outcome is `persisted`.
- [ ] The generalization is invisible to policy-number behavior: `persist_policy_number_candidates` keeps its exact signature and semantics; all M06c unit tests pass unmodified.
- [ ] Per-field independence proven both directions (failure injection tests).
- [ ] One event per field in every shadow attempt, including gated skips; identity values field-correct; allowlist unchanged key-for-key; no value/text leakage (tested).
- [ ] Re-save idempotency for both fields with **zero** changes to `_delete_document_core_rows`.
- [ ] No `extracted_fields` resolution column is written; no new flags; no migration.
- [ ] Only the two documented existing-assertion evolutions occur.
- [ ] Baseline remains available; canonical save behavior unchanged.
- [ ] Focused tests and deterministic suite pass; `docs/EXTRACTION.md`, ExecPlan, and README index updated.
- [ ] Rollback documented.

## Stop conditions

Stop and report when:

- the repository contradicts this packet (e.g. an effective-date writer already exists, the delete order turns out to filter by field, or evidence-ref formats diverge);
- an old migration would need editing, or any schema change becomes necessary;
- authority would change (anything starts reading candidate rows for canonical decisions, or resolution columns get written);
- the generalization cannot preserve `persist_policy_number_candidates` semantics without modifying M06c unit tests beyond the two documented evolutions;
- scope pressure adds `expiration_date`, a dynamic extractor registry, resolution persistence, or review UI;
- rollback cannot be defined.

## Rollback

- Runtime: set `CANDIDATE_PERSISTENCE_MODE=disabled` — immediate; disables persistence for **both** fields (same lever as M06c; no per-field rollback exists by design, matching D-M07-2's flag-scope precedent). No reader depends on the rows.
- Data: inert shadow rows; if removal desired, delete in FK order `extraction_candidate_evidence` → `extraction_candidates` → `pipeline_component_runs` (`component_type='field_extractor'`) — unchanged from M06c.
- Code: revert the milestone branch commits; restores exactly the M06c single-field writer. Stale effective-date rows left behind are cleared by the next re-save's shared delete (which never filtered by field).
- Gemini baseline untouched throughout.

## Decision Log (proposed for approval)

- **D-M07B-1 — Shared parameterized writer, not a mirrored copy** (choosing the "small shared helper" arm of default 3). Evidence: the M06c write body is field-agnostic except five injection points (`candidate_persistence.py:88, :167, :173, :182, :138–142`); mirroring would duplicate ~150 lines including region-index and evidence-ref logic that must never drift between fields. Shape: frozen `FieldExtractorSpec`, generic `persist_field_candidates`, and signature-identical thin wrappers so existing M06c unit tests pass unmodified. The spec tuple is a static ordered constant — explicitly not a registry or plugin system.
- **D-M07B-2 — Reuse `CANDIDATE_PERSISTENCE_MODE`; hard dependency on same-save `persisted` core outcome** (accepted defaults 2/6). No new flags; inherits D-M06C-2's guarantee that evidence links only ever point at regions from the same parse.
- **D-M07B-3 — Field identity moves onto `CandidatePersistenceOutcome` (new optional fields), keeping the emitter single-argument.** Evidence: job-level tests monkeypatch `_emit_candidate_persistence_telemetry` with `def capture(outcome)` shims (`test_candidate_persistence.py:605, :712`); changing the emitter signature would force broader test rewrites. The writer and hook populate identity in every status; the emitter's hardcoded policy-number constants are removed.
- **D-M07B-4 — Sequential persist in the existing hook, policy number first, each field in its own try/except and SAVEPOINT** (accepted default 4). Gating and run/document resolution happen once; per-field failures are independent by construction and tested both directions.
- **D-M07B-5 — One `candidate_persistence_observed` event per field, including gated skips** (accepted default 5). Skip outcomes are constructed with the spec's identity so per-field observability is symmetric. Accepted delta: gated saves emit two skip events where M06c emitted one — value-free.
- **D-M07B-6 — Zero changes to `_delete_document_core_rows`.** VERIFIED: it deletes all candidates unfiltered by field (:191–214) and all `field_extractor` runs unfiltered by implementation (:216–224). This is D-M06C-3's role-level `component_type` decision working as designed; M07b is the first beneficiary.
- **D-M07B-7 — Extend `tests/test_candidate_persistence.py` (not a sibling file)** to reuse its seeded-job/save fixtures; exactly two documented existing-assertion evolutions (run count 1→2; allowlist outcome construction). Chosen over a sibling file because the job-level fixtures are module-private and duplicating them is worse than a longer file.
- **D-M07B-8 — Two `field_extractor` component runs per save, one per extractor implementation** (extends D-M06C-3). Attribution is by `implementation_name`/`implementation_version`/`config_fingerprint`; `component_type` stays a role code and the delete filter never grows.
- **D-M07B-9 — No per-field rollback flag.** Disabling `CANDIDATE_PERSISTENCE_MODE` disables both fields; matches the D-M07-2 precedent that flag scope is the capability, not the field. If per-field control is required, decide at approval, not after implementation.

## Known risks

- **R1:** Effective-date conflict rates will exceed policy number (per-coverage endorsement dates — M07a R2), producing more competing candidate rows per document. Correct behavior; storage impact negligible at current volumes.
- **R2:** The two permitted test evolutions could mask a regression if the Worker exceeds them — the Reviewer must diff `tests/test_candidate_persistence.py` against exactly the two documented changes.
- **R3:** Outcome identity fields default to `None`; a future writer that forgets to populate them emits identity-less telemetry silently. Mitigated by per-field identity assertions in the new tests.
- **R4:** Operators already running `CANDIDATE_PERSISTENCE_MODE=shadow` see doubled event volume and new effective-date rows immediately on deploy (D-M07B-5/D-M07B-9); confirm acceptable at approval.
- **R5:** Region index built twice per save (once per field) — accepted minor cost; consolidation is an M08 planner-era concern, noted in the ExecPlan.

---


---

# Intended file 2 of 2

**Absolute path:** `/Users/lutfikeskin/Documents/GitHub/coi-app-tni/docs/execplans/insurance_document_intelligence_m07b_effective_date_persistence.md`


# Insurance Document Intelligence — M07b Effective-Date Candidate Persistence

This living ExecPlan follows [`.agent/PLANS.md`](../../.agent/PLANS.md). M07b has authority effect `shadow` (persistence-only observation): Gemini remains the sole authoritative extraction baseline and rollback path. Nothing reads the persisted candidate rows; no resolution columns are written; canonical save behavior is unchanged.

## Purpose / Big Picture

Complete the M07a scalar field through the persistence leg proven in M06c: at save time, when document-core rows were just persisted, durably write effective-date candidates, validation results, and region-linked evidence alongside the existing policy-number rows — by generalizing the M06c writer into a field-parameterized helper rather than duplicating it, under the existing `CANDIDATE_PERSISTENCE_MODE` flag.

## Scope

- Generalize `core/application/candidate_persistence.py`: frozen `FieldExtractorSpec`, `POLICY_NUMBER_SPEC` / `EFFECTIVE_DATE_SPEC` / ordered `CANDIDATE_PERSISTENCE_SPECS`, generic `persist_field_candidates`, signature-identical `persist_policy_number_candidates` wrapper, new `persist_effective_date_candidates`; `CandidatePersistenceOutcome` gains optional field-identity attributes.
- Reshape the `extraction_jobs.py` candidate-persistence hook: gate and resolve run/document once, then persist per field sequentially (policy number first), each field in its own try/except with its own writer SAVEPOINT; one `candidate_persistence_observed` event per field including gated skips; emitter reads identity from the outcome.
- Flags reused, not added: `CANDIDATE_PERSISTENCE_MODE` now persists both fields; hard dependency on a `persisted` document-core outcome in the same save is inherited unchanged.
- Focused tests extending `tests/test_candidate_persistence.py`; docs updates (`docs/EXTRACTION.md` M06c section becomes M06c/M07b).

## Explicit non-goals

No `expiration_date` or other fields, no resolution persistence (M08), no new flags, no migration, no delete-order changes (verified unnecessary), no dynamic extractor registry or planner, no changes to the M07a in-memory shadow or `modules/extraction/`, no OCR/provider calls, no canonical save change, no authority.

## Progress

- [ ] Task packet `.agent/task_packets/m07b_effective_date_persistence.md` — **PLANNED, awaiting explicit user approval**
- [ ] Branch `extract/07b-effective-date-persistence` created from `new-extraction-pipeline` (base `35088a7`)
- [ ] `FieldExtractorSpec` + generic `persist_field_candidates` + wrappers; M06c unit tests pass unmodified
- [ ] Hook loop with per-field containment and per-field telemetry
- [ ] Focused tests green (including both-direction field-independence failure injection); exactly two documented assertion evolutions
- [ ] Deterministic suite green; M04/M06/M07a suites untouched
- [ ] `docs/EXTRACTION.md` section extended; README index row; `.env.example` comment
- [ ] Independent Tester verification
- [ ] Independent Reviewer approval
- [ ] Commit + merge decision on `new-extraction-pipeline`

## Approval record

- **Packet:** `.agent/task_packets/m07b_effective_date_persistence.md`
- **Approved by:** (pending)
- **Approved at:** (pending)
- **Scope approved:** (pending — includes Decision Log D-M07B-1 through D-M07B-9)
- **Authority effect:** `shadow` (persistence-only)
- **Implementation authorized:** no

## Surprises & Discoveries

- (planning) `_delete_document_core_rows` never filtered candidates by field nor component runs by implementation — D-M06C-3's role-level `component_type` decision means M07b needs **zero** delete/idempotency work; re-save rewrite of both fields comes for free.
- (planning) The M06c write body was field-agnostic except five injection points, making the shared-helper generalization strictly smaller than a mirrored writer.
- (planning) Job-level tests monkeypatch the telemetry emitter with single-argument shims, which drove the decision to carry field identity on the outcome dataclass rather than changing the emitter signature (D-M07B-3).

## Decision Log

- Decision (D-M07B-1): Shared parameterized writer (`FieldExtractorSpec` + `persist_field_candidates` + thin wrappers), not a mirrored copy.
  Rationale: Write body already field-agnostic except five points; duplication would let evidence-resolution logic drift between fields.
- Decision (D-M07B-2): Reuse `CANDIDATE_PERSISTENCE_MODE`; inherit the hard same-save dependency on a `persisted` core outcome.
  Rationale: The flag names the capability; per-field flags would proliferate with every M07 slice (precedent D-M07-2).
- Decision (D-M07B-3): `CandidatePersistenceOutcome` gains optional identity fields; the emitter stays single-argument and generic.
  Rationale: Minimizes test churn (existing capture shims survive) and makes outcomes self-describing.
- Decision (D-M07B-4): Sequential per-field persistence, policy number first, independent try/except + SAVEPOINT per field.
  Rationale: Gating/resolution once; failures independent by construction and tested both directions.
- Decision (D-M07B-5): One event per field, including gated skips (two skip events where M06c emitted one).
  Rationale: Symmetric per-field observability; value-free delta.
- Decision (D-M07B-6): No `_delete_document_core_rows` changes.
  Rationale: Verified the existing delete already clears all candidates and all field_extractor runs unfiltered.
- Decision (D-M07B-7): Extend `tests/test_candidate_persistence.py`; exactly two documented existing-assertion evolutions.
  Rationale: Reuses module-private job fixtures; explicit evolution list lets the Reviewer distinguish extension from weakening.
- Decision (D-M07B-8): Two `field_extractor` component runs per save, one per extractor implementation.
  Rationale: `component_type` remains a role code (D-M06C-3); attribution via implementation name/version/fingerprint.
- Decision (D-M07B-9): No per-field rollback lever; disabling the flag disables both fields.
  Rationale: Matches flag-scope precedent; decide otherwise at approval, not after implementation.

## Validation and Acceptance

```text
pytest tests/test_candidate_persistence.py -v
pytest tests/test_document_core_persistence.py tests/test_effective_date_shadow.py tests/test_policy_number_shadow.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

No migration commands (no schema change). Live accuracy intentionally skipped: no provider behavior changes.

## Rollback

- Runtime: set `CANDIDATE_PERSISTENCE_MODE=disabled` — immediate; disables persistence for both fields; no reader depends on rows.
- Data: inert shadow rows; optional cleanup in FK order evidence → candidates → field_extractor component runs.
- Code: revert milestone branch commits; restores the M06c single-field writer exactly; stale effective-date rows are cleared by the next re-save's shared delete.
- Gemini baseline untouched throughout.

## Outcomes & Retrospective

(Complete at closure. Natural next slice: M07c — `policy.expiration_date` shadow, then its persistence leg, following the now-proven shadow→persist pairing; representation/region-index sharing across fields is deferred to the M08 planner.)


Also required if approved: one new row in `docs/execplans/README.md` under Active plans — `| [insurance_document_intelligence_m07b_effective_date_persistence.md](...) | Persist effective-date candidates and evidence at save time via the generalized M06c writer. |`

---

# Handoff envelope

```yaml
handoff:
  id: "m07b-migration_planner-001"
  milestone: "M07b"
  repository: "lutfikeskin/coi-app-tni"
  branch: "new-extraction-pipeline"
  base_branch: "new-extraction-pipeline"
  role: "migration_planner"
  status: "complete"
  timestamp: "2026-08-07T00:40:00+03:00"
objective:
  requested: "One bounded task packet for M07b = save-time persistence of policy.effective_date candidates/evidence (Explorer Option A)."
  achieved: "Packet + ExecPlan draft produced with full contents and intended absolute paths (workspace read-only this session; no files written). Status PLANNED; implementation not authorized."
authority:
  before: "baseline"
  after: "baseline"   # planning only; the packet's runtime effect, if approved and implemented, is shadow
evidence:
  files:
    - "core/application/candidate_persistence.py:88,123-224 — VERIFIED: write body field-agnostic except five policy-number injection points; SAVEPOINT per writer call"
    - "core/application/extraction_jobs.py:880,979,1598-1698 — VERIFIED: hook chain, single gating/resolution, emitter hardcodes policy-number identity"
    - "core/application/document_core_persistence.py:184-224 — VERIFIED: delete clears ALL candidates (no field filter) and ALL field_extractor runs (no implementation filter); M07b needs zero delete changes"
    - "modules/extraction/effective_date_candidates.py — VERIFIED: extractor/validator/normalizer + identity constants exist; evidence-ref format identical to the M06c parser regex"
    - "tests/test_candidate_persistence.py:605,631-636,712,763-800 — VERIFIED: single-argument emitter shims; field_extractor count==1 assertion; counts-only allowlist outcome — drives D-M07B-3/D-M07B-7"
  symbols: ["persist_policy_number_candidates", "_write_candidates_and_evidence", "_maybe_persist_candidates_after_save", "_emit_candidate_persistence_telemetry", "_delete_document_core_rows", "extract_effective_date_candidates"]
  migrations: []
  tests: ["tests/test_candidate_persistence.py — 13 existing tests; exactly two documented assertion evolutions permitted"]
  commands: ["git log --oneline -8 — VERIFIED: NEP tip 35088a7 includes M07a ad56cf4", "git status --short — VERIFIED: clean working tree"]
findings:
  - "VERIFIED: D-M06C-3's role-level component_type means the shared delete already handles multi-field rewrite; the largest anticipated M07b risk (delete-order surgery) is zero work."
  - "VERIFIED: no platform config changes needed; CANDIDATE_PERSISTENCE_MODE threading is complete since M06c."
  - "INFERRED: carrying field identity on the outcome dataclass confines existing-test churn to two assertions."
changes:
  files_changed: []          # planning only; intended paths listed in packet
  schema_changes: []
  feature_flags: ["none added; CANDIDATE_PERSISTENCE_MODE scope broadens to both fields (D-M07B-2); gated skips now emit one event per field (D-M07B-5)"]
verification:
  passed: []
  failed: []
  skipped: ["all — no implementation performed"]
risks:
  - "R4: operators already in candidate-persistence shadow see doubled event volume and new date rows on deploy — confirm acceptable at approval"
  - "R2: Reviewer must verify the test diff contains exactly the two documented assertion evolutions"
blockers: []
rollback: "If approved work later needs rollback: CANDIDATE_PERSISTENCE_MODE=disabled (both fields, runtime) or revert milestone branch (code); stale rows cleared by next re-save's shared delete; no schema exists."
next_recommended_action: "User reviews the packet, decides D-M07B-1..D-M07B-9 (especially D-M07B-1 shared writer, D-M07B-5 per-field skip events, D-M07B-9 no per-field rollback, R4 event volume), and records explicit approval before any Worker starts on extract/07b-effective-date-persistence."
```

---
