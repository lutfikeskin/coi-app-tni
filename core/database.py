import os
import threading
from datetime import datetime
from typing import ClassVar

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    false,
    inspect,
    text,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url
from sqlalchemy.orm import declarative_base, deferred, relationship, sessionmaker

from core.db_config import engine_kwargs, is_postgres_url, resolve_database_url

Base = declarative_base()
_ENGINE_CACHE: dict[str, object] = {}
_ENGINE_CACHE_LOCK = threading.Lock()
_SQLITE_BUSY_TIMEOUT_MS = 60_000


class ApiUsage(Base):
    __tablename__ = "api_usage"

    id = Column(Integer, primary_key=True)
    timestamp = Column(DateTime, default=datetime.utcnow, index=True)
    model_name = Column(String, index=True)
    input_tokens = Column(Integer)
    cached_input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer)
    total_tokens = Column(Integer, nullable=True)
    cost = Column(Float)  # Estimated USD
    status = Column(String, index=True)  # success/failure/budget_blocked
    request_type = Column(String, index=True)  # e.g. "scout", "extraction", "query"
    correlation_id = Column(String, index=True, nullable=True)
    error_message = Column(Text, nullable=True)
    latency_ms = Column(Integer, nullable=True)


class AppEvent(Base):
    __tablename__ = "app_events"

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
    __tablename__ = "app_users"
    __table_args__ = (
        Index(
            "uq_app_users_bitrix_user_id",
            "bitrix_user_id",
            unique=True,
            postgresql_where=text("bitrix_user_id IS NOT NULL"),
            sqlite_where=text("bitrix_user_id IS NOT NULL"),
        ),
    )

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
    # Bitrix24 user this staff member is, matched by email during the Bitrix sync.
    bitrix_user_id = Column(String(32), nullable=True)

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
    __table_args__ = (Index("ix_web_sessions_user_active", "app_user_id", "revoked_at"),)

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
    __table_args__ = (Index("ix_audit_events_object", "object_type", "object_id"),)

    id = Column(Integer, primary_key=True)
    event_uuid = Column(String(36), nullable=False, unique=True, index=True)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    actor_user_id = Column(
        Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True, index=True
    )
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
    __tablename__ = "oauth_states"

    id = Column(Integer, primary_key=True)
    state = Column(String, nullable=False, unique=True, index=True)
    email = Column(String, nullable=False, index=True)
    purpose = Column(String, nullable=False, index=True)
    redirect_after = Column(String, nullable=True)
    code_verifier = Column(Text, nullable=True)
    app_user_id = Column(
        Integer, ForeignKey("app_users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    web_session_id = Column(
        Integer, ForeignKey("web_sessions.id", ondelete="CASCADE"), nullable=True, index=True
    )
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
    cc_recipients_json = Column(JSON, nullable=False, default=list)
    allow_blank_recipient = Column(Boolean, nullable=False, default=False)
    subject = Column(String, nullable=False)
    body_text = Column(Text, nullable=False)
    attachment_filename = Column(String, nullable=False)
    attachment_pdf = deferred(Column(LargeBinary, nullable=True))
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
    __tablename__ = "customers"
    __table_args__ = (Index("ix_customers_tenant_id", "tenant_id"),)

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1, server_default="1")
    full_name = Column(String, nullable=False)
    primary_email = Column(String, nullable=True)
    primary_phone = Column(String, nullable=True)
    needs_real_name_entry = Column(Boolean, default=False)
    party_id = Column(Integer, ForeignKey("parties.id"), nullable=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    version = Column(Integer, nullable=False, default=1, server_default="1")
    __mapper_args__: ClassVar[dict[str, object]] = {
        "version_id_col": version,
        "version_id_generator": False,
    }

    entities = relationship(
        "CustomerEntity", back_populates="customer", cascade="all, delete-orphan"
    )
    policies = relationship("Policy", back_populates="customer")
    party = relationship("Party", foreign_keys=[party_id])
    account = relationship("Account", foreign_keys=[account_id])


class CustomerEntity(Base):
    __tablename__ = "customer_entities"
    __table_args__ = (
        Index("ix_customer_entities_customer_id", "customer_id"),
        Index("ix_customer_entities_tenant_customer", "tenant_id", "customer_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1, server_default="1")
    customer_id = Column(Integer, ForeignKey("customers.id"))
    entity_name = Column(String, nullable=False)
    entity_type = Column(String)  # personal, business, dba, maiden_name
    is_primary = Column(Boolean, default=False)
    source = Column(String)  # extraction, manual
    first_seen = Column(DateTime, default=datetime.utcnow)

    customer = relationship("Customer", back_populates="entities")


class Party(Base):
    __tablename__ = "parties"
    __table_args__ = (
        # Tenant-safe composite FK target for external_references and contact points.
        Index("uq_parties_tenant_id", "tenant_id", "id", unique=True),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    party_type = Column(String, nullable=False)
    legal_name = Column(String, nullable=False)
    display_name = Column(String, nullable=False)
    status = Column(String, nullable=False, default="active")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    aliases = relationship("PartyAlias", back_populates="party", cascade="all, delete-orphan")
    roles = relationship("AccountPartyRole", back_populates="party", cascade="all, delete-orphan")
    # Read side only; PartyContactService is the writer.
    contact_points = relationship(
        "PartyContactPoint",
        viewonly=True,
        order_by=lambda: (
            PartyContactPoint.is_primary.desc(),
            PartyContactPoint.kind,
            PartyContactPoint.id,
        ),
    )


class PartyContactPoint(Base):
    """One phone number or email address of a party, owned by the source that supplied it."""

    __tablename__ = "party_contact_points"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "party_id"],
            ["parties.tenant_id", "parties.id"],
            ondelete="CASCADE",
            name="fk_party_contact_points_party_tenant",
        ),
        CheckConstraint("tenant_id > 0", name="ck_party_contact_points_tenant_positive"),
        CheckConstraint("kind IN ('phone', 'email')", name="ck_party_contact_points_kind"),
        CheckConstraint("length(value) > 0", name="ck_party_contact_points_value_nonempty"),
        CheckConstraint(
            "length(normalized_value) > 0", name="ck_party_contact_points_normalized_nonempty"
        ),
        CheckConstraint("length(source) > 0", name="ck_party_contact_points_source_nonempty"),
        Index(
            "uq_party_contact_points_active",
            "tenant_id",
            "party_id",
            "kind",
            "normalized_value",
            "source",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
            sqlite_where=text("ended_at IS NULL"),
        ),
        Index(
            "uq_party_contact_points_primary",
            "tenant_id",
            "party_id",
            "kind",
            unique=True,
            postgresql_where=text("is_primary AND ended_at IS NULL"),
            sqlite_where=text("is_primary = 1 AND ended_at IS NULL"),
        ),
        Index("ix_party_contact_points_lookup", "tenant_id", "kind", "normalized_value"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False)
    party_id = Column(Integer, nullable=False)
    kind = Column(String(16), nullable=False)
    value = Column(String(320), nullable=False)
    normalized_value = Column(String(320), nullable=False)
    label = Column(String(32), nullable=True)
    is_primary = Column(Boolean, nullable=False, default=False, server_default=false())
    source = Column(String(32), nullable=False)
    first_seen_at = Column(DateTime, nullable=False)
    last_seen_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    ended_at = Column(DateTime, nullable=True)


class ExternalReference(Base):
    """Maps one record in an outside system to exactly one local party or account."""

    __tablename__ = "external_references"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "party_id"],
            ["parties.tenant_id", "parties.id"],
            ondelete="RESTRICT",
            name="fk_external_references_party_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "account_id"],
            ["accounts.tenant_id", "accounts.id"],
            ondelete="RESTRICT",
            name="fk_external_references_account_tenant",
        ),
        CheckConstraint("tenant_id > 0", name="ck_external_references_tenant_positive"),
        CheckConstraint("length(source_system) > 0", name="ck_external_references_source_nonempty"),
        CheckConstraint("length(external_type) > 0", name="ck_external_references_type_nonempty"),
        CheckConstraint("length(external_id) > 0", name="ck_external_references_id_nonempty"),
        CheckConstraint(
            "(party_id IS NULL) <> (account_id IS NULL)", name="ck_external_references_one_target"
        ),
        Index(
            "uq_external_references_source",
            "tenant_id",
            "source_system",
            "external_type",
            "external_id",
            unique=True,
        ),
        Index("ix_external_references_party", "tenant_id", "party_id"),
        Index("ix_external_references_account", "tenant_id", "account_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False)
    source_system = Column(String(32), nullable=False)
    external_type = Column(String(32), nullable=False)
    external_id = Column(String(64), nullable=False)
    party_id = Column(Integer, nullable=True)
    account_id = Column(Integer, nullable=True)
    first_seen_at = Column(DateTime, nullable=False)
    last_seen_at = Column(DateTime, nullable=False)


class PartyAlias(Base):
    __tablename__ = "party_aliases"
    __table_args__ = (Index("ix_party_aliases_party_id", "party_id"),)

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    party_id = Column(Integer, ForeignKey("parties.id"), nullable=False)
    alias_type = Column(String, nullable=False)
    alias_text = Column(String, nullable=False)
    is_primary = Column(Boolean, default=False)
    source = Column(String, nullable=True)
    first_seen = Column(DateTime, default=datetime.utcnow)

    party = relationship("Party", back_populates="aliases")


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        # Tenant-safe composite FK target for external_references.
        Index("uq_accounts_tenant_id", "tenant_id", "id", unique=True),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    account_type = Column(String, nullable=False)
    display_name = Column(String, nullable=False)
    status = Column(String, nullable=False, default="active")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    roles = relationship("AccountPartyRole", back_populates="account", cascade="all, delete-orphan")
    policies = relationship("Policy", back_populates="account", foreign_keys="Policy.account_id")
    assignment_decisions = relationship("AccountAssignmentDecision", back_populates="account")


class AccountPartyRole(Base):
    __tablename__ = "account_party_roles"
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
        Index("ix_account_party_roles_party_id", "party_id"),
        Index("ix_account_party_roles_account_id", "account_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False)
    party_id = Column(Integer, ForeignKey("parties.id"), nullable=False)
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
        Index(
            "uq_assignment_decision_tenant_idempotency", "tenant_id", "idempotency_key", unique=True
        ),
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
    __tablename__ = "policy_masters"
    __table_args__ = (
        Index("ix_policy_masters_carrier_number", "carrier_name", "policy_number_normalized"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=True)
    carrier_name = Column(String, nullable=True)
    naic_number = Column(String, nullable=True)
    policy_number_raw = Column(String, nullable=False)
    policy_number_normalized = Column(String, nullable=False)
    lob_code = Column(String, nullable=False)
    status = Column(String, nullable=False, default="active")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    terms = relationship("PolicyTerm", back_populates="policy_master", cascade="all, delete-orphan")
    policies = relationship(
        "Policy", back_populates="policy_master", foreign_keys="Policy.policy_master_id"
    )


class PolicyTerm(Base):
    __tablename__ = "policy_terms"
    __table_args__ = (
        # Tenant-safe composite FK target for policy_revisions.
        Index("uq_policy_terms_tenant_id", "tenant_id", "id", unique=True),
        Index(
            "uq_policy_terms_master_sequence",
            "policy_master_id",
            "term_sequence",
            unique=True,
        ),
        Index("ix_policy_terms_policy_master_id", "policy_master_id"),
        Index(
            "ix_policy_terms_tenant_master_certificate",
            "tenant_id",
            "master_policy_number",
            "certificate_number",
        ),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    policy_master_id = Column(Integer, ForeignKey("policy_masters.id"), nullable=False)
    term_sequence = Column(Integer, nullable=False, default=1)
    effective_date = Column(Date, nullable=True)
    expiration_date = Column(Date, nullable=True)
    term_status = Column(String, nullable=False, default="active")
    written_premium_cents = Column(BigInteger, nullable=True)
    currency = Column(String(3), nullable=False, default="USD")
    source_system = Column(String, nullable=True)
    master_policy_number = Column(String, nullable=True)
    certificate_number = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    policy_master = relationship("PolicyMaster", back_populates="terms")
    policies = relationship(
        "Policy", back_populates="policy_term", foreign_keys="Policy.policy_term_id"
    )
    documents = relationship(
        "Document", back_populates="policy_term", foreign_keys="Document.policy_term_id"
    )
    transactions = relationship(
        "PolicyTransaction", back_populates="policy_term", cascade="all, delete-orphan"
    )


class PolicyRevision(Base):
    """Immutable historical authority for one canonical policy state.

    Current operational write authority remains mutable ``Policy`` plus child
    tables. Composite foreign keys enforce tenant ownership of the term, of
    the predecessor revision, and (since M4) of the optional source document
    and extraction run recorded on newly created revisions.
    """

    __tablename__ = "policy_revisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "policy_term_id"],
            ["policy_terms.tenant_id", "policy_terms.id"],
            ondelete="RESTRICT",
            name="fk_policy_revisions_term_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "policy_term_id", "previous_revision_id"],
            [
                "policy_revisions.tenant_id",
                "policy_revisions.policy_term_id",
                "policy_revisions.id",
            ],
            ondelete="RESTRICT",
            name="fk_policy_revisions_previous_revision",
        ),
        ForeignKeyConstraint(
            ["actor_user_id"],
            ["app_users.id"],
            ondelete="SET NULL",
            name="fk_policy_revisions_actor_user",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "source_document_id"],
            ["documents.tenant_id", "documents.id"],
            ondelete="RESTRICT",
            name="fk_policy_revisions_source_document",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "source_extraction_run_id"],
            ["extraction_runs.tenant_id", "extraction_runs.id"],
            ondelete="RESTRICT",
            name="fk_policy_revisions_source_extraction_run",
        ),
        # A referenced extraction run must always resolve to the stored
        # source document as well.
        CheckConstraint(
            "source_extraction_run_id IS NULL OR source_document_id IS NOT NULL",
            name="ck_policy_revisions_source_run_implies_document",
        ),
        Index("uq_policy_revisions_tenant_id", "tenant_id", "id", unique=True),
        UniqueConstraint(
            "tenant_id",
            "policy_term_id",
            "id",
            name="uq_policy_revisions_tenant_term_id",
        ),
        UniqueConstraint(
            "tenant_id",
            "policy_term_id",
            "revision_number",
            name="uq_policy_revisions_revision_number",
        ),
        CheckConstraint("tenant_id > 0", name="ck_policy_revisions_tenant_positive"),
        CheckConstraint("revision_number > 0", name="ck_policy_revisions_number_positive"),
        CheckConstraint(
            "length(content_hash) = 64 AND content_hash = lower(content_hash)",
            name="ck_policy_revisions_hash_format",
        ),
        CheckConstraint(
            "length(snapshot_schema_version) > 0",
            name="ck_policy_revisions_schema_version_nonempty",
        ),
        CheckConstraint("length(source_kind) > 0", name="ck_policy_revisions_source_nonempty"),
        CheckConstraint("length(change_kind) > 0", name="ck_policy_revisions_change_nonempty"),
        CheckConstraint(
            "previous_revision_id IS NULL OR previous_revision_id <> id",
            name="ck_policy_revisions_no_self_predecessor",
        ),
        Index("ix_policy_revisions_previous", "previous_revision_id"),
        Index("ix_policy_revisions_actor_user", "actor_user_id"),
        Index(
            "ix_policy_revisions_source_document",
            "tenant_id",
            "source_document_id",
        ),
        Index(
            "ix_policy_revisions_source_run",
            "tenant_id",
            "source_extraction_run_id",
        ),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False)
    policy_term_id = Column(Integer, nullable=False)
    revision_number = Column(Integer, nullable=False)
    previous_revision_id = Column(Integer, nullable=True)
    snapshot_schema_version = Column(String, nullable=False)
    canonical_snapshot = Column(
        JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False
    )
    content_hash = Column(String(64), nullable=False)
    change_kind = Column(String, nullable=False)
    effective_at = Column(DateTime, nullable=True)
    recorded_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    source_kind = Column(String, nullable=False)
    source_system = Column(String, nullable=True)
    source_occurred_at = Column(String, nullable=True)
    actor_user_id = Column(Integer, nullable=True)
    source_correlation_id = Column(String, nullable=True)
    # M4 provenance: validated same-tenant source references. Nullable so
    # sources without durable document/run identifiers stay supported.
    source_document_id = Column(Integer, nullable=True)
    source_extraction_run_id = Column(Integer, nullable=True)

    policy_term = relationship("PolicyTerm")


