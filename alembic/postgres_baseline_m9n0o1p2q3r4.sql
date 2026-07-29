--
-- PostgreSQL database dump
--

\restrict mw3PfYsEj4KUfwzrKdJGVgxh9V2TIGNrEt8Hln7YtKClClgDhLU6cc2jBFIeOCH

-- Dumped from database version 15.18 (Homebrew)
-- Dumped by pg_dump version 15.18 (Homebrew)

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: account_assignment_decisions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.account_assignment_decisions (
    id integer NOT NULL,
    tenant_id integer NOT NULL,
    policy_id integer NOT NULL,
    account_id integer,
    customer_id integer,
    action character varying NOT NULL,
    evidence_categories json NOT NULL,
    actor_id integer,
    correlation_id character varying,
    idempotency_key character varying NOT NULL,
    request_fingerprint character varying(64) NOT NULL,
    supersedes_id integer,
    created_at timestamp without time zone NOT NULL
);


--
-- Name: account_assignment_decisions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.account_assignment_decisions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: account_assignment_decisions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.account_assignment_decisions_id_seq OWNED BY public.account_assignment_decisions.id;


--
-- Name: account_party_roles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.account_party_roles (
    id integer NOT NULL,
    tenant_id integer NOT NULL,
    account_id integer NOT NULL,
    party_id integer NOT NULL,
    role_code character varying NOT NULL,
    is_primary boolean,
    effective_at timestamp without time zone,
    ended_at timestamp without time zone
);


--
-- Name: account_party_roles_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.account_party_roles_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: account_party_roles_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.account_party_roles_id_seq OWNED BY public.account_party_roles.id;


--
-- Name: accounts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.accounts (
    id integer NOT NULL,
    tenant_id integer NOT NULL,
    account_type character varying NOT NULL,
    display_name character varying NOT NULL,
    status character varying NOT NULL,
    created_at timestamp without time zone,
    updated_at timestamp without time zone
);


--
-- Name: accounts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.accounts_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: accounts_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.accounts_id_seq OWNED BY public.accounts.id;


--
-- Name: additional_interests; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.additional_interests (
    id integer NOT NULL,
    policy_id integer,
    name character varying,
    address character varying,
    interest_type character varying
);


--
-- Name: additional_interests_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.additional_interests_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: additional_interests_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.additional_interests_id_seq OWNED BY public.additional_interests.id;


--
-- Name: alembic_version; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);


--
-- Name: api_usage; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.api_usage (
    id integer NOT NULL,
    "timestamp" timestamp without time zone,
    model_name character varying,
    input_tokens integer,
    cached_input_tokens integer,
    output_tokens integer,
    total_tokens integer,
    cost double precision,
    status character varying,
    request_type character varying,
    correlation_id character varying,
    error_message text,
    latency_ms integer
);


--
-- Name: api_usage_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.api_usage_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: api_usage_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.api_usage_id_seq OWNED BY public.api_usage.id;


--
-- Name: app_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.app_events (
    id integer NOT NULL,
    "timestamp" timestamp without time zone,
    event_name character varying NOT NULL,
    category character varying,
    status character varying,
    correlation_id character varying,
    object_type character varying,
    object_id character varying,
    duration_ms integer,
    count_value integer,
    value_float double precision,
    message text,
    metadata_json json
);


--
-- Name: app_events_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.app_events_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: app_events_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.app_events_id_seq OWNED BY public.app_events.id;


--
-- Name: app_users; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.app_users (
    id integer NOT NULL,
    email character varying NOT NULL,
    name character varying,
    domain character varying,
    role character varying NOT NULL,
    status character varying NOT NULL,
    approved_by character varying,
    approved_at timestamp without time zone,
    created_at timestamp without time zone,
    updated_at timestamp without time zone,
    last_login_at timestamp without time zone,
    last_seen_at timestamp without time zone,
    google_subject character varying,
    google_issuer character varying
);


--
-- Name: app_users_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.app_users_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: app_users_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.app_users_id_seq OWNED BY public.app_users.id;


--
-- Name: artifacts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.artifacts (
    id integer NOT NULL,
    artifact_uuid character varying(36) NOT NULL,
    job_id integer NOT NULL,
    result_slot character varying(50) NOT NULL,
    kind character varying(100) NOT NULL,
    purpose character varying(32) NOT NULL,
    status character varying(32) NOT NULL,
    storage_backend character varying(50) NOT NULL,
    storage_key character varying(500) NOT NULL,
    content_type character varying(255) NOT NULL,
    filename character varying(255) NOT NULL,
    byte_count integer NOT NULL,
    sha256 character varying(64) NOT NULL,
    policy_id integer,
    created_at timestamp without time zone NOT NULL,
    ready_at timestamp without time zone,
    expires_at timestamp without time zone,
    deleted_at timestamp without time zone,
    delete_error_code character varying(100),
    CONSTRAINT ck_artifacts_byte_count_nonnegative CHECK ((byte_count >= 0))
);


--
-- Name: artifacts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.artifacts_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: artifacts_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.artifacts_id_seq OWNED BY public.artifacts.id;


--
-- Name: audit_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.audit_events (
    id integer NOT NULL,
    event_uuid character varying(36) NOT NULL,
    "timestamp" timestamp without time zone NOT NULL,
    actor_user_id integer,
    actor_email character varying,
    actor_role character varying,
    action character varying NOT NULL,
    category character varying NOT NULL,
    outcome character varying NOT NULL,
    correlation_id character varying,
    object_type character varying,
    object_id character varying,
    metadata_json json
);


--
-- Name: audit_events_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.audit_events_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: audit_events_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.audit_events_id_seq OWNED BY public.audit_events.id;


--
-- Name: coi_email_operations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.coi_email_operations (
    id integer NOT NULL,
    operation_uuid character varying(36) NOT NULL,
    batch_uuid character varying(36),
    policy_id integer,
    actor_user_id integer,
    sender_email character varying NOT NULL,
    holder_name character varying,
    recipients_json json NOT NULL,
    allow_blank_recipient boolean NOT NULL,
    subject character varying NOT NULL,
    body_text text NOT NULL,
    attachment_filename character varying NOT NULL,
    attachment_pdf bytea,
    attachment_sha256 character varying(64) NOT NULL,
    attachment_bytes integer NOT NULL,
    message_id_header character varying NOT NULL,
    status character varying NOT NULL,
    attempt_count integer NOT NULL,
    provider_draft_id character varying,
    provider_message_id character varying,
    provider_url text,
    error_code character varying,
    error_message text,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    started_at timestamp without time zone,
    completed_at timestamp without time zone,
    attachment_expires_at timestamp without time zone NOT NULL
);


--
-- Name: coi_email_operations_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.coi_email_operations_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: coi_email_operations_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.coi_email_operations_id_seq OWNED BY public.coi_email_operations.id;


