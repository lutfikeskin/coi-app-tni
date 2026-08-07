-- =============================================================================
-- COI / INSURANCE DOCUMENT PLATFORM
-- SIMPLIFIED CORE POSTGRESQL SCHEMA — 31 TABLES
-- =============================================================================
--
-- Included:
--   * Multi-tenancy and application users
--   * Customer Accounts and related legal Parties
--   * Effective-dated CCM and Agent assignments
--   * PolicyMaster -> PolicyTerm -> immutable PolicyRevision
--   * Named insureds, vehicles, drivers, coverages, limits and interests
--   * Documents, extraction attempts, field evidence and human review
--   * Bitrix / CRM / carrier connection metadata and external-ID mappings
--   * Background jobs, generated artifacts and redacted audit history
--
-- Deferred:
--   * Fine-grained capability RBAC
--   * Separate Person / Organization subtype tables
--   * Party aliases and complex relationships
--   * Source-assertion merge engine
--   * Life and Health detail tables
--   * Claims, billing, payments, commissions and accounting
--   * Policy transaction ledger and standalone endorsement aggregate
--
-- Intended for a NEW PostgreSQL database. Existing data requires a separate
-- migration and reconciliation process.
-- =============================================================================

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE OR REPLACE FUNCTION normalize_identifier(value TEXT)
RETURNS TEXT
LANGUAGE SQL
IMMUTABLE
RETURNS NULL ON NULL INPUT
AS $fn$
    SELECT NULLIF(upper(regexp_replace(value, '[^A-Za-z0-9]', '', 'g')), '');
$fn$;

CREATE OR REPLACE FUNCTION normalize_vin(value TEXT)
RETURNS TEXT
LANGUAGE SQL
IMMUTABLE
RETURNS NULL ON NULL INPUT
AS $fn$
    SELECT NULLIF(upper(regexp_replace(value, '[^A-HJ-NPR-Z0-9]', '', 'g')), '');
$fn$;

CREATE OR REPLACE FUNCTION touch_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $fn$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$fn$;

CREATE OR REPLACE FUNCTION prevent_row_mutation()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $fn$
BEGIN
    RAISE EXCEPTION '% is immutable; create a new policy revision or evidence row instead',
        TG_TABLE_NAME USING ERRCODE = '55000';
END;
$fn$;

-- 1
CREATE TABLE tenants (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    code VARCHAR(64) NOT NULL UNIQUE,
    display_name VARCHAR(255) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    settings_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_tenants_status CHECK (status IN ('active','suspended','closed')),
    CONSTRAINT ck_tenants_settings CHECK (jsonb_typeof(settings_json) = 'object')
);

-- 2
CREATE TABLE app_users (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    email VARCHAR(320) NOT NULL,
    display_name VARCHAR(255),
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    google_subject VARCHAR(255) UNIQUE,
    google_issuer VARCHAR(255),
    last_login_at TIMESTAMPTZ,
    last_seen_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_app_users_status CHECK (status IN ('pending','active','denied','disabled'))
);
CREATE UNIQUE INDEX uq_app_users_email_lower ON app_users(lower(email));

-- 3
CREATE TABLE tenant_memberships (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    app_user_id BIGINT NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    role_code VARCHAR(32) NOT NULL DEFAULT 'user',
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    joined_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_tenant_memberships_user UNIQUE (tenant_id, app_user_id),
    CONSTRAINT uq_tenant_memberships_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_tenant_memberships_role CHECK (role_code IN ('admin','manager','ccm','agent','reviewer','user')),
    CONSTRAINT ck_tenant_memberships_status CHECK (status IN ('active','suspended','ended')),
    CONSTRAINT ck_tenant_memberships_dates CHECK (ended_at IS NULL OR ended_at >= joined_at)
);

-- 4
CREATE TABLE accounts (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    account_type VARCHAR(32) NOT NULL,
    display_name VARCHAR(255) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_accounts_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_accounts_type CHECK (account_type IN ('individual','household','business_relationship')),
    CONSTRAINT ck_accounts_status CHECK (status IN ('active','inactive','closed'))
);
CREATE INDEX ix_accounts_name ON accounts(tenant_id, upper(display_name));

-- 5
CREATE TABLE parties (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    party_type VARCHAR(32) NOT NULL,
    legal_name VARCHAR(255) NOT NULL,
    display_name VARCHAR(255),
    dba_name VARCHAR(255),
    email VARCHAR(320),
    phone VARCHAR(64),
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    details_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_parties_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_parties_type CHECK (party_type IN ('person','organization','carrier','agency')),
    CONSTRAINT ck_parties_status CHECK (status IN ('active','inactive','merged')),
    CONSTRAINT ck_parties_details CHECK (jsonb_typeof(details_json) = 'object')
);
CREATE INDEX ix_parties_legal_name ON parties(tenant_id, upper(legal_name));
CREATE INDEX ix_parties_email ON parties(tenant_id, lower(email)) WHERE email IS NOT NULL;

-- 6
CREATE TABLE party_addresses (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id BIGINT NOT NULL,
    party_id BIGINT NOT NULL,
    address_type VARCHAR(32) NOT NULL,
    line1 VARCHAR(255) NOT NULL,
    line2 VARCHAR(255),
    city VARCHAR(128),
    state_code CHAR(2),
    postal_code VARCHAR(16),
    country_code CHAR(2) NOT NULL DEFAULT 'US',
    is_primary BOOLEAN NOT NULL DEFAULT FALSE,
    effective_from TIMESTAMPTZ NOT NULL DEFAULT now(),
    effective_to TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, party_id) REFERENCES parties(tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT uq_party_addresses_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_party_addresses_type CHECK (address_type IN ('mailing','physical','business','garaging','other')),
    CONSTRAINT ck_party_addresses_dates CHECK (effective_to IS NULL OR effective_to > effective_from)
);
CREATE UNIQUE INDEX uq_party_primary_address ON party_addresses(tenant_id, party_id, address_type)
WHERE is_primary AND effective_to IS NULL;

