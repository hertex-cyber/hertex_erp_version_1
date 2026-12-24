import logging
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import urlencode, urlparse
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ConflictError, ValidationError
from app.modules.ai_calling.call_schemas import WorkerRunRead
from app.modules.ai_calling.call_service import (
    TERMINAL_STATES,
    ensure_utc,
    is_allowed_transition,
    sync_campaign_recipient,
    transition_call,
    utcnow,
)
from app.modules.ai_calling.models import (
    CallingCall,
    CallingCallJob,
    CallingProviderConnection,
)
from app.modules.ai_calling.provider_contract import ProviderCallRequest, ProviderError
from app.modules.ai_calling.provider_service import (
    _validate_twilio_urls,
    build_provider_for_connection,
    voice_runtime_ready,
)
from app.modules.ai_calling.service import record_calling_audit

logger = logging.getLogger("hertex.ai_calling.worker")


def _db_now(db: AsyncSession, now: datetime) -> datetime:
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "sqlite":
        return now.replace(tzinfo=None)
    return now


def _lease_expired(job: CallingCallJob, now: datetime) -> bool:
    expires = ensure_utc(job.lease_expires_at)
    return expires is not None and expires <= now


async def recover_expired_leases(db: AsyncSession, now: Optional[datetime] = None) -> int:
    now = now or utcnow()
    jobs = list(
        (
            await db.scalars(
                select(CallingCallJob).where(
                    CallingCallJob.is_active.is_(True),
                    CallingCallJob.status == "leased",
                )
            )
        ).all()
    )
    recovered = 0
    for job in jobs:
        if not _lease_expired(job, now):
            continue
        call = await db.get(CallingCall, job.call_id)
        job.lease_owner = None
        job.lease_expires_at = None
        if call is not None and call.provider_call_id:
            job.status = "completed"
            job.last_error = "lease_expired_after_provider_dispatch"
        elif job.attempts >= job.max_attempts:
            job.status = "dead_letter"
            job.last_error = "lease_expired_retries_exhausted"
            if call is not None and call.status not in TERMINAL_STATES:
                try:
                    await transition_call(
                        db,
                        call,
                        "failed",
                        reason="worker_lease_expired",
                        payload={
                            "error_code": "worker_lease_expired",
                            "error_message": job.last_error,
                        },
                        occurred_at=now,
                    )
                except ConflictError:
                    pass
        else:
            job.status = "queued"
            job.scheduled_at = now
            job.last_error = "lease_expired_recovered"
        recovered += 1
    if recovered:
        await db.commit()
    return recovered


async def _dead_letter(
    db: AsyncSession,
    job: CallingCallJob,
    call: Optional[CallingCall],
    *,
    error_code: str,
    error_message: str,
) -> None:
    job.status = "dead_letter"
    job.lease_owner = None
    job.lease_expires_at = None
    job.last_error = f"{error_code}: {error_message}"[:1000]
    if call is not None and call.status not in TERMINAL_STATES:
        call.error_code = error_code
        call.error_message = error_message[:1000]
        try:
            await transition_call(
                db,
                call,
                "failed",
                reason="dispatch_dead_letter",
                payload={"error_code": error_code, "error_message": error_message},
            )
        except ConflictError:
            pass
    if call is not None:
        await record_calling_audit(
            db,
            tenant_id=call.tenant_id,
            action="call.dispatch_dead_lettered",
            entity_type="call",
            entity_id=call.id,
            payload={"error_code": error_code, "attempts": job.attempts},
        )
    await db.commit()


def _callback_url(connection: CallingProviderConnection) -> str:
    base = str((connection.config or {}).get("webhook_base_url") or "").strip()
    if not base:
        base = settings.AI_CALLING_PUBLIC_BASE_URL
    prefix = settings.API_V1_STR.rstrip("/")
    return (
        f"{base.rstrip('/')}{prefix}/ai-calling/webhooks/{connection.provider}"
        f"?connection_id={connection.id}"
    )


def _voice_url(connection: CallingProviderConnection, call: CallingCall) -> str:
    config = connection.config or {}
    _validate_twilio_urls(config)
    base = str(config.get("webhook_base_url") or "").strip()
    parsed = urlparse(base)
    if not parsed.hostname or parsed.scheme != "https":
        raise ValidationError("Twilio requires a public HTTPS voice webhook URL")
    query = urlencode({"connection_id": str(connection.id), "call_id": str(call.id)})
    return (
        f"{parsed.scheme}://{parsed.netloc}{settings.API_V1_STR.rstrip('/')}"
        f"/ai-calling/voice/outbound?{query}"
    )


