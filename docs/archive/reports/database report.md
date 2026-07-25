# Enterprise Insurance Policy Database Design for Personal Auto and Commercial Auto Agencies

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

## Executive summary

A production-ready agency database for Personal Auto and Commercial Auto should **not** be centered on a single `policies` table. For an agency, the stable long-lived object is the **customer/account relationship**, the externally recognizable contract is the **policy master**, the legally effective unit is the **policy term**, and the operational/audit unit is the **policy transaction**. That four-layer split is the single most important architectural decision in this domain because it cleanly supports renewals, endorsements, cancellations, reinstatements, rewrites, carrier downloads, billing differences, and future claims linkage without turning the schema into a pile of nullable columns and fragile JSON. This conclusion is reinforced both by the current repository’s evolution toward customer, policy-relationship, endorsement, and history concepts and by broader industry reference models such as ACORD P&C standards and the OMG Property & Casualty Data Model. citeturn7view0turn10view0turn10view1turn10view2turn19view1turn20search0turn20search1turn19view2

The current `lutfikeskin/coi-app-tni` repository already shows the right instincts, but it is still at an extraction-oriented, SQLite-era stage. It has a local SQLite runtime database, a `Policy` model that mixes carrier identity, term dates, insured names, address fields, status, extracted premium strings, summary coverage strings, and extraction metadata into one row; it has separate `Vehicle`, `Driver`, `Coverage`, `Customer`, `CustomerEntity`, `PolicyRelationship`, `PolicyEndorsement`, and lightweight `PolicyHistory` tables; and it uses an ontology-driven coverage registry with canonical coverage codes and policy-type constraints. Those are strong seeds, but they need to be reassembled into a more rigorous, normalized, tenant-safe production model. In particular, the repository still uses a globally unique `policy_number`, stores several monetary and coverage values as strings, mutates SQLite tables in place, and tracks history as lightweight JSON diffs rather than robust business-state lineage. citeturn3view0turn7view0turn6view1turn6view2turn12view0turn13view0

For this use case, the best default target stack is **PostgreSQL** on a managed service, with **shared-database, shared-schema multi-tenancy** enforced by `tenant_id` plus Row-Level Security, **3NF/BCNF core tables**, **append-only transaction and audit tables**, **object storage for documents**, and **JSONB only for raw external payloads and low-value carrier-specific extensions**. PostgreSQL gives you first-class row security, declarative partitioning, JSONB + GIN indexing, partial indexes, BRIN for time-correlated large tables, logical replication, and PITR-based recovery. SQL Server is a strong alternative if your environment is deeply Microsoft-centric or if native temporal tables and Always Encrypted are top priorities. Oracle becomes attractive mainly for enterprises already committed to Oracle and willing to pay for its security and flashback stack. citeturn31view0turn31view1turn31view2turn31view3turn31view4turn31view5turn31view6turn31view7turn32view0turn32view1turn32view2turn33view0turn33view1

The practical bottom line is this:

- **Use a hybrid relational model:** strongly relational for policy/account/coverage/billing/history keys; JSONB only for raw carrier/rating/extraction payloads.
- **Separate status domains:** submission status, policy-term status, transaction status, billing status, and claims status should never be one overloaded `status` column.
- **Make transactions first-class:** issuance, endorsement/policy change, renewal, cancellation, reinstatement, rewrite, and reversal should be modeled explicitly.
- **Treat PII as a design axis, not an afterthought:** at-rest encryption, field-level protection for SSN and license numbers, masking, MFA, service-provider controls, breach logging, and retention/destruction rules should be baked in from day one. citeturn27search21turn27search18turn29view0turn30view0turn28view0

## What the current repository implies

The repository is an internal Streamlit COI and policy-extraction application, explicitly described as a stable deployment copy of a larger insurance codebase. It runs locally with a runtime-created SQLite database file named `insurance_data.db`, plus extraction cache, logs, and generated PDFs. That matters because it signals the present system is optimized for internal workflow and document extraction, not yet for enterprise policy administration, multi-tenant security, or large-scale transaction history. citeturn3view0

The current schema centers on `Customer`, `CustomerEntity`, `Policy`, `Vehicle`, `Driver`, `AdditionalInterest`, `Coverage`, `PolicyRelationship`, `PolicyEndorsement`, `ApiUsage`, and `AppEvent`. The `Policy` row currently stores insured identity, address, carrier information, a globally unique `policy_number`, term dates, extracted premium and summary liability values, commercial elements like cargo, policy-type classification metadata, lifecycle flags, document metadata, extraction metadata, and several JSON/text extension fields. That design is sensible for extraction output, but it is too dense for a production agency system because it conflates stable identifiers, term facts, coverage summaries, and raw extraction artifacts in the same row. citeturn7view0

The migration history inside the repo is especially telling. Phase-one Alembic work added a customer layer, policy lifecycle fields, policy relationships, `field_confidences`, `document_type`, and `layout_fingerprint`. Later migrations added endorsement support and then transformed endorsement shape. The history model stores per-policy version numbers and JSON diffs. In other words, the repository is already moving toward the same architectural direction this report recommends: more explicit customer modeling, explicit lifecycle relationships, and explicit historical traceability. The next step is not to keep widening `policies`; it is to split liabilities cleanly across master, term, transaction, exposure, and integration tables. citeturn10view0turn10view1turn10view2turn6view1turn6view2

The strongest asset in the existing code is the coverage ontology and normalization work. The repo already defines canonical coverage codes such as `AUTO_LIAB_CSL`, `AUTO_LIAB_BI`, `AUTO_LIAB_PD`, `UM_BI`, `UIM_BI`, `COMP`, `COLL`, `MED_PAY`, `PIP`, `HIRED_AUTO`, `NON_OWNED_AUTO`, `GL_OCCURRENCE`, and `CARGO_LEGAL_LIAB`; it also constrains which families are allowed for `personal_auto` versus `commercial_auto`, resolves aliases, parses split-limit and CSL descriptors, and recognizes commercial-specific covered auto symbol patterns. That existing ontology should be preserved and elevated into the canonical relational design rather than discarded. citeturn12view0turn13view0

The main gaps in the current schema, from an enterprise agency perspective, are clear:

