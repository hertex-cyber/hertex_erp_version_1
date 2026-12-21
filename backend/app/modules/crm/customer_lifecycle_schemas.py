"""Schemas for Customer 360 and lifecycle management."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.schemas import ORMModel


class Customer360Customer(BaseModel):
    id: UUID
    code: str
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    gstin: Optional[str] = None
    billing_address: Optional[str] = None
    shipping_address: Optional[str] = None
    credit_limit: Optional[Decimal] = None
    payment_terms: str
    is_active: bool
    created_at: datetime


class Customer360Read(BaseModel):
    customer: Customer360Customer
    masked_fields: list[str] = Field(default_factory=list)
    identity: dict[str, Any] = Field(default_factory=dict)
    crm: dict[str, Any] = Field(default_factory=dict)
    sales: dict[str, Any] = Field(default_factory=dict)
    finance: dict[str, Any] = Field(default_factory=dict)
    support: dict[str, Any] = Field(default_factory=dict)
    projects: dict[str, Any] = Field(default_factory=dict)
    lifecycle: dict[str, Any] = Field(default_factory=dict)
    onboarding: list[dict[str, Any]] = Field(default_factory=list)
    health: dict[str, Any] = Field(default_factory=dict)
    risk_signals: list[dict[str, Any]] = Field(default_factory=list)
    opportunities: list[dict[str, Any]] = Field(default_factory=list)
    outcomes: list[dict[str, Any]] = Field(default_factory=list)


class CustomerMergeRequest(BaseModel):
    primary_id: UUID
    duplicate_id: UUID


class CustomerMergeRead(BaseModel):
    customer: Customer360Customer
    merged_duplicate_id: UUID
    reassigned: dict[str, int] = Field(default_factory=dict)


class CustomerLinkRequest(BaseModel):
    company_ids: list[UUID] = Field(default_factory=list)
    contact_ids: list[UUID] = Field(default_factory=list)
    deal_ids: list[UUID] = Field(default_factory=list)


class CustomerLinkRead(BaseModel):
    customer_id: UUID
    linked: dict[str, list[UUID]] = Field(default_factory=dict)


class DuplicateCustomerGroup(BaseModel):
    match_field: str
    match_value: str
    customers: list[Customer360Customer] = Field(default_factory=list)


class LifecycleStageCreate(ORMModel):
    code: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=120)
    description: Optional[str] = None
    sequence: int = 0
    is_terminal: bool = False
    allowed_transitions: list[str] = Field(default_factory=list)


class LifecycleStageUpdate(ORMModel):
    name: Optional[str] = None
    description: Optional[str] = None
    sequence: Optional[int] = None
    is_terminal: Optional[bool] = None
    allowed_transitions: Optional[list[str]] = None
    is_active: Optional[bool] = None


class LifecycleStageRead(ORMModel):
    id: UUID
    code: str
    name: str
    description: Optional[str] = None
    sequence: int
    is_terminal: bool
    allowed_transitions: list[str]
    is_active: bool
    created_at: datetime


class LifecycleTransitionRequest(BaseModel):
    stage_code: Optional[str] = None
    stage_id: Optional[UUID] = None
    reason_code: Optional[str] = None
    reason_notes: Optional[str] = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    trigger_journeys: bool = True


class LifecycleTransitionRead(ORMModel):
    id: UUID
    customer_id: UUID
    from_stage_code: Optional[str] = None
    to_stage_code: str
    to_stage_id: Optional[UUID] = None
    reason_code: Optional[str] = None
    reason_notes: Optional[str] = None
    source: str
    transitioned_by_id: Optional[UUID] = None
    transitioned_at: datetime
    metadata_json: dict[str, Any]


class LifecycleStateRead(ORMModel):
    customer_id: UUID
    current_stage_code: str
    current_stage_id: Optional[UUID] = None
    stage_since: datetime
    current_stage: Optional[LifecycleStageRead] = None


class OnboardingMilestoneCreate(ORMModel):
    name: str = Field(min_length=1, max_length=160)
    description: Optional[str] = None
    sequence: int = 0
    due_date: Optional[date] = None
    notes: Optional[str] = None


class OnboardingMilestoneUpdate(ORMModel):
    name: Optional[str] = None
    description: Optional[str] = None
    sequence: Optional[int] = None
    status: Optional[str] = None
    due_date: Optional[date] = None
    notes: Optional[str] = None


class OnboardingMilestoneRead(ORMModel):
    id: UUID
    plan_id: UUID
    name: str
    description: Optional[str] = None
    sequence: int
    status: str
    due_date: Optional[date] = None
    completed_at: Optional[datetime] = None
    completed_by_id: Optional[UUID] = None
    notes: Optional[str] = None


class OnboardingPlanCreate(ORMModel):
    name: str = Field(min_length=1, max_length=160)
    customer_success_owner_id: Optional[UUID] = None
    status: str = "draft"
    started_at: Optional[datetime] = None
    target_go_live_date: Optional[date] = None
    notes: Optional[str] = None
    milestones: list[OnboardingMilestoneCreate] = Field(default_factory=list)


class OnboardingPlanUpdate(ORMModel):
    name: Optional[str] = None
    customer_success_owner_id: Optional[UUID] = None
    status: Optional[str] = None
    started_at: Optional[datetime] = None
    target_go_live_date: Optional[date] = None
    completed_at: Optional[datetime] = None
    notes: Optional[str] = None


class OnboardingPlanRead(ORMModel):
    id: UUID
    customer_id: UUID
    name: str
    status: str
    customer_success_owner_id: Optional[UUID] = None
    started_at: Optional[datetime] = None
    target_go_live_date: Optional[date] = None
    completed_at: Optional[datetime] = None
    notes: Optional[str] = None
    milestones: list[OnboardingMilestoneRead] = Field(default_factory=list)
    created_at: datetime


class HealthRefreshRequest(BaseModel):
    as_of: Optional[datetime] = None


class HealthScoreRead(BaseModel):
    customer_id: UUID
    score: Decimal
    band: str
    model_version: str
    components: list[dict[str, Any]]
    inputs_hash: str
    calculated_at: datetime
    expires_at: datetime
    fresh: bool
    snapshot_id: Optional[UUID] = None


class OpportunityCreate(ORMModel):
    kind: str
    title: str = Field(min_length=1, max_length=200)
    amount: Decimal = Decimal("0")
    currency: str = "INR"
    due_date: Optional[date] = None
    owner_id: Optional[UUID] = None
    source_order_id: Optional[UUID] = None
    notes: Optional[str] = None


class OpportunityUpdate(ORMModel):
    title: Optional[str] = None
    status: Optional[str] = None
    amount: Optional[Decimal] = None
    currency: Optional[str] = None
    due_date: Optional[date] = None
    owner_id: Optional[UUID] = None
    notes: Optional[str] = None


class OpportunityRead(ORMModel):
    id: UUID
    customer_id: UUID
    kind: str
    title: str
    status: str
    amount: Decimal
    currency: str
    due_date: Optional[date] = None
    owner_id: Optional[UUID] = None
    source_order_id: Optional[UUID] = None
    closed_at: Optional[datetime] = None
    notes: Optional[str] = None
    created_at: datetime


class LifecycleOutcomeCreate(ORMModel):
    outcome: str
    reason_code: str = Field(min_length=1, max_length=80)
    reason_notes: Optional[str] = None
    effective_at: Optional[datetime] = None
    win_back_eligible: bool = True


class LifecycleOutcomeRead(ORMModel):
    id: UUID
    customer_id: UUID
    outcome: str
    reason_code: str
    reason_notes: Optional[str] = None
    effective_at: datetime
    recorded_by_id: Optional[UUID] = None
    win_back_eligible: bool
    created_at: datetime


class LifecycleJourneyTriggerRequest(BaseModel):
    trigger_event: str = Field(min_length=1, max_length=80)


class LifecycleJourneyTriggerRead(BaseModel):
    customer_id: UUID
    trigger_event: str
    enrollment_ids: list[UUID] = Field(default_factory=list)
