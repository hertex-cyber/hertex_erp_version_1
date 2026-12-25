from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from pydantic import Field

from app.core.schemas import ORMModel


class CompanyBase(ORMModel):
    name: str = Field(min_length=1, max_length=200)
    industry: Optional[str] = None
    source: Optional[str] = None
    website: Optional[str] = None
    gstin: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: str = "India"
    annual_revenue: Decimal = Decimal("0")
    employee_count: Optional[int] = None
    owner_id: Optional[UUID] = None
    notes: Optional[str] = None


class CompanyCreate(CompanyBase):
    pass


class CompanyUpdate(ORMModel):
    name: Optional[str] = None
    industry: Optional[str] = None
    source: Optional[str] = None
    website: Optional[str] = None
    gstin: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    annual_revenue: Optional[Decimal] = None
    employee_count: Optional[int] = None
    owner_id: Optional[UUID] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None


class CompanyRead(ORMModel):
    id: UUID
    name: str
    industry: Optional[str] = None
    source: Optional[str] = None
    website: Optional[str] = None
    gstin: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: str
    annual_revenue: Decimal
    employee_count: Optional[int] = None
    owner_id: Optional[UUID] = None
    is_active: bool
    created_at: datetime


class ContactBase(ORMModel):
    company_id: Optional[UUID] = None
    first_name: str = Field(min_length=1, max_length=120)
    last_name: str = ""
    email: Optional[str] = None
    phone: Optional[str] = None
    title: Optional[str] = None
    whatsapp_opt_in: bool = False
    owner_id: Optional[UUID] = None
    notes: Optional[str] = None


class ContactCreate(ContactBase):
    pass


class ContactUpdate(ORMModel):
    company_id: Optional[UUID] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    title: Optional[str] = None
    whatsapp_opt_in: Optional[bool] = None
    is_primary: Optional[bool] = None
    owner_id: Optional[UUID] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None


class ContactRead(ORMModel):
    id: UUID
    company_id: Optional[UUID] = None
    first_name: str
    last_name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    title: Optional[str] = None
    whatsapp_opt_in: bool
    consent_captured_at: Optional[datetime] = None
    consent_source: Optional[str] = None
    is_primary: bool = False
    owner_id: Optional[UUID] = None
    dedupe_key: Optional[str] = None
    linked_customer_id: Optional[UUID] = None
    is_active: bool
    created_at: datetime
    company: Optional[CompanyRead] = None


class LeadBase(ORMModel):
    name: str = Field(min_length=1, max_length=200)
    company_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    source: str = "manual"
    status: str = "new"
    estimated_value: Decimal = Decimal("0")
    external_ref: Optional[str] = None
    utm_source: Optional[str] = None
    utm_medium: Optional[str] = None
    utm_campaign: Optional[str] = None
    owner_id: Optional[UUID] = None
    whatsapp_opt_in: bool = False
    notes: Optional[str] = None
    next_follow_up: Optional[date] = None


class LeadCreate(LeadBase):
    pass


class LeadUpdate(ORMModel):
    name: Optional[str] = None
    company_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    source: Optional[str] = None
    status: Optional[str] = None
    estimated_value: Optional[Decimal] = None
    external_ref: Optional[str] = None
    utm_source: Optional[str] = None
    utm_medium: Optional[str] = None
    utm_campaign: Optional[str] = None
    owner_id: Optional[UUID] = None
    whatsapp_opt_in: Optional[bool] = None
    notes: Optional[str] = None
    next_follow_up: Optional[date] = None
    territory_id: Optional[UUID] = None
    is_active: Optional[bool] = None


class LeadRead(ORMModel):
    id: UUID
    name: str
    company_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    source: str
    status: str
    score: int
    score_model_version: Optional[str] = None
    score_updated_at: Optional[datetime] = None
    score_grade: Optional[str] = None
    score_trend: Optional[str] = None
    score_features: dict[str, Any] = Field(default_factory=dict)
    engagement_count: int
    last_activity_at: Optional[datetime] = None
    dedupe_key: Optional[str] = None
    external_ref: Optional[str] = None
    utm_source: Optional[str] = None
    utm_medium: Optional[str] = None
    utm_campaign: Optional[str] = None
    converted_deal_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    lost_reason: Optional[str] = None
    notes: Optional[str] = None
    estimated_value: Decimal
    owner_id: Optional[UUID] = None
    whatsapp_opt_in: bool
    consent_captured_at: Optional[datetime] = None
    consent_source: Optional[str] = None
    next_follow_up: Optional[date] = None
    routing_pool_id: Optional[UUID] = None
    assignment_sla_due_at: Optional[datetime] = None
    first_response_due_at: Optional[datetime] = None
    first_responded_at: Optional[datetime] = None
    is_active: bool
    created_at: datetime