class PolicyRevisionChange(Base):
    """Bounded predecessor-change metadata for exactly one revision.

    Both endpoints are composite tenant- and term-safe foreign keys into
    ``policy_revisions``: the declared tenant and policy term must own both
    revisions. One row exists per target revision (revision 1 stores a null
    ``from_revision_id``). Storage is deterministic and bounded: canonical
    field paths plus a fixed non-sensitive summary; never changed values.
    """

    __tablename__ = "policy_revision_changes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "policy_term_id"],
            ["policy_terms.tenant_id", "policy_terms.id"],
            ondelete="RESTRICT",
            name="fk_policy_revision_changes_term_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "policy_term_id", "from_revision_id"],
            [
                "policy_revisions.tenant_id",
                "policy_revisions.policy_term_id",
                "policy_revisions.id",
            ],
            ondelete="RESTRICT",
            name="fk_policy_revision_changes_from_revision",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "policy_term_id", "to_revision_id"],
            [
                "policy_revisions.tenant_id",
                "policy_revisions.policy_term_id",
                "policy_revisions.id",
            ],
            ondelete="CASCADE",
            name="fk_policy_revision_changes_to_revision",
        ),
        UniqueConstraint(
            "tenant_id",
            "to_revision_id",
            name="uq_policy_revision_changes_to_revision",
        ),
        CheckConstraint("tenant_id > 0", name="ck_policy_revision_changes_tenant_positive"),
        CheckConstraint(
            "from_revision_id IS NULL OR from_revision_id <> to_revision_id",
            name="ck_policy_revision_changes_distinct_endpoints",
        ),
        Index("ix_policy_revision_changes_from_revision", "from_revision_id"),
        Index(
            "ix_policy_revision_changes_term",
            "tenant_id",
            "policy_term_id",
        ),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False)
    policy_term_id = Column(Integer, nullable=False)
    from_revision_id = Column(Integer, nullable=True)
    to_revision_id = Column(Integer, nullable=False)
    changed_paths = Column(JSON, nullable=False)
    change_summary_json = Column(JSON, nullable=False)