-- 7
CREATE TABLE account_party_roles (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id BIGINT NOT NULL,
    account_id BIGINT NOT NULL,
    party_id BIGINT NOT NULL,
    role_code VARCHAR(64) NOT NULL,
    is_primary BOOLEAN NOT NULL DEFAULT FALSE,
    effective_from TIMESTAMPTZ NOT NULL DEFAULT now(),
    effective_to TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, account_id) REFERENCES accounts(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, party_id) REFERENCES parties(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_account_party_role_start UNIQUE (tenant_id, account_id, party_id, role_code, effective_from),
    CONSTRAINT ck_account_party_roles_code CHECK (role_code IN ('primary_contact','customer_person','owned_business','owner','officer','authorized_contact','other')),
    CONSTRAINT ck_account_party_roles_dates CHECK (effective_to IS NULL OR effective_to > effective_from)
);
CREATE UNIQUE INDEX uq_account_current_primary_role ON account_party_roles(tenant_id, account_id, role_code)
WHERE is_primary AND effective_to IS NULL;

-- 8
CREATE TABLE account_assignments (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id BIGINT NOT NULL,
    account_id BIGINT NOT NULL,
    membership_id BIGINT NOT NULL,
    assignment_role VARCHAR(32) NOT NULL,
    effective_from TIMESTAMPTZ NOT NULL DEFAULT now(),
    effective_to TIMESTAMPTZ,
    source_system VARCHAR(64),
    external_record_id VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, account_id) REFERENCES accounts(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, membership_id) REFERENCES tenant_memberships(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_account_assignment_start UNIQUE (tenant_id, account_id, assignment_role, effective_from),
    CONSTRAINT ck_account_assignments_role CHECK (assignment_role IN ('ccm','agent')),
    CONSTRAINT ck_account_assignments_dates CHECK (effective_to IS NULL OR effective_to > effective_from)
);
CREATE UNIQUE INDEX uq_account_current_assignment ON account_assignments(tenant_id, account_id, assignment_role)
WHERE effective_to IS NULL;
CREATE INDEX ix_account_assignments_member ON account_assignments(tenant_id, membership_id, assignment_role);

-- 9
CREATE TABLE product_families (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code VARCHAR(64) NOT NULL UNIQUE,
    name VARCHAR(128) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_product_families_status CHECK (status IN ('active','inactive'))
);

-- 10
CREATE TABLE policy_masters (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    account_id BIGINT NOT NULL,
    carrier_party_id BIGINT NOT NULL,
    product_family_id BIGINT NOT NULL REFERENCES product_families(id) ON DELETE RESTRICT,
    policy_number_raw VARCHAR(128) NOT NULL,
    policy_number_normalized TEXT GENERATED ALWAYS AS (normalize_identifier(policy_number_raw)) STORED,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, account_id) REFERENCES accounts(tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, carrier_party_id) REFERENCES parties(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_policy_masters_business_key UNIQUE (tenant_id, carrier_party_id, policy_number_normalized, product_family_id),
    CONSTRAINT uq_policy_masters_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_policy_masters_status CHECK (status IN ('active','inactive','rewritten','closed'))
);
CREATE INDEX ix_policy_masters_account ON policy_masters(tenant_id, account_id, updated_at DESC);
CREATE INDEX ix_policy_masters_number ON policy_masters(tenant_id, policy_number_normalized);

-- 11
CREATE TABLE policy_terms (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    policy_master_id BIGINT NOT NULL,
    term_sequence INTEGER NOT NULL,
    effective_date DATE NOT NULL,
    expiration_date DATE NOT NULL,
    term_status VARCHAR(32) NOT NULL DEFAULT 'future',
    written_premium_minor BIGINT,
    currency_code CHAR(3) NOT NULL DEFAULT 'USD',
    current_revision_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, policy_master_id) REFERENCES policy_masters(tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT uq_policy_terms_sequence UNIQUE (tenant_id, policy_master_id, term_sequence),
    CONSTRAINT uq_policy_terms_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_policy_terms_sequence CHECK (term_sequence > 0),
    CONSTRAINT ck_policy_terms_dates CHECK (expiration_date > effective_date),
    CONSTRAINT ck_policy_terms_status CHECK (term_status IN ('future','active','expired','cancelled','nonrenewed','lapsed','rescinded')),
    CONSTRAINT ck_policy_terms_premium CHECK (written_premium_minor IS NULL OR written_premium_minor >= 0)
);
CREATE INDEX ix_policy_terms_status_dates ON policy_terms(tenant_id, term_status, effective_date, expiration_date);

