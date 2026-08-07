# Establish the M00 document-intelligence governance baseline

> **Restored staple (2026-08-07).** Accepted M00 governance ExecPlan restored from `extract/00-governance`.
> Do **not** reopen M00 as an implementation milestone. Living implementation records are per-milestone ExecPlans on NEP; see [`../architecture/insurance_document_intelligence_nep_deviation_record.md`](../architecture/insurance_document_intelligence_nep_deviation_record.md).

This ExecPlan is a living document. It must remain self-contained and follow `.agent/PLANS.md`. The reader should need only this file, the repository, and the explicitly named checked-in sources to complete M00. M00 is documentation and governance work; it must not change runtime behavior.

## Purpose / Big Picture

M00 gives the migration a durable source hierarchy and a controlled path from the current one-shot Gemini extractor to an evidence-backed insurance document intelligence control plane. After M00, a new contributor can find the canonical architecture roadmap and target database design, distinguish those proposed sources from current code and Alembic truth, follow the M00–M11 dependency map, and know exactly when a Worker, reviewer, specialist, or release manager may act. The existing Gemini path remains the sole authoritative extraction path and rollback option.

The observable result is a documentation-only branch containing an ADR accepted only for bounded M00 governance, a program roadmap, a self-contained M00 ExecPlan, reconciled navigation and instructions, and validated links and dispatch rules. No application code, ORM, migration, provider, test, policy save, feature flag, or authority behavior changes.

## Approval Evidence and Plan Identity

The Plannotator-submitted artifact was this M00 ExecPlan at the repository path `docs/execplans/insurance_document_intelligence_m00_governance.md`. The user/operator performed the interactive approval. The exact event result was `{"approved":true,"savedPath":"/Users/lutfikeskin/.plannotator/plans/establish-the-m00-document-int-2026-08-01-approved.md","agentSwitch":"build"}` on `2026-08-01`. Decision owner: requesting repository operator (user-confirmed in this session). The event supplied no separate identity field or approval identifier; filesystem ownership is not used as decision ownership.

The event's `savedPath` points to an external archive. The event result, not the archive file, is the approval evidence. The observed SHA-256 of that archived file is `bb15d2cac8d103de5aa613c1d2a6212f68929f4701f4ca9891a45c0af0dc9689`; the hash identifies the archive but does not prove approval. The repository ExecPlan was later edited as a living plan after approval to record independent findings, blockers, and these documentation fixes. Those later edits do not change which artifact was submitted or what the event approved.

## M00 Scope Boundary

This list is exhaustive for M00. A path is allowed only when it appears below exactly; there is no glob expansion, directory-wide allowance, substitute path, or permission to stage a parent directory.

Allowed M00 paths:

- `AGENTS.md`
- `CLAUDE.md`
- `.agent/PLANS.md`
- `docs/README.md`
- `docs/ARCHITECTURE.md`
- `docs/EXTRACTION.md`
- `docs/DATABASE.md`
- `docs/ROADMAP.md`
- `docs/DEVELOPMENT.md`
- `docs/execplans/README.md`
- `docs/architecture/README.md`
- `docs/architecture/insurance_document_intelligence_architecture_roadmap.md`
- `docs/architecture/insurance_document_intelligence_program_roadmap.md`
- `docs/architecture/decisions/README.md`
- `docs/architecture/decisions/ADR-0001-insurance-document-intelligence-control-plane.md`
- `docs/execplans/insurance_document_intelligence_m00_governance.md`
- `docs/database/README.md`
- `docs/database/coi_platform_core_31_tables.sql`
- `docs/architecture/assets/current-vs-target.png`
- `docs/architecture/assets/gated-roadmap.png`
- `docs/architecture/assets/target-runtime-architecture.png`

Protected paths include the following six pre-existing deleted paths and the protected root duplicate. They must never be edited, overwritten, restored, renamed, deleted, staged, or canonicalized:

- `docs/db-report.md`
- `docs/handoffs/document_identity_account_assignment_handoff_2026-07-28.md`
- `docs/handoffs/document_identity_account_assignment_handoff_latest.md`
- `docs/handoffs/postgres_htmx_local_beta_handoff_latest.md`
- `docs/superpowers/plans/2026-07-23-human-first-documentation-consolidation.md`
- `docs/superpowers/specs/2026-07-23-human-first-documentation-design.md`
- `insurance_document_intelligence_architecture_roadmap.md`

Every other pre-existing dirty or untracked path outside the allowed list is also protected. The initial dirty-tree snapshot and the later status comparison are external/narrative evidence; because the initial snapshot cannot be independently reproduced after the first Worker write, this temporal limitation remains a blocker and no protected path may be touched to repair it.

## Progress

