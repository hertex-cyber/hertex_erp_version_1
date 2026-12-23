from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import TenantBaseModel


class Stage(TenantBaseModel):
    __tablename__ = "crm_stages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_crm_stages_tenant_code"),
    )

    name: Mapped[str] = mapped_column(String(80), nullable=False)
    code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    sequence: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    probability_default: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    is_won: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_lost: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class LeadSource(TenantBaseModel):
    __tablename__ = "crm_lead_sources"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_crm_lead_sources_tenant_code"),
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(40), default="manual", nullable=False)
    utm_pattern: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)


class Territory(TenantBaseModel):
    __tablename__ = "crm_territories"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_crm_territories_tenant_code"),
    )

    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    parent_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_territories.id", ondelete="SET NULL"), nullable=True
    )
    criteria: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class Quota(TenantBaseModel):
    __tablename__ = "crm_quotas"

    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    territory_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_territories.id", ondelete="SET NULL"), nullable=True
    )
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    period_start: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    period_end: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    target_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    target_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class CommissionRule(TenantBaseModel):
    __tablename__ = "crm_commission_rules"

    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    territory_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_territories.id", ondelete="SET NULL"), nullable=True
    )
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    rate_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0, nullable=False)
    flat_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    min_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    effective_from: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    effective_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class Commission(TenantBaseModel):
    __tablename__ = "crm_commissions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_crm_commissions_tenant_idempotency"
        ),
    )

    deal_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_deals.id", ondelete="CASCADE"), nullable=True, index=True
    )
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    rule_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_commission_rules.id", ondelete="SET NULL"),
        nullable=True,
    )
    plan_version_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_commission_plan_versions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    commission_event_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_commission_events.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    parent_commission_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_commissions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    payout_batch_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("crm_commission_payout_batches.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(
        String(40), default="deal_won", server_default=text("'deal_won'"), nullable=False, index=True
    )
    event_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
    basis_type: Mapped[str] = mapped_column(
        String(30), default="booked", server_default=text("'booked'"), nullable=False
    )
    currency: Mapped[str] = mapped_column(
        String(10), default="INR", server_default=text("'INR'"), nullable=False, index=True
    )
    split_pct: Mapped[Decimal] = mapped_column(
        Numeric(7, 4), default=100, server_default=text("100"), nullable=False
    )
    territory_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_territories.id", ondelete="SET NULL"), nullable=True
    )
    basis_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    rate_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0, nullable=False)
    commission_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    reversed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    reversal_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)


class DealHandoff(TenantBaseModel):
    __tablename__ = "crm_deal_handoffs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "deal_id", name="uq_crm_deal_handoffs_tenant_deal"),
        UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_crm_deal_handoffs_tenant_idempotency"
        ),
    )

    deal_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_deals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    customer_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("customers.id", ondelete="SET NULL"), nullable=True
    )
    sales_order_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="pending", nullable=False, index=True)
    mapping: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class EmailEvent(TenantBaseModel):
    __tablename__ = "crm_email_events"

    tracking_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    lead_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    contact_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    deal_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_deals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class Journey(TenantBaseModel):
    __tablename__ = "crm_journeys"

    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    trigger_event: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False, index=True)
    conditions: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    steps: Mapped[list[Any]] = mapped_column(
        JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    reentry: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    version: Mapped[int] = mapped_column(
        Integer, default=1, server_default=text("1"), nullable=False
    )
    published_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    goal: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    exit_conditions: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    quiet_hours: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    channel_rules: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )


