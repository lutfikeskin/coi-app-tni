---

# Task Packet — M07R-C Entity identity on extraction_candidates + VIN wiring

Status: **APPROVED — implementation authorized (2026-08-08).**

## Task identity

- Milestone: M07R-C — Entity identity on `extraction_candidates` (`entity_type` / `entity_key` / `ordinal`) + VIN wiring
- Task: On branch `extract/07rc-candidate-entity-identity` cut from `new-extraction-pipeline` @ `5047b74`, add nullable `entity_type` / `entity_key` / `ordinal` to `extraction_candidates` (Alembic + ORM + SQLite parity), extend `FieldCandidate` with the same optional fields, emit identity from the VIN extractor, persist identity in the candidate writer, and update focused tests/docs. No form_number identity. No `selected_candidate_id` writes. No new flags. No authority promotion.
- Repository: `lutfikeskin/coi-app-tni`
- Base branch for Worker cut: `new-extraction-pipeline` tip `5047b74` (post-M07R-B merge PR #20)
- Integration base (merge target later): `new-extraction-pipeline`
- Milestone branch: `extract/07rc-candidate-entity-identity` (create from NEP @ `5047b74`)
- Authority effect: `none` (shadow persistence columns + VIN emission only; flags/defaults/canonical save unchanged)
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence
- Explorer evidence: `M07R-C-explorer-001`

## Approval gate

- **Approved by:** user (BB thread `thr_pbj83f8yz2` / Cursor session)
- **Approved at:** 2026-08-08
- **Approval evidence:** plan workflow `wfr_116270a6`; user reply "Approved"; approval record `.agent/task_packets/m07rc_candidate_entity_identity_approval.md`
- **Implementation authorized:** **yes** — Worker may cut `extract/07rc-candidate-entity-identity` from NEP @ `5047b74` and implement this packet only.
- This packet does **not** authorize merge, promotion, M07R-C2 (form_number identity), M07R-D, M07R-S, M08b, or new-runtime authority.

## Planner decisions (binding for Worker)

| ID | Decision |
|---|---|
| D-M07RC-1 | **Ordinal IN SCOPE.** Resolve alignment vs roadmap CONFLICT by shipping nullable `ordinal INTEGER` on `extraction_candidates` and optional `ordinal: int \| None` on `FieldCandidate`. Roadmap §8 DDL omission is treated as drift; alignment sequence (`entity_type` / `entity_key` / `ordinal`) is binding for this packet. |
| D-M07RC-2 | **VIN-only wiring.** Populate identity for `vehicles[].vin` only. `endorsement.endorsement_form_number` keeps NULL identity columns (follow-on **M07R-C2**). Seven scalar fields keep NULL identity. |
| D-M07RC-3 | **DI entity_type vocabulary (not customer_entities).** For VIN candidates: `entity_type="vehicle"`. Do **not** reuse `customer_entities.entity_type` values (`personal`/`business`/…). No DB enum; plain string. |
| D-M07RC-4 | **entity_key = normalized VIN when valid.** After emission order is fixed, set `entity_key` to `normalize_vin_candidate(raw)` when that returns a non-empty 17-char VIN; otherwise `entity_key=None`. Never invent a synthetic key for invalids. |
| D-M07RC-5 | **ordinal = 1-based emission order.** Across the full `extract_vin_candidates` result (page order × within-page order already used today), assign `ordinal=1..N` per candidate occurrence in that tuple. Stable per extractor run; not unique across re-saves (M07R-B append-only). |
| D-M07RC-6 | **Extend FieldCandidate; writer copies.** Add optional `entity_type: str \| None = None`, `entity_key: str \| None = None`, `ordinal: int \| None = None` to `FieldCandidate`. `_write_candidates_and_evidence` copies these three fields onto `ExtractionCandidate`. Do not infer identity only in the writer. |
| D-M07RC-7 | **Scalar / unwired COLLECTION → NULL.** If a `FieldCandidate` has all three identity fields unset/`None`, persist SQL NULL for all three. No defaulting to `""` or `0`. |
| D-M07RC-8 | **Forward-only; no backfill.** Pre-existing append-only shadow rows remain with NULL identity. No backfill script. |
| D-M07RC-9 | **Bump VIN CONFIGURATION_FINGERPRINT.** Extractor emission now includes identity rules → update `_CONFIG_STRING` (append identity clause) so `CONFIGURATION_FINGERPRINT` changes. Unlike M07R-A resolve-only (D-M07RA-7), this is emission shape. |
| D-M07RC-10 | **Additive non-unique index.** Create `ix_extraction_candidates_document_field_entity` on `(document_id, field_name, entity_type, entity_key)`. Do **not** add a uniqueness constraint (invalids share NULL key; re-saves append). Keep existing `ix_extraction_candidates_document_field`. |
| D-M07RC-11 | **Supersede deferred-entity decisions for candidates.** M05 D4 and M07p D-M07P-11 “no entity_key” are superseded for `extraction_candidates` by this packet. Record in ExecPlan Decision Log + update deviation/shipped-schema/EXTRACTION docs in the same change. |
| D-M07RC-12 | **No new flags / no authority / no M07R-D.** Reuse existing `CANDIDATE_PERSISTENCE_MODE` / generation flags only. Do not write `extracted_fields.selected_candidate_id`. |

## Required reading

1. `AGENTS.md` — authority, immutable Alembic, shadow-only rules
2. Explorer handoff: `M07R-C-explorer-001` (do not re-litigate verified facts unless repo contradicts)
3. Superseded prior decisions (document in ExecPlan Decision Log):
   - M05 **D4** (defer `entity_type` / `entity_key`) — superseded for `extraction_candidates`
   - M07p **D-M07P-11** / M07o **D-M07O-8** (VIN without `entity_key`) — superseded for new VIN writes
4. Active ExecPlan: `docs/execplans/insurance_document_intelligence_m07rc_candidate_entity_identity.md` (**Worker creates**)
5. Architecture:
   - `docs/architecture/nep_architecture_alignment.md` (M07R-C sequence line)
   - `docs/architecture/insurance_document_intelligence_architecture_roadmap.md` §8 `extraction_candidates` + Appendix A `FieldCandidate` (entity_type/entity_key; ordinal is NEP extension per D-M07RC-1)
6. Implementation files:
   - `alembic/versions/q3r4s5t6u7v8_document_pages_component_run_uniqueness.py` (head to revise after)
   - `core/database.py` (`ExtractionCandidate`, `_apply_sqlite_compatibility_upgrades`)
   - `core/document_intelligence_contracts.py` (`FieldCandidate`)
   - `core/application/candidate_persistence.py` (`_write_candidates_and_evidence`)
   - `modules/extraction/vin_candidates.py` (`extract_vin_candidates`, `_CONFIG_STRING` / `CONFIGURATION_FINGERPRINT`)
7. Tests:
   - `tests/test_candidate_evidence_schema.py`
   - `tests/test_candidate_persistence.py` (VIN block ~5147+)
   - `tests/test_vin_shadow.py`
   - `tests/test_stamp_alembic_head.py`
   - `tests/test_document_core_schema.py` (pattern only)
8. Docs: `docs/EXTRACTION.md` (~81), `docs/DATABASE.md` (if migration ops note needed), `docs/architecture/nep_shipped_di_schema_map.md`, `docs/architecture/insurance_document_intelligence_nep_deviation_record.md`, `docs/execplans/README.md`

## Verified current behavior

- Entry point: save-time `_maybe_persist_candidates_after_save` → `CANDIDATE_PERSISTENCE_SPECS` including `VIN_SPEC` → `persist_field_candidates` → `_write_candidates_and_evidence`.
- Current authoritative path: Gemini baseline; DI flags default `disabled`.
- Current persistence: `ExtractionCandidate` rows have `field_name`, raw/normalized values, validation columns only — **no** entity identity columns.
- Current contracts: `FieldCandidate(field_name, value, producer_id, evidence_refs)` only.
- Current VIN emission: label-anchored document order; all rows `field_name="vehicles[].vin"`; no vehicle index.
- Current VIN resolution (unchanged by this packet): multi-distinct valid → `resolution.multiple_expected` (M07R-A).
- Current feature flags: `DOCUMENT_CORE_PERSISTENCE_MODE`, `CANDIDATE_PERSISTENCE_MODE` — both `disabled|shadow`, default `disabled`. **No new flags.**
- Current Alembic head: `q3r4s5t6u7v8`.
- Known limitation this packet addresses: multiple persisted VIN rows are indistinguishable by vehicle identity; only surrogate id / values / evidence differ.
- Known limitation retained: form_number COLLECTION identity still absent (M07R-C2); `selected_candidate_id` still never written (M07R-D).

## Objective

> Cut `extract/07rc-candidate-entity-identity` from NEP `5047b74` and ship nullable candidate entity identity (`entity_type`, `entity_key`, `ordinal`) end-to-end for VIN shadow persistence: new Alembic revision after `q3r4s5t6u7v8`, ORM + SQLite parity, `FieldCandidate` optional fields, VIN extractor emission + fingerprint bump, writer population, focused tests, and docs that supersede the deferred-entity notes. Flags, Gemini baseline, and canonical save remain unchanged. Form_number identity and selected_candidate wiring stay out of scope.

## Implementation steps (for Luna Worker)

1. Confirm base: create/checkout `extract/07rc-candidate-entity-identity` from `new-extraction-pipeline` @ `5047b74`. Abort if entity columns / M07R-C migration / packet / ExecPlan already exist (must be unstarted). Abort if tip is not `5047b74` (or a documented fast-forward that still has head `q3r4s5t6u7v8` and no entity columns).
2. Persist this packet at `.agent/task_packets/m07rc_candidate_entity_identity.md` with Status reflecting recorded approval (do not invent approval). Create ExecPlan `docs/execplans/insurance_document_intelligence_m07rc_candidate_entity_identity.md` + index row in `docs/execplans/README.md`. Record D-M07RC-1..12 in Decision Log.
3. Add Alembic revision `r4s5t6u7v8w9_add_candidate_entity_identity.py` (`down_revision = "q3r4s5t6u7v8"`):
   - `ADD COLUMN` nullable `entity_type VARCHAR(64)`, `entity_key TEXT`, `ordinal INTEGER` on `extraction_candidates`.
   - Create index `ix_extraction_candidates_document_field_entity` on `(document_id, field_name, entity_type, entity_key)`.
   - Downgrade: drop the new index; drop the three columns (batch_alter as needed for SQLite).
   - No backfill. No NOT NULL. No uniqueness on identity columns.
4. Sync `core/database.py` `ExtractionCandidate`: add the three Columns; add the Index to `__table_args__` (keep existing indexes/constraints).
5. SQLite parity in `_apply_sqlite_compatibility_upgrades`: if `extraction_candidates` exists, `ADD COLUMN` each missing identity column; `CREATE INDEX IF NOT EXISTS` for the new index name.
6. Extend `FieldCandidate` in `core/document_intelligence_contracts.py` with:
   - `entity_type: str | None = None`
   - `entity_key: str | None = None`
   - `ordinal: int | None = None`
   Keep frozen dataclass; existing call sites must keep working via defaults.
7. Update `modules/extraction/vin_candidates.py`:
   - After building the emission-order list (current page loop), assign identity per D-M07RC-3..5 (rebuild `FieldCandidate` instances with identity fields).
   - Append identity clause to `_CONFIG_STRING` (exact text left to Worker but must mention `entity_type=vehicle`, `entity_key=normalized_vin`, `ordinal=1-based-emission-order`) so `CONFIGURATION_FINGERPRINT` changes.
   - Update module/docstrings: identity is emitted; persistence may store it.
   - Do **not** change validate/normalize/resolve semantics or check-digit policy.
8. Update `core/application/candidate_persistence.py` `_write_candidates_and_evidence` `ExtractionCandidate(...)` construction to set `entity_type=candidate.entity_type`, `entity_key=candidate.entity_key`, `ordinal=candidate.ordinal`. No other writer behavior changes.
9. Tests:
   - Extend `tests/test_candidate_evidence_schema.py` (or add focused migration-shape assertions) so upgraded head has the three columns + new index on `extraction_candidates`. Keep asserting `entity_type`/`entity_key` remain **absent from `extracted_fields`**.
   - Update `tests/test_stamp_alembic_head.py` hard-coded head pin to `r4s5t6u7v8w9`.
   - In `tests/test_candidate_persistence.py` VIN success path: for multi-VIN fixtures, assert `entity_type == "vehicle"`, `ordinal` is 1..N unique within the component run, and `entity_key` equals normalized VIN for valid rows; for invalid rows assert `entity_key is None` and `ordinal` still set; for a scalar field persist path assert all three identity columns are NULL.
   - Update `tests/test_vin_shadow.py` only as needed for fingerprint / `FieldCandidate` construction; resolution tests must remain green (multiple_expected unchanged).
10. Docs (atomic with code):
    - `docs/EXTRACTION.md`: replace “without entity_key” with VIN identity rules (entity_type/entity_key/ordinal); note scalars + form_number still NULL; note pre-M07R-C rows may be NULL.
    - `docs/architecture/nep_shipped_di_schema_map.md`: entity columns no longer deferred on candidates.
    - `docs/architecture/insurance_document_intelligence_nep_deviation_record.md`: update deferred-entity line; note ordinal as NEP extension vs roadmap DDL.
    - `docs/architecture/nep_architecture_alignment.md`: one-line M07R-C in progress/complete as needed.
    - Optional one-line `docs/DATABASE.md` migration note.
    - Keep ExecPlan Progress/Validation current.
11. Run verification commands; fill Reviewer-ready Worker handoff. Do not open PR/merge; do not start M07R-C2 / M07R-D / M07R-S / M08b / authority promotion.

## Scope

Allowed files/modules:

- `alembic/versions/r4s5t6u7v8w9_add_candidate_entity_identity.py` — NEW (12-char revision id must be `r4s5t6u7v8w9` unless Alembic tooling forces a different unused id; then update stamp test + this packet note in ExecPlan Surprises)
- `core/database.py` — `ExtractionCandidate` + SQLite compatibility for these columns/index only
- `core/document_intelligence_contracts.py` — `FieldCandidate` optional identity fields only
- `core/application/candidate_persistence.py` — writer population of the three columns (+ docstrings if needed)
- `modules/extraction/vin_candidates.py` — identity emission + fingerprint string/docstrings (not resolve/validate algorithm changes)
- `tests/test_candidate_evidence_schema.py`
- `tests/test_candidate_persistence.py` — VIN identity + one scalar NULL assertion
- `tests/test_vin_shadow.py` — only if fingerprint / constructor fallout requires it
- `tests/test_stamp_alembic_head.py`
- `docs/EXTRACTION.md`
- `docs/DATABASE.md` — optional one-line only
- `docs/architecture/nep_shipped_di_schema_map.md`
- `docs/architecture/insurance_document_intelligence_nep_deviation_record.md`
- `docs/architecture/nep_architecture_alignment.md` — optional status line
- `docs/execplans/insurance_document_intelligence_m07rc_candidate_entity_identity.md` — NEW
- `docs/execplans/README.md` — index row
- `.agent/task_packets/m07rc_candidate_entity_identity.md` — this packet
- `.agent/task_packets/m07rc_candidate_entity_identity_approval.md` — created by parent after Approve (Worker must not invent approval)

Expected additions or changes:

- Nullable identity columns + index on `extraction_candidates`
- `FieldCandidate` optional identity fields
- VIN extractor emits `vehicle` / normalized key / 1-based ordinal
- Writer persists identity; scalars remain NULL
- Docs supersede deferred-entity statements
- Fingerprint bump for VIN extractor

## Non-goals

Do not:

- wire `endorsement.endorsement_form_number` identity (M07R-C2);
- write `extracted_fields.selected_candidate_id` or resolution columns (M07R-D);
- rename scalar `conflicting_candidates` → `resolution.conflicting_scalar` (M07R-S);
- start M08b / OCR / planner selection / pdf-inspector;
- add feature flags or change flag defaults;
- change canonical save behavior or remove Gemini baseline;
- backfill historical candidate rows;
- add uniqueness constraints on identity columns;
- add check-digit VIN validation or vehicle schedule table extraction;
- conflate DI `entity_type` with `customer_entities.entity_type`;
- edit old Alembic revisions (`p2q3r4s5t6u7`, `q3r4s5t6u7v8`, …);
- invent entity_key for invalid VINs;
- expand into unrelated refactors.

## Architecture invariants

- Provider outputs map into provider-neutral contracts.
- Missing evidence does not become invented data.
- New behavior defaults to disabled or shadow mode.
- Previous extraction and policy history remains immutable (NULL identity on old rows is correct).
- External calls do not occur inside DB transactions.
- Tenant boundaries remain enforceable.
- Old Alembic revisions are immutable.

## Expected interfaces

```python
# core/document_intelligence_contracts.py
@dataclass(frozen=True)
class FieldCandidate:
    field_name: str
    value: Any
    producer_id: str
    evidence_refs: tuple[str, ...] = ()
    entity_type: str | None = None
    entity_key: str | None = None
    ordinal: int | None = None

# modules/extraction/vin_candidates.py — after extract_vin_candidates emission:
# for i, candidate in enumerate(emitted, start=1):
#   key = normalize_vin_candidate(raw) or None
#   FieldCandidate(..., entity_type="vehicle", entity_key=key, ordinal=i)

# core/application/candidate_persistence.py — ExtractionCandidate write:
# entity_type=candidate.entity_type
# entity_key=candidate.entity_key
# ordinal=candidate.ordinal

# Alembic r4s5t6u7v8w9:
# extraction_candidates.entity_type VARCHAR(64) NULL
# extraction_candidates.entity_key TEXT NULL
# extraction_candidates.ordinal INTEGER NULL
# ix_extraction_candidates_document_field_entity (document_id, field_name, entity_type, entity_key)
```

## Database impact

- New migration required: **yes** — `r4s5t6u7v8w9` after `q3r4s5t6u7v8`
- Tables: `extraction_candidates` only
- Columns: `entity_type VARCHAR(64) NULL`, `entity_key TEXT NULL`, `ordinal INTEGER NULL`
- Constraints: none new (no unique on identity)
- Indexes: additive `ix_extraction_candidates_document_field_entity`
- Backfill: **none** (forward-only NULL)
- Upgrade behavior: additive nullable columns + index; existing rows stay NULL
- Downgrade/rollback: drop index + drop three columns
- Tenant isolation: unchanged (tenant FKs untouched)
- Binary/artifact handling: none

## Feature flags and authority

- Flag: none new; reuse `CANDIDATE_PERSISTENCE_MODE` / `DOCUMENT_CORE_PERSISTENCE_MODE`
- Default: unchanged (`disabled`)
- Disabled behavior: unchanged (no candidate writes)
- Shadow behavior: new VIN rows include identity columns when extractor emits them
- Promotion not included: **yes — explicit**

## Telemetry

Record: unchanged value-free `candidate_persistence_observed` (counts/status/identity of extractor — **not** VIN text, **not** entity_key values in telemetry). Do not add entity_key/VIN to telemetry payloads. Stage/version/fingerprint continue via existing component_run + fingerprint fields.

## Checklist coverage answers

- **Schema:** additive migration `r4s5t6u7v8w9`; three nullable columns; additive index; no tenant FK changes; SQLite parity required; downgrade drops columns/index
- **Security:** no new PII logging; entity_key may equal normalized VIN in DB value columns (same M05 pattern as `normalized_value`); telemetry stays value-free; no secrets
- **Cost/latency:** none — no new provider/OCR calls; deterministic extractor only
- **Docs/ExecPlan:** EXTRACTION + shipped schema map + deviation record + ExecPlan Progress/Decision Log (D-M07RC-*)
- **Authority/flags:** none / shadow-only; Gemini baseline retained
- **Rollback:** revert milestone branch; `alembic downgrade q3r4s5t6u7v8`; restore docs
- **Merge evidence:** focused tests + deterministic suite + PG upgrade/downgrade/upgrade when available; Reviewer gate; human merge decision

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success multi-VIN persist | persistence | rows have `entity_type="vehicle"`, distinct `ordinal` 1..N, `entity_key`=normalized for valids |
| Invalid VIN | persistence | `entity_type="vehicle"`, `ordinal` set, `entity_key is None` |
| Empty VIN extract | persistence | component run still written; zero candidates OK |
| Scalar field persist | persistence | `entity_type`/`entity_key`/`ordinal` all NULL |
| Form_number persist (unwired) | persistence regression | still works; identity columns NULL |
| Feature flag disabled | persistence | no candidate rows / no identity writes |
| Baseline unchanged | regression | Gemini path + canonical save assertions untouched |
| Fingerprint bump | unit/shadow | VIN `CONFIGURATION_FINGERPRINT` differs from pre-change constant |
| Migration upgrade | schema | columns + index present at head `r4s5t6u7v8w9` |
| Migration downgrade | schema (PG when available) | returns to `q3r4s5t6u7v8` without entity columns |
| extracted_fields unchanged | schema | still no entity_type/entity_key on `extracted_fields` |
| Resolution unchanged | vin_shadow | multi-distinct still `resolution.multiple_expected` |

## Verification commands

```text
.venv/bin/pytest tests/test_candidate_evidence_schema.py tests/test_candidate_persistence.py tests/test_vin_shadow.py tests/test_field_cardinality.py tests/test_stamp_alembic_head.py tests/test_document_core_schema.py -v
.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
```

Additional commands:

```text
# When PostgreSQL available (isolated DB):
# alembic upgrade head
# alembic downgrade q3r4s5t6u7v8
# alembic upgrade head
```

Live accuracy / provider calls: **skipped** (not required; deterministic extractor only).

## Acceptance criteria

Packet-specific:

- [ ] Milestone branch `extract/07rc-candidate-entity-identity` cut from `5047b74` (or documented FF with same preconditions).
- [ ] Alembic revision `r4s5t6u7v8w9` (or recorded substitute) has `down_revision="q3r4s5t6u7v8"` and adds nullable `entity_type`, `entity_key`, `ordinal` plus `ix_extraction_candidates_document_field_entity`.
- [ ] ORM + SQLite compatibility expose the same three columns and index.
- [ ] `FieldCandidate` has optional `entity_type` / `entity_key` / `ordinal` defaulting to `None`.
- [ ] VIN extractor emits `entity_type="vehicle"`, 1-based `ordinal`, and `entity_key`=normalized VIN or `None`; `CONFIGURATION_FINGERPRINT` changed via `_CONFIG_STRING` identity clause.
- [ ] Writer persists the three identity fields; scalar (and form_number) persisted rows keep them NULL.
- [ ] Focused tests assert multi-VIN identity, invalid NULL key, scalar NULL identity, migration shape, and stamp head pin.
- [ ] Docs supersede M05/M07p “entity deferred / without entity_key” language; ExecPlan records D-M07RC-1..12.

Always include:

- [ ] Baseline Gemini path remains available.
- [ ] Canonical save behavior is unchanged unless this packet explicitly authorizes otherwise.
- [ ] Focused tests listed in the test matrix pass with observed output.
- [ ] Documentation and ExecPlan Progress/Decision Log updated as required by this packet.
- [ ] Rollback steps above are still accurate after the change.

## Stop conditions

Stop when:

- repository contradicts the packet (entity identity already landed differently);
- an old migration would need editing;
- authority would change or a new flag would be required for correctness;
- scope expands into form_number identity, M07R-D, M07R-S, or M08b;
- rollback cannot be defined;
- required fixture/credential is unavailable (should not apply here).

## Rollback

1. Do not merge the milestone branch.
2. `git checkout` / revert commits on `extract/07rc-candidate-entity-identity` as needed.
3. If migration applied in a non-prod DB: `alembic downgrade q3r4s5t6u7v8`.
4. Restore docs/deviation notes if partially edited.
5. Flags unchanged → disabled environments never wrote identity.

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
12. Next bounded task → **M07R-C2** (form_number entity identity) or **M07R-D** (selected_candidate FK writes) per integration priority

## Done definition (before Tester/Reviewer)

- All implementation steps complete on the milestone branch
- Focused + deterministic suites green (or failures reported accurately)
- ExecPlan Progress/Decision Log/Validation current
- Worker handoff filled per `HANDOFF_CONTRACT.md`
- No PR/merge/authority actions taken by Worker