- [x] (2026-08-01) Confirmed branch `extract/00-governance` is based on the local `origin/new-extraction-pipeline` at `724cbdc8196dbcc68bdcc50f3ed3184780b0857c`.
- [x] (2026-08-01) Confirmed the canonical roadmap and SQL exist at their required paths; recorded roadmap hash `a76c9249954dd59ca22fb1c3257129303a4f4c5511197cd9c08bf9cb11f5f7a4` and SQL hash `9847e7143ec8a39d0f0cec8b71bfb0c5106acf3cf68d71c5cf20887b4a830e6a`.
- [x] (2026-08-01) Confirmed the SQL contains 31 `CREATE TABLE` statements and is target design, not current ORM/Alembic truth.
- [x] (2026-08-01) Completed read-only Scout reconnaissance `M00-scout-002` and Planner packet `M00-planner-002`.
- [x] (2026-08-01) The user/operator interactively approved the submitted M00 ExecPlan; the exact event, saved path, date, and the owner statement “Decision owner: requesting repository operator (user-confirmed in this session).” are recorded in `Approval Evidence and Plan Identity` above. The event supplied no separate identity field or approval ID. The repository plan is the submitted artifact; later edits are post-approval living-plan updates.
- [x] (2026-08-01) Preserved matching current/backup hashes for the canonical roadmap, SQL, and three assets. The exact post-hoc PNG copy is recorded as evidence below, but independent review could not prove that the PNG backups existed before the first Worker write.
- [x] (2026-08-01) Created the ADR, source/navigation updates, program-map status, and instruction reconciliations through this documentation-only Worker. ADR acceptance is limited to bounded M00 governance.
- [x] (2026-08-01) Completed read-only link, wrapper, required-content, hash, scope, staged-path, and forbidden-surface checks; the link/content/hash/scope checks passed.
- [x] (2026-08-01) Recorded the independent Test Engineer results: focused documentation tests `3 passed, 7 failed, 1 warning`; deterministic suite `1010 passed, 17 failed, 14 skipped, 5099 warnings`; E2E diagnostic `32 passed, 10 failed, 32 warnings`; non-E2E rerun `978 passed, 7 failed, 14 skipped, 5068 warnings`. All failing commands exited 1; protected `CLAUDE.md` failures and unrelated E2E failures remain blockers.
- [x] (2026-08-01) Recorded independent Reviewer findings as `CHANGES_REQUIRED`/`BLOCKED`; the retired Documentation Steward report remains historical evidence only.
- [x] (2026-08-03) The repository owner directed retirement of unavailable custom roles and explicitly delegated this bounded, read-only M00 closure disposition to the main session. `AGENTS.md` and `CLAUDE.md` now use the available Scout, Planner, Worker, Test Engineer, and Reviewer workflow; no Worker handoff is required for this read-only disposition.
- [ ] M00 is currently `CHANGES_REQUIRED`/`BLOCKED` after failed focused/deterministic gates and unresolved independent Reviewer findings; do not mark it `APPROVED`/`INTEGRATION_READY`, authorize M01, or promote runtime behavior.

## Surprises & Discoveries

- Observation: The required architecture roadmap is marked “Proposed” while its internal AD-01–AD-15 table says “Accepted.”
  Evidence: `docs/architecture/insurance_document_intelligence_architecture_roadmap.md` document control and decision log. M00 must clarify status through the ADR and program map without rewriting the canonical source bytes.

- Observation: The repository began with pre-existing deletions and untracked architecture/database sources.
  Evidence: the initial `git status --short` included deleted `CLAUDE.md`, handoff/superpowers files, untracked `docs/architecture/`, untracked `docs/database/`, and the root roadmap duplicate. These paths must not be cleaned, restored, staged, or overwritten except for the explicitly approved canonical paths.

- Observation: The current ORM and Alembic state is not the 31-table SQL target.
  Evidence: current ORM declarations are in `core/database.py`, current migration head is `n0o1p2q3r4s5`, and the target SQL uses a different tenant-safe design. M00 documents the distinction and does not reconcile schemas.

## Decision Log

- Decision: Use `docs/architecture/insurance_document_intelligence_architecture_roadmap.md` as the sole canonical architecture source and `docs/database/coi_platform_core_31_tables.sql` as the canonical target-schema source.
  Rationale: These are the exact paths required by the kickoff prompt. The root roadmap duplicate remains noncanonical and untouched.
  Date/Author: 2026-08-01 / M00 Orchestrator, based on Scout evidence.

- Decision: Keep `GeminiExtractionPipeline` authoritative and set M00 authority effect to `none`.
  Rationale: Governance work must preserve production behavior and rollback while later milestones run disabled, shadow-only, or review-suggestion-only.
  Date/Author: 2026-08-01 / M00 Orchestrator.