| Gap in current repo | Why it matters | Evidence |
|---|---|---|
| No explicit tenant model | Cannot safely support multiple agencies, branches, or books of business in one production database | Repo schema shows no tenant table or tenant foreign keys. citeturn7view0 |
| No policy master / term / transaction separation | Renewals and endorsements become awkward; duplicate policy numbers across terms are hard | `policies` holds both identity and term facts; `policy_number` is globally unique. citeturn7view0 |
| Coverage amounts partly denormalized into policy row | Difficult to support multiple coverage rows, schedule-specific limits, and carrier variance | `liability_limit`, `cargo_limit`, `general_liability_limit`, `um_uim_limit`, `comp_deductible`, `coll_deductible` live on `policies`. citeturn7view0 |
| No billing ledger or payment schedule model | Agency-bill vs direct-bill scenarios cannot be handled robustly | No billing or payment tables appear in current core schema. citeturn7view0 |
| No claim model | Cannot future-link claims cleanly to policy terms/exposures | Claims subject area absent from repo schema, though agency systems usually need policy, accounting, and claims context. citeturn7view0turn24search2turn24search4 |
| Documents handled as local runtime artifacts | Not suitable for enterprise retention, legal hold, dedup, search, or secure access | README notes local runtime files, extraction cache, logs, generated PDFs. citeturn3view0 |
| SQLite + in-place `ALTER TABLE` pattern | Limits concurrency, HA, robust migrations, and operational safety | `init_db` conditionally alters SQLite tables at runtime. citeturn7view0 |

## Architectural principles and the target relational model

Agency management systems are the operational hub where client, policy, accounting, and operational data come together, and they are expected to manage the end-to-end policy lifecycle across lines of business. That means the database should optimize for **service, reconciliation, reporting, downloads, and workflow continuity across carriers**, not for carrier-grade rating or claims adjudication internals. Vertafore and Applied both describe the agency system as the core record for client, policy, accounting, and lifecycle work, which is the right lens here. citeturn24search1turn24search2turn24search4

### Core modeling stance

The recommended model separates six kinds of facts:

| Fact type | Recommended entity pattern | Why |
|---|---|---|
| Agency ownership and security boundary | `tenant`, `office`, `team`, `user` | Supports multi-tenancy, branch/office segmentation, RLS, and audit scope |
| Party identity | `party`, `party_alias`, `account`, `account_party_role` | Keeps people, organizations, DBA names, spouses, households, and commercial named insureds consistent |
| Carrier/product identity | `carrier`, `carrier_product`, `carrier_connection` | Avoids repeating carrier metadata and simplifies integrations |
| Policy identity and lifecycle | `policy_master`, `policy_term`, `policy_transaction`, `policy_link` | Cleanly handles renewals, rewrites, endorsements, cancellations, reinstatements |
| Insurable exposures | `vehicle`, `driver`, `vehicle_driver_role`, `additional_interest`, `coverage_term`, `coverage_amount` | Supports both personal and commercial auto schedule complexity |
| Money and servicing | `billing_plan`, `billing_schedule_item`, `payment`, `commission_statement`, `document`, `document_link`, `claim_summary` | Matches agency operational reality |

The design aim should be **3NF in the OLTP core**, drifting into **BCNF** for many reference/master tables, with carefully chosen denormalization only in read models, materialized views, and search tables. Avoid EAV for core policy content. Use JSONB only in these places: raw carrier downloads, rating-engine request/response snapshots, OCR/extraction payloads, telematics raw payloads, and carrier-specific extensions that are too volatile or low-value to normalize immediately. PostgreSQL’s JSONB and GIN support make that hybrid strategy practical, but JSONB should complement—not replace—the relational spine. citeturn31view4turn26search1

### The most important entity split

The target model should use this hierarchy:

- **`policy_master`**: the persistent cross-term policy identity used by the agency, usually anchored to tenant, account, carrier, product, and normalized external policy number.
- **`policy_term`**: one effective term of that policy, with effective/expiration dates, status, billing mode, written premium, issuing office, and product details.
- **`policy_transaction`**: a business event that modifies a term or creates a new term, such as issuance, endorsement/policy change, renewal, cancellation, reinstatement, rewrite, reversal, or non-renewal notice.
- **`coverage_term`** and **`coverage_amount`**: canonical coverage rows for a term and optionally for a vehicle or driver, with normalized limit/deductible structures.
- **`document`** and **`document_link`**: metadata in the database, binary artifacts in object storage.

That split is conceptually aligned with both ACORD’s transaction-oriented exchange philosophy and the richer subject-area structure seen in the OMG/P&C data model and CAS PCDM reference implementation. ACORD’s P&C standards support policy and commission exchange using AL3 and XML, while OMG’s P&C model publishes conceptual, logical, and physical data-model artifacts, and CAS’s PCDM implementation spans party, account, policy, claim, insurable object, money, event, and product subject areas. citeturn20search0turn19view1turn19view2

### Why this is better than a single `policies` table

A single-table policy model fails in at least four common agency scenarios:

| Scenario | Single-table failure mode | Split-model outcome |
|---|---|---|
| Renewal | Need to overwrite dates/status or duplicate row ambiguously | New `policy_term`; stable `policy_master` remains unchanged |
| Endorsement | Hard to know whether row is current, pre-change, or post-change | New `policy_transaction`; optional change snapshot tied to term |
| Rewrite to new carrier | Old and new contracts blur together | `policy_link` records rewrite/cancel-replace relationship across masters |
| Same policy number across terms or carriers | Global uniqueness breaks | Alternate key becomes `(tenant, carrier, normalized_policy_number)` at master level, with separate term identity |

The current repo already hints at this need with `policy_relationships`, `replaced_by_policy_id`, separate `policy_endorsements`, and `policy_history`. The future-proof implementation is to formalize those concepts instead of encoding them informally. citeturn7view0turn10view0turn10view1turn10view2

### Personal Auto and Commercial Auto specifics

A strong agency schema should share one common auto core, but keep the line-specific facts explicit.

For **Personal Auto**, prioritize household and individual features: named insured, additional drivers, garaging address, lienholder/loss payee, vehicle-level physical damage, UM/UIM, Med Pay, and PIP. The repo’s current ontology already distinguishes these families cleanly and forbids cargo for personal auto, which is correct. citeturn13view0

For **Commercial Auto**, add schedule and symbol complexity: entity insureds, covered auto symbols, hired/non-owned auto, cargo, broader additional interests, larger schedules of vehicles/drivers, and carrier-specific commercial artifacts. The current repo already recognizes covered-auto-symbol audit signals and cargo as commercial-auto-relevant. In the target model, covered auto symbols should become a structured child table rather than an extracted free-text hint. citeturn12view0turn13view0

