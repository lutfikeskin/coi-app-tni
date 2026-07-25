# Human-First Documentation Consolidation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reduce the active documentation set to durable human context while making current code, tests, migrations, configuration, and runtime behavior authoritative for implementation details.

**Architecture:** Keep the existing task-oriented document categories, but give each concept one authoritative home and remove stale-prone file inventories, implementation recipes, duplicated rules, and historical status. Agent entry points will retain concise safety constraints while directing agents to inspect current implementation evidence before consulting only the relevant human-oriented document.

**Tech Stack:** Markdown, pytest documentation-contract tests, repository link/reference searches.

## Global Constraints

- Do not create a `change-impact` skill or equivalent automation.
- Scope is limited to `CLAUDE.md`, `AGENTS.md`, and the eight active documents routed from `docs/README.md`.
- Preserve mandatory safety, data-integrity, security, migration, and production constraints.
- Preserve non-obvious architecture and decision rationale that cannot be inferred from code.
- Prefer deletion over rewriting duplicated material.
- Keep one authoritative home per concept and link to it rather than copying it.
- Treat runtime behavior, deployed configuration, code, migrations, and tests as stronger implementation evidence than prose.
- Do not edit archives, page contracts, or ExecPlans except to repair links from an in-scope document.
- Do not commit changes unless the user separately requests a commit.

---

### Task 1: Establish the documentation authority model

**Files:**
- Modify: `CLAUDE.md`
- Modify: `AGENTS.md`
- Modify: `docs/README.md`
- Test: `tests/test_documentation_contracts.py`

**Interfaces:**
- Consumes: Existing repository safety rules and the active-document routing table.
- Produces: One consistent evidence hierarchy and a concise task-oriented entry point used by every later documentation task.

- [ ] **Step 1: Inspect documentation contract assertions before editing**

Run:

```bash
pytest tests/test_documentation_contracts.py -v
```

Expected: the current documentation contract passes; record assertions that hard-code headings, links, or wording affected by this plan.

- [ ] **Step 2: Reduce `CLAUDE.md` to mandatory constraints and selective routing**

Replace unconditional preload language such as “Read before changing” with selective guidance equivalent to:

```markdown
## Using project documentation

Documentation records architectural intent, decisions, and operational context. For implementation details, verify current runtime behavior, configuration, code, migrations, and tests before relying on prose. Consult only the task-relevant document from `docs/README.md`; do not treat file lists or plans as instructions to modify every named component.
```

Retain concise versions of the existing repository/branch safety, data integrity, extraction truth, application boundaries, mutation security, lifecycle semantics, and closure verification rules. Remove duplicated explanatory detail already owned by the routed domain documents.

- [ ] **Step 3: Align `AGENTS.md` with the same authority model**

Keep tool-neutral safety and architecture constraints needed by non-Claude agents. Remove duplicated navigation prose and any instruction to preload broad documentation. Link to `docs/README.md` for human context and state that code/reference inspection determines actual change impact.

- [ ] **Step 4: Simplify `docs/README.md`**

Keep the task-to-authority table and ownership rules. Add the evidence hierarchy once:

```markdown
## Evidence and intent

These documents explain intent, decisions, and operating context. Current runtime behavior and deployed configuration are the strongest evidence of the running system, followed by code, migrations, and tests. When prose differs, verify the implementation and update the owning document rather than coding to stale text.
```

Remove repeated instructions that are already present in `CLAUDE.md` or `AGENTS.md`.

- [ ] **Step 5: Update contract tests only where they enforce removed duplication**

If `tests/test_documentation_contracts.py` requires obsolete headings or duplicated text, replace those assertions with checks for:

- links to all eight active documents;
- the evidence-and-intent statement;
- required safety-document links;
- no links that promote archived documents to current authority.

Do not weaken tests protecting credentials, branch safety, migration immutability, or other mandatory constraints.

- [ ] **Step 6: Run the focused contract test**

Run:

```bash
pytest tests/test_documentation_contracts.py -v
```

Expected: PASS.

---

### Task 2: Reduce architecture and roadmap to durable human context

**Files:**
- Modify: `docs/ARCHITECTURE.md`
- Modify: `docs/ROADMAP.md`
- Test: `tests/test_documentation_contracts.py`

**Interfaces:**
- Consumes: The authority model established in Task 1.
- Produces: A concise description of system shape and decisions, plus a current outcome-oriented roadmap.

- [ ] **Step 1: Rewrite `docs/ARCHITECTURE.md` around durable decisions**

Retain:

- system context and runtime surfaces;
- dependency direction;
- presentation/application/domain/provider boundaries;
- rationale for shared application services and runtime factories;
- the migration/cutover strategy at decision level;
- links to `SECURITY.md` and `OPERATIONS.md` as their respective authorities.

