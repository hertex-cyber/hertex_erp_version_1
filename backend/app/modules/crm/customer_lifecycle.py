"""Customer 360 read model, lifecycle, onboarding, health and expand workflows."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.modules.crm.lifecycle_models import (
    CustomerHealthSnapshot,
    CustomerLifecycleOutcome,
    CustomerLifecycleStage,
    CustomerLifecycleState,
    CustomerLifecycleTransition,
    CustomerOnboardingMilestone,
    CustomerOnboardingPlan,
    CustomerOpportunity,
)
from app.modules.crm.models import (
    Activity,
    Company,
    Contact,
    Deal,
    DealHandoff,
    Engagement,
    JourneyEnrollment,
    OutboxEvent,
)
from app.modules.crm.service import enroll_journeys, require_tenant
from app.modules.finance.models import Invoice, Payment
from app.modules.identity.models import User
from app.modules.pos.models import PosSale
from app.modules.projects.models import Project
from app.modules.sales.models import Customer, SalesOrder
from app.modules.sales.service import (
    normalize_customer_email,
    normalize_customer_gstin,
    normalize_customer_name,
    normalize_customer_phone,
)
from app.modules.support.models import Ticket

LIFECYCLE_MODEL_VERSION = "customer_health_v1"
HEALTH_WEIGHTS = {"engagement": 25, "support": 25, "payment": 30, "adoption": 20}
HEALTH_FRESHNESS_HOURS = 24
OPEN_TICKET_STATUSES = {"open", "pending", "in_progress", "waiting", "reopened", "new"}

DEFAULT_STAGES: tuple[dict[str, Any], ...] = (
    {"code": "prospect", "name": "Prospect", "sequence": 10, "is_terminal": False},
    {"code": "onboarding", "name": "Onboarding", "sequence": 20, "is_terminal": False},
    {"code": "active", "name": "Active", "sequence": 30, "is_terminal": False},
    {"code": "at_risk", "name": "At Risk", "sequence": 40, "is_terminal": False},
    {"code": "retained", "name": "Retained", "sequence": 50, "is_terminal": False},
    {"code": "dormant", "name": "Dormant", "sequence": 60, "is_terminal": False},
    {"code": "churned", "name": "Churned", "sequence": 70, "is_terminal": False},
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _round2(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _decimal(value: Any) -> Decimal:
    return Decimal(str(value or 0))


def _stage_code(value: str) -> str:
    return "_".join(value.strip().lower().replace("-", " ").split())


async def ensure_default_stages(
    db: AsyncSession, tenant_id: UUID, *, actor_id: Optional[UUID] = None
) -> dict[str, CustomerLifecycleStage]:
    rows = list(
        (
            await db.scalars(
                select(CustomerLifecycleStage).where(
                    CustomerLifecycleStage.tenant_id == tenant_id
                )
            )
        ).all()
    )
    if not rows:
        for spec in DEFAULT_STAGES:
            db.add(
                CustomerLifecycleStage(
                    tenant_id=tenant_id,
                    created_by_id=actor_id,
                    code=spec["code"],
                    name=spec["name"],
                    sequence=spec["sequence"],
                    is_terminal=spec["is_terminal"],
                    allowed_transitions=[],
                )
            )
        await db.flush()
        rows = list(
            (
                await db.scalars(
                    select(CustomerLifecycleStage).where(
                        CustomerLifecycleStage.tenant_id == tenant_id
                    )
                )
            ).all()
        )
    return {row.code: row for row in rows}


async def get_customer_scoped(
    db: AsyncSession, user: User, customer_id: UUID, *, include_inactive: bool = False
) -> Customer:
    tenant_id = require_tenant(user)
    stmt = select(Customer).where(
        Customer.id == customer_id,
        Customer.tenant_id == tenant_id,
    )
    if not include_inactive:
        stmt = stmt.where(Customer.is_active.is_(True))
    customer = await db.scalar(stmt)
    if customer is None:
        raise NotFoundError("Customer not found")
    return customer


async def ensure_customer_state(
    db: AsyncSession,
    tenant_id: UUID,
    customer: Customer,
    *,
    actor_id: Optional[UUID] = None,
) -> CustomerLifecycleState:
    state = await db.scalar(
        select(CustomerLifecycleState).where(
            CustomerLifecycleState.tenant_id == tenant_id,
            CustomerLifecycleState.customer_id == customer.id,
        )
    )
    if state is not None:
        return state
    stages = await ensure_default_stages(db, tenant_id, actor_id=actor_id)
    prospect = stages.get("prospect")
    state = CustomerLifecycleState(
        tenant_id=tenant_id,
        created_by_id=actor_id,
        customer_id=customer.id,
        current_stage_id=prospect.id if prospect else None,
        current_stage_code="prospect",
        stage_since=_as_utc(customer.created_at) or _now(),
    )
    db.add(state)
    await db.flush()
    return state


def _mask_customer(customer: Customer, *, allow_pii: bool, allow_financial: bool) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": customer.id,
        "code": customer.code,
        "name": customer.name,
        "email": customer.email,
        "phone": customer.phone,
        "gstin": customer.gstin,
        "billing_address": customer.billing_address,
        "shipping_address": customer.shipping_address,
        "credit_limit": customer.credit_limit,
        "payment_terms": customer.payment_terms,
        "is_active": customer.is_active,
        "created_at": customer.created_at,
    }
    if not allow_pii:
        for field in ("email", "phone", "gstin", "billing_address", "shipping_address"):
            data[field] = None
    if not allow_financial:
        data["credit_limit"] = None
    return data


def _permission_flags(user: User) -> tuple[bool, bool]:
    if user.is_superuser:
        return True, True
    return (
        user.has_permission("crm.customer.pii.read"),
        user.has_permission("crm.customer.financial.read"),
    )


async def _linked_records(
    db: AsyncSession, tenant_id: UUID, customer_id: UUID
) -> dict[str, Any]:
    companies = list(
        (
            await db.scalars(
                select(Company).where(
                    Company.tenant_id == tenant_id,
                    Company.linked_customer_id == customer_id,
                )
            )
        ).all()
    )
    contacts = list(
        (
            await db.scalars(
                select(Contact).where(
                    Contact.tenant_id == tenant_id,
                    Contact.linked_customer_id == customer_id,
                )
            )
        ).all()
    )
    company_ids = [row.id for row in companies]
    contact_ids = [row.id for row in contacts]
    deal_filters = [Deal.linked_customer_id == customer_id]
    if company_ids:
        deal_filters.append(Deal.company_id.in_(company_ids))
    if contact_ids:
        deal_filters.append(Deal.contact_id.in_(contact_ids))
    deals = list(
        (
            await db.scalars(
                select(Deal).where(
                    Deal.tenant_id == tenant_id,
                    or_(*deal_filters),
                )
            )
        ).all()
    )
    return {
        "companies": companies,
        "contacts": contacts,
        "deals": deals,
        "company_ids": company_ids,
        "contact_ids": contact_ids,
        "deal_ids": [row.id for row in deals],
        "lead_ids": [row.lead_id for row in deals if row.lead_id is not None],
    }


async def _metrics(
    db: AsyncSession, tenant_id: UUID, customer_id: UUID, as_of: datetime
) -> dict[str, Any]:
    linked = await _linked_records(db, tenant_id, customer_id)
    contact_ids = linked["contact_ids"]
    deal_ids = linked["deal_ids"]
    lead_ids = linked["lead_ids"]
    engagement_filters = []
    if contact_ids:
        engagement_filters.append(Engagement.contact_id.in_(contact_ids))
    if deal_ids:
        engagement_filters.append(Engagement.deal_id.in_(deal_ids))
    if lead_ids:
        engagement_filters.append(Engagement.lead_id.in_(lead_ids))
    engagements: list[Engagement] = []
    if engagement_filters:
        engagements = list(
            (
                await db.scalars(
                    select(Engagement).where(
                        Engagement.tenant_id == tenant_id,
                        or_(*engagement_filters),
                    )
                )
            ).all()
        )
    related_activity_ids = [
        customer_id,
        *contact_ids,
        *deal_ids,
        *linked["company_ids"],
        *lead_ids,
    ]
    activities = list(
        (
            await db.scalars(
                select(Activity).where(
                    Activity.tenant_id == tenant_id,
                    Activity.related_id.in_(related_activity_ids),
                )
            )
        ).all()
    )
    interaction_times = [
        _as_utc(row.occurred_at) for row in engagements if row.occurred_at is not None
    ]
    interaction_times.extend(
        _as_utc(row.completed_at) for row in activities if row.completed_at is not None
    )
    last_interaction_at = max((value for value in interaction_times if value), default=None)

    tickets = list(
        (
            await db.scalars(
                select(Ticket).where(
                    Ticket.tenant_id == tenant_id,
                    Ticket.customer_id == customer_id,
                    Ticket.is_active.is_(True),
                )
            )
        ).all()
    )
    open_tickets = sum(1 for row in tickets if row.status in OPEN_TICKET_STATUSES)
    breached_tickets = sum(1 for row in tickets if row.breached_at is not None)
    ratings = [row.csat_rating for row in tickets if row.csat_rating is not None]
    csat_average = round(sum(ratings) / len(ratings), 2) if ratings else None

    invoices = list(
        (
            await db.scalars(
                select(Invoice).where(
                    Invoice.tenant_id == tenant_id,
                    Invoice.customer_id == customer_id,
                    Invoice.is_active.is_(True),
                )
            )
        ).all()
    )
    total_invoiced = Decimal("0")
    total_paid = Decimal("0")
    outstanding_amount = Decimal("0")
    overdue_amount = Decimal("0")
    overdue_count = 0
    active_invoices = [
        row for row in invoices if row.status not in {"draft", "cancelled", "void"}
    ]
    for invoice in active_invoices:
        total = _decimal(invoice.total)
        paid = _decimal(invoice.amount_paid)
        balance = max(total - paid, Decimal("0"))
        total_invoiced += total
        total_paid += min(paid, total)
        outstanding_amount += balance
        if (
            balance > 0
            and invoice.due_date is not None
            and invoice.due_date < as_of.date()
        ):
            overdue_amount += balance
            overdue_count += 1

    orders = list(
        (
            await db.scalars(
                select(SalesOrder).where(
                    SalesOrder.tenant_id == tenant_id,
                    SalesOrder.customer_id == customer_id,
                    SalesOrder.is_active.is_(True),
                )
            )
        ).all()
    )
    recent_cutoff = as_of.date() - timedelta(days=90)
    recent_orders = sum(
        1
        for row in orders
        if row.order_date >= recent_cutoff and row.status not in {"cancelled", "void"}
    )
    last_order_at = max((row.order_date for row in orders), default=None)

    projects = list(
        (
            await db.scalars(
                select(Project).where(
                    Project.tenant_id == tenant_id,
                    Project.customer_id == customer_id,
                    Project.is_active.is_(True),
                )
            )
        ).all()
    )
    active_projects = sum(
        1 for row in projects if row.status not in {"completed", "cancelled", "closed"}
    )

    return {
        "linked": linked,
        "engagements": engagements,
        "activities": activities,
        "last_interaction_at": last_interaction_at,
        "tickets": tickets,
        "open_tickets": open_tickets,
        "breached_tickets": breached_tickets,
        "csat_average": csat_average,
        "invoices": invoices,
        "active_invoices": active_invoices,
        "total_invoiced": total_invoiced,
        "total_paid": total_paid,
        "outstanding_amount": outstanding_amount,
        "overdue_amount": overdue_amount,
        "overdue_count": overdue_count,
        "orders": orders,
        "recent_orders": recent_orders,
        "last_order_at": last_order_at,
        "projects": projects,
        "active_projects": active_projects,
    }


def _days_since(value: Optional[datetime], as_of: datetime) -> Optional[float]:
    if value is None:
        return None
    return max((as_of - _as_utc(value)).total_seconds() / 86400.0, 0.0)


def compute_health_score(metrics: dict[str, Any], as_of: datetime) -> dict[str, Any]:
    as_of = _as_utc(as_of)
    assert as_of is not None
    days_since = _days_since(metrics["last_interaction_at"], as_of)
    if days_since is None:
        engagement_score = 0.0
        engagement_explanation = "No CRM engagement or completed activity recorded"
    elif days_since <= 30:
        engagement_score = 100.0
        engagement_explanation = "Engagement within the last 30 days"
    elif days_since <= 60:
        engagement_score = 70.0
        engagement_explanation = "Engagement 31 to 60 days ago"
    elif days_since <= 90:
        engagement_score = 40.0
        engagement_explanation = "Engagement 61 to 90 days ago"
    else:
        engagement_score = 10.0
        engagement_explanation = "No engagement in the last 90 days"

    open_tickets = metrics["open_tickets"]
    breached = metrics["breached_tickets"]
    csat = metrics["csat_average"]
    support_score = 100.0 - open_tickets * 10.0 - breached * 20.0
    if csat is not None:
        support_score += (float(csat) - 3.0) * 10.0
    support_score = round(_clamp(support_score), 2)
    support_explanation = (
        f"{open_tickets} open ticket(s), {breached} breached; "
        f"CSAT average {csat if csat is not None else 'unavailable'}"
    )

    total_invoiced = metrics["total_invoiced"]
    overdue_amount = metrics["overdue_amount"]
    overdue_count = metrics["overdue_count"]
    if total_invoiced <= 0:
        payment_score = 100.0
        payment_explanation = "No invoiced balance outstanding"
    else:
        overdue_ratio = float(overdue_amount / total_invoiced)
        payment_score = round(
            _clamp(100.0 - overdue_ratio * 100.0 - overdue_count * 5.0), 2
        )
        payment_explanation = (
            f"{overdue_count} overdue invoice(s); overdue ratio {round(overdue_ratio * 100, 2)}%"
        )

    active_projects = metrics["active_projects"]
    recent_orders = metrics["recent_orders"]
    adoption_score = round(_clamp(active_projects * 30.0 + recent_orders * 25.0), 2)
    adoption_explanation = (
        f"{active_projects} active project(s) and {recent_orders} order(s) in the last 90 days"
    )

    raw_components = [
        {
            "name": "engagement",
            "weight": HEALTH_WEIGHTS["engagement"],
            "score": round(engagement_score, 2),
            "explanation": engagement_explanation,
            "inputs": {
                "days_since_interaction": round(days_since, 2) if days_since is not None else None
            },
        },
        {
            "name": "support",
            "weight": HEALTH_WEIGHTS["support"],
            "score": support_score,
            "explanation": support_explanation,
            "inputs": {
                "open_tickets": open_tickets,
                "breached_tickets": breached,
                "csat_average": csat,
            },
        },
        {
            "name": "payment",
            "weight": HEALTH_WEIGHTS["payment"],
            "score": payment_score,
            "explanation": payment_explanation,
            "inputs": {
                "total_invoiced": str(_round2(total_invoiced)),
                "overdue_amount": str(_round2(overdue_amount)),
                "overdue_count": overdue_count,
            },
        },
        {
            "name": "adoption",
            "weight": HEALTH_WEIGHTS["adoption"],
            "score": adoption_score,
            "explanation": adoption_explanation,
            "inputs": {
                "active_projects": active_projects,
                "recent_orders": recent_orders,
            },
        },
    ]
    total_weight = Decimal(sum(item["weight"] for item in raw_components))
    weighted_total = Decimal("0")
    components: list[dict[str, Any]] = []
    for item in raw_components:
        weighted = (
            _decimal(item["score"]) * _decimal(item["weight"]) / total_weight
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        weighted_total += weighted
        components.append({**item, "weighted_score": str(weighted)})
    score = _round2(weighted_total)
    if score >= Decimal("75"):
        band = "healthy"
    elif score >= Decimal("50"):
        band = "watch"
    else:
        band = "at_risk"
    inputs = {
        "as_of": as_of.isoformat(),
        "model_version": LIFECYCLE_MODEL_VERSION,
        "last_interaction_at": (
            _as_utc(metrics["last_interaction_at"]).isoformat()
            if metrics["last_interaction_at"] is not None
            else None
        ),
        "open_tickets": open_tickets,
        "breached_tickets": breached,
        "csat_average": csat,
        "total_invoiced": str(_round2(total_invoiced)),
        "overdue_amount": str(_round2(overdue_amount)),
        "overdue_count": overdue_count,
        "active_projects": active_projects,
        "recent_orders": recent_orders,
    }
    inputs_hash = hashlib.sha256(
        json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    expires_at = as_of + timedelta(hours=HEALTH_FRESHNESS_HOURS)
    return {
        "score": score,
        "band": band,
        "model_version": LIFECYCLE_MODEL_VERSION,
        "components": components,
        "inputs": inputs,
        "inputs_hash": inputs_hash,
        "calculated_at": as_of,
        "expires_at": expires_at,
        "fresh": _now() <= expires_at,
    }


def risk_signals(
    metrics: dict[str, Any], as_of: datetime, *, allow_financial: bool
) -> list[dict[str, Any]]:
    as_of = _as_utc(as_of)
    assert as_of is not None
    signals: list[dict[str, Any]] = []
    days_since = _days_since(metrics["last_interaction_at"], as_of)
    if days_since is None or days_since > 45:
        signals.append(
            {
                "code": "engagement_inactive",
                "severity": "high" if days_since is None or days_since > 90 else "medium",
                "source": "crm",
                "detail": "No recorded customer engagement in the last 45 days",
                "observed_at": as_of,
            }
        )
    if metrics["breached_tickets"] > 0:
        signals.append(
            {
                "code": "support_breach",
                "severity": "high",
                "source": "support",
                "detail": f"{metrics['breached_tickets']} breached support ticket(s)",
                "observed_at": as_of,
            }
        )
    if metrics["open_tickets"] >= 3:
        signals.append(
            {
                "code": "support_load",
                "severity": "medium",
                "source": "support",
                "detail": f"{metrics['open_tickets']} open support tickets",
                "observed_at": as_of,
            }
        )
    if metrics["csat_average"] is not None and float(metrics["csat_average"]) < 3.0:
        signals.append(
            {
                "code": "low_csat",
                "severity": "medium",
                "source": "support",
                "detail": f"CSAT average is {metrics['csat_average']}",
                "observed_at": as_of,
            }
        )
    if metrics["overdue_count"] > 0:
        detail = f"{metrics['overdue_count']} overdue invoice(s)"
        if allow_financial:
            detail += f" totalling {_round2(metrics['overdue_amount'])}"
        signals.append(
            {
                "code": "payment_overdue",
                "severity": "high",
                "source": "finance",
                "detail": detail,
                "observed_at": as_of,
            }
        )
    if metrics["active_projects"] == 0 and metrics["recent_orders"] == 0:
        signals.append(
            {
                "code": "adoption_low",
                "severity": "medium",
                "source": "projects_sales",
                "detail": "No active project or order in the last 90 days",
                "observed_at": as_of,
            }
        )
    return signals


async def list_duplicate_customers(db: AsyncSession, user: User) -> list[dict[str, Any]]:
    tenant_id = require_tenant(user)
    customers = list(
        (
            await db.scalars(
                select(Customer).where(
                    Customer.tenant_id == tenant_id,
                    Customer.is_active.is_(True),
                )
            )
        ).all()
    )
    buckets: dict[tuple[str, str], list[Customer]] = {}
    for customer in customers:
        keys = {
            "gstin": normalize_customer_gstin(customer.gstin),
            "email": normalize_customer_email(customer.email),
            "phone": normalize_customer_phone(customer.phone),
            "name": normalize_customer_name(customer.name),
        }
        for field, value in keys.items():
            if value:
                buckets.setdefault((field, value), []).append(customer)
    groups: list[dict[str, Any]] = []
    for (field, value), rows in sorted(buckets.items()):
        unique = {row.id: row for row in rows}
        if len(unique) < 2:
            continue
        groups.append(
            {
                "match_field": field,
                "match_value": value,
                "customers": [
                    _mask_customer(row, allow_pii=True, allow_financial=False)
                    for row in unique.values()
                ],
            }
        )
    return groups


async def merge_customers(
    db: AsyncSession, user: User, primary_id: UUID, duplicate_id: UUID
) -> dict[str, Any]:
    if primary_id == duplicate_id:
        raise ValidationError("Cannot merge a customer into itself")
    primary = await get_customer_scoped(db, user, primary_id)
    duplicate = await get_customer_scoped(db, user, duplicate_id)
    tenant_id = require_tenant(user)

    reassigned: dict[str, int] = {}
    direct_models = (
        (SalesOrder, "customer_id"),
        (Invoice, "customer_id"),
        (Project, "customer_id"),
        (Ticket, "customer_id"),
        (PosSale, "customer_id"),
        (Company, "linked_customer_id"),
        (Contact, "linked_customer_id"),
        (Deal, "linked_customer_id"),
        (DealHandoff, "customer_id"),
        (JourneyEnrollment, "customer_id"),
        (CustomerLifecycleTransition, "customer_id"),
        (CustomerOnboardingPlan, "customer_id"),
        (CustomerHealthSnapshot, "customer_id"),
        (CustomerOpportunity, "customer_id"),
        (CustomerLifecycleOutcome, "customer_id"),
    )
    for model, field in direct_models:
        rows = list(
            (
                await db.scalars(
                    select(model).where(
                        model.tenant_id == tenant_id,
                        getattr(model, field) == duplicate.id,
                    )
                )
            ).all()
        )
        for row in rows:
            setattr(row, field, primary.id)
        reassigned[model.__name__] = len(rows)

    primary_state = await db.scalar(
        select(CustomerLifecycleState).where(
            CustomerLifecycleState.tenant_id == tenant_id,
            CustomerLifecycleState.customer_id == primary.id,
        )
    )
    duplicate_state = await db.scalar(
        select(CustomerLifecycleState).where(
            CustomerLifecycleState.tenant_id == tenant_id,
            CustomerLifecycleState.customer_id == duplicate.id,
        )
    )
    if duplicate_state is not None:
        if primary_state is None:
            duplicate_state.customer_id = primary.id
        else:
            duplicate_state.is_active = False
    reassigned["CustomerLifecycleState"] = 1 if duplicate_state is not None else 0

    for field in ("email", "phone", "gstin", "billing_address", "shipping_address"):
        if not getattr(primary, field) and getattr(duplicate, field):
            setattr(primary, field, getattr(duplicate, field))
    if duplicate.notes:
        primary.notes = (
            f"{primary.notes}\n{duplicate.notes}" if primary.notes else duplicate.notes
        )
    duplicate.is_active = False
    duplicate.notes = f"{duplicate.notes or ''}\nMerged into {primary.id}".strip()
    await record_audit(
        db,
        user=user,
        action="merge",
        module="crm",
        entity="Customer",
        entity_id=primary.id,
        changes={"duplicate_id": str(duplicate.id), "reassigned": reassigned},
    )
    db.add(
        OutboxEvent(
            tenant_id=tenant_id,
            created_by_id=user.id,
            event_type="customer.merged",
            entity_type="Customer",
            entity_id=primary.id,
            payload={"primary_id": str(primary.id), "duplicate_id": str(duplicate.id)},
            status="pending",
        )
    )
    await db.commit()
    await db.refresh(primary)
    return {
        "customer": _mask_customer(primary, allow_pii=True, allow_financial=True),
        "merged_duplicate_id": duplicate.id,
        "reassigned": reassigned,
    }


async def link_customer_records(
    db: AsyncSession, user: User, customer_id: UUID, payload: Any
) -> dict[str, Any]:
    customer = await get_customer_scoped(db, user, customer_id)
    tenant_id = require_tenant(user)
    linked: dict[str, list[UUID]] = {"company_ids": [], "contact_ids": [], "deal_ids": []}
    checks = (
        (Company, "company_ids"),
        (Contact, "contact_ids"),
        (Deal, "deal_ids"),
    )
    for model, key in checks:
        for record_id in getattr(payload, key, []) or []:
            record = await db.scalar(
                select(model).where(model.id == record_id, model.tenant_id == tenant_id)
            )
            if record is None:
                raise NotFoundError(f"{model.__name__} not found")
            current = getattr(record, "linked_customer_id", None)
            if current is not None and current != customer.id:
                raise ConflictError(
                    f"{model.__name__} is already linked to another customer",
                    extra={"customer_id": str(current)},
                )
            record.linked_customer_id = customer.id
            linked[key].append(record.id)
    await db.commit()
    return {"customer_id": customer.id, "linked": linked}


async def build_customer_360(
    db: AsyncSession, user: User, customer_id: UUID
) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    allow_pii, allow_financial = _permission_flags(user)
    now = _now()
    state = await ensure_customer_state(db, tenant_id, customer, actor_id=user.id)
    metrics = await _metrics(db, tenant_id, customer.id, now)
    linked = metrics["linked"]

    transitions = list(
        (
            await db.scalars(
                select(CustomerLifecycleTransition)
                .where(
                    CustomerLifecycleTransition.tenant_id == tenant_id,
                    CustomerLifecycleTransition.customer_id == customer.id,
                )
                .order_by(CustomerLifecycleTransition.transitioned_at.desc())
            )
        ).all()
    )
    plans = list(
        (
            await db.scalars(
                select(CustomerOnboardingPlan)
                .where(
                    CustomerOnboardingPlan.tenant_id == tenant_id,
                    CustomerOnboardingPlan.customer_id == customer.id,
                )
                .order_by(CustomerOnboardingPlan.created_at.desc())
            )
        ).all()
    )
    opportunities = list(
        (
            await db.scalars(
                select(CustomerOpportunity)
                .where(
                    CustomerOpportunity.tenant_id == tenant_id,
                    CustomerOpportunity.customer_id == customer.id,
                )
                .order_by(CustomerOpportunity.created_at.desc())
            )
        ).all()
    )
    outcomes = list(
        (
            await db.scalars(
                select(CustomerLifecycleOutcome)
                .where(
                    CustomerLifecycleOutcome.tenant_id == tenant_id,
                    CustomerLifecycleOutcome.customer_id == customer.id,
                )
                .order_by(CustomerLifecycleOutcome.effective_at.desc())
            )
        ).all()
    )
    stage = (
        await db.scalar(
            select(CustomerLifecycleStage).where(
                CustomerLifecycleStage.tenant_id == tenant_id,
                CustomerLifecycleStage.id == state.current_stage_id,
            )
        )
        if state.current_stage_id
        else None
    )

    masked_fields: list[str] = []
    if not allow_pii:
        masked_fields.extend(
            [
                "customer.email",
                "customer.phone",
                "customer.gstin",
                "customer.billing_address",
                "customer.shipping_address",
                "identity.contacts.email",
                "identity.contacts.phone",
                "identity.companies.gstin",
            ]
        )
    if not allow_financial:
        masked_fields.extend(
            [
                "customer.credit_limit",
                "sales.orders.total",
                "sales.lifetime_value",
                "finance.total_invoiced",
                "finance.total_paid",
                "finance.outstanding_amount",
                "finance.overdue_amount",
                "finance.invoices.total",
                "finance.invoices.amount_paid",
                "finance.invoices.balance",
                "finance.payments.amount",
                "crm.deals.amount",
                "crm.deals.won_amount",
                "projects.projects.budget",
                "projects.projects.contract_value",
                "projects.projects.total_billed",
                "opportunities.amount",
            ]
        )

    def money(value: Any) -> Optional[str]:
        return str(_round2(value)) if allow_financial else None

    orders_data = []
    for order in sorted(metrics["orders"], key=lambda row: row.order_date, reverse=True):
        orders_data.append(
            {
                "id": order.id,
                "order_number": order.order_number,
                "order_date": order.order_date,
                "status": order.status,
                "channel": order.channel,
                "total": money(order.total),
            }
        )
    invoices_data = []
    for invoice in sorted(metrics["invoices"], key=lambda row: row.issue_date, reverse=True):
        balance = max(_decimal(invoice.total) - _decimal(invoice.amount_paid), Decimal("0"))
        invoices_data.append(
            {
                "id": invoice.id,
                "invoice_number": invoice.invoice_number,
                "issue_date": invoice.issue_date,
                "due_date": invoice.due_date,
                "status": invoice.status,
                "total": money(invoice.total),
                "amount_paid": money(invoice.amount_paid),
                "balance": money(balance),
            }
        )
    payments = list(
        (
            await db.scalars(
                select(Payment)
                .join(Invoice, Invoice.id == Payment.invoice_id)
                .where(
                    Payment.tenant_id == tenant_id,
                    Invoice.tenant_id == tenant_id,
                    Invoice.customer_id == customer.id,
                )
                .order_by(Payment.paid_on.desc())
            )
        ).all()
    )
    payments_data = [
        {
            "id": payment.id,
            "invoice_id": payment.invoice_id,
            "paid_on": payment.paid_on,
            "method": payment.method,
            "amount": money(payment.amount),
            "reference": payment.reference,
        }
        for payment in payments
    ]
    tickets_data = [
        {
            "id": row.id,
            "ticket_number": row.ticket_number,
            "subject": row.subject,
            "status": row.status,
            "priority": row.priority,
            "channel": row.channel,
            "created_at": row.created_at,
            "breached": row.breached_at is not None,
            "csat_rating": row.csat_rating,
        }
        for row in sorted(metrics["tickets"], key=lambda item: item.created_at, reverse=True)
    ]
    projects_data = [
        {
            "id": row.id,
            "name": row.name,
            "code": row.code,
            "status": row.status,
            "start_date": row.start_date,
            "end_date": row.end_date,
            "budget": money(row.budget),
            "contract_value": money(row.contract_value),
            "total_billed": money(row.total_billed),
        }
        for row in sorted(metrics["projects"], key=lambda item: item.created_at, reverse=True)
    ]
    deals_data = []
    won_amount = Decimal("0")
    for deal in sorted(linked["deals"], key=lambda item: item.created_at, reverse=True):
        if deal.won_at is not None:
            won_amount += _decimal(deal.amount)
        deals_data.append(
            {
                "id": deal.id,
                "name": deal.name,
                "stage": deal.stage,
                "amount": money(deal.amount),
                "won_at": deal.won_at,
                "expected_close_date": deal.expected_close_date,
                "company_id": deal.company_id,
                "contact_id": deal.contact_id,
            }
        )
    activities_data = [
        {
            "id": activity.id,
            "subject": activity.subject,
            "activity_type": activity.activity_type,
            "status": activity.status,
            "related_entity": activity.related_entity,
            "related_id": activity.related_id,
            "due_at": activity.due_at,
            "completed_at": activity.completed_at,
        }
        for activity in sorted(
            metrics["activities"],
            key=lambda item: item.completed_at or item.created_at,
            reverse=True,
        )[:25]
    ]
    contacts_data = []
    for contact in linked["contacts"]:
        contacts_data.append(
            {
                "id": contact.id,
                "name": f"{contact.first_name} {contact.last_name}".strip(),
                "email": contact.email if allow_pii else None,
                "phone": contact.phone if allow_pii else None,
                "title": contact.title,
                "is_primary": contact.is_primary,
            }
        )
    companies_data = [
        {
            "id": company.id,
            "name": company.name,
            "gstin": company.gstin if allow_pii else None,
        }
        for company in linked["companies"]
    ]
    onboarding_data = []
    for plan in plans:
        milestones = list(
            (
                await db.scalars(
                    select(CustomerOnboardingMilestone)
                    .where(
                        CustomerOnboardingMilestone.tenant_id == tenant_id,
                        CustomerOnboardingMilestone.plan_id == plan.id,
                    )
                    .order_by(CustomerOnboardingMilestone.sequence.asc())
                )
            ).all()
        )
        onboarding_data.append(
            {
                "id": plan.id,
                "name": plan.name,
                "status": plan.status,
                "customer_success_owner_id": plan.customer_success_owner_id,
                "started_at": plan.started_at,
                "target_go_live_date": plan.target_go_live_date,
                "completed_at": plan.completed_at,
                "notes": plan.notes,
                "milestones": [
                    {
                        "id": item.id,
                        "name": item.name,
                        "status": item.status,
                        "sequence": item.sequence,
                        "due_date": item.due_date,
                        "completed_at": item.completed_at,
                    }
                    for item in milestones
                ],
            }
        )

    health = compute_health_score(metrics, now)
    health_payload = {
        "customer_id": customer.id,
        "score": str(health["score"]),
        "band": health["band"],
        "model_version": health["model_version"],
        "components": health["components"],
        "inputs_hash": health["inputs_hash"],
        "calculated_at": health["calculated_at"],
        "expires_at": health["expires_at"],
        "fresh": health["fresh"],
    }
    latest_snapshot = await db.scalar(
        select(CustomerHealthSnapshot)
        .where(
            CustomerHealthSnapshot.tenant_id == tenant_id,
            CustomerHealthSnapshot.customer_id == customer.id,
        )
        .order_by(CustomerHealthSnapshot.calculated_at.desc())
        .limit(1)
    )
    if latest_snapshot is not None:
        health_payload["latest_snapshot_id"] = latest_snapshot.id
        health_payload["latest_snapshot_at"] = latest_snapshot.calculated_at

    response = {
        "customer": _mask_customer(
            customer, allow_pii=allow_pii, allow_financial=allow_financial
        ),
        "masked_fields": masked_fields,
        "identity": {
            "customer_id": customer.id,
            "canonical_name": customer.name,
            "linked_company_ids": linked["company_ids"],
            "linked_contact_ids": linked["contact_ids"],
            "linked_deal_ids": linked["deal_ids"],
            "contacts": contacts_data,
            "companies": companies_data,
        },
        "crm": {
            "deals": deals_data,
            "deal_count": len(deals_data),
            "won_amount": money(won_amount),
            "engagement_count": len(metrics["engagements"]),
            "last_interaction_at": metrics["last_interaction_at"],
            "activities": activities_data,
        },
        "sales": {
            "order_count": len(orders_data),
            "lifetime_value": money(sum((_decimal(row.total) for row in metrics["orders"]), Decimal("0"))),
            "last_order_at": metrics["last_order_at"],
            "orders": orders_data,
        },
        "finance": {
            "invoice_count": len(invoices_data),
            "payment_count": len(payments_data),
            "total_invoiced": money(metrics["total_invoiced"]),
            "total_paid": money(metrics["total_paid"]),
            "outstanding_amount": money(metrics["outstanding_amount"]),
            "overdue_amount": money(metrics["overdue_amount"]),
            "overdue_count": metrics["overdue_count"],
            "invoices": invoices_data,
            "payments": payments_data,
        },
        "support": {
            "total_tickets": len(tickets_data),
            "open_tickets": metrics["open_tickets"],
            "breached_tickets": metrics["breached_tickets"],
            "csat_average": metrics["csat_average"],
            "tickets": tickets_data,
        },
        "projects": {
            "total_projects": len(projects_data),
            "active_projects": metrics["active_projects"],
            "projects": projects_data,
        },
        "lifecycle": {
            "current_stage_code": state.current_stage_code,
            "current_stage_id": state.current_stage_id,
            "stage_since": state.stage_since,
            "stage": {
                "code": stage.code,
                "name": stage.name,
                "is_terminal": stage.is_terminal,
                "allowed_transitions": stage.allowed_transitions,
            }
            if stage is not None
            else None,
            "transitions": [
                {
                    "id": item.id,
                    "from_stage_code": item.from_stage_code,
                    "to_stage_code": item.to_stage_code,
                    "reason_code": item.reason_code,
                    "reason_notes": item.reason_notes,
                    "source": item.source,
                    "transitioned_by_id": item.transitioned_by_id,
                    "transitioned_at": item.transitioned_at,
                    "metadata": item.metadata_json,
                }
                for item in transitions
            ],
        },
        "onboarding": onboarding_data,
        "health": health_payload,
        "risk_signals": risk_signals(metrics, now, allow_financial=allow_financial),
        "opportunities": [
            {
                "id": item.id,
                "kind": item.kind,
                "title": item.title,
                "status": item.status,
                "amount": money(item.amount),
                "currency": item.currency,
                "due_date": item.due_date,
                "owner_id": item.owner_id,
                "source_order_id": item.source_order_id,
                "closed_at": item.closed_at,
                "notes": item.notes,
            }
            for item in opportunities
        ],
        "outcomes": [
            {
                "id": item.id,
                "outcome": item.outcome,
                "reason_code": item.reason_code,
                "reason_notes": item.reason_notes,
                "effective_at": item.effective_at,
                "recorded_by_id": item.recorded_by_id,
                "win_back_eligible": item.win_back_eligible,
            }
            for item in outcomes
        ],
    }
    await db.commit()
    return response


async def list_lifecycle_stages(db: AsyncSession, user: User) -> list[CustomerLifecycleStage]:
    tenant_id = require_tenant(user)
    stages = await ensure_default_stages(db, tenant_id, actor_id=user.id)
    await db.commit()
    return sorted(stages.values(), key=lambda row: (row.sequence, row.code))


async def create_lifecycle_stage(
    db: AsyncSession, user: User, payload: Any
) -> CustomerLifecycleStage:
    tenant_id = require_tenant(user)
    await ensure_default_stages(db, tenant_id, actor_id=user.id)
    code = _stage_code(payload.code)
    if not code:
        raise ValidationError("Lifecycle stage code is required")
    existing = await db.scalar(
        select(CustomerLifecycleStage).where(
            CustomerLifecycleStage.tenant_id == tenant_id,
            CustomerLifecycleStage.code == code,
        )
    )
    if existing is not None:
        raise ConflictError("Lifecycle stage code already exists")
    transitions = [_stage_code(item) for item in (payload.allowed_transitions or [])]
    stage = CustomerLifecycleStage(
        tenant_id=tenant_id,
        created_by_id=user.id,
        code=code,
        name=payload.name.strip(),
        description=payload.description,
        sequence=payload.sequence,
        is_terminal=payload.is_terminal,
        allowed_transitions=[item for item in transitions if item],
    )
    db.add(stage)
    await db.commit()
    await db.refresh(stage)
    return stage


async def update_lifecycle_stage(
    db: AsyncSession, user: User, stage_id: UUID, payload: Any
) -> CustomerLifecycleStage:
    tenant_id = require_tenant(user)
    stage = await db.scalar(
        select(CustomerLifecycleStage).where(
            CustomerLifecycleStage.id == stage_id,
            CustomerLifecycleStage.tenant_id == tenant_id,
        )
    )
    if stage is None:
        raise NotFoundError("Lifecycle stage not found")
    data = payload.model_dump(exclude_unset=True)
    if "allowed_transitions" in data and data["allowed_transitions"] is not None:
        data["allowed_transitions"] = [
            _stage_code(item) for item in data["allowed_transitions"] if _stage_code(item)
        ]
    for field, value in data.items():
        setattr(stage, field, value)
    await db.commit()
    await db.refresh(stage)
    return stage


async def _trigger_customer_journeys(
    db: AsyncSession,
    tenant_id: UUID,
    customer: Customer,
    events: list[str],
    *,
    actor_id: Optional[UUID] = None,
) -> list[Any]:
    contacts = list(
        (
            await db.scalars(
                select(Contact)
                .where(
                    Contact.tenant_id == tenant_id,
                    Contact.linked_customer_id == customer.id,
                    Contact.is_active.is_(True),
                )
                .order_by(Contact.is_primary.desc(), Contact.created_at.asc())
            )
        ).all()
    )
    contact = contacts[0] if contacts else None
    enrollments: list[Any] = []
    seen: set[str] = set()
    for event in events:
        if not event or event in seen:
            continue
        seen.add(event)
        enrollments.extend(
            await enroll_journeys(
                db,
                tenant_id,
                event,
                contact=contact,
                customer=customer,
            )
        )
    return enrollments


async def _apply_transition(
    db: AsyncSession,
    user: User,
    *,
    customer: Customer,
    target: CustomerLifecycleStage,
    reason_code: Optional[str],
    reason_notes: Optional[str],
    source: str,
    metadata: Optional[dict[str, Any]] = None,
    trigger_journeys: bool = True,
    commit: bool = True,
) -> CustomerLifecycleTransition:
    tenant_id = require_tenant(user)
    state = await ensure_customer_state(db, tenant_id, customer, actor_id=user.id)
    current_stage = (
        await db.scalar(
            select(CustomerLifecycleStage).where(
                CustomerLifecycleStage.tenant_id == tenant_id,
                CustomerLifecycleStage.id == state.current_stage_id,
            )
        )
        if state.current_stage_id
        else None
    )
    if state.current_stage_code == target.code:
        raise ConflictError("Customer is already in this lifecycle stage")
    if current_stage is not None and current_stage.allowed_transitions:
        allowed = {str(item) for item in current_stage.allowed_transitions}
        if target.code not in allowed:
            raise ValidationError(
                f"Transition from {current_stage.code} to {target.code} is not allowed"
            )
    now = _now()
    transition = CustomerLifecycleTransition(
        tenant_id=tenant_id,
        created_by_id=user.id,
        customer_id=customer.id,
        from_stage_code=state.current_stage_code,
        to_stage_code=target.code,
        to_stage_id=target.id,
        reason_code=reason_code,
        reason_notes=reason_notes,
        source=source,
        transitioned_by_id=user.id,
        transitioned_at=now,
        metadata_json=metadata or {},
    )
    state.current_stage_id = target.id
    state.current_stage_code = target.code
    state.stage_since = now
    db.add(transition)
    db.add(
        OutboxEvent(
            tenant_id=tenant_id,
            created_by_id=user.id,
            event_type="customer.lifecycle.transitioned",
            entity_type="Customer",
            entity_id=customer.id,
            payload={
                "customer_id": str(customer.id),
                "from_stage_code": transition.from_stage_code,
                "to_stage_code": target.code,
                "reason_code": reason_code,
                "source": source,
            },
            status="pending",
        )
    )
    await db.flush()
    if trigger_journeys:
        await _trigger_customer_journeys(
            db,
            tenant_id,
            customer,
            [
                f"customer.lifecycle.{target.code}",
                "customer.lifecycle.transitioned",
            ],
            actor_id=user.id,
        )
    await record_audit(
        db,
        user=user,
        action="transition",
        module="crm",
        entity="Customer",
        entity_id=customer.id,
        changes={
            "from_stage_code": transition.from_stage_code,
            "to_stage_code": target.code,
            "reason_code": reason_code,
        },
    )
    if commit:
        await db.commit()
        await db.refresh(transition)
    return transition


async def get_lifecycle_state(
    db: AsyncSession, user: User, customer_id: UUID
) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    state = await ensure_customer_state(db, tenant_id, customer, actor_id=user.id)
    stage = (
        await db.scalar(
            select(CustomerLifecycleStage).where(
                CustomerLifecycleStage.tenant_id == tenant_id,
                CustomerLifecycleStage.id == state.current_stage_id,
            )
        )
        if state.current_stage_id
        else None
    )
    await db.commit()
    return {
        "customer_id": customer.id,
        "current_stage_code": state.current_stage_code,
        "current_stage_id": state.current_stage_id,
        "stage_since": state.stage_since,
        "current_stage": stage,
    }


async def transition_customer_lifecycle(
    db: AsyncSession,
    user: User,
    customer_id: UUID,
    payload: Any,
) -> CustomerLifecycleTransition:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    stages = await ensure_default_stages(db, tenant_id, actor_id=user.id)
    target: Optional[CustomerLifecycleStage] = None
    if payload.stage_id:
        target = await db.scalar(
            select(CustomerLifecycleStage).where(
                CustomerLifecycleStage.tenant_id == tenant_id,
                CustomerLifecycleStage.id == payload.stage_id,
            )
        )
    elif payload.stage_code:
        target = stages.get(_stage_code(payload.stage_code))
    if target is None:
        raise NotFoundError("Lifecycle stage not found")
    if not target.is_active:
        raise ValidationError("Lifecycle stage is inactive")
    return await _apply_transition(
        db,
        user,
        customer=customer,
        target=target,
        reason_code=payload.reason_code,
        reason_notes=payload.reason_notes,
        source="manual",
        metadata=payload.metadata or {},
        trigger_journeys=payload.trigger_journeys,
        commit=True,
    )


async def list_lifecycle_transitions(
    db: AsyncSession, user: User, customer_id: UUID
) -> list[CustomerLifecycleTransition]:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    return list(
        (
            await db.scalars(
                select(CustomerLifecycleTransition)
                .where(
                    CustomerLifecycleTransition.tenant_id == tenant_id,
                    CustomerLifecycleTransition.customer_id == customer.id,
                )
                .order_by(CustomerLifecycleTransition.transitioned_at.desc())
            )
        ).all()
    )


async def _ensure_owner(db: AsyncSession, tenant_id: UUID, owner_id: Optional[UUID]) -> None:
    if owner_id is None:
        return
    owner = await db.scalar(
        select(User).where(User.id == owner_id, User.tenant_id == tenant_id)
    )
    if owner is None:
        raise NotFoundError("Customer success owner not found in tenant")


async def _plan_payload(
    db: AsyncSession, tenant_id: UUID, plan: CustomerOnboardingPlan
) -> dict[str, Any]:
    milestones = list(
        (
            await db.scalars(
                select(CustomerOnboardingMilestone)
                .where(
                    CustomerOnboardingMilestone.tenant_id == tenant_id,
                    CustomerOnboardingMilestone.plan_id == plan.id,
                )
                .order_by(CustomerOnboardingMilestone.sequence.asc(), CustomerOnboardingMilestone.created_at.asc())
            )
        ).all()
    )
    return {
        "id": plan.id,
        "customer_id": plan.customer_id,
        "name": plan.name,
        "status": plan.status,
        "customer_success_owner_id": plan.customer_success_owner_id,
        "started_at": plan.started_at,
        "target_go_live_date": plan.target_go_live_date,
        "completed_at": plan.completed_at,
        "notes": plan.notes,
        "milestones": milestones,
        "created_at": plan.created_at,
    }


ONBOARDING_STATUSES = {"draft", "active", "completed", "cancelled"}
MILESTONE_STATUSES = {"pending", "in_progress", "completed", "blocked", "skipped"}


async def create_onboarding_plan(
    db: AsyncSession, user: User, customer_id: UUID, payload: Any
) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    if payload.status not in ONBOARDING_STATUSES:
        raise ValidationError("Invalid onboarding plan status")
    await _ensure_owner(db, tenant_id, payload.customer_success_owner_id)
    now = _now()
    plan = CustomerOnboardingPlan(
        tenant_id=tenant_id,
        created_by_id=user.id,
        customer_id=customer.id,
        name=payload.name.strip(),
        status=payload.status,
        customer_success_owner_id=payload.customer_success_owner_id,
        started_at=payload.started_at or (now if payload.status == "active" else None),
        target_go_live_date=payload.target_go_live_date,
        completed_at=now if payload.status == "completed" else None,
        notes=payload.notes,
    )
    db.add(plan)
    await db.flush()
    for index, milestone in enumerate(payload.milestones):
        db.add(
            CustomerOnboardingMilestone(
                tenant_id=tenant_id,
                created_by_id=user.id,
                plan_id=plan.id,
                name=milestone.name.strip(),
                description=milestone.description,
                sequence=milestone.sequence or index,
                status="pending",
                due_date=milestone.due_date,
                notes=milestone.notes,
            )
        )
    await db.commit()
    await db.refresh(plan)
    return await _plan_payload(db, tenant_id, plan)


async def list_onboarding_plans(
    db: AsyncSession, user: User, customer_id: UUID
) -> list[dict[str, Any]]:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    plans = list(
        (
            await db.scalars(
                select(CustomerOnboardingPlan)
                .where(
                    CustomerOnboardingPlan.tenant_id == tenant_id,
                    CustomerOnboardingPlan.customer_id == customer.id,
                )
                .order_by(CustomerOnboardingPlan.created_at.desc())
            )
        ).all()
    )
    return [await _plan_payload(db, tenant_id, plan) for plan in plans]


async def update_onboarding_plan(
    db: AsyncSession, user: User, plan_id: UUID, payload: Any
) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    plan = await db.scalar(
        select(CustomerOnboardingPlan).where(
            CustomerOnboardingPlan.id == plan_id,
            CustomerOnboardingPlan.tenant_id == tenant_id,
        )
    )
    if plan is None:
        raise NotFoundError("Onboarding plan not found")
    data = payload.model_dump(exclude_unset=True)
    if "status" in data and data["status"] is not None:
        if data["status"] not in ONBOARDING_STATUSES:
            raise ValidationError("Invalid onboarding plan status")
        if data["status"] == "completed" and "completed_at" not in data:
            data["completed_at"] = _now()
        if data["status"] == "active" and "started_at" not in data and plan.started_at is None:
            data["started_at"] = _now()
    if "customer_success_owner_id" in data:
        await _ensure_owner(db, tenant_id, data["customer_success_owner_id"])
    for field, value in data.items():
        setattr(plan, field, value)
    await db.commit()
    await db.refresh(plan)
    return await _plan_payload(db, tenant_id, plan)


async def create_onboarding_milestone(
    db: AsyncSession, user: User, plan_id: UUID, payload: Any
) -> CustomerOnboardingMilestone:
    tenant_id = require_tenant(user)
    plan = await db.scalar(
        select(CustomerOnboardingPlan).where(
            CustomerOnboardingPlan.id == plan_id,
            CustomerOnboardingPlan.tenant_id == tenant_id,
        )
    )
    if plan is None:
        raise NotFoundError("Onboarding plan not found")
    milestone = CustomerOnboardingMilestone(
        tenant_id=tenant_id,
        created_by_id=user.id,
        plan_id=plan.id,
        name=payload.name.strip(),
        description=payload.description,
        sequence=payload.sequence,
        status="pending",
        due_date=payload.due_date,
        notes=payload.notes,
    )
    db.add(milestone)
    await db.commit()
    await db.refresh(milestone)
    return milestone


async def update_onboarding_milestone(
    db: AsyncSession, user: User, milestone_id: UUID, payload: Any
) -> CustomerOnboardingMilestone:
    tenant_id = require_tenant(user)
    milestone = await db.scalar(
        select(CustomerOnboardingMilestone).where(
            CustomerOnboardingMilestone.id == milestone_id,
            CustomerOnboardingMilestone.tenant_id == tenant_id,
        )
    )
    if milestone is None:
        raise NotFoundError("Onboarding milestone not found")
    data = payload.model_dump(exclude_unset=True)
    if "status" in data and data["status"] is not None:
        if data["status"] not in MILESTONE_STATUSES:
            raise ValidationError("Invalid milestone status")
        if data["status"] == "completed":
            milestone.completed_at = _now()
            milestone.completed_by_id = user.id
        else:
            milestone.completed_at = None
            milestone.completed_by_id = None
    for field, value in data.items():
        setattr(milestone, field, value)
    await db.flush()
    plan = await db.scalar(
        select(CustomerOnboardingPlan).where(
            CustomerOnboardingPlan.id == milestone.plan_id,
            CustomerOnboardingPlan.tenant_id == tenant_id,
        )
    )
    if plan is not None:
        milestones = list(
            (
                await db.scalars(
                    select(CustomerOnboardingMilestone).where(
                        CustomerOnboardingMilestone.tenant_id == tenant_id,
                        CustomerOnboardingMilestone.plan_id == plan.id,
                    )
                )
            ).all()
        )
        if milestones and all(item.status == "completed" for item in milestones):
            plan.status = "completed"
            plan.completed_at = plan.completed_at or _now()
    await db.commit()
    await db.refresh(milestone)
    return milestone


async def refresh_customer_health(
    db: AsyncSession, user: User, customer_id: UUID, payload: Any
) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    as_of = _as_utc(payload.as_of) if payload.as_of is not None else _now()
    assert as_of is not None
    metrics = await _metrics(db, tenant_id, customer.id, as_of)
    health = compute_health_score(metrics, as_of)
    snapshot = CustomerHealthSnapshot(
        tenant_id=tenant_id,
        created_by_id=user.id,
        customer_id=customer.id,
        score=health["score"],
        band=health["band"],
        model_version=health["model_version"],
        components=health["components"],
        inputs=health["inputs"],
        inputs_hash=health["inputs_hash"],
        calculated_at=health["calculated_at"],
        expires_at=health["expires_at"],
        calculated_by_id=user.id,
    )
    db.add(snapshot)
    await db.commit()
    await db.refresh(snapshot)
    return {
        "customer_id": customer.id,
        "score": health["score"],
        "band": health["band"],
        "model_version": health["model_version"],
        "components": health["components"],
        "inputs_hash": health["inputs_hash"],
        "calculated_at": health["calculated_at"],
        "expires_at": health["expires_at"],
        "fresh": health["fresh"],
        "snapshot_id": snapshot.id,
    }


async def get_customer_health(
    db: AsyncSession, user: User, customer_id: UUID
) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    now = _now()
    metrics = await _metrics(db, tenant_id, customer.id, now)
    health = compute_health_score(metrics, now)
    latest = await db.scalar(
        select(CustomerHealthSnapshot)
        .where(
            CustomerHealthSnapshot.tenant_id == tenant_id,
            CustomerHealthSnapshot.customer_id == customer.id,
        )
        .order_by(CustomerHealthSnapshot.calculated_at.desc())
        .limit(1)
    )
    return {
        "customer_id": customer.id,
        "score": health["score"],
        "band": health["band"],
        "model_version": health["model_version"],
        "components": health["components"],
        "inputs_hash": health["inputs_hash"],
        "calculated_at": health["calculated_at"],
        "expires_at": health["expires_at"],
        "fresh": health["fresh"],
        "snapshot_id": latest.id if latest else None,
    }


async def get_customer_risk_signals(
    db: AsyncSession, user: User, customer_id: UUID
) -> list[dict[str, Any]]:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    _, allow_financial = _permission_flags(user)
    now = _now()
    metrics = await _metrics(db, tenant_id, customer.id, now)
    return risk_signals(metrics, now, allow_financial=allow_financial)


OPPORTUNITY_KINDS = {"renewal", "reorder", "expansion"}
OPPORTUNITY_STATUSES = {"open", "won", "lost", "cancelled"}


async def _ensure_customer_order(
    db: AsyncSession, tenant_id: UUID, customer_id: UUID, order_id: Optional[UUID]
) -> None:
    if order_id is None:
        return
    order = await db.scalar(
        select(SalesOrder).where(
            SalesOrder.id == order_id,
            SalesOrder.tenant_id == tenant_id,
            SalesOrder.customer_id == customer_id,
        )
    )
    if order is None:
        raise NotFoundError("Source sales order not found for customer")


async def create_opportunity(
    db: AsyncSession, user: User, customer_id: UUID, payload: Any
) -> CustomerOpportunity:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    kind = payload.kind.strip().lower()
    if kind not in OPPORTUNITY_KINDS:
        raise ValidationError("Opportunity kind must be renewal, reorder or expansion")
    if _decimal(payload.amount) < 0:
        raise ValidationError("Opportunity amount cannot be negative")
    await _ensure_owner(db, tenant_id, payload.owner_id)
    await _ensure_customer_order(db, tenant_id, customer.id, payload.source_order_id)
    opportunity = CustomerOpportunity(
        tenant_id=tenant_id,
        created_by_id=user.id,
        customer_id=customer.id,
        kind=kind,
        title=payload.title.strip(),
        status="open",
        amount=_round2(payload.amount),
        currency=payload.currency,
        due_date=payload.due_date,
        owner_id=payload.owner_id,
        source_order_id=payload.source_order_id,
        notes=payload.notes,
    )
    db.add(opportunity)
    db.add(
        OutboxEvent(
            tenant_id=tenant_id,
            created_by_id=user.id,
            event_type="customer.opportunity.created",
            entity_type="CustomerOpportunity",
            entity_id=opportunity.id,
            payload={
                "customer_id": str(customer.id),
                "kind": kind,
                "amount": str(_round2(payload.amount)),
            },
            status="pending",
        )
    )
    await db.commit()
    await db.refresh(opportunity)
    return opportunity


async def list_opportunities(
    db: AsyncSession, user: User, customer_id: UUID
) -> list[CustomerOpportunity]:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    return list(
        (
            await db.scalars(
                select(CustomerOpportunity)
                .where(
                    CustomerOpportunity.tenant_id == tenant_id,
                    CustomerOpportunity.customer_id == customer.id,
                )
                .order_by(CustomerOpportunity.created_at.desc())
            )
        ).all()
    )


async def update_opportunity(
    db: AsyncSession, user: User, opportunity_id: UUID, payload: Any
) -> CustomerOpportunity:
    tenant_id = require_tenant(user)
    opportunity = await db.scalar(
        select(CustomerOpportunity).where(
            CustomerOpportunity.id == opportunity_id,
            CustomerOpportunity.tenant_id == tenant_id,
        )
    )
    if opportunity is None:
        raise NotFoundError("Customer opportunity not found")
    data = payload.model_dump(exclude_unset=True)
    if "status" in data and data["status"] is not None:
        status = data["status"].strip().lower()
        if status not in OPPORTUNITY_STATUSES:
            raise ValidationError("Invalid opportunity status")
        data["status"] = status
        if status in {"won", "lost", "cancelled"} and opportunity.closed_at is None:
            opportunity.closed_at = _now()
        if status == "open":
            opportunity.closed_at = None
    if "amount" in data and data["amount"] is not None:
        if _decimal(data["amount"]) < 0:
            raise ValidationError("Opportunity amount cannot be negative")
        data["amount"] = _round2(data["amount"])
    if "owner_id" in data:
        await _ensure_owner(db, tenant_id, data["owner_id"])
    for field, value in data.items():
        setattr(opportunity, field, value)
    await db.commit()
    await db.refresh(opportunity)
    return opportunity


OUTCOME_STAGES = {"retained": "retained", "dormant": "dormant", "churned": "churned"}


async def record_lifecycle_outcome(
    db: AsyncSession, user: User, customer_id: UUID, payload: Any
) -> CustomerLifecycleOutcome:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    outcome = payload.outcome.strip().lower()
    if outcome not in OUTCOME_STAGES:
        raise ValidationError("Outcome must be retained, dormant or churned")
    if not payload.reason_code.strip():
        raise ValidationError("A lifecycle outcome reason code is required")
    effective_at = _as_utc(payload.effective_at) if payload.effective_at else _now()
    assert effective_at is not None
    record = CustomerLifecycleOutcome(
        tenant_id=tenant_id,
        created_by_id=user.id,
        customer_id=customer.id,
        outcome=outcome,
        reason_code=payload.reason_code.strip(),
        reason_notes=payload.reason_notes,
        effective_at=effective_at,
        recorded_by_id=user.id,
        win_back_eligible=payload.win_back_eligible,
    )
    db.add(record)
    stages = await ensure_default_stages(db, tenant_id, actor_id=user.id)
    target = stages.get(OUTCOME_STAGES[outcome])
    if target is not None:
        state = await ensure_customer_state(db, tenant_id, customer, actor_id=user.id)
        if state.current_stage_code != target.code:
            await _apply_transition(
                db,
                user,
                customer=customer,
                target=target,
                reason_code=payload.reason_code.strip(),
                reason_notes=payload.reason_notes,
                source="outcome",
                metadata={"outcome_id": str(record.id), "outcome": outcome},
                trigger_journeys=True,
                commit=False,
            )
    await db.commit()
    await db.refresh(record)
    return record


async def list_lifecycle_outcomes(
    db: AsyncSession, user: User, customer_id: UUID
) -> list[CustomerLifecycleOutcome]:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    return list(
        (
            await db.scalars(
                select(CustomerLifecycleOutcome)
                .where(
                    CustomerLifecycleOutcome.tenant_id == tenant_id,
                    CustomerLifecycleOutcome.customer_id == customer.id,
                )
                .order_by(CustomerLifecycleOutcome.effective_at.desc())
            )
        ).all()
    )


async def trigger_customer_journeys(
    db: AsyncSession, user: User, customer_id: UUID, trigger_event: str
) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    customer = await get_customer_scoped(db, user, customer_id)
    event = trigger_event.strip()
    if not event:
        raise ValidationError("trigger_event is required")
    enrollments = await _trigger_customer_journeys(
        db, tenant_id, customer, [event], actor_id=user.id
    )
    await record_audit(
        db,
        user=user,
        action="trigger_journeys",
        module="crm",
        entity="Customer",
        entity_id=customer.id,
        changes={
            "trigger_event": event,
            "enrollment_ids": [str(item.id) for item in enrollments],
        },
    )
    await db.commit()
    return {
        "customer_id": customer.id,
        "trigger_event": event,
        "enrollment_ids": [item.id for item in enrollments],
    }
