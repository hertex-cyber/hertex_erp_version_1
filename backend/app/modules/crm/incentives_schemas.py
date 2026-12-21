"""Schemas for versioned commission plans, payouts, disputes and exports."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.schemas import ORMModel
from app.modules.crm.schemas import CommissionRead


class CommissionPlanCreate(BaseModel):
    code: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=160)
    description: Optional[str] = None
    basis: str = "booked"
    currency: str = "INR"


class CommissionPlanUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=160)
    description: Optional[str] = None
    is_active: Optional[bool] = None


class CommissionPlanVersionCreate(BaseModel):
    version: Optional[int] = Field(default=None, ge=1)
    effective_from: date
    effective_to: Optional[date] = None
    status: str = "draft"
    owner_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    team: Optional[str] = Field(default=None, max_length=120)
    rate_pct: Decimal = Decimal("0")
    flat_amount: Decimal = Decimal("0")
    min_amount: Decimal = Decimal("0")
    cap_amount: Optional[Decimal] = None
    margin_pct: Decimal = Decimal("100")
    tiers: list[dict[str, Any]] = Field(default_factory=list)
    accelerators: list[dict[str, Any]] = Field(default_factory=list)
    split_rules: list[dict[str, Any]] = Field(default_factory=list)
    approval_matrix: list[dict[str, Any]] = Field(default_factory=list)
    notes: Optional[str] = None


class CommissionPlanVersionUpdate(BaseModel):
    effective_from: Optional[date] = None
    effective_to: Optional[date] = None
    owner_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    team: Optional[str] = Field(default=None, max_length=120)
    rate_pct: Optional[Decimal] = None
    flat_amount: Optional[Decimal] = None
    min_amount: Optional[Decimal] = None
    cap_amount: Optional[Decimal] = None
    margin_pct: Optional[Decimal] = None
    tiers: Optional[list[dict[str, Any]]] = None
    accelerators: Optional[list[dict[str, Any]]] = None
    split_rules: Optional[list[dict[str, Any]]] = None
    approval_matrix: Optional[list[dict[str, Any]]] = None
    notes: Optional[str] = None


class CommissionPlanVersionRead(ORMModel):
    id: UUID
    plan_id: UUID
    version: int
    effective_from: date
    effective_to: Optional[date] = None
    status: str
    owner_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    team: Optional[str] = None
    rate_pct: Decimal
    flat_amount: Decimal
    min_amount: Decimal
    cap_amount: Optional[Decimal] = None
    margin_pct: Decimal
    tiers: list[dict[str, Any]] = Field(default_factory=list)
    accelerators: list[dict[str, Any]] = Field(default_factory=list)
    split_rules: list[dict[str, Any]] = Field(default_factory=list)
    approval_matrix: list[dict[str, Any]] = Field(default_factory=list)
    notes: Optional[str] = None
    activated_at: Optional[datetime] = None
    retired_at: Optional[datetime] = None
    is_active: bool
    created_at: datetime


class CommissionPlanRead(ORMModel):
    id: UUID
    code: str
    name: str
    description: Optional[str] = None
    basis: str
    currency: str
    is_active: bool
    created_at: datetime
    versions: list[CommissionPlanVersionRead] = Field(default_factory=list)


class PayoutBatchCreate(BaseModel):
    period_start: date
    period_end: date
    currency: str = "INR"
    commission_ids: list[UUID] = Field(default_factory=list)
    idempotency_key: Optional[str] = Field(default=None, max_length=160)
    payroll_run_id: Optional[UUID] = None
    notes: Optional[str] = None


class PayoutBatchPost(BaseModel):
    idempotency_key: Optional[str] = Field(default=None, max_length=160)
    payroll_run_id: Optional[UUID] = None
    notes: Optional[str] = None


class PayoutItemRead(ORMModel):
    id: UUID
    batch_id: UUID
    commission_id: UUID
    owner_id: Optional[UUID] = None
    amount: Decimal
    status: str
    payroll_export_ref: Optional[str] = None
    created_at: datetime


class PayoutBatchRead(ORMModel):
    id: UUID
    batch_number: str
    period_start: date
    period_end: date
    currency: str
    status: str
    total_amount: Decimal
    item_count: int
    idempotency_key: Optional[str] = None
    payroll_run_id: Optional[UUID] = None
    payroll_reference: Optional[str] = None
    payroll_export: dict[str, Any] = Field(default_factory=dict)
    approved_by_id: Optional[UUID] = None
    approved_at: Optional[datetime] = None
    posted_by_id: Optional[UUID] = None
    posted_at: Optional[datetime] = None
    notes: Optional[str] = None
    created_at: datetime
    items: list[PayoutItemRead] = Field(default_factory=list)


class CommissionDisputeCreate(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)
    requested_amount: Optional[Decimal] = None


class CommissionDisputeResolve(BaseModel):
    status: str = Field(pattern="^(accepted|rejected)$")
    resolution_notes: str = Field(min_length=1, max_length=2000)
    adjustment_amount: Optional[Decimal] = None


class CommissionDisputeRead(ORMModel):
    id: UUID
    commission_id: UUID
    raised_by_id: Optional[UUID] = None
    reason: str
    requested_amount: Optional[Decimal] = None
    status: str
    resolution_notes: Optional[str] = None
    adjustment_amount: Optional[Decimal] = None
    resolved_by_id: Optional[UUID] = None
    opened_at: datetime
    resolved_at: Optional[datetime] = None
    created_at: datetime


class CommissionAdjustmentCreate(BaseModel):
    owner_id: UUID
    commission_id: Optional[UUID] = None
    deal_id: Optional[UUID] = None
    amount: Decimal
    reason: str = Field(min_length=3, max_length=2000)
    currency: str = "INR"
    event_date: Optional[date] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=160)


class CommissionRefundCreate(BaseModel):
    commission_id: Optional[UUID] = None
    deal_id: Optional[UUID] = None
    amount: Decimal
    reason: str = Field(min_length=3, max_length=2000)
    currency: str = "INR"
    source_id: Optional[UUID] = None
    event_date: Optional[date] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=160)
    clawback_amount: Optional[Decimal] = None


class CommissionRefundRead(BaseModel):
    event_id: UUID
    clawbacks: list[CommissionRead] = Field(default_factory=list)
    reversed: list[CommissionRead] = Field(default_factory=list)