Remove:

- speculative or target package trees;
- named DTO, route, capability, and service inventories;
- upload/job/artifact implementation recipes;
- test commands and deployment procedures;
- duplicated security controls;
- instructions telling agents which files to edit.

Use wording that describes constraints and rationale without claiming unverified implementation status.

- [ ] **Step 2: Rewrite `docs/ROADMAP.md` as a current roadmap**

Use only these sections:

```markdown
# Roadmap

## Current state
## Near-term outcomes
## Open gates
## Deferred decisions
```

Keep current, decision-relevant status; near-term outcomes; unresolved production/data/cutover gates; and explicitly deferred choices. Remove completed phase ledgers, commit IDs, detailed touchpoint inventories, agent prompts, implementation checklists, and contradictory future-state descriptions.

- [ ] **Step 3: Check ownership links**

Ensure architecture links operational procedure to `OPERATIONS.md`, security policy to `SECURITY.md`, data invariants to `DATABASE.md`, and current sequencing to `ROADMAP.md`. Ensure roadmap links to active ExecPlans only for implementation detail and does not duplicate them.

- [ ] **Step 4: Run documentation contracts**

Run:

```bash
pytest tests/test_documentation_contracts.py -v
```

Expected: PASS.

---

### Task 3: Remove the change-impact oracle from development guidance

**Files:**
- Modify: `docs/DEVELOPMENT.md`
- Test: `tests/test_documentation_contracts.py`

**Interfaces:**
- Consumes: Task 1’s evidence hierarchy.
- Produces: A verified developer guide for setup, test entry points, runtime smoke checks, and closure—not a prescribed dependency map.

- [ ] **Step 1: Preserve executable developer guidance**

Keep:

- repository-root and virtual-environment conventions;
- deterministic closure suite;
- concise focused-test entry points by broad subsystem;
- live extraction accuracy prerequisites;
- Streamlit and FastAPI launch commands;
- browser E2E setup and execution;
- PostgreSQL/worker pointers;
- documentation-only verification expectations.

Label focused commands as starting points that must be adjusted after inspecting affected code and behavior.

- [ ] **Step 2: Delete the change-impact matrix**

Remove the entire `## Change impact matrix` section and its subsystem file tables. Replace it with:

```markdown
## Determining change impact

Inspect the changed symbols, imports, callers, routes, templates, migrations, and tests in the current tree. Use the focused commands above as starting points, then add checks for the behavior actually affected. Domain documents explain invariants and rationale; they are not file synchronization lists.
```

- [ ] **Step 3: Remove duplicated commands and stale detail**

Consolidate repeated E2E and PostgreSQL setup instructions. Keep exact commands only when they are current and executable; link to `OPERATIONS.md` for service/deployment procedure rather than reproducing it.

- [ ] **Step 4: Run documentation contracts**

Run:

```bash
pytest tests/test_documentation_contracts.py -v
```

Expected: PASS.

---

### Task 4: Convert domain documents into invariant references

**Files:**
- Modify: `docs/EXTRACTION.md`
- Modify: `docs/DATABASE.md`
- Modify: `docs/SECURITY.md`
- Test: `tests/test_documentation_contracts.py`

**Interfaces:**
- Consumes: Architecture boundaries and the evidence hierarchy.
- Produces: Human-readable extraction, data, and security concepts without stale implementation inventories.

- [ ] **Step 1: Condense `docs/EXTRACTION.md`**

Retain pipeline concepts, classification semantics, null-preservation, canonical coverage authority, duplicate re-extraction semantics, provenance, correction-based quality, privacy, and the rationale behind these decisions.

Remove module-responsibility tables, cache-input file lists, dated fixture/pass counts, granular repair inventories, and repeated test commands. Link to schemas and tests as implementation evidence without narrating their contents.

- [ ] **Step 2: Condense `docs/DATABASE.md`**

Retain current datastore roles, authoritative data concepts, lifecycle semantics, canonical coverage storage, provenance/audit boundaries, migration immutability, and the rationale for PostgreSQL promotion gates.

Remove page/UI narration, Alembic revision inventories, table-by-table implementation descriptions, backfill command duplication, and cutover procedure already owned by `OPERATIONS.md`. Point readers to ORM models and migrations for current schema truth.

- [ ] **Step 3: Condense `docs/SECURITY.md`**

Retain threat model, trust boundaries, required controls, forbidden practices, credential handling, authorization principles, CSRF/session requirements, safe errors, and production acceptance criteria.

Remove route-by-route implementation recipes, repeated architecture descriptions, duplicated incident runbooks, and numeric defaults better owned by current configuration. Link incident response to `OPERATIONS.md`.

- [ ] **Step 4: Cross-check mandatory rules**

