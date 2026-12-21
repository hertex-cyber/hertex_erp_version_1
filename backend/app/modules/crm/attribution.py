"""Campaign spend and deterministic multi-touch attribution calculations."""

import math
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select

from app.core.crud import tenant_scoped
from app.core.exceptions import ValidationError
from app.modules.crm.attribution_models import (
    AttributionConversion,
    AttributionModelSnapshot,
    CampaignSpend,
)
from app.modules.crm.models import Deal, Lead, LeadTouchpoint
from app.modules.crm.service import require_tenant
from app.modules.finance.models import Invoice
from app.modules.marketing.models import Campaign
from app.modules.sales.models import Customer

SUPPORTED_MODELS = {"first_touch", "last_touch", "linear", "position_based", "time_decay"}


def _weights(touchpoints: list[LeadTouchpoint], model: str) -> list[float]:
    count = len(touchpoints)
    if count == 0:
        return []
    if model == "first_touch":
        return [1.0] + [0.0] * (count - 1)
    if model == "last_touch":
        return [0.0] * (count - 1) + [1.0]
    if model == "position_based":
        if count == 1:
            return [1.0]
        if count == 2:
            return [0.5, 0.5]
        return [0.4] + [0.2 / (count - 2)] * (count - 2) + [0.4]
    if model == "time_decay":
        recent = sorted(touchpoints, key=lambda row: row.occurred_at)
        raw = [math.exp((index - (len(recent) - 1)) / 2.0) for index in range(len(recent))]
        total = sum(raw)
        by_id = {row.id: weight / total for row, weight in zip(recent, raw, strict=True)}
        return [by_id[row.id] for row in touchpoints]
    return [1.0 / count] * count


