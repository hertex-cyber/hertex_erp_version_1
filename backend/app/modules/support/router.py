from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import record_audit
from app.core.crud import build_crud_router
from app.core.deps import require_permissions
from app.core.events import publish
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.db.session import get_db
from app.modules.crm.service import require_tenant
from app.modules.identity.models import User
from app.modules.support.models import (
    SupportAttachment,
    SupportCsat,
    SupportQueue,
    SupportQueueMember,
    SupportSlaPolicy,
    SupportTicketEvent,
    Ticket,
)
from app.modules.support.schemas import (
    SupportCustomer360Read,
    SupportQueueCreate,
    SupportQueueMemberCreate,
    SupportQueueMemberRead,
    SupportQueueRead,
    SupportQueueUpdate,
    SupportSlaPolicyCreate,
    SupportSlaPolicyRead,
    SupportSlaPolicyUpdate,
    TicketAssignRequest,
    TicketAttachmentCreate,
    TicketAttachmentRead,
    TicketCreate,
    TicketCsatRead,
    TicketCsatRequest,
    TicketEscalateRequest,
    TicketEventRead,
    TicketMessageCreate,
    TicketMessageRead,
    TicketRead,
    TicketReopenRequest,
    TicketResolveRequest,
    TicketUpdate,
)
from app.modules.support.service import (
    PROJECT_WORK_TAGS,
    add_ticket_message,
    apply_ticket_sla,
    assign_ticket,
    customer_ticket_history,
    ensure_project_work_item,
    escalate_ticket,
    get_ticket_scoped,
    process_sla_breaches,
    queue_report,
    record_ticket_event,
    record_ticket_timeline,
    reopen_ticket,
    resolve_ticket,
    sla_report,
    submit_csat,
    validate_attachment_metadata,
    validate_sla_policy_data,
)

router = APIRouter(prefix="/support")


def _include(**kwargs):
    child, _ = build_crud_router(module="support", **kwargs)
    router.include_router(child)


def _needs_project_work(ticket: Ticket) -> bool:
    if ticket.needs_project_work:
        return True
    text = f"{ticket.subject}\n{ticket.description or ''}".lower()
    return any(tag in text for tag in PROJECT_WORK_TAGS)


async def _reload_ticket(db: AsyncSession, ticket_id: UUID) -> Ticket:
    ticket = await db.scalar(
        select(Ticket).options(selectinload(Ticket.messages)).where(Ticket.id == ticket_id)
    )
    if ticket is None:
        raise NotFoundError("Ticket not found")
    return ticket


async def ticket_update_guard(
    db: AsyncSession, user: User, item_id: str, data: dict
) -> None:
    if data.get("status") in {"resolved", "closed"}:
        ticket = await get_ticket_scoped(db, user, UUID(str(item_id)))
        note = (data.get("resolution_note") or ticket.resolution_note or "").strip()
        if not note:
            raise ValidationError("Resolution note is required")


async def ticket_created(db, user, ticket, data, request):
    now = datetime.now(timezone.utc)
    await apply_ticket_sla(db, ticket, now=now, reset=True)
    await record_ticket_event(
        db,
        ticket,
        "created",
        actor_id=user.id,
        details={"channel": ticket.channel, "priority": ticket.priority},
        at=now,
    )
    await record_ticket_timeline(
        db,
        ticket,
        "support.ticket.created",
        {"channel": ticket.channel, "priority": ticket.priority, "subject": ticket.subject},
    )
    if ticket.assignee_id is None:
        await assign_ticket(
            db,
            user,
            ticket,
            tenant_id=ticket.tenant_id or user.tenant_id,
            actor_id=user.id,
            commit=False,
        )
    await db.commit()
    await db.refresh(ticket)
    if _needs_project_work(ticket):
        await ensure_project_work_item(db, user, ticket)


