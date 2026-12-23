from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.session import get_db
from app.modules.ai_calling.agent_router import router as agents_router
from app.modules.ai_calling.assessment_router import router as assessments_router
from app.modules.ai_calling.call_router import router as calls_router
from app.modules.ai_calling.campaign_router import router as campaigns_router
from app.modules.ai_calling.contact_router import router as contacts_router
from app.modules.ai_calling.integration_router import router as integrations_router
from app.modules.ai_calling.permissions import (
    crm_integration_enabled,
    require_ai_calling_permission,
)
from app.modules.ai_calling.provider_router import router as providers_router
from app.modules.ai_calling.provider_service import voice_runtime_ready
from app.modules.ai_calling.schemas import CallingAuditEventRead, CallingStatusRead
from app.modules.ai_calling.service import list_calling_audit_events
from app.modules.ai_calling.voice_router import router as voice_router
from app.modules.ai_calling.webhook_router import router as webhooks_router
from app.modules.ai_calling.workflow_router import router as workflows_router
from app.modules.identity.models import User

router = APIRouter(prefix="/ai-calling", tags=["AI Calling"])
router.include_router(agents_router)
router.include_router(workflows_router)
router.include_router(contacts_router)
router.include_router(campaigns_router)
router.include_router(assessments_router)
router.include_router(providers_router)
router.include_router(calls_router)
router.include_router(integrations_router)
router.include_router(webhooks_router)
router.include_router(voice_router)


@router.get("/status", response_model=CallingStatusRead)
async def calling_status(
    user: User = Depends(require_ai_calling_permission("ai_calling.setting.read")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    integrated = await crm_integration_enabled(db, user.tenant_id)
    blockers = []
    if not settings.INTEGRATION_LIVE_CALLS_ENABLED:
        blockers.append("Live calls are disabled by the deployment operator")
    if not settings.AI_CALLING_VOICE_RUNTIME_APPROVED:
        blockers.append("The voice runtime has not passed privacy and compliance approval")
    if not (settings.GEMINI_API_KEY or "").strip():
        blockers.append("The server-side Gemini Live API key is not configured")
    if (
        settings.ENVIRONMENT == "production"
        and "preview" in settings.GEMINI_LIVE_MODEL.lower()
    ):
        blockers.append("Production requires a verified GA Gemini Live model")
    return CallingStatusRead(
        tenant_id=user.tenant_id,
        enabled=True,
        crm_integration_enabled=integrated,
        mode="crm_integrated" if integrated else "standalone",
        live_calling_enabled=voice_runtime_ready(),
        live_calling_blockers=blockers,
    )


@router.get("/audit-events", response_model=list[CallingAuditEventRead])
async def calling_audit_events(
    limit: int = Query(100, ge=1, le=500),
    user: User = Depends(require_ai_calling_permission("ai_calling.audit.read")),
    db: AsyncSession = Depends(get_db),
):
    assert user.tenant_id is not None
    return await list_calling_audit_events(db, tenant_id=user.tenant_id, limit=limit)
