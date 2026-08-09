# ExecPlans

Living execution plans follow [`.agent/PLANS.md`](../../.agent/PLANS.md). Keep each plan's `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` current. New living plans belong directly in this directory; archive superseded program plans under [`historical/`](historical/).

**NEP integration/milestone merge status:** [`../architecture/nep_status_ledger.md`](../architecture/nep_status_ledger.md) is the sole documentation authority. ExecPlans record implementation history and do not independently establish a merge.

Frozen historical snapshot: 2026-08-09 at c7de828. Parenthetical merge labels are frozen historical inventory as of 2026-08-09 at c7de828. Current status only: [NEP milestone status ledger](../architecture/nep_status_ledger.md).

**NEP vs M00 staples:** [`../architecture/insurance_document_intelligence_nep_deviation_record.md`](../architecture/insurance_document_intelligence_nep_deviation_record.md).

## Historical / governance (not living implementation authority)

| Plan | Purpose |
|---|---|
| [`insurance_document_intelligence_m00_governance.md`](insurance_document_intelligence_m00_governance.md) | Accepted M00 governance ExecPlan (restored staple; do not reopen as implementation). |
| [`historical/new_extraction_pipeline_execplan.md`](historical/new_extraction_pipeline_execplan.md) | Superseded monolithic program ExecPlan (pdf-inspector-era); audit only. |

## Active plans