- Decision: Establish `docs/architecture/decisions/` for ADRs and use `ADR-0001-insurance-document-intelligence-control-plane.md` for this decision.
  Rationale: No existing ADR convention was found; this explicit, numbered location is navigable and avoids embedding architectural authority in the target roadmap.
  Date/Author: 2026-08-01 / M00 Orchestrator; accepted through the approval evidence recorded below.

- Decision: Use `docs/architecture/insurance_document_intelligence_program_roadmap.md` for program sequencing and `docs/execplans/insurance_document_intelligence_mNN_<short-name>.md` for just-in-time milestone detail.
  Rationale: The program map must not freeze speculative implementation detail; each later plan must incorporate observed evidence from its predecessor.
  Date/Author: 2026-08-01 / M00 Planner.

- Decision: Prefer `extracted_fields` as the future resolved-field record and defer the final execution-run naming decision.
  Rationale: This preserves the current recommendation without creating competing final-value ownership or making an unapproved schema decision in M00.
  Date/Author: 2026-08-01 / M00 Planner; implementation decision deferred to a later approved schema packet.

- Decision: Define logical authority states as `disabled`, `shadow`, `review_suggestion`, and `authoritative`; do not implement setting names in M00.
  Rationale: The terms separate execution, human action, and canonical authority while preserving provider and configuration independence.
  Date/Author: 2026-08-01 / M00 Planner.

- Decision: Plannotator approval is a gate, not a documentation claim.
  Rationale: A Worker must not treat a draft packet or draft ADR as approved. The event result records approval of the submitted repository ExecPlan; it does not make later milestones or runtime behavior authoritative.
  Date/Author: 2026-08-01 / M00 governance record.

- Decision: Record the real interactive approval with the user-confirmed decision owner, without inventing a personal name, identity, or identifier.
  Rationale: The user/operator performed the interactive approval. The exact result was `{"approved":true,"savedPath":"/Users/lutfikeskin/.plannotator/plans/establish-the-m00-document-int-2026-08-01-approved.md","agentSwitch":"build"}` on `2026-08-01`. Decision owner: requesting repository operator (user-confirmed in this session). The event supplied no separate identity field or approval ID. Filesystem ownership is not decision ownership. The event result is evidence; the archive file is not proof by itself.
  Date/Author: 2026-08-01 / user/operator event, recorded in the M00 living plan.

- Decision: Treat this repository ExecPlan as the Plannotator-submitted artifact and later edits as post-approval living-plan updates.
  Rationale: The event approved `docs/execplans/insurance_document_intelligence_m00_governance.md`; its external `savedPath` identifies an archive of the plan, not a separately durable `/tmp` task packet or a substitute decision record.
  Date/Author: 2026-08-01 / M00 governance record.

- Decision: Keep the prior `IMPLEMENTED` wording as historical Worker-authoring state only and set the current milestone state to `CHANGES_REQUIRED`/`BLOCKED`.
  Rationale: The focused gate failed (`3 passed, 7 failed, 1 warning`), the deterministic gate failed (`1010 passed, 17 failed, 14 skipped, 5099 warnings`), and the independent Reviewer gate remains unresolved. Approval of governance scope does not close verification or authorize M01.
  Date/Author: 2026-08-01 / M00 review-fix record.

- Decision: Retire unavailable Documentation Steward, Integration and Release Manager, and specialist custom-role dispatches. Use the available Scout, Planner, Worker, Test Engineer, and Reviewer roles; require owner-designated independent or external specialist evidence where needed. The owner delegated the bounded, read-only M00 closure disposition to the main session.
  Rationale: The referenced role files are absent, so the previous workflow could not be executed. This governance alignment preserves independent-review and specialist-evidence gates without claiming unavailable agents ran.
  Date/Author: 2026-08-03 / repository owner direction, recorded by the Orchestrator.

## Outcomes & Retrospective

M00 governance artifacts are authored, and the user/operator approval event for the submitted repository ExecPlan is recorded above. The exact `savedPath` archive is evidence metadata only; it does not itself prove approval. Decision owner: requesting repository operator (user-confirmed in this session). The event supplied no separate identity field or approval ID. The independent Test Engineer rerun supersedes the Worker’s prior `1009 passed, 18 failed` deterministic count with `1010 passed, 17 failed, 14 skipped, 5099 warnings`; the E2E diagnostic separately recorded `32 passed, 10 failed, 32 warnings`, while one earlier E2E count varied.

Current M00 state is `CHANGES_REQUIRED`/`BLOCKED`, not `IMPLEMENTED`, `APPROVED`, or `INTEGRATION_READY`: the focused documentation and deterministic gates failed and independent Reviewer findings remain unresolved. The retired Documentation Steward report is historical evidence, not a required gate. The governance scope itself is approved, but that approval has authority effect `none`, does not authorize M01, and does not change the Gemini baseline, canonical saves, runtime, schema, tests, or protected paths.

