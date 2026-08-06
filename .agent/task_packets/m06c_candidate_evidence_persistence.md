# Task Packet — M06c Save-Time Candidate and Evidence Persistence

**Intended path:** `/Users/lutfikeskin/Documents/GitHub/coi-app-tni/.agent/task_packets/m06c_candidate_evidence_persistence.md`

Status: **APPROVED FOR IMPLEMENTATION (2026-08-06, explicit user approval including D-M06C-3 field_extractor and D-M06C-4 unconditional delete extension)**

## Task identity

- Milestone: M06c — save-time persistence of `policy.policy_number` candidates and region-linked evidence (final leg of the M06 walking skeleton)
- Task: When `CANDIDATE_PERSISTENCE_MODE=shadow` and the M06b document-core writer has just persisted regions in the same save, run the M06a deterministic extractor over the already-parsed representation and durably write one `field_extractor` component run, all candidates (valid and invalid) with validation columns, and evidence rows linked to the freshly written `document_regions` — flag-gated, SAVEPOINT-contained, never able to fail the save.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline` (tip `9714c45`, includes M06b `c60b7f6`)
- Milestone branch: `extract/06c-candidate-evidence-persistence`
- Authority effect: `shadow` (persistence-only observation; canonical save semantics unchanged; nothing reads these rows)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Required reading

1. `AGENTS.md` (M05–M06, feature flags, database evolution, security, confidence/review)
2. Accepted ADR: ADR-0001 (document identity at save time) — M06c inherits its identity semantics unchanged
3. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m06c_candidate_evidence_persistence.md` (draft below; Worker instantiates)
4. Architecture roadmap sections: candidate producers → validation → evidence links → resolution (resolution persistence deliberately excluded here)
5. Relevant implementation files:
   - `core/application/extraction_jobs.py` — save hook call sites at lines 858 and 952; `_prepare_document_core_representation` :1475; `_maybe_persist_document_core_after_save` :1544; telemetry allowlist pattern :1648–1683
   - `core/application/document_core_persistence.py` — `persist_document_core`, `_rewrite_document_core_rows`, `_delete_document_core_rows` (delete-order extension point :181–227)
   - `modules/extraction/policy_number_candidates.py` — extractor/validator constants and pure functions; evidence-ref format `page=<n>;word=<reading_order>` :185–186
   - `modules/extraction/document_core_processor.py` — only `word` regions are emitted, `reading_order` is the per-page `enumerate` index :117–121
   - `core/database.py` — `ExtractionCandidate` :761, `ExtractionCandidateEvidence` :800 (note `region_id` NOT NULL, RESTRICT FKs, `uq_candidate_evidence_candidate_region`), `PipelineComponentRun` :680
   - `core/platform/config.py` :53–91, `core/platform/runtime.py` :218–228, `core/platform/streamlit_adapter.py` :73–119 (flag threading pattern to mirror)
6. Relevant tests: `tests/test_document_core_persistence.py`, `tests/test_policy_number_shadow.py`, `tests/test_candidate_evidence_schema.py` (or M05 schema test file as named), `tests/test_document_core_shadow.py`
7. Database/security docs: `docs/DATABASE.md`, `docs/SECURITY.md`, `docs/EXTRACTION.md`

## Verified current behavior

