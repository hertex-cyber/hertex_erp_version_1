"""Tenant-scoped WhatsApp Business (Meta Cloud API) account and template service."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import SecretDecryptionError, decrypt, encrypt
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.modules.crm.models import SocialAccount
from app.modules.identity.models import User
from app.modules.integrations.adapters import DeliveryResult, WhatsAppCloudAdapter
from app.modules.integrations.models import ChannelBinding, ChannelMessage, WhatsAppAccount

logger = logging.getLogger("hertex.whatsapp")

LOCAL_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
META_PLACEHOLDER_RE = re.compile(r"\{\{\s*(\d+)\s*\}\}")
META_TEMPLATE_STATUS_MAP = {
    "APPROVED": "approved",
    "REJECTED": "rejected",
    "PENDING": "pending",
    "PAUSED": "paused",
    "DISABLED": "disabled",
    "DELETED": "deleted",
    "IN_APPEAL": "pending",
    "PENDING_DELETION": "disabled",
}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def normalize_whatsapp_phone(value: str | None) -> str:
    digits = re.sub(r"\D", "", value or "")
    if not digits:
        return ""
    if len(digits) == 10 and settings.WHATSAPP_DEFAULT_COUNTRY_CODE:
        digits = f"{settings.WHATSAPP_DEFAULT_COUNTRY_CODE}{digits}"
    return digits


def _put_token(account: WhatsAppAccount, token: str, expires_at: datetime | None) -> None:
    ciphertext, nonce, key_version = encrypt(token)
    account.access_token_ciphertext = ciphertext
    account.access_token_nonce = nonce
    account.access_token_key_version = key_version
    account.token_expires_at = expires_at


def account_token(account: WhatsAppAccount) -> Optional[str]:
    if not account.access_token_ciphertext or account.access_token_nonce is None:
        return None
    try:
        return decrypt(
            account.access_token_ciphertext,
            account.access_token_nonce or b"",
            account.access_token_key_version or 0,
        )
    except SecretDecryptionError as exc:
        raise ForbiddenError(
            "WhatsApp connection is unreadable; reconnect the account"
        ) from exc


async def list_accounts(db: AsyncSession, tenant_id: UUID) -> list[WhatsAppAccount]:
    return list(
        (
            await db.scalars(
                select(WhatsAppAccount)
                .where(
                    WhatsAppAccount.tenant_id == tenant_id,
                    WhatsAppAccount.is_active.is_(True),
                )
                .order_by(WhatsAppAccount.is_default.desc(), WhatsAppAccount.created_at.asc())
            )
        ).all()
    )


async def get_account_scoped(
    db: AsyncSession, tenant_id: UUID, account_id: UUID
) -> WhatsAppAccount:
    account = await db.scalar(
        select(WhatsAppAccount).where(
            WhatsAppAccount.id == account_id,
            WhatsAppAccount.tenant_id == tenant_id,
        )
    )
    if account is None:
        raise NotFoundError("WhatsApp account not found")
    return account


async def resolve_account(
    db: AsyncSession, tenant_id: UUID, account_id: UUID | None = None
) -> Optional[WhatsAppAccount]:
    if account_id is not None:
        account = await get_account_scoped(db, tenant_id, account_id)
        if not account.is_active:
            raise ConflictError("WhatsApp account is inactive")
        return account
    return await db.scalar(
        select(WhatsAppAccount)
        .where(
            WhatsAppAccount.tenant_id == tenant_id,
            WhatsAppAccount.is_active.is_(True),
        )
        .order_by(WhatsAppAccount.is_default.desc(), WhatsAppAccount.created_at.asc())
        .limit(1)
    )


async def _upsert_whatsapp_binding(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    user_id: UUID,
    provider: str,
    external_ref: str,
    label: str,
    metadata: dict[str, Any],
) -> None:
    binding = await db.scalar(
        select(ChannelBinding).where(
            ChannelBinding.provider == provider,
            ChannelBinding.external_ref == external_ref,
        )
    )
    if binding is not None and binding.tenant_id != tenant_id:
        raise ConflictError("This WhatsApp account is already connected to another workspace")
    if binding is None:
        db.add(
            ChannelBinding(
                tenant_id=tenant_id,
                created_by_id=user_id,
                provider=provider,
                external_ref=external_ref,
                label=label,
                metadata_json=metadata,
            )
        )
    else:
        binding.label = label
        binding.metadata_json = metadata
        binding.is_active = True


async def upsert_connected_account(
    db: AsyncSession,
    *,
    user: User,
    phone_number_id: str,
    waba_id: str | None,
    display_name: str,
    display_phone_number: str | None,
    token: str,
    expires_at: datetime | None,
    metadata: dict[str, Any] | None = None,
) -> WhatsAppAccount:
    if user.tenant_id is None:
        raise ValidationError("A tenant is required to connect WhatsApp")
    other_account = await db.scalar(
        select(WhatsAppAccount.id).where(
            WhatsAppAccount.tenant_id != user.tenant_id,
            WhatsAppAccount.phone_number_id == phone_number_id,
            WhatsAppAccount.is_active.is_(True),
        )
    )
    if other_account is not None:
        raise ConflictError("This WhatsApp account is already connected to another workspace")
    account = await db.scalar(
        select(WhatsAppAccount).where(
            WhatsAppAccount.tenant_id == user.tenant_id,
            WhatsAppAccount.phone_number_id == phone_number_id,
        )
    )
    if account is None:
        account = WhatsAppAccount(
            tenant_id=user.tenant_id,
            created_by_id=user.id,
            phone_number_id=phone_number_id,
            is_default=False,
        )
        db.add(account)
    account.waba_id = waba_id or account.waba_id
    account.verified_name = display_name
    account.display_phone_number = display_phone_number
    account.provider_metadata = {
        **(account.provider_metadata or {}),
        **(metadata or {}),
    }
    account.is_active = True
    account.is_default = bool(account.is_default)
    _put_token(account, token, expires_at)
    await db.flush()
    await _upsert_whatsapp_binding(
        db,
        tenant_id=user.tenant_id,
        user_id=user.id,
        provider="whatsapp",
        external_ref=phone_number_id,
        label=display_name,
        metadata={"channel": "whatsapp", "waba_id": waba_id},
    )
    if waba_id:
        await _upsert_whatsapp_binding(
            db,
            tenant_id=user.tenant_id,
            user_id=user.id,
            provider="whatsapp_waba",
            external_ref=waba_id,
            label=display_name,
            metadata={"channel": "whatsapp", "phone_number_id": phone_number_id},
        )
    return account


async def ensure_default_account(db: AsyncSession, tenant_id: UUID) -> None:
    accounts = await list_accounts(db, tenant_id)
    if accounts and not any(account.is_default for account in accounts):
        accounts[0].is_default = True
        await db.flush()


def account_view(account: WhatsAppAccount) -> dict[str, Any]:
    return {
        "id": account.id,
        "tenant_id": account.tenant_id,
        "phone_number_id": account.phone_number_id,
        "waba_id": account.waba_id,
        "display_name": account.verified_name,
        "verified_name": account.verified_name,
        "display_phone_number": account.display_phone_number,
        "quality_rating": account.quality_rating,
        "messaging_limit_tier": account.messaging_limit_tier,
        "is_default": account.is_default,
        "connected": account.connected,
        "token_configured": account.access_token_ciphertext is not None,
        "token_expires_at": account.token_expires_at,
        "webhook_subscribed_at": account.webhook_subscribed_at,
        "last_synced_at": account.last_synced_at,
        "is_active": account.is_active,
        "provider_metadata": account.provider_metadata or {},
        "created_at": account.created_at,
    }


def _template_variables_in_body(body: str) -> list[str]:
    return [match.group(1) for match in LOCAL_PLACEHOLDER_RE.finditer(body or "")]


def compile_template_version(template: Any, version: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Compile local ``{{var}}`` templates into Meta components and mapping."""
    mapping = dict(version.parameter_mapping or {})
    if version.provider_components:
        components = list(version.provider_components)
        if not mapping.get("body"):
            body_component = next(
                (comp for comp in components if comp.get("type") == "body"), None
            )
            if body_component:
                mapping["body"] = [
                    f"param_{int(match.group(1))}"
                    for match in META_PLACEHOLDER_RE.finditer(
                        str(body_component.get("text") or "")
                    )
                ]
        return components, mapping
    counter = 0
    index_by_name: dict[str, int] = {}
    unique_names: list[str] = []

    def replace(match: re.Match[str]) -> str:
        nonlocal counter
        name = match.group(1)
        if name not in index_by_name:
            counter += 1
            index_by_name[name] = counter
            unique_names.append(name)
        return "{{" + str(index_by_name[name]) + "}}"

    compiled_body = LOCAL_PLACEHOLDER_RE.sub(replace, version.body or "")
    body_component: dict[str, Any] = {"type": "body", "text": compiled_body}
    if unique_names:
        examples_list = [name.replace("_", " ").title() for name in unique_names]
        body_component["example"] = {"body_text": [examples_list]}
        mapping["body"] = unique_names
        mapping["variable_order"] = unique_names
    else:
        mapping["body"] = []
    components = [body_component]
    return components, mapping