class JourneyVersion(TenantBaseModel):
    __tablename__ = "crm_journey_versions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "journey_id", "version", name="uq_crm_journey_versions_tenant_journey_version"
        ),
    )

    journey_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_journeys.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    trigger_event: Mapped[str] = mapped_column(String(80), nullable=False)
    conditions: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    steps: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    goal: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    exit_conditions: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    quiet_hours: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    channel_rules: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    published_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class JourneyEnrollment(TenantBaseModel):
    __tablename__ = "crm_journey_enrollments"

    journey_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_journeys.id", ondelete="CASCADE"), nullable=False, index=True
    )
    lead_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    contact_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_contacts.id", ondelete="SET NULL"), nullable=True
    )
    deal_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_deals.id", ondelete="SET NULL"), nullable=True
    )
    customer_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("customers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False, index=True)
    current_step: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    journey_version: Mapped[int] = mapped_column(
        Integer, default=1, server_default=text("1"), nullable=False
    )
    enrolled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    next_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    exit_reason: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class JourneyStepExecution(TenantBaseModel):
    __tablename__ = "crm_journey_step_executions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "enrollment_id",
            "step_index",
            "action_key",
            name="uq_crm_journey_executions_tenant_enrollment_step",
        ),
    )

    journey_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_journeys.id", ondelete="CASCADE"), nullable=False, index=True
    )
    enrollment_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_journey_enrollments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    step_index: Mapped[int] = mapped_column(Integer, nullable=False)
    action_key: Mapped[str] = mapped_column(String(120), nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    locked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    lock_owner: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    dead_lettered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    replay_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )


class Company(TenantBaseModel):
    __tablename__ = "crm_companies"

    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    industry: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    source: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    website: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    gstin: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    address: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    state: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    country: Mapped[str] = mapped_column(String(120), default="India")
    annual_revenue: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    parent_company_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_companies.id", ondelete="SET NULL"), nullable=True
    )
    employee_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    linked_customer_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("customers.id", ondelete="SET NULL"), nullable=True
    )
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    contacts: Mapped[list["Contact"]] = relationship(back_populates="company", lazy="selectin")


class Contact(TenantBaseModel):
    __tablename__ = "crm_contacts"

    company_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_companies.id", ondelete="SET NULL"), nullable=True
    )
    first_name: Mapped[str] = mapped_column(String(120), nullable=False)
    last_name: Mapped[str] = mapped_column(String(120), default="")
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True, index=True)
    title: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    whatsapp_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_captured_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    consent_source: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    wa_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, index=True)
    is_primary: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    linked_customer_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("customers.id", ondelete="SET NULL"), nullable=True
    )
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    dedupe_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    company: Mapped[Optional[Company]] = relationship(back_populates="contacts", lazy="selectin")