- Entry point: `ExtractionJobService.save_review_for_job` performs the canonical save, then calls `_maybe_persist_document_core_after_save` at two call sites (relationship save :858, normal save :952), before `_dispose_extraction_artifacts`.
- M06b flow: `_prepare_document_core_representation` (:1475) fetches artifact bytes, SHA-verifies against `reviewed["_source_document_sha256"]`, and parses via `process_document_core` **before** the save write path; the parsed `DocumentRepresentation` (with word text in memory) is available at the post-save hook. `_maybe_persist_document_core_after_save` currently returns `None` and discards the `DocumentCorePersistenceOutcome`.
- `persist_document_core` (:40) is idempotent delete-and-rewrite under `session.begin_nested()`; `_delete_document_core_rows` deletes regions → pages → `document_processor` component runs only. **VERIFIED hazard:** once `extraction_candidate_evidence` rows exist (RESTRICT FK to `document_regions`), this delete fails on re-save; extractor component runs referenced by candidates (RESTRICT FK from `extraction_candidates.component_run_id`) are similarly undeletable until candidates go first.
- M05 tables have zero runtime writers. `extraction_candidates` has `raw_value`/`normalized_value` JSON, `validation_status`, `validation_reason_code`, `producer_confidence`; evidence has NOT NULL `region_id`, denormalized nullable `page_number`, and unique `(candidate_id, region_id)`.
- `extracted_fields` already carries the M05 resolution columns (`selected_candidate_id` :622, `resolution_method`, `resolver_name`, `resolver_version`, `system_confidence`, `review_required`, `reason_codes_json`) — all with zero writers; they stay NULL in M06c.
- M06a extractor: `POLICY_NUMBER_FIELD = "policy.policy_number"`; evidence refs span label words plus the value word; `extract_policy_number_candidates`, `validate_policy_number_candidate` are pure functions over the representation; `CONFIGURATION_FINGERPRINT` and name/version constants exist.
- Evidence-ref resolvability: the processor emits only `word` regions with per-page `enumerate` reading order (:118–120); M06b persists `region_type="word"` and the same `reading_order`, so `(document_id, page_number, region_type='word', reading_order)` resolves each ref to exactly one persisted region **when regions come from the same representation object** — which they do in this flow.
- Current flags: `DOCUMENT_CORE_MODE`, `CANDIDATE_GENERATION_MODE`, `SHADOW_FIELD_COMPARISON_MODE`, `DOCUMENT_CORE_PERSISTENCE_MODE` — all `disabled|shadow`, default `disabled`, resolved in `core/platform/config.py`, mirrored in `streamlit_adapter.py`, threaded via `AppRuntime`.
- Streamlit direct save bypasses the job service (M06b documented limitation) — unchanged here.
- Known limitation this packet resolves: candidates/evidence were structurally blocked until persisted regions existed (M06a D-M06-1); M06b removed the blocker.

## Objective

> After a successful job-mediated save with `DOCUMENT_CORE_PERSISTENCE_MODE=shadow` and `CANDIDATE_PERSISTENCE_MODE=shadow`, when the document-core writer reports `persisted`, the saved document additionally has one `pipeline_component_runs` row (`component_type="field_extractor"`), one `extraction_candidates` row per extracted policy-number candidate (valid and invalid, with validation columns), and one `extraction_candidate_evidence` row per resolvable evidence ref linked to the just-written regions — idempotent on re-save, invisible when disabled, unable to fail or alter the save, with value-free telemetry.

## Scope

Allowed files/modules:

- `core/application/candidate_persistence.py` — NEW writer module
- `core/application/document_core_persistence.py` — extend `_delete_document_core_rows` FK-safe order only (D-M06C-4)
- `core/application/extraction_jobs.py` — make `_maybe_persist_document_core_after_save` return its outcome; add `_maybe_persist_candidates_after_save` called immediately after it at both call sites; constructor kwarg `candidate_persistence_mode`
- `core/platform/config.py` — `resolve_candidate_persistence_mode`, `RuntimeSettings.candidate_persistence_mode`
- `core/platform/runtime.py` — pass mode in `AppRuntime.extraction_jobs` (:223)
- `core/platform/streamlit_adapter.py` — mirror existing secrets-then-env threading
- `.env.example` — one documented default-disabled entry
- `tests/test_candidate_persistence.py` — NEW
- `tests/test_document_core_persistence.py` — add rewrite-order regression (re-save with pre-existing evidence rows succeeds); no weakening of existing assertions
- `docs/EXTRACTION.md`, `docs/execplans/insurance_document_intelligence_m06c_candidate_evidence_persistence.md` (new), `docs/execplans/README.md` (index row), `.agent/task_packets/m06c_candidate_evidence_persistence.md` (this packet)

Expected additions or changes: exactly the interfaces below; nothing else.

## Non-goals

Do not:

