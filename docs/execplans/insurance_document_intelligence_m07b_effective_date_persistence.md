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

- [x] Task packet `.agent/task_packets/m07b_effective_date_persistence.md` — **APPROVED 2026-08-07** (D-M07B-1 through D-M07B-9)
- [x] Branch `extract/07b-effective-date-persistence` created from `new-extraction-pipeline` (base `35088a7`)
- [x] `FieldExtractorSpec` + generic `persist_field_candidates` + wrappers; M06c unit tests pass with only the two documented assertion evolutions
- [x] Hook loop with per-field containment and per-field telemetry
- [x] Focused tests (including both-direction field-independence failure injection)
- [x] Deterministic suite green; M04/M06/M07a suites untouched
- [x] `docs/EXTRACTION.md` section extended; README index row; `.env.example` comment
- [x] Independent Tester verification (PASS — 1091 passed / 14 skipped)
- [x] Independent Reviewer approval (ready — LOW only)
- [x] Commit + merge decision on `new-extraction-pipeline` (FF-merged at `7bd5ecb`, 2026-08-07)

## Approval record

- **Packet:** `.agent/task_packets/m07b_effective_date_persistence.md`
- **Approved by:** user
- **Approved at:** 2026-08-07
- **Scope approved:** Decision Log D-M07B-1 through D-M07B-9
- **Authority effect:** `shadow` (persistence-only)
- **Implementation authorized:** yes

## Surprises & Discoveries

- (planning) `_delete_document_core_rows` never filtered candidates by field nor component runs by implementation — D-M06C-3's role-level `component_type` decision means M07b needs **zero** delete/idempotency work; re-save rewrite of both fields comes for free.
- (planning) The M06c write body was field-agnostic except five injection points, making the shared-helper generalization strictly smaller than a mirrored writer.
- (planning) Job-level tests monkeypatch the telemetry emitter with single-argument shims, which drove the decision to carry field identity on the outcome dataclass rather than changing the emitter signature (D-M07B-3).
- (implementation) Spec extract callables use thin wrappers that look up module globals at call time so existing M06c monkeypatches of `extract_policy_number_candidates` on `candidate_persistence` continue to work.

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