def build_template_components(
    version: Any, variables: dict[str, Any]
) -> list[dict[str, Any]]:
    mapping = version.parameter_mapping or {}
    components: list[dict[str, Any]] = []
    body_names = mapping.get("body")
    if body_names is None:
        body_names = _template_variables_in_body(version.body or "")
    if body_names:
        params = [
            {"type": "text", "text": "" if variables.get(name) is None else str(variables.get(name, ""))}
            for name in body_names
        ]
        components.append({"type": "body", "parameters": params})
    header_names = mapping.get("header") or []
    if header_names:
        components.append(
            {
                "type": "header",
                "parameters": [
                    {
                        "type": "text",
                        "text": "" if variables.get(name) is None else str(variables.get(name, "")),
                    }
                    for name in header_names
                ],
            }
        )
    for index, button_names in enumerate(mapping.get("buttons") or []):
        if not isinstance(button_names, list) or not button_names:
            continue
        components.append(
            {
                "type": "button",
                "sub_type": "url",
                "index": str(index),
                "parameters": [
                    {
                        "type": "text",
                        "text": "" if variables.get(name) is None else str(variables.get(name, "")),
                    }
                    for name in button_names
                ],
            }
        )
    return components


def template_parameters_snapshot(version: Any, variables: dict[str, Any]) -> list[Any]:
    mapping = version.parameter_mapping or {}
    names = mapping.get("body")
    if names is None:
        names = _template_variables_in_body(version.body or "")
    return ["" if variables.get(name) is None else str(variables.get(name, "")) for name in names]


