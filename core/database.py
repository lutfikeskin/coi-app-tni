from sqlalchemy import create_engine, Column, Integer, String, Date, Boolean, ForeignKey, ForeignKeyConstraint, Float, DateTime, Text, JSON, Index, LargeBinary, CheckConstraint, UniqueConstraint, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
import os
import threading
from datetime import datetime

from core.db_config import engine_kwargs, is_postgres_url, resolve_database_url

Base = declarative_base()
_ENGINE_CACHE: dict[str, object] = {}
_ENGINE_CACHE_LOCK = threading.Lock()
_SQLITE_BUSY_TIMEOUT_MS = 60_000

class ApiUsage(Base):
    __tablename__ = 'api_usage'
    
    id = Column(Integer, primary_key=True)
    timestamp = Column(DateTime, default=datetime.utcnow, index=True)
    model_name = Column(String, index=True)
    input_tokens = Column(Integer)
    cached_input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer)
    total_tokens = Column(Integer, nullable=True)
    cost = Column(Float) # Estimated USD
    status = Column(String, index=True) # success/failure/budget_blocked
    request_type = Column(String, index=True) # e.g. "scout", "extraction", "query"
    correlation_id = Column(String, index=True, nullable=True)
    error_message = Column(Text, nullable=True)
    latency_ms = Column(Integer, nullable=True)


class AppEvent(Base):
    __tablename__ = 'app_events'

    id = Column(Integer, primary_key=True)
    timestamp = Column(DateTime, default=datetime.utcnow, index=True)
    event_name = Column(String, nullable=False, index=True)
    category = Column(String, nullable=True, index=True)
    status = Column(String, nullable=True, index=True)
    correlation_id = Column(String, nullable=True, index=True)
    object_type = Column(String, nullable=True, index=True)
    object_id = Column(String, nullable=True, index=True)
    duration_ms = Column(Integer, nullable=True)
    count_value = Column(Integer, nullable=True)
    value_float = Column(Float, nullable=True)
    message = Column(Text, nullable=True)
    metadata_json = Column(JSON, nullable=True)


class AppUser(Base):
    __tablename__ = 'app_users'

    id = Column(Integer, primary_key=True)
    email = Column(String, nullable=False, unique=True, index=True)
    name = Column(String, nullable=True)
    domain = Column(String, nullable=True, index=True)
    role = Column(String, nullable=False, default="user", index=True)
    status = Column(String, nullable=False, default="pending", index=True)
    approved_by = Column(String, nullable=True)
    approved_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)
    last_login_at = Column(DateTime, nullable=True)
    last_seen_at = Column(DateTime, nullable=True)
    google_subject = Column(String, nullable=True, unique=True, index=True)
    google_issuer = Column(String, nullable=True)

    gmail_oauth_credential = relationship(
        "GmailOAuthCredential",
        back_populates="app_user",
        uselist=False,
        cascade="all, delete-orphan",
    )
    web_sessions = relationship(
        "WebSession",
        back_populates="app_user",
        cascade="all, delete-orphan",
    )


class WebSession(Base):
    __tablename__ = "web_sessions"
    __table_args__ = (
        Index("ix_web_sessions_user_active", "app_user_id", "revoked_at"),
    )

    id = Column(Integer, primary_key=True)
    app_user_id = Column(
        Integer,
        ForeignKey("app_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    csrf_token = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    last_seen_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    idle_expires_at = Column(DateTime, nullable=False, index=True)
    absolute_expires_at = Column(DateTime, nullable=False, index=True)
    recently_authenticated_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True, index=True)
    revoked_reason = Column(String(64), nullable=True)
    rotated_from_id = Column(
        Integer,
        ForeignKey("web_sessions.id", ondelete="SET NULL"),
        nullable=True,
    )

    app_user = relationship("AppUser", back_populates="web_sessions")


class WebAuthAttempt(Base):
    __tablename__ = "web_auth_attempts"

    id = Column(Integer, primary_key=True)
    state_hash = Column(String(64), nullable=False, unique=True, index=True)
    binding_hash = Column(String(64), nullable=False, index=True)
    code_verifier = Column(String(128), nullable=False)
    nonce = Column(String(128), nullable=False)
    return_to = Column(String(500), nullable=False, default="/dashboard")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False, index=True)
    consumed_at = Column(DateTime, nullable=True, index=True)


