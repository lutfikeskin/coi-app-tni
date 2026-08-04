# Prepare M04 document-core shadow execution

This living ExecPlan follows `.agent/PLANS.md` and must be maintained in accordance with that file. Its authority effect is `none`. It records M04 activation governance only; it is not an implementation authorization.

## Purpose / Big Picture

M04 is intended to provide a provider-neutral, native-PDF representation of an already stored source document for comparison with the current Gemini extraction baseline. When a separately approved implementation is complete, operators and evaluators should be able to measure that disabled or shadow-only representation without changing the policy record that users save. This activation plan makes the boundary and its gates explicit before any such execution is authorized.

Gemini remains the authoritative extraction pipeline and rollback path. The activation documentation edit itself adds no runtime behavior, and its authority effect remains `none`. It does not make this branch runtime-clean: commit `84d7eed` already contains unapproved M04-adjacent runtime/configuration artifacts, which remain outside this activation and do not authorize M04 implementation.

## Progress

- [x] (2026-08-04 14:36Z) Confirmed `extract/04-document-core-shadow` is based on `new-extraction-pipeline`, that this M04 plan and an M04 index row were absent, and created this governance-only ExecPlan and its index entry.
- [x] (2026-08-04 14:36Z) Recorded the pre-plan M04-adjacent runtime/configuration artifacts in commit `84d7eed`, their verification limitation, the authority boundary, and the prerequisites for any future implementation packet.
- [ ] M04 runtime implementation is incomplete and blocked. It requires a separately approved implementation packet and the required independent reviews before any shadow execution may be wired or exercised.
- [ ] Future implementation, after authorization, must validate disabled behavior and a deliberately selected shadow-only comparison path without changing canonical saves.

## Surprises & Discoveries

- Observation: before this M04 ExecPlan and approved Planner packet, commit `84d7eed` added unapproved M04-adjacent runtime/configuration artifacts: provider-neutral contracts, an in-memory native-PDF processor, and `DOCUMENT_CORE_MODE` parsing.
  Evidence: `git show --stat 84d7eed` reports changes to `core/document_intelligence_contracts.py`, `core/platform/config.py`, and `modules/extraction/document_core_processor.py`; `core/platform/config.py:resolve_document_core_mode` parses `DOCUMENT_CORE_MODE`; the commit subject is `Add document-core processor and contracts`.

- Observation: the claimed prior verification is not direct coverage for the contracts, configuration, or in-memory processor added by commit `84d7eed`.
  Evidence: M03's ExecPlan records schema-focused migration and extraction-regression evidence, while its closure statement says M03 is schema-only with no writer, reader, provider, OCR, or policy-save path wired. That evidence predates and does not test the three files added by `84d7eed`.

- Observation: neither the existence of commit `84d7eed` nor claimed prior verification retroactively approves runtime work.
  Evidence: the approved scope for this activation is limited to this plan and one `docs/execplans/README.md` index row; it expressly excludes runtime implementation and authority changes.

## Decision Log

- Decision: activate M04 as a blocked, documentation-only ExecPlan with authority effect `none`.
  Rationale: a living plan is required before M04 implementation, while the approved packet explicitly permits only governance documentation at this point.
  Date/Author: 2026-08-04 / Worker.

- Decision: preserve Gemini as the sole authoritative path and describe any future document-core output as disabled or shadow-only comparison data.
  Rationale: M03 was schema-only and the migration rules prohibit a new runtime from becoming authoritative without controlled-promotion approval.
  Date/Author: 2026-08-04 / Worker.

- Decision: do not modify, amend, revert, or rebase commit `84d7eed` in this activation task, and keep M04 implementation blocked despite its existing unapproved artifacts.
  Rationale: the packet requires the pre-plan discrepancy to be recorded, not repaired or treated as authorization for its runtime/configuration artifacts.
  Date/Author: 2026-08-04 / Worker.

## Outcomes & Retrospective

