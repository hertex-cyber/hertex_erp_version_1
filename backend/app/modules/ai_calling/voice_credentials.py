from __future__ import annotations

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import mask
from app.core.exceptions import NotFoundError, ValidationError
from app.modules.identity.models import User
from app.modules.settings.models import SettingSecret
from app.modules.settings.secrets import secrets_service

GEMINI_API_KEY = "ai_calling.gemini.api_key"
MAX_GEMINI_KEY_LENGTH = 4096
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"


def _clean_key(value: str | None) -> str:
    return (value or "").strip()


def _validate_key(value: str | None) -> str:
    key = _clean_key(value)
    if not key or len(key) > MAX_GEMINI_KEY_LENGTH:
        raise ValidationError(
            "Gemini API key must be between 1 and 4096 characters",
            code="ai_calling.gemini.invalid_key",
        )
    if any(char.isspace() for char in key):
        raise ValidationError(
            "Gemini API key must not contain whitespace",
            code="ai_calling.gemini.invalid_key",
        )
    return key


async def _tenant_secret(
    db: AsyncSession, tenant_id: UUID | None
) -> tuple[Optional[str], Optional[SettingSecret]]:
    if tenant_id is None:
        return None, None
    row = await db.scalar(
        select(SettingSecret).where(
            SettingSecret.tenant_id == tenant_id,
            SettingSecret.key == GEMINI_API_KEY,
        )
    )
    if row is None:
        return None, None
    value = await secrets_service.get_plaintext(
        db, tenant_id=tenant_id, key=GEMINI_API_KEY, intent="outbound"
    )
    return (_clean_key(value) or None), row


async def resolve_gemini_api_key(
    db: AsyncSession, tenant_id: UUID | None
) -> tuple[Optional[str], str]:
    tenant_key, _row = await _tenant_secret(db, tenant_id)
    if tenant_key:
        return tenant_key, "tenant"
    environment_key = _clean_key(settings.GEMINI_API_KEY)
    if environment_key:
        return environment_key, "environment"
    return None, "none"


async def gemini_credential_view(
    db: AsyncSession, tenant_id: UUID | None
) -> dict[str, Any]:
    key, source = await resolve_gemini_api_key(db, tenant_id)
    row = None
    if source == "tenant":
        row = await db.scalar(
            select(SettingSecret).where(
                SettingSecret.tenant_id == tenant_id,
                SettingSecret.key == GEMINI_API_KEY,
            )
        )
    elif tenant_id is not None:
        # The tenant may have a stored key that could not be decrypted; expose
        # its masked metadata so an administrator can replace it.
        row = await db.scalar(
            select(SettingSecret).where(
                SettingSecret.tenant_id == tenant_id,
                SettingSecret.key == GEMINI_API_KEY,
            )
        )
    if row is not None and source == "tenant":
        masked = row.mask or mask(key or "")
        rotated_at: datetime | None = row.rotated_at
        last_used_at: datetime | None = row.last_used_at
        status = row.status
    elif key:
        masked = mask(key)
        rotated_at = None
        last_used_at = None
        status = "active"
    else:
        masked = ""
        rotated_at = None
        last_used_at = None
        status = "missing"
    return {
        "provider": "gemini",
        "configured": bool(key),
        "source": source,
        "mask": masked,
        "status": status,
        "model": settings.GEMINI_LIVE_MODEL,
        "rotated_at": rotated_at,
        "last_used_at": last_used_at,
        "tenant_credential_configured": row is not None,
    }


async def save_gemini_api_key(
    db: AsyncSession,
    user: User,
    *,
    api_key: str,
    reason: str = "",
) -> dict[str, Any]:
    value = _validate_key(api_key)
    await secrets_service.set_secret(
        db,
        user,
        key=GEMINI_API_KEY,
        plaintext=value,
        reason=reason[:500],
    )
    return await gemini_credential_view(db, user.tenant_id)


async def delete_gemini_api_key(db: AsyncSession, user: User) -> dict[str, Any]:
    row = await db.scalar(
        select(SettingSecret).where(
            SettingSecret.tenant_id == user.tenant_id,
            SettingSecret.key == GEMINI_API_KEY,
        )
    )
    if row is None:
        raise NotFoundError("No tenant Gemini API key is configured")
    await secrets_service.delete(db, user, key=GEMINI_API_KEY)
    return await gemini_credential_view(db, user.tenant_id)


async def validate_gemini_api_key(
    db: AsyncSession, tenant_id: UUID | None
) -> dict[str, Any]:
    key, source = await resolve_gemini_api_key(db, tenant_id)
    if not key:
        raise ValidationError(
            "Add a Gemini API key before validating the voice provider",
            code="ai_calling.gemini.missing_key",
        )
    model = settings.GEMINI_LIVE_MODEL.strip()
    if not model or len(model) > 120 or any(char.isspace() for char in model):
        raise ValidationError(
            "Gemini Live model configuration is invalid",
            code="ai_calling.gemini.invalid_model",
        )
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                f"{GEMINI_MODELS_URL}/{model}",
                headers={"x-goog-api-key": key},
            )
    except httpx.HTTPError as exc:
        raise ValidationError(
            "Gemini could not be reached; try again",
            code="ai_calling.gemini.network_error",
        ) from exc
    if response.status_code in {400, 401, 403}:
        raise ValidationError(
            "Gemini rejected the API key or model",
            code="ai_calling.gemini.invalid_key",
        )
    if not response.is_success:
        raise ValidationError(
            "Gemini returned an unexpected validation error",
            code="ai_calling.gemini.unavailable",
        )
    return {
        "status": "valid",
        "model": model,
        "source": source,
    }
