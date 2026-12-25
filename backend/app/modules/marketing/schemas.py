from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from pydantic import Field

from app.core.schemas import ORMModel


class CampaignBase(ORMModel):
    name: str = Field(min_length=1, max_length=200)
    channel: str = "whatsapp"
    status: str = "draft"
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    budget: Decimal = Decimal("0")
    spend: Decimal = Decimal("0")
    goal: Optional[str] = None
    description: Optional[str] = None
    segment_id: Optional[UUID] = None
    template_id: Optional[UUID] = None
    template_version_id: Optional[UUID] = None
    whatsapp_account_id: Optional[UUID] = None
    scheduled_at: Optional[datetime] = None
    timezone: Optional[str] = Field(default=None, max_length=64)
    batch_size: int = Field(default=100, ge=1, le=10000)
    rate_limit_per_minute: int = Field(default=60, ge=1, le=1000000)
    max_attempts: int = Field(default=3, ge=1, le=20)
    retry_backoff_seconds: int = Field(default=300, ge=0, le=86400)
    quiet_hours: dict[str, Any] = Field(default_factory=dict)
    channel_window: dict[str, Any] = Field(default_factory=dict)


class CampaignCreate(CampaignBase):
    pass


class CampaignUpdate(ORMModel):
    name: Optional[str] = None
    channel: Optional[str] = None
    status: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    budget: Optional[Decimal] = None
    spend: Optional[Decimal] = None
    goal: Optional[str] = None
    description: Optional[str] = None
    segment_id: Optional[UUID] = None
    template_id: Optional[UUID] = None
    template_version_id: Optional[UUID] = None
    whatsapp_account_id: Optional[UUID] = None
    scheduled_at: Optional[datetime] = None
    timezone: Optional[str] = Field(default=None, max_length=64)
    batch_size: Optional[int] = Field(default=None, ge=1, le=10000)
    rate_limit_per_minute: Optional[int] = Field(default=None, ge=1, le=1000000)
    max_attempts: Optional[int] = Field(default=None, ge=1, le=20)
    retry_backoff_seconds: Optional[int] = Field(default=None, ge=0, le=86400)
    quiet_hours: Optional[dict[str, Any]] = None
    channel_window: Optional[dict[str, Any]] = None
    is_active: Optional[bool] = None


class CampaignRead(ORMModel):
    id: UUID
    name: str
    channel: str
    status: str
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    budget: Decimal
    spend: Decimal
    goal: Optional[str] = None
    description: Optional[str] = None
    segment_id: Optional[UUID] = None
    template_id: Optional[UUID] = None
    template_version_id: Optional[UUID] = None
    whatsapp_account_id: Optional[UUID] = None
    scheduled_at: Optional[datetime] = None
    timezone: Optional[str] = None
    segment_version: Optional[int] = None
    segment_snapshot: dict[str, Any] = Field(default_factory=dict)
    template_snapshot: dict[str, Any] = Field(default_factory=dict)
    batch_size: int = 100
    rate_limit_per_minute: int = 60
    max_attempts: int = 3
    retry_backoff_seconds: int = 300
    quiet_hours: dict[str, Any] = Field(default_factory=dict)
    channel_window: dict[str, Any] = Field(default_factory=dict)
    approved_at: Optional[datetime] = None
    launched_at: Optional[datetime] = None
    paused_at: Optional[datetime] = None
    resumed_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    is_active: bool
    created_at: datetime


class SegmentBase(ORMModel):
    name: str = Field(min_length=1, max_length=200)
    description: Optional[str] = None
    filters: dict[str, Any] = Field(default_factory=dict)


class SegmentCreate(SegmentBase):
    pass


class SegmentUpdate(ORMModel):
    name: Optional[str] = None
    description: Optional[str] = None
    filters: Optional[dict[str, Any]] = None
    is_active: Optional[bool] = None


class SegmentRead(ORMModel):
    id: UUID
    name: str
    description: Optional[str] = None
    filters: dict[str, Any]
    version: int = 1
    is_active: bool
    created_at: datetime


class EligibilityCheckRead(ORMModel):
    check: str
    passed: bool
    detail: str
    next_allowed_at: Optional[datetime] = None


class SegmentPreviewItemRead(ORMModel):
    recipient_type: str
    recipient_id: UUID
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    eligible: bool
    reason: str
    checks: list[EligibilityCheckRead] = Field(default_factory=list)


class SegmentPreviewRead(ORMModel):
    segment_id: UUID
    segment_version: int
    entity: str
    channel: str
    total: int
    eligible: int
    excluded: dict[str, int] = Field(default_factory=dict)
    items: list[SegmentPreviewItemRead] = Field(default_factory=list)


