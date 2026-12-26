from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish
from app.modules.hr.models import HrOutboxEvent
from app.modules.identity.models import User

IDEMPOTENCY_EVENT_PREFIX = "idempotency:"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def enqueue_event(
    db: AsyncSession,
    user: User,
    event_name: str,
    aggregate_type: str,
    aggregate_id: UUID,
    payload: dict[str, Any],
    *,
    idempotency_key: str | None = None,
    correlation_id: str | None = None,
    immediate: bool = False,
) -> HrOutboxEvent:
    key = idempotency_key or f"{event_name}:{aggregate_id}:{uuid4().hex}"
    existing = await db.scalar(
        select(HrOutboxEvent).where(
            HrOutboxEvent.tenant_id == user.tenant_id,
            HrOutboxEvent.event_name == event_name,
            HrOutboxEvent.idempotency_key == key,
        )
    )
    if existing is not None:
        return existing
    body = dict(payload)
    body.setdefault("tenant_id", str(user.tenant_id) if user.tenant_id else None)
    if correlation_id:
        body.setdefault("correlation_id", correlation_id)
    event = HrOutboxEvent(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        event_name=event_name,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        idempotency_key=key,
        payload=jsonable_encoder(body),
        status="published" if immediate else "pending",
        attempts=0,
        next_attempt_at=utcnow(),
        published_at=utcnow() if immediate else None,
    )
    db.add(event)
    await db.flush()
    return event


async def dispatch_outbox(
    db: AsyncSession, limit: int = 50, tenant_id: UUID | None = None
) -> dict[str, int]:
    stmt = (
        select(HrOutboxEvent)
        .where(
            HrOutboxEvent.status.in_(("pending", "failed")),
            HrOutboxEvent.next_attempt_at.is_(None)
            | (HrOutboxEvent.next_attempt_at <= utcnow()),
            HrOutboxEvent.event_name.not_like(f"{IDEMPOTENCY_EVENT_PREFIX}%"),
        )
        .order_by(HrOutboxEvent.created_at)
        .limit(limit)
    )
    if tenant_id is not None:
        stmt = stmt.where(HrOutboxEvent.tenant_id == tenant_id)
    events = list((await db.scalars(stmt)).all())
    result = {"published": 0, "failed": 0, "dead_letter": 0}
    for event in events:
        event.attempts += 1
        try:
            if event.event_name == "recruitment.notification.requested":
                await _deliver_recruitment_notification(db, event)
            await publish(event.event_name, event.payload)
            event.status = "published"
            event.published_at = utcnow()
            event.last_error = None
            result["published"] += 1
        except Exception as exc:
            event.last_error = str(exc)[:1000]
            if event.attempts >= 5:
                event.status = "dead_letter"
                result["dead_letter"] += 1
            else:
                event.status = "failed"
                event.next_attempt_at = utcnow() + timedelta(seconds=2**event.attempts)
                result["failed"] += 1
    await db.flush()
    return result


async def _deliver_recruitment_notification(db: AsyncSession, event: HrOutboxEvent) -> None:
    from app.modules.hr.models import RecruitmentActivity
    from app.modules.integrations.service import send_message

    payload = event.payload or {}
    activity_id = payload.get("activity_id") or str(event.aggregate_id)
    activity = await db.get(RecruitmentActivity, UUID(activity_id))
    if activity is None:
        return
    try:
        message = await send_message(
            db,
            tenant_id=event.tenant_id,
            channel=str(payload.get("channel", "email")).lower(),
            to=str(payload.get("to", "")),
            body=str(payload.get("body", "")),
            template=payload.get("template"),
            module="hr",
            related_id=activity.id,
            payload={"activity_id": str(activity.id), "purpose": payload.get("purpose", "hr")},
        )
    except Exception as exc:
        activity.status = "failed"
        raise exc
    activity.message_id = message.id
    activity.status = "sent" if message.status in ("sent", "queued") else message.status
    if activity.status == "sent":
        activity.sent_at = utcnow()
    await db.flush()


async def idempotency_lookup(
    db: AsyncSession, user: User, scope: str, key: str
) -> dict[str, Any] | None:
    stmt = select(HrOutboxEvent).where(
        HrOutboxEvent.event_name == f"{IDEMPOTENCY_EVENT_PREFIX}{scope}",
        HrOutboxEvent.idempotency_key == key,
    )
    if user.tenant_id and not user.is_superuser:
        stmt = stmt.where(HrOutboxEvent.tenant_id == user.tenant_id)
    event = await db.scalar(stmt)
    if event is None:
        return None
    payload = event.payload or {}
    return {"response": payload.get("response"), "status_code": payload.get("status_code", 200)}


async def idempotency_store(
    db: AsyncSession,
    user: User,
    scope: str,
    key: str,
    response: Any,
    status_code: int = 200,
) -> None:
    aggregate_id = user.id or uuid4()
    event = HrOutboxEvent(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        event_name=f"{IDEMPOTENCY_EVENT_PREFIX}{scope}",
        aggregate_type="Idempotency",
        aggregate_id=aggregate_id,
        idempotency_key=key,
        payload=jsonable_encoder({"response": response, "status_code": status_code}),
        status="published",
        attempts=0,
        next_attempt_at=utcnow(),
        published_at=utcnow(),
    )
    db.add(event)
    await db.flush()
