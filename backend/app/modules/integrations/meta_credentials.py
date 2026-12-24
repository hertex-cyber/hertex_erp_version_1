from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import mask
from app.core.exceptions import ValidationError
from app.modules.identity.models import User
from app.modules.settings.models import SettingSecret
from app.modules.settings.secrets import secrets_service

META_CONFIG_FIELDS: tuple[str, ...] = (
    "app_id",
    "app_secret",
    "redirect_uri",
    "config_id",
    "webhook_verify_token",
)
META_OAUTH_FIELDS: tuple[str, ...] = (
    "app_id",
    "app_secret",
    "redirect_uri",
    "config_id",
)
META_SECRET_FIELDS: frozenset[str] = frozenset({"app_secret", "webhook_verify_token"})
META_SECRET_KEY_PREFIX = "integrations.meta"
META_ENV_FIELDS: dict[str, str] = {
    "app_id": "META_APP_ID",
    "app_secret": "META_APP_SECRET",
    "redirect_uri": "META_OAUTH_REDIRECT_URI",
    "config_id": "META_OAUTH_CONFIG_ID",
    "webhook_verify_token": "META_WEBHOOK_VERIFY_TOKEN",
}
MAX_META_FIELD_LENGTH = 4096


def secret_key(field: str) -> str:
    return f"{META_SECRET_KEY_PREFIX}.{field}"


