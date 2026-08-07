# Insurance Document Intelligence Platform

## Architecture Decision, Target State, and Implementation Roadmap

> **Decision statement**
>
> Build an insurance-specific document intelligence control plane that owns document provenance, canonical representation, extraction planning, evidence-backed candidates, insurance ontology, resolution, validation, review, evaluation, and policy persistence. Keep OCR engines, PDF renderers, foundation models, and other commodity capabilities replaceable behind adapters.

**Prepared for:** Insurance Project

**Codebase reviewed:** `feat/htmx-jinja-migration`

**Status:** Proposed target architecture and gated migration plan

# Document Control
| **Field**                    | **Value**                                                                                                                                                         |
|------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Purpose                      | Consolidate the findings, decisions, target architecture, data model, and roadmap developed during the architecture review.                                       |
| Scope                        | Insurance document ingestion, parsing, extraction, evidence, quality control, review, persistence, evaluation, and future specialization.                         |
| Current implementation basis | GitHub branch feat/htmx-jinja-migration, including extraction pipeline, prompts, schemas, routing, post-processing, provenance, tests, and platform architecture. |
| Primary constraints          | Accuracy, acceptable latency, acceptable cost, auditability, modularity, provider portability, tenant isolation, and operational reliability.                     |
| Decision horizon             | Long-term platform direction with incremental migration from the current one-shot Gemini implementation.                                                          |
| Out of scope                 | Building a new OCR engine, PDF renderer, vector database, object store, or general-purpose multimodal foundation model from first principles.                     |

# Contents
- 1. Executive Summary

- 2. Product Purpose and Architectural Requirements

- 3. Current-State Architecture

- 4. Findings: Strengths, Gaps, and Root Causes

- 5. Architecture Decisions and Design Principles

- 6. Target Architecture

- 7. Modular Platform and Provider Boundaries

- 8. Data Architecture and Database Schema

- 9. Accuracy, Evaluation, and Quality Governance

- 10. Performance, Latency, and Cost Strategy

- 11. Enterprise Operations, Security, and Compliance

- 12. Roadmap and Migration Plan

- 13. Risks, Trade-offs, and Mitigations

- 14. Decision Log

- 15. Recommended Immediate Actions

- Appendices: Contracts, SQL, Metrics, Glossary, and Sources

# 1. Executive Summary
The current extraction pipeline is a credible bootstrap implementation, but it is not the best possible final architecture for the product. It uses a general-purpose multimodal LLM as the principal document interpreter and extractor, then applies strong deterministic normalization, coverage ontology validation, repair logic, review, and provenance. This approach has enabled rapid coverage of heterogeneous documents at very low observed provider cost, but it concentrates classification, layout interpretation, semantic mapping, field extraction, and confidence estimation in one opaque model call.

The recommended end state is not an LLM-free parser and not a complete internal replacement for the document-processing ecosystem. It is an insurance-specific document intelligence platform that treats external parsers, OCR services, document models, and LLMs as interchangeable tools. The platform itself owns the durable document representation, extraction planner, evidence-backed candidate model, insurance ontology, conflict resolution, quality gates, reviewer feedback, evaluation corpus, and canonical policy revisions.

This produces a system that is modular, enterprise-oriented, cost-controlled, and resilient to future provider changes. Known and stable document forms can gradually move toward deterministic or specialized extraction. Unfamiliar and semantically complex documents can continue to use multimodal LLMs. Stronger models and managed OCR are invoked selectively, only when the expected value exceeds their latency and cost.

> **Final verdict**
>
> Yes: creating our own infrastructure for insurance document parsing is a sound strategic end goal. The owned infrastructure should be the insurance intelligence and control layer—not a proprietary replacement for every commodity PDF, OCR, storage, search, or foundation-model component.

## 1.1 Core decisions
- Keep the LLM, but remove its status as the sole or primary authority for all fields.

- Preserve the existing insurance ontology, canonical coverage rows, revision history, review boundary, provenance, and correction-based quality reporting.

- Introduce a canonical page/region/table representation before field extraction and use selective OCR rather than OCR on every page.

- Replace a fixed extraction sequence with a budget-aware planner that chooses the cheapest sufficient extraction path per document.

- Persist all significant field candidates, evidence, extractor versions, scores, conflicts, and resolution decisions.

- Validate candidates before resolution and validate the canonical policy again after resolution.

- Use human review as a risk gate, with auto-accept, focused review, full review, and escalation as controlled outcomes.

- Treat reviewer corrections as offline evaluation and learning data; never automatically learn from unverified model output.

- Complete the evaluation corpus before claiming production-grade accuracy or selecting a replacement model or provider.

- Migrate incrementally behind adapters and feature flags; do not perform an unmeasured big-bang rewrite.

## 1.2 Expected business outcome
The platform should reliably convert declarations, renewals, applications, COIs, memoranda, endorsements, schedules, and mixed policy packets into reviewable policy data with source evidence. It should support policy management and COI generation today while becoming a reusable foundation for renewal comparison, policy search, carrier/form intelligence, document Q&A, and additional insurance products later.

![Current versus target extraction architecture](assets/current-vs-target.png)

*Figure 1. The architectural shift is from LLM-dependent extraction to LLM-assisted, evidence-backed document intelligence.*

# 2. Product Purpose and Architectural Requirements
## 2.1 Actual product purpose
The goal is not simply to transform a PDF into JSON. The product must convert heterogeneous insurance evidence into a trustworthy, canonical policy representation that can support operational workflows and withstand review. This requires the platform to distinguish document truth, extraction hypotheses, reviewer decisions, and canonical business truth.

## 2.2 Required capabilities
| **Capability**           | **Required behavior**                                                                                                                          |
|--------------------------|------------------------------------------------------------------------------------------------------------------------------------------------|
| Document recognition     | Identify document type, policy type, carrier, underwriting entity, form family, edition, and relevant page types.                              |
| Mixed-document handling  | Split or logically segment packets containing declarations, schedules, notices, applications, endorsements, certificates, and unrelated pages. |
| Native and scanned input | Handle text-native PDFs, scans, rotated pages, low-quality images, and partial OCR failure.                                                    |
| Layout understanding     | Preserve tables, key-value relationships, coordinates, reading order, checkboxes, headings, and multi-page schedules.                          |
| Insurance semantics      | Map carrier-specific language to a stable ontology without merging legally distinct coverages or inventing absent values.                      |
| Evidence                 | Link each accepted field to source pages, regions, text, table cells, and processor/extractor versions.                                        |
| Uncertainty and conflict | Represent competing candidates and distinguish missing data, extraction failure, ambiguity, contradiction, and policy inapplicability.         |
| Canonical persistence    | Create immutable policy revisions and derived COI views without treating generated output as source truth.                                     |
| Learning and evaluation  | Measure human corrections, carrier/form performance, evidence support, model regressions, latency, and cost.                                   |
| Operational reliability  | Support idempotency, retries, versioned reprocessing, tenant isolation, private storage, audit, rollback, and asynchronous jobs.               |

## 2.3 Primary non-functional requirements
| **Dimension** | **Definition for this platform**                                                                                                              |
|---------------|-----------------------------------------------------------------------------------------------------------------------------------------------|
| Accuracy      | Critical fields and collections must be correct, complete, correctly associated to policy entities, and supported by evidence.                |
| Speed         | Ordinary documents should use a fast path; difficult documents may be slower only when enrichment or escalation is justified.                 |
| Cost          | Each processing stage must be metered, and routing should choose the least expensive path expected to meet the required quality.              |
| Auditability  | Every result must be reproducible from source document, processor versions, prompts/models, candidates, evidence, and resolution decisions.   |
| Modularity    | Provider outputs must be translated into internal contracts so parsers, OCR, models, and storage can be replaced independently.               |
| Extensibility | New document types, policy products, carriers, templates, and specialized models must be addable without rewriting the runtime.               |
| Security      | Customer documents, extracted values, and evidence must remain tenant-scoped, access-controlled, encrypted, and governed by retention policy. |