class Lead(TenantBaseModel):
    __tablename__ = "crm_leads"

    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    company_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(60), default="manual")
    status: Mapped[str] = mapped_column(String(40), default="new", index=True)
    score: Mapped[int] = mapped_column(Integer, default=0)
    estimated_value: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    whatsapp_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_captured_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    consent_source: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    score_model_version: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    score_updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    score_grade: Mapped[Optional[str]] = mapped_column(String(2), nullable=True)
    score_trend: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    score_features: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    engagement_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    last_activity_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    dedupe_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    external_ref: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    utm_source: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    utm_medium: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    utm_campaign: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    converted_deal_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_deals.id", ondelete="SET NULL"), nullable=True
    )
    territory_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_territories.id", ondelete="SET NULL"), nullable=True
    )
    lost_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    next_follow_up: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    routing_pool_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_routing_pools.id", ondelete="SET NULL"), nullable=True, index=True
    )
    assignment_sla_due_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    first_response_due_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    first_responded_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Deal(TenantBaseModel):
    __tablename__ = "crm_deals"

    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    company_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_companies.id", ondelete="SET NULL"), nullable=True
    )
    contact_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_contacts.id", ondelete="SET NULL"), nullable=True
    )
    lead_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_leads.id", ondelete="SET NULL"), nullable=True
    )
    stage: Mapped[str] = mapped_column(String(40), default="qualification", index=True)
    stage_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_stages.id", ondelete="SET NULL"), nullable=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    probability: Mapped[int] = mapped_column(Integer, default=20)
    weighted_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=0, server_default=text("0")
    )
    expected_close_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    next_step: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    next_step_due: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    won_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    lost_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    lost_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    won_event_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    territory_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_territories.id", ondelete="SET NULL"), nullable=True
    )
    linked_customer_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("customers.id", ondelete="SET NULL"), nullable=True
    )
    handoff_status: Mapped[str] = mapped_column(
        String(20), default="pending", server_default=text("'pending'"), nullable=False
    )
    handoff_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    handoff_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class Activity(TenantBaseModel):
    __tablename__ = "crm_activities"

    activity_type: Mapped[str] = mapped_column(String(40), default="task")
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    related_entity: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    related_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    due_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(
        String(20), default="planned", server_default=text("'planned'"), nullable=False, index=True
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    channel_message_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("channel_messages.id", ondelete="SET NULL"), nullable=True
    )
    call_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_calls.id", ondelete="SET NULL"), nullable=True
    )
    duration_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    reminder_sent_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    escalated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ConsentRecord(TenantBaseModel):
    __tablename__ = "crm_consent_records"

    subject_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    subject_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    purpose: Mapped[str] = mapped_column(
        String(40),
        default="marketing",
        server_default=text("'marketing'"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(120), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(40), default="2026-11", nullable=False)
    proof_ref: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ScoreFact(TenantBaseModel):
    __tablename__ = "crm_score_facts"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "lead_id", "model_version", "source_event_id",
            name="uq_crm_score_facts_tenant_lead_model_event",
        ),
    )

    lead_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    model_version: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    grade: Mapped[str] = mapped_column(String(2), nullable=False)
    trend: Mapped[str] = mapped_column(String(20), default="new", nullable=False)
    features: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    source_event_id: Mapped[str] = mapped_column(String(160), nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Engagement(TenantBaseModel):
    __tablename__ = "crm_engagements"

    channel: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    direction: Mapped[str] = mapped_column(String(20), default="inbound", nullable=False, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    lead_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    contact_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    deal_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_deals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    external_ref: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    actor_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    source_event_id: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class Call(TenantBaseModel):
    __tablename__ = "crm_calls"

    lead_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    contact_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    deal_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_deals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    provider: Mapped[str] = mapped_column(String(60), default="manual", nullable=False)
    external_call_id: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    direction: Mapped[str] = mapped_column(String(20), default="outbound", nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), default="scheduled", nullable=False, index=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    recording_ref: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    consent_record_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_consent_records.id", ondelete="SET NULL"), nullable=True
    )
    owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class CallTranscript(TenantBaseModel):
    __tablename__ = "crm_call_transcripts"

    call_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_calls.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    speaker: Mapped[str] = mapped_column(String(60), default="unknown", nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    confidence: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 4), nullable=True)


class CallAssessment(TenantBaseModel):
    __tablename__ = "crm_call_assessments"

    call_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_calls.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rubric_version: Mapped[str] = mapped_column(String(60), default="rubric-v1", nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    signals: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    next_best_action: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="draft", nullable=False, index=True)
    reviewer_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class SocialAccount(TenantBaseModel):
    __tablename__ = "crm_social_accounts"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "channel", "external_account_id",
            name="uq_crm_social_accounts_tenant_channel_external",
        ),
    )

    channel: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    external_account_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    display_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    token_ref: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    access_token_ciphertext: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    access_token_nonce: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    access_token_key_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    token_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    provider_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    last_sync_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    @property
    def connected(self) -> bool:
        return bool(
            self.access_token_ciphertext
            and self.access_token_nonce
            and self.access_token_key_version
        )


