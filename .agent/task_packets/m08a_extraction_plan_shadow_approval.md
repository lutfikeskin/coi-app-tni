# Approval record — M08a Extraction Plan Shadow

- Packet: `.agent/task_packets/m08a_extraction_plan_shadow.md`
- Packet id: `M08a` / `m08a_extraction_plan_shadow`
- Milestone: M08 slice A — shared parse + in-memory ExtractionPlan shadow
- Approved by: user (BB thread `thr_pbj83f8yz2`)
- Approval timestamp: 2026-08-08
- Decision: **Approve packet** — user reply "I approve" after plan workflow
- Plan workflow: `wfr_e23ae6d7-5580-4e39-8930-419b8b195d7e` (extraction-milestone-plan succeeded)
- Base: `new-extraction-pipeline` tip `f1f1f55` (post-M07p; M07 scalars complete)
- Milestone branch authorized: `extract/08a-extraction-plan-shadow`
- Scope authorized: `EXTRACTION_PLAN_MODE` (disabled|shadow); shared `process=` cache; in-memory `ExtractionPlan` + `extraction_plan_shadow_observed`; focused tests; ExecPlan/docs per packet
- Not authorized: M08b–h; resolution-column writes; OCR/`ocr_fallback`; quality gate; pdf-inspector bake-off; `extraction_plans` table; canonical save changes; `new_runtime_authority`; merge to NEP by Worker
- Authority effect: `shadow` (baseline Gemini remains authoritative)
- Implementation authorized: **yes**