def _env_value(field: str) -> str:
    return str(getattr(settings, META_ENV_FIELDS[field], "") or "").strip()


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _validate_field(field: str, value: str) -> str:
    if not value or len(value) > MAX_META_FIELD_LENGTH:
        raise ValidationError(
            f"Meta {field} must be between 1 and {MAX_META_FIELD_LENGTH} characters",
            code="integrations.meta.invalid_field",
        )
    if "\n" in value or "\r" in value:
        raise ValidationError(
            f"Meta {field} must be a single line",
            code="integrations.meta.invalid_field",
        )
    if field == "app_id" and not re.fullmatch(r"[0-9]{5,30}", value):
        raise ValidationError(
            "Meta app ID must contain only digits",
            code="integrations.meta.invalid_app_id",
        )
    if field == "config_id" and not re.fullmatch(r"[A-Za-z0-9_-]{3,100}", value):
        raise ValidationError(
            "Meta OAuth config ID is invalid",
            code="integrations.meta.invalid_config_id",
        )
    if field == "redirect_uri":
        parsed = urlparse(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValidationError(
                "Meta OAuth redirect URI must be an http(s) URL without credentials, query or fragment",
                code="integrations.meta.invalid_redirect_uri",
            )
        if settings.ENVIRONMENT == "production" and parsed.scheme != "https":
            raise ValidationError(
                "Meta OAuth redirect URI must use HTTPS",
                code="integrations.meta.invalid_redirect_uri",
            )
    if field == "webhook_verify_token" and len(value) < 4:
        raise ValidationError(
            "Meta webhook verify token must be at least 4 characters",
            code="integrations.meta.invalid_webhook_token",
        )
    return value


async def _tenant_fields(
    db: AsyncSession, tenant_id: UUID | None
) -> dict[str, str]:
    if tenant_id is None:
        return {}
    rows = (
        await db.scalars(
            select(SettingSecret).where(
                SettingSecret.tenant_id == tenant_id,
                SettingSecret.key.in_([secret_key(field) for field in META_CONFIG_FIELDS]),
            )
        )
    ).all()
    if not rows:
        return {}
    values: dict[str, str] = {}
    for field in META_CONFIG_FIELDS:
        value = await secrets_service.get_plaintext(
            db,
            tenant_id=tenant_id,
            key=secret_key(field),
            intent="outbound",
        )
        cleaned = _clean(value)
        if cleaned:
            values[field] = cleaned
    return values


@dataclass(frozen=True, slots=True)
class MetaOAuthConfig:
    source: str
    app_id: str
    app_secret: str
    redirect_uri: str
    config_id: str
    missing: tuple[str, ...]


async def resolve_meta_oauth_config(
    db: AsyncSession, tenant_id: UUID | None
) -> MetaOAuthConfig:
    tenant = await _tenant_fields(db, tenant_id)
    source = "tenant" if tenant else "environment"
    values = tenant if tenant else {field: _env_value(field) for field in META_CONFIG_FIELDS}
    missing = tuple(field for field in META_OAUTH_FIELDS if not values.get(field))
    return MetaOAuthConfig(
        source=source,
        app_id=values.get("app_id", ""),
        app_secret=values.get("app_secret", ""),
        redirect_uri=values.get("redirect_uri", ""),
        config_id=values.get("config_id", ""),
        missing=missing,
    )


async def resolve_meta_webhook_config(
    db: AsyncSession, tenant_id: UUID | None
) -> tuple[str, str, str]:
    tenant = await _tenant_fields(db, tenant_id)
    source = "tenant" if tenant else "environment"
    values = tenant if tenant else {field: _env_value(field) for field in META_CONFIG_FIELDS}
    return source, values.get("app_secret", ""), values.get("webhook_verify_token", "")


async def resolve_meta_webhook_verify_token(
    db: AsyncSession, tenant_id: UUID | None
) -> str:
    _source, _app_secret, verify_token = await resolve_meta_webhook_config(db, tenant_id)
    return verify_token


async def resolve_meta_webhook_app_secret(
    db: AsyncSession, tenant_id: UUID | None
) -> str:
    _source, app_secret, _verify_token = await resolve_meta_webhook_config(db, tenant_id)
    return app_secret


def _public_base() -> str:
    return (settings.AI_CALLING_PUBLIC_BASE_URL or "").strip().rstrip("/")


def _default_redirect_uri() -> str:
    base = _public_base()
    return f"{base}/api/v1/integrations/social/meta/callback" if base else "/api/v1/integrations/social/meta/callback"


def _webhook_url(tenant_id: UUID | None) -> str:
    base = _public_base()
    path = f"/api/v1/integrations/meta/webhook/{tenant_id}" if tenant_id else "/api/v1/integrations/meta/webhook"
    return f"{base}{path}" if base else path


async def get_meta_config_view(
    db: AsyncSession, tenant_id: UUID | None
) -> dict[str, Any]:
    tenant = await _tenant_fields(db, tenant_id)
    source = "tenant" if tenant else "environment"
    values = tenant if tenant else {field: _env_value(field) for field in META_CONFIG_FIELDS}
    rows = {}
    if tenant_id is not None:
        rows = {
            row.key.removeprefix(f"{META_SECRET_KEY_PREFIX}."): row
            for row in (
                await db.scalars(
                    select(SettingSecret).where(
                        SettingSecret.tenant_id == tenant_id,
                        SettingSecret.key.in_(
                            [secret_key(field) for field in META_CONFIG_FIELDS]
                        ),
                    )
                )
            ).all()
        }
    missing = [field for field in META_OAUTH_FIELDS if not values.get(field)]
    webhook_missing = [
        field
        for field in ("app_secret", "webhook_verify_token")
        if not values.get(field)
    ]
    row_meta = {}
    for field in META_CONFIG_FIELDS:
        row = rows.get(field)
        if row is None:
            row_meta[field] = None
        else:
            row_meta[field] = {
                "configured": True,
                "mask": row.mask or mask(values.get(field, "")),
                "status": row.status,
                "rotated_at": row.rotated_at,
                "last_used_at": row.last_used_at,
            }
    return {
        "configured": not missing,
        "oauth_ready": not missing,
        "webhook_ready": not webhook_missing,
        "source": source,
        "app_id": values.get("app_id", ""),
        "app_secret_configured": bool(values.get("app_secret")),
        "app_secret_mask": mask(values.get("app_secret", "")),
        "redirect_uri": values.get("redirect_uri", ""),
        "config_id": values.get("config_id", ""),
        "webhook_verify_token_configured": bool(values.get("webhook_verify_token")),
        "webhook_verify_token_mask": mask(values.get("webhook_verify_token", "")),
        "missing_fields": missing,
        "webhook_missing_fields": webhook_missing,
        "fields": row_meta,
        "suggested_redirect_uri": _default_redirect_uri(),
        "webhook_url": _webhook_url(tenant_id),
        "oauth_callback_url": _default_redirect_uri(),
    }


def _existing_or_new(existing: dict[str, str], field: str, supplied: Any) -> str:
    candidate = _clean(supplied)
    if candidate:
        return _validate_field(field, candidate)
    if existing.get(field):
        return existing[field]
    raise ValidationError(
        f"Meta {field} is required",
        code="integrations.meta.missing_field",
    )


async def save_meta_config(
    db: AsyncSession,
    user: User,
    *,
    app_id: Any = None,
    app_secret: Any = None,
    redirect_uri: Any = None,
    config_id: Any = None,
    webhook_verify_token: Any = None,
    reason: str = "",
) -> dict[str, Any]:
    existing = await _tenant_fields(db, user.tenant_id)
    supplied = {
        "app_id": app_id,
        "app_secret": app_secret,
        "redirect_uri": redirect_uri,
        "config_id": config_id,
        "webhook_verify_token": webhook_verify_token,
    }
    values = {
        field: _existing_or_new(existing, field, supplied[field])
        for field in META_CONFIG_FIELDS
    }
    for field in META_CONFIG_FIELDS:
        await secrets_service.set_secret(
            db,
            user,
            key=secret_key(field),
            plaintext=values[field],
            reason=(reason or "")[:500],
        )
    return await get_meta_config_view(db, user.tenant_id)


async def validate_meta_config(
    db: AsyncSession, tenant_id: UUID | None
) -> dict[str, Any]:
    config = await resolve_meta_oauth_config(db, tenant_id)
    if config.missing:
        raise ValidationError(
            "Complete the Meta app credentials before testing the connection",
            code="integrations.meta.missing_field",
        )
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                f"https://graph.facebook.com/{settings.META_GRAPH_API_VERSION}/oauth/access_token",
                params={
                    "client_id": config.app_id,
                    "client_secret": config.app_secret,
                    "grant_type": "client_credentials",
                },
            )
    except httpx.HTTPError as exc:
        raise ValidationError(
            "Meta could not be reached; try again",
            code="integrations.meta.network_error",
        ) from exc
    if response.status_code in {400, 401, 403}:
        raise ValidationError(
            "Meta rejected the app credentials",
            code="integrations.meta.invalid_credentials",
        )
    if not response.is_success:
        raise ValidationError(
            "Meta returned an unexpected validation error",
            code="integrations.meta.unavailable",
        )
    return {"status": "valid", "app_id": config.app_id, "source": config.source}