| Plan | Purpose |
|---|---|
| [`insurance_document_intelligence_scalar_field_registry_refactor.md`](insurance_document_intelligence_scalar_field_registry_refactor.md) | **MERGED** behavior-preserving typed registry for nine scalar shadow/persistence/plan entries through GitHub PR #28 at integration commit `dca4e8c`; M07R-F remains deferred and no authority change occurred. |
| [`insurance_document_intelligence_m03_document_core_schema.md`](insurance_document_intelligence_m03_document_core_schema.md) | Add tenant-safe document-core metadata tables without runtime wiring. |
| [`insurance_document_intelligence_m04_document_core_shadow.md`](insurance_document_intelligence_m04_document_core_shadow.md) | Observe a disabled-by-default, post-baseline document-core representation without changing baseline authority. |
| [`insurance_document_intelligence_m05_candidate_evidence_schema.md`](insurance_document_intelligence_m05_candidate_evidence_schema.md) | Add candidate/evidence tables and nullable resolved-field metadata without runtime wiring. |
| [`insurance_document_intelligence_m06_policy_number_walking_skeleton.md`](insurance_document_intelligence_m06_policy_number_walking_skeleton.md) | Prove the candidate architecture in memory for policy number with shadow telemetry only. |
| [`insurance_document_intelligence_m06b_document_core_persistence.md`](insurance_document_intelligence_m06b_document_core_persistence.md) | Persist geometry-only document-core rows at save time behind a disabled-by-default shadow flag. |
| [`insurance_document_intelligence_m06c_candidate_evidence_persistence.md`](insurance_document_intelligence_m06c_candidate_evidence_persistence.md) | Persist policy.policy_number candidates and region-linked evidence at save time behind a disabled-by-default shadow flag. |
| [`insurance_document_intelligence_docs_architecture_roadmap_restore.md`](insurance_document_intelligence_docs_architecture_roadmap_restore.md) | Restore architecture roadmap + diagram assets and fix AGENTS.md dangling pointer. |
| [`insurance_document_intelligence_m07a_effective_date_shadow.md`](insurance_document_intelligence_m07a_effective_date_shadow.md) | Prove policy.effective_date in-memory shadow telemetry beside policy_number. |
| [`insurance_document_intelligence_m07b_effective_date_persistence.md`](insurance_document_intelligence_m07b_effective_date_persistence.md) | Persist effective-date candidates and evidence at save time via the generalized M06c writer. |
| [`insurance_document_intelligence_m07c_expiration_date_shadow.md`](insurance_document_intelligence_m07c_expiration_date_shadow.md) | Prove policy.expiration_date in-memory shadow telemetry beside policy_number and effective_date. |
| [`insurance_document_intelligence_m07d_expiration_date_persistence.md`](insurance_document_intelligence_m07d_expiration_date_persistence.md) | Persist expiration-date candidates and evidence at save time (merged to NEP `66b4b0a`). |
| [`insurance_document_intelligence_m07e_insured_name_shadow.md`](insurance_document_intelligence_m07e_insured_name_shadow.md) | In-memory `policy.insured_name` shadow telemetry (merged to NEP). |
| [`insurance_document_intelligence_m07f_insured_name_persistence.md`](insurance_document_intelligence_m07f_insured_name_persistence.md) | Persist insured-name candidates/evidence at save time (merged to NEP). |
| [`insurance_document_intelligence_m07g_carrier_name_shadow.md`](insurance_document_intelligence_m07g_carrier_name_shadow.md) | In-memory `policy.carrier_name` shadow telemetry (merged to NEP). |
| [`insurance_document_intelligence_m07h_carrier_name_persistence.md`](insurance_document_intelligence_m07h_carrier_name_persistence.md) | Persist carrier-name candidates/evidence at save time (merged to NEP). |
| [`insurance_document_intelligence_m07i_underwriter_name_shadow.md`](insurance_document_intelligence_m07i_underwriter_name_shadow.md) | In-memory `policy.underwriter_name` shadow telemetry (merged to NEP `6557d8e`). |
| [`insurance_document_intelligence_m07j_underwriter_name_persistence.md`](insurance_document_intelligence_m07j_underwriter_name_persistence.md) | Persist underwriter-name candidates/evidence at save time (merged to NEP `c44ecd8`). |
| [`insurance_document_intelligence_m07k_naic_shadow.md`](insurance_document_intelligence_m07k_naic_shadow.md) | In-memory `policy.naic_number` shadow telemetry (merged to NEP `aa4a19a`). |
| [`insurance_document_intelligence_m07l_naic_number_persistence.md`](insurance_document_intelligence_m07l_naic_number_persistence.md) | Persist naic_number candidates/evidence at save time (merged to NEP `f888765`). |
| [`insurance_document_intelligence_m07m_form_number_shadow.md`](insurance_document_intelligence_m07m_form_number_shadow.md) | In-memory `endorsement.endorsement_form_number` shadow telemetry (merged to NEP). |
| [`insurance_document_intelligence_m07n_form_number_persistence.md`](insurance_document_intelligence_m07n_form_number_persistence.md) | Persist endorsement_form_number candidates/evidence at save time (merged to NEP). |
| [`insurance_document_intelligence_m07o_vin_shadow.md`](insurance_document_intelligence_m07o_vin_shadow.md) | In-memory `vehicles[].vin` shadow telemetry (merged to NEP). |
| [`insurance_document_intelligence_m07p_vin_persistence.md`](insurance_document_intelligence_m07p_vin_persistence.md) | Persist vehicles[].vin candidates/evidence at save time (merged to NEP; **M07 scalars complete**). |
| [`insurance_document_intelligence_m08a_extraction_plan_shadow.md`](insurance_document_intelligence_m08a_extraction_plan_shadow.md) | M08a shared parse + in-memory ExtractionPlan shadow (merged to NEP). |
| [`insurance_document_intelligence_m07ra_cardinality_vin_form_resolution.md`](insurance_document_intelligence_m07ra_cardinality_vin_form_resolution.md) | M07R-A cardinality-aware VIN/form resolution (merged to NEP via PR #19). |
| [`insurance_document_intelligence_m07rb_immutable_representation_history.md`](insurance_document_intelligence_m07rb_immutable_representation_history.md) | M07R-B immutable representation history (merged to NEP via PR #20). |
| [`insurance_document_intelligence_m07rc_candidate_entity_identity.md`](insurance_document_intelligence_m07rc_candidate_entity_identity.md) | M07R-C candidate entity identity + VIN wiring — **MERGED** to NEP (PR #21). |
| [`insurance_document_intelligence_m07rd_selected_candidate_composite_fk.md`](insurance_document_intelligence_m07rd_selected_candidate_composite_fk.md) | M07R-D schema-only tenant/document integrity for the reserved selected-candidate link — **MERGED** to NEP through GitHub PR #24 at integration commit `c9db5d1`. |
| [`insurance_document_intelligence_m07re_component_telemetry.md`](insurance_document_intelligence_m07re_component_telemetry.md) | M07R-E component timing and value-free telemetry linkage for shadow save-time persistence — **MERGED** through GitHub PR #25 at integration commit `c5f1fc5`; no schema or authority change. M07R-F remains deferred. |
| [`insurance_document_intelligence_m01_evaluation_baseline.md`](insurance_document_intelligence_m01_evaluation_baseline.md) | M01 evaluation corpus / holdouts / live baselines (PROPOSED; promotion measurement gate). |
| [`extraction_enterprise_hardening.md`](extraction_enterprise_hardening.md) | Strengthen extraction provenance, review, evaluation, and product extension boundaries. |
| [`htmx_jinja_migration.md`](htmx_jinja_migration.md) | Migrate workflows from Streamlit to FastAPI/Jinja/HTMX one production-safe cutover at a time. |
| [`streamlit_parity_web_workflows_2026-07.md`](streamlit_parity_web_workflows_2026-07.md) | Finish hardening and record parity/cutover evidence after the Wave 3–4 web baseline. |
| [`customer_servicing_identity_application_lifecycle.md`](customer_servicing_identity_application_lifecycle.md) | Preserve servicing-customer identity for commercial policies and accept Application documents as bound policies. |
| [`document_identity_account_assignment.md`](document_identity_account_assignment.md) | Organize named-insured accounts and servicing customers from extracted-document facts without name-based identity claims. |
| [`postgres_htmx_local_beta.md`](postgres_htmx_local_beta.md) | Bootstrap PostgreSQL safely, convert one authoritative legacy backup, and run the HTMX application as a local beta. |
| [`insurance_document_intelligence_m02_provider_neutral_contracts.md`](insurance_document_intelligence_m02_provider_neutral_contracts.md) | M02 provider-neutral contracts and an unused Gemini baseline adapter. |
| [`insurance_document_intelligence_nep_cleanup_and_replan.md`](insurance_document_intelligence_nep_cleanup_and_replan.md) | NEP Phase-1 / M02 leftover cleanup — **COMPLETE** (Packets 1–4 + alignment closeout). See [`../architecture/nep_architecture_alignment.md`](../architecture/nep_architecture_alignment.md). |
| [`optimize_project_subagent_orchestration.md`](optimize_project_subagent_orchestration.md) | Optimize the five-role workflow for Prime Agent with one writer, evidence-forward handoffs, one full-suite owner, and bounded remediation. |

Current NEP merge status is routed to the [status ledger](../architecture/nep_status_ledger.md). Current architecture and policy remain in the root guides and authoritative documentation. Target schema design: [`../database/README.md`](../database/README.md).