- write `extracted_fields.selected_candidate_id` or any resolution column (D-M06C-7); no resolver output is persisted anywhere;
- add fields beyond `policy.policy_number`;
- change the M06a in-memory shadow (`policy_number_shadow.py`), its flags, or its telemetry;
- re-parse the document (reuse the representation already produced by `_prepare_document_core_representation`);
- persist region text, matched snippets, or any text column — candidate `raw_value`/`normalized_value` JSON are the only value-bearing columns and are part of the accepted M05 schema;
- invent `region_id` values or synthesize evidence for unresolved refs;
- hook the Streamlit direct save path;
- add a migration or alter any table;
- add OCR, providers, retries, caching, or escalation;
- change canonical save behavior;
- remove the current Gemini baseline;
- add unrelated future architecture (planner, quality gate, review UI).

## Architecture invariants

- Provider outputs map into provider-neutral contracts — the writer consumes `DocumentRepresentation` and M02 candidate types only.
- Missing evidence does not become invented data — unresolved refs are skipped and counted (D-M06C-6); a candidate with zero resolvable refs is still persisted (the candidate is real; its evidence coverage is the measurement).
- Competing candidates are preserved — all candidates persist, valid and invalid (D-M06C-5).
- New behavior defaults to disabled; shadow never alters the save result, disposition, message, or policy data.
- Previous extraction and policy history remain immutable.
- No external calls; the local parse already happened pre-save; the write phase is DB-only.
- Tenant boundaries: all rows copy `document.tenant_id`; composite FKs enforce consistency; writer refuses cross-tenant writes.
- Old Alembic revisions are immutable (no migration in this packet).

## Expected interfaces

```python
# core/application/candidate_persistence.py
COMPONENT_TYPE_FIELD_EXTRACTOR = "field_extractor"

@dataclass(frozen=True)
class CandidatePersistenceOutcome:
    status: str                  # "persisted" | "skipped" | "failed"
    reason_code: str | None      # "flag_disabled" | "regions_missing" | "run_not_linked"
                                 # | "tenant_mismatch" | "extractor_failed" | "persist_failed"
    candidate_count: int = 0
    valid_candidate_count: int = 0
    evidence_link_count: int = 0
    unresolved_evidence_count: int = 0
    duration_ms: int | None = None

def persist_policy_number_candidates(
    session: Session,
    *,
    document: Document,               # already flushed, document-core rows just rewritten
    extraction_run_id: int,
    representation: DocumentRepresentation,   # same object M06b just persisted from
) -> CandidatePersistenceOutcome:
    """Inside session.begin_nested(): insert one field_extractor component run
    (implementation_name/version/fingerprint from modules.extraction.policy_number_candidates),
    run extract_policy_number_candidates + validate_policy_number_candidate,
    insert all candidates (validation_status 'valid'|'invalid', validation_reason_code,
    raw_value=raw string, normalized_value=normalize_policy_number(raw),
    producer_confidence=None), resolve each evidence ref via
    (document_id, page_number, region_type='word', reading_order) against the persisted
    document_regions/document_pages, dedupe (candidate, region) pairs, insert evidence rows
    with denormalized page_number. Unresolved refs increment unresolved_evidence_count only.
    No old-row deletion here: the shared _delete_document_core_rows already cleared prior
    candidate rows earlier in this same save (D-M06C-4)."""
```

```python
# core/application/document_core_persistence.py — _delete_document_core_rows extension (D-M06C-4)
# New unconditional FK-safe order for one document:
#   extraction_candidate_evidence
#   → extraction_candidates
#   → pipeline_component_runs WHERE component_type == COMPONENT_TYPE_FIELD_EXTRACTOR
#   → document_regions (parent_region_id cleared first, unchanged)
#   → document_pages
#   → pipeline_component_runs WHERE component_type == COMPONENT_TYPE_DOCUMENT_PROCESSOR
# The constant is defined in candidate_persistence.py and imported here (or defined in a
# shared constants location — Worker's choice, no inline imports).
```

```python
# core/application/extraction_jobs.py — additions only
class ExtractionJobService:
    def __init__(self, ..., document_core_persistence_mode: str = "disabled",
                 candidate_persistence_mode: str = "disabled"): ...

# _maybe_persist_document_core_after_save now RETURNS DocumentCorePersistenceOutcome | None
# (behavior otherwise unchanged; M06b telemetry unchanged).

# At both call sites (:858, :952), immediately after:
#   core_outcome = self._maybe_persist_document_core_after_save(...)
#   self._maybe_persist_candidates_after_save(
#       reviewed, core_outcome=core_outcome, representation=representation)
#
# _maybe_persist_candidates_after_save:
#   - returns immediately when candidate_persistence_mode != "shadow" (no event, no queries)
#   - skips with "regions_missing" unless core_outcome is not None and
#     core_outcome.status == "persisted"  (hard dependency, D-M06C-2)
#   - re-resolves run/document from reviewed["_extraction_run_id"] (same pattern as M06b)
#   - calls persist_policy_number_candidates, emits candidate_persistence_observed,
#     and swallows every exception with logger.debug (mirrors :1566–1570)
```

