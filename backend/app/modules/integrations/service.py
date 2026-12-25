import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.correlation import get_correlation_id
from app.core.crypto import SecretDecryptionError, decrypt
from app.core.exceptions import ForbiddenError
from app.modules.crm.models import SocialAccount
from app.modules.integrations.adapters import DeliveryResult, WhatsAppCloudAdapter
from app.modules.integrations.models import (
    ChannelBinding,
    ChannelMessage,
    WebhookEvent,
    WhatsAppAccount,
)
from app.modules.integrations.whatsapp_service import account_token, resolve_account

logger = logging.getLogger("hertex.engage_bridge")


def _phone_digits(value: str | None) -> str:
    return "".join(char for char in (value or "") if char.isdigit())


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _normalized_phone(column: Any) -> Any:
    normalized = func.replace(column, "+", "")
    for character in (" ", "-", "(", ")", ".", "\t"):
        normalized = func.replace(normalized, character, "")
    return normalized


def verify_meta_signature(
    raw: bytes, header: str | None, *, secret: str | None = None
) -> bool:
    signing_secret = secret if secret is not None else settings.META_APP_SECRET
    if not signing_secret:
        raise ForbiddenError("META_APP_SECRET is not configured")
    expected = "sha256=" + hmac.new(
        signing_secret.encode(), raw, hashlib.sha256
    ).hexdigest()
    return bool(header and hmac.compare_digest(header, expected))


def payload_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


async def resolve_tenant_id(
    db: AsyncSession, provider: str, external_ref: str | None
) -> Optional[UUID]:
    if not external_ref:
        return None
    binding = await db.scalar(
        select(ChannelBinding).where(
            ChannelBinding.provider == provider,
            ChannelBinding.external_ref == external_ref,
            ChannelBinding.is_active.is_(True),
        )
    )
    if binding is not None:
        return binding.tenant_id
    if provider in {"whatsapp", "whatsapp_waba"}:
        column = (
            WhatsAppAccount.phone_number_id
            if provider == "whatsapp"
            else WhatsAppAccount.waba_id
        )
        tenants = set(
            (
                await db.scalars(
                    select(WhatsAppAccount.tenant_id).where(
                        column == external_ref,
                        WhatsAppAccount.is_active.is_(True),
                    )
                )
            ).all()
        )
        if len(tenants) == 1:
            return next(iter(tenants))
    return None


async def record_webhook_event(
    db: AsyncSession,
    *,
    tenant_id: Optional[UUID],
    provider: str,
    event_type: str,
    external_event_id: str,
    payload: dict[str, Any],
    signature_valid: bool,
) -> Optional[WebhookEvent]:
    tenant_filter = (
        WebhookEvent.tenant_id.is_(None)
        if tenant_id is None
        else WebhookEvent.tenant_id == tenant_id
    )
    existing = await db.scalar(
        select(WebhookEvent.id).where(
            tenant_filter,
            WebhookEvent.provider == provider,
            WebhookEvent.event_type == event_type,
            WebhookEvent.external_event_id == external_event_id,
        )
    )
    if existing is not None:
        return None
    event = WebhookEvent(
        tenant_id=tenant_id,
        provider=provider,
        event_type=event_type,
        external_event_id=external_event_id,
        payload_hash=payload_hash(payload),
        signature_valid=signature_valid,
        payload=payload,
        status="received",
    )
    try:
        async with db.begin_nested():
            db.add(event)
            await db.flush()
    except IntegrityError:
        logger.info(
            "engage.webhook.duplicate provider=%s event_type=%s external_event_id=%s tenant_id=%s",
            provider,
            event_type,
            external_event_id,
            tenant_id,
            extra={"correlation_id": get_correlation_id(), "tenant_id": str(tenant_id)},
        )
        return None
    return event


async def _whatsapp_consent(
    db: AsyncSession, tenant_id: UUID | None, to: str, *, template_mode: bool = False
) -> bool:
    from app.modules.crm.models import ConsentRecord, Contact, Engagement, Lead

    target = _phone_digits(to)
    if not target:
        return False
    subject: Contact | Lead | None = None
    for model in (Contact, Lead):
        stmt = select(model).where(
            model.phone.is_not(None),
            model.is_active.is_(True),
            or_(_normalized_phone(model.phone) == target, model.phone == to),
        )
        if tenant_id:
            stmt = stmt.where(model.tenant_id == tenant_id)
        subject = await db.scalar(stmt.limit(1))
        if subject is not None:
            break
    if subject is None:
        return False
    consent = await db.scalar(
        select(ConsentRecord)
        .where(
            ConsentRecord.tenant_id == subject.tenant_id,
            ConsentRecord.subject_type == ("lead" if isinstance(subject, Lead) else "contact"),
            ConsentRecord.subject_id == subject.id,
            ConsentRecord.channel == "whatsapp",
            ConsentRecord.purpose == "marketing",
        )
        .order_by(ConsentRecord.captured_at.desc(), ConsentRecord.created_at.desc())
        .limit(1)
    )
    if consent is not None and consent.status in {"opted_out", "revoked"}:
        return False
    now = datetime.now(timezone.utc)
    captured_at = consent.captured_at or consent.created_at if consent is not None else None
    if captured_at is not None and captured_at.tzinfo is None:
        captured_at = captured_at.replace(tzinfo=timezone.utc)
    if consent is not None and consent.status == "opted_in":
        if template_mode:
            expiry_days = 365
            if tenant_id is not None:
                try:
                    from app.modules.settings.service import settings_service

                    expiry_days = int(
                        await settings_service.resolve(
                            db,
                            tenant_id=tenant_id,
                            key="marketing.whatsapp.consent_expiry_days",
                            default=365,
                        )
                        or 0
                    )
                except Exception:
                    expiry_days = 365
            if expiry_days <= 0 or captured_at is None:
                return True
            if now - captured_at <= timedelta(days=expiry_days):
                return True
            return False
        if captured_at is not None:
            if now - captured_at <= timedelta(hours=24):
                return True
    window = now - timedelta(hours=24)
    stmt = select(Engagement.id).where(
        Engagement.tenant_id == subject.tenant_id,
        Engagement.channel == "whatsapp",
        Engagement.direction == "inbound",
        Engagement.occurred_at >= window,
    )
    if isinstance(subject, Lead):
        stmt = stmt.where(Engagement.lead_id == subject.id)
    else:
        stmt = stmt.where(Engagement.contact_id == subject.id)
    return await db.scalar(stmt.limit(1)) is not None