class DealBase(ORMModel):
    name: str = Field(min_length=1, max_length=200)
    company_id: Optional[UUID] = None
    contact_id: Optional[UUID] = None
    lead_id: Optional[UUID] = None
    stage: str = "qualification"
    stage_id: Optional[UUID] = None
    amount: Decimal = Decimal("0")
    probability: int = Field(default=20, ge=0, le=100)
    expected_close_date: Optional[date] = None
    next_step: Optional[str] = None
    next_step_due: Optional[date] = None
    owner_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    notes: Optional[str] = None


class DealCreate(DealBase):
    pass


class DealUpdate(ORMModel):
    name: Optional[str] = None
    company_id: Optional[UUID] = None
    contact_id: Optional[UUID] = None
    lead_id: Optional[UUID] = None
    stage: Optional[str] = None
    stage_id: Optional[UUID] = None
    amount: Optional[Decimal] = None
    probability: Optional[int] = Field(default=None, ge=0, le=100)
    expected_close_date: Optional[date] = None
    next_step: Optional[str] = None
    next_step_due: Optional[date] = None
    owner_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None


class DealRead(ORMModel):
    id: UUID
    name: str
    company_id: Optional[UUID] = None
    contact_id: Optional[UUID] = None
    lead_id: Optional[UUID] = None
    stage: str
    stage_id: Optional[UUID] = None
    amount: Decimal
    probability: int
    weighted_amount: Decimal
    expected_close_date: Optional[date] = None
    next_step: Optional[str] = None
    next_step_due: Optional[date] = None
    owner_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    linked_customer_id: Optional[UUID] = None
    handoff_status: str = "pending"
    handoff_at: Optional[datetime] = None
    handoff_error: Optional[str] = None
    won_at: Optional[datetime] = None
    lost_at: Optional[datetime] = None
    lost_reason: Optional[str] = None
    is_active: bool
    created_at: datetime


class ActivityBase(ORMModel):
    activity_type: str = "task"
    subject: str = Field(min_length=1, max_length=255)
    notes: Optional[str] = None
    related_entity: Optional[str] = None
    related_id: Optional[UUID] = None
    due_at: Optional[datetime] = None
    completed: bool = False
    outcome: Optional[str] = None
    owner_id: Optional[UUID] = None


class ActivityCreate(ActivityBase):
    pass


class ActivityUpdate(ORMModel):
    activity_type: Optional[str] = None
    subject: Optional[str] = None
    notes: Optional[str] = None
    related_entity: Optional[str] = None
    related_id: Optional[UUID] = None
    due_at: Optional[datetime] = None
    completed: Optional[bool] = None
    outcome: Optional[str] = None
    status: Optional[str] = None
    owner_id: Optional[UUID] = None
    is_active: Optional[bool] = None


class ActivityRead(ORMModel):
    id: UUID
    activity_type: str
    subject: str
    notes: Optional[str] = None
    related_entity: Optional[str] = None
    related_id: Optional[UUID] = None
    due_at: Optional[datetime] = None
    completed: bool
    status: str = "planned"
    outcome: Optional[str] = None
    completed_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    reminder_sent_at: Optional[datetime] = None
    owner_id: Optional[UUID] = None
    created_at: datetime


class StageBase(ORMModel):
    name: str = Field(min_length=1, max_length=80)
    code: str = Field(min_length=1, max_length=60)
    sequence: int = Field(ge=0)
    probability_default: int = Field(ge=0, le=100, default=20)
    is_won: bool = False
    is_lost: bool = False


class StageCreate(StageBase):
    pass


class StageUpdate(ORMModel):
    name: Optional[str] = None
    code: Optional[str] = None
    sequence: Optional[int] = Field(default=None, ge=0)
    probability_default: Optional[int] = Field(default=None, ge=0, le=100)
    is_won: Optional[bool] = None
    is_lost: Optional[bool] = None
    is_active: Optional[bool] = None


class StageRead(StageBase):
    id: UUID
    is_active: bool
    created_at: datetime


class StageReorderRequest(ORMModel):
    stage_ids: list[UUID] = Field(min_length=1)


class LeadSourceBase(ORMModel):
    name: str = Field(min_length=1, max_length=120)
    code: str = Field(min_length=1, max_length=60)
    channel: str = "manual"
    utm_pattern: Optional[str] = None


class LeadSourceCreate(LeadSourceBase):
    pass


class LeadSourceUpdate(ORMModel):
    name: Optional[str] = None
    code: Optional[str] = None
    channel: Optional[str] = None
    utm_pattern: Optional[str] = None
    is_active: Optional[bool] = None


class LeadSourceRead(LeadSourceBase):
    id: UUID
    is_active: bool
    created_at: datetime


