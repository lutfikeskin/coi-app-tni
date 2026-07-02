# Thermo Remediation (2026-07-02)

Completed ExecPlan per [`.agent/PLANS.md`](../../.agent/PLANS.md).

## Purpose / Big Picture

Close thermo-nuclear code-quality gaps from the July 2 session: unified enterprise dual-write on all new-policy saves, remove self-link relationship misuse, finish view boundary guardrails, decompose `process_policies.py`, and consolidate canonical helpers.

## Progress

- [x] (2026-07-02) M0: Baseline gate — 437 passed, 3 skipped.
- [x] (2026-07-02) M1: `PolicySaveContext`, `_finalize_new_policy`, `save_manual_policy_from_payload`, lazy enterprise service properties, `tests/test_policy_persistence_finalize.py`.
- [x] (2026-07-02) M2: `record_re_extraction_update`; removed self-link `PolicyRelationship`.
- [x] (2026-07-02) M3: Bitrix uses `premium_values_differ`; `utils/policy_number_utils.py` with dual semantics.
- [x] (2026-07-02) M4: Correlation IDs via `ExtractionRunService` / `COIDeliveryService`; Gmail cache via `AuthWorkflowService`; AST guardrail test; removed COI preview pass-through wrappers.
- [x] (2026-07-02) M5: `process_policies.py` (174 lines), `process_policies_review.py` (888), `process_policies_endorsement.py`; endorsement parent search limit 20.
- [x] (2026-07-02) M6: `_portfolio_summary_frames` in `utils/exporter.py`.
- [x] (2026-07-02) M7: Docs, 446 passed final suite, archived.

## Outcomes & Retrospective

All thermo approval criteria met. Largest remaining view module is `process_policies_review.py` (888 lines) — further split optional. Enterprise manual saves now populate master/term, provenance, and issuance rows.

## Validation

    .\.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py
    # 446 passed, 3 skipped (2026-07-02)
