from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlparse, urlunparse
from uuid import UUID

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.modules.ai_calling.call_schemas import (
    CallCreateRequest,
    CallJobRead,
    CallRead,
    CallStateEventRead,
    WebhookResultRead,
)
from app.modules.ai_calling.contact_service import is_suppressed
from app.modules.ai_calling.event_service import emit_call_terminal_event
from app.modules.ai_calling.models import (
    CallingAgent,
    CallingAgentVersion,
    CallingCall,
    CallingCallJob,
    CallingCallStateEvent,
    CallingCampaignRecipient,
    CallingContact,
    CallingProviderConnection,
)
from app.modules.ai_calling.provider_contract import ProviderError
from app.modules.ai_calling.provider_service import (
    build_provider_for_connection,
    get_connection,
    voice_runtime_ready,
)
from app.modules.ai_calling.service import record_calling_audit
from app.modules.crm.models import ConsentRecord, Lead
from app.modules.identity.models import User

ACTIVE_STATES = {"queued", "scheduled", "dispatching", "ringing", "in_progress"}
TERMINAL_STATES = {
    "completed",
    "failed",
    "busy",
    "no_answer",
    "cancelled",
    "expired",
    "opted_out",
    "assessed",
    "assessment_failed",
}
RETRYABLE_STATES = {"failed", "busy", "no_answer", "cancelled", "expired"}
FAILURE_STATES = {"failed", "busy", "no_answer", "expired", "opted_out"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _normalized_phone(value: str) -> str:
    return "".join(character for character in value if character.isdigit())


async def _validate_outbound_consent(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    payload: CallCreateRequest,
) -> None:
    context = payload.context or {}
    crm_lead_id = context.get("crm_lead_id")
    if crm_lead_id:
        try:
            lead_id = UUID(str(crm_lead_id))
        except (ValueError, TypeError) as exc:
            raise ValidationError("CRM lead reference is invalid") from exc
        lead = await db.scalar(
            select(Lead).where(Lead.tenant_id == tenant_id, Lead.id == lead_id)
        )
        if lead is None:
            raise NotFoundError("CRM lead not found")
        if _normalized_phone(lead.phone or "") != _normalized_phone(payload.destination_phone):
            raise ValidationError("Call destination must match the CRM lead phone number")
        consent = await db.scalar(
            select(ConsentRecord)
            .where(
                ConsentRecord.tenant_id == tenant_id,
                ConsentRecord.subject_type == "lead",
                ConsentRecord.subject_id == lead.id,
                ConsentRecord.channel == "voice",
                ConsentRecord.purpose == "marketing",
            )
            .order_by(ConsentRecord.captured_at.desc(), ConsentRecord.created_at.desc())
            .limit(1)
        )
        if (
            consent is None
            or consent.status not in {"opted_in", "consented"}
            or consent.revoked_at is not None
        ):
            raise ConflictError(
                "Current CRM voice-call consent is required",
                code="voice_consent_required",
            )
        return

    contact_id = payload.contact_id
    if contact_id is None:
        raise ConflictError(
            "A consented AI Calling contact is required",
            code="voice_consent_required",
        )
    contact = await db.scalar(
        select(CallingContact).where(
            CallingContact.tenant_id == tenant_id,
            CallingContact.id == contact_id,
            CallingContact.is_active.is_(True),
            CallingContact.status == "active",
        )
    )
    if contact is None:
        raise NotFoundError("AI Calling contact not found")
    if _normalized_phone(contact.phone) != _normalized_phone(payload.destination_phone):
        raise ValidationError("Call destination must match the selected contact phone")
    if (
        contact.consent_status != "consented"
        or contact.consent_at is None
        or not (contact.consent_source or "").strip()
    ):
        raise ConflictError(
            "Recorded automated voice-call consent is required",
            code="voice_consent_required",
        )


def is_terminal(state: str) -> bool:
    return state in TERMINAL_STATES


def is_allowed_transition(current: str, target: str) -> bool:
    if current == target:
        return False
    if current == "completed":
        return target == "processing"
    if current == "processing":
        return target in {"assessed", "assessment_failed"}
    if current in TERMINAL_STATES:
        return False
    if target in {"completed", "failed", "busy", "no_answer", "cancelled", "expired", "opted_out"}:
        return True
    if current == "queued":
        return target in {"scheduled", "dispatching", "ringing", "in_progress"}
    if current == "scheduled":
        return target in {"queued", "dispatching", "ringing", "in_progress"}
    if current == "dispatching":
        return target in {"queued", "ringing", "in_progress"}
    if current == "ringing":
        return target == "in_progress"
    return False


def _apply_call_timestamps(
    call: CallingCall, state: str, now: datetime, payload: dict[str, Any]
) -> None:
    if state in {"dispatching", "ringing", "in_progress"} and call.started_at is None:
        call.started_at = now
    if state == "in_progress" and call.answered_at is None:
        call.answered_at = now
    if state in {"completed", "failed", "busy", "no_answer", "cancelled", "expired", "opted_out"}:
        if call.ended_at is None:
            call.ended_at = now
        raw_duration = payload.get("CallDuration") or payload.get("duration_seconds")
        if raw_duration is not None:
            try:
                call.duration_seconds = max(0, int(raw_duration))
            except (TypeError, ValueError):
                pass
    if state in FAILURE_STATES:
        call.error_code = str(payload.get("error_code") or state)
        call.error_message = payload.get("error_message")


def _build_state_event(
    *,
    tenant_id: UUID,
    call_id: UUID,
    from_state: Optional[str],
    to_state: str,
    reason: str,
    occurred_at: datetime,
    payload: Optional[dict[str, Any]] = None,
    actor_id: Optional[UUID] = None,
    provider_event_key: Optional[str] = None,
    applied: bool = True,
) -> CallingCallStateEvent:
    return CallingCallStateEvent(
        tenant_id=tenant_id,
        call_id=call_id,
        from_state=from_state,
        to_state=to_state,
        reason=reason,
        provider_event_key=provider_event_key,
        applied=applied,
        payload=payload or {},
        actor_id=actor_id,
        occurred_at=occurred_at,
    )


async def transition_call(
    db: AsyncSession,
    call: CallingCall,
    to_state: str,
    *,
    reason: str,
    user: Optional[User] = None,
    actor_id: Optional[UUID] = None,
    payload: Optional[dict[str, Any]] = None,
    provider_event_key: Optional[str] = None,
    occurred_at: Optional[datetime] = None,
) -> CallingCallStateEvent:
    if not is_allowed_transition(call.status, to_state):
        raise ConflictError(
            f"Call cannot transition from '{call.status}' to '{to_state}'",
            code="invalid_call_transition",
        )
    previous = call.status
    now = ensure_utc(occurred_at) or utcnow()
    data = dict(payload or {})
    call.status = to_state
    _apply_call_timestamps(call, to_state, now, data)
    event = _build_state_event(
        tenant_id=call.tenant_id,
        call_id=call.id,
        from_state=previous,
        to_state=to_state,
        reason=reason,
        occurred_at=now,
        payload=data,
        actor_id=user.id if user else actor_id,
        provider_event_key=provider_event_key,
    )
    db.add(event)
    await db.flush()
    await emit_call_terminal_event(db, call)
    return event


def _tenant_id(user: User) -> UUID:
    if user.tenant_id is None:
        raise ForbiddenError("AI Calling requires a workspace")
    return user.tenant_id


async def _agent_or_404(db: AsyncSession, tenant_id: UUID, agent_id: UUID) -> CallingAgent:
    agent = await db.scalar(
        select(CallingAgent).where(
            CallingAgent.id == agent_id,
            CallingAgent.tenant_id == tenant_id,
            CallingAgent.is_active.is_(True),
        )
    )
    if agent is None:
        raise NotFoundError("AI calling agent not found")
    return agent


async def _version_or_404(
    db: AsyncSession, tenant_id: UUID, agent_id: UUID, version_number: int
) -> CallingAgentVersion:
    version = await db.scalar(
        select(CallingAgentVersion).where(
            CallingAgentVersion.tenant_id == tenant_id,
            CallingAgentVersion.agent_id == agent_id,
            CallingAgentVersion.version_number == version_number,
        )
    )
    if version is None:
        raise NotFoundError("AI calling agent version not found")
    return version


async def _call_or_404(db: AsyncSession, tenant_id: UUID, call_id: UUID) -> CallingCall:
    call = await db.scalar(
        select(CallingCall).where(
            CallingCall.id == call_id,
            CallingCall.tenant_id == tenant_id,
            CallingCall.is_active.is_(True),
        )
    )
    if call is None:
        raise NotFoundError("Call not found")
    return call


async def _resolve_connection(
    db: AsyncSession, tenant_id: UUID, provider: Optional[str]
) -> CallingProviderConnection:
    if provider:
        connection = await get_connection(db, tenant_id, provider, active_only=True)
        if connection is None:
            exists = await get_connection(db, tenant_id, provider)
            if exists is not None:
                raise ValidationError(
                    f"Provider '{provider}' connection is not active; validate it first"
                )
            raise ValidationError(f"Provider '{provider}' is not configured")
        return connection
    connections = list(
        (
            await db.scalars(
                select(CallingProviderConnection).where(
                    CallingProviderConnection.tenant_id == tenant_id,
                    CallingProviderConnection.is_active.is_(True),
                    CallingProviderConnection.status == "active",
                )
            )
        ).all()
    )
    if not connections:
        raise ValidationError(
            "Configure and validate a telephony provider before dispatching calls"
        )
    if len(connections) > 1:
        raise ValidationError("provider is required when multiple providers are active")
    return connections[0]


def _job_for_call(db_result: Optional[CallingCallJob]) -> Optional[CallJobRead]:
    return CallJobRead.model_validate(db_result) if db_result is not None else None


async def _create_call_record(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: Optional[UUID],
    agent: CallingAgent,
    version_number: int,
    connection: CallingProviderConnection,
    to_number: str,
    from_number: Optional[str],
    context: dict[str, Any],
    idempotency_key: Optional[str],
    scheduled_at: Optional[datetime],
    attempt_number: int = 1,
    retry_of_call_id: Optional[UUID] = None,
    user: Optional[User] = None,
    request: Optional[Request] = None,
) -> CallingCall:
    now = utcnow()
    scheduled = ensure_utc(scheduled_at)
    initial_status = "scheduled" if scheduled is not None and scheduled > now else "queued"
    call = CallingCall(
        tenant_id=tenant_id,
        created_by_id=actor_id,
        agent_id=agent.id,
        agent_version_number=version_number,
        provider_connection_id=connection.id,
        provider=connection.provider,
        provider_call_id=None,
        direction="outbound",
        from_number=from_number or (connection.config or {}).get("from_number"),
        to_number=to_number,
        status=initial_status,
        attempt_number=attempt_number,
        retry_of_call_id=retry_of_call_id,
        idempotency_key=idempotency_key,
        scheduled_at=scheduled,
        context=context,
        provider_payload={},
    )
    db.add(call)
    await db.flush()
    job = CallingCallJob(
        tenant_id=tenant_id,
        created_by_id=actor_id,
        call_id=call.id,
        job_type="dispatch_call",
        provider=connection.provider,
        status=initial_status,
        attempts=0,
        max_attempts=3,
        scheduled_at=scheduled or now,
        payload={"source": "api"},
    )
    db.add(job)
    db.add(
        _build_state_event(
            tenant_id=tenant_id,
            call_id=call.id,
            from_state=None,
            to_state=initial_status,
            reason="call_created",
            occurred_at=now,
            payload={
                "provider": connection.provider,
                "agent_id": str(agent.id),
                "agent_version_number": version_number,
                "retry": retry_of_call_id is not None,
            },
            actor_id=actor_id,
        )
    )
    await db.flush()
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="call.created",
        entity_type="call",
        entity_id=call.id,
        payload={
            "provider": connection.provider,
            "agent_id": str(agent.id),
            "agent_version_number": version_number,
            "destination_last4": to_number[-4:],
            "status": initial_status,
            "attempt_number": attempt_number,
            "retry_of_call_id": str(retry_of_call_id) if retry_of_call_id else None,
        },
        user=user,
        request=request,
    )
    return call