## Database impact

- New migration required: **no** — first runtime writers for existing M05 tables (`extraction_candidates`, `extraction_candidate_evidence`) plus a second `pipeline_component_runs` component type.
- Constraints exercised: composite tenant FKs on both tables; `uq_candidate_evidence_candidate_region` (writer must dedupe (candidate, region) pairs — M06a refs can repeat label words across candidates but within one candidate refs are distinct word orders; dedupe defensively); NOT NULL `region_id` honored by skipping unresolved refs.
- Delete-order change: `_delete_document_core_rows` gains the evidence → candidates → field_extractor-runs prefix, unconditionally (see D-M06C-4 for why it cannot be flag-gated). `extracted_fields.selected_candidate_id` has zero writers, so its RESTRICT FK cannot block candidate deletion; the new regression test asserts this stays true in the M06c flow.
- Backfill: none. Upgrade/downgrade: n/a.
- Tenant isolation: all rows copy `document.tenant_id`; writer returns `tenant_mismatch` failure if run/document tenants diverge; test asserts consistency.
- Binary/artifact handling: none — no new artifact reads (representation is reused).

## Feature flags and authority

- Flag: `CANDIDATE_PERSISTENCE_MODE` ∈ {`disabled`, `shadow`}; **default `disabled`**; invalid values raise (mirror `resolve_document_core_persistence_mode`).
- Disabled behavior: no candidate queries, no writes, no telemetry event; save byte-identical to M06b behavior. One documented exception: the extended delete order in `_delete_document_core_rows` runs whenever `DOCUMENT_CORE_PERSISTENCE_MODE=shadow`, so previously written candidate rows are cleared on re-save even when the candidate flag is off (required for FK-safe region rewrite; rows are inert shadow data tied to the latest save).
- Shadow behavior: rows written post-save in the caller's unit of work under a SAVEPOINT; save outcome identical whether the writer succeeds, skips, or fails.
- Hard dependency (D-M06C-2): shadow candidates require `DOCUMENT_CORE_PERSISTENCE_MODE=shadow` **and** a `persisted` document-core outcome in the same save; otherwise skip with `regions_missing`.
- Promotion not included: nothing reads these rows; no resolution columns written; Gemini remains sole authority.

## Security

- Candidate values (raw and normalized policy numbers) are stored in authorized DB columns per the accepted M05 schema — and appear **nowhere else**: telemetry, logs, and exception paths carry only counts, statuses, reason codes, identities, and durations (D-M06C-10, mirroring M06a/M06b allowlists key-for-key in tests).
- No document text, snippets, filenames, or PII in any telemetry field.
- No new secrets, providers, artifact reads, retention, or authorization surface. Access to candidate rows follows the same tenant-scoped DB access as all M03/M05 tables.

## Cost/latency

- Zero provider calls, zero tokens, `estimated_cost_usd = 0.0` per event.
- No additional parse: the extractor runs over the representation M06b already produced (D-M06C-11) — incremental cost is pure-function extraction plus one region-lookup query set and row inserts, recorded as `duration_ms`.
- Telemetry exposes candidate/evidence counts and unresolved-ref counts, giving the M06 skeleton its evidence-coverage measurement.

## Telemetry

