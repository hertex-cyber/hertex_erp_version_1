import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.correlation import get_correlation_id
from app.core.crypto import SecretDecryptionError, decrypt
from app.core.exceptions import ForbiddenError
from app.modules.crm.models import SocialAccount
from app.modules.integrations.adapters import DeliveryResult, WhatsAppCloudAdapter
from app.modules.integrations.models import ChannelBinding, ChannelMessage, WebhookEvent

logger = logging.getLogger("hertex.engage_bridge")


def _phone_digits(value: str | None) -> str:
    return "".join(char for char in (value or "") if char.isdigit())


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
    return binding.tenant_id if binding else None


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
    db: AsyncSession, tenant_id: UUID | None, to: str
) -> bool:
    from app.modules.crm.models import ConsentRecord, Contact, Engagement, Lead

    target = _phone_digits(to)
    if not target:
        return False
    subject: Contact | Lead | None = None
    for model in (Contact, Lead):
        stmt = select(model).where(model.phone.is_not(None), model.is_active.is_(True))
        if tenant_id:
            stmt = stmt.where(model.tenant_id == tenant_id)
        records = (await db.scalars(stmt.limit(1000))).all()
        subject = next(
            (record for record in records if _phone_digits(record.phone) == target), None
        )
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
    if consent is not None and consent.status == "opted_in":
        captured_at = consent.captured_at or consent.created_at
        if captured_at is not None:
            if captured_at.tzinfo is None:
                captured_at = captured_at.replace(tzinfo=timezone.utc)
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
) -> ChannelMessage:
    consent: Optional[bool] = None
    if channel == "whatsapp":
        consent = await _whatsapp_consent(db, tenant_id, to)
        if not consent:
            raise ForbiddenError(
                "Recipient has not opted in to WhatsApp messages", code="CONSENT_REQUIRED"
            )

    data = {"body": body, "template": template, **(payload or {})}
    if consent is not None:
        data["consent"] = "opted_in" if consent else "unknown"
    message = ChannelMessage(
        tenant_id=tenant_id,
        channel=channel,
        direction="outbound",
        contact_phone=to,
        module=module,
        related_id=related_id,
        payload=data,
        status="queued",
    )
    db.add(message)
    await db.flush()

    if channel == "whatsapp":
        connected_account = None
        if tenant_id is not None:
            connected_account = await db.scalar(
                select(SocialAccount)
                .where(
                    SocialAccount.tenant_id == tenant_id,
                    SocialAccount.channel == "whatsapp",
                    SocialAccount.is_active.is_(True),
                    SocialAccount.access_token_ciphertext.is_not(None),
                )
                .order_by(SocialAccount.created_at.asc())
            )
        token = None
        phone_number_id = None
        if connected_account is not None:
            try:
                token = decrypt(
                    connected_account.access_token_ciphertext or b"",
                    connected_account.access_token_nonce or b"",
                    connected_account.access_token_key_version or 0,
                )
            except SecretDecryptionError as exc:
                raise ForbiddenError("WhatsApp connection is unreadable; reconnect the account") from exc
            if connected_account.token_expires_at and connected_account.token_expires_at <= datetime.now(timezone.utc):
                raise ForbiddenError("WhatsApp connection expired; reconnect the account")
            phone_number_id = connected_account.external_account_id
        if phone_number_id:
            data["phone_number_id"] = phone_number_id
        result: DeliveryResult = await WhatsAppCloudAdapter(
            token=token,
            phone_number_id=phone_number_id,
        ).send(
            to=to, body=body, template=template
        )
        message.status = result.status
        message.external_id = result.external_id
        if result.status == "sent":
            message.sent_at = datetime.now(timezone.utc)
        message.payload = {
            **data,
            "delivery": {"status": result.status, "detail": result.detail},
        }
        await db.flush()

    logger.info(
        "engage.send channel=%s to=%s template=%s status=%s tenant_id=%s message_id=%s",
        channel,
        to,
        template,
        message.status,
        tenant_id,
        message.id,
        extra={"correlation_id": get_correlation_id(), "tenant_id": str(tenant_id)},
    )
    return message