--
-- Name: coverages; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.coverages (
    id integer NOT NULL,
    policy_id integer,
    vehicle_id integer,
    type character varying,
    coverage_code character varying,
    family character varying,
    per_person integer,
    per_accident integer,
    per_occurrence integer,
    combined_single_limit integer,
    aggregate integer,
    limit_per_person integer,
    limit_per_accident integer,
    limit_property_damage integer,
    deductible integer,
    limit_descriptor character varying
);


--
-- Name: coverages_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.coverages_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: coverages_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.coverages_id_seq OWNED BY public.coverages.id;


--
-- Name: customer_entities; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_entities (
    id integer NOT NULL,
    customer_id integer,
    entity_name character varying NOT NULL,
    entity_type character varying,
    is_primary boolean,
    source character varying,
    first_seen timestamp without time zone
);


--
-- Name: customer_entities_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.customer_entities_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: customer_entities_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.customer_entities_id_seq OWNED BY public.customer_entities.id;


--
-- Name: customers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customers (
    id integer NOT NULL,
    full_name character varying NOT NULL,
    primary_email character varying,
    primary_phone character varying,
    needs_real_name_entry boolean,
    party_id integer,
    account_id integer,
    created_at timestamp without time zone,
    version integer DEFAULT 1 NOT NULL
);


--
-- Name: customers_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.customers_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: customers_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.customers_id_seq OWNED BY public.customers.id;


--
-- Name: documents; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.documents (
    id integer NOT NULL,
    tenant_id integer NOT NULL,
    sha256 character varying NOT NULL,
    document_type character varying NOT NULL,
    source_channel character varying NOT NULL,
    storage_path character varying,
    parse_status character varying NOT NULL,
    review_status character varying NOT NULL,
    received_at timestamp without time zone,
    policy_id integer,
    policy_term_id integer
);


--
-- Name: documents_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.documents_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: documents_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.documents_id_seq OWNED BY public.documents.id;


--
-- Name: drivers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.drivers (
    id integer NOT NULL,
    policy_id integer,
    full_name character varying,
    license_number character varying,
    is_excluded boolean
);


--
-- Name: drivers_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.drivers_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: drivers_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.drivers_id_seq OWNED BY public.drivers.id;


--
-- Name: external_premium_snapshots; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.external_premium_snapshots (
    id integer NOT NULL,
    policy_id integer NOT NULL,
    integration character varying NOT NULL,
    external_deal_id character varying,
    premium character varying,
    premium_amount character varying,
    premium_currency character varying(3),
    match_status character varying,
    applied_to_policy boolean NOT NULL,
    sync_run_id integer,
    synced_at timestamp without time zone NOT NULL
);


--
-- Name: external_premium_snapshots_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.external_premium_snapshots_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: external_premium_snapshots_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.external_premium_snapshots_id_seq OWNED BY public.external_premium_snapshots.id;


--
-- Name: extracted_fields; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.extracted_fields (
    id integer NOT NULL,
    document_id integer NOT NULL,
    extraction_run_id integer,
    field_name character varying NOT NULL,
    raw_value json,
    normalized_value json,
    confidence character varying,
    provenance json,
    human_corrected boolean
);


--
-- Name: extracted_fields_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.extracted_fields_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: extracted_fields_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.extracted_fields_id_seq OWNED BY public.extracted_fields.id;


--
-- Name: extraction_runs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.extraction_runs (
    id integer NOT NULL,
    tenant_id integer NOT NULL,
    correlation_id character varying NOT NULL,
    document_sha256 character varying NOT NULL,
    requested_policy_type character varying,
    resolved_policy_type character varying,
    document_type character varying,
    extraction_goal character varying,
    routing_source character varying,
    source character varying,
    status character varying NOT NULL,
    contract_version character varying,
    routing_model character varying,
    extraction_model character varying,
    config_fingerprint character varying,
    started_at timestamp without time zone NOT NULL,
    completed_at timestamp without time zone,
    duration_ms integer,
    input_tokens integer,
    cached_input_tokens integer,
    output_tokens integer,
    total_tokens integer,
    cost double precision,
    retry_count integer NOT NULL,
    error_class character varying,
    steps_json json,
    quality_flags_json json,
    document_id integer,
    policy_id integer
);


--
-- Name: extraction_runs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.extraction_runs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: extraction_runs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.extraction_runs_id_seq OWNED BY public.extraction_runs.id;


--
-- Name: gmail_oauth_credentials; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.gmail_oauth_credentials (
    id integer NOT NULL,
    app_user_id integer NOT NULL,
    authorized_email character varying NOT NULL,
    google_subject character varying NOT NULL,
    encrypted_refresh_token bytea NOT NULL,
    granted_scopes json NOT NULL,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    last_refreshed_at timestamp without time zone,
    invalidated_at timestamp without time zone,
    invalid_reason character varying
);


--
-- Name: gmail_oauth_credentials_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.gmail_oauth_credentials_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: gmail_oauth_credentials_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.gmail_oauth_credentials_id_seq OWNED BY public.gmail_oauth_credentials.id;


--
-- Name: integration_sync_runs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.integration_sync_runs (
    id integer NOT NULL,
    integration character varying NOT NULL,
    started_at timestamp without time zone NOT NULL,
    finished_at timestamp without time zone,
    status character varying NOT NULL,
    fetched integer NOT NULL,
    auto_matched integer NOT NULL,
    updated integer NOT NULL,
    unchanged integer NOT NULL,
    skipped_protected integer NOT NULL,
    needs_review integer NOT NULL,
    no_match integer NOT NULL,
    failed integer NOT NULL,
    error_summary text,
    metadata_json json
);


--
-- Name: integration_sync_runs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.integration_sync_runs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: integration_sync_runs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.integration_sync_runs_id_seq OWNED BY public.integration_sync_runs.id;


--
-- Name: job_outbox; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.job_outbox (
    id integer NOT NULL,
    message_uuid character varying(36) NOT NULL,
    job_id integer NOT NULL,
    topic character varying(100) NOT NULL,
    payload_json json NOT NULL,
    status character varying(32) NOT NULL,
    attempt_count integer NOT NULL,
    available_at timestamp without time zone NOT NULL,
    lease_owner character varying(128),
    lease_token character varying(36),
    lease_expires_at timestamp without time zone,
    last_error_code character varying(100),
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    dispatched_at timestamp without time zone,
    CONSTRAINT ck_job_outbox_attempt_count_nonnegative CHECK ((attempt_count >= 0))
);


--
-- Name: job_outbox_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.job_outbox_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: job_outbox_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.job_outbox_id_seq OWNED BY public.job_outbox.id;


