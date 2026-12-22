from uuid import UUID

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_permissions
from app.core.exceptions import ForbiddenError
from app.db.session import get_db
from app.modules.identity.models import User
from app.modules.settings.service import settings_service

AI_CALLING_ENABLED_KEY = "features.module.ai_calling.enabled"
CRM_INTEGRATION_ENABLED_KEY = "ai_calling.integration.crm.enabled"


async def ai_calling_enabled(db: AsyncSession, tenant_id: UUID) -> bool:
    return bool(
        await settings_service.get(db, tenant_id=tenant_id, key=AI_CALLING_ENABLED_KEY, default=False)
    )


async def crm_integration_enabled(db: AsyncSession, tenant_id: UUID) -> bool:
    return bool(
        await settings_service.get(
            db, tenant_id=tenant_id, key=CRM_INTEGRATION_ENABLED_KEY, default=False
        )
    )


async def require_ai_calling_enabled(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> User:
    if not user.tenant_id:
        raise ForbiddenError("AI Calling requires a workspace")
    if not await ai_calling_enabled(db, user.tenant_id):
        raise ForbiddenError("AI Calling is not enabled for this workspace")
    return user


def require_ai_calling_permission(*codes: str):
    permission = require_permissions(*codes)

    async def dependency(
        user: User = Depends(require_ai_calling_enabled),
        _: User = Depends(permission),
    ) -> User:
        return user

    return dependency
