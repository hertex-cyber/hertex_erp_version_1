"""Phase 10 campaign spend and multi-touch attribution endpoints."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_permissions
from app.db.session import get_db
from app.modules.crm import attribution
from app.modules.crm.attribution_schemas import (
    AttributionConversionCreate,
    AttributionConversionRead,
    CampaignSpendCreate,
    CampaignSpendRead,
)
from app.modules.crm.operational import get_operational_health
from app.modules.identity.models import User

router = APIRouter(tags=["CRM · Attribution"])


@router.post("/attribution/spend", response_model=CampaignSpendRead, status_code=201)
async def record_campaign_spend(
    payload: CampaignSpendCreate,
    user: User = Depends(require_permissions("crm.attribution.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await attribution.record_spend(db, user, payload)


@router.get("/attribution/spend", response_model=list[CampaignSpendRead])
async def list_campaign_spend(
    campaign_ref: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    user: User = Depends(require_permissions("crm.attribution.read")),
    db: AsyncSession = Depends(get_db),
):
    return await attribution.list_spend(db, user, campaign_ref=campaign_ref, limit=limit)


@router.post(
    "/attribution/conversions",
    response_model=AttributionConversionRead,
    status_code=201,
)
async def record_attribution_conversion(
    payload: AttributionConversionCreate,
    user: User = Depends(require_permissions("crm.attribution.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await attribution.record_conversion(db, user, payload)


@router.get("/attribution/report")
async def attribution_report(
    model: str = Query(default="linear"),
    user: User = Depends(require_permissions("crm.attribution.read")),
    db: AsyncSession = Depends(get_db),
):
    return await attribution.build_attribution_report(db, user, model)


@router.get("/operations/health")
async def crm_operations_health(
    user: User = Depends(require_permissions("crm.report.read")),
    db: AsyncSession = Depends(get_db),
):
    body = await get_operational_health(db, user)
    body["alerts"] = [alert for alert in body["alerts"] if alert is not None]
    return body