The governance outcome is complete: M04 now has an indexed living ExecPlan that accurately states its blocked state and preserves baseline authority. This activation documentation edit adds no runtime behavior and neither exercises nor promotes the existing artifacts. The branch is not runtime-clean: commit `84d7eed` already contains unapproved M04-adjacent contracts, processor, and `DOCUMENT_CORE_MODE` parsing. Those artifacts are not approved M04 implementation, and M04 runtime implementation remains blocked until the packet and reviews listed below are approved.

## Context and Orientation

The current baseline is the Gemini extraction pipeline. “Authoritative” means output may affect the canonical policy revision or the normal policy-save workflow. “Shadow-only” means a new path may produce a separate comparison result but cannot alter canonical policy values, policy revisions, extracted-field ownership, or saves. “Disabled” means the document-core path is not invoked at all.

M03 is documented in `docs/execplans/insurance_document_intelligence_m03_document_core_schema.md`. It added only additive document-core schema and explicitly did not wire a writer, reader, provider, OCR, or policy-save path. Separately, the current branch contains commit `84d7eed`, which before this plan and approved Planner packet added unapproved M04-adjacent contracts, an in-memory processor, and `DOCUMENT_CORE_MODE` parsing. The activation edit does not alter those artifacts, approve them, or make the branch runtime-clean. They are not an approved M04 execution path, and no verification claim for earlier work is direct coverage for them.

The future bounded target is native PDF parsing into a provider-neutral document representation: page number and dimensions, native text, regions or blocks with normalized geometry and reading order, and text-quality indicators together with processor identity and configuration fingerprint. It must run only after explicit implementation authorization, initially disabled by default and, when deliberately enabled under approved controls, shadow-only. Its outputs must be compared with the Gemini baseline, retain no canonical-save effect, and must not cause automatic OCR, provider escalation, candidate resolution, or policy changes.

This activation does not authorize shadow execution, runtime wiring, persistence, telemetry emission, UI work, schema work, promotion, canonical saves, or feature-flag changes. It does not authorize processing documents, setting `DOCUMENT_CORE_MODE` to `shadow`, provider calls, migrations, or application launch.

## Plan of Work

This completed activation work creates this plan and adds one M04 link to `docs/execplans/README.md`. No code, test, migration, configuration, dependency, UI, runtime, environment, or schema file may be changed.

Before implementation begins, a future Worker must receive a separately approved implementation packet that names the exact allowed files, behavior, tests, flags, rollback, and authority state. That packet must preserve Gemini baseline authority, leave canonical saves unchanged, and make the disabled path work without requiring document-core processing or a new provider.

Before any future document-core execution, the work must have Security Reviewer review because source documents and native PDF parsing may handle sensitive content; Performance and Cost Analyst review because parsing, routing, cache, latency, and cost boundaries must be measured; Documentation Steward review because the architecture and milestone status change; and an independent Reviewer review. If that packet adds persistence or changes persistence scope, it must also have Database Migration Specialist review and use an additive migration rather than modifying a prior migration.

## Concrete Steps

Run these commands only from the repository root after the documentation edit:

    pytest tests/test_documentation_contracts.py -v
    git diff --check
    git diff -- docs/execplans/README.md docs/execplans/insurance_document_intelligence_m04_document_core_shadow.md
    git diff --no-index -- /dev/null docs/execplans/insurance_document_intelligence_m04_document_core_shadow.md || test $? -eq 1
    git status --short

Because a newly created ExecPlan is untracked, ordinary `git diff -- <path>` does not show it. The `git diff --no-index` command inspects that new plan without staging it; Git returns status `1` when it reports the expected difference, and `|| test $? -eq 1` accepts only that expected status. Do not use `git add -N`, stage files, commit, or alter the index for this activation.

Do not run document-core processing, change `DOCUMENT_CORE_MODE`, call a provider, run migrations, or launch the application for this activation. Do not run the broader deterministic suite because the approved packet limits verification to the documentation checks above.

## Validation and Acceptance