def _adapter_for_account(account: WhatsAppAccount) -> WhatsAppCloudAdapter:
    token = account_token(account)
    if not token:
        raise ForbiddenError("WhatsApp account is not connected")
    if account.token_expires_at and account.token_expires_at <= now_utc():
        raise ForbiddenError("WhatsApp connection expired; reconnect the account")
    return WhatsAppCloudAdapter(
        token=token,
        phone_number_id=account.phone_number_id,
        api_base=settings.WHATSAPP_API_BASE,
        api_version=settings.WHATSAPP_API_VERSION,
        simulated=settings.WHATSAPP_SIMULATED,
    )


async def send_template_message(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    account_id: UUID | None,
    to: str,
    template_name: str,
    language: str,
    components: list[dict[str, Any]],
) -> tuple[DeliveryResult, WhatsAppAccount]:
    account = await resolve_account(db, tenant_id, account_id)
    if account is None:
        raise ValidationError(
            "Connect a WhatsApp Business account before sending WhatsApp templates"
        )
    if not template_name:
        raise ValidationError("Meta template name is required for WhatsApp campaigns")
    adapter = _adapter_for_account(account)
    result = await adapter.send_template(
        to=to, name=template_name, language=language or "en", components=components
    )
    return result, account


async def whatsapp_feature_enabled(db: AsyncSession, tenant_id: UUID | None) -> bool:
    if tenant_id is None:
        return True
    try:
        from app.modules.settings.service import settings_service

        value = await settings_service.resolve(
            db,
            tenant_id=tenant_id,
            key="features.module.marketing.whatsapp.enabled",
            default=True,
        )
        return bool(value)
    except Exception:
        return True


async def ensure_whatsapp_enabled(db: AsyncSession, tenant_id: UUID | None) -> None:
    if not await whatsapp_feature_enabled(db, tenant_id):
        raise ForbiddenError(
            "WhatsApp automation is disabled for this workspace",
            code="WHATSAPP_AUTOMATION_DISABLED",
        )


def _quality_score(value: Any) -> str | None:
    if isinstance(value, dict):
        score = value.get("score") or value.get("rating")
        return str(score) if score else None
    return str(value) if value else None


