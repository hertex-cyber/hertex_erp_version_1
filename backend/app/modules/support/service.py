from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.correlation import get_correlation_id
from app.core.events import publish
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.modules.identity.models import User
from app.modules.projects import models as pm
from app.modules.projects.services import enqueue_event, record_activity, sequence_number, utcnow
from app.modules.sales.models import Customer
from app.modules.support.models import (
    SupportAttachment,
    SupportCsat,
    SupportQueue,
    SupportQueueMember,
    SupportSlaPolicy,
    SupportTicketEvent,
    Ticket,
    TicketMessage,
)

PROJECT_WORK_TAGS = ("needs_project_work", "#needs_project_work", "[needs_project_work]")
DEFAULT_CALENDAR = {
    "workdays": [0, 1, 2, 3, 4],
    "start": "09:00",
    "end": "17:00",
    "timezone": "UTC",
    "holidays": [],
}
DEFAULT_REOPEN_WINDOW_HOURS = 168
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
BLOCKED_ATTACHMENT_EXTENSIONS = {
    ".exe", ".bat", ".cmd", ".com", ".dll", ".js", ".mjs", ".ps1", ".sh", ".scr", ".msi",
}
ALLOWED_ATTACHMENT_CONTENT_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/webp",
    "text/plain",
    "text/csv",
    "application/zip",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
