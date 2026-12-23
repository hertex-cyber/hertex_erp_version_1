"""Versioned event contracts shared by AI Calling and optional CRM connectors."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

EVENT_CRM_LEAD_CREATED = "crm.lead.created"
EVENT_CALL_COMPLETED = "calling.call.completed"
EVENT_CALL_FAILED = "calling.call.failed"
EVENT_CALL_CANCELLED = "calling.call.cancelled"
EVENT_CALL_ASSESSED = "calling.call.assessed"
SUPPORTED_OUTBOX_EVENTS = {
    EVENT_CALL_COMPLETED,
    EVENT_CALL_FAILED,
    EVENT_CALL_CANCELLED,
    EVENT_CALL_ASSESSED,
}
SUPPORTED_INBOX_EVENTS = {EVENT_CRM_LEAD_CREATED}
TERMINAL_CALL_EVENT_TYPES = {
    "completed": EVENT_CALL_COMPLETED,
    "failed": EVENT_CALL_FAILED,
    "cancelled": EVENT_CALL_CANCELLED,
}


class LeadCreatedEvent(BaseModel):
    """CRM lead-created contract. Additional CRM metadata is optional."""

    model_config = ConfigDict(extra="allow")

    lead_id: UUID
    name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    source: str = "crm"
    consent_status: Optional[str] = None
    consent_source: Optional[str] = None
    external_id: Optional[str] = None
    utm_source: Optional[str] = None
    utm_campaign: Optional[str] = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class CallLifecycleEvent(BaseModel):
    """Outbound call lifecycle contract consumed by optional integrations."""

    model_config = ConfigDict(extra="allow")

    call_id: UUID
    status: str
    provider: str
    agent_id: Optional[UUID] = None
    agent_version_number: Optional[int] = None
    duration_seconds: int = 0
    error_code: Optional[str] = None
    crm_lead_id: Optional[str] = None
    contact_id: Optional[str] = None
    campaign_id: Optional[str] = None
    ended_at: Optional[str] = None


class CallAssessedEvent(BaseModel):
    """Assessment contract consumed by CRM's score and pipeline policy engine."""

    model_config = ConfigDict(extra="allow")

    assessment_id: UUID
    call_id: UUID
    outcome: str
    qualification_score: int = 0
    confidence: float = 0.0
    confidence_threshold: float = 0.75
    signals: list[dict[str, Any]] = Field(default_factory=list)
    requirements: list[dict[str, Any]] = Field(default_factory=list)
    objections: list[dict[str, Any]] = Field(default_factory=list)
    summary: Optional[str] = None
    recommended_next_action: Optional[str] = None
    callback_at: Optional[datetime] = None
    requires_human_review: bool = False
    human_reviewed: bool = False
    crm_lead_id: Optional[str] = None
    contact_id: Optional[str] = None
    campaign_id: Optional[str] = None


CONTRACTS: dict[str, type[BaseModel]] = {
    EVENT_CRM_LEAD_CREATED: LeadCreatedEvent,
    EVENT_CALL_COMPLETED: CallLifecycleEvent,
    EVENT_CALL_FAILED: CallLifecycleEvent,
    EVENT_CALL_CANCELLED: CallLifecycleEvent,
    EVENT_CALL_ASSESSED: CallAssessedEvent,
}


def validate_event_payload(event_type: str, payload: dict[str, Any]) -> BaseModel:
    contract = CONTRACTS.get(event_type)
    if contract is None:
        return BaseModel()
    return contract.model_validate(payload)


def event_kind_supported(event_type: Literal["inbox", "outbox"], name: str) -> bool:
    if event_type == "inbox":
        return name in SUPPORTED_INBOX_EVENTS
    return name in SUPPORTED_OUTBOX_EVENTS
