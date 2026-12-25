from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID, uuid4

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.correlation import get_correlation_id
from app.core.exceptions import ValidationError
from app.modules.ai_calling.call_schemas import CallCreateRequest
from app.modules.ai_calling.contact_service import (
    get_active_suppression,
    upsert_suppression,
)
from app.modules.ai_calling.event_schemas import (
    CrmIntegrationHealthRead,
    CrmIntegrationSettingsRead,
    CrmIntegrationSettingsUpdate,
    CrmLeadEventIngestRead,
    CrmLeadEventIngestRequest,
    DeadLetterReplayRead,
    EventRunRead,
    IntegrationFailureRead,
)
from app.modules.ai_calling.events import (
    EVENT_CALL_ASSESSED,
    EVENT_CRM_LEAD_CREATED,
    SUPPORTED_INBOX_EVENTS,
    SUPPORTED_OUTBOX_EVENTS,
    TERMINAL_CALL_EVENT_TYPES,
    validate_event_payload,
)
from app.modules.ai_calling.models import (
    CallingAgent,
    CallingCall,
    CallingContact,
    CallingCrmLink,
    CallingInboxEvent,
    CallingOutboxEvent,
)
from app.modules.ai_calling.permissions import (
    ai_calling_enabled,
    crm_integration_enabled,
)
from app.modules.ai_calling.service import record_calling_audit
from app.modules.identity.models import User
from app.modules.settings.service import settings_service

logger = logging.getLogger("hertex.ai_calling.events")

CRM_AUTO_DIAL_KEY = "ai_calling.integration.crm.auto_dial"
CRM_AGENT_ID_KEY = "ai_calling.integration.crm.agent_id"