The canonical roadmap, SQL, and asset current/backup hashes match. The exact post-hoc PNG copy and matching hashes are retained as rollback evidence, but independent review could not prove the PNG backups existed before the first Worker write; that temporal gap remains a rollback-evidence blocker. Likewise, the initial dirty-tree snapshot is narrative/external evidence and is not independently reproducible after the fact. Protected `CLAUDE.md` failures, unrelated E2E failures, and the missing temporal evidence remain blockers; broad out-of-scope broken links remain deferred. No runtime or test fix is in scope.

When M00 closes, append exact command outcomes, review findings, the owner-delegated main-session integration disposition, and remaining risks here. Until then, leave the Gemini baseline unchanged, report the blockers, and do not begin M01 automatically.

## Context and Orientation

The repository is `lutfikeskin/coi-app-tni`. The integration branch is `new-extraction-pipeline`; this milestone branch is `extract/00-governance`, based on the integration branch at commit `724cbdc`. The current extraction entry point is `GeminiExtractionPipeline` in `modules/extraction/pipeline.py`, with one-shot dispatch in `modules/extraction/extraction_invoke.py` and provider transport in `modules/extraction/gemini_transport.py`. Current review and save boundaries are application services under `core/application/`, including extraction jobs, provenance, review, and policy persistence. Current ORM definitions are in `core/database.py`; the current Alembic head is `n0o1p2q3r4s5`.

The architecture roadmap is a large proposed target-state document. The 31-table SQL is a target PostgreSQL design. Neither proves implementation. The current extraction hardening ExecPlan at `docs/execplans/extraction_enterprise_hardening.md` records baseline/evaluation work and must be reconciled with, but not confused with, this new migration program.

The pre-existing dirty tree includes deletions of `CLAUDE.md`, `docs/db-report.md`, three handoff files, and two superpowers files, plus untracked architecture/database content and a duplicate root roadmap. M00 must preserve that state. The canonical roadmap and SQL may be explicitly tracked as M00 source artifacts; the root duplicate remains untouched and noncanonical.

## Plan of Work

First, preserve a pre-write status snapshot and source checksums. Confirm that the branch is still based on the integration branch and that no protected dirty path changed. Confirm the roadmap and SQL checksums and the 31-table count before any documentation authoring.

Next, record the exact source hierarchy and current-versus-target vocabulary in the ADR and navigation documents. The ADR will decide ownership of the insurance orchestration, evidence, ontology, resolution, evaluation, review, adapter boundaries, incremental migration, PostgreSQL target, Gemini rollback, and promotion restrictions. It will label the target SQL as design-only and leave execution-run naming and final setting names open where evidence is insufficient.

Then, complete the program roadmap with the M00–M11 dependency graph, bounded outcomes, inputs/outputs, database slices, future logical controls, authority effect, specialist triggers, evaluation/security/performance/operator/rollback gates, and the just-in-time plan lifecycle. It must not contain speculative file-by-file implementation instructions for M01–M11.

Reconcile only the explicitly allowed instruction and navigation files. Make the dispatch order unambiguous: Scout, Planner, Plannotator approval, Worker, Test Engineer, Reviewer, required independent specialist evidence, and owner-delegated main-session integration disposition. Do not rely on deleted `.agent` role files or `.pi` wrappers.

Finally, record validation evidence. A documentation-only Worker may write only after Plannotator approval; the repository owner explicitly delegated the bounded read-only M00 closure disposition to the main session. Record independent Reviewer evidence and the main-session disposition before any merge-readiness decision. Do not run M01.

## Milestones

The first planning milestone is approval and source protection: the exact source paths, branch, dirty-state boundary, and packet receive explicit approval. The second is documentation authoring: ADR, program map, M00 plan, indexes, and role/dispatch conventions become internally consistent without changing runtime claims. The third is validation and closure: hashes, links, allowed paths, tests, authority, rollback, and independent reviews are recorded. Each is independently verifiable; failure stops the milestone.

## Concrete Steps

Run all commands from `/Users/lutfikeskin/Documents/GitHub/coi-app-tni`.

1. Capture the branch and dirty baseline:

       git branch --show-current
       git rev-parse HEAD
       git rev-parse origin/new-extraction-pipeline
       git merge-base --is-ancestor origin/new-extraction-pipeline HEAD
       git status --short --branch
       git diff --name-status
       git ls-files --others --exclude-standard

   Expected result: branch `extract/00-governance`, the merge-base command exits zero, and the pre-existing deletions/untracked paths are unchanged.

