from typing import Any, Optional
from uuid import UUID

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import redact_value
from app.core.correlation import get_correlation_id
from app.modules.ai_calling.models import CallingAuditEvent
from app.modules.identity.models import User


async def record_calling_audit(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    action: str,
    entity_type: str,
    entity_id: Optional[str] = None,
    payload: Optional[dict[str, Any]] = None,
    user: Optional[User] = None,
    request: Optional[Request] = None,
    correlation_id: Optional[str] = None,
) -> CallingAuditEvent:
    event = CallingAuditEvent(
        tenant_id=tenant_id,
        actor_id=user.id if user else None,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        correlation_id=correlation_id
        or get_correlation_id()
        or (
            request.headers.get("x-correlation-id")
            if request is not None and request.headers
            else None
        ),
        payload=redact_value(payload or {}),
        ip_address=(
            request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            or (request.client.host if request.client else None)
        )
        if request
        else None,
        user_agent=request.headers.get("user-agent") if request else None,
    )
    db.add(event)
    await db.flush()
    return event


async def list_calling_audit_events(
    db: AsyncSession, *, tenant_id: UUID, limit: int = 100
) -> list[CallingAuditEvent]:
    stmt = (
        select(CallingAuditEvent)
        .where(CallingAuditEvent.tenant_id == tenant_id)
        .order_by(CallingAuditEvent.created_at.desc())
        .limit(limit)
    )
    return list((await db.scalars(stmt)).all())
