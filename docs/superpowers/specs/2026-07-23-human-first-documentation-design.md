# Human-first documentation consolidation design

**Date:** 2026-07-23

## Goal

Make active documentation useful for human understanding of the system, its decisions, current direction, and operational responsibilities without encouraging agents to treat prose as implementation truth.

No `change-impact` skill or equivalent automation will be created.

## Scope

Review and consolidate only:

- `CLAUDE.md`
- `AGENTS.md`
- `docs/README.md`
- `docs/ARCHITECTURE.md`
- `docs/ROADMAP.md`
- `docs/DEVELOPMENT.md`
- `docs/EXTRACTION.md`
- `docs/DATABASE.md`
- `docs/SECURITY.md`
- `docs/OPERATIONS.md`

Archives, page contracts, and ExecPlans are outside this pass except when an active document links to them.

## Evidence hierarchy

Active documents will distinguish intent from observed implementation. When details conflict, readers and agents should verify them in this order:

1. Runtime behavior and deployed configuration
2. Current code, migrations, and tests
3. Durable architecture and security decisions
4. Roadmaps and implementation plans
5. Historical documents

Documentation must not be used to infer that an implementation exists or behaves as described without checking current evidence.

## Content model

### Agent entry points

`CLAUDE.md` and `AGENTS.md` retain concise safety constraints, critical architectural boundaries, and a small task-oriented documentation index. They will tell agents to consult relevant documents when needed rather than preload the full documentation set. They will require targeted code, reference, and test inspection before implementation.

### Architecture

`docs/ARCHITECTURE.md` retains the system context, dependency direction, important boundaries, major architectural decisions, and their rationale. Speculative package trees, file inventories, implementation recipes, test procedures, and duplicated security or operational rules will be removed or moved to their owning document.

### Roadmap

`docs/ROADMAP.md` retains the current state, near-term outcomes, unresolved gates, and deferred decisions. Historical completion ledgers, commit inventories, agent instructions, and detailed implementation checklists will be removed or archived only when they contain durable evidence worth preserving.

### Development

`docs/DEVELOPMENT.md` retains verified setup, focused test entry points, runtime smoke instructions, and closure expectations. The large file-by-file change-impact matrix will be removed. Test selection will be framed as guidance, while agents determine actual impact through code references and affected behavior.

### Domain references

`docs/EXTRACTION.md`, `docs/DATABASE.md`, and `docs/SECURITY.md` retain durable domain concepts, invariants, threat assumptions, and decision rationale. Dated results, revision inventories, UI narration, module maps, file-level synchronization lists, and duplicated procedures will be removed.

### Operations

`docs/OPERATIONS.md` retains verified and owned procedures for deployment, recovery, workers, storage, configuration, and observability. Aspirational or unverified commands, duplicate local-development instructions, and security policy restatements will be removed or moved.

## Editing rules

- Prefer deletion over rewriting duplicated material.
- Keep one authoritative home for each concept.
- Link to authority instead of copying its content.
- Do not preserve implementation inventories that ordinary code search can recover.
- Preserve non-obvious rationale that cannot be inferred from code.
- Preserve mandatory safety, data-integrity, and production constraints.
- Label target-state material explicitly or remove it from active documentation.
- Avoid numeric limits and command examples unless they are current, meaningful, and verifiable.

## Validation

After consolidation:

1. Run `pytest tests/test_documentation_contracts.py -v` while iterating.
2. Run the repository's documentation link/reference checks if separate checks exist.
3. Search active files for references to removed headings and paths.
4. Review the diff for accidentally removed architectural rationale or safety constraints.
5. Run `pytest tests/ -v --ignore=tests/test_accuracy.py` before closure, as required by the current repository policy.

No application launch is required because this pass changes documentation only.

## Success criteria

- A human can identify the system shape, key decisions, current roadmap, domain invariants, and operational responsibilities without reading implementation inventories.
- Agent entry points do not instruct agents to preload extensive documentation or mechanically follow file-impact matrices.
- Active documentation clearly yields to current code, tests, migrations, configuration, and runtime evidence for implementation details.
- Safety and production constraints remain easy to find.
- Duplicated rules and stale-prone inventories are materially reduced.