RESOLVED_STATUSES = {"resolved", "closed"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _normalize_phone(value: str | None) -> str:
    digits = re.sub(r"\D", "", value or "")
    return digits[-10:] if len(digits) > 10 else digits


def _parse_hhmm(value: Any, fallback: str) -> tuple[int, int]:
    raw = str(value or fallback)
    try:
        hour, minute = raw.split(":", 1)
        hour_i, minute_i = int(hour), int(minute)
        if not (0 <= hour_i <= 23 and 0 <= minute_i <= 59):
            raise ValueError
        return hour_i, minute_i
    except (ValueError, AttributeError):
        raise ValidationError(f"Invalid business calendar time '{raw}'") from None


def _calendar_parts(calendar: dict[str, Any] | None) -> tuple[
    ZoneInfo, set[int], tuple[int, int], tuple[int, int], set[str]
]:
    config = {**DEFAULT_CALENDAR, **(calendar or {})}
    tz_name = str(config.get("timezone") or "UTC")
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        raise ValidationError(f"Invalid timezone '{tz_name}'") from None
    workdays = {int(day) for day in (config.get("workdays") or []) if 0 <= int(day) <= 6}
    start = _parse_hhmm(config.get("start"), "09:00")
    end = _parse_hhmm(config.get("end"), "17:00")
    if end <= start:
        raise ValidationError("Business calendar end time must be after start time")
    holidays = {str(day) for day in (config.get("holidays") or [])}
    return tz, workdays, start, end, holidays


def add_business_minutes(
    start: datetime,
    minutes: int,
    *,
    calendar: dict[str, Any] | None = None,
    business_hours_only: bool = False,
) -> datetime:
    start_utc = _as_utc(start)
    if minutes <= 0:
        return start_utc
    if not business_hours_only:
        return start_utc + timedelta(minutes=minutes)
    tz, workdays, start_time, end_time, holidays = _calendar_parts(calendar)
    if not workdays:
        return start_utc + timedelta(minutes=minutes)

    cursor = start_utc.astimezone(tz)
    remaining = float(minutes)
    guard = 0
    while remaining > 0:
        guard += 1
        if guard > 3660:
            break
        local_date = cursor.date()
        day_start = cursor.replace(
            hour=start_time[0], minute=start_time[1], second=0, microsecond=0
        )
        day_end = cursor.replace(hour=end_time[0], minute=end_time[1], second=0, microsecond=0)
        eligible_day = cursor.weekday() in workdays and local_date.isoformat() not in holidays
        if not eligible_day:
            next_day = local_date + timedelta(days=1)
            cursor = datetime(
                next_day.year, next_day.month, next_day.day,
                start_time[0], start_time[1], tzinfo=tz,
            )
            continue
        if cursor < day_start:
            cursor = day_start
            continue
        if cursor >= day_end:
            next_day = local_date + timedelta(days=1)
            cursor = datetime(
                next_day.year, next_day.month, next_day.day,
                start_time[0], start_time[1], tzinfo=tz,
            )
            continue
        available = (day_end - cursor).total_seconds() / 60.0
        if remaining <= available:
            return (cursor + timedelta(minutes=remaining)).astimezone(timezone.utc)
        remaining -= available
        next_day = local_date + timedelta(days=1)
        cursor = datetime(
            next_day.year, next_day.month, next_day.day,
            start_time[0], start_time[1], tzinfo=tz,
        )
    return cursor.astimezone(timezone.utc)


def validate_sla_policy_data(data: dict[str, Any]) -> dict[str, Any]:
    if data.get("business_hours_only") or data.get("business_calendar"):
        _calendar_parts(data.get("business_calendar") or {})
    if "priority" in data and not str(data.get("priority") or "").strip():
        raise ValidationError("SLA policy priority is required")
    if "channel" in data and not str(data.get("channel") or "").strip():
        raise ValidationError("SLA policy channel is required")
    return data


async def select_sla_policy(
    db: AsyncSession, tenant_id: UUID | None, priority: str, channel: str
) -> SupportSlaPolicy | None:
    if tenant_id is None:
        return None
    policies = list(
        (
            await db.scalars(
                select(SupportSlaPolicy).where(
                    SupportSlaPolicy.tenant_id == tenant_id,
                    SupportSlaPolicy.is_active.is_(True),
                )
            )
        ).all()
    )
    priority_l = (priority or "medium").strip().lower()
    channel_l = (channel or "web").strip().lower()
    best: SupportSlaPolicy | None = None
    best_score = 0
    for policy in policies:
        p = (policy.priority or "").strip().lower()
        c = (policy.channel or "").strip().lower()
        p_score = 2 if p == priority_l else (1 if p in {"*", "all", ""} else 0)
        if p_score == 0:
            continue
        c_score = 2 if c == channel_l else (1 if c in {"*", "all", ""} else 0)
        if c_score == 0:
            continue
        score = p_score * 10 + c_score
        if score > best_score:
            best = policy
            best_score = score
    return best


async def apply_ticket_sla(
    db: AsyncSession,
    ticket: Ticket,
    *,
    priority: str | None = None,
    channel: str | None = None,
    now: datetime | None = None,
    reset: bool = False,
) -> SupportSlaPolicy | None:
    policy = await select_sla_policy(
        db,
        ticket.tenant_id,
        priority or ticket.priority,
        channel or ticket.channel,
    )
    if policy is None:
        return None
    current = _as_utc(now or _now())
    if reset or ticket.sla_policy_id is None or ticket.sla_started_at is None:
        ticket.sla_started_at = current
        ticket.first_response_at = None
    ticket.sla_policy_id = policy.id
    ticket.resolution_window_minutes = policy.resolution_minutes
    ticket.first_response_due_at = add_business_minutes(
        current,
        policy.first_response_minutes,
        calendar=policy.business_calendar,
        business_hours_only=policy.business_hours_only,
    )
    ticket.sla_due_at = add_business_minutes(
        current,
        policy.resolution_minutes,
        calendar=policy.business_calendar,
        business_hours_only=policy.business_hours_only,
    )
    return policy


async def record_ticket_event(
    db: AsyncSession,
    ticket: Ticket,
    event_type: str,
    *,
    actor_id: UUID | None = None,
    note: str | None = None,
    details: dict[str, Any] | None = None,
    at: datetime | None = None,
) -> SupportTicketEvent:
    event = SupportTicketEvent(
        tenant_id=ticket.tenant_id,
        created_by_id=actor_id,
        ticket_id=ticket.id,
        event_type=event_type,
        actor_id=actor_id,
        note=note,
        details=details or {},
        at=at or _now(),
    )
    db.add(event)
    await db.flush()
    return event


async def record_ticket_timeline(
    db: AsyncSession,
    ticket: Ticket,
    event_type: str,
    payload: dict[str, Any] | None = None,
) -> None:
    if ticket.tenant_id is None:
        return
    from app.modules.crm.service import enqueue_outbox

    await enqueue_outbox(
        db,
        ticket.tenant_id,
        event_type,
        entity_type="SupportTicket",
        entity_id=ticket.id,
        payload={
            "ticket_id": str(ticket.id),
            "ticket_number": ticket.ticket_number,
            "customer_id": str(ticket.customer_id) if ticket.customer_id else None,
            "linked_lead_id": str(ticket.linked_lead_id) if ticket.linked_lead_id else None,
            "linked_contact_id": str(ticket.linked_contact_id) if ticket.linked_contact_id else None,
            **(payload or {}),
        },
    )


async def get_ticket_scoped(db: AsyncSession, user: User, ticket_id: UUID) -> Ticket:
    stmt = select(Ticket).options(*([])).where(Ticket.id == ticket_id)
    ticket = await db.scalar(stmt)
    if ticket is None:
        raise NotFoundError("Ticket not found")
    if not user.is_superuser and ticket.tenant_id != user.tenant_id:
        raise NotFoundError("Ticket not found")
    return ticket


async def _open_ticket_count(db: AsyncSession, tenant_id: UUID | None, user_id: UUID) -> int:
    return int(
        await db.scalar(
            select(func.count()).select_from(Ticket).where(
                Ticket.tenant_id == tenant_id,
                Ticket.assignee_id == user_id,
                Ticket.is_active.is_(True),
                Ticket.status.notin_(tuple(RESOLVED_STATUSES)),
            )
        )
        or 0
    )


async def assign_ticket(
    db: AsyncSession,
    user: User | None,
    ticket: Ticket,
    *,
    assignee_id: UUID | None = None,
    queue_id: UUID | None = None,
    note: str | None = None,
    tenant_id: UUID | None = None,
    actor_id: UUID | None = None,
    commit: bool = False,
) -> Ticket:
    tenant = tenant_id or ticket.tenant_id or (user.tenant_id if user else None)
    actor = actor_id or (user.id if user else None)
    chosen_user_id: UUID | None = None
    selected_queue: SupportQueue | None = None

    if assignee_id is not None:
        assignee = await db.scalar(
            select(User).where(User.id == assignee_id, User.is_active.is_(True))
        )
        if assignee is None or (tenant is not None and assignee.tenant_id != tenant):
            raise ValidationError("Assignee not found in this tenant")
        if not (user and user.is_superuser) and assignee.tenant_id != tenant:
            raise ValidationError("Assignee not found in this tenant")
        chosen_user_id = assignee.id
    if queue_id is not None:
        selected_queue = await db.scalar(
            select(SupportQueue).where(
                SupportQueue.id == queue_id,
                SupportQueue.tenant_id == tenant,
                SupportQueue.is_active.is_(True),
            )
        )
        if selected_queue is None:
            raise NotFoundError("Support queue not found")
    elif ticket.queue_id is not None:
        selected_queue = await db.scalar(
            select(SupportQueue).where(
                SupportQueue.id == ticket.queue_id,
                SupportQueue.tenant_id == tenant,
            )
        )
    else:
        queues = list(
            (
                await db.scalars(
                    select(SupportQueue)
                    .where(
                        SupportQueue.tenant_id == tenant,
                        SupportQueue.is_active.is_(True),
                    )
                    .order_by(SupportQueue.priority.desc(), SupportQueue.created_at.asc())
                )
            ).all()
        )
        ticket_channel = (ticket.channel or "web").lower()
        ticket_skills = {
            str(skill).strip().lower() for skill in (ticket.required_skills or []) if str(skill).strip()
        }
        for candidate in queues:
            channels = {str(item).lower() for item in (candidate.channels or [])}
            if not channels or "*" in channels or ticket_channel in channels:
                queue_skills = {
                    str(skill).strip().lower()
                    for skill in (candidate.skills or [])
                    if str(skill).strip()
                }
                if queue_skills and not queue_skills.issubset(ticket_skills):
                    continue
                selected_queue = candidate
                break

    if selected_queue is not None and chosen_user_id is None and selected_queue.strategy != "manual":
        ticket.queue_id = selected_queue.id
        members = list(
            (
                await db.scalars(
                    select(SupportQueueMember)
                    .where(
                        SupportQueueMember.tenant_id == tenant,
                        SupportQueueMember.queue_id == selected_queue.id,
                        SupportQueueMember.is_active.is_(True),
                        SupportQueueMember.is_available.is_(True),
                    )
                    .order_by(SupportQueueMember.created_at.asc(), SupportQueueMember.id.asc())
                )
            ).all()
        )
        required = {
            str(skill).strip().lower()
            for skill in (list(selected_queue.skills or []) + list(ticket.required_skills or []))
            if str(skill).strip()
        }
        eligible: list[tuple[SupportQueueMember, int]] = []
        for member in members:
            member_skills = {str(skill).strip().lower() for skill in (member.skills or [])}
            if required and not required.issubset(member_skills):
                continue
            open_count = await _open_ticket_count(db, tenant, member.user_id)
            if member.capacity and open_count >= member.capacity:
                continue
            member_user = await db.scalar(
                select(User).where(
                    User.id == member.user_id,
                    User.is_active.is_(True),
                )
            )
            if member_user is None or member_user.tenant_id != tenant:
                continue
            eligible.append((member, open_count))
        if eligible:
            if selected_queue.strategy == "least_open":
                eligible.sort(key=lambda item: (item[1], item[0].created_at, str(item[0].id)))
                chosen_user_id = eligible[0][0].user_id
            else:
                index = (selected_queue.cursor or 0) % len(eligible)
                chosen_user_id = eligible[index][0].user_id
                selected_queue.cursor = (selected_queue.cursor or 0) + 1
    if selected_queue is not None and queue_id is not None:
        ticket.queue_id = selected_queue.id
    if chosen_user_id is not None:
        previous = ticket.assignee_id
        ticket.assignee_id = chosen_user_id
        if ticket.status == "open":
            ticket.status = "assigned"
        if previous != chosen_user_id:
            await record_ticket_event(
                db,
                ticket,
                "assigned",
                actor_id=actor,
                note=note,
                details={
                    "assignee_id": str(chosen_user_id),
                    "queue_id": str(ticket.queue_id) if ticket.queue_id else None,
                    "strategy": selected_queue.strategy if selected_queue else "manual",
                },
            )
            await record_ticket_timeline(
                db,
                ticket,
                "support.ticket.assigned",
                {"assignee_id": str(chosen_user_id), "queue_id": str(ticket.queue_id) if ticket.queue_id else None},
            )
    await db.flush()
    if commit:
        await db.commit()
        await db.refresh(ticket)
    return ticket


def validate_attachment_metadata(
    filename: str,
    content_type: str,
    size_bytes: int,
    scan_status: str,
) -> str:
    safe_name = Path(str(filename).replace("\\", "/")).name.strip()
    if not safe_name or safe_name in {".", ".."} or "\x00" in safe_name:
        raise ValidationError("Invalid attachment filename")
    suffix = Path(safe_name).suffix.lower()
    if suffix in BLOCKED_ATTACHMENT_EXTENSIONS:
        raise ValidationError("Attachment file type is not allowed")
    if size_bytes > MAX_ATTACHMENT_BYTES:
        raise ValidationError("Attachment exceeds maximum allowed size")
    if content_type.lower() not in ALLOWED_ATTACHMENT_CONTENT_TYPES:
        raise ValidationError("Attachment content type is not allowed")
    if scan_status not in {"safe", "pending", "quarantined"}:
        raise ValidationError("Invalid attachment scan status")
    return safe_name


async def validate_message_attachments(
    db: AsyncSession, ticket: Ticket, attachment_ids: list[UUID]
) -> list[str]:
    if not attachment_ids:
        return []
    ids = list({UUID(str(item)) for item in attachment_ids})
    rows = list(
        (
            await db.scalars(
                select(SupportAttachment).where(
                    SupportAttachment.tenant_id == ticket.tenant_id,
                    SupportAttachment.ticket_id == ticket.id,
                    SupportAttachment.id.in_(ids),
                    SupportAttachment.is_active.is_(True),
                )
            )
        ).all()
    )
    if len(rows) != len(ids):
        raise ValidationError("Attachment not found for this ticket")
    if any(row.scan_status != "safe" for row in rows):
        raise ValidationError("Attachment has not passed security scanning")
    return [str(row.id) for row in rows]


async def _deliver_ticket_message(
    db: AsyncSession, ticket: Ticket, message: TicketMessage
) -> Any:
    if message.is_internal or message.direction != "outbound":
        return None
    channel = (message.channel or "web").lower()
    if channel not in {"email", "whatsapp", "sms"}:
        return None
    recipient = ticket.requester_email if channel == "email" else ticket.requester_phone
    if not recipient:
        return None
    from app.modules.integrations.service import send_message

    result = await send_message(
        db,
        tenant_id=ticket.tenant_id,
        channel=channel,
        to=recipient,
        body=message.body,
        module="support",
        related_id=ticket.id,
        payload={
            "ticket_id": str(ticket.id),
            "ticket_number": ticket.ticket_number,
            "ticket_message_id": str(message.id),
            "is_internal": message.is_internal,
        },
    )
    if result.external_id:
        message.external_message_id = result.external_id
    return result


async def reopen_ticket(
    db: AsyncSession,
    user: User | None,
    ticket: Ticket,
    *,
    reason: str | None = None,
    actor_id: UUID | None = None,
    now: datetime | None = None,
    enforce_window: bool = True,
    commit: bool = False,
) -> Ticket:
    current = _as_utc(now or _now())
    policy = None
    if ticket.sla_policy_id:
        policy = await db.scalar(
            select(SupportSlaPolicy).where(SupportSlaPolicy.id == ticket.sla_policy_id)
        )
    if policy is None:
        policy = await select_sla_policy(db, ticket.tenant_id, ticket.priority, ticket.channel)
    window_hours = policy.reopen_window_hours if policy else DEFAULT_REOPEN_WINDOW_HOURS
    if enforce_window and ticket.resolved_at is not None:
        resolved_at = _as_utc(ticket.resolved_at)
        if current - resolved_at > timedelta(hours=window_hours):
            raise ConflictError("Ticket reopen window has expired")
    ticket.status = "open"
    ticket.resolved_at = None
    ticket.reopened_count = (ticket.reopened_count or 0) + 1
    ticket.breached_at = None
    ticket.first_response_breached_at = None
    ticket.resolution_breached_at = None
    ticket.escalated_at = None
    ticket.escalated_to_id = None
    await apply_ticket_sla(db, ticket, now=current, reset=True)
    await record_ticket_event(
        db,
        ticket,
        "reopened",
        actor_id=actor_id or (user.id if user else None),
        note=reason,
        details={"reopened_count": ticket.reopened_count},
        at=current,
    )
    await record_ticket_timeline(
        db,
        ticket,
        "support.ticket.reopened",
        {"reopened_count": ticket.reopened_count, "reason": reason},
    )
    await db.flush()
    if commit:
        await db.commit()
        await db.refresh(ticket)
    return ticket


async def add_ticket_message(
    db: AsyncSession,
    user: User | None,
    ticket: Ticket,
    *,
    body: str,
    is_internal: bool,
    channel: str,
    direction: str = "outbound",
    message_type: str | None = None,
    attachment_ids: list[UUID] | None = None,
    channel_message_id: UUID | None = None,
    external_message_id: str | None = None,
    author_name: str | None = None,
    author_id: UUID | None = None,
    now: datetime | None = None,
) -> TicketMessage:
    current = _as_utc(now or _now())
    validated_attachments = await validate_message_attachments(
        db, ticket, list(attachment_ids or [])
    )
    if direction == "inbound" and ticket.status in RESOLVED_STATUSES and not is_internal:
        await reopen_ticket(
            db,
            user,
            ticket,
            reason="customer reply",
            actor_id=author_id or (user.id if user else None),
            now=current,
            commit=False,
        )
    message = TicketMessage(
        tenant_id=ticket.tenant_id,
        created_by_id=author_id or (user.id if user else None),
        ticket_id=ticket.id,
        author_id=author_id or (user.id if user else None),
        author_name=author_name or (user.full_name if user else "Customer"),
        body=body,
        is_internal=is_internal,
        channel=channel,
        direction="outbound" if is_internal else direction,
        message_type="note" if is_internal else (message_type or "text"),
        attachment_ids=validated_attachments,
        channel_message_id=channel_message_id,
        external_message_id=external_message_id,
    )
    db.add(message)
    await db.flush()
    if is_internal:
        event_type = "internal_note"
    elif direction == "inbound":
        event_type = "customer_replied"
        if ticket.status in {"open", "assigned", "awaiting_customer", "escalated"}:
            ticket.status = "in_progress"
    else:
        event_type = "agent_replied"
        if ticket.first_response_at is None:
            ticket.first_response_at = current
        if ticket.status in {"open", "assigned", "in_progress"}:
            ticket.status = "awaiting_customer"
        elif ticket.status in RESOLVED_STATUSES:
            await reopen_ticket(
                db,
                user,
                ticket,
                reason="agent follow-up",
                actor_id=author_id or (user.id if user else None),
                now=current,
                commit=False,
            )
    await _deliver_ticket_message(db, ticket, message)
    await record_ticket_event(
        db,
        ticket,
        event_type,
        actor_id=author_id or (user.id if user else None),
        note=body[:500],
        details={
            "message_id": str(message.id),
            "is_internal": is_internal,
            "channel": channel,
            "direction": message.direction,
        },
        at=current,
    )
    await record_ticket_timeline(
        db,
        ticket,
        "support.ticket.message",
        {
            "message_id": str(message.id),
            "is_internal": is_internal,
            "channel": channel,
            "direction": message.direction,
            "message_type": message.message_type,
        },
    )
    await db.flush()
    return message


async def resolve_ticket(
    db: AsyncSession,
    user: User | None,
    ticket: Ticket,
    *,
    resolution_note: str | None,
    resolution_category: str | None = None,
    actor_id: UUID | None = None,
    now: datetime | None = None,
    commit: bool = False,
) -> Ticket:
    note = (resolution_note or ticket.resolution_note or "").strip()
    if not note:
        raise ValidationError("Resolution note is required")
    current = _as_utc(now or _now())
    ticket.status = "resolved"
    ticket.resolved_at = current
    ticket.resolution_note = note
    if resolution_category:
        ticket.resolution_category = resolution_category
    await record_ticket_event(
        db,
        ticket,
        "resolved",
        actor_id=actor_id or (user.id if user else None),
        note=note,
        details={"resolution_category": ticket.resolution_category},
        at=current,
    )
    csat = await db.scalar(
        select(SupportCsat).where(
            SupportCsat.tenant_id == ticket.tenant_id,
            SupportCsat.ticket_id == ticket.id,
        )
    )
    if csat is None:
        csat = SupportCsat(
            tenant_id=ticket.tenant_id,
            created_by_id=actor_id or (user.id if user else None),
            ticket_id=ticket.id,
            asked_at=current,
        )
        db.add(csat)
    else:
        csat.asked_at = current
        csat.rating = None
        csat.comment = None
        csat.answered_at = None
    await record_ticket_timeline(
        db,
        ticket,
        "support.ticket.resolved",
        {
            "resolved_at": current.isoformat(),
            "resolution_category": ticket.resolution_category,
        },
    )
    await db.flush()
    if commit:
        await db.commit()
        await db.refresh(ticket)
    return ticket


async def escalate_ticket(
    db: AsyncSession,
    user: User | None,
    ticket: Ticket,
    *,
    reason: str | None = None,
    escalated_to_id: UUID | None = None,
    priority: str | None = None,
    actor_id: UUID | None = None,
    now: datetime | None = None,
    commit: bool = False,
) -> Ticket:
    current = _as_utc(now or _now())
    target = escalated_to_id
    if target is None and ticket.sla_policy_id is not None:
        policy = await db.scalar(
            select(SupportSlaPolicy).where(SupportSlaPolicy.id == ticket.sla_policy_id)
        )
        target = policy.escalation_user_id if policy else None
    if target is not None:
        target_user = await db.scalar(
            select(User).where(User.id == target, User.is_active.is_(True))
        )
        if target_user is None or target_user.tenant_id != ticket.tenant_id:
            raise ValidationError("Escalation target not found in this tenant")
    ticket.escalated_at = current
    ticket.escalated_to_id = target
    if priority:
        ticket.priority = priority
    if ticket.status not in RESOLVED_STATUSES:
        ticket.status = "escalated"
    await record_ticket_event(
        db,
        ticket,
        "escalated",
        actor_id=actor_id or (user.id if user else None),
        note=reason,
        details={
            "escalated_to_id": str(target) if target else None,
            "priority": ticket.priority,
        },
        at=current,
    )
    await record_ticket_timeline(
        db,
        ticket,
        "support.ticket.escalated",
        {
            "escalated_to_id": str(target) if target else None,
            "reason": reason,
            "priority": ticket.priority,
        },
    )
    await db.flush()
    if commit:
        await db.commit()
        await db.refresh(ticket)
    return ticket


async def submit_csat(
    db: AsyncSession,
    user: User,
    ticket: Ticket,
    *,
    rating: int,
    comment: str | None = None,
    now: datetime | None = None,
) -> SupportCsat:
    current = _as_utc(now or _now())
    csat = await db.scalar(
        select(SupportCsat).where(
            SupportCsat.tenant_id == ticket.tenant_id,
            SupportCsat.ticket_id == ticket.id,
        )
    )
    if csat is None:
        csat = SupportCsat(
            tenant_id=ticket.tenant_id,
            created_by_id=user.id,
            ticket_id=ticket.id,
            asked_at=current,
        )
        db.add(csat)
    csat.rating = rating
    csat.comment = comment
    csat.answered_at = current
    ticket.csat_rating = rating
    await record_ticket_event(
        db,
        ticket,
        "csat_received",
        actor_id=user.id,
        details={"rating": rating},
        at=current,
    )
    await record_ticket_timeline(
        db, ticket, "support.ticket.csat", {"rating": rating, "comment": comment}
    )
    await db.commit()
    await db.refresh(csat)
    return csat


async def _policy_for_ticket(
    db: AsyncSession, ticket: Ticket
) -> SupportSlaPolicy | None:
    if ticket.sla_policy_id:
        policy = await db.scalar(
            select(SupportSlaPolicy).where(SupportSlaPolicy.id == ticket.sla_policy_id)
        )
        if policy is not None:
            return policy
    return await select_sla_policy(db, ticket.tenant_id, ticket.priority, ticket.channel)


async def _breach_ticket(
    db: AsyncSession,
    ticket: Ticket,
    *,
    stage: str,
    due_at: datetime,
    now: datetime,
    publish_events: list[dict[str, Any]],
) -> bool:
    policy = await _policy_for_ticket(db, ticket)
    if stage == "first_response":
        if ticket.first_response_breached_at is not None:
            return False
        ticket.first_response_breached_at = now
    else:
        if ticket.resolution_breached_at is not None:
            return False
        ticket.resolution_breached_at = now
    ticket.breached_at = ticket.breached_at or now
    newly_escalated = False
    if ticket.escalated_at is None:
        ticket.escalated_at = now
        if policy is not None and policy.escalation_user_id is not None:
            ticket.escalated_to_id = policy.escalation_user_id
        newly_escalated = True
    if ticket.status not in RESOLVED_STATUSES:
        ticket.status = "escalated"
    details = {
        "stage": stage,
        "due_at": due_at.isoformat(),
        "escalated_to_id": str(ticket.escalated_to_id) if ticket.escalated_to_id else None,
    }
    await record_ticket_event(
        db,
        ticket,
        "sla_breached",
        note=f"{stage} SLA breached",
        details=details,
        at=now,
    )
    if newly_escalated:
        await record_ticket_event(
            db,
            ticket,
            "escalated",
            note=f"{stage} SLA breach escalation",
            details=details,
            at=now,
        )
    await record_ticket_timeline(db, ticket, "support.ticket.sla_breached", details)
    publish_events.append(
        {
            "tenant_id": str(ticket.tenant_id) if ticket.tenant_id else None,
            "ticket_id": str(ticket.id),
            "ticket_number": ticket.ticket_number,
            "stage": stage,
            "due_at": due_at.isoformat(),
            "escalated_to_id": details["escalated_to_id"],
            "priority": ticket.priority,
        }
    )
    return True


async def process_sla_breaches(
    db: AsyncSession,
    *,
    tenant_id: UUID | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    current = _as_utc(now or _now())
    stmt = select(Ticket).where(
        Ticket.is_active.is_(True),
        Ticket.status.notin_(tuple(RESOLVED_STATUSES)),
    )
    if tenant_id is not None:
        stmt = stmt.where(Ticket.tenant_id == tenant_id)
    tickets = list((await db.scalars(stmt)).all())
    first_response = 0
    resolution = 0
    escalated = 0
    publish_events: list[dict[str, Any]] = []
    for ticket in tickets:
        changed = False
        if (
            ticket.first_response_due_at is not None
            and ticket.first_response_at is None
            and _as_utc(ticket.first_response_due_at) <= current
        ):
            if await _breach_ticket(
                db,
                ticket,
                stage="first_response",
                due_at=_as_utc(ticket.first_response_due_at),
                now=current,
                publish_events=publish_events,
            ):
                first_response += 1
                changed = True
        if ticket.sla_due_at is not None and _as_utc(ticket.sla_due_at) <= current:
            if await _breach_ticket(
                db,
                ticket,
                stage="resolution",
                due_at=_as_utc(ticket.sla_due_at),
                now=current,
                publish_events=publish_events,
            ):
                resolution += 1
                changed = True
        if changed:
            escalated += 1
    if first_response or resolution:
        await db.commit()
        for item in publish_events:
            await publish("ticket.sla_breached", item)
    return {"breached": first_response + resolution, "first_response": first_response, "resolution": resolution, "escalated": escalated}


async def sla_report(db: AsyncSession, tenant_id: UUID) -> dict[str, Any]:
    tickets = list(
        (
            await db.scalars(
                select(Ticket).where(
                    Ticket.tenant_id == tenant_id,
                    Ticket.is_active.is_(True),
                )
            )
        ).all()
    )
    now = _now()
    total = len(tickets)
    resolved = sum(1 for t in tickets if t.status in RESOLVED_STATUSES)
    breached = sum(1 for t in tickets if t.breached_at is not None)
    first_response_required = sum(1 for t in tickets if t.first_response_due_at is not None)
    first_response_met = sum(
        1
        for t in tickets
        if t.first_response_at is not None
        and (t.first_response_due_at is None or _as_utc(t.first_response_at) <= _as_utc(t.first_response_due_at))
    )
    first_response_breached = sum(
        1 for t in tickets if t.first_response_breached_at is not None
    )
    resolution_windows = [
        (_as_utc(t.first_response_at) - _as_utc(t.sla_started_at)).total_seconds() / 60
        for t in tickets
        if t.first_response_at is not None and t.sla_started_at is not None
    ]
    resolution_durations = [
        (_as_utc(t.resolved_at) - _as_utc(t.sla_started_at)).total_seconds() / 60
        for t in tickets
        if t.resolved_at is not None and t.sla_started_at is not None
    ]
    ratings = [t.csat_rating for t in tickets if t.csat_rating is not None]
    reopened = sum(1 for t in tickets if (t.reopened_count or 0) > 0)
    open_tickets = [t for t in tickets if t.status not in RESOLVED_STATUSES]
    return {
        "generated_at": now.isoformat(),
        "total_tickets": total,
        "resolved_tickets": resolved,
        "open_tickets": len(open_tickets),
        "breached_tickets": breached,
        "sla_compliance_rate": round((total - breached) / total, 4) if total else 1.0,
        "first_response_required": first_response_required,
        "first_response_met": first_response_met,
        "first_response_breached": first_response_breached,
        "first_response_compliance_rate": (
            round(first_response_met / first_response_required, 4)
            if first_response_required
            else 1.0
        ),
        "avg_first_response_minutes": (
            round(sum(resolution_windows) / len(resolution_windows), 2)
            if resolution_windows
            else None
        ),
        "avg_resolution_minutes": (
            round(sum(resolution_durations) / len(resolution_durations), 2)
            if resolution_durations
            else None
        ),
        "reopen_rate": round(reopened / total, 4) if total else 0.0,
        "csat_average": round(sum(ratings) / len(ratings), 2) if ratings else None,
        "csat_responses": len(ratings),
    }


async def queue_report(db: AsyncSession, tenant_id: UUID) -> dict[str, Any]:
    tickets = list(
        (
            await db.scalars(
                select(Ticket).where(
                    Ticket.tenant_id == tenant_id,
                    Ticket.is_active.is_(True),
                )
            )
        ).all()
    )
    users = {
        user.id: user
        for user in (
            await db.scalars(select(User).where(User.tenant_id == tenant_id))
        ).all()
    }
    workload: dict[str, dict[str, Any]] = {}
    by_status: dict[str, int] = {}
    by_priority: dict[str, int] = {}
    unassigned = 0
    for ticket in tickets:
        by_status[ticket.status] = by_status.get(ticket.status, 0) + 1
        by_priority[ticket.priority] = by_priority.get(ticket.priority, 0) + 1
        if ticket.status in RESOLVED_STATUSES:
            continue
        if ticket.assignee_id is None:
            unassigned += 1
            continue
        key = str(ticket.assignee_id)
        entry = workload.setdefault(
            key,
            {
                "user_id": key,
                "name": users[ticket.assignee_id].full_name if ticket.assignee_id in users else None,
                "open_tickets": 0,
                "breached": 0,
                "by_priority": {},
            },
        )
        entry["open_tickets"] += 1
        if ticket.breached_at is not None:
            entry["breached"] += 1
        entry["by_priority"][ticket.priority] = entry["by_priority"].get(ticket.priority, 0) + 1
    return {
        "unassigned": unassigned,
        "by_status": by_status,
        "by_priority": by_priority,
        "workload": sorted(workload.values(), key=lambda item: -item["open_tickets"]),
    }


async def customer_ticket_history(
    db: AsyncSession, tenant_id: UUID, customer_id: UUID
) -> dict[str, Any]:
    customer = await db.scalar(
        select(Customer).where(
            Customer.id == customer_id,
            Customer.tenant_id == tenant_id,
            Customer.is_active.is_(True),
        )
    )
    if customer is None:
        raise NotFoundError("Customer not found")
    tickets = list(
        (
            await db.scalars(
                select(Ticket)
                .where(
                    Ticket.tenant_id == tenant_id,
                    Ticket.customer_id == customer_id,
                    Ticket.is_active.is_(True),
                )
                .order_by(Ticket.created_at.desc())
            )
        ).all()
    )
    ratings = [ticket.csat_rating for ticket in tickets if ticket.csat_rating is not None]
    return {
        "customer_id": customer.id,
        "name": customer.name,
        "email": customer.email,
        "phone": customer.phone,
        "total_tickets": len(tickets),
        "open_tickets": sum(1 for ticket in tickets if ticket.status not in RESOLVED_STATUSES),
        "breached_tickets": sum(1 for ticket in tickets if ticket.breached_at is not None),
        "csat_average": round(sum(ratings) / len(ratings), 2) if ratings else None,
        "tickets": tickets,
    }


async def ingest_inbound_to_ticket(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    channel: str,
    body: str,
    phone: str | None,
    contact_name: str | None,
    channel_message_id: UUID | None,
    external_message_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> tuple[Ticket, TicketMessage]:
    from app.modules.crm.models import Contact, Lead
    from app.modules.integrations.models import ChannelMessage

    if channel_message_id is not None:
        existing_message = await db.scalar(
            select(TicketMessage).where(
                TicketMessage.tenant_id == tenant_id,
                TicketMessage.channel_message_id == channel_message_id,
            )
        )
        if existing_message is not None:
            ticket = await db.scalar(
                select(Ticket).where(
                    Ticket.id == existing_message.ticket_id,
                    Ticket.tenant_id == tenant_id,
                )
            )
            if ticket is not None:
                return ticket, existing_message

    target_phone = _normalize_phone(phone)
    customer = None
    contact = None
    lead = None

    async def _match(model, extra_filter=None):
        rows = list(
            (
                await db.scalars(
                    select(model).where(
                        model.tenant_id == tenant_id,
                        model.phone.is_not(None),
                        model.is_active.is_(True),
                    )
                )
            ).all()
        )
        for row in rows:
            if target_phone and _normalize_phone(row.phone) == target_phone:
                return row
        return None

    if target_phone:
        customer = await _match(Customer)
        contact = await _match(Contact)
        lead = await _match(Lead)
    if customer is None and contact is not None and getattr(contact, "linked_customer_id", None):
        customer = await db.scalar(
            select(Customer).where(
                Customer.id == contact.linked_customer_id,
                Customer.tenant_id == tenant_id,
                Customer.is_active.is_(True),
            )
        )

    active_tickets = list(
        (
            await db.scalars(
                select(Ticket)
                .where(
                    Ticket.tenant_id == tenant_id,
                    Ticket.is_active.is_(True),
                    Ticket.status.notin_(tuple(RESOLVED_STATUSES)),
                )
                .order_by(Ticket.created_at.desc())
            )
        ).all()
    )
    ticket = None
    for candidate in active_tickets:
        if customer is not None and candidate.customer_id == customer.id:
            ticket = candidate
            break
        if lead is not None and candidate.linked_lead_id == lead.id:
            ticket = candidate
            break
        if contact is not None and candidate.linked_contact_id == contact.id:
            ticket = candidate
            break
        if target_phone and _normalize_phone(candidate.requester_phone) == target_phone:
            ticket = candidate
            break

    now = _now()
    if ticket is None:
        requester_email = (
            customer.email if customer is not None else (contact.email if contact else (lead.email if lead else None))
        )
        requester_name = contact_name or (
            customer.name if customer is not None else (
                f"{contact.first_name} {contact.last_name}".strip() if contact else (
                    lead.name if lead else None
                )
            )
        )
        ticket = Ticket(
            tenant_id=tenant_id,
            ticket_number=f"TKT-{uuid4().hex[:8].upper()}",
            subject=f"Inbound {channel} message: {(body or 'support request')[:80]}",
            description=body,
            customer_id=customer.id if customer is not None else None,
            linked_lead_id=lead.id if lead is not None else None,
            linked_contact_id=contact.id if contact is not None else None,
            requester_name=requester_name,
            requester_email=requester_email,
            requester_phone=phone,
            channel=channel or "whatsapp",
            priority="medium",
            status="open",
            tags=["inbound"],
        )
        db.add(ticket)
        await db.flush()
        await apply_ticket_sla(db, ticket, now=now, reset=True)
        await record_ticket_event(
            db,
            ticket,
            "created",
            note=f"Inbound {channel} message",
            details={
                "channel": channel,
                "channel_message_id": str(channel_message_id) if channel_message_id else None,
            },
            at=now,
        )
        await record_ticket_timeline(
            db, ticket, "support.ticket.created", {"channel": channel, "source": "inbound"}
        )
        await assign_ticket(
            db,
            None,
            ticket,
            tenant_id=tenant_id,
            commit=False,
        )
    message = TicketMessage(
        tenant_id=tenant_id,
        ticket_id=ticket.id,
        author_name=contact_name or ticket.requester_name or "Customer",
        body=body or "(empty message)",
        is_internal=False,
        channel=channel or "whatsapp",
        direction="inbound",
        message_type="text",
        channel_message_id=channel_message_id,
        external_message_id=external_message_id,
    )
    db.add(message)
    await db.flush()
    if ticket.status in {"open", "assigned", "awaiting_customer", "escalated"}:
        ticket.status = "in_progress"
    await record_ticket_event(
        db,
        ticket,
        "customer_replied",
        note=(body or "")[:500],
        details={
            "message_id": str(message.id),
            "channel": channel,
            "channel_message_id": str(channel_message_id) if channel_message_id else None,
        },
        at=now,
    )
    await record_ticket_timeline(
        db,
        ticket,
        "support.ticket.message",
        {
            "message_id": str(message.id),
            "channel": channel,
            "direction": "inbound",
            "is_internal": False,
        },
    )
    if channel_message_id is not None:
        channel_message = await db.scalar(
            select(ChannelMessage).where(ChannelMessage.id == channel_message_id)
        )
        if channel_message is not None and not channel_message.module:
            channel_message.module = "support"
            channel_message.related_id = ticket.id
    await db.flush()
    return ticket, message


def _priority(ticket: Ticket) -> str:
    priority = (ticket.priority or "medium").lower()
    if priority in ("urgent", "critical"):
        return "critical"
    if priority in ("high",):
        return "high"
    return "medium"


def _customer_context(customer: Customer | None, ticket: Ticket) -> str:
    if customer is not None:
        return f"{customer.name} ({customer.id})"
    if ticket.customer_id is not None:
        return f"Customer {ticket.customer_id}"
    return ticket.requester_name or "Unassigned"


async def _resolve_project(
    db: AsyncSession, user: User, ticket: Ticket, customer: Customer | None
) -> pm.Project:
    stmt = select(pm.Project).where(
        pm.Project.is_active.is_(True),
        pm.Project.status.notin_(("completed", "cancelled")),
    )
    if user.tenant_id:
        stmt = stmt.where(pm.Project.tenant_id == user.tenant_id)
    if customer is not None:
        stmt = stmt.where(pm.Project.customer_id == customer.id)
    else:
        stmt = stmt.where(pm.Project.code == "SUPPORT-GENERAL")
    project = await db.scalar(stmt.order_by(pm.Project.created_at.desc()))
    if project is not None:
        return project
    suffix = customer.id.hex[:8].upper() if customer is not None else ticket.id.hex[:8].upper()
    project = pm.Project(
        tenant_id=ticket.tenant_id or user.tenant_id,
        created_by_id=user.id,
        name=f"Support delivery - {_customer_context(customer, ticket)}",
        code=f"SUP-{suffix}",
        number=await sequence_number(db, user, "project", "SUP"),
        description="Project work arising from support tickets",
        customer_id=customer.id if customer is not None else None,
        client_name=customer.name if customer is not None else ticket.requester_name,
        priority=_priority(ticket),
        status="active",
        state_changed_at=utcnow(),
    )
    db.add(project)
    await db.flush()
    return project


async def ensure_project_work_item(db: AsyncSession, user: User, ticket: Ticket) -> Ticket:
    if ticket.project_work_item_id is not None:
        existing = await db.scalar(
            select(pm.Task).where(
                pm.Task.id == ticket.project_work_item_id,
                pm.Task.is_active.is_(True),
            )
        )
        if existing is not None:
            return ticket
    customer = None
    if ticket.customer_id is not None:
        customer = await db.scalar(
            select(Customer).where(
                Customer.id == ticket.customer_id,
                Customer.is_active.is_(True),
                Customer.tenant_id == (ticket.tenant_id or user.tenant_id),
            )
        )
    project = await _resolve_project(db, user, ticket, customer)
    existing_task = await db.scalar(
        select(pm.Task).where(
            pm.Task.tenant_id == (ticket.tenant_id or user.tenant_id),
            pm.Task.project_id == project.id,
            pm.Task.work_item_type == "support",
            pm.Task.description.contains(f"({ticket.id})"),
            pm.Task.is_active.is_(True),
        )
    )
    if existing_task is not None:
        ticket.needs_project_work = True
        ticket.project_work_item_id = existing_task.id
        await db.commit()
        await db.refresh(ticket)
        return ticket
    sla = ticket.sla_due_at.isoformat() if ticket.sla_due_at else "not set"
    description = "\n".join(
        [
            f"Support ticket: {ticket.ticket_number} ({ticket.id})",
            f"Customer: {_customer_context(customer, ticket)}",
            f"Requester: {ticket.requester_name or 'not provided'} "
            f"({ticket.requester_email or 'no email'})",
            f"Channel: {ticket.channel}; Priority: {ticket.priority}",
            f"SLA due: {sla}",
            f"Issue: {ticket.description or ticket.subject}",
        ]
    )
    work_item = pm.Task(
        tenant_id=ticket.tenant_id or user.tenant_id,
        created_by_id=user.id,
        project_id=project.id,
        title=f"Support: {ticket.subject}"[:255],
        number=await sequence_number(db, user, "work_item", "PRJ-T"),
        description=description,
        status="todo",
        state_changed_at=utcnow(),
        work_item_type="support",
        priority=_priority(ticket),
        due_date=ticket.sla_due_at.date() if ticket.sla_due_at else None,
    )
    db.add(work_item)
    await db.flush()
    ticket.needs_project_work = True
    ticket.project_work_item_id = work_item.id
    details: dict[str, Any] = {
        "ticket_id": str(ticket.id),
        "ticket_number": ticket.ticket_number,
        "project_id": str(project.id),
        "work_item_id": str(work_item.id),
        "customer_id": str(ticket.customer_id) if ticket.customer_id else None,
        "sla_due_at": sla,
    }
    await record_activity(
        db, user, "work_item", work_item.id, "support.work_item_linked", details
    )
    await enqueue_event(db, user, "support.work_item_created", details)
    await db.commit()
    await publish(
        "support.work_item_created",
        {**details, "tenant_id": str(ticket.tenant_id) if ticket.tenant_id else None},
        correlation_id=get_correlation_id(),
    )
    return ticket