### Recommended conceptual ER structure

```mermaid
erDiagram
    TENANT ||--o{ ACCOUNT : owns
    TENANT ||--o{ PARTY : owns
    TENANT ||--o{ CARRIER_CONNECTION : configures
    ACCOUNT ||--o{ ACCOUNT_PARTY_ROLE : has
    PARTY ||--o{ ACCOUNT_PARTY_ROLE : fills

    CARRIER ||--o{ POLICY_MASTER : issues
    ACCOUNT ||--o{ POLICY_MASTER : holds
    POLICY_MASTER ||--o{ POLICY_TERM : renews_into
    POLICY_MASTER ||--o{ POLICY_LINK : relates

    POLICY_TERM ||--o{ POLICY_TRANSACTION : changes
    POLICY_TERM ||--o{ POLICY_PARTY_ROLE : involves
    PARTY ||--o{ POLICY_PARTY_ROLE : serves_as

    POLICY_TERM ||--o{ VEHICLE : schedules
    POLICY_TERM ||--o{ DRIVER : schedules
    VEHICLE ||--o{ VEHICLE_DRIVER_ROLE : assigns
    DRIVER ||--o{ VEHICLE_DRIVER_ROLE : assigns

    POLICY_TERM ||--o{ COVERAGE_TERM : contains
    VEHICLE ||--o{ COVERAGE_TERM : optionally_scopes
    DRIVER ||--o{ COVERAGE_TERM : optionally_scopes
    COVERAGE_TERM ||--o{ COVERAGE_AMOUNT : quantifies

    POLICY_TERM ||--o{ BILLING_SCHEDULE_ITEM : bills
    POLICY_TERM ||--o{ DOCUMENT_LINK : references
    DOCUMENT ||--o{ DOCUMENT_LINK : linked_to
```

A second diagram is useful because integrations and claims/audit often become the first uncontrolled schema sprawl in insurance systems:

```mermaid
erDiagram
    TENANT ||--o{ EXTERNAL_MESSAGE : receives
    CARRIER_CONNECTION ||--o{ EXTERNAL_MESSAGE : sends
    EXTERNAL_MESSAGE ||--o{ DOCUMENT : contains
    EXTERNAL_MESSAGE ||--o{ INTEGRATION_EVENT : logs

    POLICY_TRANSACTION ||--o{ AUDIT_EVENT : emits
    POLICY_TERM ||--o{ CLAIM_SUMMARY : future_links
    VEHICLE ||--o{ CLAIM_SUMMARY : may_involve
    DRIVER ||--o{ CLAIM_SUMMARY : may_involve
    DOCUMENT ||--o{ EXTRACTION_RESULT : parsed_into
```

## Keys, constraints, tenancy, history, and lifecycle

### Keys and alternate identifiers

Use **surrogate integer primary keys** for joins and replication efficiency, and **UUID public identifiers** for APIs and document-safe external exposure. Natural keys still matter, but they should be enforced as alternate unique constraints, not as the physical PK. A typical pattern is:

- `tenant_id BIGINT PRIMARY KEY`
- `tenant_uuid UUID UNIQUE`
- `policy_master_id BIGINT PRIMARY KEY`
- `UNIQUE (tenant_id, carrier_id, policy_number_normalized)`

That pattern avoids brittle joins on carrier-facing natural keys while still preventing duplicate business records. It also accommodates the real-world fact that agencies may track multiple carrier identifiers for one account or one policy family.

### Required and optional attributes

The most useful way to think about “required vs optional” is by **entity role**, not by generic nullability rules.

#### Tables that should have strongly required core attributes

| Table | Required attributes |
|---|---|
| `tenant` | tenant code, legal/display name, status, created timestamp |
| `carrier` | carrier name, normalized carrier code/NAIC when available |
| `party` | tenant, party type, display name/legal name, status |
| `account` | tenant, account type, display name, service status |
| `policy_master` | tenant, account, line of business, carrier, policy number raw + normalized |
| `policy_term` | policy master, effective date, expiration date, term status, currency, billing mode |
| `policy_transaction` | policy term, transaction type, transaction status, effective timestamp, recorded timestamp |
| `vehicle` | policy term, VIN-or-schedule identifier strategy, vehicle status |
| `driver` | policy term, person-party linkage or fallback name, driver status |
| `coverage_term` | policy term, coverage code, coverage family, scope type |
| `coverage_amount` | coverage term, amount type, value type, ordinal |
| `document` | tenant, document type, content hash, storage key, source system, created timestamp |

#### Attributes that should usually be optional

- `naic_number` for carriers outside the U.S. or when not yet matched
- driver’s license number
- SSN / tax ID
- telematics identifiers
- underwriter contact data
- lienholder finance data
- endorsements form number
- broker-of-record data
- commercial DOT / MC / fleet program identifiers
- OCR confidence, raw extraction blobs, layout fingerprints

The current repo already contains several of these as optional extracted fields, which supports the idea of preserving them but relocating them to more appropriate tables. citeturn7view0

### Multi-tenancy

The best default for an enterprise agency platform is **shared database, shared schema, mandatory `tenant_id` on every business table, plus database-enforced row security**. PostgreSQL RLS supports per-user row filtering and defaults to deny-all if RLS is enabled without a matching policy, which is exactly the kind of defense-in-depth you want in a multi-tenant agency system. SQL Server RLS is similarly strong if you choose Microsoft. citeturn31view0turn32view0

Multi-tenant design options are not equivalent. Academic work on multi-tenant databases emphasizes that mapping many single-tenant logical schemas into one physical database can create flexibility and cost advantages, but overly generic universal/pivot-table approaches can degrade performance and clarity. citeturn18search0turn18search4

| Pattern | When to use | Advantages | Costs | Recommendation |
|---|---|---|---|---|
| Shared DB, shared schema, `tenant_id` on every row | Most agencies and multi-office brokerages | Lowest operational cost, easy analytics, one migration path, easier cross-tenant ops tooling | Requires rigorous RLS, test discipline, and key design | **Default recommendation** |
| Shared DB, separate schema per tenant | Medium count of large tenants with moderate isolation needs | Better logical isolation, still shared infra | Migration complexity, schema drift risk, operational sprawl | Use only if tenant-specific customization is extreme |
| Separate DB per tenant | Very large tenants, strict contractual segregation, data residency exceptions | Strongest isolation, blast-radius control | Highest ops cost, hardest reporting, migration/tooling duplication | Reserve for premium/regulated cases only |