async def refresh_account(db: AsyncSession, account: WhatsAppAccount) -> dict[str, Any]:
    """Refresh phone metadata and quality/limit health from Meta Graph API."""
    adapter = _adapter_for_account(account)
    metadata = dict(account.provider_metadata or {})
    try:
        data = await adapter.graph_request(
            "GET",
            account.phone_number_id,
            params={
                "fields": (
                    "id,display_phone_number,verified_name,quality_rating,"
                    "platform_type,code_verification_status,messaging_limit_tier"
                )
            },
        )
    except RuntimeError as exc:
        metadata.update(
            {
                "health": "error",
                "health_error": str(exc)[:500],
                "health_checked_at": now_utc().isoformat(),
            }
        )
        account.provider_metadata = metadata
        await db.flush()
        raise
    if data.get("display_phone_number"):
        account.display_phone_number = str(data["display_phone_number"])[:40]
    if data.get("verified_name"):
        account.verified_name = str(data["verified_name"])[:200]
    quality = _quality_score(data.get("quality_rating"))
    if quality:
        account.quality_rating = quality[:40]
    if data.get("messaging_limit_tier"):
        account.messaging_limit_tier = str(data["messaging_limit_tier"])[:80]
    metadata.update(
        {
            "health": "healthy",
            "health_error": None,
            "health_checked_at": now_utc().isoformat(),
            "platform_type": data.get("platform_type"),
            "code_verification_status": data.get("code_verification_status"),
        }
    )
    account.provider_metadata = metadata
    account.last_synced_at = now_utc()
    await db.flush()
    return {"status": "ok", "account": account_view(account)}


async def check_account_subscription(
    adapter: WhatsAppCloudAdapter, account: WhatsAppAccount
) -> bool:
    if not account.waba_id:
        return False
    data = await adapter.graph_request("GET", f"{account.waba_id}/subscribed_apps")
    rows = data.get("data") if isinstance(data.get("data"), list) else []
    subscribed = bool(rows)
    if subscribed:
        account.webhook_subscribed_at = now_utc()
    return subscribed


async def subscribe_account_webhook(
    db: AsyncSession, account: WhatsAppAccount
) -> dict[str, Any]:
    if not account.waba_id:
        raise ValidationError("WhatsApp account is missing its WABA ID; reconnect the account")
    adapter = _adapter_for_account(account)
    await adapter.graph_request("POST", f"{account.waba_id}/subscribed_apps")
    account.webhook_subscribed_at = now_utc()
    metadata = {
        **(account.provider_metadata or {}),
        "webhook_subscription": "subscribed",
    }
    account.provider_metadata = metadata
    await db.flush()
    return {"status": "subscribed", "account": account_view(account)}


async def validate_account(db: AsyncSession, account: WhatsAppAccount) -> dict[str, Any]:
    if not account.waba_id:
        raise ValidationError("WhatsApp account is missing its WABA ID; reconnect the account")
    await refresh_account(db, account)
    adapter = _adapter_for_account(account)
    subscribed = False
    subscription_error = None
    try:
        subscribed = await check_account_subscription(adapter, account)
    except RuntimeError as exc:
        subscription_error = str(exc)[:500]
    metadata = {
        **(account.provider_metadata or {}),
        "webhook_subscription": "subscribed" if subscribed else "not_subscribed",
        "webhook_subscription_error": subscription_error,
    }
    account.provider_metadata = metadata
    await db.flush()
    return {
        "status": "valid",
        "webhook_subscribed": subscribed,
        "subscription_error": subscription_error,
        "account": account_view(account),
    }


async def process_account_health_update(
    db: AsyncSession,
    tenant_id: UUID,
    phone_number_id: str | None,
    value: dict[str, Any],
) -> dict[str, Any]:
    if not phone_number_id:
        return {"status": "ignored"}
    account = await db.scalar(
        select(WhatsAppAccount).where(
            WhatsAppAccount.tenant_id == tenant_id,
            WhatsAppAccount.phone_number_id == phone_number_id,
        )
    )
    if account is None:
        return {"status": "ignored"}
    metadata = dict(account.provider_metadata or {})
    errors = value.get("errors") if isinstance(value.get("errors"), list) else []
    event = str(value.get("event") or value.get("type") or "").lower()
    health_error = None
    if errors:
        first = errors[0] if isinstance(errors[0], dict) else {}
        health_error = str(
            first.get("message") or first.get("title") or first.get("code") or "Meta account alert"
        )[:500]
    quality = _quality_score(value.get("quality_rating") or value.get("quality_score"))
    if quality:
        account.quality_rating = quality[:40]
    if value.get("messaging_limit_tier"):
        account.messaging_limit_tier = str(value["messaging_limit_tier"])[:80]
    restricted = bool(health_error) or any(
        token in event for token in ("restrict", "disabled", "violation", "policy", "alert")
    )
    metadata["health"] = "restricted" if restricted else "healthy"
    metadata["health_checked_at"] = now_utc().isoformat()
    metadata["health_event"] = event or "account_update"
    metadata["health_error"] = health_error
    metadata["health_payload"] = value
    account.provider_metadata = metadata
    paused = 0
    if restricted:
        from app.modules.marketing.models import Campaign

        campaigns = list(
            (
                await db.scalars(
                    select(Campaign).where(
                        Campaign.tenant_id == tenant_id,
                        Campaign.whatsapp_account_id == account.id,
                        Campaign.status == "running",
                    )
                )
            ).all()
        )
        for campaign in campaigns:
            campaign.status = "paused"
            campaign.paused_at = now_utc()
            if hasattr(campaign, "last_error"):
                campaign.last_error = health_error or "WhatsApp account restricted by Meta"
            paused += 1
    await db.flush()
    return {"status": "updated", "health": metadata["health"], "paused_campaigns": paused}