Acceptance for this activation is documentary and observable: `git diff --check` has no output; the ordinary scoped diff shows exactly one M04 index row; the no-index diff shows the newly untracked plan; and `git status --short` reports only those two documentation files. The plan must state that Gemini remains authoritative, that authority effect is `none`, that the activation edit adds no runtime behavior, that the branch already has unapproved `84d7eed` artifacts, and that M04 runtime implementation is incomplete and blocked. The focused documentation-contract invocation must be reported accurately rather than claimed as passed when unavailable. A passing repository-wide documentation-contract test is not currently available as acceptance evidence because pre-existing index-contract violations remain outside this activation's scope.

No live/provider, migration, application, shadow-execution, accuracy, latency, or cost check is valid for this activation because no execution is authorized or performed.

Activation validation record (2026-08-04): `pytest tests/test_documentation_contracts.py -v` was unavailable because `pytest` is not installed or on `PATH` (shell exit `127`: `pytest: command not found`). The repository-wide documentation-contract test also has pre-existing index-contract violations outside this activation; M02 records five pre-existing documentation-contract failures, including unindexed historic ExecPlans. Therefore no passing repository-wide documentation-contract result is claimed. `git diff --check` passed with no output. Documentation diff inspection confirmed one new plan and one M04 index row; the new plan must be inspected with `git diff --no-index -- /dev/null docs/execplans/insurance_document_intelligence_m04_document_core_shadow.md || test $? -eq 1` while it remains untracked. `git status --short` listed only `docs/execplans/README.md` and this new plan. The focused test remains unavailable, not passed.

## Idempotence and Recovery

Creating the plan and index row is safe to repeat only after confirming neither already exists; duplicate rows or plans are not permitted. To roll back this activation, remove `docs/execplans/insurance_document_intelligence_m04_document_core_shadow.md` and its single M04 row from `docs/execplans/README.md`, then rerun `git diff --check` and report the focused documentation-contract command as unavailable if `pytest` remains absent. This rollback has no data, schema, feature-flag, provider, or canonical-policy effect.

## Artifacts and Notes

Preflight evidence recorded for this activation:

    branch: extract/04-document-core-shadow
    git merge-base --is-ancestor new-extraction-pipeline HEAD: exit 0
    HEAD: 84d7eed41a248ce23ae59c7b8fd8f2400f2076aa
    before edit: M04 ExecPlan absent; M04 index row absent

The M03 plan's closure evidence is useful only for its schema scope. It must not be presented as passing direct tests for the contracts, configuration, or processor introduced in `84d7eed`.

## Interfaces and Dependencies

No interface is added, modified, invoked, or approved by this activation. The M04-adjacent artifacts introduced by `84d7eed` are recorded solely as a governance discrepancy: `core/document_intelligence_contracts.py`, `core/platform/config.py`, and `modules/extraction/document_core_processor.py`. A future approved packet must independently inspect, specify, and test any interface it intends to exercise.

Gemini remains the dependency behind the authoritative baseline. A future native-PDF adapter must remain provider-neutral at the document-representation boundary and must not replace, bypass, or silently alter that baseline. No persistence dependency is authorized; if later required, its packet must activate the Database Migration Specialist and preserve the tenant-safe M03 schema rules.

## Change Note

2026-08-04: Created this living ExecPlan during the approved M04 governance activation. The change records the pre-plan `84d7eed` discrepancy and deliberately blocks all runtime implementation pending a separate approved packet and required reviews. Recorded the documentation-only validation result: diff checks passed; the focused `pytest` command was unavailable and is explicitly not treated as a pass.

2026-08-04: Revised after final review to distinguish the activation documentation edit from the branch's existing unapproved `84d7eed` runtime/configuration artifacts, to add an unstaged no-index inspection command for the new plan, and to retain the unavailable focused test and pre-existing repository-wide documentation-contract index violations as blockers to a passing test claim. Validation for this repair found `pytest` unavailable, while `git diff --check` and `git diff --check --no-index -- /dev/null docs/execplans/insurance_document_intelligence_m04_document_core_shadow.md` produced no whitespace errors.