async def ticket_updated(db, user, ticket, data, request):
    now = datetime.now(timezone.utc)
    if ("priority" in data or "channel" in data) and ticket.status not in {"resolved", "closed"}:
        await apply_ticket_sla(db, ticket, now=now, reset=False)
    if "assignee_id" in data and data.get("assignee_id") is not None:
        if ticket.status == "open":
            ticket.status = "assigned"
        await record_ticket_event(
            db,
            ticket,
            "assigned",
            actor_id=user.id,
            details={"assignee_id": str(ticket.assignee_id), "source": "update"},
            at=now,
        )
        await record_ticket_timeline(
            db,
            ticket,
            "support.ticket.assigned",
            {"assignee_id": str(ticket.assignee_id), "source": "update"},
        )
    await db.commit()
    await db.refresh(ticket)
    if data.get("needs_project_work") is True or _needs_project_work(ticket):
        await ensure_project_work_item(db, user, ticket)


_include(
    model=Ticket,
    read_schema=TicketRead,
    create_schema=TicketCreate,
    update_schema=TicketUpdate,
    prefix="/tickets",
    tags=["Support · Tickets"],
    permission_prefix="support.ticket",
    entity="Ticket",
    search_fields=("ticket_number", "subject", "requester_name", "requester_email", "requester_phone"),
    filter_fields=(
        "status", "priority", "channel", "assignee_id", "customer_id", "queue_id",
        "linked_lead_id", "linked_contact_id",
    ),
    load_options=(selectinload(Ticket.messages),),
    number_field="ticket_number",
    number_prefix="TKT",
    number_key="ticket",
    update_guard=ticket_update_guard,
    after_create=ticket_created,
    after_update=ticket_updated,
)


@router.post(
    "/tickets/{ticket_id}/messages",
    response_model=TicketMessageRead,
    status_code=201,
    tags=["Support · Tickets"],
)
async def add_message(
    ticket_id: UUID,
    payload: TicketMessageCreate,
    request: Request,
    user: User = Depends(require_permissions("support.ticketmessage.create")),
    db: AsyncSession = Depends(get_db),
):
    ticket = await get_ticket_scoped(db, user, ticket_id)
    message = await add_ticket_message(
        db,
        user,
        ticket,
        body=payload.body,
        is_internal=payload.is_internal,
        channel=payload.channel,
        direction=payload.direction,
        message_type=payload.message_type,
        attachment_ids=payload.attachment_ids,
        channel_message_id=payload.channel_message_id,
        external_message_id=payload.external_message_id,
    )
    await record_audit(
        db,
        user=user,
        action="reply",
        module="support",
        entity="Ticket",
        entity_id=ticket.id,
        request=request,
    )
    await db.commit()
    await db.refresh(message)
    await publish(
        "ticket.message.created",
        {
            "ticket_id": str(ticket.id),
            "message_id": str(message.id),
            "tenant_id": str(ticket.tenant_id) if ticket.tenant_id else None,
        },
    )
    return message


@router.post("/tickets/{ticket_id}/resolve", response_model=TicketRead, tags=["Support · Tickets"])
async def resolve_ticket_endpoint(
    ticket_id: UUID,
    request: Request,
    payload: TicketResolveRequest | None = None,
    user: User = Depends(require_permissions("support.ticket.update")),
    db: AsyncSession = Depends(get_db),
):
    ticket = await get_ticket_scoped(db, user, ticket_id)
    await resolve_ticket(
        db,
        user,
        ticket,
        resolution_note=payload.resolution_note if payload else None,
        resolution_category=payload.resolution_category if payload else None,
        commit=False,
    )
    await record_audit(
        db,
        user=user,
        action="resolve",
        module="support",
        entity="Ticket",
        entity_id=ticket.id,
        request=request,
    )
    await db.commit()
    await publish(
        "ticket.resolved",
        {
            "ticket_id": str(ticket.id),
            "tenant_id": str(ticket.tenant_id) if ticket.tenant_id else None,
            "resolution_category": ticket.resolution_category,
        },
    )
    return await _reload_ticket(db, ticket_id)