async def submit_template_to_meta(
    db: AsyncSession, template: Any, version: Any
) -> dict[str, Any]:
    if version.provider_components and not version.parameter_mapping.get("body"):
        version.provider_components, version.parameter_mapping = compile_template_version(
            template, version
        )
    components, mapping = compile_template_version(template, version)
    version.provider_components = components
    version.parameter_mapping = mapping
    if version.provider_template_name is None:
        version.provider_template_name = re.sub(r"[^a-z0-9_]", "_", template.name.lower())[:200]
    account = await resolve_account(db, template.tenant_id)
    if account is None or settings.WHATSAPP_SIMULATED:
        version.provider_status = "pending"
        version.provider_payload = {
            "status": "pending",
            "mode": "local" if account is None else "simulated",
        }
        version.submitted_at = now_utc()
        return {"status": "pending", "mode": version.provider_payload["mode"]}
    if not account.waba_id:
        raise ValidationError("WhatsApp account is missing its WABA ID; reconnect the account")
    adapter = _adapter_for_account(account)
    response = await adapter.graph_request(
        "POST",
        f"{account.waba_id}/message_templates",
        json_body={
            "name": version.provider_template_name,
            "language": version.language,
            "category": (version.provider_category or "marketing").upper(),
            "components": components,
        },
    )
    version.provider_template_id = str(response.get("id") or "") or version.provider_template_id
    version.provider_status = str(
        META_TEMPLATE_STATUS_MAP.get(str(response.get("status") or "").upper(), "pending")
    )
    version.provider_payload = response
    version.submitted_at = now_utc()
    version.provider_synced_at = now_utc()
    return {"status": version.provider_status, "mode": "meta", "response": response}