class DocumentLink(Base):
    """Deliberately narrow document-to-revision source link (M4 only).

    Only ``document -> policy_revision`` with ``link_role='source'`` exists;
    account / party / master / term targets remain out of scope until a later
    milestone requires them. Both parents are tenant-composite foreign keys,
    so a link can never cross tenants.
    """

    __tablename__ = "document_links"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            ondelete="CASCADE",
            name="fk_document_links_document_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "policy_revision_id"],
            ["policy_revisions.tenant_id", "policy_revisions.id"],
            ondelete="CASCADE",
            name="fk_document_links_revision_tenant",
        ),
        CheckConstraint("link_role = 'source'", name="ck_document_links_source_role"),
        UniqueConstraint(
            "tenant_id",
            "policy_revision_id",
            name="uq_document_links_revision_source",
        ),
        Index("ix_document_links_document", "tenant_id", "document_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False)
    document_id = Column(Integer, nullable=False)
    policy_revision_id = Column(Integer, nullable=False)
    link_role = Column(String, nullable=False, default="source")


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        # Tenant-safe composite FK target for policy-revision provenance.
        Index("uq_documents_tenant_id", "tenant_id", "id", unique=True),
        Index("ix_documents_policy_id", "policy_id"),
        Index("ix_documents_policy_term_id", "policy_term_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    sha256 = Column(String, nullable=False)
    document_type = Column(String, nullable=False)
    source_channel = Column(String, nullable=False, default="upload")
    storage_path = Column(String, nullable=True)
    parse_status = Column(String, nullable=False, default="received")
    review_status = Column(String, nullable=False, default="pending")
    received_at = Column(DateTime, default=datetime.utcnow)
    policy_id = Column(Integer, ForeignKey("policies.id"), nullable=True)
    policy_term_id = Column(Integer, ForeignKey("policy_terms.id"), nullable=True)

    policy = relationship("Policy", back_populates="documents", foreign_keys=[policy_id])
    policy_term = relationship(
        "PolicyTerm", back_populates="documents", foreign_keys=[policy_term_id]
    )
    extracted_fields = relationship(
        "ExtractedField", back_populates="document", cascade="all, delete-orphan"
    )
    extraction_runs = relationship(
        "ExtractionRun", back_populates="document", foreign_keys="ExtractionRun.document_id"
    )


class ExtractedField(Base):
    __tablename__ = "extracted_fields"
    __table_args__ = (Index("ix_extracted_fields_document_id", "document_id"),)

    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("documents.id"), nullable=False)
    extraction_run_id = Column(Integer, ForeignKey("extraction_runs.id"), nullable=True, index=True)
    field_name = Column(String, nullable=False)
    raw_value = Column(JSON, nullable=True)
    normalized_value = Column(JSON, nullable=True)
    confidence = Column(String, nullable=True)
    provenance = Column(JSON, nullable=True)
    human_corrected = Column(Boolean, default=False)

    document = relationship("Document", back_populates="extracted_fields")
    extraction_run = relationship("ExtractionRun", back_populates="extracted_fields")


class ExtractionRun(Base):
    """Durable, non-sensitive operational record for one PDF extraction attempt."""

    __tablename__ = "extraction_runs"
    __table_args__ = (
        Index("ix_extraction_runs_document_status", "document_sha256", "status"),
        Index("ix_extraction_runs_completed_status", "completed_at", "status"),
        # Operator-scoped run history (Process Policies) reads by actor, newest first.
        Index("ix_extraction_runs_actor_started", "actor_user_id", "started_at"),
        # Tenant-safe composite FK target for policy-revision provenance.
        Index("uq_extraction_runs_tenant_id", "tenant_id", "id", unique=True),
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
    # Who started the run; NULL for system/legacy runs, which only telemetry readers see.
    actor_user_id = Column(
        Integer,
        ForeignKey("app_users.id", ondelete="SET NULL", name="fk_extraction_runs_actor_user_id"),
        nullable=True,
    )

    document = relationship(
        "Document", back_populates="extraction_runs", foreign_keys=[document_id]
    )
    policy = relationship("Policy", back_populates="extraction_runs", foreign_keys=[policy_id])
    extracted_fields = relationship("ExtractedField", back_populates="extraction_run")


class PolicyTransaction(Base):
    __tablename__ = "policy_transactions"
    __table_args__ = (Index("ix_policy_transactions_policy_term_id", "policy_term_id"),)

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    policy_term_id = Column(Integer, ForeignKey("policy_terms.id"), nullable=False)
    transaction_type = Column(String, nullable=False)
    transaction_status = Column(String, nullable=False, default="posted")
    transaction_effective_at = Column(DateTime, default=datetime.utcnow)
    recorded_at = Column(DateTime, default=datetime.utcnow)
    premium_delta_cents = Column(BigInteger, nullable=True)
    change_summary = Column(String, nullable=True)
    raw_payload = Column(JSON, nullable=True)

    policy_term = relationship("PolicyTerm", back_populates="transactions")


class PolicyLink(Base):
    __tablename__ = "policy_links"

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    from_master_id = Column(Integer, ForeignKey("policy_masters.id"), nullable=False)
    to_master_id = Column(Integer, ForeignKey("policy_masters.id"), nullable=False)
    link_type = Column(String, nullable=False)

    from_master = relationship("PolicyMaster", foreign_keys=[from_master_id])
    to_master = relationship("PolicyMaster", foreign_keys=[to_master_id])


class Policy(Base):
    __tablename__ = "policies"
    __table_args__ = (
        Index("ix_policies_updated_at_id", "updated_at", "id"),
        Index("ix_policies_expiration_date", "expiration_date"),
        Index("ix_policies_tenant_id", "tenant_id"),
        Index(
            "ix_policies_tenant_policy_number_normalized",
            "tenant_id",
            "policy_number_normalized",
        ),
        Index("ix_policies_policy_number_normalized", "policy_number_normalized"),
        Index(
            "uq_policies_policy_term_id",
            "policy_term_id",
            unique=True,
            postgresql_where=text("policy_term_id IS NOT NULL"),
            sqlite_where=text("policy_term_id IS NOT NULL"),
        ),
        Index(
            "ix_policies_tenant_master_certificate",
            "tenant_id",
            "master_policy_number",
            "certificate_number",
        ),
        Index("ix_policies_customer_id", "customer_id"),
        Index("ix_policies_account_id", "account_id"),
        Index("ix_policies_policy_master_id", "policy_master_id"),
        Index("ix_policies_policy_term_id", "policy_term_id"),
        Index("ix_policies_insured_name", "insured_name"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1, server_default="1")
    customer_id = Column(Integer, ForeignKey("customers.id"), nullable=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=True)
    policy_master_id = Column(Integer, ForeignKey("policy_masters.id"), nullable=True)
    policy_term_id = Column(Integer, ForeignKey("policy_terms.id"), nullable=True)
    carrier_name = Column(String)
    underwriter_name = Column(String, nullable=True)
    naic_number = Column(String)  # New
    policy_number = Column(String, nullable=False)
    policy_number_normalized = Column(String, nullable=True)
    master_policy_number = Column(String, nullable=True)
    certificate_number = Column(String, nullable=True)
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
    premium = Column(
        String
    )  # Keeping as string to handle currency symbols if needed, or extract as float later
    premium_amount = Column(String, nullable=True)
    premium_currency = Column(String(3), nullable=True)
    premium_source = Column(String, nullable=True)
    premium_synced_at = Column(DateTime, nullable=True)
    premium_match_status = Column(String, nullable=True)
    bitrix_deal_id = Column(String, nullable=True, index=True)
    bitrix_premium = Column(String, nullable=True)
    bitrix_premium_amount = Column(String, nullable=True)
    bitrix_premium_currency = Column(String(3), nullable=True)
    bitrix_contact_email = Column(String, nullable=True)
    bitrix_sales_manager_name = Column(String, nullable=True)
    bitrix_responsible_agent_name = Column(String, nullable=True)
    bitrix_sales_manager_id = Column(String(32), nullable=True, index=True)
    state = Column(String)
    financial_responsibility_name = Column(String)
    has_full_collision = Column(Boolean)

    # Classification Metadata
    policy_type = Column(String)
    classification_confidence = Column(String)
    classification_signals = Column(String)  # Stored as JSON string

    # Conditional Coverages
    has_general_liability = Column(Boolean, default=True)  # New
    has_auto_liability = Column(Boolean, default=True)  # New

    # Expanded Coverage Summaries (flags only; amounts on coverages table)

    status = Column(String, default="Active")  # New Status Field
    policy_status = Column(String, default="active")
    replaced_by_policy_id = Column(Integer, ForeignKey("policies.id"), nullable=True)
    field_confidences = Column(JSON, nullable=True)
    premium_audit_flag = Column(String, nullable=True)
    document_type = Column(String, nullable=True)
    policy_data_source = Column(String, nullable=True)
    layout_fingerprint = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)  # New Timestamp Field
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )
    version = Column(Integer, nullable=False, default=1, server_default="1")
    __mapper_args__: ClassVar[dict[str, object]] = {
        "version_id_col": version,
        "version_id_generator": False,
    }

    # Ontology / compliance / extra fields not mapped to relational columns (JSON string)
    extraction_extras = Column(Text, nullable=True)

    # Relationships
    vehicles = relationship("Vehicle", back_populates="policy", cascade="all, delete-orphan")
    drivers = relationship(
        "Driver", back_populates="policy", cascade="all, delete-orphan", order_by="Driver.id"
    )
    coverages = relationship("Coverage", back_populates="policy", cascade="all, delete-orphan")
    history = relationship("PolicyHistory", back_populates="policy", cascade="all, delete-orphan")
    additional_interests = relationship(
        "AdditionalInterest", back_populates="policy", cascade="all, delete-orphan"
    )
    document_issuances = relationship("DocumentIssuance", back_populates="policy")
    customer = relationship("Customer", back_populates="policies")
    account = relationship("Account", back_populates="policies", foreign_keys=[account_id])
    policy_master = relationship(
        "PolicyMaster", back_populates="policies", foreign_keys=[policy_master_id]
    )
    policy_term = relationship(
        "PolicyTerm", back_populates="policies", foreign_keys=[policy_term_id]
    )
    documents = relationship("Document", back_populates="policy", foreign_keys="Document.policy_id")
    extraction_runs = relationship(
        "ExtractionRun", back_populates="policy", foreign_keys="ExtractionRun.policy_id"
    )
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
    __tablename__ = "policy_relationships"
    __table_args__ = (
        Index("ix_policy_relationships_policy_id", "policy_id"),
        Index("ix_policy_relationships_related_policy_id", "related_policy_id"),
        Index("ix_policy_relationships_tenant_policy", "tenant_id", "policy_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1, server_default="1")
    policy_id = Column(Integer, ForeignKey("policies.id"))
    related_policy_id = Column(Integer, ForeignKey("policies.id"))
    relationship_type = Column(
        String
    )  # renewal, rewrite, mid_term_change, same_customer_new_policy, canceled_replaced
    confidence = Column(String)  # confirmed, suggested
    created_at = Column(DateTime, default=datetime.utcnow)

    policy = relationship("Policy", foreign_keys=[policy_id], back_populates="policy_relationships")
    related_policy = relationship(
        "Policy", foreign_keys=[related_policy_id], back_populates="related_policy_relationships"
    )


class PolicyEndorsement(Base):
    __tablename__ = "policy_endorsements"
    __table_args__ = (
        Index("ix_policy_endorsements_parent_policy_id", "parent_policy_id"),
        Index("ix_policy_endorsements_tenant_parent_policy", "tenant_id", "parent_policy_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1, server_default="1")
    parent_policy_id = Column(Integer, ForeignKey("policies.id"), nullable=True)
    parent_policy_number = Column(String)
    endorsement_type = Column(String)
    endorsement_form_number = Column(String, nullable=True)
    effective_date = Column(Date, nullable=True)
    changes_summary = Column(Text, nullable=True)
    file_hash = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)

    parent_policy = relationship(
        "Policy", foreign_keys=[parent_policy_id], back_populates="endorsements"
    )


class Vehicle(Base):
    __tablename__ = "vehicles"
    __table_args__ = (
        Index("ix_vehicles_policy_id", "policy_id"),
        Index("ix_vehicles_vin", "vin"),
        Index("ix_vehicles_tenant_policy", "tenant_id", "policy_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1, server_default="1")
    policy_id = Column(Integer, ForeignKey("policies.id"))
    year = Column(Integer)
    make = Column(String)
    model = Column(String)
    vin = Column(String)
    gvw = Column(Integer)  # Gross Vehicle Weight
    vehicle_type = Column(String)
    chassis = Column(String)
    body = Column(String)

    policy = relationship("Policy", back_populates="vehicles")
    coverages = relationship("Coverage", back_populates="vehicle")


class Driver(Base):
    __tablename__ = "drivers"
    __table_args__ = (
        Index("ix_drivers_policy_id", "policy_id"),
        Index("ix_drivers_tenant_policy", "tenant_id", "policy_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1, server_default="1")
    policy_id = Column(Integer, ForeignKey("policies.id"))
    full_name = Column(String)
    license_number = Column(String)
    is_excluded = Column(Boolean, default=False)

    policy = relationship("Policy", back_populates="drivers")


class CoiHolder(Base):
    __tablename__ = "coi_holders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name_key", name="uq_coi_holders_tenant_name"),
        CheckConstraint("tenant_id > 0", name="ck_coi_holders_tenant_positive"),
        CheckConstraint("length(trim(name)) > 0", name="ck_coi_holders_name_nonempty"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    name = Column(String, nullable=False)
    name_key = Column(String, nullable=False)
    address = Column(String, nullable=False, default="")
    city = Column(String, nullable=False, default="")
    state = Column(String, nullable=False, default="")
    zip = Column(String, nullable=False, default="")
    email = Column(String, nullable=False, default="")


class AdditionalInterest(Base):
    __tablename__ = "additional_interests"
    __table_args__ = (
        Index("ix_additional_interests_policy_id", "policy_id"),
        Index("ix_additional_interests_tenant_policy", "tenant_id", "policy_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1, server_default="1")
    policy_id = Column(Integer, ForeignKey("policies.id"))
    name = Column(String)
    address = Column(String)
    interest_type = Column(String)  # e.g. "Certificate Holder", "Additional Insured", "Loss Payee"

    policy = relationship("Policy", back_populates="additional_interests")


class DocumentIssuance(Base):
    """Append-only record of one printed or delivered certificate/document."""

    __tablename__ = "document_issuances"
    __table_args__ = (
        CheckConstraint("tenant_id > 0", name="ck_document_issuances_tenant_positive"),
        CheckConstraint(
            "length(document_kind) > 0",
            name="ck_document_issuances_kind_nonempty",
        ),
        CheckConstraint(
            "length(delivery_channel) > 0",
            name="ck_document_issuances_channel_nonempty",
        ),
        Index("ix_document_issuances_policy_issued", "tenant_id", "policy_id", "issued_at"),
        Index("ix_document_issuances_holder_key", "tenant_id", "holder_name_key"),
        Index("ix_document_issuances_batch_uuid", "batch_uuid"),
        Index("ix_document_issuances_correlation_id", "correlation_id"),
        Index("ix_document_issuances_content_sha256", "tenant_id", "content_sha256"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    issued_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    policy_id = Column(Integer, ForeignKey("policies.id", ondelete="SET NULL"), nullable=True)
    customer_id = Column(Integer, ForeignKey("customers.id", ondelete="SET NULL"), nullable=True)
    additional_interest_id = Column(
        Integer, ForeignKey("additional_interests.id", ondelete="SET NULL"), nullable=True
    )
    holder_name = Column(String, nullable=False)
    holder_name_key = Column(String, nullable=False)
    holder_address = Column(String, nullable=True)
    interest_type = Column(String, nullable=True)
    document_kind = Column(String, nullable=False, default="certificate_of_insurance")
    delivery_channel = Column(String, nullable=False)
    batch_uuid = Column(String, nullable=True)
    actor_user_id = Column(Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True)
    actor_email = Column(String, nullable=True)
    correlation_id = Column(String, nullable=True)
    source_table = Column(String, nullable=True)
    # SHA-256 of the exact PDF delivered; links the delivery to its DocumentFingerprintRecord.
    content_sha256 = Column(String(64), nullable=True)

    policy = relationship("Policy", back_populates="document_issuances")
    customer = relationship("Customer")
    additional_interest = relationship("AdditionalInterest")


class DocumentFingerprintRecord(Base):
    """Append-only fingerprint of one final PDF the app produced.

    Written when a certificate or letter is generated, so a copy saved from a
    preview viewer is as verifiable as one downloaded. Deliveries are the
    DocumentIssuance rows with the same content_sha256.
    """

    __tablename__ = "document_fingerprints"
    __table_args__ = (
        CheckConstraint("tenant_id > 0", name="ck_document_fingerprints_tenant_positive"),
        CheckConstraint(
            "length(content_sha256) = 64", name="ck_document_fingerprints_sha256_length"
        ),
        Index("ix_document_fingerprints_sha256", "tenant_id", "content_sha256"),
        Index("ix_document_fingerprints_document_uid", "tenant_id", "document_uid"),
        Index("ix_document_fingerprints_policy_number_key", "tenant_id", "policy_number_key"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    document_kind = Column(String, nullable=False)
    policy_id = Column(Integer, ForeignKey("policies.id", ondelete="SET NULL"), nullable=True)
    # Snapshot as written, for display: a deleted policy clears policy_id, not this.
    policy_number = Column(String, nullable=True)
    # The same number in matching form (letters and digits only), used to find
    # a copy that lost its hidden id however the number was spaced or dashed.
    policy_number_key = Column(String, nullable=True)
    holder_name = Column(String, nullable=True)
    content_sha256 = Column(String(64), nullable=False)
    document_uid = Column(String(64), nullable=True)
    content_text = Column(Text, nullable=True)
    actor_user_id = Column(Integer, ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True)
    actor_email = Column(String, nullable=True)

    policy = relationship("Policy")


class PolicyCancellationEvent(Base):
    """Append-only cancellation lifecycle of a policy: canceled, reinstated, pending dismissed.

    The latest canceled or reinstated event is the current state; it is mirrored
    onto ``policies.policy_status`` and a transaction on the policy term.
    """

    __tablename__ = "policy_cancellation_events"
    __table_args__ = (
        CheckConstraint("tenant_id > 0", name="ck_policy_cancellation_events_tenant_positive"),
        CheckConstraint(
            "event_type IN ('canceled', 'reinstated', 'pending_dismissed')",
            name="ck_policy_cancellation_events_type",
        ),
        CheckConstraint(
            "source IN ('manual', 'bitrix')", name="ck_policy_cancellation_events_source"
        ),
        CheckConstraint(
            "canceled_by IS NULL OR canceled_by IN ('insured', 'carrier')",
            name="ck_policy_cancellation_events_side",
        ),
        CheckConstraint(
            "length(trim(comment)) > 0", name="ck_policy_cancellation_events_comment_nonempty"
        ),
        CheckConstraint(
            "event_type <> 'canceled' OR (canceled_by IS NOT NULL AND reason_code IS NOT NULL "
            "AND effective_date IS NOT NULL)",
            name="ck_policy_cancellation_events_canceled_fields",
        ),
        CheckConstraint(
            "event_type <> 'reinstated' OR effective_date IS NOT NULL",
            name="ck_policy_cancellation_events_reinstated_fields",
        ),
        CheckConstraint(
            "length(idempotency_key) > 0", name="ck_policy_cancellation_events_key_nonempty"
        ),
        Index("uq_policy_cancellation_events_key", "tenant_id", "idempotency_key", unique=True),
        Index("ix_policy_cancellation_events_policy", "tenant_id", "policy_id", "created_at"),
        Index("ix_policy_cancellation_events_actor_user", "actor_user_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False)
    policy_id = Column(
        Integer,
        ForeignKey("policies.id", ondelete="RESTRICT", name="fk_policy_cancellation_events_policy"),
        nullable=False,
    )
    event_type = Column(String(24), nullable=False)
    canceled_by = Column(String(16), nullable=True)
    reason_code = Column(String(48), nullable=True)
    effective_date = Column(Date, nullable=True)
    comment = Column(Text, nullable=False)
    source = Column(String(16), nullable=False)
    bitrix_deal_id = Column(String(32), nullable=True)
    bitrix_reason_text = Column(Text, nullable=True)
    actor_user_id = Column(
        Integer,
        ForeignKey(
            "app_users.id", ondelete="SET NULL", name="fk_policy_cancellation_events_actor_user"
        ),
        nullable=True,
    )
    idempotency_key = Column(String(160), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class Notification(Base):
    """One in-app notification for one recipient; ``read_at`` null means unread."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint("tenant_id > 0", name="ck_notifications_tenant_positive"),
        CheckConstraint("length(kind) > 0", name="ck_notifications_kind_nonempty"),
        CheckConstraint("length(title) > 0", name="ck_notifications_title_nonempty"),
        CheckConstraint(
            "link_path IS NULL OR link_path LIKE '/%'", name="ck_notifications_link_path_local"
        ),
        Index("uq_notifications_recipient_dedupe", "recipient_user_id", "dedupe_key", unique=True),
        Index("ix_notifications_recipient_inbox", "recipient_user_id", "read_at", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False)
    recipient_user_id = Column(
        Integer,
        ForeignKey("app_users.id", ondelete="CASCADE", name="fk_notifications_recipient_user"),
        nullable=False,
    )
    kind = Column(String(48), nullable=False)
    object_type = Column(String(32), nullable=True)
    object_id = Column(String(64), nullable=True)
    title = Column(String(200), nullable=False)
    body = Column(String(500), nullable=True)
    link_path = Column(String(300), nullable=True)
    dedupe_key = Column(String(200), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    read_at = Column(DateTime, nullable=True)


class BitrixDealIndex(Base):
    """Every eligible Bitrix deal and its normalized policy number.

    Lets a changed-only sync prove a deal is the only one with its number
    without re-reading every deal. The full sync rebuilds it; changed-only
    syncs keep it current. ``number_issue`` records a field read past a note
    ("note") or not read at all ("unreadable", no number), for fixing in Bitrix.
    """

    __tablename__ = "bitrix_deal_index"
    __table_args__ = (
        CheckConstraint("length(deal_id) > 0", name="ck_bitrix_deal_index_deal_nonempty"),
        CheckConstraint(
            "length(policy_number_normalized) > 0", name="ck_bitrix_deal_index_number_nonempty"
        ),
        CheckConstraint(
            "number_issue IS NULL OR number_issue IN ('note', 'unreadable')",
            name="ck_bitrix_deal_index_number_issue",
        ),
        CheckConstraint(
            "policy_number_normalized IS NOT NULL OR number_issue = 'unreadable'",
            name="ck_bitrix_deal_index_number_readable",
        ),
        Index("uq_bitrix_deal_index_deal", "deal_id", unique=True),
        Index("ix_bitrix_deal_index_number", "policy_number_normalized"),
    )

    id = Column(Integer, primary_key=True)
    deal_id = Column(String(32), nullable=False)
    policy_number_normalized = Column(String(120), nullable=True)
    raw_policy_number = Column(String(255), nullable=True)
    number_issue = Column(String(16), nullable=True)
    stage_id = Column(String(64), nullable=True)
    bitrix_updated_at = Column(String(40), nullable=True)
    seen_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class LetterPreview(Base):
    """A generated cancellation or No Loss PDF awaiting download.

    The bytes live behind the artifact store under ``storage_key``; this row
    binds them to the person who generated them, records the policy the
    letter was built from, and expires them.
    """

    __tablename__ = "letter_previews"
    __table_args__ = (
        CheckConstraint("kind IN ('cancellation', 'no_loss')", name="ck_letter_previews_kind"),
        CheckConstraint("byte_count >= 0", name="ck_letter_previews_byte_count_nonnegative"),
        UniqueConstraint("preview_uuid", name="uq_letter_previews_uuid"),
        UniqueConstraint("storage_key", name="uq_letter_previews_storage_key"),
        Index("ix_letter_previews_owner_kind", "created_by_user_id", "kind"),
        Index("ix_letter_previews_expiry", "expires_at"),
    )

    id = Column(Integer, primary_key=True)
    preview_uuid = Column(String(36), nullable=False)
    kind = Column(String(16), nullable=False)
    storage_key = Column(String(500), nullable=False)
    filename = Column(String(255), nullable=False)
    byte_count = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False)
    policy_id = Column(Integer, ForeignKey("policies.id", ondelete="SET NULL"), nullable=True)
    insured_name = Column(String, nullable=False, default="", server_default="")
    correlation_id = Column(String(64), nullable=False)
    created_by_user_id = Column(
        Integer, ForeignKey("app_users.id", ondelete="CASCADE"), nullable=True
    )
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False)
    issued_at = Column(DateTime, nullable=True)


class Coverage(Base):
    __tablename__ = "coverages"
    __table_args__ = (
        Index("ix_coverages_policy_id", "policy_id"),
        Index("ix_coverages_vehicle_id", "vehicle_id"),
        Index("ix_coverages_tenant_policy", "tenant_id", "policy_id"),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=False, default=1, server_default="1")
    policy_id = Column(Integer, ForeignKey("policies.id"))
    vehicle_id = Column(Integer, ForeignKey("vehicles.id"), nullable=True)
    type = Column(String)  # Legacy "display name"
    coverage_code = Column(String)  # New Ontology Code
    family = Column(String)  # New Ontology Family

    # Ontology Limits
    per_person = Column(Integer, nullable=True)  # Replaces limit_per_person
    per_accident = Column(Integer, nullable=True)  # Replaces limit_per_accident
    per_occurrence = Column(Integer, nullable=True)  # New
    combined_single_limit = Column(Integer, nullable=True)  # New (CSL)
    aggregate = Column(Integer, nullable=True)  # New

    # Legacy aliases (mapped to new columns in code if needed, or kept for backward compat)
    limit_per_person = Column(Integer, nullable=True)
    limit_per_accident = Column(Integer, nullable=True)
    limit_property_damage = Column(Integer, nullable=True)  # Maps to per_occurrence for PD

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
        text("CREATE INDEX IF NOT EXISTS ix_policies_updated_at_id ON policies (updated_at, id)")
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
        connection.execute(
            text("ALTER TABLE customers ADD COLUMN needs_real_name_entry BOOLEAN DEFAULT 0")
        )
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
        connection.execute(
            text("ALTER TABLE customer_entities ADD COLUMN is_primary BOOLEAN DEFAULT 0")
        )
    if "source" not in entity_cols:
        connection.execute(text("ALTER TABLE customer_entities ADD COLUMN source VARCHAR"))
    if "first_seen" not in entity_cols:
        connection.execute(text("ALTER TABLE customer_entities ADD COLUMN first_seen DATETIME"))

    table_names = set(insp.get_table_names())
    if "extracted_fields" in table_names:
        extracted_field_cols = {c["name"] for c in insp.get_columns("extracted_fields")}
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

    if "coi_email_operations" in table_names:
        coi_email_cols = {c["name"] for c in insp.get_columns("coi_email_operations")}
        if "cc_recipients_json" not in coi_email_cols:
            connection.execute(
                text(
                    "ALTER TABLE coi_email_operations "
                    "ADD COLUMN cc_recipients_json JSON NOT NULL DEFAULT '[]'"
                )
            )

    if "document_issuances" in table_names:
        issuance_cols = {c["name"] for c in insp.get_columns("document_issuances")}
        if "content_sha256" not in issuance_cols:
            connection.execute(
                text("ALTER TABLE document_issuances ADD COLUMN content_sha256 VARCHAR(64)")
            )
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_document_issuances_content_sha256 "
                "ON document_issuances (tenant_id, content_sha256)"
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
            text(
                "CREATE INDEX IF NOT EXISTS ix_policies_bitrix_deal_id ON policies (bitrix_deal_id)"
            )
        )
    policy_cols_refresh = {c["name"] for c in insp.get_columns("policies")}
    if "bitrix_premium" not in policy_cols_refresh:
        connection.execute(text("ALTER TABLE policies ADD COLUMN bitrix_premium VARCHAR"))
    if "bitrix_premium_amount" not in policy_cols_refresh:
        connection.execute(text("ALTER TABLE policies ADD COLUMN bitrix_premium_amount VARCHAR"))
    if "bitrix_premium_currency" not in policy_cols_refresh:
        connection.execute(
            text("ALTER TABLE policies ADD COLUMN bitrix_premium_currency VARCHAR(3)")
        )
    for column in (
        "bitrix_contact_email",
        "bitrix_sales_manager_name",
        "bitrix_responsible_agent_name",
    ):
        if column not in policy_cols_refresh:
            connection.execute(text(f"ALTER TABLE policies ADD COLUMN {column} VARCHAR"))
    if "bitrix_sales_manager_id" not in policy_cols_refresh:
        connection.execute(
            text("ALTER TABLE policies ADD COLUMN bitrix_sales_manager_id VARCHAR(32)")
        )
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_policies_bitrix_sales_manager_id "
                "ON policies (bitrix_sales_manager_id)"
            )
        )
    user_cols = {c["name"] for c in insp.get_columns("app_users")}
    if "bitrix_user_id" not in user_cols:
        connection.execute(text("ALTER TABLE app_users ADD COLUMN bitrix_user_id VARCHAR(32)"))
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_app_users_bitrix_user_id "
                "ON app_users (bitrix_user_id) WHERE bitrix_user_id IS NOT NULL"
            )
        )

    if "integration_sync_runs" not in table_names:
        Base.metadata.tables["integration_sync_runs"].create(connection)
    if "external_premium_snapshots" not in table_names:
        Base.metadata.tables["external_premium_snapshots"].create(connection)

    # Milestone 4 revision provenance: legacy SQLite files receive the new
    # nullable source columns and composite tenant-safe FK-target indexes
    # additively. (Foreign keys on an existing policy_revisions table can
    # only arrive through `alembic upgrade head`; see docs/DATABASE.md.)
    if "policy_revisions" in table_names:
        revision_cols = {c["name"] for c in insp.get_columns("policy_revisions")}
        if "source_document_id" not in revision_cols:
            connection.execute(
                text("ALTER TABLE policy_revisions ADD COLUMN source_document_id INTEGER")
            )
        if "source_extraction_run_id" not in revision_cols:
            connection.execute(
                text("ALTER TABLE policy_revisions ADD COLUMN source_extraction_run_id INTEGER")
            )
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_policy_revisions_tenant_id "
                "ON policy_revisions (tenant_id, id)"
            )
        )
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_policy_revisions_source_document "
                "ON policy_revisions (tenant_id, source_document_id)"
            )
        )
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_policy_revisions_source_run "
                "ON policy_revisions (tenant_id, source_extraction_run_id)"
            )
        )
    if "documents" in table_names:
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_tenant_id "
                "ON documents (tenant_id, id)"
            )
        )
    if "extraction_runs" in table_names:
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_extraction_runs_tenant_id "
                "ON extraction_runs (tenant_id, id)"
            )
        )
        # Operator attribution for run history. The FK itself arrives only via
        # `alembic upgrade head`; legacy SQLite files get the nullable column and
        # its index additively so scoped listing works.
        run_cols = {c["name"] for c in insp.get_columns("extraction_runs")}
        if "actor_user_id" not in run_cols:
            connection.execute(text("ALTER TABLE extraction_runs ADD COLUMN actor_user_id INTEGER"))
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_extraction_runs_actor_started "
                "ON extraction_runs (actor_user_id, started_at)"
            )
        )
    if "agent_sessions" in table_names:
        # Bitrix chat conversations are marked; earlier ones are web conversations.
        agent_session_cols = {c["name"] for c in insp.get_columns("agent_sessions")}
        if "channel" not in agent_session_cols:
            connection.execute(
                text(
                    "ALTER TABLE agent_sessions "
                    "ADD COLUMN channel VARCHAR(16) NOT NULL DEFAULT 'web'"
                )
            )

    # Phase 1 DB hygiene additive compatibility for legacy SQLite files.
    for tenant_table in (
        "policies",
        "vehicles",
        "drivers",
        "coverages",
        "additional_interests",
        "customers",
        "customer_entities",
        "policy_endorsements",
        "policy_relationships",
        "policy_history",
    ):
        if tenant_table in table_names:
            cols = {c["name"] for c in insp.get_columns(tenant_table)}
            if "tenant_id" not in cols:
                connection.execute(
                    text(
                        f"ALTER TABLE {tenant_table} ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1"
                    )
                )

    if "policies" in table_names:
        insp.clear_cache()
        policy_cols_phase1 = {c["name"] for c in insp.get_columns("policies")}
        for col_name in ("policy_number_normalized", "master_policy_number", "certificate_number"):
            if col_name not in policy_cols_phase1:
                connection.execute(text(f"ALTER TABLE policies ADD COLUMN {col_name} VARCHAR"))
        insp.clear_cache()
        policy_cols_phase1 = {c["name"] for c in insp.get_columns("policies")}
        for idx_name, col_expr, unique_clause, where_clause in (
            ("ix_policies_tenant_id", "tenant_id", "", ""),
            (
                "ix_policies_tenant_policy_number_normalized",
                "tenant_id, policy_number_normalized",
                "",
                "",
            ),
            ("ix_policies_policy_number_normalized", "policy_number_normalized", "", ""),
            (
                "uq_policies_policy_term_id",
                "policy_term_id",
                "UNIQUE ",
                " WHERE policy_term_id IS NOT NULL",
            ),
            (
                "ix_policies_tenant_master_certificate",
                "tenant_id, master_policy_number, certificate_number",
                "",
                "",
            ),
            ("ix_policies_customer_id", "customer_id", "", ""),
            ("ix_policies_account_id", "account_id", "", ""),
            ("ix_policies_policy_master_id", "policy_master_id", "", ""),
            ("ix_policies_policy_term_id", "policy_term_id", "", ""),
            ("ix_policies_insured_name", "insured_name", "", ""),
        ):
            required_cols = [c.strip() for c in col_expr.split(",")]
            if all(c in policy_cols_phase1 for c in required_cols):
                connection.execute(
                    text(
                        f"CREATE {unique_clause}INDEX IF NOT EXISTS {idx_name} "
                        f"ON policies ({col_expr}){where_clause}"
                    )
                )

    if "policy_terms" in table_names:
        term_cols = {c["name"] for c in insp.get_columns("policy_terms")}
        for col_name in ("master_policy_number", "certificate_number"):
            if col_name not in term_cols:
                connection.execute(text(f"ALTER TABLE policy_terms ADD COLUMN {col_name} VARCHAR"))
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_policy_terms_master_sequence "
                "ON policy_terms (policy_master_id, term_sequence)"
            )
        )
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_policy_terms_policy_master_id "
                "ON policy_terms (policy_master_id)"
            )
        )
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_policy_terms_tenant_master_certificate "
                "ON policy_terms (tenant_id, master_policy_number, certificate_number)"
            )
        )

    insp.clear_cache()
    for tbl_name, idx_name, col_expr in (
        ("vehicles", "ix_vehicles_policy_id", "policy_id"),
        ("vehicles", "ix_vehicles_vin", "vin"),
        ("vehicles", "ix_vehicles_tenant_policy", "tenant_id, policy_id"),
        ("drivers", "ix_drivers_policy_id", "policy_id"),
        ("drivers", "ix_drivers_tenant_policy", "tenant_id, policy_id"),
        ("coverages", "ix_coverages_policy_id", "policy_id"),
        ("coverages", "ix_coverages_vehicle_id", "vehicle_id"),
        ("coverages", "ix_coverages_tenant_policy", "tenant_id, policy_id"),
        ("additional_interests", "ix_additional_interests_policy_id", "policy_id"),
        ("additional_interests", "ix_additional_interests_tenant_policy", "tenant_id, policy_id"),
        ("customers", "ix_customers_tenant_id", "tenant_id"),
        ("customer_entities", "ix_customer_entities_customer_id", "customer_id"),
        ("customer_entities", "ix_customer_entities_tenant_customer", "tenant_id, customer_id"),
        ("policy_endorsements", "ix_policy_endorsements_parent_policy_id", "parent_policy_id"),
        (
            "policy_endorsements",
            "ix_policy_endorsements_tenant_parent_policy",
            "tenant_id, parent_policy_id",
        ),
        ("policy_relationships", "ix_policy_relationships_policy_id", "policy_id"),
        ("policy_relationships", "ix_policy_relationships_related_policy_id", "related_policy_id"),
        ("policy_relationships", "ix_policy_relationships_tenant_policy", "tenant_id, policy_id"),
        ("policy_history", "ix_policy_history_policy_id", "policy_id"),
        ("policy_history", "ix_policy_history_tenant_policy", "tenant_id, policy_id"),
        ("policy_transactions", "ix_policy_transactions_policy_term_id", "policy_term_id"),
        ("documents", "ix_documents_policy_id", "policy_id"),
        ("documents", "ix_documents_policy_term_id", "policy_term_id"),
        ("extracted_fields", "ix_extracted_fields_document_id", "document_id"),
        ("party_aliases", "ix_party_aliases_party_id", "party_id"),
        ("account_party_roles", "ix_account_party_roles_party_id", "party_id"),
        ("account_party_roles", "ix_account_party_roles_account_id", "account_id"),
    ):
        if tbl_name in table_names:
            tbl_cols = {c["name"] for c in insp.get_columns(tbl_name)}
            required_cols = [c.strip() for c in col_expr.split(",")]
            if all(c in tbl_cols for c in required_cols):
                connection.execute(
                    text(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {tbl_name} ({col_expr})")
                )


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
    return _init_sqlite_engine(_sqlite_db_name_from_url(url))


def init_sqlite_db(db_path):
    """Initialize an explicit SQLite file; never consults DATABASE_URL or SQLITE_DB_PATH.

    For SQLite-only maintenance commands whose target must be exactly the file
    the operator named, even when the shell also carries a PostgreSQL
    DATABASE_URL. Accepts a filesystem path or a ``sqlite:`` URL.
    """
    text = str(db_path).strip()
    if not text:
        raise ValueError("init_sqlite_db requires a SQLite file path.")
    if "://" in text and not text.startswith("sqlite:"):
        raise ValueError("init_sqlite_db accepts SQLite file paths or sqlite:// URLs only.")
    sqlite_db_name = _sqlite_db_name_from_url(text) if text.startswith("sqlite:") else text
    return _init_sqlite_engine(sqlite_db_name)


def _init_sqlite_engine(sqlite_db_name: str):
    engine = _create_sqlite_engine(sqlite_db_name)
    with engine.connect() as connection:
        if engine.dialect.name == "sqlite":
            _acquire_sqlite_schema_lock(connection, sqlite_db_name)
        try:
            # Existing SQLite files never receive new unique indexes through
            # create_all. Create the tenant-safe (tenant_id, id) indexes before
            # the composite foreign keys of new tables can require them.
            existing_tables = set(inspect(connection).get_table_names())
            for index_name, table_name in (
                ("uq_policy_terms_tenant_id", "policy_terms"),
                ("uq_parties_tenant_id", "parties"),
                ("uq_accounts_tenant_id", "accounts"),
            ):
                if table_name in existing_tables:
                    connection.exec_driver_sql(
                        f"CREATE UNIQUE INDEX IF NOT EXISTS {index_name} "
                        f"ON {table_name} (tenant_id, id)"
                    )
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
from core import history_model

PolicyHistory = history_model.PolicyHistory

# Register the in-app assistant's tables with the shared metadata, when it is
# installed (core/platform/plugins.py). Do not move.
from core.platform.plugins import register_agent_models

register_agent_models()
