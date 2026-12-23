from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProviderConnectionUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    config: dict[str, Any] = Field(default_factory=dict)
    credentials: Optional[dict[str, Any]] = None

    @field_validator("credentials")
    @classmethod
    def credentials_must_be_flat(cls, value: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if value is None:
            return value
        for key, item in value.items():
            if not isinstance(key, str) or not isinstance(item, (str, int, float, bool)):
                raise ValueError("Provider credentials must be a flat scalar map")
        return value


class ProviderConnectionRead(BaseModel):
    id: UUID
    tenant_id: UUID
    provider: str
    name: str
    status: str
    config: dict[str, Any] = {}
    credentials_configured: bool
    credentials_hint: Optional[str] = None
    last_validated_at: Optional[datetime] = None
    last_error: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class ProviderCatalogItem(BaseModel):
    name: str
    label: str
    available: bool = True
    connection: Optional[ProviderConnectionRead] = None


class CallCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: UUID
    contact_id: Optional[UUID] = None
    destination_phone: str = Field(pattern=r"^\+?[1-9]\d{6,14}$")
    provider: Optional[str] = Field(default=None, max_length=50)
    version_number: Optional[int] = Field(default=None, ge=1)
    from_number: Optional[str] = Field(default=None, max_length=30)
    context: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: Optional[str] = Field(default=None, min_length=1, max_length=200)
    scheduled_at: Optional[datetime] = None


class CallRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    agent_id: UUID
    agent_version_number: int
    provider_connection_id: Optional[UUID] = None
    provider: str
    provider_call_id: Optional[str] = None
    direction: str
    from_number: Optional[str] = None
    to_number: str
    status: str
    attempt_number: int
    retry_of_call_id: Optional[UUID] = None
    scheduled_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    answered_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    duration_seconds: int
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    context: dict[str, Any] = {}
    created_at: datetime
    updated_at: datetime


class CallJobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    call_id: UUID
    job_type: str
    provider: str
    status: str
    attempts: int
    max_attempts: int
    scheduled_at: datetime
    lease_owner: Optional[str] = None
    lease_expires_at: Optional[datetime] = None
    last_error: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class CallStateEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    call_id: UUID
    from_state: Optional[str] = None
    to_state: str
    reason: str
    provider_event_key: Optional[str] = None
    applied: bool
    payload: dict[str, Any] = {}
    actor_id: Optional[UUID] = None
    occurred_at: datetime
    created_at: datetime


class CallCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="cancelled_by_user", min_length=3, max_length=500)


class WebhookResultRead(BaseModel):
    received: bool = True
    duplicate: bool = False
    applied: bool = False
    call_id: Optional[UUID] = None
    provider_call_id: Optional[str] = None
    status: Optional[str] = None
    ignored_reason: Optional[str] = None


class WorkerRunRead(BaseModel):
    recovered: int = 0
    claimed: int = 0
    dispatched: int = 0
    held: int = 0
    retried: int = 0
    dead_lettered: int = 0