async def sync_templates_from_meta(
    db: AsyncSession, user: User, account: WhatsAppAccount
) -> dict[str, Any]:
    from app.modules.marketing.models import MarketingTemplate, MarketingTemplateVersion

    if user.tenant_id is None or account.tenant_id != user.tenant_id:
        raise NotFoundError("WhatsApp account not found")
    if not account.waba_id:
        raise ValidationError("WhatsApp account is missing its WABA ID; reconnect the account")
    adapter = _adapter_for_account(account)
    response = await adapter.graph_request(
        "GET",
        f"{account.waba_id}/message_templates",
        params={
            "fields": "id,name,language,status,category,components,rejected_reason",
            "limit": "100",
        },
    )
    remote_rows = response.get("data") if isinstance(response.get("data"), list) else []
    updated = 0
    created = 0
    known_ids: set[str] = set()
    for row in remote_rows:
        if not isinstance(row, dict):
            continue
        rname = str(row.get("name") or "").strip()
        rlang = str(row.get("language") or "en").strip()
        if not rname:
            continue
        remote_id = str(row.get("id") or "")
        if remote_id:
            known_ids.add(remote_id)
        status = META_TEMPLATE_STATUS_MAP.get(
            str(row.get("status") or "").upper(), "pending"
        )
        components = row.get("components") if isinstance(row.get("components"), list) else []
        body_component = next(
            (comp for comp in components if isinstance(comp, dict) and comp.get("type") == "body"),
            {},
        )
        remote_body = str(body_component.get("text") or "")
        local_body = META_PLACEHOLDER_RE.sub(
            lambda match: "{{param_" + match.group(1) + "}}", remote_body
        )
        mapping = {
            "body": [
                f"param_{match.group(1)}"
                for match in META_PLACEHOLDER_RE.finditer(remote_body)
            ]
        }
        payload = {
            "id": remote_id,
            "name": rname,
            "language": rlang,
            "status": status,
            "category": str(row.get("category") or "MARKETING").lower(),
            "rejected_reason": row.get("rejected_reason"),
            "components": components,
        }
        version = await db.scalar(
            select(MarketingTemplateVersion)
            .where(
                MarketingTemplateVersion.tenant_id == user.tenant_id,
                MarketingTemplateVersion.provider_template_name == rname,
                MarketingTemplateVersion.language == rlang,
            )
            .order_by(MarketingTemplateVersion.version.desc())
            .limit(1)
        )
        if version is None and remote_id:
            version = await db.scalar(
                select(MarketingTemplateVersion).where(
                    MarketingTemplateVersion.tenant_id == user.tenant_id,
                    MarketingTemplateVersion.provider_template_id == remote_id,
                )
            )
        template: MarketingTemplate | None = None
        if version is not None:
            template = await db.get(MarketingTemplate, version.template_id)
        if template is None:
            template = await db.scalar(
                select(MarketingTemplate).where(
                    MarketingTemplate.tenant_id == user.tenant_id,
                    MarketingTemplate.channel == "whatsapp",
                    MarketingTemplate.name == rname,
                )
            )
            if template is not None:
                version = await db.scalar(
                    select(MarketingTemplateVersion).where(
                        MarketingTemplateVersion.tenant_id == user.tenant_id,
                        MarketingTemplateVersion.template_id == template.id,
                        MarketingTemplateVersion.language == rlang,
                    )
                    .order_by(MarketingTemplateVersion.version.desc())
                    .limit(1)
                )
        if version is None:
            if template is None:
                template = MarketingTemplate(
                    tenant_id=user.tenant_id,
                    created_by_id=user.id,
                    name=rname,
                    channel="whatsapp",
                    language=rlang,
                    description="Imported from Meta",
                    status=status,
                    current_version=1,
                )
                db.add(template)
                await db.flush()
            version = MarketingTemplateVersion(
                tenant_id=user.tenant_id,
                created_by_id=user.id,
                template_id=template.id,
                version=1,
                language=rlang,
                body=local_body,
                variables=sorted(set(mapping["body"])),
                status="approved" if status == "approved" else "pending_approval",
                provider_status=status,
                provider_template_name=rname,
                provider_template_id=remote_id or None,
                provider_category=str(row.get("category") or "marketing").lower(),
                provider_components=components,
                parameter_mapping=mapping,
                provider_payload=payload,
                provider_synced_at=now_utc(),
                submitted_at=now_utc(),
            )
            db.add(version)
            await db.flush()
            if status == "approved":
                version.approved_at = now_utc()
                template.approved_version = version.version
                template.status = "approved"
            created += 1
        else:
            version.provider_status = status
            version.provider_template_id = remote_id or version.provider_template_id
            version.provider_template_name = rname
            version.provider_category = str(row.get("category") or version.provider_category or "marketing").lower()
            version.provider_components = components
            if not (version.parameter_mapping or {}).get("body"):
                version.parameter_mapping = mapping
            version.provider_payload = payload
            version.provider_synced_at = now_utc()
            version.provider_rejected_reason = (
                str(row.get("rejected_reason")) if row.get("rejected_reason") else None
            )
            if status == "approved":
                version.status = "approved"
                version.approved_at = version.approved_at or now_utc()
                template.approved_version = max(template.approved_version or 0, version.version)
                template.status = "approved"
            elif status == "rejected":
                version.status = "rejected"
                version.rejected_at = now_utc()
                template.status = "rejected"
            else:
                template.status = status
            updated += 1
    account.last_synced_at = now_utc()
    await db.flush()
    return {
        "account_id": account.id,
        "remote_count": len(remote_rows),
        "created": created,
        "updated": updated,
    }


STATUS_RANK = {"sent": 1, "delivered": 2, "read": 3}