async def create_call(
    db: AsyncSession,
    user: User,
    payload: CallCreateRequest,
    request: Optional[Request] = None,
) -> CallRead:
    tenant_id = _tenant_id(user)
    return await create_call_for_tenant(
        db,
        tenant_id=tenant_id,
        payload=payload,
        actor_id=user.id,
        user=user,
        request=request,
        commit=True,
    )


async def create_call_for_tenant(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    payload: CallCreateRequest,
    actor_id: Optional[UUID] = None,
    user: Optional[User] = None,
    request: Optional[Request] = None,
    commit: bool = True,
) -> CallRead:
    if payload.idempotency_key:
        existing = await db.scalar(
            select(CallingCall).where(
                CallingCall.tenant_id == tenant_id,
                CallingCall.idempotency_key == payload.idempotency_key,
                CallingCall.is_active.is_(True),
            )
        )
        if existing is not None:
            return CallRead.model_validate(existing)
    agent = await _agent_or_404(db, tenant_id, payload.agent_id)
    version_number = payload.version_number or agent.published_version_number
    if version_number is None:
        raise ValidationError("Agent must be published before calls can be dispatched")
    version = await _version_or_404(db, tenant_id, agent.id, version_number)
    if version.status != "published":
        raise ValidationError("Calls can only use a published agent version")
    if await is_suppressed(db, tenant_id, payload.destination_phone):
        raise ConflictError(
            "Destination phone is suppressed", code="phone_suppressed"
        )
    await _validate_outbound_consent(db, tenant_id=tenant_id, payload=payload)
    connection = await _resolve_connection(db, tenant_id, payload.provider)
    if connection.provider != "sandbox" and not await voice_runtime_ready(db, tenant_id):
        raise ConflictError(
            "Live calling requires operator enablement, privacy approval, and server-side voice credentials",
            code="live_calling_disabled",
        )
    if connection.provider == "twilio" and not str(
        (version.config or {}).get("identity_disclosure") or ""
    ).strip():
        raise ValidationError(
            "A published agent identity_disclosure is required for Twilio voice calls"
        )
    context = dict(payload.context or {})
    if payload.contact_id is not None:
        context["contact_id"] = str(payload.contact_id)
    call = await _create_call_record(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        user=user,
        agent=agent,
        version_number=version.version_number,
        connection=connection,
        to_number=payload.destination_phone,
        from_number=payload.from_number,
        context=context,
        idempotency_key=payload.idempotency_key,
        scheduled_at=payload.scheduled_at,
        request=request,
    )
    if commit:
        await db.commit()
        await db.refresh(call)
    else:
        await db.flush()
        await db.refresh(call)
    return CallRead.model_validate(call)

