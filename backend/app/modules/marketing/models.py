from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import TenantBaseModel


class Campaign(TenantBaseModel):
    __tablename__ = "marketing_campaigns"

    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(40), default="whatsapp", index=True)
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)
    start_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    end_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    budget: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    spend: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    goal: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    segment_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("marketing_segments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    template_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("marketing_templates.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    template_version_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("marketing_template_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    whatsapp_account_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("integration_whatsapp_accounts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    timezone: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    segment_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    segment_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    template_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    batch_size: Mapped[int] = mapped_column(
        Integer, default=100, server_default=text("100"), nullable=False
    )
    rate_limit_per_minute: Mapped[int] = mapped_column(
        Integer, default=60, server_default=text("60"), nullable=False
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, default=3, server_default=text("3"), nullable=False
    )
    retry_backoff_seconds: Mapped[int] = mapped_column(
        Integer, default=300, server_default=text("300"), nullable=False
    )
    quiet_hours: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    channel_window: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    launched_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    paused_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    resumed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class Segment(TenantBaseModel):
    __tablename__ = "marketing_segments"

    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    filters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    version: Mapped[int] = mapped_column(
        Integer, default=1, server_default=text("1"), nullable=False
    )


class MarketingTemplate(TenantBaseModel):
    __tablename__ = "marketing_templates"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_marketing_templates_tenant_name"),
    )

    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(40), default="whatsapp", index=True)
    language: Mapped[str] = mapped_column(String(20), default="en", nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="draft", nullable=False, index=True)
    current_version: Mapped[int] = mapped_column(
        Integer, default=1, server_default=text("1"), nullable=False
    )
    approved_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class MarketingTemplateVersion(TenantBaseModel):
    __tablename__ = "marketing_template_versions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "template_id",
            "version",
            name="uq_marketing_template_versions_tenant_template_version",
        ),
    )

    template_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("marketing_templates.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    language: Mapped[str] = mapped_column(String(20), default="en", nullable=False)
    subject: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    variables: Mapped[list[Any]] = mapped_column(
        JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(30), default="draft", nullable=False, index=True)
    provider_status: Mapped[str] = mapped_column(
        String(30), default="pending", server_default=text("'pending'"), nullable=False
    )
    provider_template_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    provider_template_id: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    provider_category: Mapped[str] = mapped_column(
        String(40), default="marketing", server_default=text("'marketing'"), nullable=False
    )
    provider_components: Mapped[list[Any]] = mapped_column(
        JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    parameter_mapping: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    provider_payload: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    provider_rejected_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    provider_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    approval_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class CampaignSend(TenantBaseModel):
    __tablename__ = "marketing_campaign_sends"

    campaign_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("marketing_campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    segment_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("marketing_segments.id", ondelete="SET NULL"), nullable=True
    )
    template_version_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("marketing_template_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    whatsapp_account_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("integration_whatsapp_accounts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    provider_phone_number_id: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    template_language: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    channel: Mapped[str] = mapped_column(String(40), default="whatsapp")
    status: Mapped[str] = mapped_column(String(30), default="scheduled", index=True)
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    total_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    queued_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    sent_count: Mapped[int] = mapped_column(default=0)
    delivered_count: Mapped[int] = mapped_column(default=0)
    read_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    failed_count: Mapped[int] = mapped_column(default=0)
    skipped_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    suppressed_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    opted_out_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    dead_letter_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    converted_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class CampaignRecipient(TenantBaseModel):
    __tablename__ = "marketing_campaign_recipients"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "campaign_id",
            "idempotency_key",
            name="uq_marketing_recipients_tenant_campaign_key",
        ),
    )

    campaign_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("marketing_campaigns.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    campaign_send_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("marketing_campaign_sends.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    segment_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("marketing_segments.id", ondelete="SET NULL"),
        nullable=True,
    )
    template_version_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("marketing_template_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    recipient_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    recipient_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False, index=True
    )
    address: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    unsubscribe_token: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(
        String(30), default="queued", nullable=False, index=True
    )
    reason: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    consent_status: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, default=3, server_default=text("3"), nullable=False
    )
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    locked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    lock_owner: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    provider_message_id: Mapped[Optional[str]] = mapped_column(
        String(160), nullable=True, index=True
    )
    provider_status: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    provider_error_code: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    provider_error_title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    provider_error_detail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    template_parameters: Mapped[list[Any]] = mapped_column(
        JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    channel_message_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("channel_messages.id", ondelete="SET NULL"),
        nullable=True,
    )
    rendered_subject: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    rendered_body: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    variables: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    consent_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    queued_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    dead_lettered_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    converted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    conversion_reference: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    conversion_value: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    conversion_currency: Mapped[Optional[str]] = mapped_column(String(3), nullable=True)
    replay_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class MarketingSuppression(TenantBaseModel):
    __tablename__ = "marketing_suppressions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "channel",
            "address",
            name="uq_marketing_suppressions_tenant_channel_address",
        ),
    )

    channel: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    address: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(60), default="manual", nullable=False)
    source: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
