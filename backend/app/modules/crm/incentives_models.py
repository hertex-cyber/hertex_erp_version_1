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


class CommissionPlan(TenantBaseModel):
    __tablename__ = "crm_commission_plans"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_crm_commission_plans_tenant_code"),
    )

    code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    basis: Mapped[str] = mapped_column(
        String(30), default="booked", server_default=text("'booked'"), nullable=False
    )
    currency: Mapped[str] = mapped_column(
        String(10), default="INR", server_default=text("'INR'"), nullable=False
    )


class CommissionPlanVersion(TenantBaseModel):
    __tablename__ = "crm_commission_plan_versions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "plan_id",
            "version",
            name="uq_crm_commission_plan_versions_tenant_plan_version",
        ),
    )

    plan_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_commission_plans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    effective_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
    status: Mapped[str] = mapped_column(
        String(20), default="draft", server_default=text("'draft'"), nullable=False, index=True
    )
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    territory_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_territories.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    team: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    rate_pct: Mapped[Decimal] = mapped_column(
        Numeric(7, 4), default=0, server_default=text("0"), nullable=False
    )
    flat_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=0, server_default=text("0"), nullable=False
    )
    min_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=0, server_default=text("0"), nullable=False
    )
    cap_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    margin_pct: Mapped[Decimal] = mapped_column(
        Numeric(7, 4), default=100, server_default=text("100"), nullable=False
    )
    tiers: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    accelerators: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    split_rules: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    approval_matrix: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    activated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class CommissionEvent(TenantBaseModel):
    __tablename__ = "crm_commission_events"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_crm_commission_events_tenant_idempotency"
        ),
    )

    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    source_type: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    source_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True, index=True)
    deal_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_deals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    basis_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    currency: Mapped[str] = mapped_column(
        String(10), default="INR", server_default=text("'INR'"), nullable=False
    )
    plan_version_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_commission_plan_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(20), default="processed", server_default=text("'processed'"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )


class CommissionPayoutBatch(TenantBaseModel):
    __tablename__ = "crm_commission_payout_batches"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "batch_number", name="uq_crm_commission_payout_batches_tenant_number"
        ),
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_crm_commission_payout_batches_tenant_idempotency",
        ),
    )

    batch_number: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    period_start: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    period_end: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    currency: Mapped[str] = mapped_column(
        String(10), default="INR", server_default=text("'INR'"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(20), default="draft", server_default=text("'draft'"), nullable=False, index=True
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    payroll_run_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("hr_payroll_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    payroll_reference: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    payroll_export: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    posted_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    posted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class CommissionPayoutItem(TenantBaseModel):
    __tablename__ = "crm_commission_payout_items"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "commission_id", name="uq_crm_commission_payout_items_commission"
        ),
    )

    batch_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_commission_payout_batches.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    commission_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_commissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default="pending", server_default=text("'pending'"), nullable=False
    )
    payroll_export_ref: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)


class CommissionDispute(TenantBaseModel):
    __tablename__ = "crm_commission_disputes"

    commission_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_commissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    raised_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    requested_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default="open", server_default=text("'open'"), nullable=False, index=True
    )
    resolution_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    adjustment_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    resolved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