--
-- Name: jobs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.jobs (
    id integer NOT NULL,
    job_uuid character varying(36) NOT NULL,
    job_type character varying(100) NOT NULL,
    status character varying(32) NOT NULL,
    request_json json NOT NULL,
    request_fingerprint character varying(64) NOT NULL,
    idempotency_key character varying(128),
    actor_user_id integer,
    progress_current integer NOT NULL,
    progress_total integer,
    attempt_count integer NOT NULL,
    max_attempts integer NOT NULL,
    available_at timestamp without time zone NOT NULL,
    lease_owner character varying(128),
    lease_token character varying(36),
    lease_expires_at timestamp without time zone,
    heartbeat_at timestamp without time zone,
    started_at timestamp without time zone,
    finished_at timestamp without time zone,
    cancellation_requested boolean NOT NULL,
    result_summary_json json NOT NULL,
    error_code character varying(100),
    error_detail text,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    CONSTRAINT ck_jobs_attempt_count_nonnegative CHECK ((attempt_count >= 0)),
    CONSTRAINT ck_jobs_progress_bounds CHECK (((progress_total IS NULL) OR (progress_total >= progress_current))),
    CONSTRAINT ck_jobs_progress_current_nonnegative CHECK ((progress_current >= 0))
);


--
-- Name: jobs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.jobs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: jobs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.jobs_id_seq OWNED BY public.jobs.id;


--
-- Name: oauth_states; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.oauth_states (
    id integer NOT NULL,
    state character varying NOT NULL,
    email character varying NOT NULL,
    purpose character varying NOT NULL,
    redirect_after character varying,
    code_verifier text,
    app_user_id integer,
    web_session_id integer,
    created_at timestamp without time zone,
    expires_at timestamp without time zone NOT NULL,
    consumed_at timestamp without time zone
);


--
-- Name: oauth_states_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.oauth_states_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: oauth_states_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.oauth_states_id_seq OWNED BY public.oauth_states.id;


--
-- Name: parties; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.parties (
    id integer NOT NULL,
    tenant_id integer NOT NULL,
    party_type character varying NOT NULL,
    legal_name character varying NOT NULL,
    display_name character varying NOT NULL,
    status character varying NOT NULL,
    created_at timestamp without time zone,
    updated_at timestamp without time zone
);


--
-- Name: parties_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.parties_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: parties_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.parties_id_seq OWNED BY public.parties.id;


--
-- Name: party_aliases; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.party_aliases (
    id integer NOT NULL,
    tenant_id integer NOT NULL,
    party_id integer NOT NULL,
    alias_type character varying NOT NULL,
    alias_text character varying NOT NULL,
    is_primary boolean,
    source character varying,
    first_seen timestamp without time zone
);


--
-- Name: party_aliases_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.party_aliases_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: party_aliases_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.party_aliases_id_seq OWNED BY public.party_aliases.id;


--
-- Name: policies; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.policies (
    id integer NOT NULL,
    customer_id integer,
    account_id integer,
    policy_master_id integer,
    policy_term_id integer,
    carrier_name character varying,
    underwriter_name character varying,
    naic_number character varying,
    policy_number character varying NOT NULL,
    effective_date date,
    expiration_date date,
    account_type character varying,
    insured_name character varying,
    business_name character varying,
    insured_address character varying,
    insured_city character varying,
    insured_state_code character varying,
    insured_zip character varying,
    premium character varying,
    premium_amount character varying,
    premium_currency character varying(3),
    premium_source character varying,
    premium_synced_at timestamp without time zone,
    premium_match_status character varying,
    bitrix_deal_id character varying,
    bitrix_premium character varying,
    bitrix_premium_amount character varying,
    bitrix_premium_currency character varying(3),
    state character varying,
    financial_responsibility_name character varying,
    has_full_collision boolean,
    policy_type character varying,
    classification_confidence character varying,
    classification_signals character varying,
    has_general_liability boolean,
    has_auto_liability boolean,
    status character varying,
    policy_status character varying,
    replaced_by_policy_id integer,
    field_confidences json,
    premium_audit_flag character varying,
    document_type character varying,
    policy_data_source character varying,
    layout_fingerprint character varying,
    created_at timestamp without time zone,
    updated_at timestamp without time zone NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    extraction_extras text
);


--
-- Name: policies_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.policies_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: policies_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.policies_id_seq OWNED BY public.policies.id;


--
-- Name: policy_endorsements; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.policy_endorsements (
    id integer NOT NULL,
    parent_policy_id integer,
    parent_policy_number character varying,
    endorsement_type character varying,
    endorsement_form_number character varying,
    effective_date date,
    changes_summary text,
    file_hash character varying,
    created_at timestamp without time zone
);


--
-- Name: policy_endorsements_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.policy_endorsements_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: policy_endorsements_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.policy_endorsements_id_seq OWNED BY public.policy_endorsements.id;


--
-- Name: policy_history; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.policy_history (
    id integer NOT NULL,
    policy_id integer NOT NULL,
    "timestamp" timestamp without time zone,
    source character varying,
    event_type character varying NOT NULL,
    policy_version integer NOT NULL,
    changes json NOT NULL
);


--
-- Name: policy_history_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.policy_history_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: policy_history_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.policy_history_id_seq OWNED BY public.policy_history.id;


--
-- Name: policy_links; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.policy_links (
    id integer NOT NULL,
    tenant_id integer NOT NULL,
    from_master_id integer NOT NULL,
    to_master_id integer NOT NULL,
    link_type character varying NOT NULL
);


--
-- Name: policy_links_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.policy_links_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: policy_links_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.policy_links_id_seq OWNED BY public.policy_links.id;


--
-- Name: policy_masters; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.policy_masters (
    id integer NOT NULL,
    tenant_id integer NOT NULL,
    account_id integer,
    carrier_name character varying,
    naic_number character varying,
    policy_number_raw character varying NOT NULL,
    policy_number_normalized character varying NOT NULL,
    lob_code character varying NOT NULL,
    status character varying NOT NULL,
    created_at timestamp without time zone,
    updated_at timestamp without time zone
);


--
-- Name: policy_masters_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.policy_masters_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: policy_masters_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.policy_masters_id_seq OWNED BY public.policy_masters.id;


--
-- Name: policy_relationships; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.policy_relationships (
    id integer NOT NULL,
    policy_id integer,
    related_policy_id integer,
    relationship_type character varying,
    confidence character varying,
    created_at timestamp without time zone
);


--
-- Name: policy_relationships_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.policy_relationships_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: policy_relationships_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.policy_relationships_id_seq OWNED BY public.policy_relationships.id;


--
-- Name: policy_terms; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.policy_terms (
    id integer NOT NULL,
    tenant_id integer NOT NULL,
    policy_master_id integer NOT NULL,
    term_sequence integer NOT NULL,
    effective_date date,
    expiration_date date,
    term_status character varying NOT NULL,
    written_premium_cents integer,
    currency character varying(3) NOT NULL,
    source_system character varying,
    created_at timestamp without time zone,
    updated_at timestamp without time zone
);


--
-- Name: policy_terms_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.policy_terms_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: policy_terms_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.policy_terms_id_seq OWNED BY public.policy_terms.id;