### Status and lifecycle modeling

Do **not** use one `status` field to represent the entire lifecycle. Instead use separate domains:

| Status domain | Example values |
|---|---|
| Submission / quote status | draft, quoted, submitted, declined, bound-pending-issue |
| Policy term status | active, future, canceled, expired, non-renewed, lapsed, rescinded |
| Transaction status | pending, posted, reversed, void |
| Billing status | open, scheduled, paid, partially-paid, waived, delinquent |
| Claim linkage status | linked, reported, closed, unknown |

At minimum, your transaction taxonomy should explicitly include **issuance, endorsement/policy change, renewal, cancellation, and reinstatement**; those categories appear in official insurance-platform and agency-system documentation. Rewrites should also be modeled explicitly, but usually via a `policy_link` plus a new issuance rather than as a mutated row on the same contract. citeturn27search21turn27search18

### Versioning, audit, and temporal history

There are three distinct questions here, and one mechanism should not be forced to answer all three:

| Need | Best mechanism |
|---|---|
| What is the legally current state of the policy? | current tables (`policy_term`, `coverage_term`, etc.) |
| What business transactions changed it? | append-only `policy_transaction` rows |
| What exactly changed in the database and when? | row-level audit / history tables |

The repo’s current `PolicyHistory` table stores version numbers and JSON diffs. That is useful, but insufficient as the only historical mechanism because agencies need both **business history** and **data-forensics history**. Temporal database research has long treated time-varying data as a distinct modeling concern, and SQL Server’s system-versioned temporal tables are a concrete modern implementation of full row history for point-in-time analysis. PostgreSQL lacks native temporal tables, so the usual recommendation is: keep current rows in normal OLTP tables, represent business lifecycle in append-only transaction tables, and maintain explicit audit/history tables via triggers or event sourcing for critical entities. citeturn6view1turn6view2turn18search1turn32view1

A practical recommendation:

- `policy_transaction` is the **business event ledger**
- `audit_event` is the **database-level who/when/what-changed log**
- optionally `policy_term_history` and `coverage_term_history` are **type-specific row-history tables**
- store **before/after JSON** in audit rows for contentious entities, but do not make JSON the only history representation
- if you choose SQL Server, temporal tables are attractive, but note Microsoft’s own limitations around constraints, partitioning behavior on history tables, and certain cascade behaviors. citeturn32view4

## Coverages, exposures, billing, documents, and integrations

### Coverage modeling

The repository’s ontology work is directionally excellent: normalized `coverage_code`, `family`, `line_of_business`, and `limit_structure` beat free-text coverage names every time. Keep that approach and push it further. Each coverage row should be canonical and scoped to one term, optionally one vehicle, and rarely one driver. Limits and deductibles should not be flattened into a dozen nullable columns if you want long-term extensibility across personal and commercial products. citeturn12view0turn13view0

Recommended pattern:

- `coverage_term`
  - `coverage_code`
  - `coverage_family`
  - `limit_structure`
  - `vehicle_id NULL`
  - `driver_id NULL`
  - `source_display_name`
  - `is_selected`
- `coverage_amount`
  - `amount_type` such as `per_person`, `per_accident`, `per_occurrence`, `aggregate`, `combined_single_limit`, `deductible`, `stated_amount`
  - `value_numeric`
  - `currency_code`
  - `value_text` for “Included”, “Statutory”, or unusual descriptors
  - `sequence_no`

This avoids the classic trap where commercial auto or exotic endorsements force endless new columns onto one `coverages` table.

Coverage modeling options are worth comparing directly:

| Option | Good | Bad | Verdict |
|---|---|---|---|
| Flattened columns on `policy_term` | Easy for a demo and for very small extraction outputs | Breaks on multiple rows, vehicle-specific coverages, commercial auto schedules | Reject |
| One `coverage` row with many nullable limit columns | Better than flattening, simple querying | Still clumsy as products diversify | Acceptable only for narrow products |
| `coverage_term` + `coverage_amount` child rows | Best extensibility, supports canonical ontology, schedule complexity, mixed value types | Slightly more joins | **Recommended** |
| EAV for everything | “Flexible” upfront | Query pain, weak integrity, poor reporting | Reject |

### Vehicles and drivers

For auto insurance, vehicles and drivers are not optional ornaments; they are first-class insurable objects and rating/service entities. Agency schemas should reflect that. The target design should include:

- `vehicle`
  - VIN, year, make, model, body type, garaging state, unit/schedule number, usage type, ownership/lease flag, covered-auto-symbol metadata for commercial
- `driver`
  - party link when known, display name fallback, license state, license number protected, DOB protected, driver status, excluded flag
- `vehicle_driver_role`
  - primary driver, occasional driver, assigned driver, operator, excluded-from-vehicle, etc.

Use VIN as a strong but not universal natural identifier. NHTSA’s VIN tooling and API reinforce that VIN is a standard vehicle identifier and that 17-character VIN decoding is operationally meaningful. For agencies, store VIN normalized and indexed, but still allow null/partial values for trailers, scheduled units, or incomplete submissions. Driver license numbers are especially sensitive and should be treated as nonpublic information. citeturn22search0turn22search3turn22search15turn29view0turn22search5

### Premiums, fees, taxes, commissions, and billing

Store money as **integer minor units** or carefully constrained `NUMERIC`, always with explicit currency. Do not store premiums as strings, which the current repo does for extraction convenience. Extracted text can be preserved in a raw field or extraction table, but the canonical premium field should be numeric. citeturn7view0

For billing, the schema should recognize that agencies may need to handle both **agency-bill** and **direct-bill** scenarios, which have different workflows and controls. Washington’s insurance regulator discusses agency-bill premium handling through a separate premium account, and commercial agency-system guidance consistently distinguishes agency-bill and direct-bill accounting treatment. citeturn27search4turn27search1turn27search7

Recommended money design:

- `policy_financial_summary`
  - written premium, full-term premium, total fees, total taxes, commission estimate
- `billing_schedule_item`
  - installment number, due date, billed amount, paid amount, status, bill mode, payee type
- `payment`
  - posted date, received date, amount, method, reference, external processor id
- `commission_statement`
  - carrier statement date, statement number, policy term, amount, reconciliation status
- `finance_charge` or `premium_finance_agreement` for agency-bill financing where relevant

### Documents and attachments

Do not store large binaries directly in the OLTP database unless you have a very specific operational reason. The better enterprise pattern is:

