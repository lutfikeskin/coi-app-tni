---

# Task Packet — M07R-D Composite selected_candidate FK (schema-only)

Status: **PENDING APPROVAL — implementation not authorized.**

## Task identity

- Milestone: M07R-D — selected_candidate FK with tenant+document integrity
- Task: On branch `extract/07rd-selected-candidate-fk` cut from `new-extraction-pipeline` @ `b0a25fc`, add `extracted_fields.tenant_id` (NOT NULL, backfill from `documents`), replace plain `fk_extracted_fields_selected_candidate` with a three-column RESTRICT FK `(tenant_id, document_id, selected_candidate_id) → extraction_candidates(tenant_id, document_id, id)`, keep ORM/`init_db`/provenance inserts in parity, update focused schema tests + docs. **No** `selected_candidate_id` writes. **No** resolution-column writes. **No** new flags. **No** authority promotion.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch for Worker cut: `new-extraction-pipeline` tip `b0a25fc879a6bace6aa3560ff0307528987d671d` (post-M07R-C merge PR #21)
- Integration base (merge target later): `new-extraction-pipeline`
- Milestone branch: `extract/07rd-selected-candidate-fk` (create from NEP @ `b0a25fc`)
- Authority effect: `none`
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- Explorer evidence: `M07R-D-explorer-001`

## Approval gate

- **Approved by:** _(empty — awaiting user)_
- **Approved at:** _(empty)_
- **Approval evidence:** _(empty — parent must record after AskUserQuestion)_
- **Implementation authorized:** **no**
- This packet does **not** authorize Worker start, merge, promotion, runtime `selected_candidate_id` / resolution-column writes, M07R-C2, M07R-E/F, M08b, M08d, or new-runtime authority.
- Worker may begin **only after** explicit user approval of this exact packet is recorded (`task_packet_path` + `approval_record_path`).

## Planner decisions (binding for Worker)

| ID | Decision |
|---|---|
| D-M07RD-1 | **Schema-only slice.** M07R-D ships DB integrity for the selected-candidate link only. Do **not** write `selected_candidate_id`, `resolution_method`, `resolver_name`, `resolver_version`, `system_confidence`, `review_required`, or `reason_codes_json`. Columns remain nullable and NULL at runtime. |
| D-M07RD-2 | **Three-column composite FK.** Constraint columns: `(tenant_id, document_id, selected_candidate_id)` → `extraction_candidates(tenant_id, document_id, id)`, `ON DELETE RESTRICT`, keep name `fk_extracted_fields_selected_candidate`. Matches `extraction_candidate_evidence` pattern and milestone “tenant+document integrity”. Roadmap §8 two-column `(tenant_id, selected_candidate_id)` sketch is **drift** for this packet. |
| D-M07RD-3 | **Add `extracted_fields.tenant_id` NOT NULL.** Backfill from `documents.tenant_id` via `document_id` join before applying NOT NULL / composite FK. Supersedes M05 **D7** (plain FK because no tenant_id). |
| D-M07RD-4 | **Add `uq_extracted_fields_tenant_id`** on `(tenant_id, id)` for tenant-pair uniqueness symmetry with sibling DI tables. Do **not** add `(tenant_id, document_id, id)` unique in this packet unless required for the FK (it is not — parent already has `uq_extraction_candidates_tenant_document_id`). |
| D-M07RD-5 | **Keep `document_id → documents.id` FK as-is.** Do not replace or redefine the document FK in this packet (avoids cascade/`ON DELETE` blast radius). Tenant+document integrity for the *selected candidate* is enforced by D-M07RD-2; writer sets `tenant_id` from `document.tenant_id`. |
| D-M07RD-6 | **Provenance writers must set `tenant_id`.** Both `ExtractedField(...)` sites in `document_provenance.py` set `tenant_id=document.tenant_id`. No other writers exist (verified). Do not invent tenant from `DEFAULT_TENANT_ID` when `document.tenant_id` is available. |
| D-M07RD-7 | **NULL selected_candidate stays valid.** Composite FK must allow `selected_candidate_id IS NULL` (PostgreSQL MATCH SIMPLE). Existing shadow/integration tests that assert `selected_candidate_id is None` must keep passing. |
| D-M07RD-8 | **Revision id `s5t6u7v8w9x0`**, `down_revision = "r4s5t6u7v8w9"`, file `alembic/versions/s5t6u7v8w9x0_extracted_fields_selected_candidate_composite_fk.py`. Old migrations immutable. |
| D-M07RD-9 | **Writes deferred; naming reconciliation.** M07R-C ExecPlan/packet “M07R-D selected_candidate FK writes” is superseded: writes are **out of M07R-D**. M08a **D-M08A-8** remains the deferral pointer for resolution-column writes under label **M08d** (no M08d packet in this turn). Do not implement M08d here. |
| D-M07RD-10 | **No new feature flags / no authority change.** Reuse existing DI flags only. Gemini baseline and canonical save semantics unchanged except additive `tenant_id` on new `ExtractedField` rows. |
| D-M07RD-11 | **ORM + SQLite `init_db` parity.** Update `ExtractedField` model constraints; extend `_apply_sqlite_compatibility_upgrades` to add `tenant_id INTEGER NOT NULL DEFAULT 1` when missing (best-effort; PG Alembic is authoritative for FK shape). |
| D-M07RD-12 | **Docs/ExecPlan required in same change.** Create ExecPlan; update `docs/execplans/README.md`, `docs/DATABASE.md` (supersede M05 D7 note), `docs/EXTRACTION.md` (schema posture only — still no writers), `docs/architecture/nep_architecture_alignment.md` / shipped-schema / deviation notes as needed for D-M07RD-2/3/9. |

## Required reading

1. `AGENTS.md` — authority, immutable Alembic, shadow-only rules
2. Explorer handoff: `M07R-D-explorer-001` (do not re-litigate verified facts unless repo contradicts)
3. Superseded prior decisions (record in ExecPlan Decision Log):
   - M05 **D7** — plain `selected_candidate_id` FK (no `tenant_id` on `extracted_fields`)
   - M05 **R2** — tenant consistency not DB-enforced for selected link
   - M07R-C follow-on text treating M07R-D as “FK writes”
   - Architecture roadmap §8 two-column selected-candidate FK sketch (drift vs shipped evidence pattern)
4. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07rd_selected_candidate_composite_fk.md` (**Worker creates**)
5. Architecture:
   - `docs/architecture/nep_architecture_alignment.md` (M07R-D sequence line)
   - `docs/architecture/insurance_document_intelligence_architecture_roadmap.md` §8 (context only; D-M07RD-2 wins on FK arity)
6. Implementation files:
   - `alembic/versions/r4s5t6u7v8w9_add_candidate_entity_identity.py` (current head)
   - `alembic/versions/p2q3r4s5t6u7_add_candidate_evidence_schema.py` (plain FK to replace — do not edit)
   - `core/database.py` (`ExtractedField`, `_apply_sqlite_compatibility_upgrades`, `init_db`)
   - `core/application/document_provenance.py` (`ExtractedField` inserts ~161, ~182)
7. Tests:
   - `tests/test_candidate_evidence_schema.py` (update selected FK assertion ~149–157)
   - `tests/test_stamp_alembic_head.py` (hardcoded head `r4s5t6u7v8w9` → `s5t6u7v8w9x0`)
   - `tests/test_candidate_persistence.py` (must still assert resolution/`selected_candidate_id` stay NULL — do not weaken)
8. Docs: `docs/DATABASE.md`, `docs/EXTRACTION.md`, `docs/execplans/README.md`, `docs/architecture/nep_shipped_di_schema_map.md` (if present), `docs/architecture/insurance_document_intelligence_nep_deviation_record.md` (if D7/deviation listed)

## Verified current behavior

- Entry point: none for selected-candidate link writes; schema only today.
- Current authoritative path: Gemini baseline; canonical `ExtractedField` rows from `DocumentProvenanceService` during policy save.
- Current persistence: Alembic head `r4s5t6u7v8w9`; `extracted_fields.selected_candidate_id` plain FK → `extraction_candidates.id` RESTRICT; **no** `extracted_fields.tenant_id`.
- Current writers: `selected_candidate_id` and six companion resolution columns have **zero** writers; `persist_field_candidates` documents “No extracted_fields writes”.
- Current feature flags: unchanged DI `disabled|shadow` defaults; **no new flags in this packet**.
- Current tests: `test_candidate_evidence_schema.py` asserts single-column selected FK; persistence tests assert NULL resolution columns after shadow save.
- Known limitation this packet addresses: selected-candidate FK cannot enforce tenant+document co-location (M05 D7 deferral).
- Known limitation retained: no runtime link from resolved `FieldResolution.selected` to `ExtractedField.selected_candidate_id` (follow-on / M08d).

## Objective

> One additive Alembic revision after `r4s5t6u7v8w9` plus ORM/`init_db`/provenance parity and focused schema tests such that `extracted_fields` carries `tenant_id` and a three-column RESTRICT FK to `extraction_candidates` for `selected_candidate_id`, with clean downgrade, while all resolution columns (including `selected_candidate_id`) remain unwritten and NULL — no authority or flag changes.

## Implementation steps (for Luna Worker)

1. Cut branch `extract/07rd-selected-candidate-fk` from `new-extraction-pipeline` @ `b0a25fc`. Confirm `git rev-parse HEAD` is `b0a25fc879a6bace6aa3560ff0307528987d671d` before edits.
2. Create ExecPlan `docs/execplans/insurance_document_intelligence_m07rd_selected_candidate_composite_fk.md` with Progress / Decision Log recording D-M07RD-1…12; index it in `docs/execplans/README.md`.
3. Add migration `alembic/versions/s5t6u7v8w9x0_extracted_fields_selected_candidate_composite_fk.py`:
   - `upgrade`: add nullable `tenant_id`; backfill `UPDATE extracted_fields SET tenant_id = documents.tenant_id FROM documents WHERE extracted_fields.document_id = documents.id` (use dialect-safe equivalent for batch/SQLite if required by repo pattern); fail upgrade if any `tenant_id` still NULL; alter to `NOT NULL` (server_default `"1"` acceptable during transition, prefer drop server_default after backfill if repo convention does); drop FK `fk_extracted_fields_selected_candidate` and index `ix_extracted_fields_selected_candidate_id` if needed for batch recreate; create `UniqueConstraint("tenant_id", "id", name="uq_extracted_fields_tenant_id")`; create composite FK + recreate index on `selected_candidate_id` (keep index name).
   - `downgrade`: drop composite FK + `uq_extracted_fields_tenant_id`; drop `tenant_id`; restore plain single-column FK + index exactly as M05 created.
4. Update `ExtractedField` in `core/database.py`: add `tenant_id = Column(Integer, nullable=False, default=1)`; replace `ForeignKeyConstraint` with three-column form (D-M07RD-2); add `UniqueConstraint("tenant_id", "id", name="uq_extracted_fields_tenant_id")`; keep `document_id = Column(Integer, ForeignKey('documents.id'), nullable=False)`.
5. Extend `_apply_sqlite_compatibility_upgrades` to ADD `tenant_id INTEGER NOT NULL DEFAULT 1` when missing on `extracted_fields`.
6. Update both `ExtractedField(...)` constructions in `document_provenance.py` to pass `tenant_id=document.tenant_id`.
7. Update `tests/test_candidate_evidence_schema.py`: assert `tenant_id` column NOT NULL; assert selected FK constrained columns are `["tenant_id", "document_id", "selected_candidate_id"]` referring to `extraction_candidates`; assert `uq_extracted_fields_tenant_id`; keep resolution columns nullable; do not require entity columns on `extracted_fields`.
8. Update `tests/test_stamp_alembic_head.py` expected head to `s5t6u7v8w9x0`.
9. Run focused tests; confirm `tests/test_candidate_persistence.py` cases that assert `selected_candidate_id is None` still pass without weakening.
10. Update `docs/DATABASE.md`, `docs/EXTRACTION.md` (schema: composite FK + tenant_id; still no writers), alignment/shipped-schema/deviation docs for D-M07RD-2/3/9; refresh ExecPlan Progress/Validation.
11. Run deterministic suite + isolated PostgreSQL `alembic upgrade head` → `downgrade r4s5t6u7v8w9` → `upgrade head`.
12. Produce Worker handoff per `HANDOFF_CONTRACT.md` (no merge, no next-milestone start).

## Scope

Allowed files/modules:

- `alembic/versions/s5t6u7v8w9x0_extracted_fields_selected_candidate_composite_fk.py` (**create**)
- `core/database.py` (`ExtractedField`, `_apply_sqlite_compatibility_upgrades` only as needed)
- `core/application/document_provenance.py` (tenant_id on `ExtractedField` inserts only)
- `tests/test_candidate_evidence_schema.py`
- `tests/test_stamp_alembic_head.py`
- `tests/test_candidate_persistence.py` (**only if** a schema assertion must be updated; do not add writers or weaken NULL assertions)
- `docs/execplans/insurance_document_intelligence_m07rd_selected_candidate_composite_fk.md` (**create**)
- `docs/execplans/README.md`
- `docs/DATABASE.md`
- `docs/EXTRACTION.md`
- `docs/architecture/nep_architecture_alignment.md` (status line only if needed)
- `docs/architecture/nep_shipped_di_schema_map.md` (if exists and lists extracted_fields FK)
- `docs/architecture/insurance_document_intelligence_nep_deviation_record.md` (D7 supersession)
- `.agent/task_packets/m07rd_selected_candidate_composite_fk.md` (materialize this packet if parent asks; do not self-approve)

Expected additions or changes:

- Additive migration + ORM/`init_db`/provenance parity for `tenant_id` + composite selected-candidate FK
- Schema tests + head stamp update
- Docs/ExecPlan recording D-M07RD-1…12 and M05 D7 supersession

## Non-goals

Do not:

- write `selected_candidate_id` or any companion resolution columns;
- change `persist_field_candidates` / `_write_candidates_and_evidence` / `FieldCandidate` / `FieldResolution`;
- replace or alter the `document_id → documents.id` FK / ORM cascade behavior;
- edit old Alembic revisions (`p2q3r4s5t6u7`, `r4s5t6u7v8w9`, etc.);
- implement M07R-C2 form_number identity, M07R-E/F telemetry/one-parse, M08b, or M08d writes;
- add feature flags or change flag defaults;
- change canonical save behavior beyond setting `ExtractedField.tenant_id`;
- remove the Gemini baseline;
- invent data or backfill non-NULL `selected_candidate_id`;
- expand into a later packet’s surface.

## Architecture invariants

- Provider outputs map into provider-neutral contracts.
- Missing evidence does not become invented data.
- New behavior defaults to disabled or shadow mode.
- Previous extraction and policy history remains immutable (append-only candidate history untouched).
- External calls do not occur inside DB transactions.
- Tenant boundaries remain enforceable (DB-enforced for selected-candidate link when non-NULL).
- Old Alembic revisions are immutable.

## Expected interfaces

```python
# ORM (ExtractedField.__table_args__ excerpt)
ForeignKeyConstraint(
    ["tenant_id", "document_id", "selected_candidate_id"],
    [
        "extraction_candidates.tenant_id",
        "extraction_candidates.document_id",
        "extraction_candidates.id",
    ],
    name="fk_extracted_fields_selected_candidate",
    ondelete="RESTRICT",
)
UniqueConstraint("tenant_id", "id", name="uq_extracted_fields_tenant_id")

# Provenance inserts
ExtractedField(
    tenant_id=document.tenant_id,
    document_id=document.id,
    # ... existing fields unchanged; selected_candidate_id omitted/None
)
```

## Database impact

- New migration required: **yes** — `s5t6u7v8w9x0`, down_revision `r4s5t6u7v8w9`
- Tables: `extracted_fields` (alter only)
- Columns: add `tenant_id INTEGER NOT NULL` (backfilled)
- Constraints:
  - drop plain `fk_extracted_fields_selected_candidate`
  - add composite `fk_extracted_fields_selected_candidate` (3-col, RESTRICT)
  - add `uq_extracted_fields_tenant_id`
- Indexes: keep/recreate `ix_extracted_fields_selected_candidate_id` on `selected_candidate_id`
- Backfill: `tenant_id` from `documents.tenant_id` by `document_id`; no selected-candidate backfill
- Upgrade behavior: additive; existing `selected_candidate_id` values remain NULL
- Downgrade/rollback: restore plain FK; drop `tenant_id` + unique; head returns to `r4s5t6u7v8w9`
- Tenant isolation: selected candidate (when non-NULL) must share tenant_id **and** document_id with the field row
- Binary/artifact handling: **none**

## Feature flags and authority

- Flag: **none new**
- Default: existing DI flags unchanged (`disabled`)
- Disabled behavior: unchanged baseline path; new columns unused
- Shadow behavior: unchanged; candidates still persist without linking to `extracted_fields`
- Promotion not included: **yes — explicitly excluded**

## Telemetry

Record: **none new** for this schema-only packet (no stage/provider changes).

- stage: n/a
- implementation/version: migration revision `s5t6u7v8w9x0` / ExecPlan version note
- provider/model: n/a
- latency / retries / tokens/cost / route: n/a
- result status / reason codes: n/a

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success | schema inspection | `tenant_id` present NOT NULL; composite selected FK 3-col RESTRICT; `uq_extracted_fields_tenant_id` present |
| Empty/missing | migration on empty PG | upgrade to head succeeds; tables coherent |
| Invalid | cross-tenant/document selected id (PG, optional focused insert) | composite FK rejects mismatched `(tenant_id, document_id, selected_candidate_id)` when selected non-NULL |
| Duplicate/idempotent | re-upgrade | no-op / already at head |
| Feature flag disabled | persistence integration | shadow off/on unchanged; `selected_candidate_id` still NULL |
| Provider failure | n/a | none |
| Tenant mismatch | FK reject | see Invalid |
| Baseline unchanged | unit/integration | Gemini path available; canonical save still writes ExtractedField without resolution columns |
| Evidence integrity | persistence tests | candidate/evidence append-only behavior unchanged |
| Migration | PG cycle | upgrade head → downgrade `r4s5t6u7v8w9` → upgrade head exit 0 |

## Verification commands

```text
pytest tests/test_candidate_evidence_schema.py -v
pytest tests/test_stamp_alembic_head.py -v
pytest tests/test_candidate_persistence.py -v -k "selected_candidate or resolution"
pytest tests/ -v --ignore=tests/test_accuracy.py
```

Additional commands:

```text
# Isolated PostgreSQL (M05/M07R-B closure pattern), e.g.:
# DATABASE_URL=postgresql+psycopg2://…/coi_app_m07rd_selected_fk
alembic upgrade head
alembic downgrade r4s5t6u7v8w9
alembic upgrade head
# Confirm head s5t6u7v8w9x0; composite FK present; downgrade restores plain FK
```

Live accuracy / browser: **skipped** (schema-only; no extraction behavior change).

## Acceptance criteria

Packet-specific:

- [ ] Migration `s5t6u7v8w9x0` exists with `down_revision == "r4s5t6u7v8w9"`; no prior Alembic files modified.
- [ ] `extracted_fields.tenant_id` is NOT NULL; backfill path documented; empty/legacy rows get `documents.tenant_id`.
- [ ] Inspector/tests show selected FK constrained columns `tenant_id, document_id, selected_candidate_id` → `extraction_candidates`, `ondelete=RESTRICT`, name `fk_extracted_fields_selected_candidate`.
- [ ] `uq_extracted_fields_tenant_id` present; `document_provenance` sets `tenant_id=document.tenant_id` on both insert sites.
- [ ] `tests/test_stamp_alembic_head.py` expects `s5t6u7v8w9x0`; focused schema + persistence NULL assertions pass.
- [ ] Isolated PG upgrade → downgrade to `r4s5t6u7v8w9` → re-upgrade exits 0.
- [ ] ExecPlan + DATABASE/EXTRACTION (and deviation/shipped map as needed) record D-M07RD-1…12 and M05 D7 supersession; no runtime writer claims.

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise (only additive `tenant_id` on ExtractedField inserts).
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet.
- [ ] Rollback steps above are still accurate after the change.

## Stop conditions

Stop when:

- repository contradicts the packet (e.g. head ≠ `r4s5t6u7v8w9` at branch cut);
- an old migration would need editing;
- authority would change or writers for resolution columns are “needed” to make tests pass;
- required fixture/credential/PG is unavailable for the migration cycle (report skip accurately; do not claim closure);
- scope expands into M08d writes, M07R-E/F, or document-FK redesign;
- rollback cannot be defined.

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
12. Next bounded task (suggested: M08d / selected_candidate + resolution-column **writes** after this schema merges — **not** authorized here; or M07R-E per alignment if Integration resequences)

## Checklist coverage (explicit)

| Area | Coverage in this packet |
|---|---|
| Schema | Additive migration `s5t6u7v8w9x0`; `tenant_id` + 3-col RESTRICT FK + tenant unique; PG up/down |
| Security | No PII/source logging; no secrets; tenant co-location DB-enforced for non-NULL selected links |
| Cost/latency | None (no provider/OCR changes) |
| Docs/ExecPlan | New M07R-D ExecPlan + DATABASE/EXTRACTION/alignment/deviation updates |
| Authority/flags | None new; baseline unchanged; shadow writers unchanged |
| Rollback | `alembic downgrade r4s5t6u7v8w9` + revert commits |
| Merge evidence | Focused tests + deterministic suite + PG migration cycle + Reviewer gate after Tester |

## Rollback

- Schema: `alembic downgrade r4s5t6u7v8w9` (drops composite FK + `tenant_id`, restores plain FK).
- Code/docs: revert branch commits for ORM/`init_db`/provenance/tests/docs.
- Flags/authority: none toggled — no flag rollback required.
- Data: no selected-candidate links to unwind (writers remain zero).

## Follow-on packets (not authorized)

1. **M08d** (per M08a D-M08A-8): runtime writes to `selected_candidate_id` + companion resolution columns under shadow flags; must define append-only row selection policy and COLLECTION `selected=None` behavior.
2. **M07R-E/F** (alignment map): component telemetry / save-time one-parse — separate from FK integrity.
3. **M07R-C2**: form_number entity identity (still optional/parallel).

---

**APPROVAL REQUIRED:** User must choose Approve / Request changes / Block before any Worker spawn. This packet does not authorize implementation.