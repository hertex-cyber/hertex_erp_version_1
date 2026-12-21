"""Versioned commission plans, payouts, disputes, clawbacks and reconciliation."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.modules.crm.incentives_models import (
    CommissionDispute,
    CommissionEvent,
    CommissionPayoutBatch,
    CommissionPayoutItem,
    CommissionPlan,
    CommissionPlanVersion,
)
from app.modules.crm.incentives_schemas import (
    CommissionAdjustmentCreate,
    CommissionDisputeCreate,
    CommissionDisputeResolve,
    CommissionPlanCreate,
    CommissionPlanUpdate,
    CommissionPlanVersionCreate,
    CommissionPlanVersionUpdate,
    CommissionRefundCreate,
    PayoutBatchCreate,
    PayoutBatchPost,
)
from app.modules.crm.models import Commission, CommissionRule, Deal, DealHandoff
from app.modules.crm.service import enqueue_outbox, require_tenant
from app.modules.finance.models import Invoice, Payment
from app.modules.hr.models import Employee, PayrollRun
from app.modules.identity.models import User

BASIS_TYPES = {"booked", "invoiced", "collected", "margin"}
PLAN_VERSION_STATUSES = {"draft", "active", "retired"}
COMMISSION_TRANSITIONS: dict[str, set[str]] = {
    "calculated": {"pending", "approved", "reversed"},
    "pending": {"approved", "calculated", "reversed"},
    "approved": {"payable", "paid", "reversed"},
    "payable": {"paid", "reversed"},
    "paid": {"reversed"},
    "reversed": set(),
}
POSTED_INVOICE_STATUSES = {"sent", "approved", "partially_paid", "paid", "overdue"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _round2(value: Any) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _money(value: Any) -> str:
    return str(_round2(value))


def _decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception as exc:
        raise ValidationError(f"Invalid decimal value: {value}") from exc


def _normalize_currency(value: Optional[str]) -> str:
    currency = (value or "INR").strip().upper()
    if not currency or len(currency) > 10:
        raise ValidationError("A valid currency code is required")
    return currency


async def _get_plan(db: AsyncSession, user: User, plan_id: UUID) -> CommissionPlan:
    plan = await db.scalar(
        select(CommissionPlan).where(
            CommissionPlan.id == plan_id,
            CommissionPlan.tenant_id == require_tenant(user),
            CommissionPlan.is_active.is_(True),
        )
    )
    if plan is None:
        raise NotFoundError("Commission plan not found")
    return plan


async def _get_version(
    db: AsyncSession, user: User, version_id: UUID
) -> CommissionPlanVersion:
    version = await db.scalar(
        select(CommissionPlanVersion).where(
            CommissionPlanVersion.id == version_id,
            CommissionPlanVersion.tenant_id == require_tenant(user),
            CommissionPlanVersion.is_active.is_(True),
        )
    )
    if version is None:
        raise NotFoundError("Commission plan version not found")
    return version


def _dates_overlap(
    start_a: date,
    end_a: Optional[date],
    start_b: date,
    end_b: Optional[date],
) -> bool:
    a_end = end_a or date.max
    b_end = end_b or date.max
    return start_a <= b_end and start_b <= a_end


def _parse_uuid(value: Any, field: str) -> Optional[UUID]:
    if value is None or value == "":
        return None
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except Exception as exc:
        raise ValidationError(f"{field} must be a valid UUID") from exc


def _parse_date(value: Any, field: str) -> Optional[date]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except Exception as exc:
        raise ValidationError(f"{field} must be a valid date") from exc


def _validate_split_rules(rules: list[dict[str, Any]]) -> None:
    if not rules:
        return
    total = Decimal("0")
    for rule in rules:
        if not isinstance(rule, dict):
            raise ValidationError("Each split rule must be an object")
        share = _decimal(rule.get("share_pct", 0))
        if share <= 0 or share > 100:
            raise ValidationError("Split share_pct must be greater than 0 and at most 100")
        total += share
        recipient_type = str(rule.get("recipient_type", "owner")).strip().lower()
        if recipient_type not in {"owner", "manager", "team", "member"}:
            raise ValidationError(f"Unsupported split recipient_type: {recipient_type}")
        if recipient_type != "owner":
            owner_id = rule.get("owner_id") or rule.get("recipient_owner_id")
            if owner_id is None:
                raise ValidationError(
                    "Non-owner split rules must specify an owner_id recipient"
                )
            _parse_uuid(owner_id, "split rule owner_id")
    if total != Decimal("100"):
        raise ValidationError("Commission split shares must total exactly 100 percent")


def _validate_tiers(tiers: list[dict[str, Any]]) -> None:
    previous_to: Optional[Decimal] = None
    previous_from: Optional[Decimal] = None
    for tier in tiers:
        if not isinstance(tier, dict):
            raise ValidationError("Each commission tier must be an object")
        from_amount = _decimal(tier.get("from_amount", 0))
        if from_amount < 0:
            raise ValidationError("Tier from_amount cannot be negative")
        if previous_from is not None and from_amount < previous_from:
            raise ValidationError("Commission tiers must be ordered by increasing from_amount")
        if previous_to is not None and from_amount < previous_to:
            raise ValidationError("Commission tiers cannot overlap")
        to_amount_raw = tier.get("to_amount")
        to_amount = _decimal(to_amount_raw) if to_amount_raw is not None else None
        if to_amount is not None and to_amount <= from_amount:
            raise ValidationError("Tier to_amount must be greater than from_amount")
        rate = _decimal(tier.get("rate_pct", 0))
        if rate < 0:
            raise ValidationError("Tier rate_pct cannot be negative")
        accelerator = _decimal(tier.get("accelerator_pct", 0))
        if accelerator < 0:
            raise ValidationError("Tier accelerator_pct cannot be negative")
        previous_from = from_amount
        previous_to = to_amount


def _validate_approval_matrix(matrix: list[dict[str, Any]]) -> None:
    for bracket in matrix:
        if not isinstance(bracket, dict):
            raise ValidationError("Each approval matrix entry must be an object")
        min_amount = _decimal(bracket.get("min_amount", 0))
        if min_amount < 0:
            raise ValidationError("Approval matrix min_amount cannot be negative")
        if bracket.get("max_amount") is not None and _decimal(bracket["max_amount"]) < min_amount:
            raise ValidationError("Approval matrix max_amount must be >= min_amount")
        required = bracket.get("required_any") or bracket.get("required_permissions") or []
        if not isinstance(required, list):
            raise ValidationError("Approval matrix required_any must be a list")


def _validate_version_values(
    *,
    effective_from: date,
    effective_to: Optional[date],
    rate_pct: Decimal,
    flat_amount: Decimal,
    min_amount: Decimal,
    cap_amount: Optional[Decimal],
    margin_pct: Decimal,
    tiers: list[dict[str, Any]],
    split_rules: list[dict[str, Any]],
    approval_matrix: list[dict[str, Any]],
) -> None:
    if effective_to is not None and effective_to < effective_from:
        raise ValidationError("Effective to date cannot be before effective from date")
    if rate_pct < 0:
        raise ValidationError("Commission rate_pct cannot be negative")
    if flat_amount < 0:
        raise ValidationError("Commission flat_amount cannot be negative")
    if min_amount < 0:
        raise ValidationError("Commission min_amount cannot be negative")
    if cap_amount is not None and cap_amount < 0:
        raise ValidationError("Commission cap_amount cannot be negative")
    if margin_pct < 0:
        raise ValidationError("Commission margin_pct cannot be negative")
    _validate_tiers(tiers)
    _validate_split_rules(split_rules)
    _validate_approval_matrix(approval_matrix)


async def _assert_no_version_overlap(
    db: AsyncSession,
    tenant_id: UUID,
    plan_id: UUID,
    *,
    effective_from: date,
    effective_to: Optional[date],
    exclude_id: Optional[UUID] = None,
    statuses: Optional[set[str]] = None,
) -> None:
    query = select(CommissionPlanVersion).where(
        CommissionPlanVersion.tenant_id == tenant_id,
        CommissionPlanVersion.plan_id == plan_id,
        CommissionPlanVersion.is_active.is_(True),
        CommissionPlanVersion.status != "retired",
    )
    if statuses is not None:
        query = query.where(CommissionPlanVersion.status.in_(statuses))
    if exclude_id is not None:
        query = query.where(CommissionPlanVersion.id != exclude_id)
    rows = list((await db.scalars(query)).all())
    for row in rows:
        if _dates_overlap(effective_from, effective_to, row.effective_from, row.effective_to):
            raise ConflictError(
                f"Commission plan version dates overlap with version {row.version}"
            )


async def validate_commission_rule_no_overlap(
    db: AsyncSession,
    user: User,
    data: dict[str, Any],
    *,
    existing: Optional[CommissionRule] = None,
) -> None:
    tenant_id = require_tenant(user)
    effective_from = _parse_date(
        data["effective_from"]
        if "effective_from" in data
        else (existing.effective_from if existing else None),
        "effective_from",
    )
    effective_to = _parse_date(
        data["effective_to"]
        if "effective_to" in data
        else (existing.effective_to if existing else None),
        "effective_to",
    )
    owner_id = data["owner_id"] if "owner_id" in data else (existing.owner_id if existing else None)
    territory_id = (
        data["territory_id"]
        if "territory_id" in data
        else (existing.territory_id if existing else None)
    )
    active = data["is_active"] if "is_active" in data else (existing.is_active if existing else True)
    if effective_from is None and effective_to is None:
        check_from = date.min
        check_to = date.max
    else:
        check_from = effective_from or date.min
        check_to = effective_to or date.max
    if check_to < check_from:
        raise ValidationError("Effective to date cannot be before effective from date")
    if not active:
        return
    rows = list(
        (
            await db.scalars(
                select(CommissionRule).where(
                    CommissionRule.tenant_id == tenant_id,
                    CommissionRule.is_active.is_(True),
                    CommissionRule.owner_id == owner_id,
                    CommissionRule.territory_id == territory_id,
                )
            )
        ).all()
    )
    for row in rows:
        if existing is not None and row.id == existing.id:
            continue
        row_from = row.effective_from or date.min
        row_to = row.effective_to or date.max
        if _dates_overlap(check_from, check_to, row_from, row_to):
            raise ConflictError("Commission rule dates overlap with an existing rule")


async def _rule_create_guard(db: AsyncSession, user: User, data: dict[str, Any]) -> None:
    await validate_commission_rule_no_overlap(db, user, data)


async def _rule_update_guard(
    db: AsyncSession, user: User, item_id: Any, data: dict[str, Any]
) -> None:
    tenant_id = require_tenant(user)
    rule_id = _parse_uuid(item_id, "commission rule id")
    existing = await db.scalar(
        select(CommissionRule).where(
            CommissionRule.id == rule_id,
            CommissionRule.tenant_id == tenant_id,
        )
    )
    if existing is None:
        raise NotFoundError("Commission rule not found")
    await validate_commission_rule_no_overlap(db, user, data, existing=existing)


async def create_plan(
    db: AsyncSession, user: User, payload: CommissionPlanCreate
) -> CommissionPlan:
    tenant_id = require_tenant(user)
    code = payload.code.strip()
    if not code:
        raise ValidationError("Plan code is required")
    duplicate = await db.scalar(
        select(CommissionPlan).where(
            CommissionPlan.tenant_id == tenant_id, CommissionPlan.code == code
        )
    )
    if duplicate is not None:
        raise ConflictError("A commission plan with this code already exists")
    basis = payload.basis.strip().lower()
    if basis not in BASIS_TYPES:
        raise ValidationError(f"Unsupported commission basis: {payload.basis}")
    plan = CommissionPlan(
        tenant_id=tenant_id,
        created_by_id=user.id,
        code=code,
        name=payload.name.strip(),
        description=payload.description,
        basis=basis,
        currency=_normalize_currency(payload.currency),
    )
    db.add(plan)
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="create",
        module="crm",
        entity="CommissionPlan",
        entity_id=plan.id,
        changes={"code": code, "basis": basis, "currency": plan.currency},
    )
    await db.commit()
    await db.refresh(plan)
    return plan


async def update_plan(
    db: AsyncSession, user: User, plan_id: UUID, payload: CommissionPlanUpdate
) -> CommissionPlan:
    plan = await _get_plan(db, user, plan_id)
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and data["name"]:
        plan.name = data["name"].strip()
    if "description" in data:
        plan.description = data["description"]
    if "is_active" in data:
        plan.is_active = bool(data["is_active"])
    await record_audit(
        db,
        user=user,
        action="update",
        module="crm",
        entity="CommissionPlan",
        entity_id=plan.id,
        changes=data,
    )
    await db.commit()
    await db.refresh(plan)
    return plan


async def list_plans(db: AsyncSession, user: User) -> list[dict[str, Any]]:
    tenant_id = require_tenant(user)
    plans = list(
        (
            await db.scalars(
                select(CommissionPlan)
                .where(
                    CommissionPlan.tenant_id == tenant_id,
                    CommissionPlan.is_active.is_(True),
                )
                .order_by(CommissionPlan.created_at.desc())
            )
        ).all()
    )
    plan_ids = [plan.id for plan in plans]
    versions_by_plan: dict[UUID, list[CommissionPlanVersion]] = {}
    if plan_ids:
        versions = list(
            (
                await db.scalars(
                    select(CommissionPlanVersion)
                    .where(
                        CommissionPlanVersion.tenant_id == tenant_id,
                        CommissionPlanVersion.plan_id.in_(plan_ids),
                        CommissionPlanVersion.is_active.is_(True),
                    )
                    .order_by(CommissionPlanVersion.version)
                )
            ).all()
        )
        for version in versions:
            versions_by_plan.setdefault(version.plan_id, []).append(version)
    result = []
    for plan in plans:
        row = {
            "id": plan.id,
            "code": plan.code,
            "name": plan.name,
            "description": plan.description,
            "basis": plan.basis,
            "currency": plan.currency,
            "is_active": plan.is_active,
            "created_at": plan.created_at,
            "versions": versions_by_plan.get(plan.id, []),
        }
        result.append(row)
    return result


async def get_plan_details(
    db: AsyncSession, user: User, plan_id: UUID
) -> dict[str, Any]:
    plan = await _get_plan(db, user, plan_id)
    tenant_id = require_tenant(user)
    versions = list(
        (
            await db.scalars(
                select(CommissionPlanVersion)
                .where(
                    CommissionPlanVersion.tenant_id == tenant_id,
                    CommissionPlanVersion.plan_id == plan.id,
                    CommissionPlanVersion.is_active.is_(True),
                )
                .order_by(CommissionPlanVersion.version)
            )
        ).all()
    )
    return {
        "id": plan.id,
        "code": plan.code,
        "name": plan.name,
        "description": plan.description,
        "basis": plan.basis,
        "currency": plan.currency,
        "is_active": plan.is_active,
        "created_at": plan.created_at,
        "versions": versions,
    }


async def create_plan_version(
    db: AsyncSession,
    user: User,
    plan_id: UUID,
    payload: CommissionPlanVersionCreate,
) -> CommissionPlanVersion:
    plan = await _get_plan(db, user, plan_id)
    tenant_id = require_tenant(user)
    status = payload.status.strip().lower()
    if status not in PLAN_VERSION_STATUSES:
        raise ValidationError(f"Unsupported plan version status: {payload.status}")
    existing_versions = list(
        (
            await db.scalars(
                select(CommissionPlanVersion).where(
                    CommissionPlanVersion.tenant_id == tenant_id,
                    CommissionPlanVersion.plan_id == plan.id,
                )
            )
        ).all()
    )
    version_number = payload.version
    if version_number is None:
        version_number = max((row.version for row in existing_versions), default=0) + 1
    elif any(row.version == version_number for row in existing_versions):
        raise ConflictError("Commission plan version already exists")
    _validate_version_values(
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        rate_pct=payload.rate_pct,
        flat_amount=payload.flat_amount,
        min_amount=payload.min_amount,
        cap_amount=payload.cap_amount,
        margin_pct=payload.margin_pct,
        tiers=payload.tiers,
        split_rules=payload.split_rules,
        approval_matrix=payload.approval_matrix,
    )
    if status != "retired":
        await _assert_no_version_overlap(
            db,
            tenant_id,
            plan.id,
            effective_from=payload.effective_from,
            effective_to=payload.effective_to,
        )
    now = _now()
    version = CommissionPlanVersion(
        tenant_id=tenant_id,
        created_by_id=user.id,
        plan_id=plan.id,
        version=version_number,
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        status=status,
        owner_id=payload.owner_id,
        territory_id=payload.territory_id,
        team=payload.team.strip() if payload.team else None,
        rate_pct=payload.rate_pct,
        flat_amount=payload.flat_amount,
        min_amount=payload.min_amount,
        cap_amount=payload.cap_amount,
        margin_pct=payload.margin_pct,
        tiers=payload.tiers,
        accelerators=payload.accelerators,
        split_rules=payload.split_rules,
        approval_matrix=payload.approval_matrix,
        notes=payload.notes,
        activated_at=now if status == "active" else None,
        retired_at=now if status == "retired" else None,
    )
    db.add(version)
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="version_create",
        module="crm",
        entity="CommissionPlanVersion",
        entity_id=version.id,
        changes={
            "plan_id": str(plan.id),
            "version": version.version,
            "status": version.status,
            "effective_from": version.effective_from.isoformat(),
            "effective_to": version.effective_to.isoformat() if version.effective_to else None,
        },
    )
    await db.commit()
    await db.refresh(version)
    return version


async def update_plan_version(
    db: AsyncSession,
    user: User,
    version_id: UUID,
    payload: CommissionPlanVersionUpdate,
) -> CommissionPlanVersion:
    version = await _get_version(db, user, version_id)
    if version.status != "draft":
        raise ConflictError("Only draft commission plan versions can be edited")
    data = payload.model_dump(exclude_unset=True)
    required_fields = {
        "effective_from",
        "rate_pct",
        "flat_amount",
        "min_amount",
        "margin_pct",
        "tiers",
        "accelerators",
        "split_rules",
        "approval_matrix",
    }
    for key in required_fields:
        if key in data and data[key] is None:
            raise ValidationError(f"{key} cannot be null")
    fields = {
        "effective_from",
        "effective_to",
        "owner_id",
        "territory_id",
        "team",
        "rate_pct",
        "flat_amount",
        "min_amount",
        "cap_amount",
        "margin_pct",
        "tiers",
        "accelerators",
        "split_rules",
        "approval_matrix",
        "notes",
    }
    for key, value in data.items():
        if key in fields:
            setattr(version, key, value)
    _validate_version_values(
        effective_from=version.effective_from,
        effective_to=version.effective_to,
        rate_pct=version.rate_pct,
        flat_amount=version.flat_amount,
        min_amount=version.min_amount,
        cap_amount=version.cap_amount,
        margin_pct=version.margin_pct,
        tiers=version.tiers or [],
        split_rules=version.split_rules or [],
        approval_matrix=version.approval_matrix or [],
    )
    await _assert_no_version_overlap(
        db,
        require_tenant(user),
        version.plan_id,
        effective_from=version.effective_from,
        effective_to=version.effective_to,
        exclude_id=version.id,
    )
    await record_audit(
        db,
        user=user,
        action="version_update",
        module="crm",
        entity="CommissionPlanVersion",
        entity_id=version.id,
        changes=data,
    )
    await db.commit()
    await db.refresh(version)
    return version


async def activate_plan_version(
    db: AsyncSession, user: User, version_id: UUID
) -> CommissionPlanVersion:
    version = await _get_version(db, user, version_id)
    if version.status == "active":
        return version
    if version.status == "retired":
        raise ConflictError("Retired commission plan versions cannot be activated")
    await _assert_no_version_overlap(
        db,
        require_tenant(user),
        version.plan_id,
        effective_from=version.effective_from,
        effective_to=version.effective_to,
        exclude_id=version.id,
        statuses={"active"},
    )
    version.status = "active"
    version.activated_at = _now()
    await record_audit(
        db,
        user=user,
        action="version_activate",
        module="crm",
        entity="CommissionPlanVersion",
        entity_id=version.id,
        changes={"plan_id": str(version.plan_id), "version": version.version},
    )
    await db.commit()
    await db.refresh(version)
    return version


async def _select_plan_version(
    db: AsyncSession,
    tenant_id: UUID,
    deal: Deal,
    event_date: date,
    currency: str,
) -> Optional[CommissionPlanVersion]:
    plans = list(
        (
            await db.scalars(
                select(CommissionPlan).where(
                    CommissionPlan.tenant_id == tenant_id,
                    CommissionPlan.is_active.is_(True),
                    CommissionPlan.currency == currency,
                )
            )
        ).all()
    )
    plan_by_id = {plan.id: plan for plan in plans}
    if not plan_by_id:
        return None
    versions = list(
        (
            await db.scalars(
                select(CommissionPlanVersion).where(
                    CommissionPlanVersion.tenant_id == tenant_id,
                    CommissionPlanVersion.plan_id.in_(list(plan_by_id)),
                    CommissionPlanVersion.is_active.is_(True),
                    CommissionPlanVersion.status == "active",
                    CommissionPlanVersion.effective_from <= event_date,
                )
            )
        ).all()
    )
    candidates = []
    for version in versions:
        if version.effective_to is not None and event_date > version.effective_to:
            continue
        if version.owner_id is not None and version.owner_id != deal.owner_id:
            continue
        if version.territory_id is not None and version.territory_id != deal.territory_id:
            continue
        specificity = (
            1 if version.owner_id is not None else 0,
            1 if version.territory_id is not None else 0,
            version.effective_from,
            version.version,
        )
        candidates.append((specificity, version))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


async def _deal_basis_amount(
    db: AsyncSession, tenant_id: UUID, deal: Deal, version: CommissionPlanVersion
) -> Decimal:
    amount = _round2(deal.amount)
    plan = await db.get(CommissionPlan, version.plan_id)
    plan_currency = plan.currency if plan else "INR"
    basis = plan.basis if plan else "booked"
    if basis == "booked":
        return amount
    if basis == "margin":
        return _round2(amount * _decimal(version.margin_pct) / Decimal(100))
    handoff = await db.scalar(
        select(DealHandoff).where(
            DealHandoff.tenant_id == tenant_id, DealHandoff.deal_id == deal.id
        )
    )
    order_id = handoff.sales_order_id if handoff else None
    invoices: list[Invoice] = []
    if order_id is not None:
        invoices = list(
            (
                await db.scalars(
                    select(Invoice).where(
                        Invoice.tenant_id == tenant_id,
                        Invoice.source_order_id == order_id,
                        Invoice.status.in_(POSTED_INVOICE_STATUSES),
                    )
                )
            ).all()
        )
    else:
        invoices = list(
            (
                await db.scalars(
                    select(Invoice).where(
                        Invoice.tenant_id == tenant_id,
                        Invoice.customer_id == deal.linked_customer_id,
                        Invoice.status.in_(POSTED_INVOICE_STATUSES),
                    )
                )
            ).all()
        )
    invoices = [
        row for row in invoices if not row.currency or row.currency.upper() == plan_currency
    ]
    if basis == "invoiced":
        return _round2(
            sum(
                (
                    _round2((invoice.total or Decimal("0")) - (invoice.tax or Decimal("0")))
                    for invoice in invoices
                ),
                Decimal("0"),
            )
        )
    if not invoices:
        return Decimal("0")
    payments = list(
        (
            await db.scalars(
                select(Payment).where(
                    Payment.tenant_id == tenant_id,
                    Payment.invoice_id.in_([invoice.id for invoice in invoices]),
                )
            )
        ).all()
    )
    return _round2(sum((_round2(payment.amount) for payment in payments), Decimal("0")))


def calculate_tiered_commission(version: CommissionPlanVersion, basis: Decimal) -> Decimal:
    basis = _round2(basis)
    if basis <= 0:
        return Decimal("0.00")
    min_amount = _round2(version.min_amount)
    if basis < min_amount:
        return Decimal("0.00")
    base_rate = _decimal(version.rate_pct)
    tiers = sorted(
        [row for row in (version.tiers or []) if isinstance(row, dict)],
        key=lambda row: _decimal(row.get("from_amount", 0)),
    )
    total = Decimal("0")
    if tiers:
        for tier in tiers:
            from_amount = _decimal(tier.get("from_amount", 0))
            if basis <= from_amount:
                break
            to_raw = tier.get("to_amount")
            to_amount = _decimal(to_raw) if to_raw is not None else basis
            upper = min(basis, to_amount)
            band = upper - from_amount
            if band <= 0:
                continue
            rate = _decimal(tier.get("rate_pct", base_rate))
            accelerator = _decimal(tier.get("accelerator_pct", 0))
            total += band * (rate + accelerator) / Decimal(100)
            if tier.get("flat_amount") is not None:
                total += _decimal(tier.get("flat_amount"))
    else:
        total = basis * base_rate / Decimal(100) + _decimal(version.flat_amount)
    for accelerator in version.accelerators or []:
        if not isinstance(accelerator, dict):
            continue
        threshold = _decimal(
            accelerator.get("from_amount", accelerator.get("threshold_amount", 0))
        )
        if basis >= threshold:
            extra = _decimal(
                accelerator.get("extra_pct", accelerator.get("accelerator_pct", 0))
            )
            total += basis * extra / Decimal(100)
    if version.cap_amount is not None:
        cap = _round2(version.cap_amount)
        if cap >= 0 and total > cap:
            total = cap
    return _round2(total)


def _resolve_splits(
    version: CommissionPlanVersion, deal: Deal
) -> list[dict[str, Any]]:
    rules = [row for row in (version.split_rules or []) if isinstance(row, dict)]
    if not rules:
        if deal.owner_id is None:
            return []
        return [{"owner_id": deal.owner_id, "share_pct": Decimal("100"), "recipient_type": "owner"}]
    result = []
    for rule in rules:
        recipient_type = str(rule.get("recipient_type", "owner")).strip().lower()
        owner_id = rule.get("owner_id") or rule.get("recipient_owner_id")
        if recipient_type == "owner" and owner_id is None:
            owner_id = deal.owner_id
        owner_uuid = _parse_uuid(owner_id, "split rule owner_id")
        if owner_uuid is None:
            continue
        result.append(
            {
                "owner_id": owner_uuid,
                "share_pct": _decimal(rule.get("share_pct", 0)),
                "recipient_type": recipient_type,
            }
        )
    return result


async def calculate_plan_commissions(
    db: AsyncSession, tenant_id: UUID, deal: Deal
) -> Optional[list[Commission]]:
    event_date = _as_utc(deal.won_at).date() if deal.won_at else _now().date()
    currency = "INR"
    version = await _select_plan_version(db, tenant_id, deal, event_date, currency)
    if version is None:
        return None
    event_key = f"deal:{deal.id}:won"
    existing_event = await db.scalar(
        select(CommissionEvent).where(
            CommissionEvent.tenant_id == tenant_id,
            CommissionEvent.idempotency_key == event_key,
        )
    )
    if existing_event is not None:
        return list(
            (
                await db.scalars(
                    select(Commission).where(
                        Commission.tenant_id == tenant_id,
                        Commission.commission_event_id == existing_event.id,
                    )
                )
            ).all()
        )
    basis = await _deal_basis_amount(db, tenant_id, deal, version)
    plan = await db.get(CommissionPlan, version.plan_id)
    plan_currency = plan.currency if plan else currency
    event = CommissionEvent(
        tenant_id=tenant_id,
        created_by_id=deal.created_by_id,
        event_type="deal_won",
        source_type="Deal",
        source_id=deal.id,
        deal_id=deal.id,
        owner_id=deal.owner_id,
        event_date=event_date,
        basis_amount=basis,
        currency=plan_currency,
        plan_version_id=version.id,
        status="processed",
        idempotency_key=event_key,
        payload={
            "deal_id": str(deal.id),
            "plan_id": str(version.plan_id),
            "plan_version_id": str(version.id),
            "basis_type": plan.basis if plan else "booked",
            "amount": _money(deal.amount),
        },
    )
    db.add(event)
    await db.flush()
    if basis <= 0 or deal.owner_id is None:
        await db.flush()
        return []
    total = calculate_tiered_commission(version, basis)
    if total <= 0:
        await db.flush()
        return []
    recipients = _resolve_splits(version, deal)
    if not recipients:
        await db.flush()
        return []
    share_rows: list[tuple[dict[str, Any], Decimal]] = []
    allocated = Decimal("0")
    for recipient in recipients:
        share_amount = _round2(total * recipient["share_pct"] / Decimal(100))
        allocated += share_amount
        share_rows.append((recipient, share_amount))
    residual = _round2(total - allocated)
    if residual != 0 and share_rows:
        first_recipient, first_amount = share_rows[0]
        share_rows[0] = (first_recipient, first_amount + residual)
    created: list[Commission] = []
    for index, (recipient, share_amount) in enumerate(share_rows):
        key = f"event:{event.id}:recipient:{recipient['owner_id']}:{index}"
        existing = await db.scalar(
            select(Commission).where(
                Commission.tenant_id == tenant_id,
                Commission.idempotency_key == key,
            )
        )
        if existing is not None:
            created.append(existing)
            continue
        commission = Commission(
            tenant_id=tenant_id,
            created_by_id=deal.created_by_id,
            deal_id=deal.id,
            owner_id=recipient["owner_id"],
            rule_id=None,
            plan_version_id=version.id,
            commission_event_id=event.id,
            territory_id=deal.territory_id,
            basis_amount=basis,
            rate_pct=version.rate_pct,
            commission_amount=share_amount,
            status="calculated",
            event_type="deal_won",
            event_date=event_date,
            basis_type=plan.basis if plan else "booked",
            currency=plan_currency,
            split_pct=recipient["share_pct"],
            idempotency_key=key,
        )
        db.add(commission)
        created.append(commission)
    await db.flush()
    return created


async def update_commission_status_new(
    db: AsyncSession,
    user: User,
    commission_id: UUID,
    request: Any,
) -> Commission:
    tenant_id = require_tenant(user)
    commission = await db.scalar(
        select(Commission).where(
            Commission.id == commission_id, Commission.tenant_id == tenant_id
        )
    )
    if commission is None:
        raise NotFoundError("Commission not found")
    target = request.status.strip().lower()
    if target not in COMMISSION_TRANSITIONS:
        raise ValidationError("Unknown commission status")
    if commission.status == target:
        return commission
    if target not in COMMISSION_TRANSITIONS.get(commission.status, set()):
        raise ConflictError(f"Cannot move commission from {commission.status} to {target}")
    if target in {"approved", "payable", "paid"} and not user.is_superuser:
        if commission.owner_id == user.id:
            raise ForbiddenError(
                "Segregation of duties: a salesperson cannot approve or pay their own commission"
            )
    if target == "approved":
        await _assert_approval_matrix(db, user, commission)
    now = _now()
    reason = getattr(request, "reason", None)
    if target == "reversed" and not (reason or commission.reversal_reason):
        reason = "Reversed"
    commission.status = target
    if target == "approved":
        commission.approved_by_id = user.id
        commission.approved_at = now
    elif target in {"paid", "payable"} and target == "paid":
        commission.paid_at = now
    elif target == "reversed":
        commission.reversed_at = now
        commission.reversal_reason = reason
    await record_audit(
        db,
        user=user,
        action=target,
        module="crm",
        entity="Commission",
        entity_id=commission.id,
        changes={"status": target, "reason": reason},
    )
    await db.commit()
    await db.refresh(commission)
    return commission


async def _assert_approval_matrix(
    db: AsyncSession, user: User, commission: Commission
) -> None:
    if commission.plan_version_id is None or user.is_superuser:
        return
    version = await db.get(CommissionPlanVersion, commission.plan_version_id)
    if version is None or not version.approval_matrix:
        return
    amount = abs(_round2(commission.commission_amount))
    required: list[str] = []
    for bracket in version.approval_matrix:
        if not isinstance(bracket, dict):
            continue
        min_amount = _decimal(bracket.get("min_amount", 0))
        max_raw = bracket.get("max_amount")
        max_amount = _decimal(max_raw) if max_raw is not None else None
        if amount >= min_amount and (max_amount is None or amount <= max_amount):
            required = list(
                bracket.get("required_any") or bracket.get("required_permissions") or []
            )
            break
    if not required:
        return
    if not any(user.has_permission(code) for code in required):
        raise ForbiddenError(
            "Approval matrix requires one of: " + ", ".join(required)
        )


async def create_refund_clawback(
    db: AsyncSession, user: User, payload: CommissionRefundCreate
) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    refund_amount = _round2(payload.amount)
    if refund_amount <= 0:
        raise ValidationError("Refund amount must be greater than zero")
    reason = payload.reason.strip()
    if len(reason) < 3:
        raise ValidationError("A refund or credit reason is required")
    currency = _normalize_currency(payload.currency)
    if payload.commission_id is None and payload.deal_id is None:
        raise ValidationError("Either commission_id or deal_id is required")
    query = select(Commission).where(
        Commission.tenant_id == tenant_id,
        Commission.commission_amount > 0,
        Commission.event_type.not_in(["refund_clawback", "manual_adjustment", "dispute_adjustment"]),
    )
    if payload.commission_id is not None:
        query = query.where(Commission.id == payload.commission_id)
    else:
        query = query.where(Commission.deal_id == payload.deal_id)
    originals = list((await db.scalars(query)).all())
    if not originals:
        raise NotFoundError("Commission not found")
    if payload.commission_id is not None:
        if not originals:
            raise NotFoundError("Commission not found")
    for original in originals:
        if original.currency != currency:
            raise ValidationError(
                f"Refund currency {currency} does not match commission currency {original.currency}"
            )
    event_date = payload.event_date or _now().date()
    target_ref = payload.commission_id or payload.deal_id or originals[0].deal_id
    event_key = (
        payload.idempotency_key
        or (f"refund:source:{payload.source_id}:target:{target_ref}" if payload.source_id else None)
        or f"refund:{uuid4()}"
    )
    existing_event = await db.scalar(
        select(CommissionEvent).where(
            CommissionEvent.tenant_id == tenant_id,
            CommissionEvent.idempotency_key == event_key,
        )
    )
    if existing_event is not None:
        rows = list(
            (
                await db.scalars(
                    select(Commission).where(
                        Commission.tenant_id == tenant_id,
                        Commission.parent_commission_id.in_([row.id for row in originals]),
                        Commission.event_type == "refund_clawback",
                    )
                )
            ).all()
        )
        return {
            "event_id": existing_event.id,
            "clawbacks": rows,
            "reversed": [row for row in originals if row.status == "reversed"],
        }
    deal_id = payload.deal_id or originals[0].deal_id
    event = CommissionEvent(
        tenant_id=tenant_id,
        created_by_id=user.id,
        event_type="refund",
        source_type="Refund",
        source_id=payload.source_id,
        deal_id=deal_id,
        event_date=event_date,
        basis_amount=refund_amount,
        currency=currency,
        status="processed",
        idempotency_key=event_key,
        payload={
            "amount": _money(refund_amount),
            "reason": reason,
            "commission_ids": [str(row.id) for row in originals],
        },
    )
    db.add(event)
    await db.flush()
    clawbacks: list[Commission] = []
    reversed_rows: list[Commission] = []
    now = _now()
    for original in originals:
        if original.status == "reversed":
            continue
        applied = min(refund_amount, original.basis_amount or Decimal("0"))
        full = original.basis_amount and applied >= original.basis_amount
        if full and original.status != "paid":
            original.status = "reversed"
            original.reversed_at = now
            original.reversal_reason = reason
            reversed_rows.append(original)
            continue
        if payload.clawback_amount is not None:
            clawback_total = _round2(payload.clawback_amount)
        elif original.basis_amount and original.basis_amount > 0:
            ratio = applied / original.basis_amount
            clawback_total = _round2(original.commission_amount * ratio)
        else:
            clawback_total = _round2(original.commission_amount)
        if clawback_total <= 0:
            continue
        key = f"clawback:event:{event.id}:commission:{original.id}"
        existing = await db.scalar(
            select(Commission).where(
                Commission.tenant_id == tenant_id,
                Commission.idempotency_key == key,
            )
        )
        if existing is not None:
            clawbacks.append(existing)
            continue
        row = Commission(
            tenant_id=tenant_id,
            created_by_id=user.id,
            deal_id=original.deal_id,
            owner_id=original.owner_id,
            rule_id=original.rule_id,
            plan_version_id=original.plan_version_id,
            commission_event_id=event.id,
            parent_commission_id=original.id,
            territory_id=original.territory_id,
            basis_amount=applied,
            rate_pct=original.rate_pct,
            commission_amount=-clawback_total,
            status="pending",
            event_type="refund_clawback",
            event_date=event_date,
            basis_type=original.basis_type,
            currency=original.currency,
            split_pct=original.split_pct,
            idempotency_key=key,
        )
        db.add(row)
        clawbacks.append(row)
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="refund_clawback",
        module="crm",
        entity="CommissionEvent",
        entity_id=event.id,
        changes={
            "amount": _money(refund_amount),
            "reason": reason,
            "clawback_count": len(clawbacks),
            "reversed_count": len(reversed_rows),
        },
    )
    await db.commit()
    for row in clawbacks:
        await db.refresh(row)
    return {
        "event_id": event.id,
        "clawbacks": clawbacks,
        "reversed": reversed_rows,
    }


async def create_manual_adjustment(
    db: AsyncSession, user: User, payload: CommissionAdjustmentCreate
) -> Commission:
    tenant_id = require_tenant(user)
    amount = _round2(payload.amount)
    if amount == 0:
        raise ValidationError("Commission adjustment amount must be non-zero")
    reason = payload.reason.strip()
    if len(reason) < 3:
        raise ValidationError("An adjustment reason is required")
    currency = _normalize_currency(payload.currency)
    deal_id = payload.deal_id
    parent_id = None
    if payload.commission_id is not None:
        parent = await db.scalar(
            select(Commission).where(
                Commission.id == payload.commission_id, Commission.tenant_id == tenant_id
            )
        )
        if parent is None:
            raise NotFoundError("Commission not found")
        parent_id = parent.id
        deal_id = deal_id or parent.deal_id
        if parent.currency and parent.currency != currency and "currency" not in payload.model_fields_set:
            currency = parent.currency
    key = payload.idempotency_key or f"adjustment:{uuid4()}"
    existing = await db.scalar(
        select(Commission).where(
            Commission.tenant_id == tenant_id, Commission.idempotency_key == key
        )
    )
    if existing is not None:
        return existing
    row = Commission(
        tenant_id=tenant_id,
        created_by_id=user.id,
        deal_id=deal_id,
        owner_id=payload.owner_id,
        parent_commission_id=parent_id,
        basis_amount=Decimal("0"),
        rate_pct=Decimal("0"),
        commission_amount=amount,
        status="pending",
        event_type="manual_adjustment",
        event_date=payload.event_date or _now().date(),
        basis_type="adjustment",
        currency=currency,
        split_pct=Decimal("100"),
        reversal_reason=reason,
        idempotency_key=key,
    )
    db.add(row)
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="adjustment_create",
        module="crm",
        entity="Commission",
        entity_id=row.id,
        changes={
            "owner_id": str(payload.owner_id),
            "amount": _money(amount),
            "reason": reason,
            "parent_commission_id": str(parent_id) if parent_id else None,
        },
    )
    await db.commit()
    await db.refresh(row)
    return row


async def create_dispute(
    db: AsyncSession, user: User, commission_id: UUID, payload: CommissionDisputeCreate
) -> CommissionDispute:
    tenant_id = require_tenant(user)
    commission = await db.scalar(
        select(Commission).where(
            Commission.id == commission_id, Commission.tenant_id == tenant_id
        )
    )
    if commission is None:
        raise NotFoundError("Commission not found")
    reason = payload.reason.strip()
    if len(reason) < 3:
        raise ValidationError("A dispute reason is required")
    dispute = CommissionDispute(
        tenant_id=tenant_id,
        created_by_id=user.id,
        commission_id=commission.id,
        raised_by_id=user.id,
        reason=reason,
        requested_amount=payload.requested_amount,
        status="open",
        opened_at=_now(),
    )
    db.add(dispute)
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="dispute_open",
        module="crm",
        entity="CommissionDispute",
        entity_id=dispute.id,
        changes={"commission_id": str(commission.id), "reason": reason},
    )
    await db.commit()
    await db.refresh(dispute)
    return dispute


async def resolve_dispute(
    db: AsyncSession,
    user: User,
    dispute_id: UUID,
    payload: CommissionDisputeResolve,
) -> CommissionDispute:
    tenant_id = require_tenant(user)
    dispute = await db.scalar(
        select(CommissionDispute).where(
            CommissionDispute.id == dispute_id,
            CommissionDispute.tenant_id == tenant_id,
        )
    )
    if dispute is None:
        raise NotFoundError("Commission dispute not found")
    if dispute.status != "open":
        raise ConflictError("Commission dispute is already resolved")
    if dispute.raised_by_id == user.id and not user.is_superuser:
        raise ForbiddenError(
            "Segregation of duties: the dispute raiser cannot resolve their own dispute"
        )
    commission = await db.get(Commission, dispute.commission_id)
    if commission is None:
        raise NotFoundError("Commission not found")
    dispute.status = payload.status
    dispute.resolution_notes = payload.resolution_notes.strip()
    dispute.resolved_by_id = user.id
    dispute.resolved_at = _now()
    adjustment = None
    if payload.status == "accepted" and payload.adjustment_amount not in (None, 0):
        adjustment_amount = _round2(payload.adjustment_amount)
        if adjustment_amount != 0:
            key = f"dispute:{dispute.id}:adjustment"
            existing = await db.scalar(
                select(Commission).where(
                    Commission.tenant_id == tenant_id, Commission.idempotency_key == key
                )
            )
            if existing is not None:
                adjustment = existing
            else:
                adjustment = Commission(
                    tenant_id=tenant_id,
                    created_by_id=user.id,
                    deal_id=commission.deal_id,
                    owner_id=commission.owner_id,
                    plan_version_id=commission.plan_version_id,
                    parent_commission_id=commission.id,
                    basis_amount=Decimal("0"),
                    rate_pct=Decimal("0"),
                    commission_amount=adjustment_amount,
                    status="pending",
                    event_type="dispute_adjustment",
                    event_date=_now().date(),
                    basis_type="adjustment",
                    currency=commission.currency,
                    split_pct=Decimal("100"),
                    reversal_reason=dispute.resolution_notes,
                    idempotency_key=key,
                )
                db.add(adjustment)
        dispute.adjustment_amount = adjustment_amount
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="dispute_resolve",
        module="crm",
        entity="CommissionDispute",
        entity_id=dispute.id,
        changes={
            "status": dispute.status,
            "notes": dispute.resolution_notes,
            "adjustment_id": str(adjustment.id) if adjustment else None,
        },
    )
    await db.commit()
    await db.refresh(dispute)
    return dispute


async def list_disputes(
    db: AsyncSession, user: User, *, commission_id: Optional[UUID] = None, status: Optional[str] = None
) -> list[CommissionDispute]:
    query = select(CommissionDispute).where(
        CommissionDispute.tenant_id == require_tenant(user)
    )
    if commission_id is not None:
        query = query.where(CommissionDispute.commission_id == commission_id)
    if status is not None:
        query = query.where(CommissionDispute.status == status)
    query = query.order_by(CommissionDispute.opened_at.desc())
    return list((await db.scalars(query)).all())


async def create_payout_batch(
    db: AsyncSession, user: User, payload: PayoutBatchCreate
) -> CommissionPayoutBatch:
    tenant_id = require_tenant(user)
    if payload.period_end < payload.period_start:
        raise ValidationError("Payout period_end cannot be before period_start")
    currency = _normalize_currency(payload.currency)
    if payload.idempotency_key:
        existing = await db.scalar(
            select(CommissionPayoutBatch).where(
                CommissionPayoutBatch.tenant_id == tenant_id,
                CommissionPayoutBatch.idempotency_key == payload.idempotency_key,
            )
        )
        if existing is not None:
            return await get_payout_batch(db, user, existing.id)
    if payload.payroll_run_id is not None:
        run = await db.scalar(
            select(PayrollRun).where(
                PayrollRun.id == payload.payroll_run_id,
                PayrollRun.tenant_id == tenant_id,
            )
        )
        if run is None:
            raise NotFoundError("Payroll run not found")
    query = select(Commission).where(
        Commission.tenant_id == tenant_id,
        Commission.currency == currency,
        Commission.status.in_(["approved", "payable"]),
        Commission.payout_batch_id.is_(None),
    )
    if payload.commission_ids:
        query = query.where(Commission.id.in_(payload.commission_ids))
    else:
        query = query.where(
            Commission.event_date.is_not(None),
            Commission.event_date >= payload.period_start,
            Commission.event_date <= payload.period_end,
        )
    commissions = list(
        (await db.scalars(query.order_by(Commission.created_at))).all()
    )
    if payload.commission_ids:
        found = {row.id for row in commissions}
        missing = [str(cid) for cid in payload.commission_ids if cid not in found]
        if missing:
            raise ValidationError(
                "Commission ids are not approved payable or are already batched: "
                + ", ".join(missing)
            )
    if not commissions:
        raise ValidationError("No approved payable commissions found for this payout batch")
    total = sum((_round2(row.commission_amount) for row in commissions), Decimal("0"))
    batch = CommissionPayoutBatch(
        tenant_id=tenant_id,
        created_by_id=user.id,
        batch_number=f"CPB-{uuid4().hex[:10].upper()}",
        period_start=payload.period_start,
        period_end=payload.period_end,
        currency=currency,
        status="draft",
        total_amount=total,
        item_count=len(commissions),
        idempotency_key=payload.idempotency_key,
        payroll_run_id=payload.payroll_run_id,
        notes=payload.notes,
    )
    db.add(batch)
    await db.flush()
    for commission in commissions:
        commission.payout_batch_id = batch.id
        item = CommissionPayoutItem(
            tenant_id=tenant_id,
            created_by_id=user.id,
            batch_id=batch.id,
            commission_id=commission.id,
            owner_id=commission.owner_id,
            amount=_round2(commission.commission_amount),
            status="pending",
            payroll_export_ref=batch.batch_number,
        )
        db.add(item)
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="payout_batch_create",
        module="crm",
        entity="CommissionPayoutBatch",
        entity_id=batch.id,
        changes={
            "batch_number": batch.batch_number,
            "total_amount": _money(total),
            "item_count": batch.item_count,
        },
    )
    await db.commit()
    await db.refresh(batch)
    return await get_payout_batch(db, user, batch.id)


async def get_payout_batch(
    db: AsyncSession, user: User, batch_id: UUID
) -> CommissionPayoutBatch:
    batch = await db.scalar(
        select(CommissionPayoutBatch).where(
            CommissionPayoutBatch.id == batch_id,
            CommissionPayoutBatch.tenant_id == require_tenant(user),
        )
    )
    if batch is None:
        raise NotFoundError("Commission payout batch not found")
    items = list(
        (
            await db.scalars(
                select(CommissionPayoutItem)
                .where(
                    CommissionPayoutItem.tenant_id == batch.tenant_id,
                    CommissionPayoutItem.batch_id == batch.id,
                )
                .order_by(CommissionPayoutItem.created_at)
            )
        ).all()
    )
    batch.items = items  # type: ignore[attr-defined]
    return batch


async def list_payout_batches(
    db: AsyncSession,
    user: User,
    *,
    status: Optional[str] = None,
    limit: int = 100,
) -> list[CommissionPayoutBatch]:
    query = select(CommissionPayoutBatch).where(
        CommissionPayoutBatch.tenant_id == require_tenant(user)
    )
    if status is not None:
        query = query.where(CommissionPayoutBatch.status == status)
    query = query.order_by(CommissionPayoutBatch.created_at.desc()).limit(max(1, min(limit, 500)))
    batches = list((await db.scalars(query)).all())
    for batch in batches:
        batch.items = list(  # type: ignore[attr-defined]
            (
                await db.scalars(
                    select(CommissionPayoutItem).where(
                        CommissionPayoutItem.tenant_id == batch.tenant_id,
                        CommissionPayoutItem.batch_id == batch.id,
                    )
                )
            ).all()
        )
    return batches


async def approve_payout_batch(
    db: AsyncSession, user: User, batch_id: UUID
) -> CommissionPayoutBatch:
    batch = await get_payout_batch(db, user, batch_id)
    if batch.status == "approved":
        return batch
    if batch.status != "draft":
        raise ConflictError("Only draft payout batches can be approved")
    items = batch.items  # type: ignore[attr-defined]
    if not user.is_superuser and any(item.owner_id == user.id for item in items):
        raise ForbiddenError(
            "Segregation of duties: a beneficiary cannot approve their own payout batch"
        )
    batch.status = "approved"
    batch.approved_by_id = user.id
    batch.approved_at = _now()
    await record_audit(
        db,
        user=user,
        action="payout_batch_approve",
        module="crm",
        entity="CommissionPayoutBatch",
        entity_id=batch.id,
        changes={"batch_number": batch.batch_number, "total_amount": _money(batch.total_amount)},
    )
    await db.commit()
    return await get_payout_batch(db, user, batch.id)


async def post_payout_batch(
    db: AsyncSession, user: User, batch_id: UUID, payload: PayoutBatchPost
) -> CommissionPayoutBatch:
    tenant_id = require_tenant(user)
    batch = await get_payout_batch(db, user, batch_id)
    if batch.status == "posted":
        return batch
    if batch.status != "approved":
        raise ConflictError("Payout batch must be approved before posting")
    items = batch.items  # type: ignore[attr-defined]
    if not user.is_superuser and any(item.owner_id == user.id for item in items):
        raise ForbiddenError(
            "Segregation of duties: a beneficiary cannot post their own payout batch"
        )
    if payload.payroll_run_id is not None:
        run = await db.scalar(
            select(PayrollRun).where(
                PayrollRun.id == payload.payroll_run_id,
                PayrollRun.tenant_id == tenant_id,
            )
        )
        if run is None:
            raise NotFoundError("Payroll run not found")
        batch.payroll_run_id = run.id
    owner_ids = {item.owner_id for item in items if item.owner_id is not None}
    employees: dict[UUID, Employee] = {}
    if owner_ids:
        for employee in (
            await db.scalars(
                select(Employee).where(
                    Employee.tenant_id == tenant_id,
                    Employee.user_id.in_(list(owner_ids)),
                    Employee.is_active.is_(True),
                )
            )
        ).all():
            if employee.user_id is not None and employee.user_id not in employees:
                employees[employee.user_id] = employee
    now = _now()
    reference = batch.payroll_reference or f"PAY-{batch.batch_number}"
    export_rows = []
    commission_ids = [item.commission_id for item in items]
    commissions = {
        row.id: row
        for row in (
            await db.scalars(
                select(Commission).where(
                    Commission.tenant_id == tenant_id,
                    Commission.id.in_(commission_ids),
                )
            )
        ).all()
    }
    for item in items:
        employee = employees.get(item.owner_id) if item.owner_id else None
        commission = commissions.get(item.commission_id)
        export_rows.append(
            {
                "item_id": str(item.id),
                "commission_id": str(item.commission_id),
                "owner_id": str(item.owner_id) if item.owner_id else None,
                "employee_id": str(employee.id) if employee else None,
                "employee_code": employee.employee_code if employee else None,
                "amount": _money(item.amount),
                "currency": batch.currency,
                "payroll_reference": reference,
                "event_type": commission.event_type if commission else None,
                "deal_id": str(commission.deal_id) if commission and commission.deal_id else None,
            }
        )
        item.status = "posted"
        item.payroll_export_ref = reference
        if commission is not None and commission.status not in {"reversed"}:
            commission.status = "paid"
            commission.paid_at = now
            commission.payout_batch_id = batch.id
    batch.status = "posted"
    batch.posted_by_id = user.id
    batch.posted_at = now
    batch.payroll_reference = reference
    batch.payroll_export = {
        "batch_id": str(batch.id),
        "batch_number": batch.batch_number,
        "payroll_reference": reference,
        "payroll_run_id": str(batch.payroll_run_id) if batch.payroll_run_id else None,
        "currency": batch.currency,
        "total_amount": _money(batch.total_amount),
        "exported_at": now.isoformat(),
        "rows": export_rows,
    }
    if payload.notes:
        batch.notes = f"{batch.notes}\n{payload.notes}".strip() if batch.notes else payload.notes
    await enqueue_outbox(
        db,
        tenant_id,
        "commission.payout.posted",
        entity_type="CommissionPayoutBatch",
        entity_id=batch.id,
        payload={
            "batch_id": str(batch.id),
            "batch_number": batch.batch_number,
            "payroll_reference": reference,
            "payroll_run_id": str(batch.payroll_run_id) if batch.payroll_run_id else None,
            "total_amount": _money(batch.total_amount),
            "currency": batch.currency,
            "item_count": batch.item_count,
        },
    )
    await record_audit(
        db,
        user=user,
        action="payout_batch_post",
        module="crm",
        entity="CommissionPayoutBatch",
        entity_id=batch.id,
        changes={
            "batch_number": batch.batch_number,
            "payroll_reference": reference,
            "total_amount": _money(batch.total_amount),
            "idempotency_key": payload.idempotency_key,
        },
    )
    await db.commit()
    return await get_payout_batch(db, user, batch.id)


async def commission_statement(
    db: AsyncSession,
    user: User,
    owner_id: UUID,
    *,
    period_start: Optional[date] = None,
    period_end: Optional[date] = None,
    currency: Optional[str] = None,
) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    normalized_currency = _normalize_currency(currency) if currency else None
    commission_rows = list(
        (
            await db.scalars(
                select(Commission)
                .where(
                    Commission.tenant_id == tenant_id,
                    Commission.owner_id == owner_id,
                )
                .order_by(Commission.event_date, Commission.created_at)
            )
        ).all()
    )
    filtered = []
    for row in commission_rows:
        row_date = row.event_date or _as_utc(row.created_at).date()
        if period_start is not None and row_date < period_start:
            continue
        if period_end is not None and row_date > period_end:
            continue
        if normalized_currency is not None and row.currency != normalized_currency:
            continue
        filtered.append(row)
    batch_ids = {row.payout_batch_id for row in filtered if row.payout_batch_id is not None}
    batches = {}
    if batch_ids:
        batches = {
            row.id: row
            for row in (
                await db.scalars(
                    select(CommissionPayoutBatch).where(
                        CommissionPayoutBatch.tenant_id == tenant_id,
                        CommissionPayoutBatch.id.in_(list(batch_ids)),
                    )
                )
            ).all()
        }
    totals: dict[str, Decimal] = {}
    lines = []
    running = Decimal("0")
    for row in filtered:
        row_date = row.event_date or _as_utc(row.created_at).date()
        amount = _round2(row.commission_amount)
        running += amount
        totals[row.status] = totals.get(row.status, Decimal("0")) + amount
        batch = batches.get(row.payout_batch_id) if row.payout_batch_id else None
        lines.append(
            {
                "commission_id": str(row.id),
                "deal_id": str(row.deal_id) if row.deal_id else None,
                "event_type": row.event_type,
                "event_date": row_date.isoformat(),
                "basis_amount": _money(row.basis_amount),
                "rate_pct": str(row.rate_pct),
                "split_pct": str(row.split_pct),
                "commission_amount": _money(amount),
                "currency": row.currency,
                "status": row.status,
                "payout_batch_id": str(row.payout_batch_id) if row.payout_batch_id else None,
                "payroll_reference": batch.payroll_reference if batch else None,
                "running_balance": _money(running),
                "reversal_reason": row.reversal_reason,
            }
        )
    net_total = sum((_round2(row.commission_amount) for row in filtered), Decimal("0"))
    currencies = sorted({row.currency for row in filtered})
    return {
        "owner_id": owner_id,
        "period_start": period_start,
        "period_end": period_end,
        "currency": normalized_currency or (currencies[0] if len(currencies) == 1 else None),
        "currencies": currencies,
        "lines": lines,
        "totals_by_status": {key: _money(value) for key, value in sorted(totals.items())},
        "net_total": _money(net_total),
    }


async def commission_reconciliation(
    db: AsyncSession,
    user: User,
    *,
    period_start: Optional[date] = None,
    period_end: Optional[date] = None,
    currency: Optional[str] = None,
) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    normalized_currency = _normalize_currency(currency) if currency else None
    commissions = list(
        (
            await db.scalars(
                select(Commission).where(Commission.tenant_id == tenant_id)
            )
        ).all()
    )
    filtered = []
    for row in commissions:
        row_date = row.event_date or _as_utc(row.created_at).date()
        if period_start is not None and row_date < period_start:
            continue
        if period_end is not None and row_date > period_end:
            continue
        if normalized_currency is not None and row.currency != normalized_currency:
            continue
        filtered.append(row)
    status_totals: dict[str, Decimal] = {}
    status_counts: dict[str, int] = {}
    for row in filtered:
        status_totals[row.status] = status_totals.get(row.status, Decimal("0")) + _round2(
            row.commission_amount
        )
        status_counts[row.status] = status_counts.get(row.status, 0) + 1
    batches = list(
        (
            await db.scalars(
                select(CommissionPayoutBatch).where(
                    CommissionPayoutBatch.tenant_id == tenant_id,
                    CommissionPayoutBatch.status == "posted",
                )
            )
        ).all()
    )
    batch_rows = []
    for batch in batches:
        if normalized_currency is not None and batch.currency != normalized_currency:
            continue
        items = list(
            (
                await db.scalars(
                    select(CommissionPayoutItem).where(
                        CommissionPayoutItem.tenant_id == tenant_id,
                        CommissionPayoutItem.batch_id == batch.id,
                    )
                )
            ).all()
        )
        item_total = sum((_round2(item.amount) for item in items), Decimal("0"))
        batch_rows.append(
            {
                "batch_id": str(batch.id),
                "batch_number": batch.batch_number,
                "payroll_reference": batch.payroll_reference,
                "total_amount": _money(batch.total_amount),
                "item_total": _money(item_total),
                "item_count": len(items),
                "balanced": _round2(batch.total_amount) == _round2(item_total),
                "payroll_run_id": str(batch.payroll_run_id) if batch.payroll_run_id else None,
                "posted_at": batch.posted_at.isoformat() if batch.posted_at else None,
            }
        )
    unbatched_paid = sum(
        (
            _round2(row.commission_amount)
            for row in filtered
            if row.status == "paid" and row.payout_batch_id is None
        ),
        Decimal("0"),
    )
    return {
        "period_start": period_start,
        "period_end": period_end,
        "currency": normalized_currency,
        "commission_count": len(filtered),
        "status_totals": {key: _money(value) for key, value in sorted(status_totals.items())},
        "status_counts": status_counts,
        "net_total": _money(
            sum((_round2(row.commission_amount) for row in filtered), Decimal("0"))
        ),
        "payout_batches": batch_rows,
        "batch_total": _money(sum((Decimal(row["total_amount"]) for row in batch_rows), Decimal("0"))),
        "unbatched_paid_amount": _money(unbatched_paid),
        "balanced": all(row["balanced"] for row in batch_rows),
    }


async def commission_audit_export(
    db: AsyncSession,
    user: User,
    *,
    period_start: Optional[date] = None,
    period_end: Optional[date] = None,
    currency: Optional[str] = None,
) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    normalized_currency = _normalize_currency(currency) if currency else None
    rows = list(
        (
            await db.scalars(
                select(Commission)
                .where(Commission.tenant_id == tenant_id)
                .order_by(Commission.event_date, Commission.created_at)
            )
        ).all()
    )
    export_rows = []
    for row in rows:
        row_date = row.event_date or _as_utc(row.created_at).date()
        if period_start is not None and row_date < period_start:
            continue
        if period_end is not None and row_date > period_end:
            continue
        if normalized_currency is not None and row.currency != normalized_currency:
            continue
        export_rows.append(
            {
                "id": str(row.id),
                "deal_id": str(row.deal_id) if row.deal_id else None,
                "owner_id": str(row.owner_id) if row.owner_id else None,
                "event_type": row.event_type,
                "event_date": row_date.isoformat(),
                "basis_type": row.basis_type,
                "basis_amount": _money(row.basis_amount),
                "rate_pct": str(row.rate_pct),
                "split_pct": str(row.split_pct),
                "commission_amount": _money(row.commission_amount),
                "status": row.status,
                "currency": row.currency,
                "plan_version_id": str(row.plan_version_id) if row.plan_version_id else None,
                "commission_event_id": (
                    str(row.commission_event_id) if row.commission_event_id else None
                ),
                "parent_commission_id": (
                    str(row.parent_commission_id) if row.parent_commission_id else None
                ),
                "payout_batch_id": str(row.payout_batch_id) if row.payout_batch_id else None,
                "reversal_reason": row.reversal_reason,
                "idempotency_key": row.idempotency_key,
                "created_at": row.created_at.isoformat(),
            }
        )
    return {
        "generated_at": _now().isoformat(),
        "period_start": period_start,
        "period_end": period_end,
        "currency": normalized_currency,
        "row_count": len(export_rows),
        "rows": export_rows,
    }