2. Verify the canonical sources without executing SQL:

       test -f docs/architecture/insurance_document_intelligence_architecture_roadmap.md
       test -f docs/database/coi_platform_core_31_tables.sql
       shasum -a 256 docs/architecture/insurance_document_intelligence_architecture_roadmap.md docs/database/coi_platform_core_31_tables.sql
       test "$(grep -Ec '^CREATE TABLE ' docs/database/coi_platform_core_31_tables.sql)" -eq 31

   Expected hashes are `a76c9249954dd59ca22fb1c3257129303a4f4c5511197cd9c08bf9cb11f5f7a4` and `9847e7143ec8a39d0f0cec8b71bfb0c5106acf3cf68d71c5cf20887b4a830e6a`.

3. After the recorded Plannotator approval, create only the explicitly allowed governance files. Preserve the two canonical sources and their three image dependencies byte-for-byte; they remain unstaged in this Worker session. Do not use `git add .`, `git add -A`, `git clean`, `git reset --hard`, broad restore, or commands that touch the root duplicate or protected deletions.

4. Validate local Markdown links and dispatch references with a read-only Python invocation. The validator must check Markdown links in the changed governance documents and the named indexes, reject missing local targets, reject links to the root duplicate as canonical, require the ADR/ExecPlan/roadmap paths, and verify that the documented workflow names only available roles. Do not add a validation script or test file.

5. Run `pytest tests/test_documentation_contracts.py -v` and `pytest tests/ -v --ignore=tests/test_accuracy.py`. Record exact pass/fail/skip/error counts. If a failure is caused by the protected pre-existing `CLAUDE.md` deletion, report it as a blocker and do not restore that file.

6. Review explicit staged paths and forbidden surfaces:

       git diff --cached --name-status
       git diff --cached --check
       git diff --cached --name-only -- core modules web alembic tests .pi
       git status --short

   The forbidden-surface command must produce no output for M00. Compare protected paths with the pre-write snapshot.

7. Update this ExecPlan's Progress, Decision Log, Validation, Rollback, Outcomes, and revision note with exact results. Then record independent Reviewer evidence and the owner-delegated main-session integration disposition. The final state is `APPROVED`/`INTEGRATION_READY` only if no blocker/high finding remains.

## Validation and Acceptance

M00 is accepted only if the exact canonical roadmap and SQL paths are tracked or explicitly accepted as source inputs with their checksums intact; the SQL still has 31 tables; the root duplicate is untouched and noncanonical; the ADR, program roadmap, and ExecPlan are cross-linked; every relative link and dispatch path resolves; and the allowed-file diff contains no runtime, ORM, migration, provider, persistence, test, UI, configuration, or authority change.

Acceptance also requires a real Plannotator approval reference for the exact packet and ADR decision, the current Gemini baseline to remain authoritative, authority effect `none`, canonical save behavior to remain unchanged, focused and deterministic test outcomes to be recorded, and the independent Reviewer plus owner-delegated integration disposition to have no unresolved blocker/high finding. M00 approval does not approve M01 and does not authorize runtime work.

The following are explicitly skipped or not applicable: live Gemini/provider calls, private-holdout accuracy, `tests/test_accuracy.py`, PostgreSQL bootstrap, migration upgrade/downgrade, browser workflow, OCR/layout benchmarks, performance/cost benchmarks, security workflow testing, and application startup. These must be reported as skipped with reasons, never as passed.

## Validation

Validation evidence must include the branch/base commands, source hashes, all three asset hashes, table count, initial and final protected dirty-state comparison, `git diff --check`, the local-link/dispatch validator output, focused documentation test counts, deterministic suite counts, and staged-path review. It must explicitly confirm that no tests, runtime files, ORM models, migrations, or settings were changed. `CLAUDE.md` may be changed only under explicit repository-owner governance direction; a documentation-contract failure caused by another protected path is a blocker/risk to report rather than a reason to broaden scope. The initial dirty-tree snapshot is narrative/external evidence rather than an independently reproducible artifact after the first Worker write; record that limitation instead of claiming temporal proof.

The source hierarchy is valid only when the roadmap links to the exact canonical architecture path, the database navigation links to the exact SQL path, no governance document calls target SQL current schema, and no document calls target runtime implemented. The authority check is valid only when current docs/code still identify Gemini and the existing review/save path as baseline and rollback.