-- 12
CREATE TABLE policy_revisions (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    policy_term_id BIGINT NOT NULL,
    revision_number INTEGER NOT NULL,
    previous_revision_id BIGINT,
    snapshot_schema_version VARCHAR(64) NOT NULL,
    change_kind VARCHAR(32) NOT NULL,
    canonical_snapshot JSONB NOT NULL,
    content_hash CHAR(64) NOT NULL,
    source_document_id BIGINT,
    source_extraction_run_id BIGINT,
    actor_membership_id BIGINT,
    effective_at TIMESTAMPTZ,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, policy_term_id) REFERENCES policy_terms(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, actor_membership_id) REFERENCES tenant_memberships(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_policy_revisions_number UNIQUE (tenant_id, policy_term_id, revision_number),
    CONSTRAINT uq_policy_revisions_content UNIQUE (tenant_id, policy_term_id, content_hash),
    CONSTRAINT uq_policy_revisions_tenant_term_id UNIQUE (tenant_id, policy_term_id, id),
    CONSTRAINT uq_policy_revisions_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_policy_revisions_number CHECK (revision_number > 0),
    CONSTRAINT ck_policy_revisions_hash CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_policy_revisions_snapshot CHECK (jsonb_typeof(canonical_snapshot) = 'object'),
    CONSTRAINT ck_policy_revisions_change_kind CHECK (change_kind IN ('migration_baseline','issuance','document_update','manual_edit','correction','api_sync','cancellation','reinstatement'))
);
ALTER TABLE policy_revisions ADD CONSTRAINT fk_policy_revisions_previous_same_term
FOREIGN KEY (tenant_id, policy_term_id, previous_revision_id)
REFERENCES policy_revisions(tenant_id, policy_term_id, id)
ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE policy_terms ADD CONSTRAINT fk_policy_terms_current_revision_same_term
FOREIGN KEY (tenant_id, id, current_revision_id)
REFERENCES policy_revisions(tenant_id, policy_term_id, id)
ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX ix_policy_revisions_term_time ON policy_revisions(tenant_id, policy_term_id, recorded_at DESC);
CREATE INDEX ix_policy_revisions_snapshot_gin ON policy_revisions USING GIN(canonical_snapshot jsonb_path_ops);

-- 13
CREATE TABLE policy_revision_changes (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    policy_term_id BIGINT NOT NULL,
    from_revision_id BIGINT,
    to_revision_id BIGINT NOT NULL,
    changed_paths TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    domain_changes JSONB NOT NULL,
    json_patch JSONB,
    summary_text TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, policy_term_id, from_revision_id) REFERENCES policy_revisions(tenant_id, policy_term_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, policy_term_id, to_revision_id) REFERENCES policy_revisions(tenant_id, policy_term_id, id) ON DELETE CASCADE,
    CONSTRAINT uq_policy_revision_changes_to UNIQUE (to_revision_id),
    CONSTRAINT ck_policy_revision_changes_domain CHECK (jsonb_typeof(domain_changes) = 'array'),
    CONSTRAINT ck_policy_revision_changes_patch CHECK (json_patch IS NULL OR jsonb_typeof(json_patch) = 'array')
);
CREATE INDEX ix_policy_revision_changes_paths ON policy_revision_changes USING GIN(changed_paths);

-- 14
CREATE TABLE policy_links (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    from_master_id BIGINT NOT NULL,
    to_master_id BIGINT NOT NULL,
    link_type VARCHAR(32) NOT NULL,
    confidence VARCHAR(32) NOT NULL DEFAULT 'confirmed',
    created_by_membership_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, from_master_id) REFERENCES policy_masters(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, to_master_id) REFERENCES policy_masters(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, created_by_membership_id) REFERENCES tenant_memberships(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_policy_links UNIQUE (tenant_id, from_master_id, to_master_id, link_type),
    CONSTRAINT ck_policy_links_not_self CHECK (from_master_id <> to_master_id),
    CONSTRAINT ck_policy_links_type CHECK (link_type IN ('rewrite','cancel_replace','related')),
    CONSTRAINT ck_policy_links_confidence CHECK (confidence IN ('confirmed','suggested'))
);

-- 15
CREATE TABLE policy_party_roles (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    policy_revision_id BIGINT NOT NULL,
    party_id BIGINT NOT NULL,
    role_code VARCHAR(64) NOT NULL,
    ordinal INTEGER NOT NULL DEFAULT 1,
    is_primary BOOLEAN NOT NULL DEFAULT FALSE,
    role_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_field_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, policy_revision_id) REFERENCES policy_revisions(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, party_id) REFERENCES parties(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_policy_party_roles UNIQUE (tenant_id, policy_revision_id, party_id, role_code, ordinal),
    CONSTRAINT ck_policy_party_roles_ordinal CHECK (ordinal > 0),
    CONSTRAINT ck_policy_party_roles_code CHECK (role_code IN ('named_insured','additional_named_insured','additional_insured','policyholder','driver','lienholder','loss_payee','certificate_holder','producer','carrier','agency','other')),
    CONSTRAINT ck_policy_party_roles_payload CHECK (jsonb_typeof(role_payload) = 'object')
);
CREATE UNIQUE INDEX uq_policy_party_primary_role ON policy_party_roles(tenant_id, policy_revision_id, role_code)
WHERE is_primary;

-- 16
CREATE TABLE policy_vehicles (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    policy_revision_id BIGINT NOT NULL,
    vehicle_key VARCHAR(128) NOT NULL,
    unit_number VARCHAR(64),
    vin_raw VARCHAR(64),
    vin_normalized TEXT GENERATED ALWAYS AS (normalize_vin(vin_raw)) STORED,
    year SMALLINT,
    make VARCHAR(128),
    model VARCHAR(128),
    vehicle_type VARCHAR(128),
    body_type VARCHAR(128),
    gross_vehicle_weight INTEGER,
    usage_type VARCHAR(64),
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    source_field_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, policy_revision_id) REFERENCES policy_revisions(tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT uq_policy_vehicles_key UNIQUE (tenant_id, policy_revision_id, vehicle_key),
    CONSTRAINT uq_policy_vehicles_revision_id UNIQUE (tenant_id, policy_revision_id, id),
    CONSTRAINT ck_policy_vehicles_year CHECK (year IS NULL OR year BETWEEN 1886 AND 2200),
    CONSTRAINT ck_policy_vehicles_weight CHECK (gross_vehicle_weight IS NULL OR gross_vehicle_weight >= 0),
    CONSTRAINT ck_policy_vehicles_status CHECK (status IN ('active','removed','excluded'))
);
CREATE INDEX ix_policy_vehicles_vin ON policy_vehicles(tenant_id, vin_normalized)
WHERE vin_normalized IS NOT NULL;

