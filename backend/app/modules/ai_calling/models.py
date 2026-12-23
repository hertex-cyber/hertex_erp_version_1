from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import BaseModel, TenantBaseModel


class CallingAuditEvent(BaseModel):
    """Append-only, tenant-scoped audit trail for AI Calling configuration and access."""

    __tablename__ = "calling_audit_events"
    __table_args__ = (
        Index("ix_calling_audit_events_tenant_created", "tenant_id", "created_at"),
        Index("ix_calling_audit_events_tenant_action", "tenant_id", "action"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    actor_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    action: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    entity_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, index=True)
    correlation_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    ip_address: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)


class CallingAgent(TenantBaseModel):
    """Top-level AI calling agent and its current draft/published version pointers."""

    __tablename__ = "calling_agents"
    __table_args__ = (
        Index("ix_calling_agents_tenant_status", "tenant_id", "status"),
    )

    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    latest_version_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    draft_version_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    published_version_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class CallingAgentVersion(BaseModel):
    """Versioned agent configuration. Published and archived configs are immutable."""

    __tablename__ = "calling_agent_versions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "agent_id",
            "version_number",
            name="uq_calling_agent_versions_tenant_agent_version",
        ),
        Index("ix_calling_agent_versions_tenant_agent", "tenant_id", "agent_id"),
        Index(
            "uq_calling_agent_versions_one_published",
            "agent_id",
            unique=True,
            postgresql_where=text("status = 'published'"),
            sqlite_where=text("status = 'published'"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    agent_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_agents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    published_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class CallingProviderConnection(TenantBaseModel):
    """Tenant-scoped telephony provider configuration with encrypted credentials."""

    __tablename__ = "calling_provider_connections"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "provider", name="uq_calling_provider_connections_tenant_provider"
        ),
        Index("ix_calling_provider_connections_tenant_status", "tenant_id", "status"),
    )

    provider: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default="unvalidated", nullable=False, index=True
    )
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    credentials_ciphertext: Mapped[Optional[bytes]] = mapped_column(
        LargeBinary, nullable=True
    )
    credentials_nonce: Mapped[Optional[bytes]] = mapped_column(
        LargeBinary, nullable=True
    )
    credentials_key_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    credentials_hint: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    last_validated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class CallingCall(TenantBaseModel):
    """Canonical outbound/inbound call attempt and its latest normalized state."""

    __tablename__ = "calling_calls"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_calling_calls_tenant_idempotency"
        ),
        Index("ix_calling_calls_tenant_status", "tenant_id", "status"),
        Index("ix_calling_calls_tenant_provider_call", "tenant_id", "provider_call_id"),
        Index(
            "uq_calling_calls_connection_provider_id",
            "provider_connection_id",
            "provider_call_id",
            unique=True,
            postgresql_where=text("provider_call_id IS NOT NULL"),
            sqlite_where=text("provider_call_id IS NOT NULL"),
        ),
    )

    agent_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_agents.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    agent_version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_connection_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_provider_connections.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    provider_call_id: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True, index=True
    )
    direction: Mapped[str] = mapped_column(
        String(20), default="outbound", nullable=False
    )
    from_number: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    to_number: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(30), default="queued", nullable=False, index=True
    )
    attempt_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    retry_of_call_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_calls.id", ondelete="SET NULL"),
        nullable=True,
    )
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    answered_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ended_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_code: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    context: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    provider_payload: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )


