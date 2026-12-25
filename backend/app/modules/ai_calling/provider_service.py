import ipaddress
import json
import re
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlparse
from uuid import UUID

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import SecretDecryptionError, decrypt, encrypt, mask
from app.core.exceptions import ForbiddenError, NotFoundError, ValidationError
from app.modules.ai_calling.call_schemas import (
    ProviderCatalogItem,
    ProviderConnectionRead,
    ProviderConnectionUpsert,
)
from app.modules.ai_calling.models import (
    CallingAgent,
    CallingAgentVersion,
    CallingProviderConnection,
)
from app.modules.ai_calling.provider_contract import CallingProvider, ProviderError
from app.modules.ai_calling.provider_registry import (
    available_providers,
    get_provider,
    is_provider_available,
)
from app.modules.ai_calling.service import record_calling_audit
from app.modules.ai_calling.voice_credentials import resolve_gemini_api_key
from app.modules.identity.models import User


def live_calling_enabled() -> bool:
    return (
        settings.INTEGRATION_LIVE_CALLS_ENABLED
        and settings.AI_CALLING_VOICE_RUNTIME_APPROVED
    )


def _production_model_ready() -> bool:
    model = settings.GEMINI_LIVE_MODEL.strip().lower()
    return bool(model) and (
        settings.ENVIRONMENT != "production" or "preview" not in model
    )


def voice_runtime_platform_ready() -> bool:
    return live_calling_enabled() and _production_model_ready()


async def voice_runtime_blockers(
    db: AsyncSession, tenant_id: UUID | None
) -> list[str]:
    blockers: list[str] = []
    if not settings.INTEGRATION_LIVE_CALLS_ENABLED:
        blockers.append("Live calls are disabled by the deployment operator")
    if not settings.AI_CALLING_VOICE_RUNTIME_APPROVED:
        blockers.append("The voice runtime has not passed privacy and compliance approval")
    if not _production_model_ready():
        blockers.append("Production requires a verified GA Gemini Live model")
    api_key, _source = await resolve_gemini_api_key(db, tenant_id)
    if not api_key:
        blockers.append("Add a Gemini Live API key in AI Calling settings")
    return blockers


async def voice_runtime_ready(db: AsyncSession, tenant_id: UUID | None) -> bool:
    return not await voice_runtime_blockers(db, tenant_id)


def _require_production_encryption_key() -> None:
    if (
        settings.ENVIRONMENT == "production"
        and len(settings.SETTINGS_ENCRYPTION_KEY.strip()) < 32
    ):
        raise ValidationError(
            "Set a strong SETTINGS_ENCRYPTION_KEY (at least 32 characters) before "
            "saving telephony credentials"
        )


def _tenant_id(user: User) -> UUID:
    if user.tenant_id is None:
        raise ForbiddenError("AI Calling requires a workspace")
    return user.tenant_id


def _connection_read(connection: CallingProviderConnection) -> ProviderConnectionRead:
    return ProviderConnectionRead(
        id=connection.id,
        tenant_id=connection.tenant_id,
        provider=connection.provider,
        name=connection.name,
        status=connection.status,
        config=connection.config or {},
        credentials_configured=connection.credentials_ciphertext is not None,
        credentials_hint=connection.credentials_hint,
        last_validated_at=connection.last_validated_at,
        last_error=connection.last_error,
        created_at=connection.created_at,
        updated_at=connection.updated_at,
    )


async def get_connection(
    db: AsyncSession,
    tenant_id: UUID,
    provider: str,
    *,
    active_only: bool = False,
) -> Optional[CallingProviderConnection]:
    stmt = select(CallingProviderConnection).where(
        CallingProviderConnection.tenant_id == tenant_id,
        CallingProviderConnection.provider == provider,
        CallingProviderConnection.is_active.is_(True),
    )
    if active_only:
        stmt = stmt.where(CallingProviderConnection.status == "active")
    return await db.scalar(stmt)