--
-- Name: policy_transactions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.policy_transactions (
    id integer NOT NULL,
    tenant_id integer NOT NULL,
    policy_term_id integer NOT NULL,
    transaction_type character varying NOT NULL,
    transaction_status character varying NOT NULL,
    transaction_effective_at timestamp without time zone,
    recorded_at timestamp without time zone,
    premium_delta_cents integer,
    change_summary character varying,
    raw_payload json
);


--
-- Name: policy_transactions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.policy_transactions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: policy_transactions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.policy_transactions_id_seq OWNED BY public.policy_transactions.id;


--
-- Name: vehicles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.vehicles (
    id integer NOT NULL,
    policy_id integer,
    year integer,
    make character varying,
    model character varying,
    vin character varying,
    gvw integer,
    vehicle_type character varying,
    chassis character varying,
    body character varying
);


--
-- Name: vehicles_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.vehicles_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: vehicles_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.vehicles_id_seq OWNED BY public.vehicles.id;


--
-- Name: web_auth_attempts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.web_auth_attempts (
    id integer NOT NULL,
    state_hash character varying(64) NOT NULL,
    binding_hash character varying(64) NOT NULL,
    code_verifier character varying(128) NOT NULL,
    nonce character varying(128) NOT NULL,
    return_to character varying(500) NOT NULL,
    created_at timestamp without time zone NOT NULL,
    expires_at timestamp without time zone NOT NULL,
    consumed_at timestamp without time zone
);


--
-- Name: web_auth_attempts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.web_auth_attempts_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: web_auth_attempts_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.web_auth_attempts_id_seq OWNED BY public.web_auth_attempts.id;


--
-- Name: web_sessions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.web_sessions (
    id integer NOT NULL,
    app_user_id integer NOT NULL,
    token_hash character varying(64) NOT NULL,
    csrf_token character varying(64) NOT NULL,
    created_at timestamp without time zone NOT NULL,
    last_seen_at timestamp without time zone NOT NULL,
    idle_expires_at timestamp without time zone NOT NULL,
    absolute_expires_at timestamp without time zone NOT NULL,
    recently_authenticated_at timestamp without time zone NOT NULL,
    revoked_at timestamp without time zone,
    revoked_reason character varying(64),
    rotated_from_id integer
);


--
-- Name: web_sessions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.web_sessions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: web_sessions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.web_sessions_id_seq OWNED BY public.web_sessions.id;


--
-- Name: account_assignment_decisions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_assignment_decisions ALTER COLUMN id SET DEFAULT nextval('public.account_assignment_decisions_id_seq'::regclass);


--
-- Name: account_party_roles id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_party_roles ALTER COLUMN id SET DEFAULT nextval('public.account_party_roles_id_seq'::regclass);


--
-- Name: accounts id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accounts ALTER COLUMN id SET DEFAULT nextval('public.accounts_id_seq'::regclass);


--
-- Name: additional_interests id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.additional_interests ALTER COLUMN id SET DEFAULT nextval('public.additional_interests_id_seq'::regclass);


--
-- Name: api_usage id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.api_usage ALTER COLUMN id SET DEFAULT nextval('public.api_usage_id_seq'::regclass);


--
-- Name: app_events id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.app_events ALTER COLUMN id SET DEFAULT nextval('public.app_events_id_seq'::regclass);


--
-- Name: app_users id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.app_users ALTER COLUMN id SET DEFAULT nextval('public.app_users_id_seq'::regclass);


--
-- Name: artifacts id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifacts ALTER COLUMN id SET DEFAULT nextval('public.artifacts_id_seq'::regclass);


--
-- Name: audit_events id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_events ALTER COLUMN id SET DEFAULT nextval('public.audit_events_id_seq'::regclass);


--
-- Name: coi_email_operations id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.coi_email_operations ALTER COLUMN id SET DEFAULT nextval('public.coi_email_operations_id_seq'::regclass);


--
-- Name: coverages id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.coverages ALTER COLUMN id SET DEFAULT nextval('public.coverages_id_seq'::regclass);


--
-- Name: customer_entities id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_entities ALTER COLUMN id SET DEFAULT nextval('public.customer_entities_id_seq'::regclass);


--
-- Name: customers id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customers ALTER COLUMN id SET DEFAULT nextval('public.customers_id_seq'::regclass);


--
-- Name: documents id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.documents ALTER COLUMN id SET DEFAULT nextval('public.documents_id_seq'::regclass);


--
-- Name: drivers id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.drivers ALTER COLUMN id SET DEFAULT nextval('public.drivers_id_seq'::regclass);


--
-- Name: external_premium_snapshots id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.external_premium_snapshots ALTER COLUMN id SET DEFAULT nextval('public.external_premium_snapshots_id_seq'::regclass);


--
-- Name: extracted_fields id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.extracted_fields ALTER COLUMN id SET DEFAULT nextval('public.extracted_fields_id_seq'::regclass);


--
-- Name: extraction_runs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.extraction_runs ALTER COLUMN id SET DEFAULT nextval('public.extraction_runs_id_seq'::regclass);


--
-- Name: gmail_oauth_credentials id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.gmail_oauth_credentials ALTER COLUMN id SET DEFAULT nextval('public.gmail_oauth_credentials_id_seq'::regclass);


--
-- Name: integration_sync_runs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.integration_sync_runs ALTER COLUMN id SET DEFAULT nextval('public.integration_sync_runs_id_seq'::regclass);


--
-- Name: job_outbox id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.job_outbox ALTER COLUMN id SET DEFAULT nextval('public.job_outbox_id_seq'::regclass);


--
-- Name: jobs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.jobs ALTER COLUMN id SET DEFAULT nextval('public.jobs_id_seq'::regclass);


--
-- Name: oauth_states id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.oauth_states ALTER COLUMN id SET DEFAULT nextval('public.oauth_states_id_seq'::regclass);


--
-- Name: parties id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.parties ALTER COLUMN id SET DEFAULT nextval('public.parties_id_seq'::regclass);


--
-- Name: party_aliases id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.party_aliases ALTER COLUMN id SET DEFAULT nextval('public.party_aliases_id_seq'::regclass);


--
-- Name: policies id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policies ALTER COLUMN id SET DEFAULT nextval('public.policies_id_seq'::regclass);


--
-- Name: policy_endorsements id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_endorsements ALTER COLUMN id SET DEFAULT nextval('public.policy_endorsements_id_seq'::regclass);


--
-- Name: policy_history id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_history ALTER COLUMN id SET DEFAULT nextval('public.policy_history_id_seq'::regclass);


--
-- Name: policy_links id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_links ALTER COLUMN id SET DEFAULT nextval('public.policy_links_id_seq'::regclass);


--
-- Name: policy_masters id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_masters ALTER COLUMN id SET DEFAULT nextval('public.policy_masters_id_seq'::regclass);


