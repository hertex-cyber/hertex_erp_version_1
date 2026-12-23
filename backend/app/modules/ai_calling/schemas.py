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