- metadata in `document`, `document_version`, `document_link`
- content in object storage
- SHA-256 content hash for deduplication and immutability checks
- source metadata: carrier download, upload, generated COI, rating artifact, signed application, driver list, dec page, endorsement, cancellation notice

That is especially important because the current repo already has runtime-generated PDFs, extraction caches, and local file artifacts. Those should migrate to managed object storage with retention rules, encryption, and legal-hold support. citeturn3view0

### Third-party integrations

An agency database needs to be integration-native. ACORD explicitly exists to facilitate insurance data exchange, and its P&C standards cover policy and commission data in AL3 and XML formats. Agency systems also rely on connectivity to rating, policy download, documents, and claims workflows. citeturn20search0turn20search1turn24search2turn24search4

Recommended integration tables:

- `carrier_connection`
- `external_message`
- `external_message_header`
- `external_payload`
- `rating_request`
- `rating_response`
- `telematics_device`
- `telematics_event_summary`
- `integration_event`

Design rules:

- always store the **raw inbound/outbound payload**
- always store the **canonical mapped result**
- never let the raw payload be the only source of truth for agency operations
- keep **idempotency keys**, **content hashes**, and **external correlation IDs**
- make integration tables **append-only**
- keep retry state out of business tables

For telematics, start modestly. Most agencies do not need second-by-second event storage in the core OLTP database. Store device metadata and summarized score/time-window measures relationally; send raw event streams to a separate event or lake architecture.

## Security, performance, SQL, and technology choices

### Privacy, security, and data governance

Insurance data is not merely “sensitive”; it is often explicitly regulated nonpublic information. The NAIC Insurance Data Security Model Law defines nonpublic information broadly, including combinations of identifying information with Social Security number, driver’s license number, financial account data, biometric data, and certain health-related information. It requires a risk-based information security program, retention/destruction controls, and third-party service-provider oversight, and it establishes 72-hour commissioner notification in certain cybersecurity events. The FTC Safeguards Rule similarly requires a written information security program, risk assessment, access controls, encryption, MFA, secure disposal, logging/monitoring, service-provider oversight, and an incident-response plan. NIST SP 800-122 adds the broader privacy-engineering discipline around identifying PII, applying context-based safeguards, encryption in transit, event auditing, and breach response. citeturn29view0turn30view0turn28view0

That leads to concrete database design requirements:

- encrypt backups and storage at rest
- use field-level protection or client-side encryption for SSN, driver license number, bank details, tokens, and possibly DOB
- mask sensitive columns in lower environments
- tokenize whenever full plaintext is not required
- separate “need to know” access from broad operational access
- log access to sensitive fields
- keep retention schedules per document/data type
- ensure service-provider controls for carrier/rating/document vendors
- support rapid incident investigation with immutable audit trails

A useful classification scheme is:

| Classification | Examples | Storage policy |
|---|---|---|
| Public / low sensitivity | carrier marketing names, public product catalog references | normal relational storage |
| Internal operational | policy numbers, carrier transaction IDs, workflow notes | standard app controls + encryption at rest |
| Confidential insurance data | premium, limits, claims summary, addresses | row security + role-based control + masked lower envs |
| Restricted nonpublic information | SSN, license number, bank/account info, signed forms, health snippets | strongest controls, field encryption/tokenization, access logging, limited replication |

For PostgreSQL, `pgcrypto` provides cryptographic functions, including PGP encryption functions; row security provides tenant isolation; and SSL/TLS plus PITR harden operational posture. For SQL Server, Always Encrypted can keep keys outside the database engine and reduce exposure to DBAs, although Microsoft also documents restrictions and query trade-offs unless secure enclaves are used. Oracle TDE provides strong at-rest encryption for tablespaces, columns, and backups, plus keystore integration. citeturn31view3turn31view0turn32view2turn33view0

### Performance and scalability

For OLTP performance, the database should separate **hot current-state lookups** from **cold append-only history**.

Recommended indexing strategy by access pattern:

| Access pattern | Best index pattern | Why |
|---|---|---|
| Lookup by tenant + policy number | B-tree on `(tenant_id, carrier_id, policy_number_normalized)` | High-selectivity equality lookup |
| Upcoming renewals | Partial B-tree on `(tenant_id, expiration_date)` where `term_status in ('active','future')` | Smaller index, faster renewal queries |
| Policy timeline | B-tree on `(policy_term_id, transaction_effective_at desc)` | Efficient reverse chronology |
| VIN lookup | B-tree on `(tenant_id, vin_normalized)` | Direct vehicle lookup |
| JSONB carrier payload search | GIN on `jsonb` payload column | PostgreSQL JSONB search support |
| Massive append-only events | BRIN on `created_at` or `event_at` | Very large, naturally ordered tables |
| “active only” uniqueness | Partial unique indexes | Enforce current-row constraints without overconstraining historical rows |

PostgreSQL supports these patterns natively: declarative partitioning routes rows into partitions automatically; JSONB can be indexed with GIN; partial indexes reduce unnecessary index maintenance and size; and BRIN is specifically intended for very large tables whose data correlates with physical order. citeturn31view1turn31view4turn31view5turn31view6turn26search4turn26search10

Partitioning should be used selectively:

- partition **`policy_transaction`**, **`audit_event`**, **`external_message`**, **`document_version`**, and other append-only tables by month or quarter on `recorded_at`
- do **not** partition small or medium reference tables
- do **not** over-partition `policy_master` or `account` unless scale really demands it
- if tenant skew becomes extreme, consider large-tenant isolation as a deployment choice rather than premature partition complexity

### Backup, disaster recovery, and migration safety

For PostgreSQL, the baseline DR posture should be:

- managed daily full backups
- WAL archiving + PITR
- at least one standby replica
- periodic restore drills
- documented RPO/RTO targets
- immutable backup retention for ransomware resilience

PostgreSQL’s own documentation is unambiguous: PITR requires a continuous sequence of archived WAL files that extends back at least to the start of the base backup. Logical replication is also valuable for migration, blue/green cutovers, or selected table replication because it uses a publish/subscribe model with fine-grained control. Major-version upgrades can often use `pg_upgrade`, while cross-shape migrations can use logical replication. citeturn31view2turn31view7turn25search1turn25search6

### Recommended technology stack