--
-- Name: policy_relationships id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_relationships ALTER COLUMN id SET DEFAULT nextval('public.policy_relationships_id_seq'::regclass);


--
-- Name: policy_terms id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_terms ALTER COLUMN id SET DEFAULT nextval('public.policy_terms_id_seq'::regclass);


--
-- Name: policy_transactions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_transactions ALTER COLUMN id SET DEFAULT nextval('public.policy_transactions_id_seq'::regclass);


--
-- Name: vehicles id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.vehicles ALTER COLUMN id SET DEFAULT nextval('public.vehicles_id_seq'::regclass);


--
-- Name: web_auth_attempts id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.web_auth_attempts ALTER COLUMN id SET DEFAULT nextval('public.web_auth_attempts_id_seq'::regclass);


--
-- Name: web_sessions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.web_sessions ALTER COLUMN id SET DEFAULT nextval('public.web_sessions_id_seq'::regclass);


--
-- Name: account_assignment_decisions account_assignment_decisions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_assignment_decisions
    ADD CONSTRAINT account_assignment_decisions_pkey PRIMARY KEY (id);


--
-- Name: account_party_roles account_party_roles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_party_roles
    ADD CONSTRAINT account_party_roles_pkey PRIMARY KEY (id);


--
-- Name: accounts accounts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT accounts_pkey PRIMARY KEY (id);


--
-- Name: additional_interests additional_interests_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.additional_interests
    ADD CONSTRAINT additional_interests_pkey PRIMARY KEY (id);


--
-- Name: alembic_version alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: api_usage api_usage_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.api_usage
    ADD CONSTRAINT api_usage_pkey PRIMARY KEY (id);


--
-- Name: app_events app_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.app_events
    ADD CONSTRAINT app_events_pkey PRIMARY KEY (id);


--
-- Name: app_users app_users_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.app_users
    ADD CONSTRAINT app_users_pkey PRIMARY KEY (id);


--
-- Name: artifacts artifacts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifacts
    ADD CONSTRAINT artifacts_pkey PRIMARY KEY (id);


--
-- Name: audit_events audit_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_pkey PRIMARY KEY (id);


--
-- Name: coi_email_operations coi_email_operations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.coi_email_operations
    ADD CONSTRAINT coi_email_operations_pkey PRIMARY KEY (id);


--
-- Name: coverages coverages_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.coverages
    ADD CONSTRAINT coverages_pkey PRIMARY KEY (id);


--
-- Name: customer_entities customer_entities_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_entities
    ADD CONSTRAINT customer_entities_pkey PRIMARY KEY (id);


--
-- Name: customers customers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customers
    ADD CONSTRAINT customers_pkey PRIMARY KEY (id);


--
-- Name: documents documents_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_pkey PRIMARY KEY (id);


--
-- Name: drivers drivers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.drivers
    ADD CONSTRAINT drivers_pkey PRIMARY KEY (id);


--
-- Name: external_premium_snapshots external_premium_snapshots_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.external_premium_snapshots
    ADD CONSTRAINT external_premium_snapshots_pkey PRIMARY KEY (id);


--
-- Name: extracted_fields extracted_fields_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.extracted_fields
    ADD CONSTRAINT extracted_fields_pkey PRIMARY KEY (id);


--
-- Name: extraction_runs extraction_runs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.extraction_runs
    ADD CONSTRAINT extraction_runs_pkey PRIMARY KEY (id);


--
-- Name: gmail_oauth_credentials gmail_oauth_credentials_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.gmail_oauth_credentials
    ADD CONSTRAINT gmail_oauth_credentials_pkey PRIMARY KEY (id);


--
-- Name: integration_sync_runs integration_sync_runs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.integration_sync_runs
    ADD CONSTRAINT integration_sync_runs_pkey PRIMARY KEY (id);


--
-- Name: job_outbox job_outbox_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.job_outbox
    ADD CONSTRAINT job_outbox_pkey PRIMARY KEY (id);


--
-- Name: jobs jobs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT jobs_pkey PRIMARY KEY (id);


--
-- Name: oauth_states oauth_states_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.oauth_states
    ADD CONSTRAINT oauth_states_pkey PRIMARY KEY (id);


--
-- Name: parties parties_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.parties
    ADD CONSTRAINT parties_pkey PRIMARY KEY (id);


--
-- Name: party_aliases party_aliases_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.party_aliases
    ADD CONSTRAINT party_aliases_pkey PRIMARY KEY (id);


--
-- Name: policies policies_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policies
    ADD CONSTRAINT policies_pkey PRIMARY KEY (id);


--
-- Name: policies policies_policy_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policies
    ADD CONSTRAINT policies_policy_number_key UNIQUE (policy_number);


--
-- Name: policy_endorsements policy_endorsements_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_endorsements
    ADD CONSTRAINT policy_endorsements_pkey PRIMARY KEY (id);


--
-- Name: policy_history policy_history_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_history
    ADD CONSTRAINT policy_history_pkey PRIMARY KEY (id);


--
-- Name: policy_links policy_links_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_links
    ADD CONSTRAINT policy_links_pkey PRIMARY KEY (id);


--
-- Name: policy_masters policy_masters_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_masters
    ADD CONSTRAINT policy_masters_pkey PRIMARY KEY (id);


--
-- Name: policy_relationships policy_relationships_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_relationships
    ADD CONSTRAINT policy_relationships_pkey PRIMARY KEY (id);


--
-- Name: policy_terms policy_terms_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_terms
    ADD CONSTRAINT policy_terms_pkey PRIMARY KEY (id);


--
-- Name: policy_transactions policy_transactions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_transactions
    ADD CONSTRAINT policy_transactions_pkey PRIMARY KEY (id);


--
-- Name: artifacts uq_artifacts_job_result_slot; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifacts
    ADD CONSTRAINT uq_artifacts_job_result_slot UNIQUE (job_id, result_slot);


--
-- Name: artifacts uq_artifacts_storage_identity; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifacts
    ADD CONSTRAINT uq_artifacts_storage_identity UNIQUE (storage_backend, storage_key);


--
-- Name: job_outbox uq_job_outbox_job_topic; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.job_outbox
    ADD CONSTRAINT uq_job_outbox_job_topic UNIQUE (job_id, topic);


--
-- Name: jobs uq_jobs_actor_idempotency; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT uq_jobs_actor_idempotency UNIQUE (actor_user_id, idempotency_key);


--
-- Name: vehicles vehicles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.vehicles
    ADD CONSTRAINT vehicles_pkey PRIMARY KEY (id);


--
-- Name: web_auth_attempts web_auth_attempts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.web_auth_attempts
    ADD CONSTRAINT web_auth_attempts_pkey PRIMARY KEY (id);


--
-- Name: web_sessions web_sessions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.web_sessions
    ADD CONSTRAINT web_sessions_pkey PRIMARY KEY (id);


