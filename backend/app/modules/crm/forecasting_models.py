from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import TenantBaseModel


class ForecastSnapshot(TenantBaseModel):
    __tablename__ = "crm_forecast_snapshots"

    name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    period_start: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    period_end: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    scope_type: Mapped[str] = mapped_column(
        String(30), default="company", server_default=text("'company'"), nullable=False, index=True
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
    currency: Mapped[str] = mapped_column(
        String(10), default="INR", server_default=text("'INR'"), nullable=False
    )
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    commit_criteria_version: Mapped[str] = mapped_column(String(60), nullable=False)
    inputs_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    deal_count: Mapped[int] = mapped_column(default=0, server_default=text("0"), nullable=False)
    committed_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=0, server_default=text("0"), nullable=False
    )
    best_case_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=0, server_default=text("0"), nullable=False
    )
    pipeline_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=0, server_default=text("0"), nullable=False
    )
    weighted_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=0, server_default=text("0"), nullable=False
    )
    adjustment_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=0, server_default=text("0"), nullable=False
    )
    forecast_total_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=0, server_default=text("0"), nullable=False
    )
    items: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    category_totals: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    scenarios: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    data_quality_warnings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    inputs: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )


class ForecastAdjustment(TenantBaseModel):
    __tablename__ = "crm_forecast_adjustments"

    snapshot_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_forecast_snapshots.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    period_start: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    period_end: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    scope_type: Mapped[str] = mapped_column(
        String(30), default="company", server_default=text("'company'"), nullable=False, index=True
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
    category: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(10), default="INR", server_default=text("'INR'"), nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    adjusted_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    adjusted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