Validation recorded on 2026-08-01: the independent M00-scoped Markdown/path/wrapper validator checked 26 allowed Markdown files, 123 local links, 11 `.pi/agents/*.md` wrappers, and required canonical paths with zero errors. A broader repository Markdown scan found two pre-existing broken-link occurrences in `docs/execplans/htmx_jinja_migration.md` targeting `completed/customer_identity_web_writes.md`; those out-of-scope links remain deferred. `git branch --show-current`, ancestry, and `git diff --check` returned exit 0; canonical roadmap, SQL, and three asset hashes remained the recorded values, and SQL count remained 31. The required plain `pytest` executable was unavailable (exit 127); the independent Test Engineer used `.venv/bin/pytest` for the required checks. Focused documentation validation, `.venv/bin/pytest tests/test_documentation_contracts.py -v`, returned exit 1 with 3 passed, 7 failed, and 1 warning; all seven failures were the protected missing `CLAUDE.md`. The independent deterministic rerun, `.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py`, returned exit 1 with 1010 passed, 17 failed, 14 skipped, and 5099 warnings: seven protected missing-`CLAUDE.md` documentation failures plus ten unrelated E2E failures. The diagnostic E2E command, `.venv/bin/pytest tests/e2e -q --tb=short`, returned exit 1 with 32 passed, 10 failed, and 32 warnings; the failures were unrelated existing E2E CSP/selector/heading issues, and one E2E count varied across runs. The independently reported non-E2E rerun, `.venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e`, returned exit 1 with 978 passed, 7 failed, 14 skipped, and 5068 warnings; all seven failures were the same protected missing `CLAUDE.md` failures. The independent deterministic result supersedes the Worker’s prior 1009 passed/18 failed count. The required-content assertion also returned exit 0. A post-hoc path-scoped copy of the three PNGs was made outside the repository with this exact command. It produced matching current/backup hashes, but independent review could not prove that those backups existed before the first Worker write, so it does not satisfy the required pre-write timing evidence:

```text
mkdir -p /tmp/m00-prewrite-backup-20260801/docs/architecture/assets && cp -p -- docs/architecture/assets/current-vs-target.png docs/architecture/assets/gated-roadmap.png docs/architecture/assets/target-runtime-architecture.png /tmp/m00-prewrite-backup-20260801/docs/architecture/assets/
```

Exact hash verification command:

```text
shasum -a 256 docs/architecture/assets/current-vs-target.png docs/architecture/assets/gated-roadmap.png docs/architecture/assets/target-runtime-architecture.png /tmp/m00-prewrite-backup-20260801/docs/architecture/assets/current-vs-target.png /tmp/m00-prewrite-backup-20260801/docs/architecture/assets/gated-roadmap.png /tmp/m00-prewrite-backup-20260801/docs/architecture/assets/target-runtime-architecture.png
```

The repository and backup PNG hashes match exactly: `current-vs-target.png` = `2cdc2971e834c7ae845bdc7970a0f181899b0024e63be8ee6f3a69292948f290`; `gated-roadmap.png` = `bad5fbb51c11e7b5f532e0b5d343d86c0c71e35f293ac542e39ea22019b2171f`; `target-runtime-architecture.png` = `5fc10021f4e5df6fb364339842f4b44c6433ecd5b2f471de10b7cc3719ccb28e`. The existing roadmap/SQL backup hashes remain `a76c9249954dd59ca22fb1c3257129303a4f4c5511197cd9c08bf9cb11f5f7a4` and `9847e7143ec8a39d0f0cec8b71bfb0c5106acf3cf68d71c5cf20887b4a830e6a`, respectively. No staged paths exist, staged diff checks are clean, and the forbidden implementation-surface diff is empty. The former `.pi` wrappers are retired and are not a current validation target. Because required gates fail, M00 is `CHANGES_REQUIRED`/`BLOCKED`; no runtime or test fix is in scope. The matching roadmap, SQL, and asset hashes establish byte identity only; they do not repair the unproven backup timing or initial dirty-tree timing.

## Review Findings

The independent Reviewer reported `REV-001` (BLOCKER: focused and deterministic gates fail), `REV-002` (BLOCKER: prior approval wording did not identify the exact submitted artifact and supplied no decision-owner evidence), `REV-003` (HIGH: the plan was not self-contained and rollback commands were not executable), `REV-004` (MEDIUM: program status was stale), `REV-005` (MEDIUM: the canonical roadmap `Proposed` header conflicted with embedded source labels), and `REV-006` (MEDIUM: lifecycle/authority wording required reconciliation). The retired Documentation Steward report remains historical evidence: it identified focused/deterministic failures, stale program status, current-versus-historical E2E wording, unproven PNG pre-write timing, non-reproducible initial dirty snapshot, and approval-artifact qualification. This fix pass addresses only the accepted documentation corrections in this plan; protected `CLAUDE.md`, unrelated E2E failures, initial-snapshot timing, and out-of-scope links remain blockers or deferred work. The repository owner delegated the pending read-only integration disposition to the main session on 2026-08-03.

