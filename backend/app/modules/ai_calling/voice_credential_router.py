from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ai_calling.permissions import require_ai_calling_permission
from app.modules.ai_calling.provider_service import voice_runtime_blockers
from app.modules.ai_calling.schemas import (
    VoiceCredentialRead,
    VoiceCredentialUpsert,
    VoiceCredentialValidationRead,
)
from app.modules.ai_calling.voice_credentials import (
    delete_gemini_api_key,
    gemini_credential_view,
    save_gemini_api_key,
    validate_gemini_api_key,
)
from app.modules.identity.models import User

router = APIRouter(tags=["AI Calling · Voice credentials"])


async def _credential_read(db: AsyncSession, tenant_id) -> dict:
    view = await gemini_credential_view(db, tenant_id)
    blockers = await voice_runtime_blockers(db, tenant_id)
    return {**view, "runtime_ready": not blockers, "blockers": blockers}


@router.get("/voice-credentials", response_model=VoiceCredentialRead)
async def get_voice_credentials(
    user: User = Depends(
        require_ai_calling_permission("ai_calling.providerconnection.read")
    ),
    db: AsyncSession = Depends(get_db),
):
    return await _credential_read(db, user.tenant_id)


@router.put("/voice-credentials", response_model=VoiceCredentialRead)
async def save_voice_credentials(
    payload: VoiceCredentialUpsert,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.provider.manage")),
    db: AsyncSession = Depends(get_db),
):
    await save_gemini_api_key(
        db,
        user,
        api_key=payload.api_key,
        reason=payload.reason or "",
    )
    return await _credential_read(db, user.tenant_id)


@router.delete("/voice-credentials", response_model=VoiceCredentialRead)
async def remove_voice_credentials(
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.provider.manage")),
    db: AsyncSession = Depends(get_db),
):
    await delete_gemini_api_key(db, user)
    return await _credential_read(db, user.tenant_id)


@router.post("/voice-credentials/validate", response_model=VoiceCredentialValidationRead)
async def validate_voice_credentials(
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.provider.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await validate_gemini_api_key(db, user.tenant_id)