One event `candidate_persistence_observed` per shadow attempt (none when flag disabled): top-level status + `duration_ms`; metadata allowlist: `stage="candidate_persistence"`, `mode="shadow"`, `reason_code`, `field_name="policy.policy_number"`, `candidate_count`, `valid_candidate_count`, `evidence_link_count`, `unresolved_evidence_count`, `extractor_name`, `extractor_version`, `configuration_fingerprint`, `provider_call_count=0`, `retry_count=0`, `estimated_cost_usd=0.0`. Emission failures swallowed.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success (both flags shadow, job save) | integration (in-memory DB) | 1 `field_extractor` run + N candidates (valid+invalid) + evidence rows linked to real region ids; tenant-consistent; save result unchanged |
| Empty/missing (no label in document) | integration | status `persisted`, candidate_count 0, no rows beyond component run; no error |
| Invalid candidate | integration | candidate persisted with `validation_status="invalid"` + reason code; competing values both persisted |
| Duplicate/idempotent (re-save) | integration | full rewrite via shared delete; counts stable; no unique/FK errors; **regression: re-save with pre-existing evidence rows does not break the M06b region rewrite** |
| Feature flag disabled | integration | zero candidate queries/writes/events; save byte-identical; M06b rows still written when its flag is shadow |
| Core-persist dependency | integration | `DOCUMENT_CORE_PERSISTENCE_MODE=disabled` or core outcome ≠ `persisted` → skip `regions_missing`, no rows |
| Unresolved evidence ref | unit | ref not matching any persisted region → link skipped, `unresolved_evidence_count` incremented, candidate still persisted, no invented region_id |
| Extractor failure | integration | injected raise → status `failed`, reason `extractor_failed`, SAVEPOINT rolled back, save succeeds, no partial rows |
| Tenant mismatch | unit | writer refuses rows when run tenant ≠ document tenant |
| Baseline unchanged | regression | save disposition/message/policy_id identical in all flag states; M04/M06a/M06b suites untouched |
| Evidence integrity | assertion | every evidence row's region resolves via (page_number, 'word', reading_order); telemetry payload asserted key-by-key value-free |
| Migration | n/a | no schema change; M05 schema tests still green |

## Verification commands

```text
pytest tests/test_candidate_persistence.py -v
pytest tests/test_document_core_persistence.py tests/test_policy_number_shadow.py tests/test_document_core_shadow.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
git diff --check
```

No migration commands (no schema change). Live accuracy intentionally skipped: no provider behavior changes.

## Acceptance criteria

- [ ] `CANDIDATE_PERSISTENCE_MODE` resolver + threading, default disabled, both states tested.
- [ ] Shadow save with core-persist success writes extractor run, all candidates with validation columns, and region-linked evidence; competing values preserved.
- [ ] Hard dependency enforced: no candidate rows without a `persisted` document-core outcome in the same save.
- [ ] Re-save is a coordinated FK-safe rewrite; the M06b rewrite survives pre-existing evidence rows (regression test).
- [ ] Unresolved refs are skipped and counted, never fabricated.
- [ ] No `extracted_fields` resolution column is written.
- [ ] Telemetry is value-free (asserted key-by-key); DB rows carry values only in `raw_value`/`normalized_value`.
- Baseline remains available.
- Canonical save behavior is unchanged.
- Required tests pass (focused + deterministic suite).
- Documentation and ExecPlan are updated.
- Rollback is documented.

## Stop conditions

Stop when:

- the repository contradicts the packet (e.g. a candidate writer already exists, or the evidence-ref format changed);
- an old migration would need editing;
- authority would change (anything starts reading candidate rows for canonical decisions, or resolution columns get written);
- the FK-safe rewrite cannot be achieved without flag-gating the delete (would corrupt re-save semantics — escalate instead);
- scope pressure adds a second field, resolution persistence, or review UI;
- rollback cannot be defined.

## Rollback

- Runtime: set `CANDIDATE_PERSISTENCE_MODE=disabled` — immediate; no reader depends on rows. (M06b shadow continues unaffected; its rewrite still clears stale candidate rows.)
- Data: inert shadow rows; if removal desired, delete in FK order `extraction_candidate_evidence` → `extraction_candidates` → `pipeline_component_runs` (`component_type='field_extractor'`).
- Code: revert milestone branch commits. The `_delete_document_core_rows` extension reverts with the branch; because rollback also removes the only writer of evidence rows, M06b's original delete order is again sufficient after data cleanup.
- Gemini baseline untouched throughout.

## Decision Log (proposed for approval)