def decrypt_credentials(connection: CallingProviderConnection) -> dict[str, Any]:
    if connection.credentials_ciphertext is None:
        return {}
    if connection.credentials_nonce is None or connection.credentials_key_version is None:
        raise ValidationError("Provider credentials are incomplete")
    try:
        raw = decrypt(
            bytes(connection.credentials_ciphertext),
            bytes(connection.credentials_nonce),
            connection.credentials_key_version,
        )
        data = json.loads(raw)
    except (SecretDecryptionError, ValueError, TypeError) as exc:
        raise ValidationError(
            "Provider credentials could not be decrypted; re-enter them"
        ) from exc
    if not isinstance(data, dict):
        raise ValidationError("Provider credentials are invalid")
    return data


def build_provider_for_connection(
    connection: CallingProviderConnection,
) -> CallingProvider:
    return get_provider(
        connection.provider,
        decrypt_credentials(connection),
        connection.config or {},
    )


def _validate_twilio_urls(config: dict[str, Any]) -> None:
    key = "webhook_base_url"
    value = str(config.get(key) or "").strip()
    parsed = urlparse(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValidationError(f"Twilio {key} must be a public HTTPS origin")
    hostname = parsed.hostname.lower()
    if (
        hostname == "localhost"
        or hostname.endswith((".localhost", ".local"))
        or "." not in hostname
    ):
        raise ValidationError(f"Twilio {key} must use a public hostname")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
    if address is not None and (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_unspecified
    ):
        raise ValidationError(f"Twilio {key} must not use a private IP address")
    inbound_number = str(config.get("inbound_number") or "").strip()
    inbound_agent_id = str(config.get("inbound_agent_id") or "").strip()
    if bool(inbound_number) != bool(inbound_agent_id):
        raise ValidationError(
            "Twilio inbound_number and inbound_agent_id must be configured together"
        )
    if inbound_number and not re.fullmatch(r"\+[1-9]\d{6,14}", inbound_number):
        raise ValidationError("Twilio inbound_number must be an E.164 number")
    if inbound_agent_id:
        try:
            UUID(inbound_agent_id)
        except ValueError as exc:
            raise ValidationError("Twilio inbound_agent_id must be a UUID") from exc


async def list_provider_catalog(
    db: AsyncSession, user: User
) -> list[ProviderCatalogItem]:
    tenant_id = _tenant_id(user)
    rows = list(
        (
            await db.scalars(
                select(CallingProviderConnection).where(
                    CallingProviderConnection.tenant_id == tenant_id,
                    CallingProviderConnection.is_active.is_(True),
                )
            )
        ).all()
    )
    by_provider = {row.provider: row for row in rows}
    items: list[ProviderCatalogItem] = []
    known = {item["name"] for item in available_providers()}
    for entry in available_providers():
        connection = by_provider.get(entry["name"])
        items.append(
            ProviderCatalogItem(
                name=entry["name"],
                label=entry["label"],
                connection=_connection_read(connection) if connection else None,
            )
        )
    for name, connection in sorted(by_provider.items()):
        if name not in known:
            items.append(
                ProviderCatalogItem(
                    name=name,
                    label=name,
                    available=is_provider_available(name),
                    connection=_connection_read(connection),
                )
            )
    return items


async def upsert_connection(
    db: AsyncSession,
    user: User,
    provider: str,
    payload: ProviderConnectionUpsert,
    request: Optional[Request] = None,
) -> ProviderConnectionRead:
    tenant_id = _tenant_id(user)
    if not is_provider_available(provider):
        raise ValidationError(f"Telephony provider '{provider}' is not available")
    connection = await get_connection(db, tenant_id, provider)
    existing = connection is not None
    if connection is None:
        if payload.credentials is None or not payload.credentials:
            raise ValidationError("Provider credentials are required")
        connection = CallingProviderConnection(
            tenant_id=tenant_id,
            created_by_id=user.id,
            provider=provider,
            name=payload.name or provider.title(),
            status="unvalidated",
            config=payload.config,
        )
        db.add(connection)
    else:
        if payload.name is not None:
            connection.name = payload.name
        if connection.config != payload.config:
            connection.status = "unvalidated"
            connection.last_error = None
        connection.config = payload.config
        if payload.credentials is not None:
            if not payload.credentials:
                raise ValidationError("Provider credentials cannot be empty")
            connection.status = "unvalidated"
            connection.last_error = None
    if payload.credentials is not None:
        _require_production_encryption_key()
        raw = json.dumps(payload.credentials, sort_keys=True, separators=(",", ":"))
        ciphertext, nonce, key_version = encrypt(raw)
        connection.credentials_ciphertext = ciphertext
        connection.credentials_nonce = nonce
        connection.credentials_key_version = key_version
        first_value = next(iter(payload.credentials.values()), "")
        connection.credentials_hint = mask(str(first_value)) if first_value else "••••"
    await db.flush()
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="provider.connection.updated" if existing else "provider.connection.created",
        entity_type="provider_connection",
        entity_id=connection.id,
        payload={
            "provider": provider,
            "name": connection.name,
            "status": connection.status,
            "config_keys": sorted((connection.config or {}).keys()),
            "credentials_updated": payload.credentials is not None,
        },
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(connection)
    return _connection_read(connection)


async def validate_connection(
    db: AsyncSession,
    user: User,
    provider: str,
    request: Optional[Request] = None,
) -> ProviderConnectionRead:
    tenant_id = _tenant_id(user)
    connection = await get_connection(db, tenant_id, provider)
    if connection is None:
        raise NotFoundError(f"Provider '{provider}' is not configured")
    error_code: Optional[str] = None
    try:
        if provider == "twilio":
            _validate_twilio_urls(connection.config or {})
            from_number = str((connection.config or {}).get("from_number") or "").strip()
            if not re.fullmatch(r"\+[1-9]\d{6,14}", from_number):
                raise ValidationError("Twilio from_number must be an E.164 number")
            inbound_agent_id = str(
                (connection.config or {}).get("inbound_agent_id") or ""
            ).strip()
            if inbound_agent_id:
                agent = await db.scalar(
                    select(CallingAgent).where(
                        CallingAgent.id == UUID(inbound_agent_id),
                        CallingAgent.tenant_id == tenant_id,
                        CallingAgent.is_active.is_(True),
                        CallingAgent.status == "active",
                    )
                )
                if agent is None or agent.published_version_number is None:
                    raise ValidationError(
                        "Twilio inbound_agent_id must refer to a published tenant agent"
                    )
                version = await db.scalar(
                    select(CallingAgentVersion).where(
                        CallingAgentVersion.tenant_id == tenant_id,
                        CallingAgentVersion.agent_id == agent.id,
                        CallingAgentVersion.version_number == agent.published_version_number,
                        CallingAgentVersion.status == "published",
                    )
                )
                if version is None:
                    raise ValidationError(
                        "Twilio inbound agent has no published agent version"
                    )
                if not str((version.config or {}).get("identity_disclosure") or "").strip():
                    raise ValidationError(
                        "Twilio inbound agent requires an identity_disclosure"
                    )
        adapter = build_provider_for_connection(connection)
        result = await adapter.validate_credentials(
            decrypt_credentials(connection), connection.config or {}
        )
        connection.status = "active"
        connection.last_error = None
        connection.last_validated_at = datetime.now(timezone.utc)
    except ProviderError as exc:
        connection.status = "error"
        connection.last_error = exc.message
        connection.last_validated_at = datetime.now(timezone.utc)
        error_code = exc.code
        result = {"error": exc.message}
    except ValidationError as exc:
        connection.status = "error"
        connection.last_error = exc.detail
        connection.last_validated_at = datetime.now(timezone.utc)
        error_code = exc.code
        result = {"error": exc.detail}
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="provider.connection.validated",
        entity_type="provider_connection",
        entity_id=connection.id,
        payload={
            "provider": provider,
            "status": connection.status,
            "result": result,
            "error_code": error_code,
        },
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(connection)
    return _connection_read(connection)