--
-- Name: ix_api_usage_correlation_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_api_usage_correlation_id ON public.api_usage USING btree (correlation_id);


--
-- Name: ix_api_usage_model_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_api_usage_model_name ON public.api_usage USING btree (model_name);


--
-- Name: ix_api_usage_request_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_api_usage_request_type ON public.api_usage USING btree (request_type);


--
-- Name: ix_api_usage_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_api_usage_status ON public.api_usage USING btree (status);


--
-- Name: ix_api_usage_timestamp; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_api_usage_timestamp ON public.api_usage USING btree ("timestamp");


--
-- Name: ix_app_events_category; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_app_events_category ON public.app_events USING btree (category);


--
-- Name: ix_app_events_correlation_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_app_events_correlation_id ON public.app_events USING btree (correlation_id);


--
-- Name: ix_app_events_event_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_app_events_event_name ON public.app_events USING btree (event_name);


--
-- Name: ix_app_events_object_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_app_events_object_id ON public.app_events USING btree (object_id);


--
-- Name: ix_app_events_object_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_app_events_object_type ON public.app_events USING btree (object_type);


--
-- Name: ix_app_events_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_app_events_status ON public.app_events USING btree (status);


--
-- Name: ix_app_events_timestamp; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_app_events_timestamp ON public.app_events USING btree ("timestamp");


--
-- Name: ix_app_users_domain; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_app_users_domain ON public.app_users USING btree (domain);


--
-- Name: ix_app_users_email; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_app_users_email ON public.app_users USING btree (email);


--
-- Name: ix_app_users_google_subject; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_app_users_google_subject ON public.app_users USING btree (google_subject);


--
-- Name: ix_app_users_role; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_app_users_role ON public.app_users USING btree (role);


--
-- Name: ix_app_users_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_app_users_status ON public.app_users USING btree (status);


--
-- Name: ix_artifacts_artifact_uuid; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_artifacts_artifact_uuid ON public.artifacts USING btree (artifact_uuid);


--
-- Name: ix_artifacts_expiry; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_artifacts_expiry ON public.artifacts USING btree (status, expires_at);


--
-- Name: ix_artifacts_job_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_artifacts_job_status ON public.artifacts USING btree (job_id, status);


--
-- Name: ix_artifacts_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_artifacts_status ON public.artifacts USING btree (status);


--
-- Name: ix_assignment_decisions_account; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_assignment_decisions_account ON public.account_assignment_decisions USING btree (account_id);


--
-- Name: ix_assignment_decisions_customer; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_assignment_decisions_customer ON public.account_assignment_decisions USING btree (customer_id);


--
-- Name: ix_assignment_decisions_policy; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_assignment_decisions_policy ON public.account_assignment_decisions USING btree (policy_id);


--
-- Name: ix_audit_events_action; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_action ON public.audit_events USING btree (action);


--
-- Name: ix_audit_events_actor_email; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_actor_email ON public.audit_events USING btree (actor_email);


--
-- Name: ix_audit_events_actor_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_actor_user_id ON public.audit_events USING btree (actor_user_id);


--
-- Name: ix_audit_events_category; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_category ON public.audit_events USING btree (category);


--
-- Name: ix_audit_events_correlation_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_correlation_id ON public.audit_events USING btree (correlation_id);


--
-- Name: ix_audit_events_event_uuid; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_audit_events_event_uuid ON public.audit_events USING btree (event_uuid);


--
-- Name: ix_audit_events_object; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_object ON public.audit_events USING btree (object_type, object_id);


--
-- Name: ix_audit_events_outcome; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_outcome ON public.audit_events USING btree (outcome);


--
-- Name: ix_audit_events_timestamp; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_timestamp ON public.audit_events USING btree ("timestamp");


--
-- Name: ix_coi_email_operations_actor_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_coi_email_operations_actor_status ON public.coi_email_operations USING btree (actor_user_id, status);


--
-- Name: ix_coi_email_operations_attachment_expires_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_coi_email_operations_attachment_expires_at ON public.coi_email_operations USING btree (attachment_expires_at);


--
-- Name: ix_coi_email_operations_batch_uuid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_coi_email_operations_batch_uuid ON public.coi_email_operations USING btree (batch_uuid);


--
-- Name: ix_coi_email_operations_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_coi_email_operations_created_at ON public.coi_email_operations USING btree (created_at);


--
-- Name: ix_coi_email_operations_message_id_header; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_coi_email_operations_message_id_header ON public.coi_email_operations USING btree (message_id_header);


--
-- Name: ix_coi_email_operations_operation_uuid; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_coi_email_operations_operation_uuid ON public.coi_email_operations USING btree (operation_uuid);


--
-- Name: ix_coi_email_operations_policy_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_coi_email_operations_policy_created ON public.coi_email_operations USING btree (policy_id, created_at);


--
-- Name: ix_coi_email_operations_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_coi_email_operations_status ON public.coi_email_operations USING btree (status);


--
-- Name: ix_external_premium_snapshots_policy_synced; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_external_premium_snapshots_policy_synced ON public.external_premium_snapshots USING btree (policy_id, synced_at);


--
-- Name: ix_extracted_fields_extraction_run_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_extracted_fields_extraction_run_id ON public.extracted_fields USING btree (extraction_run_id);


--
-- Name: ix_extraction_runs_completed_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_extraction_runs_completed_status ON public.extraction_runs USING btree (completed_at, status);


--
-- Name: ix_extraction_runs_correlation_id; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_extraction_runs_correlation_id ON public.extraction_runs USING btree (correlation_id);


--
-- Name: ix_extraction_runs_document_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_extraction_runs_document_id ON public.extraction_runs USING btree (document_id);


--
-- Name: ix_extraction_runs_document_sha256; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_extraction_runs_document_sha256 ON public.extraction_runs USING btree (document_sha256);


--
-- Name: ix_extraction_runs_document_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_extraction_runs_document_status ON public.extraction_runs USING btree (document_sha256, status);


--
-- Name: ix_extraction_runs_policy_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_extraction_runs_policy_id ON public.extraction_runs USING btree (policy_id);


--
-- Name: ix_extraction_runs_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_extraction_runs_status ON public.extraction_runs USING btree (status);


--
-- Name: ix_gmail_oauth_credentials_app_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_gmail_oauth_credentials_app_user_id ON public.gmail_oauth_credentials USING btree (app_user_id);


--
-- Name: ix_gmail_oauth_credentials_authorized_email; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_gmail_oauth_credentials_authorized_email ON public.gmail_oauth_credentials USING btree (authorized_email);


--
-- Name: ix_gmail_oauth_credentials_google_subject; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_gmail_oauth_credentials_google_subject ON public.gmail_oauth_credentials USING btree (google_subject);


--
-- Name: ix_integration_sync_runs_integration_started; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_integration_sync_runs_integration_started ON public.integration_sync_runs USING btree (integration, started_at);