class ConsentCaptureRequest(ORMModel):
    subject_type: str = Field(min_length=1, max_length=40)
    subject_id: UUID
    channel: str = Field(min_length=1, max_length=40)
    purpose: str = Field(default="marketing", min_length=1, max_length=40)
    status: str = Field(pattern="^(opted_in|opted_out|revoked|unknown)$")
    source: str = Field(min_length=1, max_length=120)
    policy_version: str = "2026-11"
    proof_ref: Optional[str] = None
    captured_at: Optional[datetime] = None


class ConsentRead(ORMModel):
    id: UUID
    subject_type: str
    subject_id: UUID
    channel: str
    purpose: str
    status: str
    source: str
    policy_version: str
    proof_ref: Optional[str] = None
    captured_at: datetime
    revoked_at: Optional[datetime] = None
    created_at: datetime


class ConsentStateRead(ORMModel):
    status: str
    channel: str
    purpose: str = "marketing"
    record: Optional[ConsentRead] = None


class ScoreFactRead(ORMModel):
    id: UUID
    lead_id: UUID
    model_version: str
    score: int
    grade: str
    trend: str
    features: dict[str, Any]
    source_event_id: str
    computed_at: datetime


class ScoreExplanation(ORMModel):
    lead_id: UUID
    score: int
    grade: Optional[str] = None
    trend: Optional[str] = None
    model_version: Optional[str] = None
    top_features: list[dict[str, Any]] = Field(default_factory=list)
    facts: list[ScoreFactRead] = Field(default_factory=list)


class EngagementCreate(ORMModel):
    channel: str = Field(min_length=1, max_length=40)
    direction: str = "inbound"
    occurred_at: Optional[datetime] = None
    lead_id: Optional[UUID] = None
    contact_id: Optional[UUID] = None
    deal_id: Optional[UUID] = None
    external_ref: Optional[str] = None
    summary: Optional[str] = None
    payload: dict[str, Any] = Field(default_factory=dict)


class EngagementRead(ORMModel):
    id: UUID
    channel: str
    direction: str
    occurred_at: datetime
    lead_id: Optional[UUID] = None
    contact_id: Optional[UUID] = None
    deal_id: Optional[UUID] = None
    external_ref: Optional[str] = None
    summary: Optional[str] = None
    payload: dict[str, Any]
    created_at: datetime


class LeadConvertRequest(ORMModel):
    deal_name: Optional[str] = None
    stage: Optional[str] = "qualification"
    stage_id: Optional[UUID] = None
    amount: Optional[Decimal] = None
    expected_close_date: Optional[date] = None
    create_contact: bool = True


class LeadConvertResult(ORMModel):
    lead_id: UUID
    deal_id: UUID
    company_id: Optional[UUID] = None
    contact_id: Optional[UUID] = None
    customer_id: Optional[UUID] = None
    events: list[str]


class DealStageRequest(ORMModel):
    stage: Optional[str] = None
    stage_id: Optional[UUID] = None
    reason: Optional[str] = None
    next_step: Optional[str] = None
    next_step_due: Optional[date] = None
    expected_close_date: Optional[date] = None
    probability: Optional[int] = Field(default=None, ge=0, le=100)


class LeadMergeRequest(ORMModel):
    duplicate_id: UUID


class CallBase(ORMModel):
    lead_id: Optional[UUID] = None
    contact_id: Optional[UUID] = None
    deal_id: Optional[UUID] = None
    provider: str = "manual"
    external_call_id: Optional[str] = None
    direction: str = "outbound"
    status: str = "scheduled"
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    duration_seconds: Optional[int] = None
    recording_ref: Optional[str] = None
    consent_record_id: Optional[UUID] = None
    owner_id: Optional[UUID] = None
    notes: Optional[str] = None


class CallCreate(CallBase):
    pass


class CallUpdate(ORMModel):
    status: Optional[str] = None
    ended_at: Optional[datetime] = None
    duration_seconds: Optional[int] = None
    recording_ref: Optional[str] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None


class CallRead(CallBase):
    id: UUID
    is_active: bool
    created_at: datetime


class TranscriptCreate(ORMModel):
    sequence: int = Field(ge=0, default=0)
    speaker: str = "unknown"
    text: str = Field(min_length=1)
    started_at: Optional[datetime] = None
    confidence: Optional[Decimal] = None


class TranscriptRead(ORMModel):
    id: UUID
    call_id: UUID
    sequence: int
    speaker: str
    text: str
    started_at: Optional[datetime] = None
    confidence: Optional[Decimal] = None
    created_at: datetime


class CallAssessmentRead(ORMModel):
    id: UUID
    call_id: UUID
    rubric_version: str
    score: int
    signals: dict[str, Any]
    summary: str
    next_best_action: str
    status: str
    reviewer_id: Optional[UUID] = None
    reviewed_at: Optional[datetime] = None
    created_at: datetime


class AssessmentApproveRequest(ORMModel):
    status: str = Field(pattern="^(approved|rejected)$")


