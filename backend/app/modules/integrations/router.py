import json
import logging
import math
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.correlation import get_correlation_id
from app.core.audit import record_audit
from app.core.crypto import SecretDecryptionError, decrypt
from app.core.deps import require_permissions
from app.core.events import publish
from app.core.exceptions import ConflictError, ForbiddenError
from app.core.schemas import Page
from app.db.session import get_db
from app.modules.crm.models import SocialAccount, SocialMessage
from app.modules.crm.service import (
    assign_inbox_conversation,
    ingest_channel_message,
    ingest_meta_lead,
)
from app.modules.identity.models import Tenant, User
from app.modules.integrations.adapters import MetaLeadAdapter
from app.modules.integrations.meta_credentials import (
    resolve_meta_webhook_app_secret,
    resolve_meta_webhook_verify_token,
)
from app.modules.integrations.models import ChannelBinding, ChannelMessage, WebhookEvent
from app.modules.integrations.schemas import (
    ChannelBindingCreate,
    ChannelBindingRead,
    ChannelMessageRead,
    SendMessageRequest,
    SendMessageResponse,
    WebhookEventRead,
    WhatsAppAccountConnectRequest,
    WhatsAppAccountRead,
    WhatsAppAccountUpdate,
)
from app.modules.integrations.service import (
    record_webhook_event,
    resolve_tenant_id,
    send_message,
    verify_meta_signature,
)

router = APIRouter(prefix="/integrations")
logger = logging.getLogger("hertex.integrations")


async def _default_tenant_id(db: AsyncSession) -> Optional[UUID]:
    tenant = await db.scalar(select(Tenant).order_by(Tenant.created_at).limit(1))
    return tenant.id if tenant else None


