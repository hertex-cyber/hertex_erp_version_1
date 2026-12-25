"""Meta OAuth and connected CRM social account endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.config import settings
from app.core.crypto import encrypt
from app.core.deps import require_permissions
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.security import hash_token, new_jti
from app.db.session import get_db
from app.modules.crm.models import SocialAccount
from app.modules.identity.models import AuthToken, User
from app.modules.integrations.meta_credentials import (
    get_meta_config_view,
    resolve_meta_oauth_config,
    save_meta_config,
    validate_meta_config,
)
from app.modules.integrations.models import ChannelBinding
from app.modules.integrations.whatsapp_service import ensure_default_account, upsert_connected_account
from app.modules.integrations.schemas import (
    MetaAppConfigRead,
    MetaAppConfigUpsert,
    MetaAppConfigValidationRead,
)

router = APIRouter(prefix="/integrations/social/meta", tags=["Integrations · Social OAuth"])

OAUTH_PURPOSE = "social_meta_oauth"


class MetaApiError(Exception):
    """A Meta request failed without exposing provider response details."""


async def _configured(db: AsyncSession, tenant_id: UUID | None) -> tuple[str, str, str, str]:
    config = await resolve_meta_oauth_config(db, tenant_id)
    if config.missing:
        raise HTTPException(
            status_code=503,
            detail=(
                "Meta OAuth is not configured for this workspace. Save Meta app "
                "credentials in CRM Social accounts first."
            ),
        )
    if len(settings.SETTINGS_ENCRYPTION_KEY.strip()) < 32:
        raise HTTPException(
            status_code=503,
            detail=(
                "Set a strong SETTINGS_ENCRYPTION_KEY (at least 32 characters) before "
                "connecting social accounts."
            ),
        )
    return config.app_id, config.app_secret, config.redirect_uri, config.config_id


def _graph_url(path: str) -> str:
    return f"https://graph.facebook.com/{settings.META_GRAPH_API_VERSION}/{path.lstrip('/')}"


async def _graph_request(
    path: str,
    *,
    token: str | None = None,
    params: dict[str, str] | None = None,
    form: dict[str, str] | None = None,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.request(
                "POST" if form is not None else "GET",
                _graph_url(path),
                headers=headers,
                params=params,
                data=form,
            )
    except httpx.HTTPError as exc:
        raise MetaApiError("Meta Graph API is unavailable") from exc
    if not response.is_success:
        raise MetaApiError("Meta Graph API rejected the request")
    try:
        data = response.json()
    except ValueError as exc:
        raise MetaApiError("Meta Graph API returned an invalid response") from exc
    if not isinstance(data, dict) or data.get("error"):
        raise MetaApiError("Meta Graph API returned an error")
    return data


async def _graph_list(path: str, token: str, fields: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    after: str | None = None
    for _ in range(5):
        params = {"fields": fields, "limit": "100"}
        if after:
            params["after"] = after
        data = await _graph_request(path, token=token, params=params)
        batch = data.get("data", [])
        if not isinstance(batch, list):
            raise MetaApiError("Meta Graph API returned an invalid list")
        rows.extend(item for item in batch if isinstance(item, dict))
        paging = data.get("paging") or {}
        after = (paging.get("cursors") or {}).get("after")
        if not after or not batch:
            break
    return rows


def _put_token(account: SocialAccount, token: str, expires_at: datetime | None) -> None:
    ciphertext, nonce, key_version = encrypt(token)
    account.access_token_ciphertext = ciphertext
    account.access_token_nonce = nonce
    account.access_token_key_version = key_version
    account.token_expires_at = expires_at
    account.token_ref = None
    account.is_active = True


async def _upsert_account(
    db: AsyncSession,
    user: User,
    *,
    channel: str,
    external_id: str,
    display_name: str,
    token: str,
    expires_at: datetime | None,
    metadata: dict[str, Any] | None = None,
) -> SocialAccount:
    account = await db.scalar(
        select(SocialAccount).where(
            SocialAccount.tenant_id == user.tenant_id,
            SocialAccount.channel == channel,
            SocialAccount.external_account_id == external_id,
        )
    )
    if account is None:
        account = SocialAccount(
            tenant_id=user.tenant_id,
            created_by_id=user.id,
            channel=channel,
            external_account_id=external_id,
            display_name=display_name,
        )
        db.add(account)
    account.display_name = display_name
    account.provider_metadata = metadata or {}
    _put_token(account, token, expires_at)

    if channel == "whatsapp":
        await upsert_connected_account(
            db,
            user=user,
            phone_number_id=external_id,
            waba_id=(metadata or {}).get("waba_id"),
            display_name=display_name,
            display_phone_number=(metadata or {}).get("display_phone_number"),
            token=token,
            expires_at=expires_at,
            metadata=metadata or {},
        )
        if user.tenant_id:
            await ensure_default_account(db, user.tenant_id)

    provider = "whatsapp" if channel == "whatsapp" else "meta"
    binding = await db.scalar(
        select(ChannelBinding).where(
            ChannelBinding.provider == provider,
            ChannelBinding.external_ref == external_id,
        )
    )
    if binding is None:
        binding = ChannelBinding(
            tenant_id=user.tenant_id,
            created_by_id=user.id,
            provider=provider,
            external_ref=external_id,
            label=display_name,
            metadata_json={"channel": channel},
        )
        db.add(binding)
    else:
        if binding.tenant_id != user.tenant_id:
            raise ConflictError("This social account is already connected to another workspace")
        binding.tenant_id = user.tenant_id
        binding.label = display_name
        binding.metadata_json = {"channel": channel}
        binding.is_active = True
    return account


def _expires_at(seconds: Any) -> datetime | None:
    try:
        duration = int(seconds)
    except (TypeError, ValueError):
        return None
    return datetime.now(timezone.utc) + timedelta(seconds=duration) if duration > 0 else None


def _finish_url(
    status: str, *, count: int = 0, warnings: list[str] | None = None
) -> str:
    params = {"connection": status, "accounts": str(count)}
    if warnings:
        params["warnings"] = ",".join(warnings)
    query = urlencode(params)
    return f"{settings.FRONTEND_BASE_URL.rstrip('/')}/crm/social/accounts?{query}"


@router.get("/config", response_model=MetaAppConfigRead)
async def get_meta_app_config(
    user: User = Depends(
        require_permissions(
            "crm.socialaccount.create",
            "integrations.channel.manage",
            "settings.setting.read",
        )
    ),
    db: AsyncSession = Depends(get_db),
):
    return await get_meta_config_view(db, user.tenant_id)


@router.put("/config", response_model=MetaAppConfigRead)
async def put_meta_app_config(
    payload: MetaAppConfigUpsert,
    user: User = Depends(
        require_permissions(
            "crm.socialaccount.create",
            "integrations.channel.manage",
            "system.settings.manage",
        )
    ),
    db: AsyncSession = Depends(get_db),
):
    return await save_meta_config(
        db,
        user,
        app_id=payload.app_id,
        app_secret=payload.app_secret,
        redirect_uri=payload.redirect_uri,
        config_id=payload.config_id,
        webhook_verify_token=payload.webhook_verify_token,
        reason=payload.reason or "",
    )


@router.post("/config/validate", response_model=MetaAppConfigValidationRead)
async def validate_meta_app_config(
    user: User = Depends(
        require_permissions(
            "crm.socialaccount.create",
            "integrations.channel.manage",
            "system.settings.manage",
        )
    ),
    db: AsyncSession = Depends(get_db),
):
    return await validate_meta_config(db, user.tenant_id)


@router.get(
    "/connect",
    dependencies=[Depends(require_permissions("crm.socialaccount.create"))],
)
async def start_meta_oauth(
    user: User = Depends(require_permissions("crm.socialaccount.create")),
    db: AsyncSession = Depends(get_db),
):
    app_id, _app_secret, redirect_uri, config_id = await _configured(db, user.tenant_id)
    tenant_id = user.tenant_id
    if tenant_id is None:
        raise ValidationError("A tenant is required to connect social accounts")
    state = new_jti()
    db.add(
        AuthToken(
            tenant_id=tenant_id,
            user_id=user.id,
            token_hash=hash_token(state),
            purpose=OAUTH_PURPOSE,
            payload={"provider": "meta", "tenant_id": str(tenant_id)},
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
    )
    await db.commit()
    params = urlencode(
        {
            "client_id": app_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "override_default_response_type": "true",
            "config_id": config_id,
            "state": state,
        }
    )
    return {"authorization_url": f"https://www.facebook.com/{settings.META_GRAPH_API_VERSION}/dialog/oauth?{params}"}


@router.get("/callback")
async def meta_oauth_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    if not state:
        return RedirectResponse(_finish_url("error"))
    state_row = await db.scalar(
        select(AuthToken).where(
            AuthToken.token_hash == hash_token(state),
            AuthToken.purpose == OAUTH_PURPOSE,
            AuthToken.used_at.is_(None),
        ).with_for_update()
    )
    now = datetime.now(timezone.utc)
    if state_row is None or state_row.expires_at.replace(tzinfo=timezone.utc) <= now:
        return RedirectResponse(_finish_url("expired"))
    state_row.used_at = now
    await db.commit()
    if error or not code:
        return RedirectResponse(_finish_url("cancelled"))

    user = await db.scalar(
        select(User).where(
            User.id == state_row.user_id,
            User.tenant_id == state_row.tenant_id,
            User.is_active.is_(True),
        )
    )
    if user is None:
        return RedirectResponse(_finish_url("error"))

    app_id, app_secret, redirect_uri, _config_id = await _configured(db, user.tenant_id)
    try:
        short_token = await _graph_request(
            "/oauth/access_token",
            params={
                "client_id": app_id,
                "client_secret": app_secret,
                "redirect_uri": redirect_uri,
                "code": code,
            },
        )
        short_access = short_token.get("access_token")
        if not isinstance(short_access, str) or not short_access:
            raise MetaApiError("Meta did not return an access token")
        long_token = await _graph_request(
            "/oauth/access_token",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": app_id,
                "client_secret": app_secret,
                "fb_exchange_token": short_access,
            },
        )
        access_token = long_token.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise MetaApiError("Meta did not return a long-lived access token")
        expires_at = _expires_at(long_token.get("expires_in"))
        connected = 0
        subscription_warning = False

        pages = await _graph_list(
            "/me/accounts",
            access_token,
            "id,name,access_token,instagram_business_account{id,username}",
        )
        for page in pages:
            page_id = page.get("id")
            page_token = page.get("access_token")
            if not isinstance(page_id, str) or not isinstance(page_token, str):
                continue
            page_name = str(page.get("name") or page_id)
            await _upsert_account(
                db,
                user,
                channel="facebook",
                external_id=page_id,
                display_name=page_name,
                token=page_token,
                expires_at=None,
            )
            connected += 1
            try:
                await _graph_request(
                    f"/{page_id}/subscribed_apps",
                    token=page_token,
                    form={"subscribed_fields": "leadgen,messages,messaging_postbacks"},
                )
            except MetaApiError:
                subscription_warning = True
            instagram = page.get("instagram_business_account")
            if isinstance(instagram, dict) and isinstance(instagram.get("id"), str):
                instagram_id = instagram["id"]
                await _upsert_account(
                    db,
                    user,
                    channel="instagram",
                    external_id=instagram_id,
                    display_name=str(instagram.get("username") or page_name),
                    token=page_token,
                    expires_at=None,
                    metadata={"facebook_page_id": page_id},
                )
                connected += 1
                try:
                    await _graph_request(
                        f"/{instagram_id}/subscribed_apps",
                        token=page_token,
                        form={"subscribed_fields": "messages,comments,mentions"},
                    )
                except MetaApiError:
                    subscription_warning = True

        whatsapp_unavailable = False
        try:
            businesses = await _graph_list("/me/businesses", access_token, "id,name")
            for business in businesses:
                business_id = business.get("id")
                if not isinstance(business_id, str):
                    continue
                accounts = await _graph_list(
                    f"/{business_id}/owned_whatsapp_business_accounts",
                    access_token,
                    "id,name",
                )
                for waba in accounts:
                    waba_id = waba.get("id")
                    if not isinstance(waba_id, str):
                        continue
                    phones = await _graph_list(
                        f"/{waba_id}/phone_numbers",
                        access_token,
                        "id,display_phone_number,verified_name",
                    )
                    for phone in phones:
                        phone_id = phone.get("id")
                        if not isinstance(phone_id, str):
                            continue
                        phone_label = str(
                            phone.get("verified_name")
                            or phone.get("display_phone_number")
                            or phone_id
                        )
                        await _upsert_account(
                            db,
                            user,
                            channel="whatsapp",
                            external_id=phone_id,
                            display_name=phone_label,
                            token=access_token,
                            expires_at=expires_at,
                            metadata={
                                "waba_id": waba_id,
                                "display_phone_number": phone.get("display_phone_number"),
                            },
                        )
                        connected += 1
                    try:
                        await _graph_request(
                            f"/{waba_id}/subscribed_apps",
                            token=access_token,
                            form={},
                        )
                    except MetaApiError:
                        subscription_warning = True
        except MetaApiError:
            whatsapp_unavailable = True

        await record_audit(
            db,
            user=user,
            action="connect",
            module="crm",
            entity="SocialAccount",
            changes={"provider": "meta", "accounts_connected": connected},
        )
        await db.commit()
        warnings = []
        if whatsapp_unavailable:
            warnings.append("whatsapp_unavailable")
        if subscription_warning:
            warnings.append("webhook_subscription")
        status = "success_with_warning" if warnings else "success"
        if connected == 0:
            status = "no_assets"
        return RedirectResponse(_finish_url(status, count=connected, warnings=warnings))
    except ConflictError:
        await db.rollback()
        return RedirectResponse(_finish_url("already_connected"))
    except MetaApiError:
        await db.rollback()
        return RedirectResponse(_finish_url("provider_error"))


@router.post(
    "/accounts/{account_id}/disconnect",
    dependencies=[Depends(require_permissions("crm.socialaccount.update"))],
)
async def disconnect_social_account(
    account_id: UUID,
    user: User = Depends(require_permissions("crm.socialaccount.update")),
    db: AsyncSession = Depends(get_db),
):
    account = await db.scalar(
        select(SocialAccount).where(
            SocialAccount.id == account_id,
            SocialAccount.tenant_id == user.tenant_id,
        )
    )
    if account is None:
        raise NotFoundError("Social account not found")
    account.access_token_ciphertext = None
    account.access_token_nonce = None
    account.access_token_key_version = None
    account.token_expires_at = None
    account.is_active = False

    provider = "whatsapp" if account.channel == "whatsapp" else "meta"
    binding = await db.scalar(
        select(ChannelBinding).where(
            ChannelBinding.tenant_id == user.tenant_id,
            ChannelBinding.provider == provider,
            ChannelBinding.external_ref == account.external_account_id,
        )
    )
    if binding is not None:
        binding.is_active = False
    await record_audit(
        db,
        user=user,
        action="disconnect",
        module="crm",
        entity="SocialAccount",
        entity_id=account.id,
        changes={"channel": account.channel, "external_account_id": account.external_account_id},
    )
    await db.commit()
    return {"status": "disconnected"}