| RDBMS | Strengths | Weaknesses | Best fit |
|---|---|---|---|
| PostgreSQL | Strong RLS, partitioning, JSONB, GIN/BRIN, logical replication, PITR, open ecosystem, excellent cost/performance | No native system-versioned temporal tables; field encryption often needs app/extension strategy | **Best default recommendation** for most agencies citeturn31view0turn31view1turn31view2turn31view3turn31view4turn31view7 |
| SQL Server | Native RLS, system-versioned temporal tables, Always Encrypted, mature enterprise tooling | Licensing cost; some temporal and encrypted-query limitations; more Windows/Microsoft gravity | Best for Microsoft-centric enterprises citeturn32view0turn32view1turn32view2turn32view4 |
| Oracle | TDE for columns/tablespaces/backups, flashback family, deep enterprise security | High cost and complexity for most agency platforms | Best only if already an Oracle shop citeturn33view0turn33view1 |

**Recommendation:** PostgreSQL as primary OLTP store, object storage for documents, search index or warehouse for reporting/search if needed, and a separate event/log platform for high-volume telematics or integration traces.

### Sample PostgreSQL DDL for core tables

The following is intentionally compact and production-oriented. It is not the whole schema, but it shows the shape the core should take.

```sql
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE app_tenant (
    tenant_id            BIGSERIAL PRIMARY KEY,
    tenant_uuid          UUID NOT NULL DEFAULT gen_random_uuid(),
    tenant_code          TEXT NOT NULL UNIQUE,
    tenant_name          TEXT NOT NULL,
    status_code          TEXT NOT NULL CHECK (status_code IN ('active','suspended','deleted')),
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_uuid)
);

CREATE TABLE carrier (
    carrier_id           BIGSERIAL PRIMARY KEY,
    carrier_name         TEXT NOT NULL,
    naic_number          TEXT NULL,
    domicile_country     TEXT NULL,
    is_active            BOOLEAN NOT NULL DEFAULT TRUE,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (naic_number)
);

CREATE TABLE party (
    party_id             BIGSERIAL PRIMARY KEY,
    tenant_id            BIGINT NOT NULL REFERENCES app_tenant(tenant_id),
    party_uuid           UUID NOT NULL DEFAULT gen_random_uuid(),
    party_type_code      TEXT NOT NULL CHECK (party_type_code IN ('person','organization','household')),
    legal_name           TEXT NULL,
    display_name         TEXT NOT NULL,
    date_of_birth        DATE NULL,
    tax_id_encrypted     BYTEA NULL,
    email_primary        TEXT NULL,
    phone_primary        TEXT NULL,
    status_code          TEXT NOT NULL DEFAULT 'active' CHECK (status_code IN ('active','inactive','merged','deleted')),
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, party_uuid)
);

CREATE TABLE party_alias (
    party_alias_id       BIGSERIAL PRIMARY KEY,
    tenant_id            BIGINT NOT NULL REFERENCES app_tenant(tenant_id),
    party_id             BIGINT NOT NULL REFERENCES party(party_id) ON DELETE CASCADE,
    alias_type_code      TEXT NOT NULL,  -- dba, maiden_name, carrier_print_name, extraction_alias
    alias_text           TEXT NOT NULL,
    is_primary           BOOLEAN NOT NULL DEFAULT FALSE,
    source_system        TEXT NULL,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE account (
    account_id           BIGSERIAL PRIMARY KEY,
    tenant_id            BIGINT NOT NULL REFERENCES app_tenant(tenant_id),
    account_uuid         UUID NOT NULL DEFAULT gen_random_uuid(),
    account_type_code    TEXT NOT NULL CHECK (account_type_code IN ('personal','commercial')),
    display_name         TEXT NOT NULL,
    service_status_code  TEXT NOT NULL DEFAULT 'active' CHECK (service_status_code IN ('active','inactive','prospect','archived')),
    primary_office_code  TEXT NULL,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, account_uuid)
);

CREATE TABLE account_party_role (
    account_party_role_id BIGSERIAL PRIMARY KEY,
    tenant_id             BIGINT NOT NULL REFERENCES app_tenant(tenant_id),
    account_id            BIGINT NOT NULL REFERENCES account(account_id) ON DELETE CASCADE,
    party_id              BIGINT NOT NULL REFERENCES party(party_id),
    role_code             TEXT NOT NULL, -- named_insured, spouse, contact, officer
    is_primary            BOOLEAN NOT NULL DEFAULT FALSE,
    effective_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at              TIMESTAMPTZ NULL
);

CREATE TABLE policy_master (
    policy_master_id      BIGSERIAL PRIMARY KEY,
    tenant_id             BIGINT NOT NULL REFERENCES app_tenant(tenant_id),
    account_id            BIGINT NOT NULL REFERENCES account(account_id),
    carrier_id            BIGINT NULL REFERENCES carrier(carrier_id),
    lob_code              TEXT NOT NULL CHECK (lob_code IN ('personal_auto','commercial_auto')),
    product_code          TEXT NULL,
    policy_number_raw     TEXT NOT NULL,
    policy_number_normalized TEXT NOT NULL,
    writing_office_code   TEXT NULL,
    agency_servicer_user  TEXT NULL,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, carrier_id, policy_number_normalized)
);

CREATE TABLE policy_term (
    policy_term_id        BIGSERIAL PRIMARY KEY,
    tenant_id             BIGINT NOT NULL REFERENCES app_tenant(tenant_id),
    policy_master_id      BIGINT NOT NULL REFERENCES policy_master(policy_master_id) ON DELETE CASCADE,
    term_sequence_no      INTEGER NOT NULL,
    effective_date        DATE NOT NULL,
    expiration_date       DATE NOT NULL,
    term_status_code      TEXT NOT NULL CHECK (term_status_code IN
                           ('future','active','canceled','expired','non_renewed','lapsed','rescinded')),
    billing_mode_code     TEXT NOT NULL CHECK (billing_mode_code IN ('direct_bill','agency_bill','mixed')),
    written_premium_cents BIGINT NULL,
    fees_cents            BIGINT NULL,
    taxes_cents           BIGINT NULL,
    currency_code         CHAR(3) NOT NULL DEFAULT 'USD',
    issued_at             TIMESTAMPTZ NULL,
    bound_at              TIMESTAMPTZ NULL,
    source_system         TEXT NULL,
    source_payload        JSONB NULL,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (expiration_date > effective_date),
    UNIQUE (policy_master_id, term_sequence_no)
);

CREATE TABLE policy_transaction (
    policy_transaction_id BIGSERIAL PRIMARY KEY,
    tenant_id             BIGINT NOT NULL REFERENCES app_tenant(tenant_id),
    policy_term_id        BIGINT NOT NULL REFERENCES policy_term(policy_term_id) ON DELETE CASCADE,
    transaction_type_code TEXT NOT NULL CHECK (transaction_type_code IN
                           ('issuance','endorsement','renewal','cancellation','reinstatement','rewrite','reversal','non_renewal_notice')),
    transaction_status_code TEXT NOT NULL CHECK (transaction_status_code IN ('pending','posted','reversed','void')),
    transaction_effective_at TIMESTAMPTZ NOT NULL,
    recorded_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    reason_code           TEXT NULL,
    external_transaction_id TEXT NULL,
    premium_delta_cents   BIGINT NULL,
    fee_delta_cents       BIGINT NULL,
    tax_delta_cents       BIGINT NULL,
    change_summary        TEXT NULL,
    raw_payload           JSONB NULL
);

CREATE TABLE vehicle (
    vehicle_id            BIGSERIAL PRIMARY KEY,
    tenant_id             BIGINT NOT NULL REFERENCES app_tenant(tenant_id),
    policy_term_id        BIGINT NOT NULL REFERENCES policy_term(policy_term_id) ON DELETE CASCADE,
    unit_no               TEXT NULL,
    vin_raw               TEXT NULL,
    vin_normalized        TEXT NULL,
    model_year            INTEGER NULL,
    make                  TEXT NULL,
    model                 TEXT NULL,
    body_style_code       TEXT NULL,
    vehicle_use_code      TEXT NULL,
    garaging_state_code   TEXT NULL,
    ownership_code        TEXT NULL, -- owned, leased, financed
    covered_auto_symbols  TEXT NULL, -- transitional convenience; normalize later
    is_active             BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (tenant_id, policy_term_id, COALESCE(vin_normalized, unit_no))
);

CREATE TABLE driver (
    driver_id             BIGSERIAL PRIMARY KEY,
    tenant_id             BIGINT NOT NULL REFERENCES app_tenant(tenant_id),
    policy_term_id        BIGINT NOT NULL REFERENCES policy_term(policy_term_id) ON DELETE CASCADE,
    party_id              BIGINT NULL REFERENCES party(party_id),
    display_name          TEXT NOT NULL,
    license_state_code    TEXT NULL,
    license_no_encrypted  BYTEA NULL,
    date_of_birth         DATE NULL,
    driver_status_code    TEXT NOT NULL DEFAULT 'listed' CHECK (driver_status_code IN ('listed','excluded','inactive')),
    is_excluded           BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE coverage_term (
    coverage_term_id      BIGSERIAL PRIMARY KEY,
    tenant_id             BIGINT NOT NULL REFERENCES app_tenant(tenant_id),
    policy_term_id        BIGINT NOT NULL REFERENCES policy_term(policy_term_id) ON DELETE CASCADE,
    vehicle_id            BIGINT NULL REFERENCES vehicle(vehicle_id) ON DELETE CASCADE,
    driver_id             BIGINT NULL REFERENCES driver(driver_id) ON DELETE CASCADE,
    coverage_code         TEXT NOT NULL,
    coverage_family_code  TEXT NOT NULL,
    limit_structure_code  TEXT NOT NULL,
    source_display_name   TEXT NULL,
    is_selected           BOOLEAN NOT NULL DEFAULT TRUE,
    ordinal_no            INTEGER NOT NULL DEFAULT 1,
    CHECK (num_nonnulls(vehicle_id, driver_id) <= 1)
);

CREATE TABLE coverage_amount (
    coverage_amount_id    BIGSERIAL PRIMARY KEY,
    tenant_id             BIGINT NOT NULL REFERENCES app_tenant(tenant_id),
    coverage_term_id      BIGINT NOT NULL REFERENCES coverage_term(coverage_term_id) ON DELETE CASCADE,
    amount_type_code      TEXT NOT NULL, -- per_person, per_accident, csl, deductible, aggregate, stated_amount
    value_numeric         NUMERIC(18,2) NULL,
    currency_code         CHAR(3) NULL,
    value_text            TEXT NULL,
    ordinal_no            INTEGER NOT NULL DEFAULT 1,
    CHECK (value_numeric IS NOT NULL OR value_text IS NOT NULL)
);

CREATE TABLE billing_schedule_item (
    billing_schedule_item_id BIGSERIAL PRIMARY KEY,
    tenant_id             BIGINT NOT NULL REFERENCES app_tenant(tenant_id),
    policy_term_id        BIGINT NOT NULL REFERENCES policy_term(policy_term_id) ON DELETE CASCADE,
    installment_no        INTEGER NOT NULL,
    due_date              DATE NOT NULL,
    bill_mode_code        TEXT NOT NULL CHECK (bill_mode_code IN ('direct_bill','agency_bill')),
    payee_type_code       TEXT NOT NULL CHECK (payee_type_code IN ('insured','mortgagee','premium_finance_company','agency')),
    amount_due_cents      BIGINT NOT NULL,
    amount_paid_cents     BIGINT NOT NULL DEFAULT 0,
    schedule_status_code  TEXT NOT NULL CHECK (schedule_status_code IN ('scheduled','open','paid','partial','waived','delinquent')),
    external_invoice_id   TEXT NULL,
    UNIQUE (policy_term_id, installment_no)
);

CREATE INDEX ix_policy_term_active_dates
    ON policy_term (tenant_id, expiration_date)
    WHERE term_status_code IN ('future','active');

CREATE INDEX ix_policy_txn_timeline
    ON policy_transaction (policy_term_id, transaction_effective_at DESC);

CREATE INDEX ix_vehicle_vin
    ON vehicle (tenant_id, vin_normalized)
    WHERE vin_normalized IS NOT NULL;

CREATE INDEX ix_coverage_term_lookup
    ON coverage_term (policy_term_id, vehicle_id, coverage_code);

CREATE INDEX ix_policy_term_payload_gin
    ON policy_term USING GIN (source_payload);
```