-- 17
CREATE TABLE policy_drivers (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    policy_revision_id BIGINT NOT NULL,
    driver_key VARCHAR(128) NOT NULL,
    party_id BIGINT,
    display_name_snapshot VARCHAR(255),
    license_state_code CHAR(2),
    license_number_ciphertext BYTEA,
    license_number_last4 VARCHAR(4),
    birth_date DATE,
    is_excluded BOOLEAN NOT NULL DEFAULT FALSE,
    driver_status VARCHAR(32) NOT NULL DEFAULT 'active',
    source_field_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, policy_revision_id) REFERENCES policy_revisions(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, party_id) REFERENCES parties(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_policy_drivers_key UNIQUE (tenant_id, policy_revision_id, driver_key),
    CONSTRAINT uq_policy_drivers_revision_id UNIQUE (tenant_id, policy_revision_id, id),
    CONSTRAINT ck_policy_drivers_status CHECK (driver_status IN ('active','removed','excluded')),
    CONSTRAINT ck_policy_drivers_last4 CHECK (license_number_last4 IS NULL OR license_number_last4 ~ '^[A-Za-z0-9]{1,4}$')
);

-- 18
CREATE TABLE policy_coverages (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    policy_revision_id BIGINT NOT NULL,
    coverage_key VARCHAR(255) NOT NULL,
    coverage_code VARCHAR(64) NOT NULL,
    coverage_family VARCHAR(64),
    display_name VARCHAR(255),
    scope_type VARCHAR(32) NOT NULL DEFAULT 'policy',
    vehicle_id BIGINT,
    driver_id BIGINT,
    selected_flag BOOLEAN NOT NULL DEFAULT TRUE,
    limit_structure VARCHAR(32),
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_field_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, policy_revision_id) REFERENCES policy_revisions(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, policy_revision_id, vehicle_id) REFERENCES policy_vehicles(tenant_id, policy_revision_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, policy_revision_id, driver_id) REFERENCES policy_drivers(tenant_id, policy_revision_id, id) ON DELETE CASCADE,
    CONSTRAINT uq_policy_coverages_key UNIQUE (tenant_id, policy_revision_id, coverage_key),
    CONSTRAINT uq_policy_coverages_revision_id UNIQUE (tenant_id, policy_revision_id, id),
    CONSTRAINT ck_policy_coverages_scope CHECK (
        (scope_type = 'policy' AND vehicle_id IS NULL AND driver_id IS NULL)
        OR (scope_type = 'vehicle' AND vehicle_id IS NOT NULL AND driver_id IS NULL)
        OR (scope_type = 'driver' AND vehicle_id IS NULL AND driver_id IS NOT NULL)
    ),
    CONSTRAINT ck_policy_coverages_limit_structure CHECK (
        limit_structure IS NULL OR limit_structure IN ('none','single','split','csl','per_occurrence','aggregate','deductible_only','descriptor')
    ),
    CONSTRAINT ck_policy_coverages_metadata CHECK (jsonb_typeof(metadata_json) = 'object')
);
CREATE INDEX ix_policy_coverages_code ON policy_coverages(tenant_id, coverage_code, policy_revision_id);

-- 19
CREATE TABLE coverage_amounts (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id BIGINT NOT NULL,
    policy_revision_id BIGINT NOT NULL,
    policy_coverage_id BIGINT NOT NULL,
    amount_type VARCHAR(32) NOT NULL,
    amount_minor BIGINT,
    currency_code CHAR(3) NOT NULL DEFAULT 'USD',
    descriptor VARCHAR(255),
    ordinal INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, policy_revision_id, policy_coverage_id) REFERENCES policy_coverages(tenant_id, policy_revision_id, id) ON DELETE CASCADE,
    CONSTRAINT uq_coverage_amounts UNIQUE (tenant_id, policy_coverage_id, amount_type, ordinal),
    CONSTRAINT ck_coverage_amounts_type CHECK (amount_type IN ('per_person','per_accident','property_damage','per_occurrence','aggregate','combined_single_limit','deductible','stated_amount','other')),
    CONSTRAINT ck_coverage_amounts_value CHECK (amount_minor IS NULL OR amount_minor >= 0),
    CONSTRAINT ck_coverage_amounts_present CHECK (amount_minor IS NOT NULL OR descriptor IS NOT NULL),
    CONSTRAINT ck_coverage_amounts_ordinal CHECK (ordinal > 0)
);

-- 20
CREATE TABLE policy_interests (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    policy_revision_id BIGINT NOT NULL,
    interest_key VARCHAR(255) NOT NULL,
    party_id BIGINT,
    name_snapshot VARCHAR(255) NOT NULL,
    address_snapshot_json JSONB,
    interest_type VARCHAR(64) NOT NULL,
    source_field_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, policy_revision_id) REFERENCES policy_revisions(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, party_id) REFERENCES parties(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_policy_interests_key UNIQUE (tenant_id, policy_revision_id, interest_key),
    CONSTRAINT ck_policy_interests_type CHECK (interest_type IN ('additional_insured','additional_named_insured','lienholder','loss_payee','mortgagee','certificate_holder','other')),
    CONSTRAINT ck_policy_interests_address CHECK (address_snapshot_json IS NULL OR jsonb_typeof(address_snapshot_json) = 'object')
);