async def list_calls(
    db: AsyncSession,
    user: User,
    *,
    status: Optional[str] = None,
    agent_id: Optional[UUID] = None,
    provider: Optional[str] = None,
    limit: int = 200,
) -> list[CallRead]:
    tenant_id = _tenant_id(user)
    stmt = select(CallingCall).where(
        CallingCall.tenant_id == tenant_id,
        CallingCall.is_active.is_(True),
    )
    if status:
        stmt = stmt.where(CallingCall.status == status)
    if agent_id:
        stmt = stmt.where(CallingCall.agent_id == agent_id)
    if provider:
        stmt = stmt.where(CallingCall.provider == provider)
    stmt = stmt.order_by(CallingCall.created_at.desc()).limit(limit)
    return [CallRead.model_validate(row) for row in (await db.scalars(stmt)).all()]


async def get_call(db: AsyncSession, user: User, call_id: UUID) -> CallRead:
    tenant_id = _tenant_id(user)
    return CallRead.model_validate(await _call_or_404(db, tenant_id, call_id))


async def get_call_job(
    db: AsyncSession, user: User, call_id: UUID
) -> Optional[CallJobRead]:
    tenant_id = _tenant_id(user)
    await _call_or_404(db, tenant_id, call_id)
    job = await db.scalar(
        select(CallingCallJob).where(
            CallingCallJob.tenant_id == tenant_id,
            CallingCallJob.call_id == call_id,
            CallingCallJob.is_active.is_(True),
        )
    )
    return _job_for_call(job)


