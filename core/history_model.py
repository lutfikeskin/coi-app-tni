from datetime import datetime

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import relationship

from .database import Base


class PolicyHistory(Base):
    __tablename__ = "policy_history"
    __table_args__ = (
        Index("ix_policy_history_policy_id", "policy_id"),
        Index("ix_policy_history_tenant_policy", "tenant_id", "policy_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(Integer, nullable=False, default=1, server_default="1")
    policy_id = Column(Integer, ForeignKey("policies.id"), nullable=False)
    timestamp = Column(DateTime, default=datetime.utcnow)
    source = Column(String, nullable=True)  # e.g., "AI_Extraction", "Manual_Edit"
    event_type = Column(
        String, nullable=False, default="UPDATE"
    )  # "AI_EXTRACTION", "MANUAL_EDIT", "SYSTEM_REPROCESS"
    policy_version = Column(Integer, nullable=False, default=1)  # 1, 2, 3...

    # Store the diff as structured JSON
    # Format: [{"field": "cargo_limit", "old_value": "100000", "new_value": "0"}]
    changes = Column(JSON, nullable=False)

    # Optional: Snapshot of the full object state at this time?
    # For now, just changes to keep it lightweight as requested.

    # Relationships
    policy = relationship("Policy", back_populates="history")