@router.post("/tickets/{ticket_id}/reopen", response_model=TicketRead, tags=["Support · Tickets"])
async def reopen_ticket_endpoint(
    ticket_id: UUID,
    request: Request,
    payload: TicketReopenRequest | None = None,
    user: User = Depends(require_permissions("support.ticket.update")),
    db: AsyncSession = Depends(get_db),
):
    ticket = await get_ticket_scoped(db, user, ticket_id)
    await reopen_ticket(
        db,
        user,
        ticket,
        reason=payload.reason if payload else None,
        actor_id=user.id,
        commit=False,
    )
    await record_audit(
        db,
        user=user,
        action="reopen",
        module="support",
        entity="Ticket",
        entity_id=ticket.id,
        request=request,
    )
    await db.commit()
    await publish(
        "ticket.reopened",
        {
            "ticket_id": str(ticket.id),
            "tenant_id": str(ticket.tenant_id) if ticket.tenant_id else None,
            "reopened_count": ticket.reopened_count,
        },
    )
    return await _reload_ticket(db, ticket_id)


@router.post("/tickets/{ticket_id}/assign", response_model=TicketRead, tags=["Support · Tickets"])
async def assign_ticket_endpoint(
    ticket_id: UUID,
    request: Request,
    payload: TicketAssignRequest | None = None,
    user: User = Depends(require_permissions("support.ticket.update")),
    db: AsyncSession = Depends(get_db),
):
    ticket = await get_ticket_scoped(db, user, ticket_id)
    await assign_ticket(
        db,
        user,
        ticket,
        assignee_id=payload.assignee_id if payload else None,
        queue_id=payload.queue_id if payload else None,
        note=payload.note if payload else None,
        tenant_id=require_tenant(user),
        actor_id=user.id,
        commit=False,
    )
    await record_audit(
        db,
        user=user,
        action="assign",
        module="support",
        entity="Ticket",
        entity_id=ticket.id,
        request=request,
    )
    await db.commit()
    return await _reload_ticket(db, ticket_id)


@router.post("/tickets/{ticket_id}/escalate", response_model=TicketRead, tags=["Support · Tickets"])
async def escalate_ticket_endpoint(
    ticket_id: UUID,
    request: Request,
    payload: TicketEscalateRequest | None = None,
    user: User = Depends(require_permissions("support.ticket.update")),
    db: AsyncSession = Depends(get_db),
):
    ticket = await get_ticket_scoped(db, user, ticket_id)
    await escalate_ticket(
        db,
        user,
        ticket,
        reason=payload.reason if payload else None,
        escalated_to_id=payload.escalated_to_id if payload else None,
        priority=payload.priority if payload else None,
        actor_id=user.id,
        commit=False,
    )
    await record_audit(
        db,
        user=user,
        action="escalate",
        module="support",
        entity="Ticket",
        entity_id=ticket.id,
        request=request,
    )
    await db.commit()
    await publish(
        "ticket.escalated",
        {
            "ticket_id": str(ticket.id),
            "tenant_id": str(ticket.tenant_id) if ticket.tenant_id else None,
            "escalated_to_id": str(ticket.escalated_to_id) if ticket.escalated_to_id else None,
        },
    )
    return await _reload_ticket(db, ticket_id)


@router.post(
    "/tickets/{ticket_id}/csat",
    response_model=TicketCsatRead,
    status_code=201,
    tags=["Support · Tickets"],
)
async def submit_csat_endpoint(
    ticket_id: UUID,
    payload: TicketCsatRequest,
    user: User = Depends(require_permissions("support.ticket.read")),
    db: AsyncSession = Depends(get_db),
):
    ticket = await get_ticket_scoped(db, user, ticket_id)
    return await submit_csat(
        db, user, ticket, rating=payload.rating, comment=payload.comment
    )