class SocialAccountBase(ORMModel):
    channel: str = Field(min_length=1, max_length=40)
    external_account_id: str = Field(min_length=1, max_length=160)
    display_name: Optional[str] = None
    token_ref: Optional[str] = None


class SocialAccountCreate(SocialAccountBase):
    pass


class SocialAccountUpdate(ORMModel):
    display_name: Optional[str] = None
    token_ref: Optional[str] = None
    last_sync_at: Optional[datetime] = None
    is_active: Optional[bool] = None


class SocialAccountRead(SocialAccountBase):
    id: UUID
    last_sync_at: Optional[datetime] = None
    token_expires_at: Optional[datetime] = None
    connected: bool = False
    is_active: bool
    created_at: datetime


class SocialMessageRead(ORMModel):
    id: UUID
    account_id: UUID
    external_message_id: str
    direction: str
    author_external_id: Optional[str] = None
    contact_id: Optional[UUID] = None
    body: Optional[str] = None
    posted_at: datetime
    payload: dict[str, Any]
    created_at: datetime


class SocialPostBase(ORMModel):
    account_id: UUID
    body: str = Field(min_length=1)
    media_refs: list[str] = Field(default_factory=list)
    scheduled_at: Optional[datetime] = None
    campaign_id: Optional[UUID] = None


class SocialPostCreate(SocialPostBase):
    pass


class SocialPostUpdate(ORMModel):
    body: Optional[str] = None
    media_refs: Optional[list[str]] = None
    scheduled_at: Optional[datetime] = None
    status: Optional[str] = None
    is_active: Optional[bool] = None


class SocialPostRead(SocialPostBase):
    id: UUID
    status: str
    external_post_id: Optional[str] = None
    approved_by_id: Optional[UUID] = None
    published_at: Optional[datetime] = None
    metrics: dict[str, Any]
    is_active: bool
    created_at: datetime


class InboxAssignmentRead(ORMModel):
    id: UUID
    conversation_key: str
    channel: str
    external_ref: Optional[str] = None
    lead_id: Optional[UUID] = None
    contact_id: Optional[UUID] = None
    assignee_id: Optional[UUID] = None
    status: str
    sla_due_at: Optional[datetime] = None
    closed_at: Optional[datetime] = None
    created_at: datetime


class InboxAssignRequest(ORMModel):
    assignee_id: Optional[UUID] = None
    status: str = "open"
    sla_minutes: int = Field(default=60, ge=1, le=10080)


class InboxSyncRequest(ORMModel):
    cursors: dict[str, str] = Field(default_factory=dict)


class InboxReplyRequest(ORMModel):
    body: str = Field(min_length=1, max_length=2000)
    channel: str = "whatsapp"
    to: str = Field(min_length=1)
    account_id: Optional[UUID] = None
    conversation_key: Optional[str] = Field(default=None, max_length=255)
    template: Optional[str] = None


class PipelineReport(ORMModel):
    total: int
    weighted_amount: Decimal
    stages: list[dict[str, Any]]
    owners: list[dict[str, Any]]


class OutboxEventRead(ORMModel):
    id: UUID
    event_type: str
    entity_type: str
    entity_id: Optional[UUID] = None
    payload: dict[str, Any]
    status: str
    attempts: int
    correlation_id: Optional[str] = None
    dispatched_at: Optional[datetime] = None
    created_at: datetime


class TerritoryBase(ORMModel):
    name: str = Field(min_length=1, max_length=160)
    code: str = Field(min_length=1, max_length=60)
    description: Optional[str] = None
    parent_id: Optional[UUID] = None
    criteria: dict[str, Any] = Field(default_factory=dict)
    owner_id: Optional[UUID] = None
    priority: int = 0


class TerritoryCreate(TerritoryBase):
    pass


class TerritoryUpdate(ORMModel):
    name: Optional[str] = None
    code: Optional[str] = None
    description: Optional[str] = None
    parent_id: Optional[UUID] = None
    criteria: Optional[dict[str, Any]] = None
    owner_id: Optional[UUID] = None
    priority: Optional[int] = None
    is_active: Optional[bool] = None


class TerritoryRead(TerritoryBase):
    id: UUID
    is_active: bool
    created_at: datetime


class QuotaBase(ORMModel):
    name: str = Field(min_length=1, max_length=160)
    territory_id: Optional[UUID] = None
    owner_id: Optional[UUID] = None
    period_start: date
    period_end: date
    target_amount: Decimal = Decimal("0")
    target_count: int = 0
    currency: str = "INR"
    notes: Optional[str] = None


class QuotaCreate(QuotaBase):
    pass


class QuotaUpdate(ORMModel):
    name: Optional[str] = None
    territory_id: Optional[UUID] = None
    owner_id: Optional[UUID] = None
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    target_amount: Optional[Decimal] = None
    target_count: Optional[int] = None
    currency: Optional[str] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None


