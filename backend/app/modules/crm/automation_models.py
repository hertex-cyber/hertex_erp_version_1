"""CRM-owned call assessment automation policies, evidence and action history."""

from datetime import datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import TenantBaseModel


class CrmCallAutomationPolicy(TenantBaseModel):
    __tablename__ = "crm_call_automation_policies"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "outcome", name="uq_crm_call_automation_policies_tenant_outcome"
        ),
    )

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    outcome: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    min_confidence: Mapped[Decimal] = mapped_column(
        Numeric(5, 4), default=Decimal("0"), nullable=False
    )
    min_qualification_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    target_lead_status: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    add_score_evidence: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    auto_assign: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    respect_existing_owner: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    create_follow_up: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    follow_up_sla_minutes: Mapped[int] = mapped_column(Integer, default=240, nullable=False)
    callback_sla_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    escalation_minutes: Mapped[int] = mapped_column(Integer, default=120, nullable=False)


class CrmCallScoreEvidence(TenantBaseModel):
    __tablename__ = "crm_call_score_evidence"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "assessment_id", name="uq_crm_call_score_evidence_tenant_assessment"
        ),
    )

    lead_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_leads.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    call_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    assessment_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    outcome: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    qualification_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4), default=0, nullable=False)
    signals: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    requirements: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    objections: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    recommended_next_action: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    added_to_score: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class CrmCallActionAudit(TenantBaseModel):
    __tablename__ = "crm_call_action_audits"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "assessment_id",
            "action_type",
            name="uq_crm_call_action_audits_tenant_assessment_action",
        ),
    )

    lead_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_leads.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    call_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True, index=True)
    assessment_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    policy_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_call_automation_policies.id", ondelete="SET NULL"),
        nullable=True,
    )
    event_key: Mapped[Optional[str]] = mapped_column(String(200), nullable=True, index=True)
    outcome: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    action_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    score_before: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    score_after: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    lead_status_before: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    lead_status_after: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class CrmCallFollowUp(TenantBaseModel):
    """CRM follow-up/callback task created once from an AI call assessment."""

    __tablename__ = "crm_call_follow_ups"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "assessment_id", name="uq_crm_call_follow_ups_tenant_assessment"
        ),
        UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_crm_call_follow_ups_tenant_idempotency"
        ),
        Index("ix_crm_call_follow_ups_tenant_status_due", "tenant_id", "status", "due_at"),
    )

    lead_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_leads.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    call_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True, index=True)
    assessment_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    policy_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_call_automation_policies.id", ondelete="SET NULL"),
        nullable=True,
    )
    activity_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_activities.id", ondelete="SET NULL"),
        nullable=True,
    )
    assigned_to_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    task_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    priority: Mapped[str] = mapped_column(String(20), default="normal", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False, index=True)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    callback_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    escalated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