async def send_message(
    db: AsyncSession,
    *,
    tenant_id: UUID | None,
    channel: str,
    to: str,
    body: str,
    template: str | None = None,
    module: str | None = None,
    related_id: UUID | None = None,
    payload: dict[str, Any] | None = None,
    message: dict[str, Any] | None = None,
    account_id: UUID | None = None,
    language: str | None = None,
    components: list[dict[str, Any]] | None = None,
    template_parameters: list[Any] | None = None,
) -> ChannelMessage:
    consent: Optional[bool] = None
    if channel == "whatsapp":
        consent = await _whatsapp_consent(
            db, tenant_id, to, template_mode=bool(template)
        )
        if not consent:
            raise ForbiddenError(
                "Recipient has not opted in to WhatsApp messages", code="CONSENT_REQUIRED"
            )

    data = {
        "body": body,
        "template": template,
        "language": language or "en",
        **(payload or {}),
    }
    if message:
        data["message"] = message
    if components is not None:
        data["template_components"] = components
    if template_parameters is not None:
        data["template_parameters"] = template_parameters
    if consent is not None:
        data["consent"] = "opted_in" if consent else "unknown"
    record = ChannelMessage(
        tenant_id=tenant_id,
        channel=channel,
        direction="outbound",
        contact_phone=to,
        module=module,
        related_id=related_id,
        payload=data,
        status="queued",
    )
    db.add(record)
    await db.flush()

    if channel == "whatsapp":
        tenant_account: WhatsAppAccount | None = None
        if tenant_id is not None:
            tenant_account = await resolve_account(db, tenant_id, account_id)
        connected_accounts: list[SocialAccount] = []
        if tenant_account is None and tenant_id is not None and account_id is None:
            connected_accounts = list(
                (
                    await db.scalars(
                        select(SocialAccount)
                        .where(
                            SocialAccount.tenant_id == tenant_id,
                            SocialAccount.channel == "whatsapp",
                            SocialAccount.is_active.is_(True),
                            SocialAccount.access_token_ciphertext.is_not(None),
                        )
                        .order_by(SocialAccount.created_at.asc())
                    )
                ).all()
            )
        token = None
        phone_number_id = None
        connection_error: ForbiddenError | None = None
        now = datetime.now(timezone.utc)
        if tenant_account is not None:
            token = account_token(tenant_account)
            if not token:
                raise ForbiddenError("WhatsApp account is not connected")
            if (
                tenant_account.token_expires_at
                and _as_utc(tenant_account.token_expires_at) <= now
            ):
                raise ForbiddenError("WhatsApp connection expired; reconnect the account")
            phone_number_id = tenant_account.phone_number_id
            data["whatsapp_account_id"] = str(tenant_account.id)
            data["waba_id"] = tenant_account.waba_id
        else:
            for connected_account in connected_accounts:
                if connected_account.token_expires_at and _as_utc(
                    connected_account.token_expires_at
                ) <= now:
                    connection_error = ForbiddenError(
                        "WhatsApp connection expired; reconnect the account"
                    )
                    continue
                try:
                    candidate_token = decrypt(
                        connected_account.access_token_ciphertext or b"",
                        connected_account.access_token_nonce or b"",
                        connected_account.access_token_key_version or 0,
                    )
                except SecretDecryptionError:
                    connection_error = ForbiddenError(
                        "WhatsApp connection is unreadable; reconnect the account"
                    )
                    continue
                token = candidate_token
                phone_number_id = connected_account.external_account_id
                break
            if phone_number_id is None and connection_error is not None:
                raise connection_error
        if phone_number_id:
            data["phone_number_id"] = phone_number_id
        adapter = WhatsAppCloudAdapter(
            token=token,
            phone_number_id=phone_number_id,
        )
        if message is not None:
            result: DeliveryResult = await adapter.send(
                to=to, body=body, template=template, message=message
            )
        elif template:
            result = await adapter.send_template(
                to=to,
                name=template,
                language=language or "en",
                components=components,
            )
        else:
            result = await adapter.send(to=to, body=body, template=None)
        record.status = result.status
        record.external_id = result.external_id
        if result.status == "sent":
            record.sent_at = datetime.now(timezone.utc)
        record.payload = {
            **data,
            "delivery": {
                "status": result.status,
                "detail": result.detail,
                "error_code": result.error_code,
                "retryable": result.retryable,
                "retry_after_seconds": result.retry_after_seconds,
            },
        }
        await db.flush()

    logger.info(
        "engage.send channel=%s to=%s template=%s status=%s tenant_id=%s message_id=%s",
        channel,
        to,
        template,
        record.status,
        tenant_id,
        record.id,
        extra={"correlation_id": get_correlation_id(), "tenant_id": str(tenant_id)},
    )
    return record
