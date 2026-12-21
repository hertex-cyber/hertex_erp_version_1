"""Schemas for sales forecasting, snapshots and accuracy reporting."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.schemas import ORMModel


class ForecastAdjustmentCreate(BaseModel):
    snapshot_id: Optional[UUID] = None
    period_start: date
    period_end: date
    scope_type: str = "company"
    owner_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    team: Optional[str] = None
    category: str = "committed"
    amount: Decimal
    currency: str = "INR"
    reason: str = Field(min_length=3, max_length=2000)


class ForecastAdjustmentRead(ORMModel):
    id: UUID
    snapshot_id: Optional[UUID] = None
    period_start: date
    period_end: date
    scope_type: str
    owner_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    team: Optional[str] = None
    category: str
    amount: Decimal
    currency: str
    reason: str
    adjusted_by_id: Optional[UUID] = None
    adjusted_at: datetime
    created_at: datetime


class ForecastSnapshotCreate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=160)
    period_start: date
    period_end: date
    scope_type: str = "company"
    owner_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    team: Optional[str] = Field(default=None, max_length=120)
    currency: str = "INR"
    as_of: Optional[datetime] = None


class ForecastSnapshotRead(ORMModel):
    id: UUID
    name: Optional[str] = None
    period_start: date
    period_end: date
    scope_type: str
    owner_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    team: Optional[str] = None
    currency: str
    as_of: datetime
    commit_criteria_version: str
    inputs_hash: str
    deal_count: int
    committed_amount: Decimal
    best_case_amount: Decimal
    pipeline_amount: Decimal
    weighted_amount: Decimal
    adjustment_amount: Decimal
    forecast_total_amount: Decimal
    items: list[dict[str, Any]] = Field(default_factory=list)
    category_totals: dict[str, Any] = Field(default_factory=dict)
    scenarios: dict[str, Any] = Field(default_factory=dict)
    data_quality_warnings: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime


class ForecastReport(BaseModel):
    period_start: date
    period_end: date
    as_of: datetime
    currency: str
    scope_type: str
    owner_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    team: Optional[str] = None
    commit_criteria_version: str
    inputs_hash: str
    categories: dict[str, dict[str, Any]]
    amounts: dict[str, str]
    adjustments: list[dict[str, Any]] = Field(default_factory=list)
    scenarios: dict[str, dict[str, Any]] = Field(default_factory=dict)
    deals: list[dict[str, Any]] = Field(default_factory=list)
    data_quality_warnings: list[dict[str, Any]] = Field(default_factory=list)
    actuals: dict[str, Any] = Field(default_factory=dict)
    product_fulfilment_risks: list[dict[str, Any]] = Field(default_factory=list)


class ForecastDrilldownRead(BaseModel):
    group_by: str
    period_start: date
    period_end: date
    groups: list[dict[str, Any]] = Field(default_factory=list)


class ForecastAccuracyRead(BaseModel):
    period_start: date
    period_end: date
    currency: str
    snapshots: list[dict[str, Any]] = Field(default_factory=list)
    actuals: dict[str, Any] = Field(default_factory=dict)


class ForecastScenarioRead(BaseModel):
    period_start: date
    period_end: date
    as_of: datetime
    currency: str
    scenarios: dict[str, dict[str, Any]] = Field(default_factory=dict)
    data_quality_warnings: list[dict[str, Any]] = Field(default_factory=list)