-- 21
CREATE TABLE documents (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    sha256 CHAR(64) NOT NULL,
    document_type VARCHAR(64) NOT NULL,
    source_channel VARCHAR(32) NOT NULL DEFAULT 'upload',
    original_filename VARCHAR(255) NOT NULL,
    mime_type VARCHAR(255) NOT NULL,
    byte_count BIGINT NOT NULL,
    storage_backend VARCHAR(64) NOT NULL,
    storage_key VARCHAR(500) NOT NULL,
    parse_status VARCHAR(32) NOT NULL DEFAULT 'received',
    review_status VARCHAR(32) NOT NULL DEFAULT 'pending',
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by_membership_id BIGINT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, created_by_membership_id) REFERENCES tenant_memberships(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_documents_tenant_hash UNIQUE (tenant_id, sha256),
    CONSTRAINT uq_documents_storage UNIQUE (tenant_id, storage_backend, storage_key),
    CONSTRAINT uq_documents_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_documents_sha CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_documents_bytes CHECK (byte_count >= 0),
    CONSTRAINT ck_documents_type CHECK (document_type IN ('declaration','application','coi','endorsement','renewal_notice','id_card','cancellation_notice','reinstatement_notice','other')),
    CONSTRAINT ck_documents_channel CHECK (source_channel IN ('upload','carrier_api','crm','generated','migration')),
    CONSTRAINT ck_documents_parse CHECK (parse_status IN ('received','queued','processing','parsed','failed','rejected')),
    CONSTRAINT ck_documents_review CHECK (review_status IN ('pending','in_review','approved','rejected','not_required')),
    CONSTRAINT ck_documents_metadata CHECK (jsonb_typeof(metadata_json) = 'object')
);
CREATE INDEX ix_documents_type_received ON documents(tenant_id, document_type, received_at DESC);