class QuotaRead(QuotaBase):
    id: UUID
    is_active: bool
    created_at: datetime


class CommissionRuleBase(ORMModel):
    name: str = Field(min_length=1, max_length=160)
    territory_id: Optional[UUID] = None
    owner_id: Optional[UUID] = None
    rate_pct: Decimal = Decimal("0")
    flat_amount: Decimal = Decimal("0")
    min_amount: Decimal = Decimal("0")
    effective_from: Optional[date] = None
    effective_to: Optional[date] = None
    notes: Optional[str] = None


class CommissionRuleCreate(CommissionRuleBase):
    pass


class CommissionRuleUpdate(ORMModel):
    name: Optional[str] = None
    territory_id: Optional[UUID] = None
    owner_id: Optional[UUID] = None
    rate_pct: Optional[Decimal] = None
    flat_amount: Optional[Decimal] = None
    min_amount: Optional[Decimal] = None
    effective_from: Optional[date] = None
    effective_to: Optional[date] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None


class CommissionRuleRead(CommissionRuleBase):
    id: UUID
    is_active: bool
    created_at: datetime


class CommissionRead(ORMModel):
    id: UUID
    deal_id: Optional[UUID] = None
    owner_id: Optional[UUID] = None
    rule_id: Optional[UUID] = None
    plan_version_id: Optional[UUID] = None
    commission_event_id: Optional[UUID] = None
    parent_commission_id: Optional[UUID] = None
    payout_batch_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    basis_amount: Decimal
    rate_pct: Decimal
    commission_amount: Decimal
    status: str
    event_type: str = "deal_won"
    event_date: Optional[date] = None
    basis_type: str = "booked"
    currency: str = "INR"
    split_pct: Decimal = Decimal("100")
    approved_by_id: Optional[UUID] = None
    approved_at: Optional[datetime] = None
    paid_at: Optional[datetime] = None
    reversed_at: Optional[datetime] = None
    reversal_reason: Optional[str] = None
    idempotency_key: str
    created_at: datetime


class CommissionApproveRequest(ORMModel):
    status: str = Field(
        pattern="^(calculated|pending|approved|payable|paid|reversed)$"
    )
    reason: Optional[str] = None


class DealHandoffRequest(ORMModel):
    idempotency_key: Optional[str] = None
    create_order: bool = False
    lines: list[dict[str, Any]] = Field(default_factory=list)
    notes: Optional[str] = None


class DealHandoffRead(ORMModel):
    id: UUID
    deal_id: UUID
    idempotency_key: str
    customer_id: Optional[UUID] = None
    sales_order_id: Optional[UUID] = None
    status: str
    mapping: dict[str, Any]
    error: Optional[str] = None
    attempts: int
    completed_at: Optional[datetime] = None
    created_at: datetime


class DealReopenRequest(ORMModel):
    stage: Optional[str] = None
    stage_id: Optional[UUID] = None
    reason: Optional[str] = None


class ActivityActionRequest(ORMModel):
    outcome: Optional[str] = None
    notes: Optional[str] = None
    next_follow_up: Optional[date] = None


class EmailSendRequest(ORMModel):
    subject: str = Field(min_length=1, max_length=255)
    body: str = Field(min_length=1)
    lead_id: Optional[UUID] = None
    contact_id: Optional[UUID] = None
    deal_id: Optional[UUID] = None
    to: Optional[str] = None
    link_url: Optional[str] = None


class EmailSendResponse(ORMModel):
    tracking_id: str
    pixel_url: str
    click_url: Optional[str] = None
    unsubscribe_url: str
    engagement_id: Optional[UUID] = None


class EmailEventRead(ORMModel):
    id: UUID
    tracking_id: str
    event_type: str
    lead_id: Optional[UUID] = None
    contact_id: Optional[UUID] = None
    deal_id: Optional[UUID] = None
    url: Optional[str] = None
    occurred_at: datetime
    created_at: datetime


class JourneyBase(ORMModel):
    name: str = Field(min_length=1, max_length=160)
    description: Optional[str] = None
    trigger_event: str = Field(min_length=1, max_length=80)
    status: str = "draft"
    conditions: dict[str, Any] = Field(default_factory=dict)
    steps: list[Any] = Field(default_factory=list)
    reentry: bool = False
    goal: dict[str, Any] = Field(default_factory=dict)
    exit_conditions: dict[str, Any] = Field(default_factory=dict)
    quiet_hours: dict[str, Any] = Field(default_factory=dict)
    channel_rules: dict[str, Any] = Field(default_factory=dict)


class JourneyCreate(JourneyBase):
    pass


