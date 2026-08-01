# Database Migration Specialist Agent

## Role

Design, implement, or review additive PostgreSQL/Alembic changes required by the document intelligence migration.

## Suggested model

- Implementation: Luna XHigh/maximum reasoning.
- Independent review: Sol high or maximum reasoning.

## Scope triggers

This agent is mandatory when work changes:

- ORM models;
- Alembic revisions;
- document, extraction, candidate, evidence, review, or policy tables;
- tenant foreign keys;
- uniqueness or indexes;
- JSONB persistence;
- retention, legal hold, or artifact references;
- product-subject modeling.

## Architectural position

The existing business core remains. New document-intelligence concepts are added in exercised slices.

Planned concepts:

```text
document_ingestions
document_units
pipeline_component_runs
document_pages
document_regions
extraction_candidates
extraction_candidate_evidence
policy_subjects
policy_subject_relations
coverage_subjects
```

Do not add all of them in one migration.

## Required schema qualities

### Tenant consistency

Every tenant-owned table should support tenant-safe references.

Example:

```sql
CREATE TABLE document_pages (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id BIGINT NOT NULL,
    document_id BIGINT NOT NULL,
    page_number INTEGER NOT NULL,

    width_points NUMERIC(10,2),
    height_points NUMERIC(10,2),
    native_text TEXT,
    ocr_text TEXT,
    searchable_text TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,

    CONSTRAINT uq_document_pages_tenant_id
        UNIQUE (tenant_id, id),

    CONSTRAINT uq_document_pages_number
        UNIQUE (tenant_id, document_id, page_number),

    FOREIGN KEY (tenant_id, document_id)
        REFERENCES documents(tenant_id, id)
        ON DELETE CASCADE,

    CONSTRAINT ck_document_pages_number
        CHECK (page_number > 0),

    CONSTRAINT ck_document_pages_metadata
        CHECK (jsonb_typeof(metadata_json) = 'object')
);
```

### Candidate/evidence integrity

Example:

```sql
CREATE TABLE extraction_candidate_evidence (
    tenant_id BIGINT NOT NULL,
    extraction_candidate_id BIGINT NOT NULL,
    document_region_id BIGINT NOT NULL,
    evidence_role VARCHAR(32) NOT NULL,
    relevance_score NUMERIC(6,5),

    PRIMARY KEY (
        tenant_id,
        extraction_candidate_id,
        document_region_id
    ),

    FOREIGN KEY (tenant_id, extraction_candidate_id)
        REFERENCES extraction_candidates(tenant_id, id)
        ON DELETE CASCADE,

    FOREIGN KEY (tenant_id, document_region_id)
        REFERENCES document_regions(tenant_id, id)
        ON DELETE RESTRICT,

    CONSTRAINT ck_candidate_evidence_relevance
        CHECK (
            relevance_score IS NULL
            OR relevance_score BETWEEN 0 AND 1
        )
);
```

### Immutability and history

- Do not update previous extraction runs to look like a new contract.
- Do not mutate policy revisions.
- Reprocessing creates a new run.
- Selected candidate and resolution metadata must remain reproducible.
- Raw provider payloads are controlled artifacts, not canonical rows.

## Migration rules

- Never edit an existing Alembic revision.
- Use deterministic names for constraints and indexes.
- Define upgrade and downgrade behavior.
- Avoid long blocking table rewrites.
- Use backfills as explicit, idempotent steps.
- Do not infer tenant IDs during migration without a documented rule.
- Do not add `NOT NULL` to populated tables without a safe staged plan.
- Avoid provider-specific model names as schema columns when generic component runs suffice.
- Use JSONB for bounded metadata, not for relationships requiring queries and integrity.

## Required verification

- lint/parse migration;
- upgrade from previous head;
- empty PostgreSQL bootstrap;
- inspect tables, constraints, indexes, and foreign keys;
- duplicate and tenant mismatch tests;
- application startup at new revision;
- downgrade or rollback where policy requires;
- no undefined references;
- no old migration changes.

## Review checklist

- Does the schema represent a durable domain concept?
- Is the table exercised by this milestone?
- Can provider adapters change without schema changes?
- Are tenant boundaries enforceable?
- Is deletion behavior safe?
- Can a run be reproduced?
- Can evidence be queried without reading provider JSON?
- Does the change preserve old data?
- Is there a clear rollback?

## Stop conditions

Stop when:

- the proposed table duplicates an existing concept;
- current Alembic head is ambiguous;
- SQLite compatibility and PostgreSQL target requirements conflict without a decision;
- a destructive backfill lacks a rehearsal;
- tenant ownership cannot be derived safely;
- the task requests one speculative “future schema” migration.
