from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import Field

from app.core.schemas import ORMModel


class ChannelMessageRead(ORMModel):
    id: UUID
    tenant_id: Optional[UUID] = None
    channel: str
    direction: str
    external_id: Optional[str] = None
    contact_name: Optional[str] = None
    contact_phone: Optional[str] = None
    module: Optional[str] = None
    payload: dict[str, Any]
    status: str
    sent_at: Optional[datetime] = None
    created_at: datetime


class SendMessageRequest(ORMModel):
    channel: str = "whatsapp"
    to: str = Field(min_length=5)
    body: str = Field(min_length=1)
    template: Optional[str] = None
    module: Optional[str] = None
    related_id: Optional[UUID] = None


class SendMessageResponse(ORMModel):
    message_id: UUID
    channel: str
    status: str
    detail: str


class ChannelBindingCreate(ORMModel):
    provider: str = Field(min_length=1, max_length=40)
    external_ref: str = Field(min_length=1, max_length=160)
    label: Optional[str] = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class ChannelBindingRead(ORMModel):
    id: UUID
    tenant_id: Optional[UUID] = None
    provider: str
    external_ref: str
    label: Optional[str] = None
    metadata_json: dict[str, Any]
    is_active: bool
    created_at: datetime


class WebhookEventRead(ORMModel):
    id: UUID
    tenant_id: Optional[UUID] = None
    provider: str
    event_type: str
    external_event_id: str
    signature_valid: bool
    status: str
    attempts: int
    processed_at: Optional[datetime] = None
    created_at: datetime


class MetaAppConfigUpsert(ORMModel):
    app_id: Optional[str] = Field(default=None, max_length=100)
    app_secret: Optional[str] = Field(default=None, max_length=4096)
    redirect_uri: Optional[str] = Field(default=None, max_length=2048)
    config_id: Optional[str] = Field(default=None, max_length=100)
    webhook_verify_token: Optional[str] = Field(default=None, max_length=500)
    reason: Optional[str] = Field(default=None, max_length=500)


class MetaAppConfigRead(ORMModel):
    configured: bool
    oauth_ready: bool
    webhook_ready: bool
    source: Literal["tenant", "environment"]
    app_id: str = ""
    app_secret_configured: bool = False
    app_secret_mask: str = ""
    redirect_uri: str = ""
    config_id: str = ""
    webhook_verify_token_configured: bool = False
    webhook_verify_token_mask: str = ""
    missing_fields: list[str] = Field(default_factory=list)
    webhook_missing_fields: list[str] = Field(default_factory=list)
    fields: dict[str, Optional[dict[str, Any]]] = Field(default_factory=dict)
    suggested_redirect_uri: str
    webhook_url: str
    oauth_callback_url: str


class MetaAppConfigValidationRead(ORMModel):
    status: Literal["valid"] = "valid"
    app_id: str
    source: Literal["tenant", "environment"]
