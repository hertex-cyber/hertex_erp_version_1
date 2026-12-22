from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ai_calling import campaign_service as service
from app.modules.ai_calling.campaign_schemas import (
    CampaignCreate,
    CampaignRead,
    CampaignRecipientRead,
    CampaignRecipientsAdd,
    CampaignRecipientsAddRead,
    CampaignScheduleRequest,
    CampaignUpdate,
)
from app.modules.ai_calling.permissions import require_ai_calling_permission
from app.modules.identity.models import User

router = APIRouter(tags=["AI Calling · Campaigns"])


@router.get("/campaigns", response_model=list[CampaignRead])
async def list_campaigns_endpoint(
    status: str | None = Query(None),
    limit: int = Query(200, ge=1, le=500),
    user: User = Depends(require_ai_calling_permission("ai_calling.campaign.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_campaigns(db, user, status=status, limit=limit)


@router.post("/campaigns", response_model=CampaignRead, status_code=201)
async def create_campaign_endpoint(
    payload: CampaignCreate,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.campaign.create")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_campaign(db, user, payload, request=request)


@router.get("/campaigns/{campaign_id}", response_model=CampaignRead)
async def get_campaign_endpoint(
    campaign_id: UUID,
    user: User = Depends(require_ai_calling_permission("ai_calling.campaign.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_campaign(db, user, campaign_id)


@router.patch("/campaigns/{campaign_id}", response_model=CampaignRead)
async def update_campaign_endpoint(
    campaign_id: UUID,
    payload: CampaignUpdate,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.campaign.update")),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_campaign(db, user, campaign_id, payload, request=request)


@router.post(
    "/campaigns/{campaign_id}/recipients",
    response_model=CampaignRecipientsAddRead,
    status_code=201,
)
async def add_campaign_recipients_endpoint(
    campaign_id: UUID,
    payload: CampaignRecipientsAdd,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.campaign.update")),
    db: AsyncSession = Depends(get_db),
):
    return await service.add_recipients(db, user, campaign_id, payload, request=request)


@router.get(
    "/campaigns/{campaign_id}/recipients",
    response_model=list[CampaignRecipientRead],
)
async def list_campaign_recipients_endpoint(
    campaign_id: UUID,
    status: str | None = Query(None),
    limit: int = Query(500, ge=1, le=1000),
    user: User = Depends(require_ai_calling_permission("ai_calling.campaign.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_recipients(
        db, user, campaign_id, status=status, limit=limit
    )


@router.post("/campaigns/{campaign_id}/schedule", response_model=CampaignRead)
async def schedule_campaign_endpoint(
    campaign_id: UUID,
    payload: CampaignScheduleRequest,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.campaign.run")),
    db: AsyncSession = Depends(get_db),
):
    return await service.schedule_campaign(
        db, user, campaign_id, payload, request=request
    )


@router.post("/campaigns/{campaign_id}/pause", response_model=CampaignRead)
async def pause_campaign_endpoint(
    campaign_id: UUID,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.campaign.run")),
    db: AsyncSession = Depends(get_db),
):
    return await service.pause_campaign(db, user, campaign_id, request=request)


@router.post("/campaigns/{campaign_id}/resume", response_model=CampaignRead)
async def resume_campaign_endpoint(
    campaign_id: UUID,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.campaign.run")),
    db: AsyncSession = Depends(get_db),
):
    return await service.resume_campaign(db, user, campaign_id, request=request)