async def list_call_events(
    db: AsyncSession, user: User, call_id: UUID
) -> list[CallStateEventRead]:
    tenant_id = _tenant_id(user)
    await _call_or_404(db, tenant_id, call_id)
    events = list(
        (
            await db.scalars(
                select(CallingCallStateEvent)
                .where(
                    CallingCallStateEvent.tenant_id == tenant_id,
                    CallingCallStateEvent.call_id == call_id,
                )
                .order_by(CallingCallStateEvent.created_at.asc())
            )
        ).all()
    )
    return [CallStateEventRead.model_validate(event) for event in events]


async def cancel_call(
    db: AsyncSession,
    user: User,
    call_id: UUID,
    reason: str,
    request: Optional[Request] = None,
) -> CallRead:
    tenant_id = _tenant_id(user)
    call = await _call_or_404(db, tenant_id, call_id)
    if is_terminal(call.status):
        raise ConflictError("Call is already in a terminal state")
    job = await db.scalar(
        select(CallingCallJob).where(
            CallingCallJob.tenant_id == tenant_id,
            CallingCallJob.call_id == call.id,
            CallingCallJob.is_active.is_(True),
        )
    )
    final_status = "cancelled"
    if call.provider_call_id and call.status not in {"queued", "scheduled"}:
        if call.provider_connection_id is None:
            raise ValidationError("Call has no provider connection to cancel")
        connection = await db.get(CallingProviderConnection, call.provider_connection_id)
        if connection is None or connection.tenant_id != tenant_id or not connection.is_active:
            raise ValidationError("Provider connection for this call is unavailable")
        adapter = build_provider_for_connection(connection)
        try:
            result = await adapter.terminate_call(call.provider_call_id)
        except ProviderError as exc:
            raise ConflictError(exc.message, code=exc.code) from exc
        final_status = result.status if result.status in TERMINAL_STATES else "cancelled"
    if job is not None and job.status in {"queued", "scheduled", "leased"}:
        job.status = "cancelled"
        job.lease_owner = None
        job.lease_expires_at = None
    await transition_call(
        db,
        call,
        final_status,
        reason="cancelled_by_user",
        user=user,
        payload={"reason": reason},
    )
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="call.cancelled",
        entity_type="call",
        entity_id=call.id,
        payload={"reason": reason, "final_status": final_status},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(call)
    return CallRead.model_validate(call)