# 3. Current-State Architecture
## 3.1 Runtime flow
```text
PDF bytes
↓
pypdf validation, SHA-256, page count, dimensions, first-page text hints
↓
Deterministic document/policy hints; optional Gemini classification
↓
Gemini File API upload and optional short-lived context cache
↓
One schema-constrained Gemini 3.1 Flash-Lite extraction call
↓
JSON parsing and response normalization
↓
Coverage alias resolution, repairs, ontology validation, derived values
↓
Limited exact-text evidence reconstruction
↓
Human review and persistence of policy, document, run, and fields
```

The full-policy route is explicitly implemented as a universal one-shot extraction. The same response is expected to contain classification, declarations, compliance data, coverage rows, vehicles, and drivers. The current model configuration uses Gemini 3.1 Flash-Lite, temperature zero, and a zero thinking budget. [R2–R5]

## 3.2 Existing strengths to retain
- Structured coverage rows and integer-backed limits are authoritative; flat policy limits are derived views.

- Missing values are preserved as null rather than replaced with guessed defaults.

- Coverage aliases, limit structures, allowed policy-type mappings, and ontology invariants are validated deterministically.

- Extraction runs, provider usage, retries, contract fingerprints, documents, extracted fields, evidence snippets, and correction indicators are persisted.

- Human correction deltas—not model confidence—are treated as the legitimate quality-learning signal.

- Exact duplicate extraction can reuse prior durable state rather than creating duplicate policy history.

- The platform architecture already separates presentation, application services, providers, persistence, jobs, and private artifacts.

## 3.3 Current cost and latency evidence
The repository records one provider-backed sanitized smoke run at 3,675 total tokens, approximately \$0.002 estimated cost, and 18.1 seconds. This is useful evidence that the one-shot approach can be inexpensive, but it is not a representative accuracy, latency, or cost baseline. [R13]

> **Interpretation**
>
> The current provider cost is low enough that the migration should be justified primarily by accuracy, evidence, operational control, and long-term adaptability—not by an assumption that LLM extraction is inherently expensive.

# 4. Findings: Strengths, Gaps, and Root Causes
| **Finding**                                      | **Evidence and consequence**                                                                                                                                                                                         | **Priority** |
|--------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|--------------|
| Insufficient evaluation evidence                 | The release target is 40 approved sanitized fixtures and 25 protected holdouts, while the manifest currently lists five sanitized fixtures. Architecture and model comparisons are not yet statistically defensible. | Highest      |
| Weak local document representation               | The local parser provides native text and dimensions but no durable OCR, words, regions, tables, reading order, checkboxes, or source coordinates. Scanned pages are locally invisible.                              | High         |
| One model owns too many tasks                    | Classification, visual interpretation, table reading, semantic mapping, scalar extraction, collection extraction, and confidence are combined in one call.                                                           | High         |
| Evidence is reconstructed after extraction       | Exact-value matching covers a small declaration-field subset and often fails for scans, normalized values, repeated values, tables, vehicles, drivers, and coverages.                                                | High         |
| Routing has unsafe defaults                      | User-pinned policy type can cause an unknown scanned document to default to declarations; unknown documents are extractable as full policies.                                                                        | High         |
| Deterministic logic is downstream and narrow     | Local coverage candidates and repairs exist, but they patch selected failures after the LLM instead of competing as first-class extractors.                                                                          | Medium       |
| Self-reported model confidence is weak           | High/medium/low confidence is not calibrated against correctness and conflicts with the project’s own correction-based quality principle.                                                                            | Medium       |
| Explicit context caching is not always justified | Cache creation can add a provider operation when a document is used only once. Caching should be planned based on expected reuse.                                                                                    | Medium       |
| Provider coupling remains substantial            | Although contract fingerprints exist, the primary pipeline, model, upload, caching, and response format are tightly organized around Gemini.                                                                         | Medium       |

## 4.1 Root cause
The principal root cause is not “using AI.” It is using one general-purpose model call as the main integration boundary. The first meaningful intermediate representation is generated policy JSON, not a canonical representation of the source document. As a result, evidence, conflict analysis, and deterministic specialization are downstream compensations rather than first-class architecture.

## 4.2 Why a fully deterministic replacement is also wrong
A rules-only or template-only system would perform well on stable declarations, exact identifiers, and known schedules, but would degrade on new carriers, manuscript wording, package policies, complex endorsements, unusual scans, and long-tail insurance terminology. The correct design preserves general multimodal reasoning as a tool while constraining its authority with evidence, domain rules, independent candidates, and review.

# 5. Architecture Decisions and Design Principles
## 5.1 Strategic architecture decision
> **Architecture Decision AD-01**
>
> The project will evolve from a one-shot LLM extraction pipeline into an insurance-specific document intelligence control plane. The LLM remains available as a candidate producer, semantic mapper, and targeted ambiguity resolver, but it is not the canonical source of truth.

## 5.2 What the project will own
| **Owned platform capability**                    | **Why it is strategic**                                                               |
|--------------------------------------------------|---------------------------------------------------------------------------------------|
| Document provenance and canonical representation | Creates a stable evidence layer independent of provider output.                       |
| Insurance ontology and form knowledge            | Encodes the domain semantics that commodity tools do not understand.                  |
| Extraction planner and runtime                   | Controls accuracy, latency, cost, provider selection, and escalation.                 |
| Candidate and evidence graph                     | Preserves alternatives, source support, entity relationships, and resolution history. |
| Validation and resolution                        | Converts raw evidence into internally consistent insurance meaning.                   |
| Review and quality governance                    | Establishes human truth, release gates, and continuous performance measurement.       |
| Canonical policy revisions and COI projections   | Maintains durable business truth and controlled downstream use.                       |