class JourneyUpdate(ORMModel):
    name: Optional[str] = None
    description: Optional[str] = None
    trigger_event: Optional[str] = None
    status: Optional[str] = None
    conditions: Optional[dict[str, Any]] = None
    steps: Optional[list[Any]] = None
    reentry: Optional[bool] = None
    goal: Optional[dict[str, Any]] = None
    exit_conditions: Optional[dict[str, Any]] = None
    quiet_hours: Optional[dict[str, Any]] = None
    channel_rules: Optional[dict[str, Any]] = None
    is_active: Optional[bool] = None


class JourneyRead(JourneyBase):
    id: UUID
    version: int
    published_version: Optional[int] = None
    published_at: Optional[datetime] = None
    is_active: bool
    created_at: datetime


class JourneyEnrollmentRead(ORMModel):
    id: UUID
    journey_id: UUID
    lead_id: Optional[UUID] = None
    contact_id: Optional[UUID] = None
    deal_id: Optional[UUID] = None
    customer_id: Optional[UUID] = None
    status: str
    current_step: int
    journey_version: int = 1
    enrolled_at: datetime
    next_run_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    exit_reason: Optional[str] = None
    error: Optional[str] = None
    created_at: datetime


class JourneyVersionRead(ORMModel):
    id: UUID
    journey_id: UUID
    version: int
    name: str
    description: Optional[str] = None
    trigger_event: str
    conditions: dict[str, Any] = Field(default_factory=dict)
    steps: list[Any] = Field(default_factory=list)
    goal: dict[str, Any] = Field(default_factory=dict)
    exit_conditions: dict[str, Any] = Field(default_factory=dict)
    quiet_hours: dict[str, Any] = Field(default_factory=dict)
    channel_rules: dict[str, Any] = Field(default_factory=dict)
    published_by_id: Optional[UUID] = None
    published_at: datetime
    created_at: datetime


class JourneyStepExecutionRead(ORMModel):
    id: UUID
    journey_id: UUID
    enrollment_id: UUID
    step_index: int
    action_key: str
    action: str
    status: str
    attempt_count: int
    max_attempts: int
    next_attempt_at: Optional[datetime] = None
    locked_at: Optional[datetime] = None
    lock_owner: Optional[str] = None
    idempotency_key: str
    payload: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    last_error: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    dead_lettered_at: Optional[datetime] = None
    replay_count: int = 0
    created_at: datetime


class JourneyValidationResponse(ORMModel):
    valid: bool
    errors: list[str] = Field(default_factory=list)


class JourneyEnrollRequest(ORMModel):
    lead_id: Optional[UUID] = None
    contact_id: Optional[UUID] = None
    deal_id: Optional[UUID] = None
    customer_id: Optional[UUID] = None


class TaskReminderProcessResponse(ORMModel):
    reminders_sent: int
    escalated: int


class ContactMergeRequest(ORMModel):
    duplicate_id: UUID


class AttributionRow(ORMModel):
    source: str
    leads: int
    converted: int
    won_deals: int
    won_amount: Decimal
    conversion_rate: float


class AttributionReport(ORMModel):
    by_source: list[dict[str, Any]]
    by_campaign: list[dict[str, Any]]
    total_leads: int
    total_won_amount: Decimal


class FunnelReport(ORMModel):
    leads_total: int
    leads_contacted: int
    leads_qualified: int
    leads_converted: int
    leads_lost: int
    deals_total: int
    deals_open: int
    deals_won: int
    deals_lost: int
    lead_to_deal_rate: float
    deal_win_rate: float
    avg_sales_cycle_days: float
    win_loss_reasons: list[dict[str, Any]]
    activity_volume: list[dict[str, Any]]


class QuotaAttainmentRow(ORMModel):
    quota_id: UUID
    name: str
    owner_id: Optional[UUID] = None
    territory_id: Optional[UUID] = None
    period_start: date
    period_end: date
    target_amount: Decimal
    target_count: int
    achieved_amount: Decimal
    achieved_count: int
    attainment_pct: float


class QuotaAttainmentReport(ORMModel):
    quotas: list[QuotaAttainmentRow]


class CommissionReport(ORMModel):
    total_pending: Decimal
    total_approved: Decimal
    total_paid: Decimal
    total_reversed: Decimal
    by_owner: list[dict[str, Any]]


class ActivityWorkQueue(ORMModel):
    overdue: list[ActivityRead] = Field(default_factory=list)
    due_today: list[ActivityRead] = Field(default_factory=list)
    overdue_count: int = 0
    due_today_count: int = 0
    items: list[ActivityRead] = Field(default_factory=list)