class SocialMessage(TenantBaseModel):
    __tablename__ = "crm_social_messages"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "account_id", "external_message_id",
            name="uq_crm_social_messages_tenant_account_external",
        ),
    )

    account_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_social_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    external_message_id: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    direction: Mapped[str] = mapped_column(String(20), default="inbound", nullable=False, index=True)
    author_external_id: Mapped[Optional[str]] = mapped_column(String(512), nullable=True, index=True)
    contact_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    body: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class SocialPost(TenantBaseModel):
    __tablename__ = "crm_social_posts"

    account_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_social_accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    media_refs: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="draft", nullable=False, index=True)
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    external_post_id: Mapped[Optional[str]] = mapped_column(String(512), nullable=True, index=True)
    approved_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    campaign_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("marketing_campaigns.id", ondelete="SET NULL"), nullable=True
    )
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class OutboxEvent(TenantBaseModel):
    __tablename__ = "crm_outbox_events"

    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_id: Mapped[Optional[UUID]] = mapped_column(PGUUID(as_uuid=True), nullable=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="pending", nullable=False, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    dispatched_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class InboxAssignment(TenantBaseModel):
    __tablename__ = "crm_inbox_assignments"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "conversation_key", name="uq_crm_inbox_tenant_conversation",
        ),
    )

    conversation_key: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    external_ref: Mapped[Optional[str]] = mapped_column(String(512), nullable=True, index=True)
    lead_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    contact_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    assignee_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(30), default="open", nullable=False, index=True)
    sla_due_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class IntakeForm(TenantBaseModel):
    __tablename__ = "crm_intake_forms"
    __table_args__ = (
        UniqueConstraint("token", name="uq_crm_intake_forms_token"),
    )

    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    token: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(60), default="website", nullable=False)
    default_owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    default_territory_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_territories.id", ondelete="SET NULL"), nullable=True
    )
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )


class LeadIntakeEvent(TenantBaseModel):
    __tablename__ = "crm_lead_intake_events"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "provider",
            "idempotency_key",
            name="uq_crm_intake_events_tenant_provider_key",
        ),
    )

    request_version: Mapped[str] = mapped_column(String(20), default="1.0", nullable=False)
    provider: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    channel: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    external_event_id: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), default="received", nullable=False, index=True)
    lead_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    matched_by: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    normalized: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class LeadTouchpoint(TenantBaseModel):
    __tablename__ = "crm_lead_touchpoints"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "touchpoint_key", name="uq_crm_touchpoints_tenant_key",
        ),
    )

    lead_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contact_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    channel: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    medium: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    campaign: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    term: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    content: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    campaign_ref: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    adset_ref: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    ad_ref: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    creative_ref: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    click_id: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    landing_page: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    external_ref: Mapped[Optional[str]] = mapped_column(String(512), nullable=True, index=True)
    touchpoint_key: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    first_touch: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class LeadImportBatch(TenantBaseModel):
    __tablename__ = "crm_lead_import_batches"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_crm_import_batches_tenant_key"
        ),
    )

    filename: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="previewed", nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    valid_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    invalid_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    committed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    preview: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    errors: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    committed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class RoutingPool(TenantBaseModel):
    __tablename__ = "crm_routing_pools"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_crm_routing_pools_tenant_code"),
    )

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    code: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    strategy: Mapped[str] = mapped_column(String(30), default="round_robin", nullable=False)
    territory_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_territories.id", ondelete="SET NULL"), nullable=True
    )
    criteria: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sla_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    first_response_minutes: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    unassigned_escalation_minutes: Mapped[int] = mapped_column(
        Integer, default=30, nullable=False
    )
    fallback_user_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    cursor: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class RoutingPoolMember(TenantBaseModel):
    __tablename__ = "crm_routing_pool_members"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "pool_id", "user_id", name="uq_crm_routing_members_tenant_pool_user"
        ),
    )

    pool_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_routing_pools.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    is_available: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)
    capacity: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    weight: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    skills: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    last_assigned_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )


class LeadAssignmentHistory(TenantBaseModel):
    __tablename__ = "crm_lead_assignment_history"
    __table_args__ = (
        UniqueConstraint("tenant_id", "event_key", name="uq_crm_assignment_history_tenant_event"),
    )

    lead_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    pool_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("crm_routing_pools.id", ondelete="SET NULL"), nullable=True, index=True
    )
    from_owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    to_owner_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    assigned_by_id: Mapped[Optional[UUID]] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    strategy: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    event_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