Current review disposition is `CHANGES_REQUIRED`/`BLOCKED`; no finding authorizes M01 or runtime promotion. The governance scope remains approved only within ADR-0001's bounded M00 authority effect `none`.

## Rollback

M00 has no runtime rollback because it changes no runtime behavior; continuing to use the unchanged Gemini pipeline is the operational rollback. The allowed/protected path lists above are the authority for governance rollback. The `/tmp/m00-prewrite-backup-20260801` location and the test/review reports are historical evidence references only; a fresh operator must substitute a durable `<BACKUP_ROOT>` outside the repository and must not depend on `/tmp` existing.

Before staging or committing, use only explicit paths. Replace `<TRACKED_WORKER_PATH>` with a path changed only by the current Worker operation and replace `<NEW_WORKER_FILE>` with a newly created untracked file from that operation; never substitute a directory, wildcard, or protected path:

    git status --short
    git diff --check
    git restore --staged -- docs/execplans/insurance_document_intelligence_m00_governance.md docs/ROADMAP.md
    git restore --worktree --source=HEAD -- <TRACKED_WORKER_PATH>
    rm -- <NEW_WORKER_FILE>
    git status --short

The `git restore --staged` example removes only explicit index entries. The worktree restore and `rm` examples are safe only for paths proven to be authored by the current Worker; never use them on pre-existing canonical roadmap/SQL/assets or any protected path. For a pre-write backup in a future bounded run, set `BACKUP_ROOT=<absolute-path-outside-repository>`, create only its explicit parent directories, and copy only the allowed pre-existing canonical source/assets with `cp -p --`; the backup is not a reason to touch the protected root duplicate.

After a commit, first verify that the commit contains only allowed M00 paths, then revert that one commit without a hard reset or cleanup:

    M00_COMMIT=<full-m00-commit-sha>
    git show --format= --name-only "$M00_COMMIT"
    git revert --no-edit "$M00_COMMIT"
    git status --short
    shasum -a 256 docs/architecture/insurance_document_intelligence_architecture_roadmap.md docs/database/coi_platform_core_31_tables.sql docs/architecture/assets/current-vs-target.png docs/architecture/assets/gated-roadmap.png docs/architecture/assets/target-runtime-architecture.png
    git diff --cached --name-only

If reverting a commit removes a pre-existing untracked canonical source or asset, restore only its verified bytes from the explicit backup root, for example:

    BACKUP_ROOT=<absolute-path-outside-repository>
    cp -p -- "$BACKUP_ROOT/docs/architecture/insurance_document_intelligence_architecture_roadmap.md" docs/architecture/insurance_document_intelligence_architecture_roadmap.md
    cp -p -- "$BACKUP_ROOT/docs/database/coi_platform_core_31_tables.sql" docs/database/coi_platform_core_31_tables.sql
    cp -p -- "$BACKUP_ROOT/docs/architecture/assets/current-vs-target.png" docs/architecture/assets/current-vs-target.png
    cp -p -- "$BACKUP_ROOT/docs/architecture/assets/gated-roadmap.png" docs/architecture/assets/gated-roadmap.png
    cp -p -- "$BACKUP_ROOT/docs/architecture/assets/target-runtime-architecture.png" docs/architecture/assets/target-runtime-architecture.png

Then recheck the recorded hashes, SQL table count, explicit staged paths, and protected status. Never use `git clean`, `git reset --hard`, a repository-wide restore, or any command that touches a protected path. If rollback would require changing a protected path or runtime behavior, stop and report rather than improvising.

## Idempotence and Recovery

All source checks and link checks are read-only and may be repeated. If the source checksum, table count, branch ancestry, or protected dirty status changes, stop and refresh Scout evidence before editing. If Plannotator denies the plan, revise only the annotated plan and resubmit; do not dispatch a Worker. If a test fails, classify whether it is pre-existing and protected; never weaken a test or repair an excluded file to make M00 green.

If the process stops after some documentation writes, preserve the files and record the exact partial state in Progress. A retry must use explicit paths, preserve the source hashes, and avoid duplicate ADR numbers or competing program maps. If approval evidence is lost, treat the milestone as pending and do not label the ADR Accepted.

## Artifacts and Notes

The required artifacts are this ExecPlan, `docs/architecture/insurance_document_intelligence_program_roadmap.md`, `docs/architecture/decisions/ADR-0001-insurance-document-intelligence-control-plane.md`, and canonical source navigation. The submitted artifact was this repository ExecPlan; the external `savedPath` archive and `/tmp` reports are evidence references, not required instructions or independent approval records. The source inputs are:

       docs/architecture/insurance_document_intelligence_architecture_roadmap.md
       docs/database/coi_platform_core_31_tables.sql