async def retry_call(
    db: AsyncSession,
    user: User,
    call_id: UUID,
    request: Optional[Request] = None,
) -> CallRead:
    tenant_id = _tenant_id(user)
    original = await _call_or_404(db, tenant_id, call_id)
    if original.status not in RETRYABLE_STATES:
        raise ConflictError(
            f"Call in status '{original.status}' cannot be retried",
            code="call_not_retryable",
        )
    agent = await _agent_or_404(db, tenant_id, original.agent_id)
    version = await _version_or_404(
        db, tenant_id, agent.id, original.agent_version_number
    )
    connection = await get_connection(db, tenant_id, original.provider, active_only=True)
    if connection is None:
        raise ValidationError(
            f"Provider '{original.provider}' connection is not active; validate it first"
        )
    call = await _create_call_record(
        db,
        tenant_id=tenant_id,
        actor_id=user.id,
        user=user,
        agent=agent,
        version_number=version.version_number,
        connection=connection,
        to_number=original.to_number,
        from_number=original.from_number,
        context=original.context or {},
        idempotency_key=None,
        scheduled_at=None,
        attempt_number=original.attempt_number + 1,
        retry_of_call_id=original.id,
        request=request,
    )
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="call.retried",
        entity_type="call",
        entity_id=call.id,
        payload={
            "retry_of_call_id": str(original.id),
            "attempt_number": call.attempt_number,
        },
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(call)
    return CallRead.model_validate(call)


async def sync_campaign_recipient(db: AsyncSession, call: CallingCall) -> None:
    recipient = await db.scalar(
        select(CallingCampaignRecipient).where(
            CallingCampaignRecipient.tenant_id == call.tenant_id,
            CallingCampaignRecipient.call_id == call.id,
            CallingCampaignRecipient.is_active.is_(True),
        )
    )
    if recipient is None:
        return
    if call.status in {"dispatching", "ringing", "in_progress"}:
        recipient.status = "calling"
        recipient.error_code = None
        recipient.error_message = None
    elif call.status == "completed":
        recipient.status = "completed"
        recipient.error_code = None
        recipient.error_message = None
    elif call.status in TERMINAL_STATES:
        recipient.status = "failed"
        recipient.error_code = call.error_code or call.status
        recipient.error_message = call.error_message


