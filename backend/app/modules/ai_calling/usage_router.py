from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ai_calling import usage_service as service
from app.modules.ai_calling.permissions import require_ai_calling_permission
from app.modules.ai_calling.usage_schemas import (
    CallingComplianceSettingsRead,
    CallingComplianceSettingsUpdate,
    CallingUsageRead,
)
from app.modules.identity.models import User

router = APIRouter(tags=["AI Calling · Usage & Settings"])


@router.get("/usage", response_model=CallingUsageRead)
async def calling_usage_endpoint(
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(require_ai_calling_permission("ai_calling.call.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_calling_usage(db, user, days=days)


@router.get("/analytics", response_model=CallingUsageRead)
async def calling_analytics_endpoint(
    days: int = Query(30, ge=1, le=365),
    user: User = Depends(require_ai_calling_permission("ai_calling.call.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_calling_usage(db, user, days=days)


@router.get("/settings/compliance", response_model=CallingComplianceSettingsRead)
async def get_compliance_settings_endpoint(
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_compliance_settings(db, user)


@router.put("/settings/compliance", response_model=CallingComplianceSettingsRead)
async def update_compliance_settings_endpoint(
    payload: CallingComplianceSettingsUpdate,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.integration.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_compliance_settings(db, user, payload, request=request)