def _parse_unix(value: Any) -> datetime:
    try:
        timestamp = float(value)
        if timestamp > 100_000_000_000:
            timestamp /= 1000
        return datetime.fromtimestamp(timestamp, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return now_utc()


async def process_status_updates(
    db: AsyncSession,
    tenant_id: UUID,
    statuses: list[dict[str, Any]],
    *,
    signature_valid: bool = True,
) -> dict[str, int]:
    from app.modules.marketing.models import Campaign, CampaignRecipient
    from app.modules.marketing.service import refresh_send_counts
    from app.modules.integrations.service import record_webhook_event

    processed = 0
    duplicates = 0
    ignored = 0
    affected_campaigns: set[UUID] = set()
    for item in statuses:
        if not isinstance(item, dict):
            ignored += 1
            continue
        wamid = str(item.get("id") or "").strip()
        status = str(item.get("status") or "").lower().strip()
        if not wamid or status not in {"sent", "delivered", "read", "failed"}:
            ignored += 1
            continue
        occurred_at = _parse_unix(item.get("timestamp"))
        event = await record_webhook_event(
            db,
            tenant_id=tenant_id,
            provider="whatsapp",
            event_type="whatsapp.status",
            external_event_id=f"{wamid}:{status}:{item.get('timestamp') or occurred_at.isoformat()}"[:512],
            payload=item,
            signature_valid=signature_valid,
        )
        if event is None:
            duplicates += 1
            continue
        message = await db.scalar(
            select(ChannelMessage).where(
                ChannelMessage.tenant_id == tenant_id,
                ChannelMessage.external_id == wamid,
            )
        )
        message_rank = STATUS_RANK.get(message.status or "", 0) if message is not None else 0
        if message is not None and (
            (status == "failed" and message_rank < STATUS_RANK["delivered"])
            or STATUS_RANK.get(status, 0) >= message_rank
        ):
            message.status = status
        recipient = await db.scalar(
            select(CampaignRecipient)
            .where(
                CampaignRecipient.tenant_id == tenant_id,
                CampaignRecipient.provider_message_id == wamid,
            )
            .order_by(CampaignRecipient.created_at.desc())
            .limit(1)
        )
        if recipient is None and message is not None:
            recipient = await db.scalar(
                select(CampaignRecipient)
                .where(
                    CampaignRecipient.tenant_id == tenant_id,
                    CampaignRecipient.channel_message_id == message.id,
                )
                .order_by(CampaignRecipient.created_at.desc())
                .limit(1)
            )
        event.status = "processed"
        event.processed_at = now_utc()
        event.attempts = 1
        if recipient is None:
            processed += 1
            continue
        current_status = recipient.provider_status or ""
        current_rank = STATUS_RANK.get(current_status, 0)
        new_rank = STATUS_RANK.get(status, 0)
        terminal = recipient.status in {
            "read",
            "converted",
            "opted_out",
            "suppressed",
            "dead_letter",
        }
        can_fail = (
            recipient.read_at is None
            and recipient.delivered_at is None
            and not terminal
        )
        should_advance = (status == "failed" and can_fail) or (
            status != "failed" and new_rank >= current_rank
        )
        if should_advance:
            recipient.provider_status = status
        if status == "sent":
            if recipient.sent_at is None:
                recipient.sent_at = occurred_at
            if recipient.status in {"queued", "sending"} and should_advance:
                recipient.status = "sent"
        elif status == "delivered":
            if recipient.delivered_at is None:
                recipient.delivered_at = occurred_at
            if recipient.status not in {"read", "converted", "opted_out", "suppressed"} and should_advance:
                recipient.status = "delivered"
        elif status == "read":
            if recipient.read_at is None:
                recipient.read_at = occurred_at
            if recipient.status not in {"converted", "opted_out", "suppressed"} and should_advance:
                recipient.status = "read"
        elif status == "failed":
            errors = item.get("errors") if isinstance(item.get("errors"), list) else []
            first = errors[0] if errors and isinstance(errors[0], dict) else {}
            error_data = first.get("error_data") if isinstance(first.get("error_data"), dict) else {}
            recipient.provider_error_code = str(first.get("code") or "") or None
            recipient.provider_error_title = str(first.get("title") or "") or None
            recipient.provider_error_detail = str(
                error_data.get("details") or first.get("message") or ""
            ) or None
            recipient.last_error = (
                recipient.provider_error_detail
                or recipient.provider_error_title
                or "WhatsApp delivery failed"
            )[:2000]
            if (
                recipient.delivered_at is None
                and current_rank < STATUS_RANK["delivered"]
                and not terminal
            ):
                recipient.failed_at = occurred_at
                recipient.status = "failed"
        recipient.metadata_json = {
            **(recipient.metadata_json or {}),
            "last_provider_status_at": occurred_at.isoformat(),
            "last_provider_status": status,
        }
        affected_campaigns.add(recipient.campaign_id)
        processed += 1
    for campaign_id in affected_campaigns:
        campaign = await db.get(Campaign, campaign_id)
        if campaign is not None:
            await refresh_send_counts(db, campaign)
    await db.flush()
    return {"processed": processed, "duplicates": duplicates, "ignored": ignored}


async def process_template_status_updates(
    db: AsyncSession, tenant_id: UUID, value: dict[str, Any]
) -> dict[str, Any]:
    from app.modules.marketing.models import MarketingTemplate, MarketingTemplateVersion
    from app.modules.integrations.service import record_webhook_event

    template_id = str(value.get("message_template_id") or "").strip()
    name = str(value.get("message_template_name") or "").strip()
    language = str(value.get("message_template_language") or "").strip()
    event_name = str(value.get("event") or "").upper()
    status = META_TEMPLATE_STATUS_MAP.get(event_name, (event_name or "pending").lower())
    reason = value.get("reason") or value.get("rejection_reason")
    external_event_id = (
        f"{template_id or name}:{language}:{status}:{value.get('event') or ''}"
    )[:512]
    webhook_event = await record_webhook_event(
        db,
        tenant_id=tenant_id,
        provider="whatsapp",
        event_type="whatsapp.template_status",
        external_event_id=external_event_id,
        payload=value,
        signature_valid=True,
    )
    if webhook_event is None:
        return {"status": "duplicate"}
    version: MarketingTemplateVersion | None = None
    if template_id:
        version = await db.scalar(
            select(MarketingTemplateVersion).where(
                MarketingTemplateVersion.tenant_id == tenant_id,
                MarketingTemplateVersion.provider_template_id == template_id,
            )
        )
    if version is None and name:
        stmt = select(MarketingTemplateVersion).where(
            MarketingTemplateVersion.tenant_id == tenant_id,
            MarketingTemplateVersion.provider_template_name == name,
        )
        if language:
            stmt = stmt.where(MarketingTemplateVersion.language == language)
        version = await db.scalar(stmt.order_by(MarketingTemplateVersion.version.desc()).limit(1))
    if version is None:
        webhook_event.status = "ignored"
        webhook_event.processed_at = now_utc()
        return {"status": "ignored"}
    version.provider_status = status
    version.provider_synced_at = now_utc()
    version.provider_payload = {
        **(version.provider_payload or {}),
        "status": status,
        "event": event_name,
        "reason": reason,
    }
    if reason:
        version.provider_rejected_reason = str(reason)
    template = await db.get(MarketingTemplate, version.template_id)
    if status == "approved":
        version.status = "approved"
        version.approved_at = version.approved_at or now_utc()
        version.rejected_at = None
        if template is not None:
            template.approved_version = max(template.approved_version or 0, version.version)
            template.status = "approved"
    elif status == "rejected":
        version.status = "rejected"
        version.rejected_at = now_utc()
        if template is not None:
            template.status = "rejected"
    elif template is not None:
        template.status = status
    webhook_event.status = "processed"
    webhook_event.processed_at = now_utc()
    webhook_event.attempts = 1
    await db.flush()
    return {"status": status, "version_id": str(version.id)}


OPT_OUT_KEYWORDS = {"stop", "unsubscribe", "opt out", "opt-out", "optout", "cancel"}


def is_opt_out_message(body: str) -> bool:
    normalized = " ".join((body or "").strip().lower().split())
    return normalized in OPT_OUT_KEYWORDS


async def record_opt_out(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    phone: str,
    source: str = "whatsapp_inbound_stop",
    notes: str | None = None,
) -> dict[str, Any]:
    from app.modules.crm.models import Contact, Lead
    from app.modules.crm.service import capture_consent
    from app.modules.marketing.models import MarketingSuppression
    from app.modules.marketing.service import suppress_address

    target = normalize_whatsapp_phone(phone)
    if not target:
        return {"status": "ignored"}
    subject_type = None
    subject = None
    for model, label in ((Lead, "lead"), (Contact, "contact")):
        candidates = list(
            (
                await db.scalars(
                    select(model).where(
                        model.tenant_id == tenant_id,
                        model.is_active.is_(True),
                        model.phone.is_not(None),
                    ).limit(1000)
                )
            ).all()
        )
        subject = next(
            (row for row in candidates if normalize_whatsapp_phone(row.phone) == target),
            None,
        )
        if subject is not None:
            subject_type = label
            break
    if subject is not None and subject_type:
        await capture_consent(
            db,
            tenant_id,
            subject_type=subject_type,
            subject_id=subject.id,
            channel="whatsapp",
            status="revoked",
            source=source,
            purpose="marketing",
            proof_ref=notes,
            captured_at=now_utc(),
        )
    suppression = await suppress_address(
        db,
        tenant_id=tenant_id,
        channel="whatsapp",
        address=target,
        reason="opted_out",
        source=source,
        notes=notes,
    )
    try:
        from app.core.correlation import get_correlation_id
        from app.modules.identity.models import AuditLog

        db.add(
            AuditLog(
                tenant_id=tenant_id,
                actor_email="system",
                action="revoke",
                module="marketing",
                entity="MarketingSuppression",
                entity_id=str(getattr(suppression, "id", "")) or None,
                changes={
                    "channel": "whatsapp",
                    "address": target,
                    "reason": "opted_out",
                    "source": source,
                    "subject_type": subject_type,
                    "subject_id": str(subject.id) if subject is not None else None,
                },
                correlation_id=get_correlation_id(),
            )
        )
    except Exception:
        logger.exception("whatsapp.optout.audit_failed")
    return {"status": "opted_out", "address": target}
