# Approval record — M07R-C Candidate entity identity + VIN wiring

- Packet: `.agent/task_packets/m07rc_candidate_entity_identity.md`
- Packet id: `M07R-C` / `m07rc_candidate_entity_identity`
- Milestone: M07R-C — nullable `entity_type` / `entity_key` / `ordinal` on `extraction_candidates` + VIN emission/persist
- Approved by: user (BB thread `thr_pbj83f8yz2` / Cursor session)
- Approval timestamp: 2026-08-08
- Decision: **Approve packet** — user reply "Approved" after plan workflow
- Plan workflow: `wfr_116270a6-8143-441c-afc9-b3e84455e7c0` (extraction-milestone-plan succeeded)
- Base: `new-extraction-pipeline` tip `5047b74` (post-M07R-B PR #20)
- Milestone branch authorized: `extract/07rc-candidate-entity-identity`
- Scope authorized: Alembic `r4s5t6u7v8w9` identity columns + index; ORM/SQLite parity; `FieldCandidate` optional identity; VIN extractor identity emission + fingerprint bump; writer population; focused tests/docs per D-M07RC-1..12
- Not authorized: form_number identity (M07R-C2); M07R-D selected_candidate writes; M07R-S; M07R-E/F; M08b; new flags; `new_runtime_authority`; merge to NEP by Worker
- Authority effect: `none` (shadow persistence columns + VIN emission only; Gemini remains authoritative)
- Implementation authorized: **yes**