def _parse_timestamp(value: Any) -> Optional[datetime]:
    try:
        timestamp = float(value)
        if timestamp > 100_000_000_000:
            timestamp /= 1000
        return datetime.fromtimestamp(timestamp, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _first_value(data: dict[str, Any], *keys: str) -> Optional[str]:
    for key in keys:
        value = data.get(key)
        if isinstance(value, list):
            value = value[0] if value else None
        if value:
            return str(value)
    return None


def _reply_value(message: dict[str, Any]) -> Optional[str]:
    """Extract a button/list selection from a WhatsApp inbound message."""
    interactive = message.get("interactive") or {}
    for group in ("button_reply", "list_reply"):
        reply = interactive.get(group) or {}
        if reply.get("id") or reply.get("title"):
            return str(reply.get("id") or reply.get("title"))
    button = message.get("button") or {}
    if button.get("payload") or button.get("text"):
        return str(button.get("payload") or button.get("text"))
    text = (message.get("text") or {}).get("body")
    return str(text) if text else None


def _field_map(value: dict[str, Any], fetched: dict[str, Any]) -> dict[str, Any]:
    rows = fetched.get("field_data") or value.get("field_data") or []
    fields: dict[str, Any] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").lower()
        values = row.get("values") or []
        if name and values:
            fields[name] = values[0]
    raw = value.get("leadgen_data") or value.get("lead") or {}
    if isinstance(raw, dict):
        fields.update(raw)
    return fields


@router.get("/whatsapp/webhook", response_class=PlainTextResponse, tags=["Integrations · WhatsApp"])
async def whatsapp_verify(request: Request):
    params = request.query_params
    mode = params.get("hub.mode")
    token = params.get("hub.verify_token")
    challenge = params.get("hub.challenge", "")
    if mode == "subscribe" and token and token == settings.WHATSAPP_VERIFY_TOKEN:
        return PlainTextResponse(challenge)
    return PlainTextResponse("verification failed", status_code=403)


@router.get(
    "/whatsapp/webhook/{tenant_id}",
    response_class=PlainTextResponse,
    tags=["Integrations · WhatsApp"],
)
async def whatsapp_tenant_verify(
    tenant_id: UUID, request: Request, db: AsyncSession = Depends(get_db)
):
    params = request.query_params
    verify_token = await resolve_meta_webhook_verify_token(db, tenant_id)
    if (
        params.get("hub.mode") == "subscribe"
        and verify_token
        and params.get("hub.verify_token") == verify_token
    ):
        return PlainTextResponse(params.get("hub.challenge", ""))
    return PlainTextResponse("verification failed", status_code=403)


async def _whatsapp_webhook(
    request: Request,
    db: AsyncSession,
    *,
    tenant_id_hint: Optional[UUID] = None,
) -> dict[str, Any]:
    from app.modules.integrations.whatsapp_service import (
        is_opt_out_message,
        process_account_health_update,
        process_status_updates,
        process_template_status_updates,
        record_opt_out,
    )

    raw = await request.body()
    secret = None
    if tenant_id_hint is not None:
        secret = await resolve_meta_webhook_app_secret(db, tenant_id_hint)
        if not secret:
            raise ForbiddenError("Meta app secret is not configured for this workspace")
    signature_valid = verify_meta_signature(
        raw, request.headers.get("x-hub-signature-256"), secret=secret
    )
    if not signature_valid:
        raise ForbiddenError("Invalid WhatsApp webhook signature")
    try:
        payload = json.loads(raw or b"{}")
    except json.JSONDecodeError as exc:
        raise ForbiddenError("Invalid WhatsApp webhook payload") from exc
    if not isinstance(payload, dict):
        raise ForbiddenError("Invalid WhatsApp webhook payload")

    created = 0
    duplicates = 0
    status_processed = 0
    status_duplicates = 0
    template_updates = 0
    health_updates = 0
    opt_outs = 0
    message_ids: list[str] = []
    tenant_id: Optional[UUID] = tenant_id_hint
    processed_tenant_ids: set[UUID] = set()

    for entry in payload.get("entry", []):
        if not isinstance(entry, dict):
            continue
        entry_ref = (
            (entry.get("metadata") or {}).get("phone_number_id") or entry.get("id")
        )
        entry_tenant = tenant_id_hint
        if entry_tenant is None:
            entry_tenant = (
                await resolve_tenant_id(db, "whatsapp", entry_ref)
                or await resolve_tenant_id(db, "whatsapp_waba", entry_ref)
                or await resolve_tenant_id(db, "meta", entry_ref)
            )
        entry_processed = False
        for change in entry.get("changes") or []:
            if not isinstance(change, dict):
                continue
            value = change.get("value", {}) or {}
            field_name = str(change.get("field") or "")
            value_metadata = value.get("metadata") if isinstance(value.get("metadata"), dict) else {}
            change_ref = (
                value_metadata.get("phone_number_id")
                or value.get("phone_number_id")
                or entry_ref
            )
            if tenant_id_hint is not None:
                tenant_id = tenant_id_hint
            else:
                resolved_tenant = await resolve_tenant_id(db, "whatsapp", change_ref)
                if resolved_tenant is None and change_ref != entry_ref:
                    resolved_tenant = await resolve_tenant_id(db, "meta", change_ref)
                if resolved_tenant is None:
                    resolved_tenant = entry_tenant
                if resolved_tenant is None:
                    if settings.ENVIRONMENT == "production":
                        logger.warning(
                            "integrations.webhook.unmapped_tenant external_ref=%s",
                            change_ref or entry_ref,
                            extra={"correlation_id": get_correlation_id()},
                        )
                        raise ForbiddenError("No tenant mapping for webhook")
                    resolved_tenant = await _default_tenant_id(db)
                tenant_id = resolved_tenant
            if tenant_id is None:
                raise ForbiddenError("No tenant mapping for webhook")
            processed_tenant_ids.add(tenant_id)
            entry_processed = True

            if (
                ("quality" in field_name or "account" in field_name or "capability" in field_name)
                and not value.get("message_template_id")
            ):
                result = await process_account_health_update(
                    db,
                    tenant_id,
                    str(value.get("phone_number_id") or change_ref or entry_ref or ""),
                    {**value, "field": field_name},
                )
                if result.get("status") == "updated":
                    health_updates += 1
                continue

            if field_name == "message_template_status_update" or value.get(
                "message_template_id"
            ) or value.get("message_template_name"):
                result = await process_template_status_updates(db, tenant_id, value)
                if result.get("status") == "duplicate":
                    duplicates += 1
                elif result.get("status") != "ignored":
                    template_updates += 1
                continue

            statuses = value.get("statuses") if isinstance(value.get("statuses"), list) else []
            if statuses:
                result = await process_status_updates(
                    db, tenant_id, statuses, signature_valid=signature_valid
                )
                status_processed += result["processed"]
                status_duplicates += result["duplicates"]
                duplicates += result["duplicates"]
                continue

            if field_name == "leadgen" or value.get("leadgen_id"):
                leadgen_id = str(value.get("leadgen_id") or "")
                if not leadgen_id:
                    continue
                event = await record_webhook_event(
                    db,
                    tenant_id=tenant_id,
                    provider="meta",
                    event_type="meta.leadgen",
                    external_event_id=leadgen_id,
                    payload=value,
                    signature_valid=signature_valid,
                )
                if event is None:
                    duplicates += 1
                    continue
                try:
                    page_account = await db.scalar(
                        select(SocialAccount).where(
                            SocialAccount.tenant_id == tenant_id,
                            SocialAccount.channel == "facebook",
                            SocialAccount.external_account_id == str(entry_ref or ""),
                            SocialAccount.is_active.is_(True),
                        )
                    )
                    page_token = None
                    if page_account and page_account.access_token_ciphertext:
                        try:
                            page_token = decrypt(
                                page_account.access_token_ciphertext,
                                page_account.access_token_nonce or b"",
                                page_account.access_token_key_version or 0,
                            )
                        except SecretDecryptionError:
                            raise ForbiddenError(
                                "Connected Facebook Page token is unreadable; reconnect the account"
                            ) from None
                    fetched = await MetaLeadAdapter(token=page_token).fetch(leadgen_id) or {}
                    fields = _field_map(value, fetched)
                    name = (
                        _first_value(fields, "full_name", "name")
                        or " ".join(
                            filter(
                                None,
                                [
                                    _first_value(fields, "first_name"),
                                    _first_value(fields, "last_name"),
                                ],
                            )
                        )
                        or f"Meta Lead {leadgen_id}"
                    )
                    await ingest_meta_lead(
                        db,
                        tenant_id,
                        external_ref=leadgen_id,
                        name=name,
                        email=_first_value(fields, "email", "email_address"),
                        phone=_first_value(fields, "phone_number", "phone", "whatsapp"),
                        utm_source="meta_lead_ads",
                        utm_medium=str(value.get("form_id") or "lead_ads"),
                        utm_campaign=str(value.get("ad_id") or value.get("campaign_id") or ""),
                        payload={**value, "fetched": fetched, "fields": fields},
                    )
                    event.status = "processed"
                    event.processed_at = datetime.now(timezone.utc)
                    event.attempts = 1
                    created += 1
                except Exception as exc:
                    event.status = "failed"
                    event.attempts += 1
                    event.last_error = str(exc)[:500]
                continue

            contact = (value.get("contacts") or [{}])[0]
            for message in value.get("messages", []):
                if not isinstance(message, dict):
                    continue
                external_id = message.get("id")
                if not external_id:
                    continue
                event = await record_webhook_event(
                    db,
                    tenant_id=tenant_id,
                    provider="whatsapp",
                    event_type="whatsapp.message",
                    external_event_id=str(external_id),
                    payload={**message, "phone_number_id": str(change_ref or "")},
                    signature_valid=signature_valid,
                )
                if event is None or await db.scalar(
                    select(ChannelMessage.id).where(
                        ChannelMessage.tenant_id == tenant_id,
                        ChannelMessage.external_id == str(external_id),
                    )
                ):
                    duplicates += 1
                    continue
                phone = str(message.get("from") or "")
                body = (
                    (message.get("text") or {}).get("body")
                    or message.get("caption")
                    or (message.get("button") or {}).get("text")
                    or _reply_value(message)
                    or ""
                )
                contact_name = (contact.get("profile") or {}).get("name")
                try:
                    lead, _ = await ingest_channel_message(
                        db,
                        tenant_id,
                        message_id=str(external_id),
                        phone=phone,
                        contact_name=contact_name,
                        body=str(body),
                        occurred_at=_parse_timestamp(message.get("timestamp")),
                        payload=message,
                    )
                    reply_value = _reply_value(message)
                    if reply_value:
                        from app.modules.crm.journeys import handle_whatsapp_reply

                        await handle_whatsapp_reply(
                            db,
                            tenant_id,
                            phone,
                            reply_value,
                            external_message_id=str(external_id),
                        )
                    record = ChannelMessage(
                        tenant_id=tenant_id,
                        channel="whatsapp",
                        direction="inbound",
                        external_id=str(external_id),
                        contact_name=contact_name,
                        contact_phone=phone,
                        module="crm",
                        related_id=lead.id,
                        payload=message,
                        status="received",
                        sent_at=_parse_timestamp(message.get("timestamp")),
                    )
                    db.add(record)
                    await db.flush()
                    message_ids.append(str(record.id))
                    if is_opt_out_message(str(body)):
                        await record_opt_out(
                            db,
                            tenant_id=tenant_id,
                            phone=phone,
                            source="whatsapp_inbound_keyword",
                            notes=str(message.get("id") or ""),
                        )
                        opt_outs += 1
                    event.status = "processed"
                    event.processed_at = datetime.now(timezone.utc)
                    event.attempts = 1
                    created += 1
                except Exception as exc:
                    event.status = "failed"
                    event.attempts += 1
                    event.last_error = str(exc)[:500]

        if not entry_processed:
            if tenant_id_hint is not None:
                tenant_id = tenant_id_hint
            elif entry_tenant is not None:
                tenant_id = entry_tenant
            else:
                if settings.ENVIRONMENT == "production":
                    logger.warning(
                        "integrations.webhook.unmapped_tenant external_ref=%s",
                        entry_ref,
                        extra={"correlation_id": get_correlation_id()},
                    )
                    raise ForbiddenError("No tenant mapping for webhook")
                tenant_id = await _default_tenant_id(db)
            if tenant_id is None:
                raise ForbiddenError("No tenant mapping for webhook")
            processed_tenant_ids.add(tenant_id)

    await db.commit()
    if message_ids:
        published_tenant = (
            str(next(iter(processed_tenant_ids))) if len(processed_tenant_ids) == 1 else None
        )
        await publish(
            "channel_message.received",
            {
                "channel": "whatsapp",
                "count": len(message_ids),
                "message_ids": message_ids,
                "tenant_id": published_tenant,
            },
        )
    logger.info(
        "integrations.webhook.processed created=%s duplicates=%s statuses=%s tenant_id=%s",
        created,
        duplicates,
        status_processed,
        tenant_id,
        extra={"correlation_id": get_correlation_id(), "tenant_id": str(tenant_id)},
    )
    return {
        "status": "ok",
        "received": created,
        "duplicates": duplicates,
        "status_processed": status_processed,
        "template_updates": template_updates,
        "health_updates": health_updates,
        "opt_outs": opt_outs,
    }


@router.post("/whatsapp/webhook", tags=["Integrations · WhatsApp"])
async def whatsapp_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    return await _whatsapp_webhook(request, db)


@router.post("/whatsapp/webhook/{tenant_id}", tags=["Integrations · WhatsApp"])
async def whatsapp_tenant_webhook(
    tenant_id: UUID, request: Request, db: AsyncSession = Depends(get_db)
):
    return await _whatsapp_webhook(request, db, tenant_id_hint=tenant_id)


@router.get("/meta/webhook", response_class=PlainTextResponse, tags=["Integrations · Meta"])
async def meta_webhook_verify(request: Request):
    params = request.query_params
    verify_token = settings.META_WEBHOOK_VERIFY_TOKEN
    if (
        params.get("hub.mode") == "subscribe"
        and verify_token
        and params.get("hub.verify_token") == verify_token
    ):
        return PlainTextResponse(params.get("hub.challenge", ""))
    return PlainTextResponse("verification failed", status_code=403)


@router.get(
    "/meta/webhook/{tenant_id}",
    response_class=PlainTextResponse,
    tags=["Integrations · Meta"],
)
async def meta_tenant_webhook_verify(
    tenant_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    params = request.query_params
    verify_token = await resolve_meta_webhook_verify_token(db, tenant_id)
    if (
        params.get("hub.mode") == "subscribe"
        and verify_token
        and params.get("hub.verify_token") == verify_token
    ):
        return PlainTextResponse(params.get("hub.challenge", ""))
    return PlainTextResponse("verification failed", status_code=403)


@router.post("/meta/webhook", tags=["Integrations · Meta"])
async def meta_social_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    return await _verify_and_process_meta_webhook(request, db, tenant_id=None)


@router.post("/meta/webhook/{tenant_id}", tags=["Integrations · Meta"])
async def meta_tenant_social_webhook(
    tenant_id: UUID, request: Request, db: AsyncSession = Depends(get_db)
):
    return await _verify_and_process_meta_webhook(request, db, tenant_id=tenant_id)


async def _verify_and_process_meta_webhook(
    request: Request, db: AsyncSession, *, tenant_id: UUID | None
):
    raw = await request.body()
    signing_secret = None
    if tenant_id is not None:
        signing_secret = await resolve_meta_webhook_app_secret(db, tenant_id)
        if not signing_secret:
            raise ForbiddenError("Meta app secret is not configured for this workspace")
    signature_valid = verify_meta_signature(
        raw,
        request.headers.get("x-hub-signature-256"),
        secret=signing_secret,
    )
    if not signature_valid:
        raise ForbiddenError("Invalid Meta webhook signature")
    try:
        payload = json.loads(raw or b"{}")
    except json.JSONDecodeError as exc:
        raise ForbiddenError("Invalid Meta webhook payload") from exc
    if not isinstance(payload, dict):
        raise ForbiddenError("Invalid Meta webhook payload")
    return await _process_meta_social_webhook(
        db, payload, tenant_id_hint=tenant_id
    )


async def _process_meta_social_webhook(
    db: AsyncSession, payload: dict[str, Any], *, tenant_id_hint: UUID | None = None
):
    received = 0
    duplicates = 0
    for entry in payload.get("entry", []):
        if not isinstance(entry, dict):
            continue
        external_account_id = str(entry.get("id") or "")
        channel = "instagram" if payload.get("object") == "instagram" else "facebook"
        if tenant_id_hint is not None:
            tenant_id = tenant_id_hint
        else:
            tenant_id = await resolve_tenant_id(db, "meta", external_account_id)
            if tenant_id is None:
                if settings.ENVIRONMENT == "production":
                    raise ForbiddenError("No tenant mapping for Meta account")
                continue
        account = await db.scalar(
            select(SocialAccount).where(
                SocialAccount.tenant_id == tenant_id,
                SocialAccount.channel == channel,
                SocialAccount.external_account_id == external_account_id,
                SocialAccount.is_active.is_(True),
            )
        )
        if account is None:
            continue

        if channel == "facebook":
            for change in entry.get("changes", []):
                if not isinstance(change, dict) or change.get("field") != "leadgen":
                    continue
                value = change.get("value") or {}
                leadgen_id = str(value.get("leadgen_id") or "")
                if not leadgen_id:
                    continue
                webhook_event = await record_webhook_event(
                    db,
                    tenant_id=tenant_id,
                    provider="meta",
                    event_type="meta.leadgen",
                    external_event_id=leadgen_id,
                    payload=value,
                    signature_valid=True,
                )
                if webhook_event is None:
                    duplicates += 1
                    continue
                page_token = None
                if account.access_token_ciphertext:
                    try:
                        page_token = decrypt(
                            account.access_token_ciphertext,
                            account.access_token_nonce or b"",
                            account.access_token_key_version or 0,
                        )
                    except SecretDecryptionError as exc:
                        raise ForbiddenError(
                            "Connected Facebook Page token is unreadable; reconnect the account"
                        ) from exc
                fetched = await MetaLeadAdapter(token=page_token).fetch(leadgen_id) or {}
                fields = _field_map(value, fetched)
                name = (
                    _first_value(fields, "full_name", "name")
                    or " ".join(
                        filter(
                            None,
                            [
                                _first_value(fields, "first_name"),
                                _first_value(fields, "last_name"),
                            ],
                        )
                    )
                    or f"Meta Lead {leadgen_id}"
                )
                await ingest_meta_lead(
                    db,
                    tenant_id,
                    external_ref=leadgen_id,
                    name=name,
                    email=_first_value(fields, "email", "email_address"),
                    phone=_first_value(fields, "phone_number", "phone", "whatsapp"),
                    utm_source="meta_lead_ads",
                    utm_medium=str(value.get("form_id") or "lead_ads"),
                    utm_campaign=str(value.get("ad_id") or value.get("campaign_id") or ""),
                    payload={**value, "fetched": fetched, "fields": fields},
                )
                webhook_event.status = "processed"
                webhook_event.processed_at = datetime.now(timezone.utc)
                webhook_event.attempts = 1
                received += 1

        incoming: list[dict[str, Any]] = []
        for event in entry.get("messaging", []):
            if isinstance(event, dict) and isinstance(event.get("message"), dict):
                incoming.append(event)
        for change in entry.get("changes", []):
            if not isinstance(change, dict) or change.get("field") != "messages":
                continue
            value = change.get("value") or {}
            for event in value.get("messages", []):
                if isinstance(event, dict):
                    incoming.append(
                        {
                            "sender": {"id": event.get("from")},
                            "timestamp": event.get("timestamp"),
                            "message": event,
                        }
                    )

        for event in incoming:
            message = event.get("message") or {}
            external_message_id = message.get("mid") or message.get("id")
            sender_id = (event.get("sender") or {}).get("id")
            if not external_message_id or not sender_id:
                continue
            external_message_id = str(external_message_id)
            webhook_event = await record_webhook_event(
                db,
                tenant_id=tenant_id,
                provider="meta",
                event_type="meta.social.message",
                external_event_id=external_message_id,
                payload=event,
                signature_valid=True,
            )
            if webhook_event is None:
                duplicates += 1
                continue
            existing = await db.scalar(
                select(SocialMessage.id).where(
                    SocialMessage.tenant_id == tenant_id,
                    SocialMessage.account_id == account.id,
                    SocialMessage.external_message_id == external_message_id,
                )
            )
            if existing is not None:
                webhook_event.status = "processed"
                webhook_event.processed_at = datetime.now(timezone.utc)
                duplicates += 1
                continue
            body = message.get("text") or ""
            social_message = SocialMessage(
                tenant_id=tenant_id,
                account_id=account.id,
                external_message_id=external_message_id,
                direction="inbound",
                author_external_id=str(sender_id),
                body=str(body),
                posted_at=_parse_timestamp(event.get("timestamp")) or datetime.now(timezone.utc),
                payload=event,
            )
            db.add(social_message)
            await db.flush()
            await assign_inbox_conversation(
                db,
                tenant_id=tenant_id,
                actor_id=None,
                conversation_key=f"{channel}:{external_account_id}:{sender_id}",
                channel=channel,
                assignee_id=None,
                status="open",
                sla_minutes=60,
                external_ref=external_message_id,
            )
            received += 1
            await publish(
                "social_message.received",
                {
                    "tenant_id": str(tenant_id),
                    "social_message_id": str(social_message.id),
                },
            )

    await db.commit()
    return {"status": "ok", "received": received, "duplicates": duplicates}


@router.get("/messages", response_model=Page[ChannelMessageRead], tags=["Integrations · Channels"])
async def list_messages(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    channel: Optional[str] = None,
    direction: Optional[str] = None,
    user: User = Depends(require_permissions("integrations.channel.manage")),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(ChannelMessage)
    count_stmt = select(func.count()).select_from(ChannelMessage)
    if not user.is_superuser and user.tenant_id:
        stmt = stmt.where(ChannelMessage.tenant_id == user.tenant_id)
        count_stmt = count_stmt.where(ChannelMessage.tenant_id == user.tenant_id)
    if channel:
        stmt = stmt.where(ChannelMessage.channel == channel)
        count_stmt = count_stmt.where(ChannelMessage.channel == channel)
    if direction:
        stmt = stmt.where(ChannelMessage.direction == direction)
        count_stmt = count_stmt.where(ChannelMessage.direction == direction)
    total = int((await db.scalar(count_stmt)) or 0)
    items = list(
        (await db.scalars(stmt.order_by(ChannelMessage.created_at.desc()).offset((page - 1) * size).limit(size))).all()
    )
    return {
        "items": items,
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, math.ceil(total / size)),
    }


@router.post("/send", response_model=SendMessageResponse, tags=["Integrations · Channels"])
async def send_channel_message(
    payload: SendMessageRequest,
    user: User = Depends(require_permissions("integrations.channel.manage")),
    db: AsyncSession = Depends(get_db),
):
    message = await send_message(
        db,
        tenant_id=user.tenant_id,
        channel=payload.channel,
        to=payload.to,
        body=payload.body,
        template=payload.template,
        message=payload.message or None,
        module=payload.module,
        related_id=payload.related_id,
        account_id=payload.account_id,
        language=payload.language,
    )
    await db.commit()
    await publish("channel_message.queued", {"message_id": str(message.id), "channel": payload.channel})
    delivery = (message.payload or {}).get("delivery") or {}
    return SendMessageResponse(
        message_id=message.id,
        channel=message.channel,
        status=message.status,
        detail=delivery.get("detail", "Queued through the Engage bridge"),
    )


@router.get(
    "/channel-bindings",
    response_model=Page[ChannelBindingRead],
    tags=["Integrations · Channels"],
)
async def list_channel_bindings(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    user: User = Depends(require_permissions("integrations.channel.manage")),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(ChannelBinding)
    count_stmt = select(func.count()).select_from(ChannelBinding)
    if not user.is_superuser and user.tenant_id:
        stmt = stmt.where(ChannelBinding.tenant_id == user.tenant_id)
        count_stmt = count_stmt.where(ChannelBinding.tenant_id == user.tenant_id)
    total = int((await db.scalar(count_stmt)) or 0)
    items = list(
        (await db.scalars(stmt.order_by(ChannelBinding.created_at.desc()).offset((page - 1) * size).limit(size))).all()
    )
    return {
        "items": items,
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, math.ceil(total / size)),
    }


@router.post(
    "/channel-bindings",
    response_model=ChannelBindingRead,
    status_code=201,
    tags=["Integrations · Channels"],
)
async def create_channel_binding(
    payload: ChannelBindingCreate,
    user: User = Depends(require_permissions("integrations.channel.manage")),
    db: AsyncSession = Depends(get_db),
):
    if user.tenant_id is None:
        raise ForbiddenError("Tenant context required")
    binding = ChannelBinding(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        provider=payload.provider,
        external_ref=payload.external_ref,
        label=payload.label,
        metadata_json=payload.metadata_json,
    )
    db.add(binding)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("Channel binding already exists") from exc
    await db.refresh(binding)
    return binding


@router.get(
    "/webhook-events",
    response_model=Page[WebhookEventRead],
    tags=["Integrations · Webhooks"],
)
async def list_webhook_events(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    provider: Optional[str] = None,
    user: User = Depends(require_permissions("integrations.channel.manage")),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(WebhookEvent)
    count_stmt = select(func.count()).select_from(WebhookEvent)
    if not user.is_superuser and user.tenant_id:
        stmt = stmt.where(WebhookEvent.tenant_id == user.tenant_id)
        count_stmt = count_stmt.where(WebhookEvent.tenant_id == user.tenant_id)
    if provider:
        stmt = stmt.where(WebhookEvent.provider == provider)
        count_stmt = count_stmt.where(WebhookEvent.provider == provider)
    total = int((await db.scalar(count_stmt)) or 0)
    items = list(
        (await db.scalars(stmt.order_by(WebhookEvent.created_at.desc()).offset((page - 1) * size).limit(size))).all()
    )
    return {
        "items": items,
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, math.ceil(total / size)),
    }


async def _require_whatsapp_feature(db: AsyncSession, user: User) -> None:
    from app.modules.integrations.whatsapp_service import ensure_whatsapp_enabled

    await ensure_whatsapp_enabled(db, user.tenant_id)


@router.get(
    "/whatsapp/accounts",
    response_model=Page[WhatsAppAccountRead],
    tags=["Integrations · WhatsApp"],
)
async def list_whatsapp_accounts(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    user: User = Depends(require_permissions("marketing.whatsapp.account.read")),
    db: AsyncSession = Depends(get_db),
):
    from app.modules.integrations.models import WhatsAppAccount
    from app.modules.integrations.whatsapp_service import account_view

    stmt = select(WhatsAppAccount).where(WhatsAppAccount.tenant_id == user.tenant_id)
    count_stmt = select(func.count(WhatsAppAccount.id)).where(
        WhatsAppAccount.tenant_id == user.tenant_id
    )
    total = int((await db.scalar(count_stmt)) or 0)
    accounts = list(
        (
            await db.scalars(
                stmt.order_by(
                    WhatsAppAccount.is_default.desc(), WhatsAppAccount.created_at.asc()
                )
                .offset((page - 1) * size)
                .limit(size)
            )
        ).all()
    )
    return {
        "items": [account_view(account) for account in accounts],
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, math.ceil(total / size)),
    }


@router.post(
    "/whatsapp/accounts",
    response_model=WhatsAppAccountRead,
    status_code=201,
    tags=["Integrations · WhatsApp"],
)
async def connect_whatsapp_account(
    payload: WhatsAppAccountConnectRequest,
    request: Request,
    user: User = Depends(require_permissions("marketing.whatsapp.account.manage")),
    db: AsyncSession = Depends(get_db),
):
    from app.modules.integrations.models import WhatsAppAccount
    from app.modules.integrations.whatsapp_service import (
        account_view,
        ensure_default_account,
        upsert_connected_account,
    )

    if user.tenant_id is None:
        raise ForbiddenError("Tenant context required")
    await _require_whatsapp_feature(db, user)
    account = await upsert_connected_account(
        db,
        user=user,
        phone_number_id=payload.phone_number_id.strip(),
        waba_id=payload.waba_id.strip() if payload.waba_id else None,
        display_name=(payload.verified_name or payload.display_phone_number or payload.phone_number_id).strip(),
        display_phone_number=payload.display_phone_number,
        token=payload.access_token.strip(),
        expires_at=None,
        metadata={"connection": "manual"},
    )
    if payload.is_default:
        others = list(
            (
                await db.scalars(
                    select(WhatsAppAccount).where(
                        WhatsAppAccount.tenant_id == user.tenant_id,
                        WhatsAppAccount.id != account.id,
                    )
                )
            ).all()
        )
        for other in others:
            other.is_default = False
        account.is_default = True
    await ensure_default_account(db, user.tenant_id)
    await record_audit(
        db,
        user=user,
        action="connect",
        module="marketing",
        entity="WhatsAppAccount",
        entity_id=account.id,
        changes={"phone_number_id": account.phone_number_id, "waba_id": account.waba_id},
        request=request,
    )
    await db.commit()
    await db.refresh(account)
    return account_view(account)


@router.post(
    "/whatsapp/accounts/{account_id}/validate",
    tags=["Integrations · WhatsApp"],
)
async def validate_whatsapp_account_endpoint(
    account_id: UUID,
    user: User = Depends(require_permissions("marketing.whatsapp.account.manage")),
    db: AsyncSession = Depends(get_db),
):
    from app.modules.integrations.whatsapp_service import get_account_scoped, validate_account

    await _require_whatsapp_feature(db, user)
    account = await get_account_scoped(db, user.tenant_id, account_id)
    try:
        result = await validate_account(db, account)
    except RuntimeError as exc:
        raise ConflictError(f"WhatsApp account validation failed: {exc}") from exc
    await db.commit()
    return result


@router.post(
    "/whatsapp/accounts/{account_id}/disconnect",
    tags=["Integrations · WhatsApp"],
)
async def disconnect_whatsapp_account(
    account_id: UUID,
    request: Request,
    user: User = Depends(require_permissions("marketing.whatsapp.account.manage")),
    db: AsyncSession = Depends(get_db),
):
    from app.modules.integrations.models import WhatsAppAccount
    from app.modules.integrations.whatsapp_service import get_account_scoped

    await _require_whatsapp_feature(db, user)
    account = await get_account_scoped(db, user.tenant_id, account_id)
    account.access_token_ciphertext = None
    account.access_token_nonce = None
    account.access_token_key_version = None
    account.token_expires_at = None
    account.is_active = False
    account.is_default = False
    social = await db.scalar(
        select(SocialAccount).where(
            SocialAccount.tenant_id == user.tenant_id,
            SocialAccount.channel == "whatsapp",
            SocialAccount.external_account_id == account.phone_number_id,
        )
    )
    if social is not None:
        social.access_token_ciphertext = None
        social.access_token_nonce = None
        social.access_token_key_version = None
        social.token_expires_at = None
        social.is_active = False
    binding = await db.scalar(
        select(ChannelBinding).where(
            ChannelBinding.tenant_id == user.tenant_id,
            ChannelBinding.provider == "whatsapp",
            ChannelBinding.external_ref == account.phone_number_id,
        )
    )
    if binding is not None:
        binding.is_active = False
    if account.waba_id:
        other_account = await db.scalar(
            select(WhatsAppAccount.id).where(
                WhatsAppAccount.tenant_id == user.tenant_id,
                WhatsAppAccount.waba_id == account.waba_id,
                WhatsAppAccount.id != account.id,
                WhatsAppAccount.is_active.is_(True),
            )
        )
        if other_account is None:
            waba_binding = await db.scalar(
                select(ChannelBinding).where(
                    ChannelBinding.tenant_id == user.tenant_id,
                    ChannelBinding.provider == "whatsapp_waba",
                    ChannelBinding.external_ref == account.waba_id,
                )
            )
            if waba_binding is not None:
                waba_binding.is_active = False
    await record_audit(
        db,
        user=user,
        action="disconnect",
        module="marketing",
        entity="WhatsAppAccount",
        entity_id=account.id,
        changes={"phone_number_id": account.phone_number_id},
        request=request,
    )
    await db.commit()
    return {"status": "disconnected"}


@router.post(
    "/whatsapp/accounts/{account_id}/sync-templates",
    tags=["Integrations · WhatsApp"],
)
async def sync_whatsapp_account_templates(
    account_id: UUID,
    user: User = Depends(require_permissions("marketing.template.sync")),
    db: AsyncSession = Depends(get_db),
):
    from app.modules.integrations.whatsapp_service import (
        get_account_scoped,
        sync_templates_from_meta,
    )

    await _require_whatsapp_feature(db, user)
    account = await get_account_scoped(db, user.tenant_id, account_id)
    try:
        result = await sync_templates_from_meta(db, user, account)
    except RuntimeError as exc:
        raise ConflictError(f"Meta template sync failed: {exc}") from exc
    await db.commit()
    return result


@router.patch(
    "/whatsapp/accounts/{account_id}",
    response_model=WhatsAppAccountRead,
    tags=["Integrations · WhatsApp"],
)
async def update_whatsapp_account(
    account_id: UUID,
    payload: WhatsAppAccountUpdate,
    request: Request,
    user: User = Depends(require_permissions("marketing.whatsapp.account.manage")),
    db: AsyncSession = Depends(get_db),
):
    from app.modules.integrations.models import WhatsAppAccount
    from app.modules.integrations.whatsapp_service import account_view, ensure_default_account, get_account_scoped

    await _require_whatsapp_feature(db, user)
    if user.tenant_id is None:
        raise ForbiddenError("Tenant context required")
    account = await get_account_scoped(db, user.tenant_id, account_id)
    fields = payload.model_dump(exclude_unset=True)
    changes = {}
    if "waba_id" in fields and fields["waba_id"]:
        account.waba_id = fields["waba_id"].strip()
        changes["waba_id"] = account.waba_id
    if "display_phone_number" in fields:
        account.display_phone_number = (fields["display_phone_number"] or "").strip() or None
        changes["display_phone_number"] = account.display_phone_number
    if "verified_name" in fields:
        account.verified_name = (fields["verified_name"] or "").strip() or None
        changes["verified_name"] = account.verified_name
    if fields.get("access_token"):
        from app.modules.integrations.whatsapp_service import _put_token

        _put_token(account, fields["access_token"].strip(), account.token_expires_at)
        changes["token"] = "rotated"
    if fields.get("is_default"):
        others = list(
            (
                await db.scalars(
                    select(WhatsAppAccount).where(
                        WhatsAppAccount.tenant_id == user.tenant_id,
                        WhatsAppAccount.id != account.id,
                    )
                )
            ).all()
        )
        for other in others:
            other.is_default = False
        account.is_default = True
        account.is_active = True
        changes["is_default"] = True
    elif fields.get("is_default") is False:
        account.is_default = False
        changes["is_default"] = False
        await ensure_default_account(db, user.tenant_id)
    await record_audit(
        db,
        user=user,
        action="update",
        module="marketing",
        entity="WhatsAppAccount",
        entity_id=account.id,
        changes=changes,
        request=request,
    )
    await db.commit()
    await db.refresh(account)
    return account_view(account)


@router.post(
    "/whatsapp/accounts/{account_id}/refresh",
    response_model=WhatsAppAccountRead,
    tags=["Integrations · WhatsApp"],
)
async def refresh_whatsapp_account(
    account_id: UUID,
    request: Request,
    user: User = Depends(require_permissions("marketing.whatsapp.account.manage")),
    db: AsyncSession = Depends(get_db),
):
    from app.modules.integrations.whatsapp_service import account_view, get_account_scoped, refresh_account

    await _require_whatsapp_feature(db, user)
    account = await get_account_scoped(db, user.tenant_id, account_id)
    try:
        await refresh_account(db, account)
    except RuntimeError as exc:
        raise ConflictError(f"WhatsApp account refresh failed: {exc}") from exc
    await record_audit(
        db,
        user=user,
        action="refresh",
        module="marketing",
        entity="WhatsAppAccount",
        entity_id=account.id,
        changes={"quality_rating": account.quality_rating, "health": (account.provider_metadata or {}).get("health")},
        request=request,
    )
    await db.commit()
    await db.refresh(account)
    return account_view(account)


@router.post(
    "/whatsapp/accounts/{account_id}/subscribe",
    response_model=WhatsAppAccountRead,
    tags=["Integrations · WhatsApp"],
)
async def subscribe_whatsapp_account(
    account_id: UUID,
    request: Request,
    user: User = Depends(require_permissions("marketing.whatsapp.account.manage")),
    db: AsyncSession = Depends(get_db),
):
    from app.modules.integrations.whatsapp_service import account_view, get_account_scoped, subscribe_account_webhook

    await _require_whatsapp_feature(db, user)
    account = await get_account_scoped(db, user.tenant_id, account_id)
    try:
        await subscribe_account_webhook(db, account)
    except RuntimeError as exc:
        raise ConflictError(f"WhatsApp webhook subscription failed: {exc}") from exc
    await record_audit(
        db,
        user=user,
        action="subscribe",
        module="marketing",
        entity="WhatsAppAccount",
        entity_id=account.id,
        changes={"webhook_subscribed_at": account.webhook_subscribed_at.isoformat() if account.webhook_subscribed_at else None},
        request=request,
    )
    await db.commit()
    await db.refresh(account)
    return account_view(account)