- **D-M06C-1 — Flag `CANDIDATE_PERSISTENCE_MODE`, `disabled|shadow`, default `disabled`** (accepted default 1), following the exact resolver/threading pattern of `DOCUMENT_CORE_PERSISTENCE_MODE`, including Streamlit secrets handling. AGENTS.md requires candidate persistence to be independently controllable.
- **D-M06C-2 — Hard dependency on same-save region persistence** (accepted default 2): candidates persist only when the M06b writer returned `persisted` in this save; otherwise skip `regions_missing`. Guarantees evidence links can only point at regions from the same representation/parse, keeping (page, reading_order) resolution sound by construction.
- **D-M06C-3 — Separate extractor component run with `component_type="field_extractor"`** (**amended** from default 3's `policy_number_extractor`). Rationale: `component_type` is a taxonomy role code; the specific extractor is already fully attributed via `implementation_name="policy_number_label_extractor"`, version, and fingerprint. A role-level type keeps the M07 scalar-extractor milestones from growing the rewrite-delete filter with every new field, avoiding a maintenance hazard in `_delete_document_core_rows`. Reject the amendment → use `policy_number_extractor` and the delete filter must enumerate extractor types.
- **D-M06C-4 — FK-safe rewrite via extension of the shared M06b delete, unconditional** (choosing the "extend M06b delete order" arm of default 4). Evidence: `extraction_candidate_evidence` FKs `document_regions` and `extraction_candidates` FKs `pipeline_component_runs`, all `ON DELETE RESTRICT` (`core/database.py:800–838, 761–797`). If the delete were gated on the candidate flag, disabling `CANDIDATE_PERSISTENCE_MODE` after any shadow write would permanently break M06b re-saves (`persist_failed` on every rewrite). Unconditional deletion of the candidate chain before regions keeps every flag combination self-healing; the trade-off (stale candidates cleared without replacement when the flag is off) is documented and acceptable for inert shadow data.
- **D-M06C-5 — Persist all candidates, valid and invalid, with `validation_status`/`validation_reason_code`** (accepted default 5); `producer_confidence` stays NULL (deterministic extractor emits none; LLM self-confidence is banned as system confidence anyway). Competing values are preserved as separate rows.
- **D-M06C-6 — Unresolved evidence refs are skipped and counted** (accepted default 6): reason surfaced as `unresolved_evidence_count` in outcome/telemetry; candidate row still persists; `region_id` is never fabricated.
- **D-M06C-7 — No resolution persistence** (accepted default 7): `extracted_fields.selected_candidate_id` and companions remain NULL; resolver output stays in-memory/telemetry (M06a). Resolution persistence is M08 territory.
- **D-M06C-8 — `policy.policy_number` only** (accepted default 8), reusing the M06a `POLICY_NUMBER_FIELD` dotted-path convention (D-M06-2) as the `extraction_candidates.field_name` value.
- **D-M06C-9 — Hook immediately after `_maybe_persist_document_core_after_save` at both save call sites, SAVEPOINT-contained, never failing the save** (accepted default 9). Requires the small signature change that `_maybe_persist_document_core_after_save` returns its outcome; M06b behavior and telemetry unchanged.
- **D-M06C-10 — Telemetry allowlist mirrors M06a/M06b** (accepted default 10): values live only in DB columns; telemetry carries counts/statuses/identities/durations, asserted key-by-key in tests.
- **D-M06C-11 — Reuse the pre-save representation; no second parse.** The extractor and the persisted regions consume the same `DocumentRepresentation` object, which both eliminates cost and makes evidence-ref resolution exact.

## Known risks

- **R1:** Disabling the candidate flag while M06b stays shadow clears prior candidate rows on the next re-save without rewriting them (consequence of D-M06C-4). Documented; inert shadow data.
- **R2:** Evidence resolution assumes the persisted regions came from the same parse — enforced by D-M06C-2 today, but a future refactor that re-parses separately would silently misalign reading orders. The evidence-integrity test pins the contract.
- **R3:** Policy-number values now exist in two DB places (canonical policy + candidate JSON). Retention/deletion propagation for candidates follows document deletion via RESTRICT FKs — deletion tooling must delete the candidate chain first (already true for M03 rows; rollback section gives the order).
- **R4:** `uq_candidate_evidence_candidate_region` requires (candidate, region) dedupe in the writer; missed dedupe surfaces as `persist_failed`, contained but noisy.

---