class EventPermanentError(Exception):
    """Event cannot succeed without configuration or payload changes."""

    def __init__(self, code: str, message: Optional[str] = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


class EventTransientError(Exception):
    """Event may succeed on a later retry."""

    def __init__(self, code: str, message: Optional[str] = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


EventHandler = Callable[[AsyncSession, Any], Awaitable[dict[str, Any]]]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _db_now(db: AsyncSession, now: datetime) -> datetime:
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "sqlite":
        return now.replace(tzinfo=None)
    return now


def _db_value(db: AsyncSession, value: datetime) -> datetime:
    return _db_now(db, value)


def _lease_expired(row: Any, now: datetime) -> bool:
    expires = ensure_utc(row.lease_expires_at)
    return expires is not None and expires <= now


async def enqueue_event(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    event_type: str,
    aggregate_type: str,
    aggregate_id: Optional[str] = None,
    payload: Optional[dict[str, Any]] = None,
    idempotency_key: Optional[str] = None,
    correlation_id: Optional[str] = None,
    available_at: Optional[datetime] = None,
    max_attempts: int = 5,
) -> CallingOutboxEvent:
    data = dict(payload or {})
    if event_type in SUPPORTED_OUTBOX_EVENTS:
        try:
            validate_event_payload(event_type, data)
        except PydanticValidationError as exc:
            raise ValidationError(
                "Invalid outbox event payload", extra={"errors": exc.errors()}
            ) from exc
    if idempotency_key:
        existing = await db.scalar(
            select(CallingOutboxEvent).where(
                CallingOutboxEvent.tenant_id == tenant_id,
                CallingOutboxEvent.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            return existing
    resolve_at = ensure_utc(available_at) or utcnow()
    event = CallingOutboxEvent(
        tenant_id=tenant_id,
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        payload=data,
        status="pending",
        attempts=0,
        max_attempts=max(1, max_attempts),
        available_at=_db_value(db, resolve_at),
        idempotency_key=idempotency_key,
        correlation_id=correlation_id or get_correlation_id(),
    )
    try:
        async with db.begin_nested():
            db.add(event)
            await db.flush()
    except IntegrityError:
        existing = await db.scalar(
            select(CallingOutboxEvent).where(
                CallingOutboxEvent.tenant_id == tenant_id,
                CallingOutboxEvent.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            return existing
        raise
    return event


async def emit_call_terminal_event(db: AsyncSession, call: CallingCall) -> Optional[CallingOutboxEvent]:
    event_type = TERMINAL_CALL_EVENT_TYPES.get(call.status)
    if event_type is None:
        return None
    context = call.context or {}
    payload = {
        "call_id": str(call.id),
        "status": call.status,
        "provider": call.provider,
        "agent_id": str(call.agent_id),
        "agent_version_number": call.agent_version_number,
        "duration_seconds": call.duration_seconds,
        "error_code": call.error_code,
        "ended_at": call.ended_at.astimezone(timezone.utc).isoformat() if call.ended_at else None,
        "crm_lead_id": context.get("crm_lead_id"),
        "contact_id": context.get("contact_id"),
        "campaign_id": context.get("campaign_id"),
    }
    return await enqueue_event(
        db,
        tenant_id=call.tenant_id,
        event_type=event_type,
        aggregate_type="calling_call",
        aggregate_id=str(call.id),
        payload=payload,
        idempotency_key=f"call:{call.id}:{call.status}",
    )


async def emit_call_assessed_event(
    db: AsyncSession, call: CallingCall, assessment: Any
) -> Optional[CallingOutboxEvent]:
    if assessment.status not in {"validated", "reviewed"}:
        return None
    if assessment.status == "reviewed" and assessment.review_decision != "approved":
        return None
    context = call.context or {}
    payload = {
        "assessment_id": str(assessment.id),
        "call_id": str(call.id),
        "outcome": assessment.outcome or "unknown",
        "qualification_score": int(assessment.qualification_score or 0),
        "confidence": float(assessment.confidence or 0.0),
        "confidence_threshold": float(assessment.confidence_threshold or 0.75),
        "signals": list(assessment.signals or []),
        "requirements": list(assessment.requirements or []),
        "objections": list(assessment.objections or []),
        "summary": assessment.summary,
        "recommended_next_action": assessment.recommended_next_action,
        "callback_at": (
            assessment.callback_at.isoformat() if assessment.callback_at else None
        ),
        "requires_human_review": bool(assessment.low_confidence),
        "human_reviewed": assessment.status == "reviewed",
        "crm_lead_id": context.get("crm_lead_id"),
        "contact_id": context.get("contact_id"),
        "campaign_id": context.get("campaign_id"),
    }
    return await enqueue_event(
        db,
        tenant_id=call.tenant_id,
        event_type=EVENT_CALL_ASSESSED,
        aggregate_type="calling_assessment",
        aggregate_id=str(assessment.id),
        payload=payload,
        idempotency_key=f"assessment:{assessment.id}:assessed",
    )


async def ingest_inbox_event(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    source: str,
    event_type: str,
    event_key: str,
    payload: dict[str, Any],
    correlation_id: Optional[str] = None,
    max_attempts: int = 5,
) -> tuple[CallingInboxEvent, bool]:
    if event_type in SUPPORTED_INBOX_EVENTS:
        try:
            validate_event_payload(event_type, payload)
        except PydanticValidationError as exc:
            raise ValidationError(
                "Invalid inbound event payload", extra={"errors": exc.errors()}
            ) from exc
    existing = await db.scalar(
        select(CallingInboxEvent).where(
            CallingInboxEvent.tenant_id == tenant_id,
            CallingInboxEvent.source == source,
            CallingInboxEvent.event_key == event_key,
        )
    )
    if existing is not None:
        return existing, False
    event = CallingInboxEvent(
        tenant_id=tenant_id,
        source=source,
        event_type=event_type,
        event_key=event_key,
        payload=dict(payload),
        status="pending",
        attempts=0,
        max_attempts=max(1, max_attempts),
        available_at=_db_value(db, utcnow()),
        correlation_id=correlation_id or get_correlation_id(),
    )
    try:
        async with db.begin_nested():
            db.add(event)
            await db.flush()
    except IntegrityError:
        existing = await db.scalar(
            select(CallingInboxEvent).where(
                CallingInboxEvent.tenant_id == tenant_id,
                CallingInboxEvent.source == source,
                CallingInboxEvent.event_key == event_key,
            )
        )
        if existing is not None:
            return existing, False
        raise
    return event, True


async def ingest_crm_lead_event(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    payload: CrmLeadEventIngestRequest,
    correlation_id: Optional[str] = None,
) -> CrmLeadEventIngestRead:
    data = payload.model_dump(exclude_none=True)
    event_key = data.pop("event_key", None) or f"lead:{payload.lead_id}"
    data["lead_id"] = str(payload.lead_id)
    event, created = await ingest_inbox_event(
        db,
        tenant_id=tenant_id,
        source="crm",
        event_type=EVENT_CRM_LEAD_CREATED,
        event_key=event_key,
        payload=data,
        correlation_id=correlation_id,
    )
    await db.commit()
    await db.refresh(event)
    return CrmLeadEventIngestRead(
        event_id=event.id,
        event_key=event.event_key,
        duplicate=not created,
        status=event.status,
    )


async def mirror_crm_lead_event(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    lead_id: UUID,
    payload: Optional[dict[str, Any]] = None,
    correlation_id: Optional[str] = None,
) -> Optional[CallingInboxEvent]:
    """Best-effort transactional mirror of a CRM lead-created outbox event.

    Called from CRM's outbox enqueue inside a savepoint. Disabled by default and
    never raises into CRM lead creation.
    """

    try:
        if not await ai_calling_enabled(db, tenant_id):
            return None
        if not await crm_integration_enabled(db, tenant_id):
            return None
        data = {**(payload or {}), "lead_id": str(lead_id)}
        event_key = data.pop("event_key", None) or f"lead:{lead_id}"
        try:
            async with db.begin_nested():
                event, _created = await ingest_inbox_event(
                    db,
                    tenant_id=tenant_id,
                    source="crm",
                    event_type=EVENT_CRM_LEAD_CREATED,
                    event_key=str(event_key),
                    payload=data,
                    correlation_id=correlation_id,
                )
            return event
        except Exception:
            logger.exception(
                "ai_calling.crm_lead_mirror_failed",
                extra={"tenant_id": str(tenant_id), "lead_id": str(lead_id)},
            )
            return None
    except Exception:
        logger.exception(
            "ai_calling.crm_lead_mirror_check_failed",
            extra={"tenant_id": str(tenant_id), "lead_id": str(lead_id)},
        )
        return None


async def _upsert_crm_link(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    local_type: str,
    local_id: UUID,
    remote_type: str,
    remote_id: str,
    metadata: Optional[dict[str, Any]] = None,
) -> CallingCrmLink:
    link = await db.scalar(
        select(CallingCrmLink).where(
            CallingCrmLink.tenant_id == tenant_id,
            CallingCrmLink.local_type == local_type,
            CallingCrmLink.local_id == local_id,
            CallingCrmLink.remote_type == remote_type,
        )
    )
    now = utcnow()
    if link is None:
        link = CallingCrmLink(
            tenant_id=tenant_id,
            local_type=local_type,
            local_id=local_id,
            remote_type=remote_type,
            remote_id=remote_id,
            status="linked",
            last_synced_at=now,
            link_metadata=dict(metadata or {}),
        )
        db.add(link)
    else:
        link.remote_id = remote_id
        link.status = "linked"
        link.last_synced_at = now
        link.link_metadata = {**(link.link_metadata or {}), **(metadata or {})}
    await db.flush()
    return link


_PHONE_RE = re.compile(r"^\+?[1-9]\d{6,14}$")


def _normalize_phone(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = re.sub(r"[^\d+]", "", str(value).strip())
    if cleaned.startswith("+") and cleaned.count("+") > 1:
        cleaned = "+" + re.sub(r"\D", "", cleaned)
    return cleaned if _PHONE_RE.match(cleaned) else None


async def _crm_lead_for_event(
    db: AsyncSession, tenant_id: UUID, lead_id: UUID
):
    try:
        from app.modules.crm.models import Lead
    except Exception:  # pragma: no cover - CRM models are always installed
        return None
    return await db.scalar(
        select(Lead).where(Lead.id == lead_id, Lead.tenant_id == tenant_id)
    )


async def _handle_lead_created(db: AsyncSession, event: CallingInboxEvent) -> dict[str, Any]:
    tenant_id = event.tenant_id
    if not await ai_calling_enabled(db, tenant_id):
        return {"skipped": "ai_calling_disabled"}
    if not await crm_integration_enabled(db, tenant_id):
        return {"skipped": "crm_integration_disabled"}
    if not bool(
        await settings_service.get(
            db, tenant_id=tenant_id, key=CRM_AUTO_DIAL_KEY, default=False
        )
    ):
        return {"skipped": "auto_dial_disabled"}
    raw_agent_id = str(
        await settings_service.get(
            db, tenant_id=tenant_id, key=CRM_AGENT_ID_KEY, default=""
        )
        or ""
    ).strip()
    try:
        agent_id = UUID(raw_agent_id)
    except (ValueError, AttributeError) as exc:
        raise EventPermanentError(
            "crm_agent_not_configured", "Set ai_calling.integration.crm.agent_id"
        ) from exc

    payload = event.payload or {}
    try:
        lead_id = UUID(str(payload.get("lead_id")))
    except (ValueError, TypeError) as exc:
        raise EventPermanentError("invalid_lead_id", "lead_id must be a UUID") from exc
    lead = await _crm_lead_for_event(db, tenant_id, lead_id)

    phone = _normalize_phone(
        (lead.phone if lead is not None else None) or payload.get("phone")
    )
    if not phone:
        return {
            "skipped": "no_valid_phone" if (lead and lead.phone) or payload.get("phone") else "no_phone",
            "lead_id": str(lead_id),
        }

    consent_row = None
    if lead is not None:
        from app.modules.crm.service import current_consent

        consent_row = await current_consent(
            db,
            tenant_id,
            "lead",
            lead.id,
            "voice",
            purpose="marketing",
        )
    consent_status = (
        str(consent_row.status).strip().lower()
        if consent_row is not None
        else str(payload.get("consent_status") or "").strip().lower()
    )
    if consent_status in {"opted_out", "revoked"}:
        await upsert_suppression(
            db,
            tenant_id,
            phone,
            reason="opt_out",
            source="crm",
            notes="CRM consent opted out",
        )
        return {"skipped": "consent_opted_out", "lead_id": str(lead_id)}

    consented = bool(
        consent_row is not None
        and consent_row.status in {"opted_in", "consented"}
        and consent_row.revoked_at is None
    )
    consent_source = consent_row.source if consent_row is not None else None
    if not consented:
        return {"skipped": "consent_missing", "lead_id": str(lead_id)}

    if await get_active_suppression(db, tenant_id, phone):
        return {"skipped": "phone_suppressed", "lead_id": str(lead_id)}

    full_name = (
        (lead.name if lead is not None else None)
        or payload.get("name")
        or ""
    )
    email = (lead.email if lead is not None else None) or payload.get("email")
    contact = await db.scalar(
        select(CallingContact).where(
            CallingContact.tenant_id == tenant_id,
            CallingContact.phone == phone,
            CallingContact.is_active.is_(True),
        )
    )
    if contact is None:
        contact = CallingContact(
            tenant_id=tenant_id,
            full_name=str(full_name)[:160],
            phone=phone,
            email=email,
            consent_status="consented",
            consent_source=str(consent_source or "crm")[:120],
            consent_at=consent_row.captured_at,
            status="active",
            source="crm",
            attributes={
                "crm_lead_id": str(lead_id),
                **(payload.get("attributes") or {}),
            },
        )
        db.add(contact)
        await db.flush()
    else:
        if full_name:
            contact.full_name = str(full_name)[:160]
        if email:
            contact.email = email
        contact.consent_status = "consented"
        contact.consent_source = str(consent_source or "crm")[:120]
        contact.consent_at = consent_row.captured_at
        contact.source = contact.source or "crm"
        contact.attributes = {
            **(contact.attributes or {}),
            "crm_lead_id": str(lead_id),
            **(payload.get("attributes") or {}),
        }
        await db.flush()

    from app.modules.ai_calling.call_service import create_call_for_tenant

    call_request = CallCreateRequest(
        agent_id=agent_id,
        destination_phone=phone,
        context={
            "crm_lead_id": str(lead_id),
            "contact_id": str(contact.id),
            "crm_email": email,
            "crm_name": str(full_name),
            "source": "crm_lead_created",
            "inbox_event_id": str(event.id),
        },
        idempotency_key=f"crm:lead:{lead_id}",
    )
    call = await create_call_for_tenant(
        db,
        tenant_id=tenant_id,
        payload=call_request,
        commit=False,
    )
    await _upsert_crm_link(
        db,
        tenant_id=tenant_id,
        local_type="contact",
        local_id=contact.id,
        remote_type="lead",
        remote_id=str(lead_id),
        metadata={"event_id": str(event.id)},
    )
    await _upsert_crm_link(
        db,
        tenant_id=tenant_id,
        local_type="call",
        local_id=call.id,
        remote_type="lead",
        remote_id=str(lead_id),
        metadata={"event_id": str(event.id)},
    )
    return {
        "call_id": str(call.id),
        "lead_id": str(lead_id),
        "contact_id": str(contact.id),
    }


async def _handle_call_crm_sync(db: AsyncSession, event: CallingOutboxEvent) -> dict[str, Any]:
    tenant_id = event.tenant_id
    if not await crm_integration_enabled(db, tenant_id):
        return {"skipped": "crm_integration_disabled"}
    payload = dict(event.payload or {})
    status = str(payload.get("status") or "")
    if status == "cancelled":
        return {"skipped": "cancelled_call_not_synced"}
    raw_lead_id = payload.get("crm_lead_id")
    if not raw_lead_id:
        return {"skipped": "no_crm_lead"}
    try:
        lead_id = UUID(str(raw_lead_id))
    except (ValueError, TypeError) as exc:
        raise EventPermanentError("invalid_lead_id") from exc
    try:
        call_id = UUID(str(payload.get("call_id") or event.aggregate_id))
    except (ValueError, TypeError) as exc:
        raise EventPermanentError("invalid_call_id") from exc

    try:
        from app.modules.crm.models import Lead
        from app.modules.crm.service import record_engagement
    except Exception as exc:  # pragma: no cover - CRM module always installed
        raise EventTransientError("crm_unavailable", str(exc)) from exc
    lead = await db.scalar(
        select(Lead).where(Lead.id == lead_id, Lead.tenant_id == tenant_id)
    )
    if lead is None:
        raise EventPermanentError("crm_lead_not_found")
    ended_raw = payload.get("ended_at")
    ended_at = utcnow()
    if ended_raw:
        try:
            ended_at = ensure_utc(datetime.fromisoformat(str(ended_raw))) or utcnow()
        except ValueError:
            pass
    engagement = await record_engagement(
        db,
        tenant_id,
        channel="call",
        direction="outbound",
        occurred_at=ended_at,
        lead_id=lead.id,
        summary=f"AI calling call {status or 'completed'}",
        payload=payload,
        external_ref=f"calling:call:{call_id}:{status or 'completed'}",
        actor_id=None,
        commit=False,
    )
    await _upsert_crm_link(
        db,
        tenant_id=tenant_id,
        local_type="call",
        local_id=call_id,
        remote_type="lead",
        remote_id=str(lead_id),
        metadata={"event_id": str(event.id), "status": status},
    )
    return {
        "lead_id": str(lead_id),
        "call_id": str(call_id),
        "deduplicated": engagement is None,
    }


async def _handle_call_assessed(db: AsyncSession, event: CallingOutboxEvent) -> dict[str, Any]:
    tenant_id = event.tenant_id
    if not await crm_integration_enabled(db, tenant_id):
        return {"skipped": "crm_integration_disabled"}
    try:
        from app.modules.crm.call_automation import apply_assessment_event
    except Exception as exc:  # pragma: no cover - CRM module always installed
        raise EventTransientError("crm_unavailable", str(exc)) from exc
    try:
        return await apply_assessment_event(
            db,
            tenant_id=tenant_id,
            event_key=str(event.id),
            payload=dict(event.payload or {}),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise EventPermanentError("invalid_assessment_event", str(exc)) from exc


INBOX_HANDLERS: dict[str, EventHandler] = {
    EVENT_CRM_LEAD_CREATED: _handle_lead_created,
}
OUTBOX_HANDLERS: dict[str, EventHandler] = {
    "calling.call.completed": _handle_call_crm_sync,
    "calling.call.failed": _handle_call_crm_sync,
    "calling.call.cancelled": _handle_call_crm_sync,
    EVENT_CALL_ASSESSED: _handle_call_assessed,
}


async def _recover_expired_leases(
    db: AsyncSession,
    model: Any,
    now: datetime,
    kind: str,
    tenant_id: Optional[UUID] = None,
) -> int:
    stmt = select(model).where(
        model.status == "processing",
        model.lease_expires_at.is_not(None),
    )
    if tenant_id is not None:
        stmt = stmt.where(model.tenant_id == tenant_id)
    rows = list((await db.scalars(stmt)).all())
    recovered = 0
    for row in rows:
        if not _lease_expired(row, now):
            continue
        row.lease_owner = None
        row.lease_expires_at = None
        if row.attempts >= row.max_attempts:
            row.status = "dead_letter"
            row.last_error = "lease_expired_retries_exhausted"
        else:
            row.status = "pending"
            row.available_at = _db_value(db, now)
            row.last_error = "lease_expired_recovered"
        recovered += 1
        await record_calling_audit(
            db,
            tenant_id=row.tenant_id,
            action=f"integration.{kind}.lease_recovered",
            entity_type=f"{kind}_event",
            entity_id=row.id,
            payload={"status": row.status, "attempts": row.attempts},
        )
    if recovered:
        await db.commit()
    return recovered


async def _claim_due(
    db: AsyncSession,
    model: Any,
    *,
    worker_id: str,
    now: datetime,
    limit: int,
    tenant_id: Optional[UUID] = None,
) -> list[Any]:
    stmt = (
        select(model)
        .where(
            model.status == "pending",
            model.available_at <= _db_now(db, now),
        )
        .order_by(model.available_at.asc(), model.created_at.asc())
        .limit(limit)
    )
    if tenant_id is not None:
        stmt = stmt.where(model.tenant_id == tenant_id)
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
    rows = list((await db.scalars(stmt)).all())
    lease_seconds = max(10, settings.AI_CALLING_WORKER_LEASE_SECONDS)
    for row in rows:
        row.status = "processing"
        row.attempts += 1
        row.lease_owner = worker_id
        row.lease_expires_at = _db_value(
            db, now + timedelta(seconds=lease_seconds)
        )
    if rows:
        await db.commit()
    return rows


def _failure_summary(exc: Exception) -> str:
    if isinstance(exc, (EventPermanentError, EventTransientError)):
        return f"{exc.code}: {exc.message}"[:1000]
    return f"{type(exc).__name__}: {exc}"[:1000]


async def _record_retry_or_dead_letter(
    db: AsyncSession,
    row: Any,
    *,
    exc: Exception,
    now: datetime,
    kind: str,
) -> bool:
    row.lease_owner = None
    row.lease_expires_at = None
    row.last_error = _failure_summary(exc)
    permanent = isinstance(exc, EventPermanentError)
    if permanent or row.attempts >= row.max_attempts:
        row.status = "dead_letter"
        dead = True
        action = f"integration.{kind}.dead_lettered"
    else:
        delay = min(300, 2 ** max(0, row.attempts - 1))
        row.status = "pending"
        row.available_at = _db_value(db, now + timedelta(seconds=delay))
        dead = False
        action = f"integration.{kind}.retry_scheduled"
    await record_calling_audit(
        db,
        tenant_id=row.tenant_id,
        action=action,
        entity_type=f"{kind}_event",
        entity_id=row.id,
        payload={
            "event_type": row.event_type,
            "attempts": row.attempts,
            "max_attempts": row.max_attempts,
            "error": row.last_error,
        },
    )
    return dead


async def process_inbox_events(
    db: AsyncSession,
    *,
    worker_id: Optional[str] = None,
    limit: int = 20,
    now: Optional[datetime] = None,
    tenant_id: Optional[UUID] = None,
) -> EventRunRead:
    now = ensure_utc(now) or utcnow()
    worker_id = worker_id or f"inbox-worker-{uuid4().hex[:12]}"
    summary = EventRunRead()
    summary.recovered = await _recover_expired_leases(
        db, CallingInboxEvent, now, "inbox", tenant_id=tenant_id
    )
    events = await _claim_due(
        db,
        CallingInboxEvent,
        worker_id=worker_id,
        now=now,
        limit=limit,
        tenant_id=tenant_id,
    )
    summary.claimed = len(events)
    for event in events:
        handler = INBOX_HANDLERS.get(event.event_type)
        try:
            if handler is None:
                raise EventPermanentError(
                    "unsupported_event_type", f"Unsupported event '{event.event_type}'"
                )
            async with db.begin_nested():
                result = await handler(db, event)
            event.status = "processed"
            event.result = result or {}
            event.last_error = None
            event.processed_at = _db_value(db, now)
            event.lease_owner = None
            event.lease_expires_at = None
            await record_calling_audit(
                db,
                tenant_id=event.tenant_id,
                action="integration.inbox.processed",
                entity_type="inbox_event",
                entity_id=event.id,
                payload={
                    "event_type": event.event_type,
                    "result": result or {},
                    "attempts": event.attempts,
                },
            )
            summary.processed += 1
            if (result or {}).get("skipped"):
                summary.skipped += 1
            await db.commit()
        except Exception as exc:
            dead = await _record_retry_or_dead_letter(
                db, event, exc=exc, now=now, kind="inbox"
            )
            await db.commit()
            if dead:
                summary.dead_lettered += 1
            else:
                summary.retried += 1
            logger.warning(
                "ai_calling.inbox_event_failed event_id=%s event_type=%s error=%s",
                event.id,
                event.event_type,
                _failure_summary(exc),
            )
    return summary


async def dispatch_outbox_events(
    db: AsyncSession,
    *,
    worker_id: Optional[str] = None,
    limit: int = 20,
    now: Optional[datetime] = None,
    tenant_id: Optional[UUID] = None,
) -> EventRunRead:
    now = ensure_utc(now) or utcnow()
    worker_id = worker_id or f"outbox-worker-{uuid4().hex[:12]}"
    summary = EventRunRead()
    summary.recovered = await _recover_expired_leases(
        db, CallingOutboxEvent, now, "outbox", tenant_id=tenant_id
    )
    events = await _claim_due(
        db,
        CallingOutboxEvent,
        worker_id=worker_id,
        now=now,
        limit=limit,
        tenant_id=tenant_id,
    )
    summary.claimed = len(events)
    for event in events:
        handler = OUTBOX_HANDLERS.get(event.event_type)
        try:
            if handler is None:
                raise EventPermanentError(
                    "unsupported_event_type", f"Unsupported event '{event.event_type}'"
                )
            async with db.begin_nested():
                result = await handler(db, event)
            event.status = "dispatched"
            event.result = result or {}
            event.last_error = None
            event.dispatched_at = _db_value(db, now)
            event.lease_owner = None
            event.lease_expires_at = None
            await record_calling_audit(
                db,
                tenant_id=event.tenant_id,
                action="integration.outbox.dispatched",
                entity_type="outbox_event",
                entity_id=event.id,
                payload={
                    "event_type": event.event_type,
                    "result": result or {},
                    "attempts": event.attempts,
                },
            )
            summary.dispatched += 1
            if (result or {}).get("skipped"):
                summary.skipped += 1
            await db.commit()
        except Exception as exc:
            dead = await _record_retry_or_dead_letter(
                db, event, exc=exc, now=now, kind="outbox"
            )
            await db.commit()
            if dead:
                summary.dead_lettered += 1
            else:
                summary.retried += 1
            logger.warning(
                "ai_calling.outbox_event_failed event_id=%s event_type=%s error=%s",
                event.id,
                event.event_type,
                _failure_summary(exc),
            )
    return summary


async def replay_dead_letter_events(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    kind: Optional[str] = None,
) -> DeadLetterReplayRead:
    now = _db_value(db, utcnow())
    inbox_replayed = 0
    outbox_replayed = 0
    if kind in (None, "inbox"):
        result = await db.execute(
            update(CallingInboxEvent)
            .where(
                CallingInboxEvent.tenant_id == tenant_id,
                CallingInboxEvent.status == "dead_letter",
            )
            .values(
                status="pending",
                attempts=0,
                available_at=now,
                lease_owner=None,
                lease_expires_at=None,
                last_error=None,
            )
        )
        inbox_replayed = int(result.rowcount or 0)
    if kind in (None, "outbox"):
        result = await db.execute(
            update(CallingOutboxEvent)
            .where(
                CallingOutboxEvent.tenant_id == tenant_id,
                CallingOutboxEvent.status == "dead_letter",
            )
            .values(
                status="pending",
                attempts=0,
                available_at=now,
                lease_owner=None,
                lease_expires_at=None,
                last_error=None,
            )
        )
        outbox_replayed = int(result.rowcount or 0)
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="integration.dead_letter_replayed",
        entity_type="integration",
        payload={
            "inbox_replayed": inbox_replayed,
            "outbox_replayed": outbox_replayed,
            "kind": kind,
        },
    )
    await db.commit()
    return DeadLetterReplayRead(
        inbox_replayed=inbox_replayed,
        outbox_replayed=outbox_replayed,
    )


def _optional_uuid(value: Any) -> Optional[UUID]:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return UUID(raw)
    except ValueError:
        return None


async def _published_agent_required(
    db: AsyncSession, tenant_id: UUID, agent_id: UUID
) -> CallingAgent:
    agent = await db.scalar(
        select(CallingAgent).where(
            CallingAgent.id == agent_id,
            CallingAgent.tenant_id == tenant_id,
            CallingAgent.is_active.is_(True),
        )
    )
    if agent is None:
        raise ValidationError("Auto-dial agent not found in this workspace")
    if agent.published_version_number is None:
        raise ValidationError("Auto-dial requires an agent with a published version")
    return agent


async def get_crm_integration_settings(
    db: AsyncSession, *, tenant_id: UUID
) -> CrmIntegrationSettingsRead:
    enabled = await crm_integration_enabled(db, tenant_id)
    auto_dial = bool(
        await settings_service.get(
            db, tenant_id=tenant_id, key=CRM_AUTO_DIAL_KEY, default=False
        )
    )
    agent_raw = str(
        await settings_service.get(
            db, tenant_id=tenant_id, key=CRM_AGENT_ID_KEY, default=""
        )
        or ""
    ).strip()
    agent_id = _optional_uuid(agent_raw)
    if agent_id is not None:
        agent = await db.scalar(
            select(CallingAgent).where(
                CallingAgent.id == agent_id,
                CallingAgent.tenant_id == tenant_id,
                CallingAgent.is_active.is_(True),
            )
        )
        if agent is None:
            agent_id = None
    return CrmIntegrationSettingsRead(
        enabled=enabled,
        auto_dial_enabled=auto_dial,
        agent_id=agent_id,
    )


async def update_crm_integration_settings(
    db: AsyncSession,
    user: User,
    payload: CrmIntegrationSettingsUpdate,
    request: Optional[Any] = None,
) -> CrmIntegrationSettingsRead:
    tenant_id = user.tenant_id
    if tenant_id is None:
        raise ValidationError("AI Calling requires a workspace")
    current = await get_crm_integration_settings(db, tenant_id=tenant_id)
    changes = payload.model_dump(exclude_unset=True)
    next_enabled = bool(changes.get("enabled", current.enabled))
    next_auto_dial = bool(changes.get("auto_dial_enabled", current.auto_dial_enabled))
    if "agent_id" in changes:
        next_agent_id = changes["agent_id"]
    else:
        next_agent_id = current.agent_id
    if next_agent_id is not None:
        await _published_agent_required(db, tenant_id, next_agent_id)
    if next_auto_dial and next_agent_id is None:
        raise ValidationError("Select a published agent before enabling auto-dial")

    reason = "AI Calling CRM integration settings updated"
    await settings_service.set(
        db,
        user,
        key="ai_calling.integration.crm.enabled",
        value=next_enabled,
        reason=reason,
        source="ai_calling",
    )
    await settings_service.set(
        db,
        user,
        key=CRM_AUTO_DIAL_KEY,
        value=next_auto_dial,
        reason=reason,
        source="ai_calling",
    )
    await settings_service.set(
        db,
        user,
        key=CRM_AGENT_ID_KEY,
        value=str(next_agent_id) if next_agent_id else "",
        reason=reason,
        source="ai_calling",
    )
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="integration.crm.settings_updated",
        entity_type="integration",
        entity_id=str(tenant_id),
        payload={
            "enabled": next_enabled,
            "auto_dial_enabled": next_auto_dial,
            "agent_id": str(next_agent_id) if next_agent_id else None,
        },
        user=user,
        request=request,
    )
    await db.commit()
    return CrmIntegrationSettingsRead(
        enabled=next_enabled,
        auto_dial_enabled=next_auto_dial,
        agent_id=next_agent_id,
    )


async def _status_counts(db: AsyncSession, model: Any, tenant_id: UUID) -> dict[str, int]:
    counts = {"pending": 0, "processing": 0, "processed": 0, "dispatched": 0, "dead_letter": 0}
    rows = await db.execute(
        select(model.status, func.count()).where(model.tenant_id == tenant_id).group_by(model.status)
    )
    for status, count in rows.all():
        counts[str(status)] = int(count)
    return counts


async def get_crm_integration_health(
    db: AsyncSession, *, tenant_id: UUID
) -> CrmIntegrationHealthRead:
    enabled = await crm_integration_enabled(db, tenant_id)
    auto_dial = bool(
        await settings_service.get(
            db, tenant_id=tenant_id, key=CRM_AUTO_DIAL_KEY, default=False
        )
    )
    agent_id_raw = str(
        await settings_service.get(
            db, tenant_id=tenant_id, key=CRM_AGENT_ID_KEY, default=""
        )
        or ""
    ).strip()
    agent_valid = False
    if agent_id_raw:
        try:
            UUID(agent_id_raw)
            agent_valid = True
        except ValueError:
            agent_valid = False
    inbox_counts = await _status_counts(db, CallingInboxEvent, tenant_id)
    outbox_counts = await _status_counts(db, CallingOutboxEvent, tenant_id)
    link_count = int(
        await db.scalar(
            select(func.count()).select_from(CallingCrmLink).where(
                CallingCrmLink.tenant_id == tenant_id
            )
        )
        or 0
    )
    failures: list[IntegrationFailureRead] = []
    for kind, model in (("inbox", CallingInboxEvent), ("outbox", CallingOutboxEvent)):
        rows = list(
            (
                await db.scalars(
                    select(model)
                    .where(
                        model.tenant_id == tenant_id,
                        (model.status == "dead_letter") | (model.last_error.is_not(None)),
                    )
                    .order_by(model.updated_at.desc())
                    .limit(10)
                )
            ).all()
        )
        failures.extend(
            IntegrationFailureRead(
                kind=kind,
                id=row.id,
                event_type=row.event_type,
                status=row.status,
                attempts=row.attempts,
                max_attempts=row.max_attempts,
                last_error=row.last_error,
                updated_at=row.updated_at,
            )
            for row in rows
        )
    failures.sort(key=lambda item: item.updated_at, reverse=True)
    dead_letters = inbox_counts.get("dead_letter", 0) + outbox_counts.get("dead_letter", 0)
    if not enabled:
        status = "disabled"
    elif auto_dial and not agent_valid:
        status = "misconfigured"
    elif dead_letters > 0:
        status = "degraded"
    else:
        status = "healthy"
    return CrmIntegrationHealthRead(
        enabled=enabled,
        auto_dial_enabled=auto_dial,
        agent_id=agent_id_raw or None,
        status=status,
        inbox_counts=inbox_counts,
        outbox_counts=outbox_counts,
        link_count=link_count,
        recent_failures=failures[:10],
        checked_at=utcnow(),
    )


async def retry_crm_integration_now(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    limit: int = 50,
) -> tuple[EventRunRead, EventRunRead]:
    inbox = await process_inbox_events(db, limit=limit, tenant_id=tenant_id)
    outbox = await dispatch_outbox_events(db, limit=limit, tenant_id=tenant_id)
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="integration.manual_process",
        entity_type="integration",
        payload={
            "inbox_processed": inbox.processed,
            "outbox_dispatched": outbox.dispatched,
        },
    )
    await db.commit()
    return inbox, outbox