--
-- Name: ix_job_outbox_dispatch; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_job_outbox_dispatch ON public.job_outbox USING btree (status, available_at, created_at);


--
-- Name: ix_job_outbox_job_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_job_outbox_job_id ON public.job_outbox USING btree (job_id);


--
-- Name: ix_job_outbox_lease_expiry; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_job_outbox_lease_expiry ON public.job_outbox USING btree (lease_expires_at);


--
-- Name: ix_job_outbox_message_uuid; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_job_outbox_message_uuid ON public.job_outbox USING btree (message_uuid);


--
-- Name: ix_job_outbox_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_job_outbox_status ON public.job_outbox USING btree (status);


--
-- Name: ix_jobs_actor_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_jobs_actor_created ON public.jobs USING btree (actor_user_id, created_at);


--
-- Name: ix_jobs_claim; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_jobs_claim ON public.jobs USING btree (status, available_at, created_at);


--
-- Name: ix_jobs_job_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_jobs_job_type ON public.jobs USING btree (job_type);


--
-- Name: ix_jobs_job_uuid; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_jobs_job_uuid ON public.jobs USING btree (job_uuid);


--
-- Name: ix_jobs_lease_expiry; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_jobs_lease_expiry ON public.jobs USING btree (lease_expires_at);


--
-- Name: ix_jobs_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_jobs_status ON public.jobs USING btree (status);


--
-- Name: ix_oauth_states_app_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_oauth_states_app_user_id ON public.oauth_states USING btree (app_user_id);


--
-- Name: ix_oauth_states_email; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_oauth_states_email ON public.oauth_states USING btree (email);


--
-- Name: ix_oauth_states_expires_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_oauth_states_expires_at ON public.oauth_states USING btree (expires_at);


--
-- Name: ix_oauth_states_purpose; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_oauth_states_purpose ON public.oauth_states USING btree (purpose);


--
-- Name: ix_oauth_states_state; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_oauth_states_state ON public.oauth_states USING btree (state);


--
-- Name: ix_oauth_states_web_session_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_oauth_states_web_session_id ON public.oauth_states USING btree (web_session_id);


--
-- Name: ix_policies_bitrix_deal_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_policies_bitrix_deal_id ON public.policies USING btree (bitrix_deal_id);


--
-- Name: ix_policies_expiration_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_policies_expiration_date ON public.policies USING btree (expiration_date);


--
-- Name: ix_policies_updated_at_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_policies_updated_at_id ON public.policies USING btree (updated_at, id);


--
-- Name: ix_policy_history_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_policy_history_id ON public.policy_history USING btree (id);


--
-- Name: ix_policy_masters_carrier_number; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_policy_masters_carrier_number ON public.policy_masters USING btree (carrier_name, policy_number_normalized);


--
-- Name: ix_web_auth_attempts_binding_hash; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_web_auth_attempts_binding_hash ON public.web_auth_attempts USING btree (binding_hash);


--
-- Name: ix_web_auth_attempts_consumed_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_web_auth_attempts_consumed_at ON public.web_auth_attempts USING btree (consumed_at);


--
-- Name: ix_web_auth_attempts_expires_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_web_auth_attempts_expires_at ON public.web_auth_attempts USING btree (expires_at);


--
-- Name: ix_web_auth_attempts_state_hash; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_web_auth_attempts_state_hash ON public.web_auth_attempts USING btree (state_hash);


--
-- Name: ix_web_sessions_absolute_expires_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_web_sessions_absolute_expires_at ON public.web_sessions USING btree (absolute_expires_at);


--
-- Name: ix_web_sessions_app_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_web_sessions_app_user_id ON public.web_sessions USING btree (app_user_id);


--
-- Name: ix_web_sessions_idle_expires_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_web_sessions_idle_expires_at ON public.web_sessions USING btree (idle_expires_at);


--
-- Name: ix_web_sessions_revoked_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_web_sessions_revoked_at ON public.web_sessions USING btree (revoked_at);


--
-- Name: ix_web_sessions_token_hash; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_web_sessions_token_hash ON public.web_sessions USING btree (token_hash);


--
-- Name: ix_web_sessions_user_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_web_sessions_user_active ON public.web_sessions USING btree (app_user_id, revoked_at);


--
-- Name: uq_account_party_role_active; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_account_party_role_active ON public.account_party_roles USING btree (tenant_id, account_id, party_id, role_code) WHERE (ended_at IS NULL);


--
-- Name: uq_assignment_decision_tenant_idempotency; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_assignment_decision_tenant_idempotency ON public.account_assignment_decisions USING btree (tenant_id, idempotency_key);


--
-- Name: account_assignment_decisions account_assignment_decisions_account_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_assignment_decisions
    ADD CONSTRAINT account_assignment_decisions_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id);


--
-- Name: account_assignment_decisions account_assignment_decisions_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_assignment_decisions
    ADD CONSTRAINT account_assignment_decisions_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.customers(id);


--
-- Name: account_assignment_decisions account_assignment_decisions_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_assignment_decisions
    ADD CONSTRAINT account_assignment_decisions_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES public.policies(id);


--
-- Name: account_assignment_decisions account_assignment_decisions_supersedes_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_assignment_decisions
    ADD CONSTRAINT account_assignment_decisions_supersedes_id_fkey FOREIGN KEY (supersedes_id) REFERENCES public.account_assignment_decisions(id);


--
-- Name: account_party_roles account_party_roles_account_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_party_roles
    ADD CONSTRAINT account_party_roles_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id);


--
-- Name: account_party_roles account_party_roles_party_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_party_roles
    ADD CONSTRAINT account_party_roles_party_id_fkey FOREIGN KEY (party_id) REFERENCES public.parties(id);


--
-- Name: additional_interests additional_interests_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.additional_interests
    ADD CONSTRAINT additional_interests_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES public.policies(id);


--
-- Name: artifacts artifacts_job_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifacts
    ADD CONSTRAINT artifacts_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE CASCADE;


--
-- Name: artifacts artifacts_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.artifacts
    ADD CONSTRAINT artifacts_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES public.policies(id) ON DELETE SET NULL;


--
-- Name: audit_events audit_events_actor_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_actor_user_id_fkey FOREIGN KEY (actor_user_id) REFERENCES public.app_users(id) ON DELETE SET NULL;


--
-- Name: coi_email_operations coi_email_operations_actor_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.coi_email_operations
    ADD CONSTRAINT coi_email_operations_actor_user_id_fkey FOREIGN KEY (actor_user_id) REFERENCES public.app_users(id) ON DELETE SET NULL;


--
-- Name: coi_email_operations coi_email_operations_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.coi_email_operations
    ADD CONSTRAINT coi_email_operations_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES public.policies(id) ON DELETE SET NULL;


--
-- Name: coverages coverages_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.coverages
    ADD CONSTRAINT coverages_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES public.policies(id);