class CampaignPreviewRead(ORMModel):
    campaign_id: UUID
    channel: str
    segment_version: int
    template_version_id: Optional[UUID] = None
    template_valid: bool
    template_errors: list[str] = Field(default_factory=list)
    total: int
    eligible: int
    excluded: dict[str, int] = Field(default_factory=dict)
    items: list[SegmentPreviewItemRead] = Field(default_factory=list)


class CampaignSendBase(ORMModel):
    campaign_id: UUID
    segment_id: Optional[UUID] = None
    template_version_id: Optional[UUID] = None
    whatsapp_account_id: Optional[UUID] = None
    provider_phone_number_id: Optional[str] = None
    template_language: Optional[str] = None
    channel: str = "whatsapp"
    status: str = "scheduled"
    scheduled_at: Optional[datetime] = None


class CampaignSendCreate(CampaignSendBase):
    pass


class CampaignSendUpdate(ORMModel):
    status: Optional[str] = None
    sent_count: Optional[int] = None
    delivered_count: Optional[int] = None
    failed_count: Optional[int] = None
    scheduled_at: Optional[datetime] = None
    is_active: Optional[bool] = None


class CampaignSendRead(ORMModel):
    id: UUID
    campaign_id: UUID
    segment_id: Optional[UUID] = None
    template_version_id: Optional[UUID] = None
    whatsapp_account_id: Optional[UUID] = None
    provider_phone_number_id: Optional[str] = None
    template_language: Optional[str] = None
    channel: str
    status: str
    scheduled_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    total_count: int = 0
    queued_count: int = 0
    sent_count: int
    delivered_count: int
    read_count: int = 0
    failed_count: int
    skipped_count: int = 0
    suppressed_count: int = 0
    opted_out_count: int = 0
    dead_letter_count: int = 0
    converted_count: int = 0
    created_at: datetime


class CampaignLaunchResponse(ORMModel):
    campaign_id: UUID
    campaign_send_id: UUID
    total: int
    queued: int
    skipped: int
    suppressed: int
    opted_out: int


class CampaignProcessResponse(ORMModel):
    campaign_id: UUID
    processed: int
    sent: int
    failed: int
    dead_lettered: int
    skipped: int
    deferred: int
    throttled: bool = False
    pending: int = 0


class CampaignRecipientRead(ORMModel):
    id: UUID
    campaign_id: UUID
    campaign_send_id: Optional[UUID] = None
    recipient_type: str
    recipient_id: UUID
    address: str
    channel: str
    status: str
    reason: Optional[str] = None
    consent_status: Optional[str] = None
    attempts: int
    max_attempts: int
    next_attempt_at: Optional[datetime] = None
    provider_message_id: Optional[str] = None
    provider_status: Optional[str] = None
    provider_error_code: Optional[str] = None
    provider_error_title: Optional[str] = None
    provider_error_detail: Optional[str] = None
    template_parameters: list[Any] = Field(default_factory=list)
    channel_message_id: Optional[UUID] = None
    rendered_subject: Optional[str] = None
    rendered_body: Optional[str] = None
    last_error: Optional[str] = None
    queued_at: Optional[datetime] = None
    sent_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    read_at: Optional[datetime] = None
    failed_at: Optional[datetime] = None
    dead_lettered_at: Optional[datetime] = None
    converted_at: Optional[datetime] = None
    conversion_reference: Optional[str] = None
    conversion_value: Optional[Decimal] = None
    conversion_currency: Optional[str] = None
    replay_count: int = 0
    unsubscribe_token: str
    created_at: datetime


class CampaignReportRead(ORMModel):
    campaign_id: UUID
    status: str
    total: int
    queued: int
    sent: int
    delivered: int
    read: int
    failed: int
    dead_letter: int
    skipped: int
    suppressed: int
    opted_out: int
    deferred: int
    converted: int
    conversion_value: Decimal = Decimal("0")
    delivery_rate: float = 0.0
    read_rate: float = 0.0
    conversion_rate: float = 0.0
    by_status: dict[str, int] = Field(default_factory=dict)
    sends: list[CampaignSendRead] = Field(default_factory=list)


class MarketingTemplateCreate(ORMModel):
    name: str = Field(min_length=1, max_length=200)
    channel: str = "whatsapp"
    language: str = "en"
    description: Optional[str] = None
    subject: Optional[str] = None
    body: str = Field(min_length=1)
    provider_template_name: Optional[str] = None
    provider_category: str = "marketing"
    provider_components: Optional[list[dict[str, Any]]] = None
    parameter_mapping: Optional[dict[str, Any]] = None