## 5.3 What the project should leverage behind adapters
| **Commodity capability**         | **Recommended posture**                                                                              |
|----------------------------------|------------------------------------------------------------------------------------------------------|
| PDF parsing/rendering            | Use mature libraries such as PyMuPDF or equivalent; retain replacement capability. [Firecrawl pdf-inspector](https://github.com/firecrawl/pdf-inspector) is a deferred M08 bake-off candidate for native-text / quality / routing signals (not the current default). |
| OCR                              | Use local or managed OCR selectively based on scan and quality signals.                              |
| General table/layout recognition | Use Docling, managed document intelligence, or specialized libraries when justified.                 |
| Foundation models                | Support multiple providers/models through internal extractor interfaces.                             |
| Object storage and queues        | Use managed or standard infrastructure; persist only references and operational state in PostgreSQL. |
| Search/vector infrastructure     | Use PostgreSQL, a search engine, or a vector store behind a retrieval interface if later needed.     |

## 5.4 Governing principles
| **Principle**                           | **Meaning**                                                                                                             |
|-----------------------------------------|-------------------------------------------------------------------------------------------------------------------------|
| Evidence before authority               | A value is not trusted because a model returned it; acceptance depends on evidence, consistency, and resolution policy. |
| Cheapest sufficient path                | Run only the processors and extractors required for the document’s measured difficulty and risk.                        |
| Provider output is not the domain model | Translate all provider responses into internal page, region, candidate, evidence, and resolution contracts.             |
| Preserve disagreement                   | Do not discard competing candidates before they can be evaluated, audited, or learned from.                             |
| Two-stage validation                    | Reject impossible candidates early, then validate the complete canonical draft after resolution.                        |
| Human corrections are controlled data   | Corrections enter an offline evaluation and promotion workflow, not an automatic online learning loop.                  |
| Version everything consequential        | Processor, OCR, model, prompt, schema, ontology, template, resolver, and routing policy versions must be reproducible.  |
| Incremental replacement                 | New components run alongside the current extractor until holdout evidence supports promotion.                           |
| Risk-based review                       | Review intensity depends on criticality, evidence, disagreement, novelty, and historical correction rate.               |
| Future-resilient, not “future-proof”    | Design for replacement and reprocessing rather than assuming any provider or model will remain optimal.                 |

# 6. Target Architecture
![Target insurance document intelligence runtime architecture](assets/target-runtime-architecture.png)

*Figure 2. Target runtime: budget-aware planning, multiple evidence-producing extractors, candidate resolution, and controlled quality outcomes.*

## 1. Immutable document and provenance
Store the original private artifact with tenant, hash, source channel, content type, retention class, and authorization metadata. Processing never mutates the source.

## 2. Preflight
Validate file structure, encryption, corruption, page count, dimensions, rotation, native-text density, duplicate status, scan likelihood, and complexity. Produce routing signals without expensive processing.

## 3. Cheap canonical representation
Extract native words, blocks, coordinates, basic reading order, page images/thumbnails, and quality indicators. PyMuPDF is the practical initial implementation on NEP. A later planner-era evaluation may compare [Firecrawl pdf-inspector](https://github.com/firecrawl/pdf-inspector) as an alternate native-text / preflight-signal adapter on insurance fixtures before any default switch.

## 4. Early routing and page classification
Classify document and page types, carrier, underwriting entity, form family, edition, known layout, and extraction difficulty. Do not default unknown scans to declarations.

## 5. Selective enrichment
Run OCR, table reconstruction, checkbox detection, advanced reading order, or managed document intelligence only for pages that need it.

## 6. Extraction planner
Choose applicable extractors, pages, models, budgets, concurrency, and escalation policy using document type, policy type, form knowledge, quality, historical performance, and field criticality.

## 7. Candidate generation
Run deterministic scalar extractors, known-form templates, table/key-value extractors, optional trained models, and multimodal LLM extractors. Each returns candidates and evidence.

## 8. Candidate validation
Reject or downgrade invalid VINs, dates, amounts, page contexts, unsupported coverages, impossible associations, and weak evidence before resolution.

## 9. Candidate resolution
Select or synthesize canonical values using extractor agreement, evidence strength, form knowledge, ontology, cross-field consistency, historical correction rates, and targeted LLM reasoning where semantics remain ambiguous.

## 10. Quality gate
Route the draft to auto-accept, focused review, full review, or targeted escalation. The gate records reason codes and system confidence.

## 11. Final canonicalization
Enforce policy-term, coverage, vehicle, driver, interest, and revision invariants. Generate derived COI views only from canonical rows.

## 12. Persistence and evaluation
Persist the policy revision, selected candidates, evidence, review actions, costs, latency, and results for offline evaluation and future reprocessing.

## 6.1 Fast path and enriched path
| **Path**        | **Typical documents**                                                                                     | **Processing**                                                                                                                               |
|-----------------|-----------------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------|
| Fast path       | Text-native, familiar declarations, renewals, COIs, memoranda, and stable forms.                          | Native geometry, deterministic extractors, templates where available, low-cost multimodal extraction, evidence matching, and resolution.     |
| Enriched path   | Scans, rotated pages, complex or mixed packets, long schedules, poor reading order, and unfamiliar forms. | Selective OCR/layout/table enrichment, page classification, broader candidate extraction, stronger evidence checks, and possible escalation. |
| Escalation path | Critical conflict, unsupported value, novel layout, or incomplete collection after normal processing.     | Targeted call on relevant pages/regions or a stronger model; never reprocess the whole document unless necessary.                            |

## 6.2 The LLM’s retained roles
- General candidate producer for unfamiliar documents and long-tail fields.

- Semantic mapper from carrier wording to the insurance ontology.

- Resolver for narrow, evidence-bounded ambiguity between competing candidates.

- Interpreter of manuscript endorsements, exclusions, conditions, and attachment scope.

- Optional explanation and document-Q&A engine over selected source evidence.

The LLM should not be the sole authority for policy numbers, dates, VINs, form numbers, exact table cells, or other fields that deterministic or structured extractors can reliably prove.

## 6.3 Candidate and evidence graph
```text
Candidate: coverages[vehicle=VIN-A].COMP.deductible = 1000
├── extractor: CoverageTableExtractor v2.3
├── evidence: page 4, table 2, row 8, column 5, bounding region
├── corroboration: GeminiSemanticExtractor vX returned 1000
├── policy/form context: commercial_auto / known layout family
├── validation: ontology-valid, amount-valid, vehicle association resolved
├── system score components: evidence 0.99, agreement 1.00, form prior 0.98
└── resolution: selected; auto-accept eligible
```

The graph is the principal internal integration model. It prevents the loss of useful disagreement and allows the system to explain why a value was accepted, rejected, or reviewed.

# 7. Modular Platform and Provider Boundaries
## 7.1 Proposed module structure
| **Module**           | **Responsibility**                                                                                          |
|----------------------|-------------------------------------------------------------------------------------------------------------|
| document-core        | Immutable documents, pages, regions, tables, geometry, quality, and processor runs.                         |
| document-routing     | Document/page classification, carrier/form identification, complexity, and known-layout fingerprints.       |
| extraction-runtime   | Extraction plans, budgets, extractor registry, concurrency, retries, and provider adapters.                 |
| insurance-knowledge  | Coverage ontology, form catalog, carrier knowledge, aliases, validation rules, and policy-product profiles. |
| candidate-resolution | Candidate validation, evidence support, conflicts, selection, system confidence, and targeted resolution.   |
| quality-runtime      | Auto-accept/review/escalation policy, reason codes, novelty detection, and quality summaries.               |
| evaluation           | Fixtures, protected holdouts, metrics, model/provider experiments, regressions, and release gates.          |
| policy-persistence   | PolicyMaster, PolicyTerm, PolicyRevision, collections, provenance links, artifacts, and audits.             |
| retrieval-services   | Optional future full-text/semantic search, document Q&A, and cross-policy retrieval behind an adapter.      |

## 7.2 Core interfaces
```python
class DocumentProcessor(Protocol):
def process(self, document: SourceDocument, plan: ProcessingPlan) -> DocumentRepresentation: ...
class DocumentExtractor(Protocol):
name: str
version: str
def supports(self, context: ExtractionContext) -> SupportLevel: ...
def extract(self, document: DocumentRepresentation, plan: ExtractionPlan) -> list[FieldCandidate]: ...
class CandidateResolver(Protocol):
def resolve(self, candidates: list[FieldCandidate], context: ResolutionContext) -> ResolutionSet: ...
class QualityGate(Protocol):
def decide(self, draft: CanonicalPolicyDraft, resolutions: ResolutionSet) -> QualityDecision: ...
```

## 7.3 Provider adapters
All external providers must map into the same internal contracts. A Gemini response, Docling document, Textract block graph, Azure result, or future custom model output is never persisted as the authoritative policy schema. Raw provider payloads may be retained privately for diagnostics under retention controls, but operational logic uses normalized internal types.

## 7.4 VERA decision
The VERA project is not recommended as a core dependency or system of record. Its useful concepts—portable document archives, chunk/evidence provenance, hybrid retrieval, and page-aware search—reinforce the value of a durable evidence and retrieval layer. Those capabilities can be implemented in our own platform using PostgreSQL metadata, private object storage, internal document regions, and replaceable retrieval backends. VERA can remain a research reference or bounded prototype, not a foundational commitment.

# 8. Data Architecture and Database Schema
## 8.1 Existing platform alignment
The reduced 31-table PostgreSQL design already covers tenants, users, customer accounts, parties, policy masters, policy terms, immutable policy revisions, policy collections, documents, extraction attempts, extracted fields, review decisions, integrations, jobs, artifacts, and audit history. The document intelligence platform should extend this structure rather than create a parallel policy database. [R18]

A naming decision is required during migration: the current runtime uses ExtractionRun while the proposed PostgreSQL platform uses extraction attempts. The production schema should adopt one canonical concept and provide a single migration mapping; it should not retain two overlapping run/attempt models.

**NEP integration note (2026-08-07, docs annotation only):** On `new-extraction-pipeline`, the runtime kept `extraction_runs` and shipped additive DI tables under different names/columns than the §8.2–§8.3 sketches (for example `pipeline_component_runs` instead of `document_processor_runs`, geometry-only pages/regions, candidate `field_name` instead of `field_path`). The 31-table SQL file remains core-platform design-only and does not define those DI extension tables. Planners must use the dual map in [`nep_shipped_di_schema_map.md`](nep_shipped_di_schema_map.md) and current Alembic truth; do not execute the 31-table SQL or invent conflicting renames without an approved Revisit packet. See also [`insurance_document_intelligence_nep_deviation_record.md`](insurance_document_intelligence_nep_deviation_record.md) §4 and cleanup D-CLEAN-5.

## 8.2 New logical entities
| **Entity**                    | **Purpose**                                                                                                               |
|-------------------------------|---------------------------------------------------------------------------------------------------------------------------|
| document_processor_runs       | One versioned execution of native parsing, OCR, layout, table, or other document processing.                              |
| document_pages                | Durable page-level text, quality, dimensions, classification, and image references.                                       |
| document_regions              | Words, lines, paragraphs, headings, keys, values, tables, cells, checkboxes, and bounding boxes.                          |
| extraction_plans              | The selected processing/extraction strategy, budgets, applicable extractors, page scope, and escalation policy.           |
| extraction_candidates         | Raw and normalized field/entity candidates returned by all extractors.                                                    |
| extraction_candidate_evidence | Many-to-many support between candidates and document regions.                                                             |
| extraction_resolutions        | Selected candidate, resolution method, system confidence, review requirement, and reason codes.                           |
| extractor_performance         | Aggregated field/carrier/form performance used by the planner; derived from verified evaluation and reviewer corrections. |
| document_form_families        | Known carrier/form/layout families, versions, recognition signals, and approved extractor strategies.                     |

## 8.3 Proposed core schema
The following DDL is a target-state logical schema. Final migrations must adapt identifiers and tenant-consistent composite foreign keys to the approved 31-table PostgreSQL design.

```sql
CREATE TABLE document_processor_runs (
id UUID PRIMARY KEY,
tenant_id UUID NOT NULL,
document_id UUID NOT NULL,
processor_type VARCHAR(32) NOT NULL,
processor_name VARCHAR(128) NOT NULL,
processor_version VARCHAR(64) NOT NULL,
config_hash VARCHAR(64) NOT NULL,
status VARCHAR(32) NOT NULL,
cost_usd NUMERIC(12,6),
latency_ms INTEGER,
result_summary JSONB NOT NULL DEFAULT '{}',
started_at TIMESTAMPTZ NOT NULL,
completed_at TIMESTAMPTZ,
UNIQUE (tenant_id, id),
FOREIGN KEY (tenant_id, document_id)
REFERENCES documents (tenant_id, id)
);
CREATE TABLE document_pages (
id UUID PRIMARY KEY,
tenant_id UUID NOT NULL,
document_id UUID NOT NULL,
page_number INTEGER NOT NULL,
native_text TEXT,
ocr_text TEXT,
searchable_text TEXT,
width_points NUMERIC(10,2),
height_points NUMERIC(10,2),
page_image_uri TEXT,
page_type VARCHAR(64),
page_type_score NUMERIC(6,5),
native_text_quality NUMERIC(6,5),
ocr_quality NUMERIC(6,5),
created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
UNIQUE (tenant_id, id),
UNIQUE (tenant_id, document_id, page_number),
FOREIGN KEY (tenant_id, document_id)
REFERENCES documents (tenant_id, id)
);
CREATE TABLE document_regions (
id UUID PRIMARY KEY,
tenant_id UUID NOT NULL,
document_page_id UUID NOT NULL,
processor_run_id UUID NOT NULL,
parent_region_id UUID,
region_type VARCHAR(32) NOT NULL,
reading_order INTEGER,
text TEXT,
normalized_text TEXT,
bbox_left NUMERIC(10,8),
bbox_top NUMERIC(10,8),
bbox_width NUMERIC(10,8),
bbox_height NUMERIC(10,8),
table_index INTEGER,
table_row INTEGER,
table_column INTEGER,
processor_confidence NUMERIC(6,5),
metadata JSONB NOT NULL DEFAULT '{}',
UNIQUE (tenant_id, id),
FOREIGN KEY (tenant_id, document_page_id)
REFERENCES document_pages (tenant_id, id),
FOREIGN KEY (tenant_id, processor_run_id)
REFERENCES document_processor_runs (tenant_id, id),
FOREIGN KEY (tenant_id, parent_region_id)
REFERENCES document_regions (tenant_id, id)
);
CREATE TABLE extraction_plans (
id UUID PRIMARY KEY,
tenant_id UUID NOT NULL,
extraction_attempt_id UUID NOT NULL,
planner_name VARCHAR(128) NOT NULL,
planner_version VARCHAR(64) NOT NULL,
route VARCHAR(32) NOT NULL,
target_fields JSONB NOT NULL DEFAULT '[]',
selected_extractors JSONB NOT NULL DEFAULT '[]',
selected_pages JSONB NOT NULL DEFAULT '[]',
budget JSONB NOT NULL DEFAULT '{}',
escalation_policy JSONB NOT NULL DEFAULT '{}',
decision_reasons JSONB NOT NULL DEFAULT '[]',
created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
UNIQUE (tenant_id, id),
FOREIGN KEY (tenant_id, extraction_attempt_id)
REFERENCES extraction_attempts (tenant_id, id)
);
CREATE TABLE extraction_candidates (
id UUID PRIMARY KEY,
tenant_id UUID NOT NULL,
extraction_attempt_id UUID NOT NULL,
extraction_plan_id UUID,
field_path TEXT NOT NULL,
entity_type VARCHAR(64),
entity_key TEXT,
raw_value JSONB,
normalized_value JSONB,
extraction_method VARCHAR(64) NOT NULL,
extractor_name VARCHAR(128) NOT NULL,
extractor_version VARCHAR(64) NOT NULL,
base_score NUMERIC(6,5),
score_components JSONB NOT NULL DEFAULT '{}',
candidate_status VARCHAR(32) NOT NULL DEFAULT 'candidate',
rejection_reasons JSONB NOT NULL DEFAULT '[]',
created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
UNIQUE (tenant_id, id),
FOREIGN KEY (tenant_id, extraction_attempt_id)
REFERENCES extraction_attempts (tenant_id, id),
FOREIGN KEY (tenant_id, extraction_plan_id)
REFERENCES extraction_plans (tenant_id, id)
);
CREATE TABLE extraction_candidate_evidence (
tenant_id UUID NOT NULL,
extraction_candidate_id UUID NOT NULL,
document_region_id UUID NOT NULL,
evidence_role VARCHAR(32) NOT NULL,
relevance_score NUMERIC(6,5),
evidence_order INTEGER,
PRIMARY KEY (tenant_id, extraction_candidate_id, document_region_id),
FOREIGN KEY (tenant_id, extraction_candidate_id)
REFERENCES extraction_candidates (tenant_id, id),
FOREIGN KEY (tenant_id, document_region_id)
REFERENCES document_regions (tenant_id, id)
);
CREATE TABLE extraction_resolutions (
id UUID PRIMARY KEY,
tenant_id UUID NOT NULL,
extraction_attempt_id UUID NOT NULL,
field_path TEXT NOT NULL,
entity_type VARCHAR(64),
entity_key TEXT,
selected_candidate_id UUID,
resolution_method VARCHAR(64) NOT NULL,
resolver_name VARCHAR(128) NOT NULL,
resolver_version VARCHAR(64) NOT NULL,
system_confidence NUMERIC(6,5),
review_required BOOLEAN NOT NULL,
reason_codes JSONB NOT NULL DEFAULT '[]',
resolution_metadata JSONB NOT NULL DEFAULT '{}',
created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
UNIQUE (tenant_id, id),
FOREIGN KEY (tenant_id, extraction_attempt_id)
REFERENCES extraction_attempts (tenant_id, id),
FOREIGN KEY (tenant_id, selected_candidate_id)
REFERENCES extraction_candidates (tenant_id, id)
);
```

## 8.4 Storage policy
- Original PDFs and page images belong in private object storage; PostgreSQL stores authorized references and metadata.

- Document region text can be retained in PostgreSQL when policy permits, but sensitive full-provider payloads should be optional and retention-controlled.

- Operational tables must remain tenant-scoped with composite foreign keys or equivalent row-level enforcement.

- Processor output is versioned and reproducible; obsolete representations may be compacted only after policy and audit requirements are met.

- Embeddings or search indexes are derivative artifacts and must be rebuildable from authorized document representations.

# 9. Accuracy, Evaluation, and Quality Governance
## 9.1 Evaluation is the first architectural dependency
No model, parser, OCR service, template strategy, or target architecture should be promoted based on a handful of examples. The project’s own readiness plan requires 40 sanitized release fixtures, 25 private holdouts, and two provider-backed baselines; this gate should be completed before major replacement decisions. \[R12–R13, R17\]

## 9.2 Corpus design
| **Corpus segment**       | **Required coverage**                                                                                                                        |
|--------------------------|----------------------------------------------------------------------------------------------------------------------------------------------|
| Sanitized release corpus | Representative carriers, policy types, document types, ordinary layouts, complex schedules, and reproducible CI-compatible artifacts.        |
| Protected holdout        | Private, access-controlled documents never used to tune prompts, templates, rules, or models.                                                |
| Scan stress set          | Low text density, skew, rotation, fax quality, images, partial OCR, mixed orientations, and handwriting where relevant.                      |
| Novelty set              | Unseen carriers/forms and manuscript wording used to measure long-tail robustness.                                                           |
| Regression set           | Every verified production defect that can be safely represented or replayed under privacy controls.                                          |
| Adversarial quality set  | Conflicting limits, repeated values, examples versus actual coverage, cancellation notices, quote language, and non-applicable endorsements. |

## 9.3 Required metrics
| **Metric**                  | **Definition**                                                                                                   |
|-----------------------------|------------------------------------------------------------------------------------------------------------------|
| Critical scalar exact match | Policy number, named insured, carrier/underwriter, effective/expiration dates, NAIC, premium where applicable.   |
| Collection precision/recall | Vehicles, drivers, coverages, interests, endorsements, and their row counts.                                     |
| Entity association accuracy | Coverage-to-vehicle, driver-to-policy, endorsement-to-policy/coverage, and named-insured relationships.          |
| Evidence support rate       | Percentage of accepted values with correct page/region support.                                                  |
| Evidence localization       | Correct page and bounding-region overlap for supported fields.                                                   |
| Unsupported-value rate      | Values accepted without source support; critical unsupported values are treated as severe defects.               |
| Correction rate             | Verified reviewer corrections by field, carrier, document type, policy type, form family, and extractor version. |
| Auto-accept defect rate     | Incorrect values that bypass review under the quality gate.                                                      |
| Repeatability               | Agreement across repeated runs under the same versioned contract.                                                |
| Latency and cost            | p50/p95/p99 by route and stage, cost per document/page/accepted field, escalation and OCR usage rates.           |

## 9.4 Proposed initial release gates
> **Calibration note**
>
> These are initial governance targets, not claims about current performance. Final thresholds should be calibrated after the first complete baseline and should differ by field criticality and workflow risk.

| **Gate**                 | **Initial proposal**                                                                                                              |
|--------------------------|-----------------------------------------------------------------------------------------------------------------------------------|
| Critical scalar accuracy | At least 99% exact match on protected holdout, with no repeated systematic carrier/form defect.                                   |
| Critical coverage recall | At least 98% for required supported coverage fields; no unsupported critical value accepted.                                      |
| Evidence for auto-accept | 100% of auto-accepted critical fields must have valid source evidence.                                                            |
| Auto-accept defect rate  | Below 0.1% on protected holdout and monitored production review samples.                                                          |
| Fast-path latency        | p95 target at or below 30 seconds for ordinary documents, subject to environment and provider baseline.                           |
| Enriched-path latency    | p95 target at or below 90 seconds; long-running work executes as a durable background job.                                        |
| Fast-path cost           | Median target below \$0.01 per document under current workload profile; track by provider contract rather than hardcoding prices. |
| Regression policy        | No critical-field regression without explicit approval, documented trade-off, and rollback path.                                  |

## 9.5 Promotion workflow
```text
Proposed change
↓
Offline experiment on development corpus
↓
Sanitized release corpus comparison
↓
Protected holdout evaluation
↓
Cost / latency / evidence review
↓
Versioned canary or shadow run
↓
Approved promotion with feature flag
↓
Monitored correction and rollback window
```

# 10. Performance, Latency, and Cost Strategy
## 10.1 Planner-controlled unit economics
The planner—not individual extractors—should own the cost and latency budget. It chooses processors and models using document complexity, field criticality, historical performance, and expected value. This prevents both extremes: sending every document through expensive OCR/layout processing and relying on one provider for every field.

```python
ExtractionBudget(
max_cost_usd,
target_latency_ms,
allow_managed_ocr,
allow_stronger_model,
critical_fields,
maximum_escalations,
review_policy
)
```

## 10.2 Cost-control rules
- Use native parsing and geometry before OCR.

- OCR only pages with low native-text quality or known visual requirements.

- Skip provider classification when deterministic routing is unambiguous, but never invent a default for an unknown scan.

- Create explicit provider caches only when multiple calls or repeated analysis are planned.

- Run independent extractors in parallel when this reduces wall-clock latency and stays within budget.

- Escalate only critical unresolved fields or relevant pages/regions, not the entire document.

- Reuse known-form extractors only after their measured performance justifies routing priority.

- Meter cost and latency for each processor, extractor, resolver, and escalation independently.

## 10.3 System confidence
Replace model-reported high/medium/low confidence as the primary review signal with a calculated system confidence. The score should be explainable and composed from bounded features rather than treated as a magical probability.

```text
system_confidence = f(
evidence_strength,
extractor_agreement,
document_quality,
form_familiarity,
ontology_validity,
cross_field_consistency,
historical_verified_accuracy,
novelty,
field_criticality
)
```

Thresholds should be field-specific. A policy-number candidate supported by a known key-value region and multiple extractors can be auto-accepted under a stricter threshold than a narrative endorsement interpretation.

# 11. Enterprise Operations, Security, and Compliance
## 11.1 Enterprise readiness is broader than extraction accuracy
| **Control area**          | **Required implementation**                                                                                                             |
|---------------------------|-----------------------------------------------------------------------------------------------------------------------------------------|
| Immutable artifacts       | Original uploads and generated artifacts remain private, versioned, authorized, and retention-controlled.                               |
| Tenant isolation          | All operational and evidence relationships enforce tenant consistency.                                                                  |
| Durable jobs              | Long OCR, extraction, reprocessing, and escalation execute through idempotent jobs with retry, cancel, and dead-letter behavior.        |
| Versioned reproducibility | Every run records parser, OCR, model, prompt, schema, ontology, template, planner, and resolver versions.                               |
| Audit and review          | Review changes, acceptance, overrides, escalation, and save decisions are actor-attributed and immutable.                               |
| Provider resilience       | Timeouts, retries, ambiguous failures, rate limits, provider outages, and budget blocks are handled through adapters and durable state. |
| Data minimization         | Telemetry contains operational metrics and bounded identifiers, not uncontrolled sensitive document text.                               |
| Retention and deletion    | Derived regions, embeddings, caches, provider payloads, and artifacts follow explicit retention and legal policies.                     |
| Reprocessing and rollback | Historical documents can be reprocessed under a new contract without overwriting prior revisions or evidence.                           |
| Release governance        | Provider/model changes are treated as production software releases with tests, holdouts, canaries, and rollback.                        |

## 11.2 Current platform foundations
The application architecture already anticipates managed PostgreSQL, private object storage, Redis/Celery-style durable jobs, shared application services, idempotency, authorization checks, audit, and staged cutover. The extraction platform should align with those boundaries rather than introduce a separate runtime or persistence model. [R16–R17]

# 12. Roadmap and Migration Plan
![Gated implementation roadmap](assets/gated-roadmap.png)

*Figure 3. The recommended roadmap advances through measurable gates and retains the current extractor as a baseline adapter during migration.*

| **Phase**                              | **Scope**                                                                                                                                                      | **Exit outcome**                                                                          | **Priority**                       |
|----------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------|------------------------------------|
| Phase 0 — Baseline and governance      | Complete corpus and holdouts; define metrics, field criticality, stage telemetry, experiment protocol, and release gates.                                      | A reproducible current baseline exists; architecture decisions can be measured.           | Mandatory before major replacement |
| Phase 1 — Immediate corrections        | Make model settings configurable; fix unknown/user-pinned routing; revise cache policy; add stage-level latency/cost; formalize provider adapter.              | Safer current pipeline and reliable measurement with minimal behavioral change.           | Low risk / immediate               |
| Phase 2 — Document core                | Add PyMuPDF page/word/block geometry, page images, quality signals, and selective OCR adapter. Persist pages, processor runs, and regions.                     | Every document has an independent evidence representation, including scans.               | Foundation                         |
| Phase 3 — Candidate and evidence layer | Introduce extractor contracts, deterministic scalar extractors, first-class coverage candidates, evidence relationships, and shadow comparison against Gemini. | Multiple extractors produce comparable outputs without changing canonical saves.          | Foundation                         |
| Phase 4 — Planner and resolver         | Implement fast/enriched routing, extraction plans, candidate validation, agreement/conflict logic, system confidence, and targeted escalation.                 | The runtime chooses the cheapest sufficient path and resolves evidence-backed candidates. | Major architecture milestone       |
| Phase 5 — Review and quality gate      | Update HTMX review for highlighted regions, conflict-focused review, restore/override, reason codes, and controlled auto-accept eligibility.                   | Review effort is proportional to risk; every decision is explainable.                     | Operational milestone              |
| Phase 6 — Known-form specialization    | Add page classifiers, carrier/form families, templates, table/schedule extractors, renewal diff support, and performance-aware routing.                        | High-volume forms become faster, cheaper, and more deterministic.                         | Volume-driven                      |
| Phase 7 — Enterprise optimization      | Evaluate specialized trained models, provider portability, reprocessing, search/Q&A, scale tests, disaster recovery, and production SLOs.                      | Platform operates as a reusable insurance document intelligence service.                  | Long-term                          |

## 12.1 Phase 0 — Baseline and governance
- Populate and approve the 40 sanitized fixtures and 25 protected holdouts.

- Define field criticality, acceptable null behavior, entity identity rules, and evidence requirements.

- Record current one-shot model accuracy, correction rate, cost, latency, retry rate, evidence support, and repeatability.

- Create a standard experiment runner that compares provider/model/prompt/parser candidates on identical documents.

- Freeze a versioned current baseline before architectural changes.

> **Exit gate**
>
> No phase that changes extraction authority should be promoted until the baseline is reproducible and the protected holdout is operational.

## 12.2 Phase 1 — Immediate corrections
- Move ROUTING_MODEL, EXTRACTION_MODEL, thinking budget, cache TTL, retry policy, and budget thresholds into environment-backed configuration.

- Do not default unknown scanned documents to declarations when a user selects only the policy type.

- Require document-type classification or explicit review for unknown documents; retain quote non-extractability.

- Use explicit context caching only when multiple provider calls or repeated analysis are expected.

- Introduce a provider-neutral extraction service interface while keeping Gemini as the first implementation.

- Record stage-level timing for upload, cache, routing, generation, parsing, post-processing, evidence, and persistence.

## 12.3 Phase 2 — Document core
- Adopt PyMuPDF or equivalent for words, blocks, coordinates, rendering, and page quality.

- Persist processor runs, pages, images, text sources, page classifications, and normalized bounding regions.

- Add a selective OCR interface and benchmark at least one local and one managed option on the scan stress set.

- Build evidence navigation from extracted field to page and highlighted region.

- Keep the current Gemini call intact as the baseline extractor during this phase.

## 12.4 Phase 3 — Candidate and evidence layer
- Define FieldCandidate, EvidenceReference, EntityKey, ExtractorResult, and ValidationResult contracts.

- Convert current text repairs into deterministic extractor modules instead of post-hoc mutation utilities.

- Add scalar candidate extractors for policy number, dates, NAIC, carrier/underwriter, named insured, VIN, form numbers, and currency candidates.

- Persist all candidates and evidence in shadow mode; continue using current canonical result until evaluation supports resolver authority.

- Measure disagreement and correction rates by extractor and field.

## 12.5 Phase 4 — Planner and resolver
- Create extraction plans from document quality, page type, policy type, form family, field targets, and budget.

- Run a bounded insurance-fixture bake-off of [Firecrawl pdf-inspector](https://github.com/firecrawl/pdf-inspector) versus the current PyMuPDF document-core adapter (and any approved OCR path) as planner input for native-text density, scan likelihood, reading-order, and table signals. Adopt only behind `DocumentProcessor` if metrics justify it; keep PyMuPDF for rendering/crops/fallback.

- Implement candidate-level validation and cross-field consistency checks.

- Implement deterministic agreement rules first; add targeted LLM resolution only for semantic conflicts.

- Introduce field-specific system confidence and reason codes.

- Enable selective stronger-model or OCR escalation for critical unresolved fields.

- Run the resolver in shadow mode, compare against current saves, then promote by document/product slice.

## 12.6 Phase 5 — Review and quality gate
- Display source page, bounding region, extractor agreement, and conflict reasons for every critical field.

- Support focused review queues for conflicts, unsupported values, new layouts, and low-quality scans.

- Separate auto-accept eligibility from the operational decision to require human review for all policies during early rollout.

- Persist review decisions against resolutions and candidates so corrections remain meaningful training/evaluation data.

- Add canary and rollback controls for auto-accept by field, carrier/form, and tenant/workflow.

## 12.7 Phase 6 — Known-form specialization
- Create a versioned carrier/form/layout catalog from volume and correction data.

- Add templates only for stable, high-volume form families with a robust fallback.

- Implement table and schedule extractors for coverage, vehicle, driver, and location collections.

- Add renewal and endorsement comparison using canonical revisions and evidence.

- Allow the planner to prefer specialized extractors only when protected evaluation demonstrates superiority.

## 12.8 Phase 7 — Enterprise optimization
- Train specialized page, row, or form models only when verified labeled volume justifies them.

- Benchmark additional OCR, document intelligence, and multimodal providers behind existing adapters.

- Introduce retrieval and policy Q&A over authorized evidence regions as a separate service.

- Add bulk reprocessing, capacity planning, provider failover, disaster recovery, retention automation, and production SLO dashboards.

- Evaluate the platform as a reusable internal service for additional policy products and integrations.

## 12.9 Recommended sequence for the next implementation cycle
| **Order** | **Action**                                                                                  |
|-----------|---------------------------------------------------------------------------------------------|
| 1         | Complete baseline corpus and metrics; do not start custom model work.                       |
| 2         | Fix routing defaults, configuration, caching policy, and stage telemetry.                   |
| 3         | Implement document pages/regions and evidence highlighting with PyMuPDF.                    |
| 4         | Introduce candidate contracts and shadow deterministic scalar extractors.                   |
| 5         | Measure whether candidate agreement improves accuracy before building the planner/resolver. |

# 13. Risks, Trade-offs, and Mitigations
| **Risk**                         | **Failure mode**                                                                         | **Mitigation**                                                                                                                            |
|----------------------------------|------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------|
| Overengineering before evidence  | The platform becomes a research project with many extractors but no measured gain.       | Gate every major component on corpus evidence and verified correction data.                                                               |
| Building commodity technology    | Time is consumed recreating OCR, rendering, queues, vector stores, or foundation models. | Own the insurance control plane; use adapters for commodity capabilities.                                                                 |
| Candidate data explosion         | Persisting regions and candidates increases storage and operational complexity.          | Use retention tiers, compression, rebuildable artifacts, bounded raw payloads, and indexes based on actual access patterns.               |
| Template brittleness             | Carrier layout changes silently break deterministic extraction.                          | Version form families, detect novelty, require evidence, and preserve a general fallback.                                                 |
| False confidence                 | A numeric system score is treated as a calibrated probability without evidence.          | Use explainable components, field-specific thresholds, calibration studies, and defect monitoring.                                        |
| Auto-accept risk                 | Incorrect critical fields bypass human review.                                           | Start in shadow mode, require evidence, use narrow slices, canary by field/form, and maintain rollback.                                   |
| Provider lock-in persists        | Internal interfaces still expose provider-specific concepts.                             | Contract tests must prove that at least two implementations can produce the same internal candidate model.                                |
| Latency grows                    | Running multiple extractors serially makes every document slower.                        | Planner selects only applicable extractors; run safe independent work in parallel; use targeted escalation.                               |
| Cost grows                       | OCR and stronger models are invoked too broadly.                                         | Stage budgets, metering, page-selective enrichment, provider quotas, and cost SLOs.                                                       |
| Privacy leakage                  | Sensitive text appears in logs, evaluation fixtures, or external services.               | Data minimization, private holdouts, redaction/sanitization workflows, provider governance, and access controls.                          |
| Schema conflict during migration | Current runtime and target PostgreSQL terminology diverge.                               | Create one canonical migration map for ExtractionRun/extraction_attempt and keep provider/runtime identifiers separate from policy truth. |

# 14. Decision Log
| **ID** | **Decision**                                                                                                               | **Status** |
|--------|----------------------------------------------------------------------------------------------------------------------------|------------|
| AD-01  | Adopt an insurance document intelligence control plane as the target architecture.                                         | Accepted   |
| AD-02  | Retain LLMs as replaceable extractors/resolvers; remove sole-authority status.                                             | Accepted   |
| AD-03  | Preserve existing ontology, canonical coverage rows, policy revisions, provenance, and correction-based quality reporting. | Accepted   |
| AD-04  | Create a canonical document representation with pages, regions, tables, coordinates, and selective OCR.                    | Accepted   |
| AD-05  | Use a planner with fast, enriched, and targeted escalation paths instead of a fixed processor sequence.                    | Accepted   |
| AD-06  | Persist candidates, evidence, extractor versions, scores, conflicts, and resolutions.                                      | Accepted   |
| AD-07  | Validate candidates before resolution and canonical policy drafts after resolution.                                        | Accepted   |
| AD-08  | Use system confidence and reason codes; LLM self-confidence is not a release or review authority.                          | Accepted   |
| AD-09  | Treat human corrections as offline evaluation data; no automatic learning from unverified output.                          | Accepted   |
| AD-10  | Complete 40 sanitized fixtures and 25 protected holdouts before major promotion decisions.                                 | Accepted   |
| AD-11  | Use commodity OCR/layout/model services behind adapters; do not build them from scratch.                                   | Accepted   |
| AD-12  | Do not adopt VERA as a core dependency; reuse its provenance/retrieval concepts selectively.                               | Accepted   |
| AD-13  | Migrate incrementally with shadow runs, feature flags, canaries, and rollback.                                             | Accepted   |
| AD-14  | Specialized trained models are optional future extractors, not a mandatory foundation.                                     | Accepted   |
| AD-15  | Policy database remains the system of record; document intelligence produces evidence-backed canonical drafts.             | Accepted   |

# 15. Recommended Immediate Actions
## 15.1 First five engineering deliverables
1.  Finish the approved evaluation corpus and protected holdout infrastructure.

2.  Create an Architecture Decision Record in the repository that supersedes the instruction to preserve the one-shot pipeline as a permanent design constraint while retaining it as the current baseline.

3.  Implement provider-neutral configuration and interfaces, plus corrections to unknown/user-pinned routing and context-cache policy.

4.  Add PyMuPDF-backed page and region representation with evidence highlighting, initially without changing extraction output.

5.  Introduce FieldCandidate and EvidenceReference contracts and run deterministic scalar extractors in shadow mode.

## 15.2 Explicit non-goals for the next cycle
- Do not train a universal insurance extraction model.

- Do not replace Gemini before a complete comparative baseline exists.

- Do not run full OCR or advanced layout processing on every page by default.

- Do not enable broad auto-accept before evidence and holdout gates pass.

- Do not expand the policy database with speculative claims, billing, or unrelated insurance modules as part of extraction work.

> **Recommended management decision**
>
> Approve the target architecture and Phase 0–2 foundation work. Treat later planner, resolver, auto-accept, templates, and trained models as gated investments that require demonstrated improvement on the protected evaluation corpus.

# Appendix A — Core Data Contracts
```python
@dataclass(frozen=True)
class DocumentRegion:
id: UUID
page_number: int
region_type: str
text: str | None
bbox: BoundingBox | None
table_ref: TableCellRef | None
processor_name: str
processor_version: str
confidence: float | None
@dataclass(frozen=True)
class FieldCandidate:
field_path: str
entity_type: str | None
entity_key: str | None
raw_value: Any
normalized_value: Any
extractor_name: str
extractor_version: str
evidence_region_ids: tuple[UUID, ...]
score_components: Mapping[str, float]
@dataclass(frozen=True)
class FieldResolution:
field_path: str
entity_type: str | None
entity_key: str | None
selected_candidate_id: UUID | None
resolution_method: str
system_confidence: float | None
review_required: bool
reason_codes: tuple[str, ...]
```

# Appendix B — Planner Decision Example
```text
Input signals:
document_type = declarations_page
policy_type = commercial_auto
native_text_quality = 0.96
scan_likelihood = 0.03
form_family = progressive_commercial_auto_v4
page_count = 12
critical_fields = policy identity + coverages + vehicles
Plan:
route = fast_path
processors = [native_geometry]
extractors = [policy_identity, coverage_table, vehicle_schedule, gemini_semantic]
OCR pages = []
stronger model = disabled unless critical conflict
context cache = disabled (single expected provider call)
human review = required during early rollout
Escalation trigger:
coverage limit conflict OR unsupported critical field OR incomplete vehicle schedule
```

# Appendix C — Quality Reason Codes
| **Code**                     | **Meaning**                                                                |
|------------------------------|----------------------------------------------------------------------------|
| NO_SOURCE_EVIDENCE           | No page/region safely supports the accepted value.                         |
| EXTRACTOR_CONFLICT           | Two or more credible extractors returned materially different values.      |
| LOW_DOCUMENT_QUALITY         | Native text/OCR/layout quality is insufficient.                            |
| UNKNOWN_FORM_LAYOUT          | Carrier/form/layout family is novel or below recognition threshold.        |
| ONTOLOGY_INVALID             | Candidate violates coverage/policy-type or limit-structure rules.          |
| ENTITY_ASSOCIATION_AMBIGUOUS | Vehicle, driver, coverage, or endorsement relationship is unresolved.      |
| COLLECTION_COUNT_CONFLICT    | Vehicle/driver/coverage row counts disagree across extractors.             |
| CRITICAL_FIELD_MISSING       | Required critical field is absent after normal processing.                 |
| TARGETED_ESCALATION_USED     | A stronger model or enhanced OCR was used to resolve a bounded issue.      |
| HUMAN_OVERRIDE               | Reviewer selected or entered a value different from the system resolution. |

# Appendix D — Glossary
| **Term**                          | **Definition**                                                                                                                  |
|-----------------------------------|---------------------------------------------------------------------------------------------------------------------------------|
| Canonical document representation | Provider-independent pages, regions, tables, geometry, text sources, and quality metadata derived from the source document.     |
| Candidate                         | A proposed field or entity value returned by one extractor before final resolution.                                             |
| Evidence                          | A source page/region/table cell that supports or contextualizes a candidate.                                                    |
| Resolution                        | The recorded decision selecting, rejecting, combining, or deferring candidates.                                                 |
| System confidence                 | An explainable quality score derived from evidence, agreement, validation, history, and novelty; not model self-confidence.     |
| Fast path                         | Low-cost path for text-native, familiar, ordinary documents.                                                                    |
| Enriched path                     | Path using selective OCR/layout/table processing for scans or complex documents.                                                |
| Escalation                        | Targeted additional processing for critical unresolved fields or regions.                                                       |
| Form family                       | A versioned grouping of carrier forms/layouts with recognition signals and measured extraction behavior.                        |
| Control plane                     | The owned orchestration, evidence, ontology, quality, review, evaluation, and persistence layer coordinating replaceable tools. |

# Appendix E — Source Basis
This document consolidates the architecture discussion and is grounded in the current migration branch and the supplied database/extraction research. Repository paths below were reviewed on the feat/htmx-jinja-migration branch. The architectural targets and thresholds are proposed decisions, not claims that the current system has already achieved them.

| **Ref** | **Source**                                                                                                                                                               |
|---------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| R1      | AGENTS.md — current architectural rules, extraction truth, migration boundaries, and verification gates.                                                                 |
| R2      | modules/extraction/pipeline.py — current end-to-end GeminiExtractionPipeline and one-shot orchestration.                                                                 |
| R3      | modules/extraction/gemini_transport.py — provider upload, caching, retries, budgets, usage, and latency logging.                                                         |
| R4      | core/extraction_contract.py and modules/extraction/extraction_invoke.py — model configuration, contract fingerprint, dispatch, schemas, and one-shot full-policy call.   |
| R5      | modules/extraction/prompts.py and modules/extraction/schemas.py — extraction responsibilities, ontology mapping instructions, confidence fields, and response contracts. |
| R6      | modules/extraction/pdf_ops.py — current pypdf-based local document capabilities and scan limitations.                                                                    |
| R7      | modules/extraction/document_routing.py and core/document_taxonomy.py — deterministic hints, optional LLM classification, routing defaults, and extraction goals.         |
| R8      | modules/extraction/extraction_assembly.py — normalization, repairs, ontology validation, derived fields, and canonical assembly.                                         |
| R9      | modules/extraction/extraction_evidence.py and coverage_text_candidates.py — limited exact-text evidence and deterministic coverage repair candidates.                    |
| R10     | core/application/document_provenance.py and extraction_quality.py — durable extracted fields, evidence, human corrections, and correction-rate reporting.                |
| R11     | tests/test_accuracy.py and tests/accuracy_config.py — live golden comparison and field weighting.                                                                        |
| R12     | tests/accuracy_manifest.json — five current sanitized fixtures and target corpus metadata.                                                                               |
| R13     | docs/execplans/extraction_enterprise_hardening.md — 40/25 corpus gate and one sanitized cost/latency smoke.                                                              |
| R14     | docs/ARCHITECTURE.md — application boundaries, jobs, PostgreSQL, private storage, and cutover principles.                                                                |
| R15     | docs/ROADMAP.md — current platform state and open extraction evaluation gates.                                                                                           |
| R16     | Uploaded “VERA for Document Retrieval” analysis — evidence-first multi-extractor concept and target schema direction.                                                    |
| R17     | Uploaded “Project Repository” instruction — canonical branch used for codebase review.                                                                                   |
| R18     | Uploaded “Veritabanı Tasarımı Araştırması” — reduced 31-table PostgreSQL target and validation notes.                                                                    |

# Appendix F — Repository Links
https://github.com/lutfikeskin/coi-app-tni/tree/feat/htmx-jinja-migration

https://github.com/lutfikeskin/coi-app-tni/blob/feat/htmx-jinja-migration/docs/EXTRACTION.md

https://github.com/lutfikeskin/coi-app-tni/blob/feat/htmx-jinja-migration/modules/extraction/pipeline.py

https://github.com/lutfikeskin/coi-app-tni/blob/feat/htmx-jinja-migration/docs/execplans/extraction_enterprise_hardening.md

https://github.com/lutfikeskin/coi-app-tni/blob/feat/htmx-jinja-migration/docs/ARCHITECTURE.md

https://github.com/lutfikeskin/coi-app-tni/blob/feat/htmx-jinja-migration/docs/ROADMAP.md

# Closing Position
**The document is the evidence. The ontology defines meaning. Extractors propose candidates. The resolver establishes a draft. Review establishes truth. The policy revision becomes the system of record.**