async def _dispatch_job(
    db: AsyncSession, job: CallingCallJob, now: datetime
) -> str:
    call = await db.get(CallingCall, job.call_id)
    if call is None or not call.is_active:
        job.status = "dead_letter"
        job.last_error = "call_not_found"
        job.lease_owner = None
        job.lease_expires_at = None
        await db.commit()
        return "dead_letter"
    if call.provider_call_id:
        job.status = "completed"
        job.lease_owner = None
        job.lease_expires_at = None
        await db.commit()
        return "completed"
    connection = (
        await db.get(CallingProviderConnection, call.provider_connection_id)
        if call.provider_connection_id
        else None
    )
    if (
        connection is None
        or not connection.is_active
        or connection.tenant_id != call.tenant_id
        or connection.status != "active"
    ):
        await _dead_letter(
            db,
            job,
            call,
            error_code="provider_connection_unavailable",
            error_message="The call's provider connection is not active",
        )
        return "dead_letter"
    if connection.provider != "sandbox" and not await voice_runtime_ready(db, call.tenant_id):
        job.status = "queued"
        job.attempts = max(0, job.attempts - 1)
        job.scheduled_at = now + timedelta(minutes=1)
        job.lease_owner = None
        job.lease_expires_at = None
        job.last_error = "live_calling_blocked_by_deployment_gate"
        await db.commit()
        return "held"
    try:
        adapter = build_provider_for_connection(connection)
    except ValidationError as exc:
        await _dead_letter(
            db,
            job,
            call,
            error_code=exc.code,
            error_message=exc.detail,
        )
        return "dead_letter"
    try:
        voice_url = _voice_url(connection, call) if connection.provider == "twilio" else None
    except ValidationError as exc:
        await _dead_letter(
            db,
            job,
            call,
            error_code=exc.code,
            error_message=exc.detail,
        )
        return "dead_letter"
    if call.status in {"queued", "scheduled"}:
        await transition_call(
            db,
            call,
            "dispatching",
            reason="worker_dispatch_started",
            payload={"attempt": job.attempts, "provider": connection.provider},
            occurred_at=now,
        )
        await db.commit()
    request = ProviderCallRequest(
        call_id=str(call.id),
        to_number=call.to_number,
        from_number=call.from_number or (connection.config or {}).get("from_number"),
        reference=f"calling:{call.id}",
        callback_url=_callback_url(connection),
        timeout_seconds=int((call.context or {}).get("timeout_seconds") or 180),
        metadata={
            "tenant_id": str(call.tenant_id),
            "agent_id": str(call.agent_id),
            "agent_version_number": call.agent_version_number,
            **({"voice_url": voice_url} if voice_url else {}),
        },
    )
    try:
        result = await adapter.initiate_call(request)
    except ProviderError as exc:
        if exc.transient and job.attempts < job.max_attempts:
            job.status = "queued"
            job.lease_owner = None
            job.lease_expires_at = None
            job.last_error = f"{exc.code}: {exc.message}"[:1000]
            delay = min(60, 2 ** max(0, job.attempts - 1))
            job.scheduled_at = now + timedelta(seconds=delay)
            if call.status == "dispatching":
                await transition_call(
                    db,
                    call,
                    "queued",
                    reason="dispatch_retry_scheduled",
                    payload={
                        "attempt": job.attempts,
                        "next_delay_seconds": delay,
                        "error_code": exc.code,
                    },
                    occurred_at=now,
                )
            await record_calling_audit(
                db,
                tenant_id=call.tenant_id,
                action="call.dispatch_retry_scheduled",
                entity_type="call",
                entity_id=call.id,
                payload={
                    "error_code": exc.code,
                    "attempt": job.attempts,
                    "max_attempts": job.max_attempts,
                    "next_delay_seconds": delay,
                },
            )
            await db.commit()
            return "retried"
        await _dead_letter(
            db,
            job,
            call,
            error_code=exc.code,
            error_message=exc.message,
        )
        return "dead_letter"
    call.provider_call_id = result.provider_call_id
    call.provider_payload = result.raw or {}
    target = "dispatching" if result.status == "queued" else result.status
    if target != call.status and is_allowed_transition(call.status, target):
        await transition_call(
            db,
            call,
            target,
            reason="provider_dispatch_succeeded",
            payload={"provider_call_id": result.provider_call_id},
            occurred_at=utcnow(),
        )
    job.status = "completed"
    job.lease_owner = None
    job.lease_expires_at = None
    job.last_error = None
    await sync_campaign_recipient(db, call)
    await record_calling_audit(
        db,
        tenant_id=call.tenant_id,
        action="call.dispatched",
        entity_type="call",
        entity_id=call.id,
        payload={
            "provider": connection.provider,
            "provider_call_id": result.provider_call_id,
            "attempt": job.attempts,
            "status": call.status,
        },
    )
    await db.commit()
    return "dispatched"


async def dispatch_due_jobs(
    db: AsyncSession,
    *,
    worker_id: Optional[str] = None,
    limit: int = 20,
    now: Optional[datetime] = None,
) -> WorkerRunRead:
    now = now or utcnow()
    worker_id = worker_id or f"worker-{uuid4().hex[:12]}"
    recovered = await recover_expired_leases(db, now)
    tenant_filter = _db_now(db, now)
    stmt = (
        select(CallingCallJob)
        .where(
            CallingCallJob.is_active.is_(True),
            CallingCallJob.status.in_(("queued", "scheduled")),
            CallingCallJob.scheduled_at <= tenant_filter,
        )
        .order_by(CallingCallJob.scheduled_at.asc(), CallingCallJob.created_at.asc())
        .limit(limit)
    )
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
    jobs = list((await db.scalars(stmt)).all())
    lease_seconds = max(10, settings.AI_CALLING_WORKER_LEASE_SECONDS)
    for job in jobs:
        job.status = "leased"
        job.attempts += 1
        job.lease_owner = worker_id
        job.lease_expires_at = now + timedelta(seconds=lease_seconds)
    if jobs:
        await db.commit()
    summary = WorkerRunRead(recovered=recovered, claimed=len(jobs))
    for job in jobs:
        outcome = await _dispatch_job(db, job, now)
        if outcome == "dispatched":
            summary.dispatched += 1
        elif outcome == "held":
            summary.held += 1
        elif outcome == "retried":
            summary.retried += 1
        elif outcome == "dead_letter":
            summary.dead_lettered += 1
    return summary