### Sample query patterns

These are the highest-value query patterns to tune first:

| Use case | Query sketch | Indexes that matter |
|---|---|---|
| Find active policy by carrier + policy number | `policy_master` → current `policy_term` | unique policy master key + partial active-term index |
| Servicing by VIN | `vehicle` → `policy_term` → `account` | `(tenant_id, vin_normalized)` |
| Renewal dashboard | `policy_term` where `expiration_date between current_date and current_date + interval '60 days'` and `term_status='active'` | partial date index |
| Timeline / E&O reconstruction | `policy_transaction` ordered by `transaction_effective_at desc` | transaction timeline index |
| Coverage verification | `coverage_term` + `coverage_amount` by term and vehicle | coverage lookup index |
| Raw carrier troubleshooting | JSONB payload predicate | GIN on payload |

Example:

```sql
SELECT pm.policy_number_raw,
       pt.effective_date,
       pt.expiration_date,
       a.display_name AS account_name,
       c.carrier_name
FROM policy_master pm
JOIN policy_term pt
  ON pt.policy_master_id = pm.policy_master_id
JOIN account a
  ON a.account_id = pm.account_id
LEFT JOIN carrier c
  ON c.carrier_id = pm.carrier_id
WHERE pm.tenant_id = $1
  AND pm.policy_number_normalized = $2
  AND pt.term_status_code IN ('future','active')
ORDER BY pt.effective_date DESC
LIMIT 1;
```

