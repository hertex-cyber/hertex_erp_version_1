from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CallingStatusRead(BaseModel):
    module: Literal["ai_calling"] = "ai_calling"
    tenant_id: UUID
    enabled: bool
    crm_integration_enabled: bool
    mode: Literal["standalone", "crm_integrated"]
    live_calling_enabled: bool
    live_calling_blockers: list[str] = Field(default_factory=list)


class VoiceCredentialRead(BaseModel):
    provider: Literal["gemini"] = "gemini"
    configured: bool
    source: Literal["tenant", "environment", "none"]
    mask: str = ""
    status: str = "missing"
    model: str
    rotated_at: Optional[datetime] = None
    last_used_at: Optional[datetime] = None
    tenant_credential_configured: bool = False
    runtime_ready: bool = False
    blockers: list[str] = Field(default_factory=list)


class VoiceCredentialUpsert(BaseModel):
    api_key: str = Field(min_length=1, max_length=4096)
    reason: Optional[str] = Field(default=None, max_length=500)


class VoiceCredentialValidationRead(BaseModel):
    status: Literal["valid"] = "valid"
    model: str
    source: Literal["tenant", "environment", "none"]


class CallingAuditEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    actor_id: Optional[UUID] = None
    action: str
    entity_type: str
    entity_id: Optional[str] = None
    correlation_id: Optional[str] = None
    payload: dict[str, Any] = {}
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    created_at: datetime