@router.get(
    "/tickets/{ticket_id}/csat",
    response_model=TicketCsatRead,
    tags=["Support · Tickets"],
)
async def get_csat_endpoint(
    ticket_id: UUID,
    user: User = Depends(require_permissions("support.ticket.read")),
    db: AsyncSession = Depends(get_db),
):
    ticket = await get_ticket_scoped(db, user, ticket_id)
    csat = await db.scalar(
        select(SupportCsat).where(
            SupportCsat.tenant_id == ticket.tenant_id,
            SupportCsat.ticket_id == ticket.id,
        )
    )
    if csat is None:
        raise NotFoundError("CSAT record not found")
    return csat


@router.get(
    "/tickets/{ticket_id}/events",
    response_model=list[TicketEventRead],
    tags=["Support · Tickets"],
)
async def list_ticket_events_endpoint(
    ticket_id: UUID,
    user: User = Depends(require_permissions("support.ticket.read")),
    db: AsyncSession = Depends(get_db),
):
    ticket = await get_ticket_scoped(db, user, ticket_id)
    return list(
        (
            await db.scalars(
                select(SupportTicketEvent)
                .where(
                    SupportTicketEvent.tenant_id == ticket.tenant_id,
                    SupportTicketEvent.ticket_id == ticket.id,
                )
                .order_by(SupportTicketEvent.at.asc())
            )
        ).all()
    )


@router.post(
    "/tickets/{ticket_id}/attachments",
    response_model=TicketAttachmentRead,
    status_code=201,
    tags=["Support · Tickets"],
)
async def upload_attachment_endpoint(
    ticket_id: UUID,
    payload: TicketAttachmentCreate,
    user: User = Depends(require_permissions("support.ticket.update")),
    db: AsyncSession = Depends(get_db),
):
    ticket = await get_ticket_scoped(db, user, ticket_id)
    safe_name = validate_attachment_metadata(
        payload.filename, payload.content_type, payload.size_bytes, payload.scan_status
    )
    attachment = SupportAttachment(
        tenant_id=ticket.tenant_id,
        created_by_id=user.id,
        uploaded_by_id=user.id,
        ticket_id=ticket.id,
        filename=safe_name,
        content_type=payload.content_type.lower(),
        size_bytes=payload.size_bytes,
        storage_key=payload.storage_key,
        scan_status=payload.scan_status,
        metadata_json=payload.metadata_json,
    )
    db.add(attachment)
    await db.commit()
    await db.refresh(attachment)
    return attachment


@router.get(
    "/tickets/{ticket_id}/attachments",
    response_model=list[TicketAttachmentRead],
    tags=["Support · Tickets"],
)
async def list_attachments_endpoint(
    ticket_id: UUID,
    user: User = Depends(require_permissions("support.ticket.read")),
    db: AsyncSession = Depends(get_db),
):
    ticket = await get_ticket_scoped(db, user, ticket_id)
    return list(
        (
            await db.scalars(
                select(SupportAttachment)
                .where(
                    SupportAttachment.tenant_id == ticket.tenant_id,
                    SupportAttachment.ticket_id == ticket.id,
                    SupportAttachment.is_active.is_(True),
                )
                .order_by(SupportAttachment.created_at.asc())
            )
        ).all()
    )