Compare the condensed documents with `CLAUDE.md` and `AGENTS.md`. Confirm that no mandatory safety, data-integrity, security, credential, migration, or extraction-truth constraint was lost; eliminate duplicated explanations while retaining concise entry-point reminders.

- [ ] **Step 5: Run documentation contracts**

Run:

```bash
pytest tests/test_documentation_contracts.py -v
```

Expected: PASS.

---

### Task 5: Make operations contain only verified runbooks

**Files:**
- Modify: `docs/OPERATIONS.md`
- Test: `tests/test_documentation_contracts.py`

**Interfaces:**
- Consumes: Security policy from Task 4 and developer-local commands from Task 3.
- Produces: One operational authority for deployment, recovery, workers, storage, configuration, and observability.

- [ ] **Step 1: Separate current procedures from intent**

Retain verified production topology, configuration categories, deployment/cutover/rollback/recovery procedures, worker and storage operations, health checks, observability ownership, and incident-response procedure.

Delete aspirational commands that are not executable against the current repository. Where future operational intent is important, summarize the decision and link it to `ROADMAP.md` rather than presenting it as a runbook.

- [ ] **Step 2: Remove duplicated responsibilities**

Remove local developer setup already owned by `DEVELOPMENT.md`, security policy already owned by `SECURITY.md`, schema explanation already owned by `DATABASE.md`, and route/job implementation inventories recoverable from code and tests.

Consolidate duplicate PostgreSQL setup and recovery sections into one verified procedure each.

- [ ] **Step 3: Validate commands against repository entry points**

For every retained script, Compose file, module, and path, verify that the referenced target exists. Remove or correct references that do not exist; do not invent replacement commands.

- [ ] **Step 4: Run documentation contracts**

Run:

```bash
pytest tests/test_documentation_contracts.py -v
```

Expected: PASS.

---

### Task 6: Verify the consolidated documentation set

**Files:**
- Review: `CLAUDE.md`
- Review: `AGENTS.md`
- Review: `docs/README.md`
- Review: `docs/ARCHITECTURE.md`
- Review: `docs/ROADMAP.md`
- Review: `docs/DEVELOPMENT.md`
- Review: `docs/EXTRACTION.md`
- Review: `docs/DATABASE.md`
- Review: `docs/SECURITY.md`
- Review: `docs/OPERATIONS.md`
- Review: `tests/test_documentation_contracts.py`

**Interfaces:**
- Consumes: Tasks 1–5.
- Produces: A coherent active documentation set with verified links and preserved constraints.

- [ ] **Step 1: Search for obsolete concepts and broken references**

Run:

```bash
rg -n "Change impact matrix|Read before changing|target package|completed phase|docs/(CHANGE_IMPACT|FRONTEND_STRATEGY|POSTGRES|TESTING|TODO|WEB_ARCHITECTURE)\.md" CLAUDE.md AGENTS.md docs/README.md docs/ARCHITECTURE.md docs/ROADMAP.md docs/DEVELOPMENT.md docs/EXTRACTION.md docs/DATABASE.md docs/SECURITY.md docs/OPERATIONS.md
```

Expected: no obsolete active-document references; any intentional historical phrase is reviewed manually.

- [ ] **Step 2: Review the evidence hierarchy and ownership model**

Confirm that:

- code/tests/runtime are implementation evidence rather than documentation subordinates;
- each concept has one authoritative document;
- agent entry points do not require broad documentation preloading;
- domain docs preserve rationale and invariants without file synchronization lists;
- active docs do not describe aspirational behavior as implemented fact.

- [ ] **Step 3: Run focused documentation tests**

Run:

```bash
pytest tests/test_documentation_contracts.py -v
```

Expected: PASS.

- [ ] **Step 4: Run the deterministic closure suite**

Run:

```bash
pytest tests/ -v --ignore=tests/test_accuracy.py
```

Expected: PASS. If environment-specific browser dependencies are unavailable, run the documented non-E2E command and report the E2E skip exactly.

- [ ] **Step 5: Review the final diff**

Run:

```bash
git diff --check
git diff --stat
git diff -- CLAUDE.md AGENTS.md docs/README.md docs/ARCHITECTURE.md docs/ROADMAP.md docs/DEVELOPMENT.md docs/EXTRACTION.md docs/DATABASE.md docs/SECURITY.md docs/OPERATIONS.md tests/test_documentation_contracts.py
```

Expected: no whitespace errors; changes are limited to the approved files plus required contract-test adjustments; no unrelated working-tree changes are included in the review.

- [ ] **Step 6: Report results without committing**

Summarize the consolidation, tests run, failures or skips, and any intentionally retained duplication. Leave all changes uncommitted unless the user separately requests a commit.
