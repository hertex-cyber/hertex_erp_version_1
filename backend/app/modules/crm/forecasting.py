"""Sales forecasting, immutable snapshots, adjustments and accuracy reporting."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.exceptions import ValidationError
from app.modules.crm.forecasting_models import ForecastAdjustment, ForecastSnapshot
from app.modules.crm.forecasting_schemas import (
    ForecastAdjustmentCreate,
    ForecastSnapshotCreate,
)
from app.modules.crm.models import Activity, Deal, DealHandoff, Stage
from app.modules.crm.service import require_tenant
from app.modules.finance.models import Invoice, Payment
from app.modules.identity.models import User
from app.modules.inventory.models import Product, StockMove
from app.modules.sales.models import SalesOrder, SalesOrderLine

FORECAST_COMMIT_VERSION = "forecast_commit_v1"
COMMIT_PROBABILITY = 75
BEST_CASE_PROBABILITY = 50
ACTIVITY_WINDOW_DAYS = 30
FORECAST_CATEGORIES = ("committed", "best_case", "pipeline")
SCOPE_TYPES = {"company", "owner", "territory", "team"}
OPEN_ORDER_STATUSES = {"confirmed", "fulfilled"}
POSTED_INVOICE_STATUSES = {"sent", "approved", "partially_paid", "paid", "overdue"}
COMMIT_CRITERIA = {
    "version": FORECAST_COMMIT_VERSION,
    "probability_min": COMMIT_PROBABILITY,
    "requires_expected_close_date_in_period": True,
    "requires_next_step": True,
    "requires_recent_activity_days": ACTIVITY_WINDOW_DAYS,
    "requires_owner": True,
    "requires_positive_amount": True,
    "best_case_probability_min": BEST_CASE_PROBABILITY,
}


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


def _validate_period(period_start: date, period_end: date) -> None:
    if period_end < period_start:
        raise ValidationError("Forecast period_end cannot be before period_start")
    if (period_end - period_start).days > 366:
        raise ValidationError("Forecast period cannot exceed 366 days")


def _validate_scope(
    scope_type: str,
    owner_id: Optional[UUID],
    territory_id: Optional[UUID],
    team: Optional[str],
) -> tuple[str, Optional[str]]:
    normalized = (scope_type or "company").strip().lower()
    if normalized not in SCOPE_TYPES:
        raise ValidationError(f"Unsupported forecast scope_type: {scope_type}")
    team_value = team.strip() if isinstance(team, str) and team.strip() else None
    if normalized == "owner" and owner_id is None:
        raise ValidationError("owner_id is required for owner forecast scope")
    if normalized == "territory" and territory_id is None:
        raise ValidationError("territory_id is required for territory forecast scope")
    if normalized == "team" and team_value is None:
        raise ValidationError("team is required for team forecast scope")
    return normalized, team_value


def _normalize_currency(value: Optional[str]) -> str:
    currency = (value or "INR").strip().upper()
    if not currency or len(currency) > 10:
        raise ValidationError("A valid currency code is required")
    return currency


def _scope_filters(
    user: User,
    scope_type: str,
    owner_id: Optional[UUID],
    territory_id: Optional[UUID],
    team: Optional[str],
) -> tuple[list[Any], list[dict[str, Any]]]:
    tenant_id = require_tenant(user)
    filters: list[Any] = [Deal.tenant_id == tenant_id, Deal.is_active.is_(True)]
    warnings: list[dict[str, Any]] = []
    if scope_type == "owner" and owner_id is not None:
        filters.append(Deal.owner_id == owner_id)
    elif owner_id is not None:
        filters.append(Deal.owner_id == owner_id)
    if scope_type == "territory" and territory_id is not None:
        filters.append(Deal.territory_id == territory_id)
    elif territory_id is not None:
        filters.append(Deal.territory_id == territory_id)
    if scope_type == "team":
        warnings.append(
            {
                "code": "team_scope_unmapped",
                "severity": "info",
                "message": f"Team scope '{team}' is recorded as a label; no team membership model is configured, so company deals are included.",
            }
        )
    return filters, warnings


def _warning(
    code: str,
    message: str,
    *,
    deal_id: Optional[UUID] = None,
    severity: str = "warning",
    entity_id: Optional[UUID] = None,
    entity_type: Optional[str] = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {"code": code, "severity": severity, "message": message}
    if deal_id is not None:
        row["deal_id"] = str(deal_id)
    if entity_id is not None:
        row["entity_id"] = str(entity_id)
    if entity_type is not None:
        row["entity_type"] = entity_type
    return row


def _dedupe_warnings(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    result: list[dict[str, Any]] = []
    for row in rows:
        key = (row.get("code"), row.get("deal_id"), row.get("entity_id"), row.get("message"))
        if key in seen:
            continue
        seen.add(key)
        result.append(row)
    return result


async def _activity_recency(
    db: AsyncSession, tenant_id: UUID, deal_ids: list[UUID], as_of: datetime
) -> dict[UUID, datetime]:
    if not deal_ids:
        return {}
    rows = list(
        (
            await db.scalars(
                select(Activity).where(
                    Activity.tenant_id == tenant_id,
                    Activity.related_entity == "deal",
                    Activity.related_id.in_(deal_ids),
                    Activity.status != "cancelled",
                )
            )
        ).all()
    )
    recent: dict[UUID, datetime] = {}
    for row in rows:
        stamps = [
            _as_utc(value)
            for value in (row.completed_at, row.due_at, row.created_at)
            if value is not None
        ]
        stamps = [stamp for stamp in stamps if stamp is not None and stamp <= as_of]
        if not stamps:
            continue
        latest = max(stamps)
        if row.related_id and (row.related_id not in recent or latest > recent[row.related_id]):
            recent[row.related_id] = latest
    return recent


async def _forecast_actuals(
    db: AsyncSession,
    user: User,
    *,
    period_start: date,
    period_end: date,
    as_of: datetime,
    scope_type: str,
    owner_id: Optional[UUID],
    territory_id: Optional[UUID],
    currency: str,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    tenant_id = require_tenant(user)
    warnings: list[dict[str, Any]] = []
    risks: list[dict[str, Any]] = []

    deals = list(
        (
            await db.scalars(
                select(Deal).where(Deal.tenant_id == tenant_id, Deal.is_active.is_(True))
            )
        ).all()
    )
    deal_by_id = {deal.id: deal for deal in deals}

    def scope_matches(deal: Optional[Deal]) -> bool:
        if scope_type == "team":
            return deal is not None or True
        if deal is None:
            return False
        if (scope_type == "owner" or owner_id) and owner_id is not None and deal.owner_id != owner_id:
            return False
        if (
            (scope_type == "territory" or territory_id)
            and territory_id is not None
            and deal.territory_id != territory_id
        ):
            return False
        return True

    won_deals = []
    for deal in deals:
        won_at = _as_utc(deal.won_at)
        if won_at is None:
            continue
        won_date = won_at.date()
        if period_start <= won_date <= period_end and scope_matches(deal):
            won_deals.append(deal)
    won_amount = sum((_round2(deal.amount) for deal in won_deals), Decimal("0"))

    handoffs: list[DealHandoff] = []
    if deal_by_id:
        handoffs = list(
            (
                await db.scalars(
                    select(DealHandoff).where(
                        DealHandoff.tenant_id == tenant_id,
                        DealHandoff.deal_id.in_(list(deal_by_id)),
                    )
                )
            ).all()
        )
    handoff_by_order = {
        row.sales_order_id: deal_by_id.get(row.deal_id)
        for row in handoffs
        if row.sales_order_id is not None
    }
    handoff_by_deal = {row.deal_id: row for row in handoffs}

    all_orders = list(
        (await db.scalars(select(SalesOrder).where(SalesOrder.tenant_id == tenant_id))).all()
    )
    order_by_id = {order.id: order for order in all_orders}
    orders = [
        order
        for order in all_orders
        if period_start <= order.order_date <= period_end
        and order.status in OPEN_ORDER_STATUSES
    ]
    eligible_orders: list[SalesOrder] = []
    attributable_orders: dict[UUID, Optional[Deal]] = {}
    for order in orders:
        deal = handoff_by_order.get(order.id)
        attributable_orders[order.id] = deal
        if scope_type == "team" or (deal is not None and scope_matches(deal)):
            eligible_orders.append(order)
        elif deal is None and not owner_id and not territory_id:
            eligible_orders.append(order)
        elif deal is None:
            warnings.append(
                _warning(
                    "unattributed_actual_order",
                    "Order has no CRM deal handoff and cannot be attributed to the requested scope.",
                    entity_id=order.id,
                    entity_type="SalesOrder",
                    severity="info",
                )
            )
    booked_amount = sum(
        (_round2((order.total or Decimal("0")) - (order.tax or Decimal("0"))) for order in eligible_orders),
        Decimal("0"),
    )

    all_invoices = list(
        (await db.scalars(select(Invoice).where(Invoice.tenant_id == tenant_id))).all()
    )
    invoice_by_id = {invoice.id: invoice for invoice in all_invoices}
    eligible_invoices: list[Invoice] = []
    for invoice in all_invoices:
        if not (
            period_start <= invoice.issue_date <= period_end
            and invoice.status in POSTED_INVOICE_STATUSES
        ):
            continue
        if invoice.currency and invoice.currency.upper() != currency:
            warnings.append(
                _warning(
                    "currency_mismatch",
                    f"Invoice currency {invoice.currency} differs from forecast currency {currency}.",
                    entity_id=invoice.id,
                    entity_type="Invoice",
                )
            )
            continue
        order = order_by_id.get(invoice.source_order_id) if invoice.source_order_id else None
        deal = handoff_by_order.get(invoice.source_order_id) if invoice.source_order_id else None
        if deal is None and order is not None:
            deal = handoff_by_order.get(order.id)
            if deal is None:
                deal = attributable_orders.get(order.id)
        if scope_type == "team" or (deal is not None and scope_matches(deal)):
            eligible_invoices.append(invoice)
        elif deal is None and not owner_id and not territory_id:
            eligible_invoices.append(invoice)
        elif deal is None:
            warnings.append(
                _warning(
                    "unattributed_actual_invoice",
                    "Posted invoice has no CRM deal handoff and cannot be attributed to the requested scope.",
                    entity_id=invoice.id,
                    entity_type="Invoice",
                    severity="info",
                )
            )
    invoiced_amount = sum(
        (_round2((invoice.total or Decimal("0")) - (invoice.tax or Decimal("0"))) for invoice in eligible_invoices),
        Decimal("0"),
    )

    payments = list(
        (
            await db.scalars(
                select(Payment).where(
                    Payment.tenant_id == tenant_id,
                    Payment.paid_on >= period_start,
                    Payment.paid_on <= period_end,
                )
            )
        ).all()
    )
    eligible_payments: list[Payment] = []
    seen_payment_ids: set[UUID] = set()
    for payment in payments:
        if payment.id in seen_payment_ids:
            continue
        seen_payment_ids.add(payment.id)
        invoice = invoice_by_id.get(payment.invoice_id)
        if invoice is None:
            continue
        if invoice.currency and invoice.currency.upper() != currency:
            continue
        order = order_by_id.get(invoice.source_order_id) if invoice.source_order_id else None
        deal = handoff_by_order.get(invoice.source_order_id) if invoice.source_order_id else None
        if deal is None and order is not None:
            deal = handoff_by_order.get(order.id)
            if deal is None:
                deal = attributable_orders.get(order.id)
        if scope_type == "team" or (deal is not None and scope_matches(deal)):
            eligible_payments.append(payment)
        elif deal is None and not owner_id and not territory_id:
            eligible_payments.append(payment)
    collected_amount = sum((_round2(payment.amount) for payment in eligible_payments), Decimal("0"))

    line_rows: list[SalesOrderLine] = []
    if eligible_orders:
        line_rows = list(
            (
                await db.scalars(
                    select(SalesOrderLine).where(
                        SalesOrderLine.tenant_id == tenant_id,
                        SalesOrderLine.order_id.in_([order.id for order in eligible_orders]),
                    )
                )
            ).all()
        )
    product_ids = {line.product_id for line in line_rows}
    products: dict[UUID, Product] = {}
    stock_by_product: dict[UUID, Decimal] = {}
    if product_ids:
        products = {
            product.id: product
            for product in (
                await db.scalars(
                    select(Product).where(
                        Product.tenant_id == tenant_id, Product.id.in_(product_ids)
                    )
                )
            ).all()
        }
        for product_id in product_ids:
            stock_by_product[product_id] = Decimal("0")
        stock_rows = list(
            (
                await db.scalars(
                    select(StockMove).where(
                        StockMove.tenant_id == tenant_id,
                        StockMove.product_id.in_(product_ids),
                        StockMove.status == "posted",
                    )
                )
            ).all()
        )
        for row in stock_rows:
            stock_by_product[row.product_id] = stock_by_product.get(row.product_id, Decimal("0")) + (
                row.quantity or Decimal("0")
            )
    lines_by_order: dict[UUID, list[SalesOrderLine]] = {}
    for line in line_rows:
        lines_by_order.setdefault(line.order_id, []).append(line)

    for order in eligible_orders:
        deal = attributable_orders.get(order.id)
        handoff = handoff_by_deal.get(deal.id) if deal else None
        if handoff is not None and handoff.status == "failed":
            risks.append(
                {
                    "type": "fulfilment_risk",
                    "code": "handoff_failed",
                    "severity": "high",
                    "order_id": str(order.id),
                    "deal_id": str(deal.id) if deal else None,
                    "message": handoff.error or "Deal handoff failed.",
                }
            )
        if order.status == "confirmed" and order.order_date < as_of.date() - timedelta(days=7):
            risks.append(
                {
                    "type": "fulfilment_risk",
                    "code": "order_unfulfilled",
                    "severity": "medium",
                    "order_id": str(order.id),
                    "deal_id": str(deal.id) if deal else None,
                    "message": "Confirmed order has remained unfulfilled for more than 7 days.",
                }
            )
        for line in lines_by_order.get(order.id, []):
            product = products.get(line.product_id)
            if product is None or not product.is_active:
                risks.append(
                    {
                        "type": "product_risk",
                        "code": "inactive_or_missing_product",
                        "severity": "high",
                        "order_id": str(order.id),
                        "product_id": str(line.product_id),
                        "message": "Order line references an inactive or missing product.",
                    }
                )
            if order.status == "confirmed" and stock_by_product.get(line.product_id, Decimal("0")) < (
                line.quantity or Decimal("0")
            ):
                risks.append(
                    {
                        "type": "product_risk",
                        "code": "stock_shortfall",
                        "severity": "medium",
                        "order_id": str(order.id),
                        "product_id": str(line.product_id),
                        "message": "Available stock is below the ordered quantity for a confirmed order.",
                    }
                )

    actuals = {
        "won_deal_amount": _money(won_amount),
        "won_deal_count": len(won_deals),
        "won_deal_ids": [str(deal.id) for deal in won_deals],
        "booked_order_amount": _money(booked_amount),
        "booked_order_count": len(eligible_orders),
        "booked_order_ids": [str(order.id) for order in eligible_orders],
        "invoiced_amount": _money(invoiced_amount),
        "invoiced_count": len(eligible_invoices),
        "invoiced_ids": [str(invoice.id) for invoice in eligible_invoices],
        "collected_amount": _money(collected_amount),
        "collected_count": len(eligible_payments),
        "collected_ids": [str(payment.id) for payment in eligible_payments],
        "actual_revenue_amount": _money(invoiced_amount),
        "currency": currency,
        "as_of": as_of.isoformat(),
    }
    return actuals, warnings, risks


async def _forecast_report_data(
    db: AsyncSession,
    user: User,
    *,
    period_start: date,
    period_end: date,
    as_of: datetime,
    scope_type: str = "company",
    owner_id: Optional[UUID] = None,
    territory_id: Optional[UUID] = None,
    team: Optional[str] = None,
    currency: str = "INR",
) -> dict[str, Any]:
    _validate_period(period_start, period_end)
    scope_type, team = _validate_scope(scope_type, owner_id, territory_id, team)
    currency = _normalize_currency(currency)
    as_of = _as_utc(as_of) or _now()
    tenant_id = require_tenant(user)
    filters, warnings = _scope_filters(user, scope_type, owner_id, territory_id, team)

    deals = list((await db.scalars(select(Deal).where(*filters))).all())
    deal_ids = [deal.id for deal in deals]
    recent_activity = await _activity_recency(db, tenant_id, deal_ids, as_of)
    handoffs = {}
    if deal_ids:
        handoffs = {
            row.deal_id: row
            for row in (
                await db.scalars(
                    select(DealHandoff).where(
                        DealHandoff.tenant_id == tenant_id, DealHandoff.deal_id.in_(deal_ids)
                    )
                )
            ).all()
        }

    stages = list(
        (await db.scalars(select(Stage).where(Stage.tenant_id == tenant_id))).all()
    )
    stage_by_code = {stage.code: stage for stage in stages}

    deal_rows: list[dict[str, Any]] = []
    warnings_for_report = list(warnings)
    for deal in sorted(
        deals,
        key=lambda item: (
            item.expected_close_date or date.max,
            str(item.id),
        ),
    ):
        amount = _round2(deal.amount)
        probability = int(deal.probability or 0)
        weighted = _round2(amount * Decimal(max(0, min(100, probability))) / Decimal(100))
        deal_warnings: list[dict[str, Any]] = []
        blockers: list[str] = []
        category = "pipeline"
        excluded_reason: Optional[str] = None

        if deal.won_at is not None or deal.lost_at is not None:
            excluded_reason = "closed"
            category = "closed_won" if deal.won_at is not None else "closed_lost"
        elif probability < 0 or probability > 100:
            deal_warnings.append(
                _warning(
                    "probability_out_of_range",
                    "Deal probability must be between 0 and 100.",
                    deal_id=deal.id,
                )
            )
            blockers.append("invalid_probability")
        elif deal.expected_close_date is None:
            category = "omitted"
            excluded_reason = "missing_expected_close_date"
            deal_warnings.append(
                _warning(
                    "missing_expected_close_date",
                    "Deal has no expected close date and is excluded from the period forecast.",
                    deal_id=deal.id,
                )
            )
        elif not (period_start <= deal.expected_close_date <= period_end):
            category = "omitted"
            excluded_reason = "expected_close_outside_period"
            deal_warnings.append(
                _warning(
                    "expected_close_outside_period",
                    "Expected close date is outside the requested forecast period.",
                    deal_id=deal.id,
                    severity="info",
                )
            )
        elif amount <= 0:
            category = "omitted"
            excluded_reason = "invalid_amount"
            deal_warnings.append(
                _warning(
                    "invalid_amount",
                    "Deal amount must be greater than zero.",
                    deal_id=deal.id,
                )
            )
        else:
            if probability < COMMIT_PROBABILITY:
                blockers.append("probability_below_threshold")
            if not (deal.next_step or "").strip():
                blockers.append("missing_next_step")
                deal_warnings.append(
                    _warning(
                        "missing_next_step",
                        "Deal has no documented next step.",
                        deal_id=deal.id,
                    )
                )
            last_activity = recent_activity.get(deal.id)
            cutoff = as_of - timedelta(days=ACTIVITY_WINDOW_DAYS)
            if last_activity is None or last_activity < cutoff:
                blockers.append("no_recent_activity")
                deal_warnings.append(
                    _warning(
                        "no_recent_activity",
                        f"No logged deal activity within {ACTIVITY_WINDOW_DAYS} days of as_of.",
                        deal_id=deal.id,
                    )
                )
            if deal.owner_id is None:
                blockers.append("missing_owner")
                deal_warnings.append(
                    _warning(
                        "missing_owner",
                        "Deal has no owner assigned.",
                        deal_id=deal.id,
                    )
                )
            stage = stage_by_code.get(deal.stage)
            if stage is not None and stage.is_lost:
                category = "omitted"
                excluded_reason = "lost_stage"
            elif stage is not None and stage.is_won:
                category = "omitted"
                excluded_reason = "won_stage_without_won_at"
                deal_warnings.append(
                    _warning(
                        "won_stage_without_won_at",
                        "Deal is in a won stage but has no won timestamp.",
                        deal_id=deal.id,
                    )
                )
            elif not blockers:
                category = "committed"
            elif probability >= BEST_CASE_PROBABILITY:
                category = "best_case"
            else:
                category = "pipeline"

        handoff = handoffs.get(deal.id)
        risk_flags: list[str] = []
        if handoff is not None and handoff.status == "failed":
            risk_flags.append("fulfilment_handoff_failed")
            deal_warnings.append(
                _warning(
                    "fulfilment_handoff_failed",
                    handoff.error or "Fulfilment handoff failed.",
                    deal_id=deal.id,
                )
            )
        if deal.handoff_status == "failed" and "fulfilment_handoff_failed" not in risk_flags:
            risk_flags.append("fulfilment_handoff_failed")
        warnings_for_report.extend(deal_warnings)
        deal_rows.append(
            {
                "deal_id": str(deal.id),
                "name": deal.name,
                "stage": deal.stage,
                "amount": _money(amount),
                "probability": probability,
                "weighted_amount": _money(weighted),
                "expected_close_date": (
                    deal.expected_close_date.isoformat() if deal.expected_close_date else None
                ),
                "owner_id": str(deal.owner_id) if deal.owner_id else None,
                "territory_id": str(deal.territory_id) if deal.territory_id else None,
                "currency": currency,
                "category": category,
                "excluded_reason": excluded_reason,
                "commit_blockers": blockers,
                "commit_criteria_met": category == "committed",
                "data_quality_warnings": [row["code"] for row in deal_warnings],
                "risk_flags": risk_flags,
                "last_activity_at": (
                    recent_activity[deal.id].isoformat() if deal.id in recent_activity else None
                ),
            }
        )

    adjustments = list(
        (
            await db.scalars(
                select(ForecastAdjustment).where(
                    ForecastAdjustment.tenant_id == tenant_id,
                    ForecastAdjustment.period_start == period_start,
                    ForecastAdjustment.period_end == period_end,
                    ForecastAdjustment.currency == currency,
                )
            )
        ).all()
    )
    matching_adjustments: list[ForecastAdjustment] = []
    for adjustment in adjustments:
        if adjustment.owner_id != owner_id or adjustment.territory_id != territory_id:
            continue
        if scope_type == "team":
            if adjustment.team != team:
                continue
        elif adjustment.team not in (None, team):
            continue
        matching_adjustments.append(adjustment)

    categories: dict[str, dict[str, Any]] = {
        code: {"count": 0, "amount": Decimal("0"), "weighted_amount": Decimal("0")}
        for code in FORECAST_CATEGORIES
    }
    for row in deal_rows:
        if row["category"] not in categories:
            continue
        bucket = categories[row["category"]]
        bucket["count"] += 1
        bucket["amount"] += Decimal(row["amount"])
        bucket["weighted_amount"] += Decimal(row["weighted_amount"])
    adjustment_by_category = {code: Decimal("0") for code in FORECAST_CATEGORIES}
    for adjustment in matching_adjustments:
        if adjustment.category in adjustment_by_category:
            adjustment_by_category[adjustment.category] += _round2(adjustment.amount)
    total_adjustment = sum(adjustment_by_category.values(), Decimal("0"))
    for code in FORECAST_CATEGORIES:
        categories[code]["adjustment_amount"] = adjustment_by_category[code]
        categories[code]["adjusted_amount"] = (
            categories[code]["amount"] + adjustment_by_category[code]
        )
    committed_amount = categories["committed"]["amount"]
    best_case_amount = categories["best_case"]["amount"]
    pipeline_amount = categories["pipeline"]["amount"]
    weighted_amount = sum(
        (categories[code]["weighted_amount"] for code in FORECAST_CATEGORIES), Decimal("0")
    )
    forecast_total = weighted_amount + total_adjustment
    scenarios = {
        "worst_case": {
            "amount": _money(committed_amount + adjustment_by_category["committed"]),
            "basis": "committed deals plus committed adjustments",
        },
        "expected": {
            "amount": _money(forecast_total),
            "basis": "probability-weighted pipeline plus all adjustments",
        },
        "best_case": {
            "amount": _money(
                committed_amount + best_case_amount + pipeline_amount + total_adjustment
            ),
            "basis": "all open in-period pipeline plus all adjustments",
        },
    }
    actuals, actual_warnings, risk_rows = await _forecast_actuals(
        db,
        user,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        scope_type=scope_type,
        owner_id=owner_id,
        territory_id=territory_id,
        currency=currency,
    )
    warnings_for_report.extend(actual_warnings)
    warnings_for_report = _dedupe_warnings(warnings_for_report)
    for row in deal_rows:
        if row["currency"] != currency:
            warnings_for_report.append(
                _warning(
                    "currency_mismatch",
                    "Deal currency differs from forecast currency.",
                    deal_id=UUID(row["deal_id"]),
                )
            )

    hash_payload = {
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "as_of": as_of.isoformat(),
        "currency": currency,
        "scope_type": scope_type,
        "owner_id": str(owner_id) if owner_id else None,
        "territory_id": str(territory_id) if territory_id else None,
        "team": team,
        "commit_criteria": COMMIT_CRITERIA,
        "deals": [
            {
                "deal_id": row["deal_id"],
                "amount": row["amount"],
                "probability": row["probability"],
                "expected_close_date": row["expected_close_date"],
                "category": row["category"],
                "commit_blockers": row["commit_blockers"],
            }
            for row in deal_rows
        ],
        "adjustments": [
            {
                "id": str(adjustment.id),
                "category": adjustment.category,
                "amount": _money(adjustment.amount),
                "reason": adjustment.reason,
            }
            for adjustment in sorted(matching_adjustments, key=lambda item: str(item.id))
        ],
    }
    inputs_hash = hashlib.sha256(
        json.dumps(hash_payload, sort_keys=True, default=str).encode()
    ).hexdigest()

    report = {
        "period_start": period_start,
        "period_end": period_end,
        "as_of": as_of,
        "currency": currency,
        "scope_type": scope_type,
        "owner_id": owner_id,
        "territory_id": territory_id,
        "team": team,
        "commit_criteria_version": FORECAST_COMMIT_VERSION,
        "commit_criteria": COMMIT_CRITERIA,
        "inputs_hash": inputs_hash,
        "categories": categories,
        "amounts": {
            "committed": _money(committed_amount),
            "best_case": _money(best_case_amount),
            "pipeline": _money(pipeline_amount),
            "weighted_pipeline": _money(weighted_amount),
            "adjustment_total": _money(total_adjustment),
            "forecast_total": _money(forecast_total),
        },
        "adjustments": [
            {
                "id": str(adjustment.id),
                "snapshot_id": str(adjustment.snapshot_id) if adjustment.snapshot_id else None,
                "category": adjustment.category,
                "amount": _money(adjustment.amount),
                "currency": adjustment.currency,
                "reason": adjustment.reason,
                "scope_type": adjustment.scope_type,
                "owner_id": str(adjustment.owner_id) if adjustment.owner_id else None,
                "territory_id": (
                    str(adjustment.territory_id) if adjustment.territory_id else None
                ),
                "team": adjustment.team,
                "adjusted_by_id": (
                    str(adjustment.adjusted_by_id) if adjustment.adjusted_by_id else None
                ),
                "adjusted_at": adjustment.adjusted_at.isoformat(),
            }
            for adjustment in sorted(
                matching_adjustments, key=lambda item: item.adjusted_at, reverse=True
            )
        ],
        "scenarios": scenarios,
        "deals": deal_rows,
        "data_quality_warnings": warnings_for_report,
        "actuals": actuals,
        "product_fulfilment_risks": risk_rows,
    }
    report["categories"] = {
        code: {
            "count": categories[code]["count"],
            "amount": _money(categories[code]["amount"]),
            "weighted_amount": _money(categories[code]["weighted_amount"]),
            "adjustment_amount": _money(categories[code]["adjustment_amount"]),
            "adjusted_amount": _money(categories[code]["adjusted_amount"]),
        }
        for code in FORECAST_CATEGORIES
    }
    return report


async def get_forecast_report(
    db: AsyncSession,
    user: User,
    *,
    period_start: date,
    period_end: date,
    as_of: Optional[datetime] = None,
    scope_type: str = "company",
    owner_id: Optional[UUID] = None,
    territory_id: Optional[UUID] = None,
    team: Optional[str] = None,
    currency: str = "INR",
) -> dict[str, Any]:
    report = await _forecast_report_data(
        db,
        user,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of or _now(),
        scope_type=scope_type,
        owner_id=owner_id,
        territory_id=territory_id,
        team=team,
        currency=currency,
    )
    report.pop("commit_criteria", None)
    return report


async def create_forecast_snapshot(
    db: AsyncSession, user: User, payload: ForecastSnapshotCreate
) -> ForecastSnapshot:
    report = await _forecast_report_data(
        db,
        user,
        period_start=payload.period_start,
        period_end=payload.period_end,
        as_of=payload.as_of or _now(),
        scope_type=payload.scope_type,
        owner_id=payload.owner_id,
        territory_id=payload.territory_id,
        team=payload.team,
        currency=payload.currency,
    )
    snapshot = ForecastSnapshot(
        tenant_id=require_tenant(user),
        created_by_id=user.id,
        name=payload.name.strip() if payload.name else None,
        period_start=report["period_start"],
        period_end=report["period_end"],
        scope_type=report["scope_type"],
        owner_id=report["owner_id"],
        territory_id=report["territory_id"],
        team=report["team"],
        currency=report["currency"],
        as_of=report["as_of"],
        commit_criteria_version=report["commit_criteria_version"],
        inputs_hash=report["inputs_hash"],
        deal_count=sum(
            row["category"] in FORECAST_CATEGORIES for row in report["deals"]
        ),
        committed_amount=Decimal(report["amounts"]["committed"]),
        best_case_amount=Decimal(report["amounts"]["best_case"]),
        pipeline_amount=Decimal(report["amounts"]["pipeline"]),
        weighted_amount=Decimal(report["amounts"]["weighted_pipeline"]),
        adjustment_amount=Decimal(report["amounts"]["adjustment_total"]),
        forecast_total_amount=Decimal(report["amounts"]["forecast_total"]),
        items=[
            row
            for row in report["deals"]
            if row["category"] in FORECAST_CATEGORIES or row["excluded_reason"] == "closed"
        ],
        category_totals=report["categories"],
        scenarios=report["scenarios"],
        data_quality_warnings=report["data_quality_warnings"],
        inputs={
            "commit_criteria": COMMIT_CRITERIA,
            "deals": report["deals"],
            "adjustments": report["adjustments"],
            "actuals": report["actuals"],
        },
    )
    db.add(snapshot)
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="snapshot_create",
        module="crm",
        entity="ForecastSnapshot",
        entity_id=snapshot.id,
        changes={
            "period_start": report["period_start"].isoformat(),
            "period_end": report["period_end"].isoformat(),
            "scope_type": report["scope_type"],
            "inputs_hash": report["inputs_hash"],
            "forecast_total": report["amounts"]["forecast_total"],
        },
    )
    await db.commit()
    await db.refresh(snapshot)
    return snapshot


async def list_forecast_snapshots(
    db: AsyncSession,
    user: User,
    *,
    period_start: Optional[date] = None,
    period_end: Optional[date] = None,
    scope_type: Optional[str] = None,
    owner_id: Optional[UUID] = None,
    territory_id: Optional[UUID] = None,
    team: Optional[str] = None,
    limit: int = 100,
) -> list[ForecastSnapshot]:
    query = select(ForecastSnapshot).where(
        ForecastSnapshot.tenant_id == require_tenant(user),
        ForecastSnapshot.is_active.is_(True),
    )
    if period_start is not None:
        query = query.where(ForecastSnapshot.period_start == period_start)
    if period_end is not None:
        query = query.where(ForecastSnapshot.period_end == period_end)
    if scope_type is not None:
        query = query.where(ForecastSnapshot.scope_type == scope_type)
    if owner_id is not None:
        query = query.where(ForecastSnapshot.owner_id == owner_id)
    if territory_id is not None:
        query = query.where(ForecastSnapshot.territory_id == territory_id)
    if team is not None:
        query = query.where(ForecastSnapshot.team == team)
    query = query.order_by(ForecastSnapshot.as_of.desc(), ForecastSnapshot.created_at.desc())
    query = query.limit(max(1, min(limit, 500)))
    return list((await db.scalars(query)).all())


async def get_forecast_snapshot(
    db: AsyncSession, user: User, snapshot_id: UUID
) -> ForecastSnapshot:
    snapshot = await db.scalar(
        select(ForecastSnapshot).where(
            ForecastSnapshot.id == snapshot_id,
            ForecastSnapshot.tenant_id == require_tenant(user),
            ForecastSnapshot.is_active.is_(True),
        )
    )
    if snapshot is None:
        from app.core.exceptions import NotFoundError

        raise NotFoundError("Forecast snapshot not found")
    return snapshot


async def create_forecast_adjustment(
    db: AsyncSession, user: User, payload: ForecastAdjustmentCreate
) -> ForecastAdjustment:
    _validate_period(payload.period_start, payload.period_end)
    scope_type, team = _validate_scope(
        payload.scope_type, payload.owner_id, payload.territory_id, payload.team
    )
    category = payload.category.strip().lower()
    if category not in FORECAST_CATEGORIES:
        raise ValidationError(f"Unsupported forecast adjustment category: {payload.category}")
    reason = (payload.reason or "").strip()
    if len(reason) < 3:
        raise ValidationError("A forecast adjustment reason is required")
    amount = _round2(payload.amount)
    if amount == 0:
        raise ValidationError("Forecast adjustment amount must be non-zero")
    currency = _normalize_currency(payload.currency)
    if payload.snapshot_id is not None:
        snapshot = await get_forecast_snapshot(db, user, payload.snapshot_id)
        if (
            snapshot.period_start != payload.period_start
            or snapshot.period_end != payload.period_end
            or snapshot.currency != currency
        ):
            raise ValidationError(
                "Adjustment period and currency must match the referenced snapshot"
            )
    adjustment = ForecastAdjustment(
        tenant_id=require_tenant(user),
        created_by_id=user.id,
        snapshot_id=payload.snapshot_id,
        period_start=payload.period_start,
        period_end=payload.period_end,
        scope_type=scope_type,
        owner_id=payload.owner_id,
        territory_id=payload.territory_id,
        team=team,
        category=category,
        amount=amount,
        currency=currency,
        reason=reason,
        adjusted_by_id=user.id,
        adjusted_at=_now(),
    )
    db.add(adjustment)
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="adjustment_create",
        module="crm",
        entity="ForecastAdjustment",
        entity_id=adjustment.id,
        changes={
            "period_start": payload.period_start.isoformat(),
            "period_end": payload.period_end.isoformat(),
            "category": category,
            "amount": _money(amount),
            "reason": reason,
            "scope_type": scope_type,
            "snapshot_id": str(payload.snapshot_id) if payload.snapshot_id else None,
        },
    )
    await db.commit()
    await db.refresh(adjustment)
    return adjustment


async def list_forecast_adjustments(
    db: AsyncSession,
    user: User,
    *,
    period_start: Optional[date] = None,
    period_end: Optional[date] = None,
    snapshot_id: Optional[UUID] = None,
    limit: int = 100,
) -> list[ForecastAdjustment]:
    query = select(ForecastAdjustment).where(
        ForecastAdjustment.tenant_id == require_tenant(user),
        ForecastAdjustment.is_active.is_(True),
    )
    if period_start is not None:
        query = query.where(ForecastAdjustment.period_start == period_start)
    if period_end is not None:
        query = query.where(ForecastAdjustment.period_end == period_end)
    if snapshot_id is not None:
        query = query.where(ForecastAdjustment.snapshot_id == snapshot_id)
    query = query.order_by(ForecastAdjustment.adjusted_at.desc()).limit(max(1, min(limit, 500)))
    return list((await db.scalars(query)).all())


async def forecast_accuracy(
    db: AsyncSession,
    user: User,
    *,
    period_start: date,
    period_end: date,
    currency: str = "INR",
    scope_type: str = "company",
    owner_id: Optional[UUID] = None,
    territory_id: Optional[UUID] = None,
    team: Optional[str] = None,
) -> dict[str, Any]:
    _validate_period(period_start, period_end)
    currency = _normalize_currency(currency)
    snapshot_filters: list[Any] = [
        ForecastSnapshot.tenant_id == require_tenant(user),
        ForecastSnapshot.is_active.is_(True),
        ForecastSnapshot.period_start == period_start,
        ForecastSnapshot.period_end == period_end,
        ForecastSnapshot.currency == currency,
    ]
    if scope_type and scope_type != "company":
        snapshot_filters.append(ForecastSnapshot.scope_type == scope_type)
    if owner_id is not None:
        snapshot_filters.append(ForecastSnapshot.owner_id == owner_id)
    if territory_id is not None:
        snapshot_filters.append(ForecastSnapshot.territory_id == territory_id)
    if team is not None:
        snapshot_filters.append(ForecastSnapshot.team == team)
    snapshots = list(
        (await db.scalars(select(ForecastSnapshot).where(*snapshot_filters))).all()
    )
    live_report = await _forecast_report_data(
        db,
        user,
        period_start=period_start,
        period_end=period_end,
        as_of=_now(),
        scope_type=scope_type,
        owner_id=owner_id,
        territory_id=territory_id,
        team=team,
        currency=currency,
    )
    actuals = live_report["actuals"]
    actual_revenue = Decimal(actuals["actual_revenue_amount"])
    rows = []
    for snapshot in snapshots:
        predicted_committed = _round2(snapshot.committed_amount)
        predicted_best_case = _round2(
            snapshot.committed_amount + snapshot.best_case_amount
        )
        predicted_total = _round2(snapshot.forecast_total_amount)
        variance = _round2(actual_revenue - predicted_committed)
        error_pct = (
            float((abs(variance) / actual_revenue * Decimal(100)).quantize(Decimal("0.01")))
            if actual_revenue > 0
            else 0.0
        )
        rows.append(
            {
                "snapshot_id": str(snapshot.id),
                "name": snapshot.name,
                "as_of": snapshot.as_of.isoformat(),
                "scope_type": snapshot.scope_type,
                "owner_id": str(snapshot.owner_id) if snapshot.owner_id else None,
                "territory_id": (
                    str(snapshot.territory_id) if snapshot.territory_id else None
                ),
                "team": snapshot.team,
                "predicted_committed_amount": _money(predicted_committed),
                "predicted_best_case_amount": _money(predicted_best_case),
                "predicted_weighted_amount": _money(snapshot.weighted_amount),
                "predicted_total_amount": _money(predicted_total),
                "actual_revenue_amount": _money(actual_revenue),
                "variance_amount": _money(variance),
                "absolute_error_pct": error_pct,
            }
        )
    return {
        "period_start": period_start,
        "period_end": period_end,
        "currency": currency,
        "snapshots": rows,
        "actuals": actuals,
    }


async def forecast_scenarios(
    db: AsyncSession,
    user: User,
    *,
    period_start: date,
    period_end: date,
    as_of: Optional[datetime] = None,
    scope_type: str = "company",
    owner_id: Optional[UUID] = None,
    territory_id: Optional[UUID] = None,
    team: Optional[str] = None,
    currency: str = "INR",
) -> dict[str, Any]:
    report = await _forecast_report_data(
        db,
        user,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of or _now(),
        scope_type=scope_type,
        owner_id=owner_id,
        territory_id=territory_id,
        team=team,
        currency=currency,
    )
    return {
        "period_start": report["period_start"],
        "period_end": report["period_end"],
        "as_of": report["as_of"],
        "currency": report["currency"],
        "scenarios": report["scenarios"],
        "data_quality_warnings": report["data_quality_warnings"],
    }


async def forecast_drilldown(
    db: AsyncSession,
    user: User,
    *,
    period_start: date,
    period_end: date,
    group_by: str = "owner",
    as_of: Optional[datetime] = None,
    scope_type: str = "company",
    owner_id: Optional[UUID] = None,
    territory_id: Optional[UUID] = None,
    team: Optional[str] = None,
    currency: str = "INR",
) -> dict[str, Any]:
    normalized = (group_by or "owner").strip().lower()
    if normalized not in {"owner", "territory", "team", "stage", "category"}:
        raise ValidationError(f"Unsupported forecast drilldown group_by: {group_by}")
    report = await _forecast_report_data(
        db,
        user,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of or _now(),
        scope_type=scope_type,
        owner_id=owner_id,
        territory_id=territory_id,
        team=team,
        currency=currency,
    )
    groups: dict[str, dict[str, Any]] = {}
    for row in report["deals"]:
        if row["category"] not in FORECAST_CATEGORIES:
            continue
        if normalized == "owner":
            key = row["owner_id"] or "unassigned"
        elif normalized == "territory":
            key = row["territory_id"] or "unassigned"
        elif normalized == "stage":
            key = row["stage"]
        elif normalized == "category":
            key = row["category"]
        else:
            key = report["team"] or "unassigned"
        bucket = groups.setdefault(
            key,
            {
                "key": key,
                "deal_count": 0,
                "amount": Decimal("0"),
                "weighted_amount": Decimal("0"),
                "committed_amount": Decimal("0"),
                "best_case_amount": Decimal("0"),
                "pipeline_amount": Decimal("0"),
            },
        )
        bucket["deal_count"] += 1
        bucket["amount"] += Decimal(row["amount"])
        bucket["weighted_amount"] += Decimal(row["weighted_amount"])
        bucket[f"{row['category']}_amount"] += Decimal(row["amount"])
    return {
        "group_by": normalized,
        "period_start": period_start,
        "period_end": period_end,
        "groups": [
            {
                "key": bucket["key"],
                "deal_count": bucket["deal_count"],
                "amount": _money(bucket["amount"]),
                "weighted_amount": _money(bucket["weighted_amount"]),
                "committed_amount": _money(bucket["committed_amount"]),
                "best_case_amount": _money(bucket["best_case_amount"]),
                "pipeline_amount": _money(bucket["pipeline_amount"]),
            }
            for bucket in sorted(groups.values(), key=lambda item: item["key"])
        ],
    }
