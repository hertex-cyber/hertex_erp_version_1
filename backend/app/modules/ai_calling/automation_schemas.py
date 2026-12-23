"""Schemas for CRM-owned call assessment automation policies and action history."""

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CallAutomationPolicyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    outcome: str = Field(min_length=1, max_length=40)
    enabled: bool = True
    min_confidence: float = Field(default=0.0, ge=0, le=1)
    min_qualification_score: int = Field(default=0, ge=0, le=100)
    target_lead_status: Optional[str] = Field(default=None, max_length=40)
    add_score_evidence: bool = True
    description: Optional[str] = Field(default=None, max_length=2000)
    priority: int = 0
    auto_assign: bool = True
    respect_existing_owner: bool = True
    create_follow_up: bool = True
    follow_up_sla_minutes: int = Field(default=240, ge=5, le=43200)
    callback_sla_minutes: int = Field(default=60, ge=5, le=10080)
    escalation_minutes: int = Field(default=120, ge=5, le=43200)


class CallAutomationPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    outcome: Optional[str] = Field(default=None, min_length=1, max_length=40)
    enabled: Optional[bool] = None
    min_confidence: Optional[float] = Field(default=None, ge=0, le=1)
    min_qualification_score: Optional[int] = Field(default=None, ge=0, le=100)
    target_lead_status: Optional[str] = Field(default=None, max_length=40)
    add_score_evidence: Optional[bool] = None
    description: Optional[str] = Field(default=None, max_length=2000)
    priority: Optional[int] = None
    auto_assign: Optional[bool] = None
    respect_existing_owner: Optional[bool] = None
    create_follow_up: Optional[bool] = None
    follow_up_sla_minutes: Optional[int] = Field(default=None, ge=5, le=43200)
    callback_sla_minutes: Optional[int] = Field(default=None, ge=5, le=10080)
    escalation_minutes: Optional[int] = Field(default=None, ge=5, le=43200)


class CallAutomationPolicyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    name: str
    outcome: str
    enabled: bool
    min_confidence: float
    min_qualification_score: int
    target_lead_status: Optional[str] = None
    add_score_evidence: bool
    description: Optional[str] = None
    priority: int
    auto_assign: bool = True
    respect_existing_owner: bool = True
    create_follow_up: bool = True
    follow_up_sla_minutes: int = 240
    callback_sla_minutes: int = 60
    escalation_minutes: int = 120
    created_at: datetime
    updated_at: datetime


class CallAutomationActionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    lead_id: Optional[UUID] = None
    call_id: Optional[UUID] = None
    assessment_id: UUID
    policy_id: Optional[UUID] = None
    event_key: Optional[str] = None
    outcome: Optional[str] = None
    action_type: str
    status: str
    reason: Optional[str] = None
    score_before: Optional[int] = None
    score_after: Optional[int] = None
    lead_status_before: Optional[str] = None
    lead_status_after: Optional[str] = None
    details: dict[str, Any] = {}
    created_at: datetime


class CallFollowUpRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    lead_id: UUID
    call_id: Optional[UUID] = None
    assessment_id: UUID
    policy_id: Optional[UUID] = None
    activity_id: Optional[UUID] = None
    assigned_to_id: Optional[UUID] = None
    task_type: str
    subject: str
    notes: Optional[str] = None
    priority: str
    status: str
    due_at: datetime
    callback_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    escalated_at: Optional[datetime] = None
    idempotency_key: str
    details: dict[str, Any] = {}
    created_at: datetime
    updated_at: datetime


class CallFollowUpUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Optional[str] = Field(
        default=None, pattern="^(open|in_progress|completed|cancelled|escalated)$"
    )
    priority: Optional[str] = Field(
        default=None, pattern="^(low|normal|high|urgent)$"
    )
    assigned_to_id: Optional[UUID] = None