async def process_provider_webhook(
    db: AsyncSession,
    *,
    provider: str,
    connection_id: UUID,
    body: bytes,
    headers: Mapping[str, str],
    url: str,
    form: Optional[Mapping[str, str]] = None,
) -> WebhookResultRead:
    connection = await db.scalar(
        select(CallingProviderConnection).where(
            CallingProviderConnection.id == connection_id,
            CallingProviderConnection.provider == provider,
            CallingProviderConnection.is_active.is_(True),
        )
    )
    if connection is None or connection.tenant_id is None:
        raise NotFoundError("Provider connection not found")
    adapter = build_provider_for_connection(connection)
    webhook_base = str((connection.config or {}).get("webhook_base_url") or "").strip()
    if webhook_base:
        parsed_url = urlparse(url)
        parsed_base = urlparse(webhook_base)
        url = urlunparse(
            (
                parsed_base.scheme,
                parsed_base.netloc,
                parsed_url.path,
                parsed_url.params,
                parsed_url.query,
                parsed_url.fragment,
            )
        )
    try:
        event = adapter.parse_webhook(
            body=body, headers=headers, url=url, form=form
        )
    except ProviderError as exc:
        if exc.code == "webhook_signature_invalid":
            raise ForbiddenError(exc.message, code=exc.code) from exc
        raise ValidationError(exc.message, code=exc.code) from exc
    tenant_id = connection.tenant_id
    call = await db.scalar(
        select(CallingCall).where(
            CallingCall.tenant_id == tenant_id,
            CallingCall.provider_call_id == event.provider_call_id,
            CallingCall.provider == provider,
            CallingCall.is_active.is_(True),
        )
    )
    if call is None:
        raise NotFoundError("Call not found for provider callback")
    existing = await db.scalar(
        select(CallingCallStateEvent).where(
            CallingCallStateEvent.tenant_id == tenant_id,
            CallingCallStateEvent.provider_event_key == event.event_key,
        )
    )
    if existing is not None:
        return WebhookResultRead(
            duplicate=True,
            applied=False,
            call_id=call.id,
            provider_call_id=call.provider_call_id,
            status=call.status,
            ignored_reason="duplicate_event",
        )
    previous = call.status
    target = event.status
    applied = is_allowed_transition(previous, target)
    occurred_at = ensure_utc(event.occurred_at) or utcnow()
    event_payload: dict[str, Any] = {
        "provider": provider,
        "requested_status": target,
        "raw": event.raw,
    }
    if applied:
        call.status = target
        _apply_call_timestamps(call, target, occurred_at, event.raw)
        if target in TERMINAL_STATES:
            job = await db.scalar(
                select(CallingCallJob).where(
                    CallingCallJob.tenant_id == tenant_id,
                    CallingCallJob.call_id == call.id,
                    CallingCallJob.is_active.is_(True),
                )
            )
            if job is not None and job.status in {"queued", "scheduled", "leased"}:
                job.status = "completed"
                job.lease_owner = None
                job.lease_expires_at = None
        await sync_campaign_recipient(db, call)
        await emit_call_terminal_event(db, call)
    state_event = _build_state_event(
        tenant_id=tenant_id,
        call_id=call.id,
        from_state=previous,
        to_state=target if applied else previous,
        reason="provider_webhook",
        occurred_at=occurred_at,
        payload=event_payload,
        provider_event_key=event.event_key,
        applied=applied,
    )
    db.add(state_event)
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="call.provider_event",
        entity_type="call",
        entity_id=call.id,
        payload={
            "provider": provider,
            "provider_event_key": event.event_key,
            "from_state": previous,
            "requested_status": target,
            "applied": applied,
        },
    )
    await db.commit()
    return WebhookResultRead(
        duplicate=False,
        applied=applied,
        call_id=call.id,
        provider_call_id=call.provider_call_id,
        status=call.status,
        ignored_reason=None if applied else "out_of_order_or_terminal",
    )