Planning evidence includes Scout handoff `M00-scout-002`, Planner packet `M00-planner-002`, branch commit `724cbdc8196dbcc68bdcc50f3ed3184780b0857c`, the two canonical hashes above, the three asset hashes (`2cdc2971e834c7ae845bdc7970a0f181899b0024e63be8ee6f3a69292948f290`, `bad5fbb51c11e7b5f532e0b5d343d86c0c71e35f293ac542e39ea22019b2171f`, `5fc10021f4e5df6fb364339842f4b44c6433ecd5b2f471de10b7cc3719ccb28e`), the initial dirty-tree snapshot narrative, and the matching current/backup hashes. The independent Test Engineer handoff and review reports are retained as external evidence references at `/tmp/m00-test-engineer-report.md`, `/tmp/m00-reviewer-report.md`, and `/tmp/m00-documentation-steward-report.md`; essential instructions are embedded in this plan and do not depend on those files. The post-hoc backup command and its matching hashes remain recorded in Validation, but its timing is unproven. Approval evidence is the exact event and submitted repository path in `Approval Evidence and Plan Identity`; Decision owner: requesting repository operator (user-confirmed in this session). Filesystem ownership is not used as decision ownership. Add concise command transcripts and real review/integration references here at closure; do not paste sensitive document content or raw provider payloads.

## Interfaces and Dependencies

M00 adds no Python, provider, ORM, migration, persistence, or UI interface. Its interfaces are documentation contracts: code/configuration/ORM/Alembic/tests define current behavior; the ADR defines accepted direction; the canonical roadmap defines target architecture; the program roadmap defines M00–M11 sequence; the M00 ExecPlan defines executable governance work; and the checked-in task/handoff templates define agent communication.

The agent dependency is Scout → Planner → Plannotator approval → documentation-only Worker → Test Engineer → Reviewer → required independent specialist evidence → main-session integration disposition. The retired Documentation Steward and Integration and Release Manager roles are not dispatch targets. Database, Security, and Performance expertise is required only when the diff enters those areas; if no matching custom role exists, stop and obtain an owner-designated independent or external specialist review. M00 depends on the exact canonical source files, `.agent/PLANS.md`, current branch instructions, current runtime docs, and the existing Gemini baseline. It produces no new setting names, schema names, provider names, or authority contracts beyond explicitly deferred terminology.

Revision note: 2026-08-01 — replaced the initial planning skeleton with a self-contained M00 governance plan and program-map contract after Scout and Planner evidence; then recorded the real Plannotator approval, preserved source hashes/backups as observed evidence, and recorded `IMPLEMENTED` as the historical Worker-authoring state pending independent verification/review. Authority effect remains `none`; M01 is not started.

Revision note: 2026-08-01 — applied the first accepted M00 review-fix pass: made a post-hoc path-scoped PNG copy without changing repository asset bytes, recorded matching hashes and the exact copy command, replaced stale Worker-only test counts with independent Test Engineer results, and recorded `CHANGES_REQUIRED`/`BLOCKED` status. Independent review later identified that pre-write backup timing and the initial dirty-tree snapshot were not independently provable; those limitations remain explicitly recorded. Protected `CLAUDE.md` and unrelated E2E failures remain blockers; broad out-of-scope broken links remain deferred.

Revision note: 2026-08-01 — applied the accepted documentation-fix pass: embedded the exhaustive M00 allowed/protected path boundary, added executable path-scoped pre-commit/post-commit rollback recipes, clarified that the repository ExecPlan was the approved submitted artifact and later edits are living-plan updates, reconciled roadmap/ADR source-label status and approval wording, qualified historical browser evidence, and kept current state `CHANGES_REQUIRED`/`BLOCKED`. The Gemini baseline remains authoritative; authority effect is `none`; M01 remains unauthorized.

Revision note: 2026-08-01 — applied the user-confirmed approval-owner correction: replaced null/unspecified owner wording with `Decision owner: requesting repository operator (user-confirmed in this session).` while preserving the exact event JSON, `savedPath`, date, no approval ID, and the statement that filesystem ownership is not used as decision ownership. Current M00 state remains `CHANGES_REQUIRED`/`BLOCKED`; authority effect remains `none`; M01 remains unauthorized.

Revision note: 2026-08-03 — the repository owner retired unavailable custom-role dispatches, including Documentation Steward and Integration and Release Manager, and delegated the bounded read-only M00 closure disposition to the main session. `AGENTS.md` and `CLAUDE.md` now retain the available Scout, Planner, Worker, Test Engineer, and Reviewer workflow and require owner-designated independent/external specialist evidence where necessary. Historical Documentation Steward evidence remains recorded; it is not a current gate. M00 remains `CHANGES_REQUIRED`/`BLOCKED`; authority effect remains `none`; M01 remains unauthorized.