@router.get(
    "/sla-policies",
    response_model=list[SupportSlaPolicyRead],
    tags=["Support · SLA"],
)
async def list_sla_policies(
    user: User = Depends(require_permissions("support.ticket.read")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    return list(
        (
            await db.scalars(
                select(SupportSlaPolicy)
                .where(SupportSlaPolicy.tenant_id == tenant_id)
                .order_by(SupportSlaPolicy.created_at.asc())
            )
        ).all()
    )


@router.post(
    "/sla-policies",
    response_model=SupportSlaPolicyRead,
    status_code=201,
    tags=["Support · SLA"],
)
async def create_sla_policy(
    payload: SupportSlaPolicyCreate,
    user: User = Depends(require_permissions("support.sla.manage")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    data = validate_sla_policy_data(payload.model_dump())
    if data.get("escalation_user_id") is not None:
        target = await db.scalar(
            select(User).where(
                User.id == data["escalation_user_id"],
                User.tenant_id == tenant_id,
                User.is_active.is_(True),
            )
        )
        if target is None:
            raise ValidationError("Escalation user not found in this tenant")
    policy = SupportSlaPolicy(
        tenant_id=tenant_id,
        created_by_id=user.id,
        **data,
    )
    db.add(policy)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("SLA policy with this name already exists") from exc
    await db.refresh(policy)
    return policy


@router.patch(
    "/sla-policies/{policy_id}",
    response_model=SupportSlaPolicyRead,
    tags=["Support · SLA"],
)
async def update_sla_policy(
    policy_id: UUID,
    payload: SupportSlaPolicyUpdate,
    user: User = Depends(require_permissions("support.sla.manage")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    policy = await db.scalar(
        select(SupportSlaPolicy).where(
            SupportSlaPolicy.id == policy_id,
            SupportSlaPolicy.tenant_id == tenant_id,
        )
    )
    if policy is None:
        raise NotFoundError("SLA policy not found")
    data = validate_sla_policy_data(payload.model_dump(exclude_unset=True))
    if data.get("escalation_user_id") is not None:
        target = await db.scalar(
            select(User).where(
                User.id == data["escalation_user_id"],
                User.tenant_id == tenant_id,
                User.is_active.is_(True),
            )
        )
        if target is None:
            raise ValidationError("Escalation user not found in this tenant")
    for key, value in data.items():
        setattr(policy, key, value)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("SLA policy with this name already exists") from exc
    await db.refresh(policy)
    return policy


@router.delete(
    "/sla-policies/{policy_id}",
    status_code=204,
    tags=["Support · SLA"],
)
async def delete_sla_policy(
    policy_id: UUID,
    user: User = Depends(require_permissions("support.sla.manage")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    policy = await db.scalar(
        select(SupportSlaPolicy).where(
            SupportSlaPolicy.id == policy_id,
            SupportSlaPolicy.tenant_id == tenant_id,
        )
    )
    if policy is None:
        raise NotFoundError("SLA policy not found")
    policy.is_active = False
    await db.commit()


@router.get(
    "/queues",
    response_model=list[SupportQueueRead],
    tags=["Support · Queues"],
)
async def list_queues(
    user: User = Depends(require_permissions("support.ticket.read")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    return list(
        (
            await db.scalars(
                select(SupportQueue)
                .where(SupportQueue.tenant_id == tenant_id)
                .order_by(SupportQueue.priority.desc(), SupportQueue.created_at.asc())
            )
        ).all()
    )


@router.post(
    "/queues",
    response_model=SupportQueueRead,
    status_code=201,
    tags=["Support · Queues"],
)
async def create_queue(
    payload: SupportQueueCreate,
    user: User = Depends(require_permissions("support.queue.manage")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    queue = SupportQueue(
        tenant_id=tenant_id,
        created_by_id=user.id,
        **payload.model_dump(),
    )
    db.add(queue)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("Support queue code already exists") from exc
    await db.refresh(queue)
    return queue


@router.patch(
    "/queues/{queue_id}",
    response_model=SupportQueueRead,
    tags=["Support · Queues"],
)
async def update_queue(
    queue_id: UUID,
    payload: SupportQueueUpdate,
    user: User = Depends(require_permissions("support.queue.manage")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    queue = await db.scalar(
        select(SupportQueue).where(
            SupportQueue.id == queue_id,
            SupportQueue.tenant_id == tenant_id,
        )
    )
    if queue is None:
        raise NotFoundError("Support queue not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(queue, key, value)
    await db.commit()
    await db.refresh(queue)
    return queue


@router.delete("/queues/{queue_id}", status_code=204, tags=["Support · Queues"])
async def delete_queue(
    queue_id: UUID,
    user: User = Depends(require_permissions("support.queue.manage")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    queue = await db.scalar(
        select(SupportQueue).where(
            SupportQueue.id == queue_id,
            SupportQueue.tenant_id == tenant_id,
        )
    )
    if queue is None:
        raise NotFoundError("Support queue not found")
    queue.is_active = False
    await db.commit()


@router.get(
    "/queues/{queue_id}/members",
    response_model=list[SupportQueueMemberRead],
    tags=["Support · Queues"],
)
async def list_queue_members(
    queue_id: UUID,
    user: User = Depends(require_permissions("support.ticket.read")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    queue = await db.scalar(
        select(SupportQueue).where(
            SupportQueue.id == queue_id, SupportQueue.tenant_id == tenant_id
        )
    )
    if queue is None:
        raise NotFoundError("Support queue not found")
    return list(
        (
            await db.scalars(
                select(SupportQueueMember)
                .where(
                    SupportQueueMember.tenant_id == tenant_id,
                    SupportQueueMember.queue_id == queue.id,
                    SupportQueueMember.is_active.is_(True),
                )
                .order_by(SupportQueueMember.created_at.asc())
            )
        ).all()
    )


@router.post(
    "/queues/{queue_id}/members",
    response_model=SupportQueueMemberRead,
    status_code=201,
    tags=["Support · Queues"],
)
async def upsert_queue_member(
    queue_id: UUID,
    payload: SupportQueueMemberCreate,
    user: User = Depends(require_permissions("support.queue.manage")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    queue = await db.scalar(
        select(SupportQueue).where(
            SupportQueue.id == queue_id, SupportQueue.tenant_id == tenant_id
        )
    )
    if queue is None:
        raise NotFoundError("Support queue not found")
    member_user = await db.scalar(
        select(User).where(
            User.id == payload.user_id,
            User.tenant_id == tenant_id,
            User.is_active.is_(True),
        )
    )
    if member_user is None:
        raise ValidationError("Queue member not found in this tenant")
    member = await db.scalar(
        select(SupportQueueMember).where(
            SupportQueueMember.tenant_id == tenant_id,
            SupportQueueMember.queue_id == queue.id,
            SupportQueueMember.user_id == payload.user_id,
        )
    )
    if member is None:
        member = SupportQueueMember(
            tenant_id=tenant_id,
            created_by_id=user.id,
            queue_id=queue.id,
            user_id=payload.user_id,
            skills=payload.skills,
            is_available=payload.is_available,
            capacity=payload.capacity,
        )
        db.add(member)
    else:
        member.skills = payload.skills
        member.is_available = payload.is_available
        member.capacity = payload.capacity
        member.is_active = True
    await db.commit()
    await db.refresh(member)
    return member


@router.post("/sla/process", tags=["Support · SLA"])
async def process_sla_endpoint(
    user: User = Depends(require_permissions("support.sla.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await process_sla_breaches(db, tenant_id=require_tenant(user))


@router.get("/reports/sla", tags=["Support · Reports"])
async def sla_report_endpoint(
    user: User = Depends(require_permissions("support.ticket.read")),
    db: AsyncSession = Depends(get_db),
):
    return await sla_report(db, require_tenant(user))


@router.get("/reports/queue", tags=["Support · Reports"])
async def queue_report_endpoint(
    user: User = Depends(require_permissions("support.ticket.read")),
    db: AsyncSession = Depends(get_db),
):
    return await queue_report(db, require_tenant(user))


@router.get(
    "/customers/{customer_id}/360",
    response_model=SupportCustomer360Read,
    tags=["Support · Customer 360"],
)
async def customer_360_endpoint(
    customer_id: UUID,
    user: User = Depends(require_permissions("support.ticket.read")),
    db: AsyncSession = Depends(get_db),
):
    return await customer_ticket_history(db, require_tenant(user), customer_id)


@router.get(
    "/customers/{customer_id}/tickets",
    response_model=list[TicketRead],
    tags=["Support · Customer 360"],
)
async def customer_tickets_endpoint(
    customer_id: UUID,
    user: User = Depends(require_permissions("support.ticket.read")),
    db: AsyncSession = Depends(get_db),
):
    data = await customer_ticket_history(db, require_tenant(user), customer_id)
    return data["tickets"]