class CallingCallJob(TenantBaseModel):
    """Durable dispatch job with leases, retries and dead-letter tracking."""

    __tablename__ = "calling_call_jobs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "call_id", name="uq_calling_call_jobs_tenant_call"),
        Index("ix_calling_call_jobs_tenant_status", "tenant_id", "status"),
        Index("ix_calling_call_jobs_status_scheduled", "status", "scheduled_at"),
    )

    call_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_calls.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    job_type: Mapped[str] = mapped_column(
        String(40), default="dispatch_call", nullable=False
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(
        String(30), default="queued", nullable=False, index=True
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    lease_owner: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class CallingCallStateEvent(BaseModel):
    """Append-only state history, including deduplicated provider callbacks."""

    __tablename__ = "calling_call_state_events"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "provider_event_key",
            name="uq_calling_call_state_events_provider_event",
        ),
        Index("ix_calling_call_state_events_call_created", "call_id", "created_at"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    call_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_calls.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_state: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    to_state: Mapped[str] = mapped_column(String(30), nullable=False)
    reason: Mapped[str] = mapped_column(String(120), nullable=False)
    provider_event_key: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    applied: Mapped[bool] = mapped_column(default=True, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    actor_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class CallingTranscriptSegment(BaseModel):
    """Timestamped transcript segment stored per call and tenant."""

    __tablename__ = "calling_transcript_segments"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "call_id",
            "sequence",
            name="uq_calling_transcript_segments_tenant_call_sequence",
        ),
        Index("ix_calling_transcript_segments_tenant_call", "tenant_id", "call_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    call_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_calls.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker: Mapped[str] = mapped_column(String(20), nullable=False)
    start_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[Optional[float]] = mapped_column(nullable=True)
    provider_segment_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    is_final: Mapped[bool] = mapped_column(default=True, nullable=False)
    source: Mapped[str] = mapped_column(String(40), default="api", nullable=False)


class CallingCallAssessment(BaseModel):
    """Structured, evidence-backed AI call assessment and human-review record."""

    __tablename__ = "calling_call_assessments"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "call_id", name="uq_calling_call_assessments_tenant_call"
        ),
        Index("ix_calling_call_assessments_tenant_status", "tenant_id", "status"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    call_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_calls.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(20), default="needs_review", nullable=False, index=True
    )
    outcome: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    qualification_score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float] = mapped_column(default=0.0, nullable=False)
    confidence_threshold: Mapped[float] = mapped_column(default=0.75, nullable=False)
    low_confidence: Mapped[bool] = mapped_column(default=False, nullable=False)
    signals: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    requirements: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    objections: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    recommended_next_action: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True
    )
    callback_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    requires_human_review: Mapped[bool] = mapped_column(
        default=False, nullable=False
    )
    review_decision: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    review_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reviewed_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_code: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class CallingWorkflow(TenantBaseModel):
    """Versioned conversation workflow definition."""

    __tablename__ = "calling_workflows"
    __table_args__ = (Index("ix_calling_workflows_tenant_status", "tenant_id", "status"),)

    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    latest_version_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    draft_version_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    published_version_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class CallingWorkflowVersion(BaseModel):
    __tablename__ = "calling_workflow_versions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "workflow_id",
            "version_number",
            name="uq_calling_workflow_versions_tenant_workflow_version",
        ),
        Index("ix_calling_workflow_versions_tenant_workflow", "tenant_id", "workflow_id"),
        Index(
            "uq_calling_workflow_versions_one_published",
            "workflow_id",
            unique=True,
            postgresql_where=text("status = 'published'"),
            sqlite_where=text("status = 'published'"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    workflow_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_workflows.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class CallingContact(TenantBaseModel):
    """Standalone AI Calling contact, usable without CRM."""

    __tablename__ = "calling_contacts"
    __table_args__ = (
        Index("ix_calling_contacts_tenant_phone", "tenant_id", "phone"),
        Index("ix_calling_contacts_tenant_status", "tenant_id", "status"),
    )

    full_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    phone: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    company: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata", nullable=False)
    language: Mapped[str] = mapped_column(String(16), default="en", nullable=False)
    consent_status: Mapped[str] = mapped_column(
        String(20), default="unknown", nullable=False, index=True
    )
    consent_source: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    consent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False, index=True)
    source: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class CallingSuppression(TenantBaseModel):
    """Tenant-scoped do-not-call / opt-out phone suppression list."""

    __tablename__ = "calling_suppressions"
    __table_args__ = (
        Index("ix_calling_suppressions_tenant_phone", "tenant_id", "phone"),
        Index("ix_calling_suppressions_tenant_status", "tenant_id", "status"),
    )

    phone: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(
        String(40), default="manual", nullable=False
    )
    source: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    call_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_calls.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False, index=True)


class CallingCampaign(TenantBaseModel):
    """Outbound calling campaign executed independently of CRM."""

    __tablename__ = "calling_campaigns"
    __table_args__ = (Index("ix_calling_campaigns_tenant_status", "tenant_id", "status"),)

    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    agent_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_agents.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    workflow_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_workflows.id", ondelete="SET NULL"),
        nullable=True,
    )
    workflow_version_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    provider: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    from_number: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    scheduled_start_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    paused_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class CallingCampaignRecipient(TenantBaseModel):
    """Recipient-level campaign execution ledger with idempotency per phone."""

    __tablename__ = "calling_campaign_recipients"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "campaign_id",
            "phone",
            name="uq_calling_campaign_recipients_tenant_campaign_phone",
        ),
        Index("ix_calling_campaign_recipients_tenant_campaign", "tenant_id", "campaign_id"),
        Index("ix_calling_campaign_recipients_tenant_status", "tenant_id", "status"),
    )

    campaign_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_campaigns.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    contact_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_contacts.id", ondelete="SET NULL"),
        nullable=True,
    )
    phone: Mapped[str] = mapped_column(String(30), nullable=False)
    full_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    call_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("calling_calls.id", ondelete="SET NULL"),
        nullable=True,
    )
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    context: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error_code: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    last_attempt_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class CallingOutboxEvent(BaseModel):
    """Durable, retryable outbox event for AI Calling integrations."""

    __tablename__ = "calling_outbox_events"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_calling_outbox_events_tenant_key"
        ),
        Index("ix_calling_outbox_events_tenant_status", "tenant_id", "status"),
        Index("ix_calling_outbox_events_status_available", "status", "available_at"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    aggregate_type: Mapped[str] = mapped_column(String(60), nullable=False)
    aggregate_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default="pending", nullable=False, index=True
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    lease_owner: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    correlation_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    dispatched_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class CallingInboxEvent(BaseModel):
    """Inbox idempotency ledger for inbound CRM and external events."""

    __tablename__ = "calling_inbox_events"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "source",
            "event_key",
            name="uq_calling_inbox_events_tenant_source_key",
        ),
        Index("ix_calling_inbox_events_tenant_status", "tenant_id", "status"),
        Index("ix_calling_inbox_events_tenant_type", "tenant_id", "event_type"),
        Index("ix_calling_inbox_events_status_available", "status", "available_at"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source: Mapped[str] = mapped_column(String(40), default="crm", nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    event_key: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default="pending", nullable=False, index=True
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    lease_owner: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    correlation_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    processed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class CallingCrmLink(BaseModel):
    """Tenant-scoped mapping between AI Calling records and CRM records."""

    __tablename__ = "calling_crm_links"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "local_type",
            "local_id",
            "remote_type",
            name="uq_calling_crm_links_tenant_local_remote",
        ),
        Index("ix_calling_crm_links_tenant_remote", "tenant_id", "remote_type", "remote_id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    local_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    local_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    remote_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    remote_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(20), default="linked", nullable=False, index=True
    )
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    link_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON, default=dict, nullable=False
    )
