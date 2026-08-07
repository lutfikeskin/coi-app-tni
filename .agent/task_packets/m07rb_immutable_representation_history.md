# Task Packet — M07R-B Immutable representation history

Status: **APPROVED — implementation authorized (2026-08-08).**

## Task identity

- Milestone: M07R-B — Immutable representation history (stop destructive rewrite; component-run page uniqueness)
- Task: On branch `extract/07rb-immutable-representation-history` cut from `new-extraction-pipeline` @ `f950be4`, make save-time document-core persistence **append-only** (no document-wide delete of prior pages/regions/candidates/component runs); change `document_pages` uniqueness to `(tenant_id, document_id, component_run_id, page_number)`; tighten `document_pages.component_run_id` to NOT NULL; scope evidence region lookup to the latest `document_processor` run; update rewrite tests + add two-run coexistence coverage; update docs/ExecPlan. No pdf-inspector. No M08b. No authority promotion.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch for Worker cut: `new-extraction-pipeline` tip `f950be4` (post-M07R-A merge PR #19)
- Integration base (merge target later): `new-extraction-pipeline`
- Milestone branch: `extract/07rb-immutable-representation-history` (create from NEP @ `f950be4`)
- Authority effect: `none` (shadow persistence semantics only; flags/defaults/canonical save unchanged)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- Explorer evidence: `M07R-B-explorer-001`

## Approval gate

- **Approved by:** user (BB thread `thr_pbj83f8yz2`)
- **Approved at:** 2026-08-08
- **Approval evidence:** plan workflow `wfr_969b5605`; user reply "Approved"; approval record `.agent/task_packets/m07rb_immutable_representation_history_approval.md`
- **Implementation authorized:** **yes** — Worker may cut `extract/07rb-immutable-representation-history` from NEP @ `f950be4` and implement this packet only.
- This packet does **not** authorize merge, promotion, M08b, pdf-inspector, M07R-C, or M07R-S

## Planner decisions (binding for Worker)

| ID | Decision |
|---|---|
| D-M07RB-1 | **Scope name:** This packet is **immutable representation history** per `docs/architecture/nep_architecture_alignment.md`. The stale M07R-A follow-on “scalar rename `conflicting_candidates` → `resolution.conflicting_scalar`” is **out of scope** and deferred as **M07R-S** (separate future packet). |
| D-M07RB-2 | **Stop delete for full document-core cascade:** Do not call `_delete_document_core_rows` from the persist path. Prior pages, regions, `document_processor` runs, candidates, evidence, and `field_extractor` runs remain. Remove `_delete_document_core_rows` if unused after the call-site change. |
| D-M07RB-3 | **Evidence index companion fix (required in this packet):** `_build_word_region_index` must filter word regions to the **latest** `pipeline_component_runs` row with `component_type=document_processor` for `(tenant_id, document_id)` (`ORDER BY id DESC`, take one). Do not leave document-wide last-write-win indexing. |
| D-M07RB-4 | **No fingerprint dedupe:** Each successful `persist_document_core` inserts a new `document_processor` component run + pages/regions even if representation fingerprint matches a prior run. Deduping is a later packet if needed. |
| D-M07RB-5 | **NOT NULL policy:** Before `ALTER … NOT NULL`, delete orphan observational rows: regions whose page has `component_run_id IS NULL`, then pages with `component_run_id IS NULL`. Writer already always sets the FK; NULL was schema-only. |
| D-M07RB-6 | **Unique constraint:** Drop `uq_document_pages_document_page`. Add `uq_document_pages_tenant_document_component_run_page` on `(tenant_id, document_id, component_run_id, page_number)`. Sync ORM `DocumentPage`. |
| D-M07RB-7 | **Tests:** Replace destructive-rewrite assertions with append/coexistence expectations; add an explicit two-`document_processor`-runs coexistence test. |

## Required reading

1. `AGENTS.md` — authority, immutable Alembic, shadow-only rules
2. Explorer handoff: `M07R-B-explorer-001` (do not re-litigate verified facts unless repo contradicts)
3. Superseded prior decisions (document in ExecPlan Decision Log):
   - M06b **D-M06B-5** (idempotent rewrite = delete then insert) — superseded for document-core persist path
   - M06c **D-M06C-4** (unconditional extended delete) — superseded for document-core persist path
   - M07b–M07p **D-M07*-6** (“zero changes to `_delete_document_core_rows`”) — superseded by this packet
4. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07rb_immutable_representation_history.md` (**Worker creates**)
5. Architecture: `docs/architecture/nep_architecture_alignment.md` (M07R-B sequence); design SQL uniqueness without `component_run_id` is **not** binding — packet uses component-run uniqueness
6. Implementation files:
   - `core/application/document_core_persistence.py`
   - `core/application/candidate_persistence.py` (`_build_word_region_index`, docstring at `persist_field_candidates`)
   - `core/database.py` (`DocumentPage`)
7. Tests:
   - `tests/test_document_core_persistence.py`
   - `tests/test_document_core_schema.py`
   - `tests/test_candidate_persistence.py`
   - `tests/test_stamp_alembic_head.py`
8. Docs: `docs/EXTRACTION.md` lines 64–88; `docs/DATABASE.md` only if migration ops notes require a one-line cross-ref; `docs/execplans/README.md`

## Verified current behavior

- Entry point: `ExtractionJobService._maybe_persist_document_core_after_save` → `persist_document_core`; then `_maybe_persist_candidates_after_save` → `persist_field_candidates`.
- Current authoritative path: Gemini baseline; DI flags default `disabled`.
- Current persistence: `_rewrite_document_core_rows` calls `_delete_document_core_rows` then inserts one processor run + pages/regions. Candidate writer assumes prior candidates were cleared by that delete.
- Current schema: `uq_document_pages_document_page` on `(document_id, page_number)`; `document_pages.component_run_id` nullable; Alembic head `p2q3r4s5t6u7`.
- Current feature flags: `DOCUMENT_CORE_PERSISTENCE_MODE`, `CANDIDATE_PERSISTENCE_MODE` — both `disabled|shadow`, default `disabled`. **No new flags.**
- Current tests: assert single processor run after two persists; assert candidates cleared on rewrite.
- Known limitation after this packet (accepted): shadow storage grows with re-saves; no fingerprint dedupe; “latest processor run” is defined by max `pipeline_component_runs.id` for `document_processor`.

## Objective

> Cut `extract/07rb-immutable-representation-history` from NEP `f950be4` and ship append-only document-core history: new Alembic revision after `p2q3r4s5t6u7` for page uniqueness + NOT NULL `component_run_id`; stop document-wide delete on persist; scope evidence region index to latest document_processor run; replace rewrite tests with coexistence tests; document the semantic change. Flags, Gemini baseline, and canonical save remain unchanged.

## Implementation steps (for Luna Worker)

1. Confirm base: create/checkout `extract/07rb-immutable-representation-history` from `new-extraction-pipeline` @ `f950be4`. Abort if a M07R-B migration/packet/ExecPlan already lands append-only history (must be unstarted).
2. Persist this packet at `.agent/task_packets/m07rb_immutable_representation_history.md` with Status still **PENDING APPROVAL** until the approval record exists; after recorded approval, set Status to approved. Create ExecPlan `docs/execplans/insurance_document_intelligence_m07rb_immutable_representation_history.md` + index row in `docs/execplans/README.md`. Record D-M07RB-1..7 in Decision Log.
3. Add Alembic revision `q3r4s5t6u7v8_document_pages_component_run_uniqueness.py` (`down_revision = "p2q3r4s5t6u7"`):
   - Drop `uq_document_pages_document_page`.
   - Delete regions for pages with `component_run_id IS NULL`, then delete those pages (D-M07RB-5).
   - Alter `document_pages.component_run_id` to `nullable=False` (batch_alter as needed for SQLite).
   - Create unique constraint `uq_document_pages_tenant_document_component_run_page` on `(tenant_id, document_id, component_run_id, page_number)`.
   - Downgrade: drop new unique; restore nullable `component_run_id`; restore `uq_document_pages_document_page` **only if** no duplicate `(document_id, page_number)` exists — if duplicates exist, fail downgrade with a clear error (do not silently delete history on downgrade).
4. Sync `core/database.py` `DocumentPage`: `component_run_id` NOT NULL; replace unique constraint per D-M07RB-6.
5. Update `core/application/document_core_persistence.py`:
   - Remove the `_delete_document_core_rows(...)` call from `_rewrite_document_core_rows`.
   - Rename `_rewrite_document_core_rows` → `_append_document_core_rows` (or keep name but update docstring to append-only — prefer rename).
   - Update `persist_document_core` docstring: append a new `document_processor` run + pages/regions; does not delete prior history.
   - Delete unused `_delete_document_core_rows` if no remaining callers.
6. Update `core/application/candidate_persistence.py`:
   - Change `_build_word_region_index` to resolve latest `document_processor` `component_run_id` for `(tenant_id, document_id)` and filter join/filter to that run (D-M07RB-3). If no processor run exists, return `{}`.
   - Update `persist_field_candidates` docstring: remove “Prior candidate rows are cleared by the shared document-core delete…”.
7. Tests — document-core:
   - Replace `test_persist_document_core_idempotent_rewrite` with coexistence: two `persist_document_core` calls → **2** `document_processor` runs and pages/regions for both runs (same or different `extraction_run_id` OK; do not require fingerprint equality).
   - Replace/adjust `test_persist_document_core_rewrite_with_preexisting_evidence` so preexisting candidates/evidence **remain** after a second document-core persist (no document-wide clear).
   - Add/extend schema test asserting new unique name/columns and NOT NULL `component_run_id` (in `tests/test_document_core_schema.py` or new focused migration test).
   - Update `tests/test_stamp_alembic_head.py` head pin to the new revision id.
8. Tests — candidates:
   - Replace `test_persist_idempotent_rewrite_via_document_core_delete` and the eight `test_idempotent_rewrite_clears_*` tests with append/coexistence expectations (prior candidates remain; new field_extractor runs/candidates append). Keep coverage that evidence links resolve to regions belonging to the **latest** document_processor run.
9. Docs: rewrite `docs/EXTRACTION.md` M06b/M06c paragraphs (≈64–88) to describe append-only history, new uniqueness, and latest-run evidence linking. Keep ExecPlan Progress/Validation current.
10. Run verification commands; fill Reviewer-ready Worker handoff. Do not open PR/merge; do not start M07R-C / M07R-S / M08b / pdf-inspector / authority promotion.

## Scope

Allowed files/modules:

- `alembic/versions/q3r4s5t6u7v8_document_pages_component_run_uniqueness.py` — NEW (revision id may match repo slug style if tooling requires a different 12-char id; must be new file after `p2q3r4s5t6u7`)
- `core/database.py` — `DocumentPage` only
- `core/application/document_core_persistence.py`
- `core/application/candidate_persistence.py` — `_build_word_region_index` + docstrings only (and any tiny helper to select latest processor run **inside that module**)
- `tests/test_document_core_persistence.py`
- `tests/test_document_core_schema.py`
- `tests/test_candidate_persistence.py`
- `tests/test_stamp_alembic_head.py`
- `docs/EXTRACTION.md`
- `docs/DATABASE.md` — optional one-line migration note only if needed
- `docs/architecture/nep_architecture_alignment.md` — optional one-line “M07R-B in progress/complete” note only if ExecPlan convention requires
- `docs/execplans/insurance_document_intelligence_m07rb_immutable_representation_history.md` — NEW
- `docs/execplans/README.md` — index row
- `.agent/task_packets/m07rb_immutable_representation_history.md` — this packet
- `.agent/task_packets/m07rb_immutable_representation_history_approval.md` — created by parent after Approve (Worker must not invent approval)

Expected additions or changes: exactly D-M07RB-1..7 + steps above.

**Explicit zero-diff (do not modify):**

- existing Alembic files `o1p2q3r4s5t6_*`, `p2q3r4s5t6u7_*` (immutable)
- pdf-inspector / M08 planner/selection/QG/OCR modules
- Gemini pipeline, prompts, `modules/extraction/schemas.py`
- feature-flag / `RuntimeSettings` defaults (no new flags)
- `extracted_fields` resolution columns / M08d
- M07R-A cardinality helpers / VIN/form resolvers
- scalar rename to `resolution.conflicting_scalar` (M07R-S)
- entity identity / `entity_key` (M07R-C)
- canonical save disposition / Streamlit direct-save path coverage expansion

## Non-goals

Do not:

- implement pdf-inspector adapter or M08b;
- fingerprint-dedupe component runs;
- change flag defaults or promote new-runtime authority;
- scope evidence by caller-passed representation object beyond latest `document_processor` run id;
- rename seven scalar `conflicting_candidates` reason codes (M07R-S);
- add entity identity / selected_candidate FK work (M07R-C/D);
- change canonical save behavior;
- remove the current Gemini baseline;
- edit old Alembic revisions;
- expand into a later packet’s surface.

## Architecture invariants

- Provider outputs map into provider-neutral contracts.
- Missing evidence does not become invented data.
- New behavior defaults to disabled or shadow mode.
- Previous extraction and policy history remains immutable.
- External calls do not occur inside DB transactions.
- Tenant boundaries remain enforceable.
- Old Alembic revisions are immutable.
- Geometry-only document_regions (no source text at rest) unchanged.

## Expected interfaces

```python
# document_core_persistence.py
def persist_document_core(...) -> DocumentCorePersistenceOutcome:
    """Append a new document_processor component run + pages/regions.
    Does not delete prior document-core or candidate rows.
    """

def _append_document_core_rows(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> tuple[int, int]:
    # insert only; no document-wide delete
    ...

# candidate_persistence.py
def _latest_document_processor_run_id(
    session: Session, *, tenant_id: int, document_id: int
) -> int | None:
    # ORDER BY PipelineComponentRun.id DESC, component_type == document_processor
    ...

def _build_word_region_index(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
) -> dict[tuple[int, int], int]:
    # filter DocumentPage/DocumentRegion to latest document_processor component_run_id
    # return {} if none
    ...
```

```python
# Alembic upgrade (conceptual)
# 1) drop uq_document_pages_document_page
# 2) delete orphan NULL component_run_id pages (+ child regions first)
# 3) alter document_pages.component_run_id NOT NULL
# 4) create uq_document_pages_tenant_document_component_run_page
#    on (tenant_id, document_id, component_run_id, page_number)
```

## Database impact

- New migration required: **yes** (after `p2q3r4s5t6u7`)
- Tables: `document_pages` (constraint + nullability); regions/candidates tables unchanged structurally
- Columns: `document_pages.component_run_id` → NOT NULL
- Constraints: drop `uq_document_pages_document_page`; add `uq_document_pages_tenant_document_component_run_page`
- Indexes: none beyond the unique constraint
- Backfill: delete NULL-`component_run_id` observational pages/regions only (D-M07RB-5); no invented component runs
- Upgrade behavior: additive uniqueness change enabling multi-run coexistence
- Downgrade/rollback: restore prior unique only when no duplicate `(document_id, page_number)`; else fail closed
- Tenant isolation: unique includes `tenant_id`; FKs remain RESTRICT
- Binary/artifact handling: none

## Feature flags and authority

- Flag: `DOCUMENT_CORE_PERSISTENCE_MODE`, `CANDIDATE_PERSISTENCE_MODE` (existing)
- Default: `disabled` (unchanged)
- Disabled behavior: no artifact read / parse / DI row writes / DI telemetry (unchanged)
- Shadow behavior: append history instead of rewrite; evidence links to latest processor run regions
- Promotion not included: **yes — explicitly excluded**

## Telemetry

Record (existing events only; no new event names required):

- stage / persistence status / reason codes already emitted by document-core + candidate persistence;
- implementation/version via existing component_run rows;
- no new provider calls;
- do not log source text, PII, filenames, or full exception bodies.

Optional (allowed if cheap): include `component_run_id` of appended processor run in existing allowlisted telemetry dict **only if** current event schema already has an analogous identity field — do not invent noisy new PII-adjacent fields.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success append | unit/integration | two `persist_document_core` → 2 processor runs; pages for both `component_run_id`s |
| Preexisting candidates survive | unit/integration | second document-core persist leaves prior candidates/evidence |
| Evidence links latest run | unit/integration | after two processor runs, new candidate evidence `region_id`s belong to latest processor run’s regions |
| Empty/missing processor | unit | `_build_word_region_index` → `{}`; unresolved evidence counted as today |
| Invalid / tenant mismatch | existing | unchanged skip/fail reason codes |
| Duplicate/idempotent | unit | second persist **appends** (not rewrite); no fingerprint short-circuit |
| Feature flag disabled | existing | no DI writes |
| Provider failure | n/a | no new provider path |
| Tenant mismatch | existing | `tenant_mismatch` / failed as today |
| Baseline unchanged | regression | Gemini/canonical save tests untouched remain green |
| Evidence integrity | unit | no invented `region_id`; unresolved refs skipped |
| Migration | schema | upgrade head; NOT NULL; new unique present; old unique absent; stamp head pin updated |

## Verification commands

```text
pytest tests/test_document_core_persistence.py tests/test_document_core_schema.py tests/test_candidate_persistence.py tests/test_stamp_alembic_head.py -v
pytest tests/ -v --ignore=tests/test_accuracy.py
```

Additional commands:

```text
# After migration file exists — SQLite path covered by schema tests.
# If PostgreSQL available locally (optional, record skip if not):
#   alembic upgrade head && alembic downgrade p2q3r4s5t6u7 && alembic upgrade head
```

Live accuracy / browser: **skipped** (not authorized; no UI/provider behavior change).

## Acceptance criteria

Packet-specific:

- [ ] New Alembic revision after `p2q3r4s5t6u7` lands; old migration files unmodified.
- [ ] ORM + DB: `document_pages.component_run_id` NOT NULL; unique is `(tenant_id, document_id, component_run_id, page_number)` named `uq_document_pages_tenant_document_component_run_page`; `uq_document_pages_document_page` gone.
- [ ] `persist_document_core` no longer deletes prior pages/regions/candidates/component runs; two persists yield two coexisting `document_processor` runs.
- [ ] `_build_word_region_index` scopes to latest `document_processor` component run; focused test proves evidence links do not attach to the older run’s regions when both exist.
- [ ] Destructive-rewrite tests replaced; focused + deterministic suites pass with observed output.
- [ ] `docs/EXTRACTION.md` and ExecPlan document append-only semantics + D-M07RB-* decisions; pdf-inspector/M08b untouched.

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise (it does not).
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet.
- [ ] Rollback steps below are still accurate after the change.

## Stop conditions

Stop when:

- repository contradicts the packet (e.g. append-only already shipped under another name);
- an old migration would need editing;
- authority would change or new flags would be required to preserve disabled baseline;
- required fixture/credential is unavailable;
- scope expands into pdf-inspector / M08b / M07R-C / M07R-S / fingerprint dedupe;
- downgrade cannot be defined fail-closed when duplicate pages exist;
- rollback cannot be defined.

## Rollback

1. Revert/delete milestone branch commits (or `git revert` after merge to NEP).
2. `alembic downgrade p2q3r4s5t6u7` on environments that applied the new revision (fails closed if duplicate pages block restoring old unique — operator must manually collapse history first).
3. Flags remain default `disabled`; accumulated shadow rows are inert.
4. Gemini baseline and canonical save paths untouched.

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
12. Next bounded task (recommend: M07R-C entity identity **or** M07R-S scalar rename — human chooses; not auto-start)

## Follow-on packets (not authorized here)

- **M07R-C** — entity identity (and any deeper representation identity beyond latest-run evidence linking)
- **M07R-S** — scalar rename `conflicting_candidates` → `resolution.conflicting_scalar` for remaining SCALAR fields
- Optional later: fingerprint-based dedupe of identical document_processor appends
- **M08b+** — only after M07R P1 gate

---

**APPROVAL GATE:** Cleared 2026-08-08. `task_packet_path=.agent/task_packets/m07rb_immutable_representation_history.md`; `approval_record_path=.agent/task_packets/m07rb_immutable_representation_history_approval.md`. Implement workflow authorized for this packet only.