class GmailOAuthCredential(Base):
    """Encrypted, durable Gmail compose authorization for one app user."""

    __tablename__ = "gmail_oauth_credentials"

    id = Column(Integer, primary_key=True)
    app_user_id = Column(
        Integer,
        ForeignKey("app_users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    authorized_email = Column(String, nullable=False, index=True)
    google_subject = Column(String, nullable=False, index=True)
    encrypted_refresh_token = Column(LargeBinary, nullable=False)
    granted_scopes = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_refreshed_at = Column(DateTime, nullable=True)
    invalidated_at = Column(DateTime, nullable=True)
    invalid_reason = Column(String, nullable=True)

    app_user = relationship("AppUser", back_populates="gmail_oauth_credential")


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_object", "object_type", "object_id"),
    )

    id = Column(Integer, primary_key=True)
    event_uuid = Column(String(36), nullable=False, unique=True, index=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    actor_user_id = Column(Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True, index=True)
    actor_email = Column(String, nullable=True, index=True)
    actor_role = Column(String, nullable=True)
    action = Column(String, nullable=False, index=True)
    category = Column(String, nullable=False, index=True)
    outcome = Column(String, nullable=False, index=True)
    correlation_id = Column(String, nullable=True, index=True)
    object_type = Column(String, nullable=True)
    object_id = Column(String, nullable=True)
    metadata_json = Column(JSON, nullable=True)


class Job(Base):
    """Durable application work claimed by workers through an expiring lease."""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("attempt_count >= 0", name="ck_jobs_attempt_count_nonnegative"),
        CheckConstraint("progress_current >= 0", name="ck_jobs_progress_current_nonnegative"),
        CheckConstraint(
            "progress_total IS NULL OR progress_total >= progress_current",
            name="ck_jobs_progress_bounds",
        ),
        UniqueConstraint("actor_user_id", "idempotency_key", name="uq_jobs_actor_idempotency"),
        Index("ix_jobs_claim", "status", "available_at", "created_at"),
        Index("ix_jobs_lease_expiry", "lease_expires_at"),
        Index("ix_jobs_actor_created", "actor_user_id", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    job_uuid = Column(String(36), nullable=False, unique=True, index=True)
    job_type = Column(String(100), nullable=False, index=True)
    status = Column(String(32), nullable=False, default="queued", index=True)
    request_json = Column(JSON, nullable=False, default=dict)
    request_fingerprint = Column(String(64), nullable=False)
    idempotency_key = Column(String(128), nullable=True)
    actor_user_id = Column(Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True)
    progress_current = Column(Integer, nullable=False, default=0)
    progress_total = Column(Integer, nullable=True)
    attempt_count = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=3)
    available_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    lease_owner = Column(String(128), nullable=True)
    lease_token = Column(String(36), nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    heartbeat_at = Column(DateTime, nullable=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    cancellation_requested = Column(Boolean, nullable=False, default=False)
    result_summary_json = Column(JSON, nullable=False, default=dict)
    error_code = Column(String(100), nullable=True)
    error_detail = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class JobOutbox(Base):
    """Transactional delivery record containing only a versioned job reference."""

    __tablename__ = "job_outbox"
    __table_args__ = (
        UniqueConstraint("job_id", "topic", name="uq_job_outbox_job_topic"),
        CheckConstraint("attempt_count >= 0", name="ck_job_outbox_attempt_count_nonnegative"),
        Index("ix_job_outbox_dispatch", "status", "available_at", "created_at"),
        Index("ix_job_outbox_lease_expiry", "lease_expires_at"),
    )

    id = Column(Integer, primary_key=True)
    message_uuid = Column(String(36), nullable=False, unique=True, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    topic = Column(String(100), nullable=False, default="job.execute")
    payload_json = Column(JSON, nullable=False)
    status = Column(String(32), nullable=False, default="pending", index=True)
    attempt_count = Column(Integer, nullable=False, default=0)
    available_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    lease_owner = Column(String(128), nullable=True)
    lease_token = Column(String(36), nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    last_error_code = Column(String(100), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    dispatched_at = Column(DateTime, nullable=True)


class Artifact(Base):
    """Private artifact metadata; content lives behind an ArtifactStore adapter."""

    __tablename__ = "artifacts"
    __table_args__ = (
        UniqueConstraint("storage_backend", "storage_key", name="uq_artifacts_storage_identity"),
        UniqueConstraint("job_id", "result_slot", name="uq_artifacts_job_result_slot"),
        CheckConstraint("byte_count >= 0", name="ck_artifacts_byte_count_nonnegative"),
        Index("ix_artifacts_job_status", "job_id", "status"),
        Index("ix_artifacts_expiry", "status", "expires_at"),
    )

    id = Column(Integer, primary_key=True)
    artifact_uuid = Column(String(36), nullable=False, unique=True, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    result_slot = Column(String(50), nullable=False, default="result")
    kind = Column(String(100), nullable=False)
    purpose = Column(String(32), nullable=False)
    status = Column(String(32), nullable=False, default="ready", index=True)
    storage_backend = Column(String(50), nullable=False)
    storage_key = Column(String(500), nullable=False)
    content_type = Column(String(255), nullable=False)
    filename = Column(String(255), nullable=False)
    byte_count = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False)
    policy_id = Column(Integer, ForeignKey("policies.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    ready_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    deleted_at = Column(DateTime, nullable=True)
    delete_error_code = Column(String(100), nullable=True)


class OAuthState(Base):
    __tablename__ = 'oauth_states'

    id = Column(Integer, primary_key=True)
    state = Column(String, nullable=False, unique=True, index=True)
    email = Column(String, nullable=False, index=True)
    purpose = Column(String, nullable=False, index=True)
    redirect_after = Column(String, nullable=True)
    code_verifier = Column(Text, nullable=True)
    app_user_id = Column(Integer, ForeignKey("app_users.id", ondelete="CASCADE"), nullable=True, index=True)
    web_session_id = Column(Integer, ForeignKey("web_sessions.id", ondelete="CASCADE"), nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False, index=True)
    consumed_at = Column(DateTime, nullable=True)


class COIEmailOperation(Base):
    """Persisted, idempotent Gmail draft work for a generated COI."""

    __tablename__ = "coi_email_operations"
    __table_args__ = (
        Index("ix_coi_email_operations_actor_status", "actor_user_id", "status"),
        Index("ix_coi_email_operations_policy_created", "policy_id", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    operation_uuid = Column(String(36), nullable=False, unique=True, index=True)
    batch_uuid = Column(String(36), nullable=True, index=True)
    policy_id = Column(Integer, ForeignKey("policies.id", ondelete="SET NULL"), nullable=True)
    actor_user_id = Column(Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True)
    sender_email = Column(String, nullable=False)
    holder_name = Column(String, nullable=True)
    recipients_json = Column(JSON, nullable=False, default=list)
    allow_blank_recipient = Column(Boolean, nullable=False, default=False)
    subject = Column(String, nullable=False)
    body_text = Column(Text, nullable=False)
    attachment_filename = Column(String, nullable=False)
    attachment_pdf = Column(LargeBinary, nullable=True)
    attachment_sha256 = Column(String(64), nullable=False)
    attachment_bytes = Column(Integer, nullable=False)
    message_id_header = Column(String, nullable=False, unique=True, index=True)
    status = Column(String, nullable=False, default="queued", index=True)
    attempt_count = Column(Integer, nullable=False, default=0)
    provider_draft_id = Column(String, nullable=True)
    provider_message_id = Column(String, nullable=True)
    provider_url = Column(Text, nullable=True)
    error_code = Column(String, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    attachment_expires_at = Column(DateTime, nullable=False, index=True)


class Customer(Base):
    __tablename__ = 'customers'

    id = Column(Integer, primary_key=True)
    full_name = Column(String, nullable=False)
    primary_email = Column(String, nullable=True)
    primary_phone = Column(String, nullable=True)
    needs_real_name_entry = Column(Boolean, default=False)
    party_id = Column(Integer, ForeignKey('parties.id'), nullable=True)
    account_id = Column(Integer, ForeignKey('accounts.id'), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    version = Column(Integer, nullable=False, default=1, server_default="1")
    __mapper_args__ = {
        "version_id_col": version,
        "version_id_generator": False,
    }

    entities = relationship("CustomerEntity", back_populates="customer", cascade="all, delete-orphan")
    policies = relationship("Policy", back_populates="customer")
    party = relationship("Party", foreign_keys=[party_id])
    account = relationship("Account", foreign_keys=[account_id])

class CustomerEntity(Base):
    __tablename__ = 'customer_entities'

    id = Column(Integer, primary_key=True)
    customer_id = Column(Integer, ForeignKey('customers.id'))
    entity_name = Column(String, nullable=False)
    entity_type = Column(String)  # personal, business, dba, maiden_name
    is_primary = Column(Boolean, default=False)
    source = Column(String)  # extraction, manual
    first_seen = Column(DateTime, default=datetime.utcnow)

    customer = relationship("Customer", back_populates="entities")


class Party(Base):
    __tablename__ = 'parties'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    party_type = Column(String, nullable=False)
    legal_name = Column(String, nullable=False)
    display_name = Column(String, nullable=False)
    status = Column(String, nullable=False, default='active')
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    aliases = relationship("PartyAlias", back_populates="party", cascade="all, delete-orphan")
    roles = relationship("AccountPartyRole", back_populates="party", cascade="all, delete-orphan")


class PartyAlias(Base):
    __tablename__ = 'party_aliases'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    party_id = Column(Integer, ForeignKey('parties.id'), nullable=False)
    alias_type = Column(String, nullable=False)
    alias_text = Column(String, nullable=False)
    is_primary = Column(Boolean, default=False)
    source = Column(String, nullable=True)
    first_seen = Column(DateTime, default=datetime.utcnow)

    party = relationship("Party", back_populates="aliases")


class Account(Base):
    __tablename__ = 'accounts'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    account_type = Column(String, nullable=False)
    display_name = Column(String, nullable=False)
    status = Column(String, nullable=False, default='active')
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    roles = relationship("AccountPartyRole", back_populates="account", cascade="all, delete-orphan")
    policies = relationship("Policy", back_populates="account", foreign_keys="Policy.account_id")
    assignment_decisions = relationship("AccountAssignmentDecision", back_populates="account")


class AccountPartyRole(Base):
    __tablename__ = 'account_party_roles'
    __table_args__ = (
        Index(
            "uq_account_party_role_active",
            "tenant_id",
            "account_id",
            "party_id",
            "role_code",
            unique=True,
            sqlite_where=text("ended_at IS NULL"),
            postgresql_where=text("ended_at IS NULL"),
        ),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    account_id = Column(Integer, ForeignKey('accounts.id'), nullable=False)
    party_id = Column(Integer, ForeignKey('parties.id'), nullable=False)
    role_code = Column(String, nullable=False)
    is_primary = Column(Boolean, default=False)
    effective_at = Column(DateTime, default=datetime.utcnow)
    ended_at = Column(DateTime, nullable=True)

    account = relationship("Account", back_populates="roles")
    party = relationship("Party", back_populates="roles")


class AccountAssignmentDecision(Base):
    """Operator-confirmed servicing-customer/account resolution for a policy."""

    __tablename__ = "account_assignment_decisions"
    __table_args__ = (
        Index("uq_assignment_decision_tenant_idempotency", "tenant_id", "idempotency_key", unique=True),
        Index("ix_assignment_decisions_policy", "policy_id"),
        Index("ix_assignment_decisions_account", "account_id"),
        Index("ix_assignment_decisions_customer", "customer_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    policy_id = Column(Integer, ForeignKey("policies.id"), nullable=False)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=True)
    customer_id = Column(Integer, ForeignKey("customers.id"), nullable=True)
    action = Column(String, nullable=False)
    evidence_categories = Column(JSON, nullable=False, default=list)
    actor_id = Column(Integer, nullable=True)
    correlation_id = Column(String, nullable=True)
    idempotency_key = Column(String, nullable=False)
    request_fingerprint = Column(String(64), nullable=False)
    supersedes_id = Column(Integer, ForeignKey("account_assignment_decisions.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    account = relationship("Account", back_populates="assignment_decisions")
    policy = relationship("Policy", foreign_keys=[policy_id])
    customer = relationship("Customer", foreign_keys=[customer_id])
    supersedes = relationship("AccountAssignmentDecision", remote_side=[id])


class DataMigrationRun(Base):
    """ID-only ledger for one authoritative legacy-data conversion."""

    __tablename__ = "data_migration_runs"
    __table_args__ = (
        UniqueConstraint(
            "source_sha256",
            "target_revision",
            name="uq_data_migration_source_revision",
        ),
    )

    id = Column(String(36), primary_key=True)
    source_sha256 = Column(String(64), nullable=False, index=True)
    source_format = Column(String(64), nullable=False)
    source_schema = Column(String(64), nullable=True)
    target_revision = Column(String(64), nullable=False)
    status = Column(String(32), nullable=False, index=True)
    started_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    finished_at = Column(DateTime, nullable=True)
    report_json = Column(JSON, nullable=False, default=dict)

    row_maps = relationship(
        "DataMigrationRowMap",
        back_populates="run",
        cascade="all, delete-orphan",
    )


class DataMigrationRowMap(Base):
    """Durable source-ID to target-ID accounting for a migration run."""

    __tablename__ = "data_migration_row_maps"
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "source_table",
            "source_id",
            name="uq_data_migration_source_row",
        ),
        Index("ix_data_migration_row_target", "target_table", "target_id"),
    )

    id = Column(Integer, primary_key=True)
    run_id = Column(
        String(36),
        ForeignKey("data_migration_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_table = Column(String(100), nullable=False)
    source_id = Column(String(100), nullable=False)
    target_table = Column(String(100), nullable=True)
    target_id = Column(String(100), nullable=True)
    action = Column(String(32), nullable=False)

    run = relationship("DataMigrationRun", back_populates="row_maps")


class PolicyMaster(Base):
    __tablename__ = 'policy_masters'
    __table_args__ = (
        Index("ix_policy_masters_carrier_number", "carrier_name", "policy_number_normalized"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    account_id = Column(Integer, ForeignKey('accounts.id'), nullable=True)
    carrier_name = Column(String, nullable=True)
    naic_number = Column(String, nullable=True)
    policy_number_raw = Column(String, nullable=False)
    policy_number_normalized = Column(String, nullable=False)
    lob_code = Column(String, nullable=False)
    status = Column(String, nullable=False, default='active')
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    terms = relationship("PolicyTerm", back_populates="policy_master", cascade="all, delete-orphan")
    policies = relationship("Policy", back_populates="policy_master", foreign_keys="Policy.policy_master_id")


class PolicyTerm(Base):
    __tablename__ = 'policy_terms'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    policy_master_id = Column(Integer, ForeignKey('policy_masters.id'), nullable=False)
    term_sequence = Column(Integer, nullable=False, default=1)
    effective_date = Column(Date, nullable=True)
    expiration_date = Column(Date, nullable=True)
    term_status = Column(String, nullable=False, default='active')
    written_premium_cents = Column(Integer, nullable=True)
    currency = Column(String(3), nullable=False, default='USD')
    source_system = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    policy_master = relationship("PolicyMaster", back_populates="terms")
    policies = relationship("Policy", back_populates="policy_term", foreign_keys="Policy.policy_term_id")
    documents = relationship("Document", back_populates="policy_term", foreign_keys="Document.policy_term_id")
    transactions = relationship("PolicyTransaction", back_populates="policy_term", cascade="all, delete-orphan")


class Document(Base):
    __tablename__ = 'documents'
    __table_args__ = (UniqueConstraint("tenant_id", "id", name="uq_documents_tenant_id"),)

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    sha256 = Column(String, nullable=False)
    document_type = Column(String, nullable=False)
    source_channel = Column(String, nullable=False, default='upload')
    storage_path = Column(String, nullable=True)
    parse_status = Column(String, nullable=False, default='received')
    review_status = Column(String, nullable=False, default='pending')
    received_at = Column(DateTime, default=datetime.utcnow)
    policy_id = Column(Integer, ForeignKey('policies.id'), nullable=True)
    policy_term_id = Column(Integer, ForeignKey('policy_terms.id'), nullable=True)

    policy = relationship("Policy", back_populates="documents", foreign_keys=[policy_id])
    policy_term = relationship("PolicyTerm", back_populates="documents", foreign_keys=[policy_term_id])
    extracted_fields = relationship("ExtractedField", back_populates="document", cascade="all, delete-orphan")
    extraction_runs = relationship("ExtractionRun", back_populates="document", foreign_keys="ExtractionRun.document_id")


class ExtractedField(Base):
    __tablename__ = 'extracted_fields'
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "document_id", "selected_candidate_id"],
            [
                "extraction_candidates.tenant_id",
                "extraction_candidates.document_id",
                "extraction_candidates.id",
            ],
            name="fk_extracted_fields_selected_candidate",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_extracted_fields_tenant_id"),
        Index("ix_extracted_fields_selected_candidate_id", "selected_candidate_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    document_id = Column(Integer, ForeignKey('documents.id'), nullable=False)
    extraction_run_id = Column(Integer, ForeignKey('extraction_runs.id'), nullable=True, index=True)
    field_name = Column(String, nullable=False)
    raw_value = Column(JSON, nullable=True)
    normalized_value = Column(JSON, nullable=True)
    confidence = Column(String, nullable=True)
    provenance = Column(JSON, nullable=True)
    human_corrected = Column(Boolean, default=False)
    selected_candidate_id = Column(Integer, nullable=True)
    resolution_method = Column(String, nullable=True)
    resolver_name = Column(String, nullable=True)
    resolver_version = Column(String, nullable=True)
    system_confidence = Column(Float, nullable=True)
    review_required = Column(Boolean, nullable=True)
    reason_codes_json = Column(JSON, nullable=True)

    document = relationship("Document", back_populates="extracted_fields")
    extraction_run = relationship("ExtractionRun", back_populates="extracted_fields")


class ExtractionRun(Base):
    """Durable, non-sensitive operational record for one PDF extraction attempt."""

    __tablename__ = "extraction_runs"
    __table_args__ = (
        Index("ix_extraction_runs_document_status", "document_sha256", "status"),
        Index("ix_extraction_runs_completed_status", "completed_at", "status"),
        UniqueConstraint("tenant_id", "id", name="uq_extraction_runs_tenant_id"),
        UniqueConstraint("tenant_id", "document_id", "id", name="uq_extraction_runs_tenant_document_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    correlation_id = Column(String, nullable=False, unique=True, index=True)
    document_sha256 = Column(String, nullable=False, index=True)
    requested_policy_type = Column(String, nullable=True)
    resolved_policy_type = Column(String, nullable=True)
    document_type = Column(String, nullable=True)
    extraction_goal = Column(String, nullable=True)
    routing_source = Column(String, nullable=True)
    source = Column(String, nullable=True)
    status = Column(String, nullable=False, default="started", index=True)
    contract_version = Column(String, nullable=True)
    routing_model = Column(String, nullable=True)
    extraction_model = Column(String, nullable=True)
    config_fingerprint = Column(String, nullable=True)
    started_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    input_tokens = Column(Integer, nullable=True)
    cached_input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    total_tokens = Column(Integer, nullable=True)
    cost = Column(Float, nullable=True)
    retry_count = Column(Integer, nullable=False, default=0)
    error_class = Column(String, nullable=True)
    steps_json = Column(JSON, nullable=True)
    quality_flags_json = Column(JSON, nullable=True)
    document_id = Column(Integer, ForeignKey("documents.id"), nullable=True, index=True)
    policy_id = Column(Integer, ForeignKey("policies.id"), nullable=True, index=True)

    document = relationship("Document", back_populates="extraction_runs", foreign_keys=[document_id])
    policy = relationship("Policy", back_populates="extraction_runs", foreign_keys=[policy_id])
    extracted_fields = relationship("ExtractedField", back_populates="extraction_run")


class PipelineComponentRun(Base):
    __tablename__ = "pipeline_component_runs"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"], ondelete="RESTRICT"),
        ForeignKeyConstraint(["tenant_id", "document_id", "extraction_run_id"], ["extraction_runs.tenant_id", "extraction_runs.document_id", "extraction_runs.id"], ondelete="RESTRICT"),
        UniqueConstraint("tenant_id", "id", name="uq_pipeline_component_runs_tenant_id"),
        UniqueConstraint("tenant_id", "document_id", "id", name="uq_pipeline_component_runs_tenant_document_id"),
        CheckConstraint("attempt_number >= 1", name="ck_component_runs_attempt_positive"),
        Index("ix_component_runs_document_type", "document_id", "component_type"),
    )
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    document_id = Column(Integer, nullable=False)
    extraction_run_id = Column(Integer, nullable=False)
    component_type = Column(String, nullable=False)
    implementation_name = Column(String, nullable=False)
    implementation_version = Column(String, nullable=False)
    provider_code = Column(String, nullable=True)
    model_name = Column(String, nullable=True)
    config_fingerprint = Column(String, nullable=True)
    status = Column(String, nullable=False, default="started")
    error_class = Column(String, nullable=True)
    attempt_number = Column(Integer, nullable=False, default=1)
    started_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    total_tokens = Column(Integer, nullable=True)
    cost = Column(Float, nullable=True)


class DocumentPage(Base):
    __tablename__ = "document_pages"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"], ondelete="RESTRICT"),
        ForeignKeyConstraint(["tenant_id", "document_id", "component_run_id"], ["pipeline_component_runs.tenant_id", "pipeline_component_runs.document_id", "pipeline_component_runs.id"], ondelete="RESTRICT"),
        UniqueConstraint(
            "tenant_id",
            "document_id",
            "component_run_id",
            "page_number",
            name="uq_document_pages_tenant_document_component_run_page",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_document_pages_tenant_id"),
        UniqueConstraint("tenant_id", "document_id", "id", name="uq_document_pages_tenant_document_id"),
        CheckConstraint("page_number >= 1", name="ck_document_pages_page_positive"),
    )
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    document_id = Column(Integer, nullable=False)
    component_run_id = Column(Integer, nullable=False)
    page_number = Column(Integer, nullable=False)
    width = Column(Float, nullable=True)
    height = Column(Float, nullable=True)
    rotation_degrees = Column(Integer, nullable=True)
    quality_status = Column(String, nullable=True)
    classification = Column(String, nullable=True)
    artifact_reference = Column(String, nullable=True)


class DocumentRegion(Base):
    __tablename__ = "document_regions"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "document_id", "page_id"], ["document_pages.tenant_id", "document_pages.document_id", "document_pages.id"], ondelete="RESTRICT"),
        ForeignKeyConstraint(["tenant_id", "document_id", "component_run_id"], ["pipeline_component_runs.tenant_id", "pipeline_component_runs.document_id", "pipeline_component_runs.id"], ondelete="RESTRICT"),
        ForeignKeyConstraint(["tenant_id", "document_id", "parent_region_id"], ["document_regions.tenant_id", "document_regions.document_id", "document_regions.id"], ondelete="RESTRICT"),
        UniqueConstraint("tenant_id", "id", name="uq_document_regions_tenant_id"),
        UniqueConstraint("tenant_id", "document_id", "id", name="uq_document_regions_tenant_document_id"),
        CheckConstraint("bbox_left >= 0 AND bbox_left <= bbox_right AND bbox_right <= 1", name="ck_document_regions_horizontal_box"),
        CheckConstraint("bbox_top >= 0 AND bbox_top <= bbox_bottom AND bbox_bottom <= 1", name="ck_document_regions_vertical_box"),
    )
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    document_id = Column(Integer, nullable=False)
    page_id = Column(Integer, nullable=False)
    component_run_id = Column(Integer, nullable=False)
    parent_region_id = Column(Integer, nullable=True)
    region_type = Column(String, nullable=False)
    reading_order = Column(Integer, nullable=False, default=0)
    bbox_left = Column(Float, nullable=False)
    bbox_top = Column(Float, nullable=False)
    bbox_right = Column(Float, nullable=False)
    bbox_bottom = Column(Float, nullable=False)
    confidence = Column(Float, nullable=True)


class ExtractionCandidate(Base):
    __tablename__ = "extraction_candidates"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "document_id", "component_run_id"],
            [
                "pipeline_component_runs.tenant_id",
                "pipeline_component_runs.document_id",
                "pipeline_component_runs.id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_extraction_candidates_tenant_id"),
        UniqueConstraint(
            "tenant_id",
            "document_id",
            "id",
            name="uq_extraction_candidates_tenant_document_id",
        ),
        Index("ix_extraction_candidates_document_field", "document_id", "field_name"),
        Index(
            "ix_extraction_candidates_document_field_entity",
            "document_id",
            "field_name",
            "entity_type",
            "entity_key",
        ),
    )
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    document_id = Column(Integer, nullable=False)
    component_run_id = Column(Integer, nullable=False)
    field_name = Column(String, nullable=False)
    raw_value = Column(JSON, nullable=True)
    normalized_value = Column(JSON, nullable=True)
    producer_confidence = Column(Float, nullable=True)
    validation_status = Column(String, nullable=True)
    validation_reason_code = Column(String, nullable=True)
    entity_type = Column(String(64), nullable=True)
    entity_key = Column(Text, nullable=True)
    ordinal = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class ExtractionCandidateEvidence(Base):
    __tablename__ = "extraction_candidate_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "document_id", "candidate_id"],
            [
                "extraction_candidates.tenant_id",
                "extraction_candidates.document_id",
                "extraction_candidates.id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "document_id", "region_id"],
            [
                "document_regions.tenant_id",
                "document_regions.document_id",
                "document_regions.id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_candidate_evidence_tenant_id"),
        UniqueConstraint(
            "candidate_id",
            "region_id",
            name="uq_candidate_evidence_candidate_region",
        ),
        CheckConstraint(
            "page_number IS NULL OR page_number >= 1",
            name="ck_candidate_evidence_page_positive",
        ),
    )
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    document_id = Column(Integer, nullable=False)
    candidate_id = Column(Integer, nullable=False)
    region_id = Column(Integer, nullable=False)
    page_number = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class PolicyTransaction(Base):
    __tablename__ = 'policy_transactions'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    policy_term_id = Column(Integer, ForeignKey('policy_terms.id'), nullable=False)
    transaction_type = Column(String, nullable=False)
    transaction_status = Column(String, nullable=False, default='posted')
    transaction_effective_at = Column(DateTime, default=datetime.utcnow)
    recorded_at = Column(DateTime, default=datetime.utcnow)
    premium_delta_cents = Column(Integer, nullable=True)
    change_summary = Column(String, nullable=True)
    raw_payload = Column(JSON, nullable=True)

    policy_term = relationship("PolicyTerm", back_populates="transactions")


class PolicyLink(Base):
    __tablename__ = 'policy_links'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    from_master_id = Column(Integer, ForeignKey('policy_masters.id'), nullable=False)
    to_master_id = Column(Integer, ForeignKey('policy_masters.id'), nullable=False)
    link_type = Column(String, nullable=False)

    from_master = relationship("PolicyMaster", foreign_keys=[from_master_id])
    to_master = relationship("PolicyMaster", foreign_keys=[to_master_id])


class Policy(Base):
    __tablename__ = 'policies'
    __table_args__ = (
        Index("ix_policies_updated_at_id", "updated_at", "id"),
        Index("ix_policies_expiration_date", "expiration_date"),
    )
    
    id = Column(Integer, primary_key=True)
    customer_id = Column(Integer, ForeignKey('customers.id'), nullable=True)
    account_id = Column(Integer, ForeignKey('accounts.id'), nullable=True)
    policy_master_id = Column(Integer, ForeignKey('policy_masters.id'), nullable=True)
    policy_term_id = Column(Integer, ForeignKey('policy_terms.id'), nullable=True)
    carrier_name = Column(String)
    underwriter_name = Column(String, nullable=True)
    naic_number = Column(String)  # New
    policy_number = Column(String, unique=True, nullable=False)
    effective_date = Column(Date)
    expiration_date = Column(Date)
    account_type = Column(String)  # Personal or Commercial
    insured_name = Column(String)
    business_name = Column(String)
    
    # Insured Address Fields
    insured_address = Column(String)
    insured_city = Column(String)
    insured_state_code = Column(String)
    insured_zip = Column(String)
    
    # New Fields
    premium = Column(String) # Keeping as string to handle currency symbols if needed, or extract as float later
    premium_amount = Column(String, nullable=True)
    premium_currency = Column(String(3), nullable=True)
    premium_source = Column(String, nullable=True)
    premium_synced_at = Column(DateTime, nullable=True)
    premium_match_status = Column(String, nullable=True)
    bitrix_deal_id = Column(String, nullable=True, index=True)
    bitrix_premium = Column(String, nullable=True)
    bitrix_premium_amount = Column(String, nullable=True)
    bitrix_premium_currency = Column(String(3), nullable=True)
    state = Column(String)
    financial_responsibility_name = Column(String)
    has_full_collision = Column(Boolean)
    
    # Classification Metadata
    policy_type = Column(String)
    classification_confidence = Column(String)
    classification_signals = Column(String) # Stored as JSON string
    
    # Conditional Coverages
    has_general_liability = Column(Boolean, default=True) # New
    has_auto_liability = Column(Boolean, default=True) # New
    
    # Expanded Coverage Summaries (flags only; amounts on coverages table)

    status = Column(String, default='Active') # New Status Field
    policy_status = Column(String, default='active')
    replaced_by_policy_id = Column(Integer, ForeignKey('policies.id'), nullable=True)
    field_confidences = Column(JSON, nullable=True)
    premium_audit_flag = Column(String, nullable=True)
    document_type = Column(String, nullable=True)
    policy_data_source = Column(String, nullable=True)
    layout_fingerprint = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow) # New Timestamp Field
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )
    version = Column(Integer, nullable=False, default=1, server_default="1")
    __mapper_args__ = {
        "version_id_col": version,
        "version_id_generator": False,
    }

    # Ontology / compliance / extra fields not mapped to relational columns (JSON string)
    extraction_extras = Column(Text, nullable=True)

    # Relationships
    vehicles = relationship("Vehicle", back_populates="policy", cascade="all, delete-orphan")
    drivers = relationship("Driver", back_populates="policy", cascade="all, delete-orphan")
    coverages = relationship("Coverage", back_populates="policy", cascade="all, delete-orphan")
    history = relationship("PolicyHistory", back_populates="policy", cascade="all, delete-orphan")
    additional_interests = relationship("AdditionalInterest", back_populates="policy", cascade="all, delete-orphan")
    customer = relationship("Customer", back_populates="policies")
    account = relationship("Account", back_populates="policies", foreign_keys=[account_id])
    policy_master = relationship("PolicyMaster", back_populates="policies", foreign_keys=[policy_master_id])
    policy_term = relationship("PolicyTerm", back_populates="policies", foreign_keys=[policy_term_id])
    documents = relationship("Document", back_populates="policy", foreign_keys="Document.policy_id")
    extraction_runs = relationship("ExtractionRun", back_populates="policy", foreign_keys="ExtractionRun.policy_id")
    policy_relationships = relationship(
        "PolicyRelationship",
        foreign_keys="PolicyRelationship.policy_id",
        back_populates="policy",
        cascade="all, delete-orphan",
    )
    related_policy_relationships = relationship(
        "PolicyRelationship",
        foreign_keys="PolicyRelationship.related_policy_id",
        back_populates="related_policy",
        cascade="all, delete-orphan",
    )
    endorsements = relationship(
        "PolicyEndorsement",
        foreign_keys="PolicyEndorsement.parent_policy_id",
        back_populates="parent_policy",
        cascade="all, delete-orphan",
    )
    external_premium_snapshots = relationship(
        "ExternalPremiumSnapshot",
        back_populates="policy",
        cascade="all, delete-orphan",
    )

class IntegrationSyncRun(Base):
    __tablename__ = "integration_sync_runs"
    __table_args__ = (
        Index("ix_integration_sync_runs_integration_started", "integration", "started_at"),
    )

    id = Column(Integer, primary_key=True)
    integration = Column(String, nullable=False)
    started_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    finished_at = Column(DateTime, nullable=True)
    status = Column(String, nullable=False)
    fetched = Column(Integer, nullable=False, default=0)
    auto_matched = Column(Integer, nullable=False, default=0)
    updated = Column(Integer, nullable=False, default=0)
    unchanged = Column(Integer, nullable=False, default=0)
    skipped_protected = Column(Integer, nullable=False, default=0)
    needs_review = Column(Integer, nullable=False, default=0)
    no_match = Column(Integer, nullable=False, default=0)
    failed = Column(Integer, nullable=False, default=0)
    error_summary = Column(Text, nullable=True)
    metadata_json = Column(JSON, nullable=True)
    external_premium_snapshots = relationship(
        "ExternalPremiumSnapshot",
        back_populates="sync_run",
    )


class ExternalPremiumSnapshot(Base):
    __tablename__ = "external_premium_snapshots"
    __table_args__ = (
        Index("ix_external_premium_snapshots_policy_synced", "policy_id", "synced_at"),
    )

    id = Column(Integer, primary_key=True)
    policy_id = Column(Integer, ForeignKey("policies.id"), nullable=False)
    integration = Column(String, nullable=False)
    external_deal_id = Column(String, nullable=True)
    premium = Column(String, nullable=True)
    premium_amount = Column(String, nullable=True)
    premium_currency = Column(String(3), nullable=True)
    match_status = Column(String, nullable=True)
    applied_to_policy = Column(Boolean, nullable=False, default=False)
    sync_run_id = Column(Integer, ForeignKey("integration_sync_runs.id"), nullable=True)
    synced_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    policy = relationship("Policy", back_populates="external_premium_snapshots")
    sync_run = relationship("IntegrationSyncRun", back_populates="external_premium_snapshots")


class PolicyRelationship(Base):
    __tablename__ = 'policy_relationships'

    id = Column(Integer, primary_key=True)
    policy_id = Column(Integer, ForeignKey('policies.id'))
    related_policy_id = Column(Integer, ForeignKey('policies.id'))
    relationship_type = Column(String)  # renewal, rewrite, mid_term_change, same_customer_new_policy, canceled_replaced
    confidence = Column(String)  # confirmed, suggested
    created_at = Column(DateTime, default=datetime.utcnow)

    policy = relationship("Policy", foreign_keys=[policy_id], back_populates="policy_relationships")
    related_policy = relationship("Policy", foreign_keys=[related_policy_id], back_populates="related_policy_relationships")


class PolicyEndorsement(Base):
    __tablename__ = 'policy_endorsements'

    id = Column(Integer, primary_key=True)
    parent_policy_id = Column(Integer, ForeignKey('policies.id'), nullable=True)
    parent_policy_number = Column(String)
    endorsement_type = Column(String)
    endorsement_form_number = Column(String, nullable=True)
    effective_date = Column(Date, nullable=True)
    changes_summary = Column(Text, nullable=True)
    file_hash = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)

    parent_policy = relationship("Policy", foreign_keys=[parent_policy_id], back_populates="endorsements")

class Vehicle(Base):
    __tablename__ = 'vehicles'
    
    id = Column(Integer, primary_key=True)
    policy_id = Column(Integer, ForeignKey('policies.id'))
    year = Column(Integer)
    make = Column(String)
    model = Column(String)
    vin = Column(String)
    gvw = Column(Integer) # Gross Vehicle Weight
    vehicle_type = Column(String)
    chassis = Column(String)
    body = Column(String)

    policy = relationship("Policy", back_populates="vehicles")
    coverages = relationship("Coverage", back_populates="vehicle")

class Driver(Base):
    __tablename__ = 'drivers'
    
    id = Column(Integer, primary_key=True)
    policy_id = Column(Integer, ForeignKey('policies.id'))
    full_name = Column(String)
    license_number = Column(String)
    is_excluded = Column(Boolean, default=False)

    policy = relationship("Policy", back_populates="drivers")

class AdditionalInterest(Base):
    __tablename__ = 'additional_interests'
    
    id = Column(Integer, primary_key=True)
    policy_id = Column(Integer, ForeignKey('policies.id'))
    name = Column(String)
    address = Column(String)
    interest_type = Column(String) # e.g. "Certificate Holder", "Additional Insured", "Loss Payee"
    
    policy = relationship("Policy", back_populates="additional_interests")

class Coverage(Base):
    __tablename__ = 'coverages'
    
    id = Column(Integer, primary_key=True)
    policy_id = Column(Integer, ForeignKey('policies.id'))
    vehicle_id = Column(Integer, ForeignKey('vehicles.id'), nullable=True)
    type = Column(String) # Legacy "display name"
    coverage_code = Column(String) # New Ontology Code
    family = Column(String) # New Ontology Family
    
    # Ontology Limits
    per_person = Column(Integer, nullable=True)     # Replaces limit_per_person
    per_accident = Column(Integer, nullable=True)   # Replaces limit_per_accident
    per_occurrence = Column(Integer, nullable=True) # New
    combined_single_limit = Column(Integer, nullable=True) # New (CSL)
    aggregate = Column(Integer, nullable=True)      # New
    
    # Legacy aliases (mapped to new columns in code if needed, or kept for backward compat)
    limit_per_person = Column(Integer, nullable=True)
    limit_per_accident = Column(Integer, nullable=True)
    limit_property_damage = Column(Integer, nullable=True) # Maps to per_occurrence for PD
    
    deductible = Column(Integer, nullable=True)
    limit_descriptor = Column(String, nullable=True)

    policy = relationship("Policy", back_populates="coverages")
    vehicle = relationship("Vehicle", back_populates="coverages")

def _normalize_db_name(db_name: str) -> str:
    if db_name == ":memory:":
        return db_name
    return os.path.abspath(db_name)


def _sqlite_db_name_from_url(url: str) -> str:
    parsed = make_url(url)
    if parsed.get_backend_name() != "sqlite":
        raise ValueError("Expected a SQLite database URL")
    return parsed.database or ":memory:"


def _create_sqlite_engine(db_name: str):
    normalized_name = _normalize_db_name(db_name)
    connect_args = {}
    if normalized_name != ":memory:":
        connect_args["timeout"] = _SQLITE_BUSY_TIMEOUT_MS / 1000
    return create_engine(f"sqlite:///{normalized_name}", connect_args=connect_args)


def _acquire_sqlite_schema_lock(connection, db_name: str) -> None:
    if _normalize_db_name(db_name) == ":memory:":
        return
    connection.exec_driver_sql(f"PRAGMA busy_timeout = {_SQLITE_BUSY_TIMEOUT_MS}")
    # Serialize schema bootstrap across workers so checkfirst/create_all cannot race.
    connection.exec_driver_sql("BEGIN EXCLUSIVE")


def _apply_sqlite_compatibility_upgrades(connection) -> None:
    insp = inspect(connection)
    policy_cols = {c["name"] for c in insp.get_columns("policies")}
    if "extraction_extras" not in policy_cols:
        connection.execute(text("ALTER TABLE policies ADD COLUMN extraction_extras TEXT"))
    if "underwriter_name" not in policy_cols:
        connection.execute(text("ALTER TABLE policies ADD COLUMN underwriter_name VARCHAR"))
    if "updated_at" not in policy_cols:
        connection.execute(text("ALTER TABLE policies ADD COLUMN updated_at DATETIME"))
        connection.execute(
            text(
                "UPDATE policies "
                "SET updated_at = COALESCE(created_at, CURRENT_TIMESTAMP) "
                "WHERE updated_at IS NULL"
            )
        )
    if "version" not in policy_cols:
        connection.execute(
            text("ALTER TABLE policies ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
        )
    connection.execute(text("UPDATE policies SET version = 1 WHERE version IS NULL"))
    connection.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_policies_updated_at_id "
            "ON policies (updated_at, id)"
        )
    )
    if "expiration_date" in policy_cols:
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_policies_expiration_date "
                "ON policies (expiration_date)"
            )
        )

    usage_cols = {c["name"] for c in insp.get_columns("api_usage")}
    if "correlation_id" not in usage_cols:
        connection.execute(text("ALTER TABLE api_usage ADD COLUMN correlation_id VARCHAR"))
    if "error_message" not in usage_cols:
        connection.execute(text("ALTER TABLE api_usage ADD COLUMN error_message TEXT"))
    if "latency_ms" not in usage_cols:
        connection.execute(text("ALTER TABLE api_usage ADD COLUMN latency_ms INTEGER"))
    if "cached_input_tokens" not in usage_cols:
        connection.execute(text("ALTER TABLE api_usage ADD COLUMN cached_input_tokens INTEGER"))
    if "total_tokens" not in usage_cols:
        connection.execute(text("ALTER TABLE api_usage ADD COLUMN total_tokens INTEGER"))

    customer_cols = {c["name"] for c in insp.get_columns("customers")}
    if "primary_email" not in customer_cols:
        connection.execute(text("ALTER TABLE customers ADD COLUMN primary_email VARCHAR"))
    if "primary_phone" not in customer_cols:
        connection.execute(text("ALTER TABLE customers ADD COLUMN primary_phone VARCHAR"))
    if "needs_real_name_entry" not in customer_cols:
        connection.execute(text("ALTER TABLE customers ADD COLUMN needs_real_name_entry BOOLEAN DEFAULT 0"))
    if "party_id" not in customer_cols:
        connection.execute(text("ALTER TABLE customers ADD COLUMN party_id INTEGER"))
    if "account_id" not in customer_cols:
        connection.execute(text("ALTER TABLE customers ADD COLUMN account_id INTEGER"))
    if "version" not in customer_cols:
        connection.execute(
            text("ALTER TABLE customers ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
        )
    connection.execute(text("UPDATE customers SET version = 1 WHERE version IS NULL"))

    policy_cols_refresh = {c["name"] for c in insp.get_columns("policies")}
    if "account_id" not in policy_cols_refresh:
        connection.execute(text("ALTER TABLE policies ADD COLUMN account_id INTEGER"))
    if "policy_master_id" not in policy_cols_refresh:
        connection.execute(text("ALTER TABLE policies ADD COLUMN policy_master_id INTEGER"))
    if "policy_term_id" not in policy_cols_refresh:
        connection.execute(text("ALTER TABLE policies ADD COLUMN policy_term_id INTEGER"))

    entity_cols = {c["name"] for c in insp.get_columns("customer_entities")}
    if "entity_name" not in entity_cols:
        connection.execute(text("ALTER TABLE customer_entities ADD COLUMN entity_name VARCHAR"))
    if "entity_type" not in entity_cols:
        connection.execute(text("ALTER TABLE customer_entities ADD COLUMN entity_type VARCHAR"))
    if "is_primary" not in entity_cols:
        connection.execute(text("ALTER TABLE customer_entities ADD COLUMN is_primary BOOLEAN DEFAULT 0"))
    if "source" not in entity_cols:
        connection.execute(text("ALTER TABLE customer_entities ADD COLUMN source VARCHAR"))
    if "first_seen" not in entity_cols:
        connection.execute(text("ALTER TABLE customer_entities ADD COLUMN first_seen DATETIME"))

    table_names = set(insp.get_table_names())
    if "extracted_fields" in table_names:
        extracted_field_cols = {c["name"] for c in insp.get_columns("extracted_fields")}
        if "tenant_id" not in extracted_field_cols:
            connection.execute(
                text(
                    "ALTER TABLE extracted_fields "
                    "ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1"
                )
            )
        if "extraction_run_id" not in extracted_field_cols:
            connection.execute(
                text("ALTER TABLE extracted_fields ADD COLUMN extraction_run_id INTEGER")
            )
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_extracted_fields_extraction_run_id "
                    "ON extracted_fields (extraction_run_id)"
                )
            )
        if "selected_candidate_id" not in extracted_field_cols:
            connection.execute(
                text("ALTER TABLE extracted_fields ADD COLUMN selected_candidate_id INTEGER")
            )
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_extracted_fields_selected_candidate_id "
                    "ON extracted_fields (selected_candidate_id)"
                )
            )
        if "resolution_method" not in extracted_field_cols:
            connection.execute(
                text("ALTER TABLE extracted_fields ADD COLUMN resolution_method VARCHAR")
            )
        if "resolver_name" not in extracted_field_cols:
            connection.execute(
                text("ALTER TABLE extracted_fields ADD COLUMN resolver_name VARCHAR")
            )
        if "resolver_version" not in extracted_field_cols:
            connection.execute(
                text("ALTER TABLE extracted_fields ADD COLUMN resolver_version VARCHAR")
            )
        if "system_confidence" not in extracted_field_cols:
            connection.execute(
                text("ALTER TABLE extracted_fields ADD COLUMN system_confidence FLOAT")
            )
        if "review_required" not in extracted_field_cols:
            connection.execute(
                text("ALTER TABLE extracted_fields ADD COLUMN review_required BOOLEAN")
            )
        if "reason_codes_json" not in extracted_field_cols:
            connection.execute(
                text("ALTER TABLE extracted_fields ADD COLUMN reason_codes_json TEXT")
            )
    if "extraction_candidates" in table_names:
        candidate_cols = {c["name"] for c in insp.get_columns("extraction_candidates")}
        if "entity_type" not in candidate_cols:
            connection.execute(
                text(
                    "ALTER TABLE extraction_candidates "
                    "ADD COLUMN entity_type VARCHAR(64)"
                )
            )
        if "entity_key" not in candidate_cols:
            connection.execute(
                text("ALTER TABLE extraction_candidates ADD COLUMN entity_key TEXT")
            )
        if "ordinal" not in candidate_cols:
            connection.execute(
                text("ALTER TABLE extraction_candidates ADD COLUMN ordinal INTEGER")
            )
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS "
                "ix_extraction_candidates_document_field_entity "
                "ON extraction_candidates "
                "(document_id, field_name, entity_type, entity_key)"
            )
        )
    if "oauth_states" in table_names:
        oauth_state_cols = {c["name"] for c in insp.get_columns("oauth_states")}
        if "code_verifier" not in oauth_state_cols:
            connection.execute(text("ALTER TABLE oauth_states ADD COLUMN code_verifier TEXT"))

    if "app_users" in table_names:
        app_user_cols = {c["name"] for c in insp.get_columns("app_users")}
        if "google_subject" not in app_user_cols:
            connection.execute(text("ALTER TABLE app_users ADD COLUMN google_subject VARCHAR"))
        if "google_issuer" not in app_user_cols:
            connection.execute(text("ALTER TABLE app_users ADD COLUMN google_issuer VARCHAR"))
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_app_users_google_subject "
                "ON app_users (google_subject)"
            )
        )

    if "coverages" in table_names:
        coverage_cols = {c["name"] for c in insp.get_columns("coverages")}
        if "limit_descriptor" not in coverage_cols:
            connection.execute(text("ALTER TABLE coverages ADD COLUMN limit_descriptor VARCHAR"))

    if "premium_amount" not in policy_cols:
        connection.execute(text("ALTER TABLE policies ADD COLUMN premium_amount VARCHAR"))
    if "premium_currency" not in policy_cols:
        connection.execute(text("ALTER TABLE policies ADD COLUMN premium_currency VARCHAR(3)"))
    if "premium_source" not in policy_cols:
        connection.execute(text("ALTER TABLE policies ADD COLUMN premium_source VARCHAR"))
    if "premium_synced_at" not in policy_cols:
        connection.execute(text("ALTER TABLE policies ADD COLUMN premium_synced_at DATETIME"))
    if "premium_match_status" not in policy_cols:
        connection.execute(text("ALTER TABLE policies ADD COLUMN premium_match_status VARCHAR"))
    if "bitrix_deal_id" not in policy_cols:
        connection.execute(text("ALTER TABLE policies ADD COLUMN bitrix_deal_id VARCHAR"))
        connection.execute(
            text("CREATE INDEX IF NOT EXISTS ix_policies_bitrix_deal_id ON policies (bitrix_deal_id)")
        )
    policy_cols_refresh = {c["name"] for c in insp.get_columns("policies")}
    if "bitrix_premium" not in policy_cols_refresh:
        connection.execute(text("ALTER TABLE policies ADD COLUMN bitrix_premium VARCHAR"))
    if "bitrix_premium_amount" not in policy_cols_refresh:
        connection.execute(text("ALTER TABLE policies ADD COLUMN bitrix_premium_amount VARCHAR"))
    if "bitrix_premium_currency" not in policy_cols_refresh:
        connection.execute(text("ALTER TABLE policies ADD COLUMN bitrix_premium_currency VARCHAR(3)"))

    if "integration_sync_runs" not in table_names:
        Base.metadata.tables["integration_sync_runs"].create(connection)
    if "external_premium_snapshots" not in table_names:
        Base.metadata.tables["external_premium_snapshots"].create(connection)


def init_db(db_name="insurance_data.db"):
    """
    Initializes the database engine and schema.

    Uses DATABASE_URL when set (PostgreSQL), otherwise SQLite.
    SQLite-only runtime ALTER helpers remain for local legacy files.
    """
    url = resolve_database_url(db_name)
    if is_postgres_url(url):
        engine = create_engine(url, **engine_kwargs(url))
        from core.postgres_schema import verify_postgres_schema

        verify_postgres_schema(engine)
        return engine

    sqlite_db_name = _sqlite_db_name_from_url(url)
    engine = _create_sqlite_engine(sqlite_db_name)
    with engine.connect() as connection:
        if engine.dialect.name == "sqlite":
            _acquire_sqlite_schema_lock(connection, sqlite_db_name)
        try:
            Base.metadata.create_all(connection)
            if engine.dialect.name == "sqlite":
                _apply_sqlite_compatibility_upgrades(connection)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    return engine


def get_db_engine(db_name="insurance_data.db"):
    resolved_url = resolve_database_url(db_name)
    cache_key = resolved_url
    with _ENGINE_CACHE_LOCK:
        engine = _ENGINE_CACHE.get(cache_key)
        if engine is None:
            engine = init_db(db_name)
            _ENGINE_CACHE[cache_key] = engine
        return engine

def get_session(engine):
    Session = sessionmaker(bind=engine)
    return Session()

# Late import to register PolicyHistory model with SQLAlchemy mapper
# before any session uses Policy.history relationship. Do not move.
from core import history_model  # noqa: F401, E402
PolicyHistory = history_model.PolicyHistory