async def record_spend(db, user, payload) -> CampaignSpend:
    tenant_id = require_tenant(user)
    if payload.period_end < payload.period_start:
        raise ValidationError("Spend period_end cannot be before period_start")
    existing = await db.scalar(
        select(CampaignSpend).where(
            CampaignSpend.tenant_id == tenant_id,
            CampaignSpend.idempotency_key == payload.idempotency_key,
        )
    )
    if existing:
        return existing
    if payload.campaign_id:
        campaign = await db.scalar(
            select(Campaign).where(Campaign.id == payload.campaign_id, Campaign.tenant_id == tenant_id)
        )
        if campaign is None:
            raise ValidationError("Campaign not found")
    row = CampaignSpend(
        tenant_id=tenant_id,
        created_by_id=user.id,
        campaign_id=payload.campaign_id,
        campaign_ref=payload.campaign_ref,
        adset_ref=payload.adset_ref,
        ad_ref=payload.ad_ref,
        creative_ref=payload.creative_ref,
        provider=payload.provider,
        currency=payload.currency.upper(),
        period_start=payload.period_start,
        period_end=payload.period_end,
        amount=payload.amount,
        idempotency_key=payload.idempotency_key,
        payload={},
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def list_spend(db, user, campaign_ref: str | None = None, limit: int = 200):
    tenant_id = require_tenant(user)
    stmt = select(CampaignSpend).where(CampaignSpend.tenant_id == tenant_id)
    if campaign_ref:
        stmt = stmt.where(CampaignSpend.campaign_ref == campaign_ref)
    stmt = stmt.order_by(CampaignSpend.period_start.desc(), CampaignSpend.created_at.desc()).limit(limit)
    return list((await db.scalars(stmt)).all())


async def record_conversion(db, user, payload) -> AttributionConversion:
    tenant_id = require_tenant(user)
    existing = await db.scalar(
        select(AttributionConversion).where(
            AttributionConversion.tenant_id == tenant_id,
            AttributionConversion.idempotency_key == payload.idempotency_key,
        )
    )
    if existing:
        return existing
    if payload.lead_id:
        lead = await db.scalar(select(Lead).where(Lead.id == payload.lead_id, Lead.tenant_id == tenant_id))
        if lead is None:
            raise ValidationError("Lead not found")
    if payload.deal_id:
        deal = await db.scalar(select(Deal).where(Deal.id == payload.deal_id, Deal.tenant_id == tenant_id))
        if deal is None:
            raise ValidationError("Deal not found")
    if payload.customer_id:
        customer = await db.scalar(
            select(Customer).where(Customer.id == payload.customer_id, Customer.tenant_id == tenant_id)
        )
        if customer is None:
            raise ValidationError("Customer not found")
    row = AttributionConversion(
        tenant_id=tenant_id,
        created_by_id=user.id,
        lead_id=payload.lead_id,
        deal_id=payload.deal_id,
        customer_id=payload.customer_id,
        order_id=payload.order_id,
        invoice_id=payload.invoice_id,
        event_type=payload.event_type,
        occurred_at=payload.occurred_at or datetime.now(timezone.utc),
        amount=payload.amount,
        gross_profit=payload.gross_profit if payload.gross_profit is not None else payload.amount,
        currency=payload.currency.upper(),
        idempotency_key=payload.idempotency_key,
        payload={},
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def build_attribution_report(db, user, model: str) -> dict[str, Any]:
    model = model.strip().lower()
    if model not in SUPPORTED_MODELS:
        raise ValidationError(
            "Unsupported attribution model",
            extra={"supported": sorted(SUPPORTED_MODELS)},
        )
    tenant_id = require_tenant(user)
    leads = list((await db.scalars(tenant_scoped(select(Lead), Lead, user))).all())
    touchpoints = list(
        (await db.scalars(select(LeadTouchpoint).where(LeadTouchpoint.tenant_id == tenant_id))).all()
    )
    deals = list((await db.scalars(tenant_scoped(select(Deal), Deal, user))).all())
    spends = list((await db.scalars(select(CampaignSpend).where(CampaignSpend.tenant_id == tenant_id))).all())
    conversions = list(
        (await db.scalars(select(AttributionConversion).where(AttributionConversion.tenant_id == tenant_id))).all()
    )
    invoices = list((await db.scalars(tenant_scoped(select(Invoice), Invoice, user))).all())

    by_lead_touchpoints: dict[UUID, list[LeadTouchpoint]] = defaultdict(list)
    for touchpoint in touchpoints:
        by_lead_touchpoints[touchpoint.lead_id].append(touchpoint)
    for rows in by_lead_touchpoints.values():
        rows.sort(key=lambda row: row.occurred_at)

    deals_by_lead: dict[UUID, list[Deal]] = defaultdict(list)
    for deal in deals:
        if deal.lead_id:
            deals_by_lead[deal.lead_id].append(deal)

    customer_ids = {
        deal.linked_customer_id
        for rows in deals_by_lead.values()
        for deal in rows
        if deal.linked_customer_id
    }
    for conversion in conversions:
        if conversion.customer_id:
            customer_ids.add(conversion.customer_id)

    invoice_revenue = {customer_id: Decimal("0") for customer_id in customer_ids}
    for invoice in invoices:
        if invoice.customer_id in invoice_revenue:
            if invoice.status not in {"cancelled", "void", "draft"}:
                invoice_revenue[invoice.customer_id] += invoice.total
            elif invoice.status in {"credit_note", "cancelled", "void"}:
                invoice_revenue[invoice.customer_id] -= invoice.total

    customer_revenue: dict[UUID, Decimal] = {}
    customer_gross_profit: dict[UUID, Decimal] = {}
    for lead in leads:
        rows = deals_by_lead.get(lead.id, [])
        lead_revenue = Decimal("0")
        lead_gross_profit = Decimal("0")
        lead_customer_ids = {deal.linked_customer_id for deal in rows if deal.linked_customer_id}
        for customer_id in lead_customer_ids:
            lead_revenue += invoice_revenue.get(customer_id, Decimal("0"))
        for conversion in conversions:
            if conversion.lead_id == lead.id or (conversion.deal_id in {row.id for row in rows}):
                if conversion.event_type not in {"refund", "credit_note", "cancelled"}:
                    lead_revenue += conversion.amount
                    lead_gross_profit += conversion.gross_profit
                else:
                    lead_revenue -= conversion.amount
                    lead_gross_profit -= conversion.gross_profit
        customer_revenue[lead.id] = lead_revenue
        customer_gross_profit[lead.id] = lead_gross_profit

    campaign_totals: dict[str, dict[str, Any]] = {}
    for spend in spends:
        row = campaign_totals.setdefault(
            spend.campaign_ref,
            {"campaign": spend.campaign_ref, "spend": Decimal("0"), "currency": spend.currency},
        )
        row["spend"] += spend.amount

    allocation_totals: dict[str, Decimal] = defaultdict(Decimal)
    qualified = 0
    opportunities = 0
    attributed_customer_ids: set[UUID] = set()
    for lead in leads:
        rows = by_lead_touchpoints.get(lead.id, [])
        if not rows:
            continue
        weights = _weights(rows, model)
        revenue = customer_revenue.get(lead.id, Decimal("0"))
        if lead.status not in {"new", "nurturing"}:
            qualified += 1
        if deals_by_lead.get(lead.id):
            opportunities += 1
        for deal in deals_by_lead.get(lead.id, []):
            if deal.linked_customer_id:
                attributed_customer_ids.add(deal.linked_customer_id)
        for touchpoint, weight in zip(rows, weights, strict=True):
            campaign = touchpoint.campaign or touchpoint.campaign_ref or touchpoint.source or "unknown"
            allocation_totals[campaign] += revenue * Decimal(str(round(weight, 8)))

    campaign_rows = []
    total_spend = sum((row["spend"] for row in campaign_totals.values()), Decimal("0"))
    total_revenue = sum(allocation_totals.values(), Decimal("0"))
    total_gross_profit = sum(customer_gross_profit.values(), Decimal("0"))
    for campaign, base in sorted(campaign_totals.items()):
        revenue = allocation_totals.get(campaign, Decimal("0"))
        spend = base["spend"]
        roas = float(revenue / spend) if spend else None
        roi = float((revenue - spend) / spend) if spend else None
        campaign_rows.append(
            {
                "campaign": campaign,
                "spend": spend,
                "attributed_revenue": revenue,
                "qualified_leads": qualified if campaign in allocation_totals else 0,
                "opportunities": opportunities if campaign in allocation_totals else 0,
                "roas": roas,
                "roi": roi,
                "cost_per_qualified_lead": float(spend / qualified) if qualified and campaign in allocation_totals else None,
                "cost_per_opportunity": float(spend / opportunities) if opportunities and campaign in allocation_totals else None,
            }
        )

    snapshot = AttributionModelSnapshot(
        tenant_id=tenant_id,
        created_by_id=user.id,
        model_name=model,
        model_version="attribution-v1",
        report={
            "total_spend": str(total_spend),
            "attributed_revenue": str(total_revenue),
            "attributed_gross_profit": str(total_gross_profit),
            "qualified_leads": qualified,
            "opportunities": opportunities,
        },
    )
    db.add(snapshot)
    await db.commit()

    cac = float(total_spend / len(attributed_customer_ids)) if attributed_customer_ids else None
    spend_currencies = sorted({row.currency.upper() for row in spends})
    conversion_currencies = sorted({row.currency.upper() for row in conversions})
    currency_currencies = sorted(set(spend_currencies + conversion_currencies))
    warnings = []
    if len(currency_currencies) > 1:
        warnings.append("mixed_currency_values_not_fx_normalized")
    unlinked_revenue = sum(
        (row.amount for row in conversions if not row.lead_id and not row.deal_id and not row.customer_id),
        Decimal("0"),
    )
    if unlinked_revenue:
        warnings.append("unattributed_conversion_revenue")
    return {
        "model": model,
        "model_version": "attribution-v1",
        "currency": "tenant-mixed",
        "total_spend": total_spend,
        "attributed_revenue": total_revenue,
        "attributed_gross_profit": total_gross_profit,
        "roas": float(total_revenue / total_spend) if total_spend else None,
        "roi": float((total_revenue - total_spend) / total_spend) if total_spend else None,
        "gross_profit_roi": float((total_gross_profit - total_spend) / total_spend) if total_spend else None,
        "cac": cac,
        "qualified_leads": qualified,
        "opportunities": opportunities,
        "campaigns": campaign_rows,
        "traceable_touchpoints": len(touchpoints),
        "traceable_conversions": len(conversions),
        "warnings": warnings,
        "currencies": currency_currencies,
    }
