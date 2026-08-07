# Approval record — M07R-B Immutable representation history

- Packet: `.agent/task_packets/m07rb_immutable_representation_history.md`
- Packet id: `M07R-B` / `m07rb_immutable_representation_history`
- Milestone: M07R-B — append-only document-core history + component-run page uniqueness
- Approved by: user (BB thread `thr_pbj83f8yz2`)
- Approval timestamp: 2026-08-08
- Decision: **Approve packet** — user reply "Approved" after plan workflow
- Plan workflow: `wfr_969b5605-f8d6-4a12-8e53-3ff95895dfef` (extraction-milestone-plan succeeded)
- Base: `new-extraction-pipeline` tip `f950be4` (post-M07R-A)
- Milestone branch authorized: `extract/07rb-immutable-representation-history`
- Scope authorized: stop `_delete_document_core_rows` on persist; Alembic page uniqueness `(tenant_id, document_id, component_run_id, page_number)`; `component_run_id` NOT NULL; latest-processor evidence index; rewrite→coexistence tests; docs/ExecPlan per packet
- Not authorized: pdf-inspector; M08b; M07R-C entity identity; M07R-S scalar rename; fingerprint dedupe; new flags; `new_runtime_authority`; merge to NEP by Worker
- Authority effect: `none` (shadow persistence semantics only; Gemini remains authoritative)
- Implementation authorized: **yes**