--
-- Name: coverages coverages_vehicle_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.coverages
    ADD CONSTRAINT coverages_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.vehicles(id);


--
-- Name: customer_entities customer_entities_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_entities
    ADD CONSTRAINT customer_entities_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.customers(id);


--
-- Name: customers customers_account_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customers
    ADD CONSTRAINT customers_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id);


--
-- Name: customers customers_party_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customers
    ADD CONSTRAINT customers_party_id_fkey FOREIGN KEY (party_id) REFERENCES public.parties(id);


--
-- Name: documents documents_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES public.policies(id);


--
-- Name: documents documents_policy_term_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT documents_policy_term_id_fkey FOREIGN KEY (policy_term_id) REFERENCES public.policy_terms(id);


--
-- Name: drivers drivers_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.drivers
    ADD CONSTRAINT drivers_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES public.policies(id);


--
-- Name: external_premium_snapshots external_premium_snapshots_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.external_premium_snapshots
    ADD CONSTRAINT external_premium_snapshots_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES public.policies(id);


--
-- Name: external_premium_snapshots external_premium_snapshots_sync_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.external_premium_snapshots
    ADD CONSTRAINT external_premium_snapshots_sync_run_id_fkey FOREIGN KEY (sync_run_id) REFERENCES public.integration_sync_runs(id);


--
-- Name: extracted_fields extracted_fields_document_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.extracted_fields
    ADD CONSTRAINT extracted_fields_document_id_fkey FOREIGN KEY (document_id) REFERENCES public.documents(id);


--
-- Name: extracted_fields extracted_fields_extraction_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.extracted_fields
    ADD CONSTRAINT extracted_fields_extraction_run_id_fkey FOREIGN KEY (extraction_run_id) REFERENCES public.extraction_runs(id);


--
-- Name: extraction_runs extraction_runs_document_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.extraction_runs
    ADD CONSTRAINT extraction_runs_document_id_fkey FOREIGN KEY (document_id) REFERENCES public.documents(id);


--
-- Name: extraction_runs extraction_runs_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.extraction_runs
    ADD CONSTRAINT extraction_runs_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES public.policies(id);


--
-- Name: gmail_oauth_credentials gmail_oauth_credentials_app_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.gmail_oauth_credentials
    ADD CONSTRAINT gmail_oauth_credentials_app_user_id_fkey FOREIGN KEY (app_user_id) REFERENCES public.app_users(id) ON DELETE CASCADE;


--
-- Name: job_outbox job_outbox_job_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.job_outbox
    ADD CONSTRAINT job_outbox_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE CASCADE;


--
-- Name: jobs jobs_actor_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT jobs_actor_user_id_fkey FOREIGN KEY (actor_user_id) REFERENCES public.app_users(id) ON DELETE SET NULL;


--
-- Name: oauth_states oauth_states_app_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.oauth_states
    ADD CONSTRAINT oauth_states_app_user_id_fkey FOREIGN KEY (app_user_id) REFERENCES public.app_users(id) ON DELETE CASCADE;


--
-- Name: oauth_states oauth_states_web_session_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.oauth_states
    ADD CONSTRAINT oauth_states_web_session_id_fkey FOREIGN KEY (web_session_id) REFERENCES public.web_sessions(id) ON DELETE CASCADE;


--
-- Name: party_aliases party_aliases_party_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.party_aliases
    ADD CONSTRAINT party_aliases_party_id_fkey FOREIGN KEY (party_id) REFERENCES public.parties(id);


--
-- Name: policies policies_account_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policies
    ADD CONSTRAINT policies_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id);


--
-- Name: policies policies_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policies
    ADD CONSTRAINT policies_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.customers(id);


--
-- Name: policies policies_policy_master_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policies
    ADD CONSTRAINT policies_policy_master_id_fkey FOREIGN KEY (policy_master_id) REFERENCES public.policy_masters(id);


--
-- Name: policies policies_policy_term_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policies
    ADD CONSTRAINT policies_policy_term_id_fkey FOREIGN KEY (policy_term_id) REFERENCES public.policy_terms(id);


--
-- Name: policies policies_replaced_by_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policies
    ADD CONSTRAINT policies_replaced_by_policy_id_fkey FOREIGN KEY (replaced_by_policy_id) REFERENCES public.policies(id);


--
-- Name: policy_endorsements policy_endorsements_parent_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_endorsements
    ADD CONSTRAINT policy_endorsements_parent_policy_id_fkey FOREIGN KEY (parent_policy_id) REFERENCES public.policies(id);


--
-- Name: policy_history policy_history_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_history
    ADD CONSTRAINT policy_history_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES public.policies(id);


--
-- Name: policy_links policy_links_from_master_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_links
    ADD CONSTRAINT policy_links_from_master_id_fkey FOREIGN KEY (from_master_id) REFERENCES public.policy_masters(id);


--
-- Name: policy_links policy_links_to_master_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_links
    ADD CONSTRAINT policy_links_to_master_id_fkey FOREIGN KEY (to_master_id) REFERENCES public.policy_masters(id);


--
-- Name: policy_masters policy_masters_account_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_masters
    ADD CONSTRAINT policy_masters_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id);


--
-- Name: policy_relationships policy_relationships_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_relationships
    ADD CONSTRAINT policy_relationships_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES public.policies(id);


--
-- Name: policy_relationships policy_relationships_related_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_relationships
    ADD CONSTRAINT policy_relationships_related_policy_id_fkey FOREIGN KEY (related_policy_id) REFERENCES public.policies(id);


--
-- Name: policy_terms policy_terms_policy_master_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_terms
    ADD CONSTRAINT policy_terms_policy_master_id_fkey FOREIGN KEY (policy_master_id) REFERENCES public.policy_masters(id);


--
-- Name: policy_transactions policy_transactions_policy_term_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.policy_transactions
    ADD CONSTRAINT policy_transactions_policy_term_id_fkey FOREIGN KEY (policy_term_id) REFERENCES public.policy_terms(id);


--
-- Name: vehicles vehicles_policy_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.vehicles
    ADD CONSTRAINT vehicles_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES public.policies(id);


--
-- Name: web_sessions web_sessions_app_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.web_sessions
    ADD CONSTRAINT web_sessions_app_user_id_fkey FOREIGN KEY (app_user_id) REFERENCES public.app_users(id) ON DELETE CASCADE;


--
-- Name: web_sessions web_sessions_rotated_from_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.web_sessions
    ADD CONSTRAINT web_sessions_rotated_from_id_fkey FOREIGN KEY (rotated_from_id) REFERENCES public.web_sessions(id) ON DELETE SET NULL;


--
-- PostgreSQL database dump complete
--

\unrestrict mw3PfYsEj4KUfwzrKdJGVgxh9V2TIGNrEt8Hln7YtKClClgDhLU6cc2jBFIeOCH