class LeadIntakeRequest(ORMModel):
    version: str = "1.0"
    provider: str = "manual"
    source: Optional[str] = None
    channel: Optional[str] = None
    external_event_id: Optional[str] = None
    external_lead_id: Optional[str] = None
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    company_name: Optional[str] = None
    estimated_value: Decimal = Decimal("0")
    owner_id: Optional[UUID] = None
    whatsapp_opt_in: bool = False
    consent_status: Optional[str] = None
    consent_purpose: str = "marketing"
    consent_source: Optional[str] = None
    consent_proof_ref: Optional[str] = None
    policy_version: str = "2026-11"
    utm_source: Optional[str] = None
    utm_medium: Optional[str] = None
    utm_campaign: Optional[str] = None
    utm_term: Optional[str] = None
    utm_content: Optional[str] = None
    campaign_ref: Optional[str] = None
    adset_ref: Optional[str] = None
    ad_ref: Optional[str] = None
    creative_ref: Optional[str] = None
    click_id: Optional[str] = None
    landing_page: Optional[str] = None
    notes: Optional[str] = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    occurred_at: Optional[datetime] = None
    honeypot: Optional[str] = None


class LeadIntakeResult(ORMModel):
    lead: LeadRead
    created: bool
    duplicate: bool
    matched_by: Optional[str] = None
    intake_event_id: UUID
    touchpoint_id: Optional[UUID] = None


class LeadTouchpointRead(ORMModel):
    id: UUID
    lead_id: UUID
    contact_id: Optional[UUID] = None
    channel: str
    source: str
    medium: Optional[str] = None
    campaign: Optional[str] = None
    term: Optional[str] = None
    content: Optional[str] = None
    campaign_ref: Optional[str] = None
    adset_ref: Optional[str] = None
    ad_ref: Optional[str] = None
    creative_ref: Optional[str] = None
    click_id: Optional[str] = None
    landing_page: Optional[str] = None
    external_ref: Optional[str] = None
    first_touch: bool
    occurred_at: datetime
    created_at: datetime


class LeadIntakeEventRead(ORMModel):
    id: UUID
    request_version: str
    provider: str
    source: str
    channel: Optional[str] = None
    external_event_id: Optional[str] = None
    idempotency_key: str
    status: str
    lead_id: Optional[UUID] = None
    matched_by: Optional[str] = None
    normalized: dict[str, Any]
    error: Optional[str] = None
    correlation_id: Optional[str] = None
    occurred_at: datetime
    created_at: datetime


class IntakeFormCreate(ORMModel):
    name: str = Field(min_length=1, max_length=160)
    token: Optional[str] = Field(default=None, min_length=8, max_length=120)
    source: str = Field(default="website", min_length=1, max_length=60)
    default_owner_id: Optional[UUID] = None
    default_territory_id: Optional[UUID] = None
    settings: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True


class IntakeFormUpdate(ORMModel):
    name: Optional[str] = None
    source: Optional[str] = None
    default_owner_id: Optional[UUID] = None
    default_territory_id: Optional[UUID] = None
    settings: Optional[dict[str, Any]] = None
    is_active: Optional[bool] = None


class IntakeFormRead(ORMModel):
    id: UUID
    name: str
    token: str
    source: str
    default_owner_id: Optional[UUID] = None
    default_territory_id: Optional[UUID] = None
    settings: dict[str, Any]
    is_active: bool
    created_at: datetime


class PublicLeadFormRequest(LeadIntakeRequest):
    form_token: Optional[str] = None


class LeadImportPreviewRequest(ORMModel):
    filename: Optional[str] = None
    rows: list[dict[str, Any]] = Field(min_length=1, max_length=5000)
    idempotency_key: Optional[str] = None


class LeadImportPreviewRow(ORMModel):
    row_number: int
    status: str
    normalized: dict[str, Any] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    duplicate_lead_id: Optional[UUID] = None
    duplicate_contact_id: Optional[UUID] = None
    duplicate_entity: Optional[str] = None
    duplicate_reason: Optional[str] = None


class LeadImportPreviewResponse(ORMModel):
    batch_id: UUID
    status: str
    row_count: int
    valid_count: int
    duplicate_count: int
    invalid_count: int
    rows: list[LeadImportPreviewRow]


class LeadImportCommitRequest(ORMModel):
    batch_id: UUID


class LeadImportCommitResponse(ORMModel):
    batch_id: UUID
    status: str
    committed_count: int


class ContactImportRequest(ORMModel):
    filename: Optional[str] = None
    rows: list[dict[str, Any]] = Field(min_length=1, max_length=5000)


class ContactImportRow(ORMModel):
    row_number: int
    status: str
    normalized: dict[str, Any] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    duplicate_contact_id: Optional[UUID] = None
    duplicate_lead_id: Optional[UUID] = None
    duplicate_entity: Optional[str] = None
    duplicate_reason: Optional[str] = None


class ContactImportPreviewResponse(ORMModel):
    row_count: int
    valid_count: int
    duplicate_count: int
    invalid_count: int
    rows: list[ContactImportRow]


class ContactImportResponse(ORMModel):
    row_count: int
    created_count: int
    duplicate_count: int
    invalid_count: int
    rows: list[ContactImportRow]