class MarketingTemplateUpdate(ORMModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    channel: Optional[str] = None
    language: Optional[str] = None
    description: Optional[str] = None
    subject: Optional[str] = None
    body: Optional[str] = None
    provider_template_name: Optional[str] = None
    provider_category: Optional[str] = None
    provider_components: Optional[list[dict[str, Any]]] = None
    parameter_mapping: Optional[dict[str, Any]] = None
    is_active: Optional[bool] = None


class MarketingTemplateVersionCreate(ORMModel):
    language: Optional[str] = None
    subject: Optional[str] = None
    body: str = Field(min_length=1)
    provider_template_name: Optional[str] = None
    provider_category: Optional[str] = None
    provider_components: Optional[list[dict[str, Any]]] = None
    parameter_mapping: Optional[dict[str, Any]] = None


class MarketingTemplateVersionRead(ORMModel):
    id: UUID
    template_id: UUID
    version: int
    language: str
    subject: Optional[str] = None
    body: str
    variables: list[str] = Field(default_factory=list)
    status: str
    provider_status: str
    provider_template_name: Optional[str] = None
    provider_template_id: Optional[str] = None
    provider_category: str = "marketing"
    provider_components: list[Any] = Field(default_factory=list)
    parameter_mapping: dict[str, Any] = Field(default_factory=dict)
    provider_payload: dict[str, Any] = Field(default_factory=dict)
    provider_rejected_reason: Optional[str] = None
    provider_synced_at: Optional[datetime] = None
    approval_note: Optional[str] = None
    submitted_at: Optional[datetime] = None
    approved_at: Optional[datetime] = None
    rejected_at: Optional[datetime] = None
    created_at: datetime


class MarketingTemplateRead(ORMModel):
    id: UUID
    name: str
    channel: str
    language: str
    description: Optional[str] = None
    status: str
    current_version: int
    approved_version: Optional[int] = None
    latest_version: Optional[MarketingTemplateVersionRead] = None
    is_active: bool
    created_at: datetime


class MarketingTemplateApproveRequest(ORMModel):
    provider_status: Optional[str] = None
    provider_template_name: Optional[str] = None
    note: Optional[str] = None


class MarketingTemplateRejectRequest(ORMModel):
    reason: Optional[str] = None


class MarketingSuppressionCreate(ORMModel):
    channel: str
    address: str = Field(min_length=1, max_length=255)
    reason: str = "manual"
    source: Optional[str] = None
    notes: Optional[str] = None


class MarketingSuppressionRead(ORMModel):
    id: UUID
    channel: str
    address: str
    reason: str
    source: Optional[str] = None
    notes: Optional[str] = None
    is_active: bool
    created_at: datetime


class MarketingSuppressionUpdate(ORMModel):
    channel: Optional[str] = None
    address: Optional[str] = None
    reason: Optional[str] = None
    source: Optional[str] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None


class MarketingWebhookEvent(ORMModel):
    external_id: Optional[str] = None
    recipient_id: Optional[UUID] = None
    event: Optional[str] = None
    status: Optional[str] = None
    occurred_at: Optional[datetime] = None
    event_id: Optional[str] = None
    value: Optional[Decimal] = None
    currency: Optional[str] = None
    reference: Optional[str] = None
    payload: dict[str, Any] = Field(default_factory=dict)


class MarketingWebhookRequest(ORMModel):
    events: list[MarketingWebhookEvent] = Field(default_factory=list)


class MarketingWebhookResponse(ORMModel):
    provider: str
    received: int
    processed: int
    duplicates: int
    ignored: int


class MarketingUnsubscribeResponse(ORMModel):
    status: str
    channel: str
    address: str
    suppression_created: bool


class MarketingConversionCreate(ORMModel):
    recipient_id: Optional[UUID] = None
    campaign_id: Optional[UUID] = None
    recipient_token: Optional[str] = None
    event_id: Optional[str] = None
    reference: Optional[str] = None
    value: Decimal = Decimal("0")
    currency: str = "INR"
    notes: Optional[str] = None


class MarketingConversionRead(ORMModel):
    recipient_id: UUID
    campaign_id: UUID
    converted: bool
    duplicate: bool = False
    conversion_reference: Optional[str] = None
    conversion_value: Optional[Decimal] = None


class CampaignTestSendRequest(ORMModel):
    recipient_type: str = "lead"
    recipient_id: UUID
    variables: dict[str, Any] = Field(default_factory=dict)
