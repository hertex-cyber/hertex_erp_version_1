"""Campaign spend, attribution conversions and model snapshots."""

from datetime import date, datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Numeric, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import TenantBaseModel


class CampaignSpend(TenantBaseModel):
    __tablename__ = "crm_campaign_spend"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_crm_campaign_spend_tenant_key",
        ),
    )

    campaign_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("marketing_campaigns.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    campaign_ref: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    adset_ref: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    ad_ref: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    creative_ref: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    provider: Mapped[str] = mapped_column(String(40), default="manual", nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class AttributionConversion(TenantBaseModel):
    __tablename__ = "crm_attribution_conversions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_crm_attribution_conversion_tenant_key",
        ),
    )

    lead_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_leads.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    deal_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_deals.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    customer_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("customers.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    order_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    invoice_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    gross_profit: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class AttributionModelSnapshot(TenantBaseModel):
    __tablename__ = "crm_attribution_model_snapshots"

    model_name: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    model_version: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    period_start: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    period_end: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    report: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