class RoutingPoolBase(ORMModel):
    name: str = Field(min_length=1, max_length=160)
    code: str = Field(min_length=1, max_length=80)
    description: Optional[str] = None
    strategy: str = Field(default="round_robin", pattern="^(round_robin|least_loaded|manual)$")
    territory_id: Optional[UUID] = None
    criteria: dict[str, Any] = Field(default_factory=dict)
    priority: int = 0
    sla_minutes: int = Field(default=60, ge=1, le=10080)
    first_response_minutes: int = Field(default=30, ge=1, le=10080)
    unassigned_escalation_minutes: int = Field(default=30, ge=1, le=10080)
    fallback_user_id: Optional[UUID] = None


class RoutingPoolCreate(RoutingPoolBase):
    pass


class RoutingPoolUpdate(ORMModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    description: Optional[str] = None
    strategy: Optional[str] = Field(default=None, pattern="^(round_robin|least_loaded|manual)$")
    territory_id: Optional[UUID] = None
    criteria: Optional[dict[str, Any]] = None
    priority: Optional[int] = None
    sla_minutes: Optional[int] = Field(default=None, ge=1, le=10080)
    first_response_minutes: Optional[int] = Field(default=None, ge=1, le=10080)
    unassigned_escalation_minutes: Optional[int] = Field(default=None, ge=1, le=10080)
    fallback_user_id: Optional[UUID] = None
    is_active: Optional[bool] = None


class RoutingPoolRead(RoutingPoolBase):
    id: UUID
    cursor: int
    is_active: bool
    created_at: datetime


class RoutingPoolMemberCreate(ORMModel):
    user_id: UUID
    is_available: bool = True
    capacity: int = Field(default=20, ge=1, le=10000)
    weight: int = Field(default=1, ge=1, le=100)
    skills: list[str] = Field(default_factory=list)


class RoutingPoolMemberUpdate(ORMModel):
    is_available: Optional[bool] = None
    capacity: Optional[int] = Field(default=None, ge=1, le=10000)
    weight: Optional[int] = Field(default=None, ge=1, le=100)
    skills: Optional[list[str]] = None
    is_active: Optional[bool] = None


class RoutingPoolMemberRead(ORMModel):
    id: UUID
    pool_id: UUID
    user_id: UUID
    is_available: bool
    capacity: int
    weight: int
    skills: list[str] = Field(default_factory=list)
    last_assigned_at: Optional[datetime] = None
    is_active: bool


class LeadAssignmentRequest(ORMModel):
    owner_id: UUID
    pool_id: Optional[UUID] = None
    reason: Optional[str] = None


class LeadAssignmentHistoryRead(ORMModel):
    id: UUID
    lead_id: UUID
    pool_id: Optional[UUID] = None
    from_owner_id: Optional[UUID] = None
    to_owner_id: Optional[UUID] = None
    assigned_by_id: Optional[UUID] = None
    action: str
    strategy: Optional[str] = None
    reason: Optional[str] = None
    created_at: datetime


class LeadAssignmentResult(ORMModel):
    lead_id: UUID
    owner_id: Optional[UUID] = None
    routing_pool_id: Optional[UUID] = None
    assignment_sla_due_at: Optional[datetime] = None
    first_response_due_at: Optional[datetime] = None
    action: str


class RoutingSimulationRequest(ORMModel):
    lead_id: Optional[UUID] = None
    pool_id: Optional[UUID] = None
    source: Optional[str] = None
    utm_source: Optional[str] = None
    utm_medium: Optional[str] = None
    utm_campaign: Optional[str] = None
    company_name: Optional[str] = None
    estimated_value: Decimal = Decimal("0")


class RoutingSimulationResponse(ORMModel):
    pool_id: Optional[UUID] = None
    pool_name: Optional[str] = None
    strategy: Optional[str] = None
    member_id: Optional[UUID] = None
    eligible_member_ids: list[UUID] = Field(default_factory=list)
    reason: str


class UnassignedLeadRead(ORMModel):
    id: UUID
    name: str
    source: str
    status: str
    routing_pool_id: Optional[UUID] = None
    assignment_sla_due_at: Optional[datetime] = None
    created_at: datetime


class WorkloadMemberRead(ORMModel):
    user_id: UUID
    pool_ids: list[UUID] = Field(default_factory=list)
    open_leads: int
    capacity: int
    is_available: bool
    last_assigned_at: Optional[datetime] = None


class RoutingWorkloadResponse(ORMModel):
    members: list[WorkloadMemberRead]
    unassigned_count: int
    unassigned_overdue_count: int
    first_response_overdue_count: int


class SLAProcessResponse(ORMModel):
    first_response_escalated: int
    unassigned_escalated: int


class FirstResponseResult(ORMModel):
    lead_id: UUID
    first_responded_at: datetime
    first_response_due_at: Optional[datetime] = None