## Phased migration from the current schema

### Assumptions

This plan assumes:

- the current repository is the authoritative starting schema for the app identified in the request
- the target system is an **agency** platform, not a carrier PAS
- historical extracted data must be preserved, even when relationally remapped
- carrier downloads, rating results, and documents must remain traceable to source payloads
- the future database should support both Personal Auto and Commercial Auto in one platform
- claims are a future-linked summary capability, not full adjudication/reserving on day one

### Mapping current tables to the target model

| Current repo table | Target destination | Notes |
|---|---|---|
| `customers` | `party`, `account`, `account_party_role` | Split human/organization identity from account/book-of-business container |
| `customer_entities` | `party_alias` | Preserve DBA, maiden, business aliases and extraction provenance |
| `policies` | `policy_master`, `policy_term`, `policy_financial_summary`, `document_link`, raw extraction table | Most important split |
| `policy_relationships` | `policy_link` | Keep renewal/rewrite/cancel-replace semantics explicit |
| `policy_endorsements` | `policy_transaction` plus optional endorsement detail table | Convert to first-class transaction rows |
| `vehicles` | `vehicle` | Add tenant, normalized VIN, richer status/use fields |
| `drivers` | `driver` plus optional driver-party relation | Encrypt license data in the target |
| `coverages` | `coverage_term`, `coverage_amount` | Preserve canonical coverage code/family work already done |
| `additional_interests` | `policy_party_role` or `additional_interest` subtype | Loss payee, cert holder, additional insured, etc. |
| `policy_history` | `audit_event`, typed history tables | Preserve version numbers and diffs; add stronger audit shape |
| `api_usage`, `app_events` | telemetry schema | Keep, but isolate from operational insurance schema |

### Migration phases

#### Stabilize the source

Freeze ad hoc SQLite schema mutation. Stop widening the existing `policies` table except for defect fixes. Add explicit export scripts and data-quality diagnostics for policy numbers, dates, VINs, carrier names, and coverage code mappings. The repo’s current runtime `ALTER TABLE` approach is acceptable for a local internal tool, but it should not become the long-term migration mechanism. citeturn7view0

#### Build the target in parallel

Stand up PostgreSQL and create the canonical schemas. Load code tables first: tenant, carrier, coverage reference tables, status reference values, role/reference enums. Preserve the existing repo’s coverage ontology as the seed for canonical coverage codes. citeturn12view0turn13view0

#### Backfill identity and contract layers

Load `customers` and `customer_entities` into `party`, `party_alias`, and `account`. Then split `policies` into:

- `policy_master` keyed by tenant + carrier + normalized policy number
- `policy_term` keyed by term sequence and dates
- `policy_transaction` from endorsements, lifecycle relationships, and inferred issuance rows
- raw extraction payload archive row per imported policy/document

This is where the current global unique constraint on `policy_number` should be retired in favor of a composite business key. citeturn7view0

#### Backfill exposures, coverages, and documents

Migrate vehicles and drivers next. Then map each current coverage row into canonical `coverage_term` / `coverage_amount` rows. Preserve the raw source string values alongside normalized parsed values whenever parsing confidence is less than perfect. Move local PDFs and generated documents into object storage, hashing every file before import. citeturn3view0turn12view0turn13view0

#### Dual-write or change-capture cutover

Once the new database is proven, either:

- dual-write from the application briefly, or
- capture changes from old to new if the old store remains active temporarily

If PostgreSQL is the target, logical replication is useful for staged migrations and publisher/subscriber cutovers, especially when you need fine-grained table replication rather than one big dump/restore event. citeturn31view7turn25search1

#### Reconcile and switch reads

Before cutover, run reconciliation reports on:

- policy counts by carrier and line
- active-term counts
- vehicle and driver counts
- premium totals
- endorsement counts
- document counts
- coverage family distributions

Keep the old SQLite export as a tamper-evident archival source, but move production reads and writes to the new system after reconciliation passes.

### Testing strategy

Use four categories of migration tests:

| Test type | Example |
|---|---|
| Structural | Every source table maps to a target destination; every FK resolves |
| Semantic | Coverage sums, term dates, and status mappings behave per business rules |
| Security | Tenant leakage tests under RLS; masked lower-environment exports |
| Operational | Backup restore drills, failover drills, migration rollback rehearsal |

For security and privacy testing, specifically verify:

- encrypted fields are unreadable without the right path
- row-security policies default-deny correctly
- soft-deleted and archived rows do not leak into normal workflows
- service-provider payload tables do not bypass tenant filtering
- audit trails capture sensitive access and transaction mutations

### Final recommendation

The production-ready, future-proof design for this use case is:

- **PostgreSQL**
- **shared-schema multi-tenancy with mandatory `tenant_id` and RLS**
- **policy master / term / transaction split**
- **party/account supertype + role model**
- **canonical coverage tables using the repo’s existing ontology as seed**
- **append-only transaction + audit records**
- **object storage for documents**
- **JSONB only for raw source payloads and volatile carrier/rating extensions**
- **billing modeled explicitly for both direct-bill and agency-bill realities**
- **claims carried initially as linked summaries, not full carrier-like adjudication tables**
- **phased migration in parallel, not in-place mutation of the current SQLite shape**

That design keeps what is best in the current repository—customer layering, coverage normalization, endorsement awareness, and history intent—while replacing the parts that will otherwise become long-term bottlenecks: SQLite runtime mutation, global policy-number uniqueness, string-based money fields, and the overloaded `policies` row. citeturn7view0turn10view0turn10view1turn10view2turn12view0turn13view0