-- 22
CREATE TABLE extraction_runs (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    correlation_id UUID NOT NULL UNIQUE,
    document_id BIGINT,
    document_sha256 CHAR(64) NOT NULL,
    requested_policy_type VARCHAR(64),
    resolved_policy_type VARCHAR(64),
    extraction_goal VARCHAR(32),
    routing_source VARCHAR(64),
    status VARCHAR(32) NOT NULL DEFAULT 'started',
    contract_version VARCHAR(64),
    routing_model VARCHAR(128),
    extraction_model VARCHAR(128),
    config_fingerprint CHAR(64),
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    duration_ms INTEGER,
    input_tokens INTEGER,
    cached_input_tokens INTEGER,
    output_tokens INTEGER,
    total_tokens INTEGER,
    cost_microusd BIGINT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    error_class VARCHAR(128),
    steps_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    quality_flags_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    FOREIGN KEY (tenant_id, document_id) REFERENCES documents(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_extraction_runs_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_extraction_runs_sha CHECK (document_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_extraction_runs_status CHECK (status IN ('started','cache_hit','extracting','completed','failed','rejected','noop_matched')),
    CONSTRAINT ck_extraction_runs_goal CHECK (extraction_goal IS NULL OR extraction_goal IN ('full_policy','coi_summary','endorsement_summary')),
    CONSTRAINT ck_extraction_runs_duration CHECK (duration_ms IS NULL OR duration_ms >= 0),
    CONSTRAINT ck_extraction_runs_usage CHECK (
        COALESCE(input_tokens,0) >= 0 AND COALESCE(cached_input_tokens,0) >= 0
        AND COALESCE(output_tokens,0) >= 0 AND COALESCE(total_tokens,0) >= 0
        AND COALESCE(cost_microusd,0) >= 0 AND retry_count >= 0
    ),
    CONSTRAINT ck_extraction_runs_steps CHECK (jsonb_typeof(steps_json) = 'array'),
    CONSTRAINT ck_extraction_runs_quality CHECK (jsonb_typeof(quality_flags_json) = 'array')
);
CREATE INDEX ix_extraction_runs_document_status ON extraction_runs(tenant_id, document_sha256, status, completed_at DESC);

-- 23
CREATE TABLE extracted_fields (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    document_id BIGINT NOT NULL,
    extraction_run_id BIGINT NOT NULL,
    canonical_path TEXT NOT NULL,
    raw_label TEXT,
    raw_value JSONB,
    normalized_value JSONB,
    confidence NUMERIC(5,4),
    page_number INTEGER,
    evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, document_id) REFERENCES documents(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, extraction_run_id) REFERENCES extraction_runs(tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT uq_extracted_fields_run_path UNIQUE (tenant_id, extraction_run_id, canonical_path),
    CONSTRAINT uq_extracted_fields_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_extracted_fields_confidence CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    CONSTRAINT ck_extracted_fields_page CHECK (page_number IS NULL OR page_number > 0),
    CONSTRAINT ck_extracted_fields_evidence CHECK (jsonb_typeof(evidence_json) = 'object')
);
CREATE INDEX ix_extracted_fields_document ON extracted_fields(tenant_id, document_id, canonical_path);

-- 24
CREATE TABLE review_decisions (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    document_id BIGINT NOT NULL,
    extraction_run_id BIGINT NOT NULL,
    extracted_field_id BIGINT NOT NULL,
    reviewer_membership_id BIGINT NOT NULL,
    decision VARCHAR(32) NOT NULL,
    approved_value JSONB,
    reason_code VARCHAR(64),
    supersedes_id BIGINT,
    promoted_revision_id BIGINT,
    decided_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, document_id) REFERENCES documents(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, extraction_run_id) REFERENCES extraction_runs(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, extracted_field_id) REFERENCES extracted_fields(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, reviewer_membership_id) REFERENCES tenant_memberships(tenant_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (tenant_id, promoted_revision_id) REFERENCES policy_revisions(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_review_decisions_tenant_id UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, supersedes_id) REFERENCES review_decisions(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT ck_review_decisions_decision CHECK (decision IN ('accepted','corrected','rejected','deferred')),
    CONSTRAINT ck_review_decisions_corrected CHECK (decision <> 'corrected' OR approved_value IS NOT NULL)
);
CREATE INDEX ix_review_decisions_field_time ON review_decisions(tenant_id, extracted_field_id, decided_at DESC);

-- 25
CREATE TABLE document_links (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    document_id BIGINT NOT NULL,
    account_id BIGINT,
    party_id BIGINT,
    policy_master_id BIGINT,
    policy_term_id BIGINT,
    policy_revision_id BIGINT,
    link_role VARCHAR(32) NOT NULL DEFAULT 'evidence',
    created_by_membership_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, document_id) REFERENCES documents(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, account_id) REFERENCES accounts(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, party_id) REFERENCES parties(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, policy_master_id) REFERENCES policy_masters(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, policy_term_id) REFERENCES policy_terms(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, policy_revision_id) REFERENCES policy_revisions(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, created_by_membership_id) REFERENCES tenant_memberships(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT ck_document_links_target CHECK (num_nonnulls(account_id,party_id,policy_master_id,policy_term_id,policy_revision_id) = 1),
    CONSTRAINT ck_document_links_role CHECK (link_role IN ('source','evidence','supporting','generated_output','attachment'))
);
CREATE UNIQUE INDEX uq_document_links_target ON document_links(
    tenant_id, document_id, link_role,
    COALESCE(account_id,0), COALESCE(party_id,0), COALESCE(policy_master_id,0),
    COALESCE(policy_term_id,0), COALESCE(policy_revision_id,0)
);

ALTER TABLE policy_revisions ADD CONSTRAINT fk_policy_revisions_source_document
FOREIGN KEY (tenant_id, source_document_id) REFERENCES documents(tenant_id, id) ON DELETE RESTRICT;
ALTER TABLE policy_revisions ADD CONSTRAINT fk_policy_revisions_source_run
FOREIGN KEY (tenant_id, source_extraction_run_id) REFERENCES extraction_runs(tenant_id, id) ON DELETE RESTRICT;
ALTER TABLE policy_party_roles ADD CONSTRAINT fk_policy_party_roles_source_field
FOREIGN KEY (tenant_id, source_field_id) REFERENCES extracted_fields(tenant_id, id) ON DELETE RESTRICT;
ALTER TABLE policy_vehicles ADD CONSTRAINT fk_policy_vehicles_source_field
FOREIGN KEY (tenant_id, source_field_id) REFERENCES extracted_fields(tenant_id, id) ON DELETE RESTRICT;
ALTER TABLE policy_drivers ADD CONSTRAINT fk_policy_drivers_source_field
FOREIGN KEY (tenant_id, source_field_id) REFERENCES extracted_fields(tenant_id, id) ON DELETE RESTRICT;
ALTER TABLE policy_coverages ADD CONSTRAINT fk_policy_coverages_source_field
FOREIGN KEY (tenant_id, source_field_id) REFERENCES extracted_fields(tenant_id, id) ON DELETE RESTRICT;
ALTER TABLE policy_interests ADD CONSTRAINT fk_policy_interests_source_field
FOREIGN KEY (tenant_id, source_field_id) REFERENCES extracted_fields(tenant_id, id) ON DELETE RESTRICT;

-- 26
CREATE TABLE integration_connections (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    connection_type VARCHAR(32) NOT NULL,
    system_code VARCHAR(64) NOT NULL,
    display_name VARCHAR(255) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    secret_reference VARCHAR(500),
    configuration_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_successful_sync_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_integration_connections UNIQUE (tenant_id, system_code),
    CONSTRAINT uq_integration_connections_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_integration_connections_type CHECK (connection_type IN ('crm','carrier','document_provider','email','other')),
    CONSTRAINT ck_integration_connections_status CHECK (status IN ('active','disabled','error')),
    CONSTRAINT ck_integration_connections_config CHECK (jsonb_typeof(configuration_json) = 'object')
);

-- 27
CREATE TABLE external_identities (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    connection_id BIGINT NOT NULL,
    external_object_type VARCHAR(64) NOT NULL,
    external_id VARCHAR(255) NOT NULL,
    membership_id BIGINT,
    account_id BIGINT,
    party_id BIGINT,
    policy_master_id BIGINT,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    FOREIGN KEY (tenant_id, connection_id) REFERENCES integration_connections(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, membership_id) REFERENCES tenant_memberships(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, account_id) REFERENCES accounts(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, party_id) REFERENCES parties(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, policy_master_id) REFERENCES policy_masters(tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT uq_external_identities_external UNIQUE (tenant_id, connection_id, external_object_type, external_id),
    CONSTRAINT ck_external_identities_target CHECK (num_nonnulls(membership_id,account_id,party_id,policy_master_id) = 1),
    CONSTRAINT ck_external_identities_status CHECK (status IN ('active','inactive','superseded')),
    CONSTRAINT ck_external_identities_metadata CHECK (jsonb_typeof(metadata_json) = 'object')
);

-- 28
CREATE TABLE integration_sync_runs (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    connection_id BIGINT NOT NULL,
    idempotency_key VARCHAR(255) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'started',
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    fetched_count INTEGER NOT NULL DEFAULT 0,
    matched_count INTEGER NOT NULL DEFAULT 0,
    applied_count INTEGER NOT NULL DEFAULT 0,
    unchanged_count INTEGER NOT NULL DEFAULT 0,
    review_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    error_summary TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    FOREIGN KEY (tenant_id, connection_id) REFERENCES integration_connections(tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT uq_integration_sync_runs_idempotency UNIQUE (tenant_id, connection_id, idempotency_key),
    CONSTRAINT ck_integration_sync_runs_status CHECK (status IN ('started','completed','partial','failed','cancelled')),
    CONSTRAINT ck_integration_sync_runs_counts CHECK (
        fetched_count >= 0 AND matched_count >= 0 AND applied_count >= 0
        AND unchanged_count >= 0 AND review_count >= 0 AND failed_count >= 0
    ),
    CONSTRAINT ck_integration_sync_runs_metadata CHECK (jsonb_typeof(metadata_json) = 'object')
);

-- 29
CREATE TABLE jobs (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    job_type VARCHAR(100) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'queued',
    request_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    request_fingerprint CHAR(64) NOT NULL,
    idempotency_key VARCHAR(255),
    actor_membership_id BIGINT,
    progress_current INTEGER NOT NULL DEFAULT 0,
    progress_total INTEGER,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    lease_owner VARCHAR(128),
    lease_token UUID,
    lease_expires_at TIMESTAMPTZ,
    heartbeat_at TIMESTAMPTZ,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    cancellation_requested BOOLEAN NOT NULL DEFAULT FALSE,
    result_summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    error_code VARCHAR(100),
    error_detail TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, actor_membership_id) REFERENCES tenant_memberships(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_jobs_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_jobs_status CHECK (status IN ('queued','running','succeeded','failed','cancelled','retry_wait')),
    CONSTRAINT ck_jobs_attempts CHECK (attempt_count >= 0 AND max_attempts > 0),
    CONSTRAINT ck_jobs_progress CHECK (progress_current >= 0 AND (progress_total IS NULL OR progress_total >= progress_current)),
    CONSTRAINT ck_jobs_request CHECK (jsonb_typeof(request_json) = 'object'),
    CONSTRAINT ck_jobs_result CHECK (jsonb_typeof(result_summary_json) = 'object')
);
CREATE UNIQUE INDEX uq_jobs_idempotency ON jobs(tenant_id, COALESCE(actor_membership_id,0), idempotency_key)
WHERE idempotency_key IS NOT NULL;
CREATE INDEX ix_jobs_claim ON jobs(tenant_id, status, available_at, created_at);
CREATE INDEX ix_jobs_lease_expiry ON jobs(lease_expires_at) WHERE lease_expires_at IS NOT NULL;

-- 30
CREATE TABLE artifacts (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL,
    job_id BIGINT,
    result_slot VARCHAR(64),
    kind VARCHAR(100) NOT NULL,
    purpose VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'ready',
    storage_backend VARCHAR(64) NOT NULL,
    storage_key VARCHAR(500) NOT NULL,
    content_type VARCHAR(255) NOT NULL,
    filename VARCHAR(255) NOT NULL,
    byte_count BIGINT NOT NULL,
    sha256 CHAR(64) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ready_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    deleted_at TIMESTAMPTZ,
    FOREIGN KEY (tenant_id, job_id) REFERENCES jobs(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_artifacts_storage UNIQUE (tenant_id, storage_backend, storage_key),
    CONSTRAINT uq_artifacts_job_slot UNIQUE (job_id, result_slot),
    CONSTRAINT ck_artifacts_status CHECK (status IN ('pending','ready','expired','deleted','delete_failed')),
    CONSTRAINT ck_artifacts_bytes CHECK (byte_count >= 0),
    CONSTRAINT ck_artifacts_sha CHECK (sha256 ~ '^[0-9a-f]{64}$')
);
CREATE INDEX ix_artifacts_status ON artifacts(tenant_id, status, created_at DESC);

-- 31
CREATE TABLE audit_events (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    tenant_id BIGINT NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor_membership_id BIGINT,
    action VARCHAR(100) NOT NULL,
    category VARCHAR(64) NOT NULL,
    outcome VARCHAR(32) NOT NULL,
    correlation_id UUID,
    object_type VARCHAR(64),
    object_public_id UUID,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    FOREIGN KEY (tenant_id, actor_membership_id) REFERENCES tenant_memberships(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT ck_audit_events_outcome CHECK (outcome IN ('success','failure','denied','cancelled')),
    CONSTRAINT ck_audit_events_metadata CHECK (jsonb_typeof(metadata_json) = 'object')
);
CREATE INDEX ix_audit_events_tenant_time ON audit_events(tenant_id, occurred_at DESC);
CREATE INDEX ix_audit_events_object ON audit_events(tenant_id, object_type, object_public_id);

CREATE VIEW current_policy_revisions AS
SELECT
    pm.tenant_id,
    pm.id AS policy_master_id,
    pm.public_id AS policy_public_id,
    pm.account_id,
    pm.carrier_party_id,
    pm.product_family_id,
    pm.policy_number_raw,
    pm.policy_number_normalized,
    pt.id AS policy_term_id,
    pt.public_id AS policy_term_public_id,
    pt.term_sequence,
    pt.effective_date,
    pt.expiration_date,
    pt.term_status,
    pt.written_premium_minor,
    pt.currency_code,
    pr.id AS policy_revision_id,
    pr.public_id AS policy_revision_public_id,
    pr.revision_number,
    pr.snapshot_schema_version,
    pr.change_kind,
    pr.canonical_snapshot,
    pr.content_hash,
    pr.effective_at,
    pr.recorded_at
FROM policy_masters pm
JOIN policy_terms pt
  ON pt.tenant_id = pm.tenant_id
 AND pt.policy_master_id = pm.id
JOIN policy_revisions pr
  ON pr.tenant_id = pt.tenant_id
 AND pr.id = pt.current_revision_id;

CREATE VIEW active_account_assignments AS
SELECT aa.*
FROM account_assignments aa
WHERE aa.effective_from <= now()
  AND (aa.effective_to IS NULL OR aa.effective_to > now());

CREATE VIEW policy_search_index AS
SELECT
    cpr.tenant_id,
    cpr.policy_master_id,
    cpr.policy_public_id,
    cpr.policy_term_id,
    cpr.policy_revision_id,
    cpr.account_id,
    a.display_name AS account_display_name,
    cpr.policy_number_raw,
    cpr.policy_number_normalized,
    cpr.term_status,
    cpr.effective_date,
    cpr.expiration_date,
    cpr.recorded_at,
    COALESCE(string_agg(DISTINCT COALESCE(named_party.display_name, named_party.legal_name), ' | '), '') AS insured_names,
    COALESCE(string_agg(DISTINCT pv.vin_normalized, ' | ') FILTER (WHERE pv.vin_normalized IS NOT NULL), '') AS vehicle_vins,
    COALESCE(string_agg(DISTINCT pi.name_snapshot, ' | '), '') AS interest_names
FROM current_policy_revisions cpr
JOIN accounts a ON a.tenant_id = cpr.tenant_id AND a.id = cpr.account_id
LEFT JOIN policy_party_roles ppr
  ON ppr.tenant_id = cpr.tenant_id
 AND ppr.policy_revision_id = cpr.policy_revision_id
 AND ppr.role_code IN ('named_insured','additional_named_insured')
LEFT JOIN parties named_party
  ON named_party.tenant_id = ppr.tenant_id
 AND named_party.id = ppr.party_id
LEFT JOIN policy_vehicles pv
  ON pv.tenant_id = cpr.tenant_id
 AND pv.policy_revision_id = cpr.policy_revision_id
LEFT JOIN policy_interests pi
  ON pi.tenant_id = cpr.tenant_id
 AND pi.policy_revision_id = cpr.policy_revision_id
GROUP BY
    cpr.tenant_id, cpr.policy_master_id, cpr.policy_public_id,
    cpr.policy_term_id, cpr.policy_revision_id, cpr.account_id,
    a.display_name, cpr.policy_number_raw, cpr.policy_number_normalized,
    cpr.term_status, cpr.effective_date, cpr.expiration_date, cpr.recorded_at;

CREATE OR REPLACE FUNCTION promote_policy_revision(
    p_tenant_id BIGINT,
    p_policy_term_id BIGINT,
    p_policy_revision_id BIGINT
)
RETURNS VOID
LANGUAGE plpgsql
AS $fn$
DECLARE
    revision_term_id BIGINT;
BEGIN
    SELECT policy_term_id INTO revision_term_id
    FROM policy_revisions
    WHERE tenant_id = p_tenant_id AND id = p_policy_revision_id;

    IF revision_term_id IS NULL THEN
        RAISE EXCEPTION 'Policy revision % does not exist in tenant %', p_policy_revision_id, p_tenant_id;
    END IF;

    IF revision_term_id <> p_policy_term_id THEN
        RAISE EXCEPTION 'Policy revision % belongs to term %, not term %', p_policy_revision_id, revision_term_id, p_policy_term_id;
    END IF;

    UPDATE policy_terms
    SET current_revision_id = p_policy_revision_id,
        updated_at = now()
    WHERE tenant_id = p_tenant_id AND id = p_policy_term_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Policy term % does not exist in tenant %', p_policy_term_id, p_tenant_id;
    END IF;
END;
$fn$;

DO $block$
DECLARE table_name TEXT;
BEGIN
    FOREACH table_name IN ARRAY ARRAY[
        'tenants','app_users','tenant_memberships','accounts','parties',
        'party_addresses','policy_masters','policy_terms','documents',
        'integration_connections','jobs'
    ]
    LOOP
        EXECUTE format(
            'CREATE TRIGGER trg_%I_touch_updated_at BEFORE UPDATE ON %I '
            'FOR EACH ROW EXECUTE FUNCTION touch_updated_at()',
            table_name, table_name
        );
    END LOOP;
END;
$block$;

DO $block$
DECLARE table_name TEXT;
BEGIN
    FOREACH table_name IN ARRAY ARRAY[
        'policy_revisions','policy_revision_changes','policy_party_roles',
        'policy_vehicles','policy_drivers','policy_coverages','coverage_amounts',
        'policy_interests','extracted_fields','review_decisions','audit_events'
    ]
    LOOP
        EXECUTE format(
            'CREATE TRIGGER trg_%I_immutable BEFORE UPDATE OR DELETE ON %I '
            'FOR EACH ROW EXECUTE FUNCTION prevent_row_mutation()',
            table_name, table_name
        );
    END LOOP;
END;
$block$;

INSERT INTO product_families(code, name)
VALUES
    ('personal_auto','Personal Auto'),
    ('commercial_auto','Commercial Auto'),
    ('life','Life'),
    ('health','Health')
ON CONFLICT (code) DO NOTHING;

COMMIT;

-- Application rules:
-- * Account = customer profile / servicing relationship.
-- * Party = actual person, business, carrier or agency.
-- * account_assignments stores responsible CCM and Agent.
-- * PolicyMaster = stable contract identity.
-- * PolicyTerm = renewal/effective period.
-- * PolicyRevision = immutable canonical policy state.
-- * Every vehicle, driver, coverage and interest belongs to a revision.
-- * Endorsements and declaration updates create revisions.
-- * Exact no-op extraction creates provenance but no revision.
-- * API tokens are not stored here; use secret_reference to a secret manager.
-- * Money is stored in integer minor units: 100000 = USD 1,000.00.
