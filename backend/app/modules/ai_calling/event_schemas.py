from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class EventRunRead(BaseModel):
    recovered: int = 0
    claimed: int = 0
    processed: int = 0
    dispatched: int = 0
    retried: int = 0
    skipped: int = 0
    dead_lettered: int = 0


class IntegrationProcessRead(BaseModel):
    inbox: EventRunRead
    outbox: EventRunRead


class IntegrationFailureRead(BaseModel):
    kind: Literal["inbox", "outbox"]
    id: UUID
    event_type: str
    status: str
    attempts: int
    max_attempts: int
    last_error: Optional[str] = None
    updated_at: datetime


class CrmIntegrationHealthRead(BaseModel):
    enabled: bool
    auto_dial_enabled: bool
    agent_id: Optional[str] = None
    status: Literal["disabled", "healthy", "degraded", "misconfigured"]
    inbox_counts: dict[str, int] = {}
    outbox_counts: dict[str, int] = {}
    link_count: int = 0
    recent_failures: list[IntegrationFailureRead] = []
    checked_at: datetime


class CrmIntegrationSettingsRead(BaseModel):
    enabled: bool = False
    auto_dial_enabled: bool = False
    agent_id: Optional[UUID] = None


class CrmIntegrationSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: Optional[bool] = None
    auto_dial_enabled: Optional[bool] = None
    agent_id: Optional[UUID] = None


class CrmLeadEventIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lead_id: UUID
    event_key: Optional[str] = Field(default=None, max_length=200)
    name: Optional[str] = Field(default=None, max_length=200)
    phone: Optional[str] = Field(default=None, max_length=30)
    email: Optional[str] = Field(default=None, max_length=255)
    consent_status: Optional[str] = Field(default=None, max_length=30)
    consent_source: Optional[str] = Field(default=None, max_length=120)
    source: str = Field(default="crm", max_length=60)
    utm_source: Optional[str] = Field(default=None, max_length=120)
    utm_campaign: Optional[str] = Field(default=None, max_length=160)
    attributes: dict[str, Any] = Field(default_factory=dict)


class CrmLeadEventIngestRead(BaseModel):
    event_id: UUID
    event_key: str
    duplicate: bool
    status: str


class DeadLetterReplayRead(BaseModel):
    inbox_replayed: int = 0
    outbox_replayed: int = 0
