"""Sales forecasting reports, snapshots, adjustments and drilldowns."""

from datetime import date, datetime
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_permissions
from app.db.session import get_db
from app.modules.crm import forecasting as service
from app.modules.crm.forecasting_schemas import (
    ForecastAccuracyRead,
    ForecastAdjustmentCreate,
    ForecastAdjustmentRead,
    ForecastDrilldownRead,
    ForecastReport,
    ForecastScenarioRead,
    ForecastSnapshotCreate,
    ForecastSnapshotRead,
)
from app.modules.identity.models import User

router = APIRouter(tags=["CRM · Forecasting"])


@router.get(
    "/forecast",
    response_model=ForecastReport,
    dependencies=[Depends(require_permissions("crm.forecast.read"))],
)
async def forecast_report_endpoint(
    period_start: date,
    period_end: date,
    as_of: Optional[datetime] = Query(None),
    scope_type: str = Query("company"),
    owner_id: Optional[UUID] = Query(None),
    territory_id: Optional[UUID] = Query(None),
    team: Optional[str] = Query(None),
    currency: str = Query("INR"),
    user: User = Depends(require_permissions("crm.forecast.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_forecast_report(
        db,
        user,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        scope_type=scope_type,
        owner_id=owner_id,
        territory_id=territory_id,
        team=team,
        currency=currency,
    )


@router.post(
    "/forecast/snapshots",
    response_model=ForecastSnapshotRead,
    status_code=201,
    dependencies=[Depends(require_permissions("crm.forecast.snapshot"))],
)
async def create_forecast_snapshot_endpoint(
    payload: ForecastSnapshotCreate,
    user: User = Depends(require_permissions("crm.forecast.snapshot")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_forecast_snapshot(db, user, payload)


@router.get(
    "/forecast/snapshots",
    response_model=list[ForecastSnapshotRead],
    dependencies=[Depends(require_permissions("crm.forecast.read"))],
)
async def list_forecast_snapshots_endpoint(
    period_start: Optional[date] = Query(None),
    period_end: Optional[date] = Query(None),
    scope_type: Optional[str] = Query(None),
    owner_id: Optional[UUID] = Query(None),
    territory_id: Optional[UUID] = Query(None),
    team: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    user: User = Depends(require_permissions("crm.forecast.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_forecast_snapshots(
        db,
        user,
        period_start=period_start,
        period_end=period_end,
        scope_type=scope_type,
        owner_id=owner_id,
        territory_id=territory_id,
        team=team,
        limit=limit,
    )


@router.get(
    "/forecast/snapshots/{snapshot_id}",
    response_model=ForecastSnapshotRead,
    dependencies=[Depends(require_permissions("crm.forecast.read"))],
)
async def get_forecast_snapshot_endpoint(
    snapshot_id: UUID,
    user: User = Depends(require_permissions("crm.forecast.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_forecast_snapshot(db, user, snapshot_id)


@router.post(
    "/forecast/adjustments",
    response_model=ForecastAdjustmentRead,
    status_code=201,
    dependencies=[Depends(require_permissions("crm.forecast.adjustment"))],
)
async def create_forecast_adjustment_endpoint(
    payload: ForecastAdjustmentCreate,
    user: User = Depends(require_permissions("crm.forecast.adjustment")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_forecast_adjustment(db, user, payload)


@router.get(
    "/forecast/adjustments",
    response_model=list[ForecastAdjustmentRead],
    dependencies=[Depends(require_permissions("crm.forecast.read"))],
)
async def list_forecast_adjustments_endpoint(
    period_start: Optional[date] = Query(None),
    period_end: Optional[date] = Query(None),
    snapshot_id: Optional[UUID] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    user: User = Depends(require_permissions("crm.forecast.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_forecast_adjustments(
        db,
        user,
        period_start=period_start,
        period_end=period_end,
        snapshot_id=snapshot_id,
        limit=limit,
    )


@router.get(
    "/forecast/accuracy",
    response_model=ForecastAccuracyRead,
    dependencies=[Depends(require_permissions("crm.forecast.read"))],
)
async def forecast_accuracy_endpoint(
    period_start: date,
    period_end: date,
    currency: str = Query("INR"),
    scope_type: str = Query("company"),
    owner_id: Optional[UUID] = Query(None),
    territory_id: Optional[UUID] = Query(None),
    team: Optional[str] = Query(None),
    user: User = Depends(require_permissions("crm.forecast.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.forecast_accuracy(
        db,
        user,
        period_start=period_start,
        period_end=period_end,
        currency=currency,
        scope_type=scope_type,
        owner_id=owner_id,
        territory_id=territory_id,
        team=team,
    )


@router.get(
    "/forecast/scenarios",
    response_model=ForecastScenarioRead,
    dependencies=[Depends(require_permissions("crm.forecast.read"))],
)
async def forecast_scenarios_endpoint(
    period_start: date,
    period_end: date,
    as_of: Optional[datetime] = Query(None),
    scope_type: str = Query("company"),
    owner_id: Optional[UUID] = Query(None),
    territory_id: Optional[UUID] = Query(None),
    team: Optional[str] = Query(None),
    currency: str = Query("INR"),
    user: User = Depends(require_permissions("crm.forecast.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.forecast_scenarios(
        db,
        user,
        period_start=period_start,
        period_end=period_end,
        as_of=as_of,
        scope_type=scope_type,
        owner_id=owner_id,
        territory_id=territory_id,
        team=team,
        currency=currency,
    )


@router.get(
    "/forecast/drilldown",
    response_model=ForecastDrilldownRead,
    dependencies=[Depends(require_permissions("crm.forecast.read"))],
)
async def forecast_drilldown_endpoint(
    period_start: date,
    period_end: date,
    group_by: str = Query("owner"),
    as_of: Optional[datetime] = Query(None),
    scope_type: str = Query("company"),
    owner_id: Optional[UUID] = Query(None),
    territory_id: Optional[UUID] = Query(None),
    team: Optional[str] = Query(None),
    currency: str = Query("INR"),
    user: User = Depends(require_permissions("crm.forecast.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.forecast_drilldown(
        db,
        user,
        period_start=period_start,
        period_end=period_end,
        group_by=group_by,
        as_of=as_of,
        scope_type=scope_type,
        owner_id=owner_id,
        territory_id=territory_id,
        team=team,
        currency=currency,
    )
