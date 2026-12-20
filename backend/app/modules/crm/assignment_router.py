"""CRM routing pool, assignment, workload and SLA endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_permissions
from app.core.exceptions import ConflictError, NotFoundError
from app.db.session import get_db
from app.modules.crm.assignment import (
    CLOSED_LEAD_STATUSES,
    assign_lead,
    get_lead_for_tenant,
    mark_first_response,
    process_sla_escalations,
    simulate_routing,
    simulation_context,
)
from app.modules.crm.models import (
    Lead,
    LeadAssignmentHistory,
    RoutingPool,
    RoutingPoolMember,
)
from app.modules.crm.schemas import (
    FirstResponseResult,
    LeadAssignmentHistoryRead,
    LeadAssignmentRequest,
    LeadAssignmentResult,
    RoutingPoolCreate,
    RoutingPoolMemberCreate,
    RoutingPoolMemberRead,
    RoutingPoolMemberUpdate,
    RoutingPoolRead,
    RoutingPoolUpdate,
    RoutingSimulationRequest,
    RoutingSimulationResponse,
    RoutingWorkloadResponse,
    SLAProcessResponse,
    UnassignedLeadRead,
    WorkloadMemberRead,
)
from app.modules.crm.service import get_scoped, require_tenant
from app.modules.identity.models import User

router = APIRouter(tags=["CRM · Routing & Assignment"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


@router.post(
    "/routing/pools",
    response_model=RoutingPoolRead,
    status_code=201,
    dependencies=[Depends(require_permissions("crm.routing.configure"))],
)
async def create_pool(
    payload: RoutingPoolCreate,
    user: User = Depends(require_permissions("crm.routing.configure")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    existing = await db.scalar(
        select(RoutingPool).where(
            RoutingPool.tenant_id == tenant_id, RoutingPool.code == payload.code
        )
    )
    if existing is not None:
        raise ConflictError("Routing pool code already exists")
    pool = RoutingPool(
        tenant_id=tenant_id,
        created_by_id=user.id,
        **payload.model_dump(),
    )
    db.add(pool)
    await db.commit()
    await db.refresh(pool)
    return pool


@router.get(
    "/routing/pools",
    response_model=list[RoutingPoolRead],
    dependencies=[Depends(require_permissions("crm.lead.read"))],
)
async def list_pools(
    user: User = Depends(require_permissions("crm.lead.read")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    rows = await db.scalars(
        select(RoutingPool)
        .where(RoutingPool.tenant_id == tenant_id, RoutingPool.is_active.is_(True))
        .order_by(RoutingPool.priority.desc(), RoutingPool.created_at.asc())
    )
    return list(rows.all())


@router.patch(
    "/routing/pools/{pool_id}",
    response_model=RoutingPoolRead,
    dependencies=[Depends(require_permissions("crm.routing.configure"))],
)
async def update_pool(
    pool_id: UUID,
    payload: RoutingPoolUpdate,
    user: User = Depends(require_permissions("crm.routing.configure")),
    db: AsyncSession = Depends(get_db),
):
    pool = await get_scoped(db, RoutingPool, pool_id, user)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(pool, field, value)
    await db.commit()
    await db.refresh(pool)
    return pool


@router.delete(
    "/routing/pools/{pool_id}",
    response_model=RoutingPoolRead,
    dependencies=[Depends(require_permissions("crm.routing.configure"))],
)
async def deactivate_pool(
    pool_id: UUID,
    user: User = Depends(require_permissions("crm.routing.configure")),
    db: AsyncSession = Depends(get_db),
):
    pool = await get_scoped(db, RoutingPool, pool_id, user)
    pool.is_active = False
    await db.commit()
    await db.refresh(pool)
    return pool


@router.post(
    "/routing/pools/{pool_id}/members",
    response_model=RoutingPoolMemberRead,
    status_code=201,
    dependencies=[Depends(require_permissions("crm.routing.configure"))],
)
async def add_pool_member(
    pool_id: UUID,
    payload: RoutingPoolMemberCreate,
    user: User = Depends(require_permissions("crm.routing.configure")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    pool = await get_scoped(db, RoutingPool, pool_id, user)
    member_user = await db.scalar(
        select(User).where(
            User.id == payload.user_id,
            User.tenant_id == tenant_id,
            User.is_active.is_(True),
        )
    )
    if member_user is None:
        raise NotFoundError("User not found in tenant")
    existing = await db.scalar(
        select(RoutingPoolMember).where(
            RoutingPoolMember.tenant_id == tenant_id,
            RoutingPoolMember.pool_id == pool.id,
            RoutingPoolMember.user_id == payload.user_id,
        )
    )
    if existing is not None and existing.is_active:
        raise ConflictError("User is already a member of this routing pool")
    if existing is not None:
        existing.is_active = True
        existing.is_available = payload.is_available
        existing.capacity = payload.capacity
        existing.weight = payload.weight
        existing.skills = payload.skills
        member = existing
    else:
        member = RoutingPoolMember(
            tenant_id=tenant_id,
            created_by_id=user.id,
            pool_id=pool.id,
            user_id=payload.user_id,
            is_available=payload.is_available,
            capacity=payload.capacity,
            weight=payload.weight,
            skills=payload.skills,
        )
        db.add(member)
    await db.commit()
    await db.refresh(member)
    return member


@router.get(
    "/routing/pools/{pool_id}/members",
    response_model=list[RoutingPoolMemberRead],
    dependencies=[Depends(require_permissions("crm.lead.read"))],
)
async def list_pool_members(
    pool_id: UUID,
    user: User = Depends(require_permissions("crm.lead.read")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    pool = await get_scoped(db, RoutingPool, pool_id, user)
    rows = await db.scalars(
        select(RoutingPoolMember)
        .where(
            RoutingPoolMember.tenant_id == tenant_id,
            RoutingPoolMember.pool_id == pool.id,
            RoutingPoolMember.is_active.is_(True),
        )
        .order_by(RoutingPoolMember.created_at.asc())
    )
    return list(rows.all())


@router.patch(
    "/routing/pools/{pool_id}/members/{member_id}",
    response_model=RoutingPoolMemberRead,
    dependencies=[Depends(require_permissions("crm.routing.configure"))],
)
async def update_pool_member(
    pool_id: UUID,
    member_id: UUID,
    payload: RoutingPoolMemberUpdate,
    user: User = Depends(require_permissions("crm.routing.configure")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    member = await db.scalar(
        select(RoutingPoolMember).where(
            RoutingPoolMember.tenant_id == tenant_id,
            RoutingPoolMember.pool_id == pool_id,
            RoutingPoolMember.id == member_id,
        )
    )
    if member is None:
        raise NotFoundError("Routing pool member not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(member, field, value)
    await db.commit()
    await db.refresh(member)
    return member


@router.delete(
    "/routing/pools/{pool_id}/members/{member_id}",
    response_model=RoutingPoolMemberRead,
    dependencies=[Depends(require_permissions("crm.routing.configure"))],
)
async def remove_pool_member(
    pool_id: UUID,
    member_id: UUID,
    user: User = Depends(require_permissions("crm.routing.configure")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    member = await db.scalar(
        select(RoutingPoolMember).where(
            RoutingPoolMember.tenant_id == tenant_id,
            RoutingPoolMember.pool_id == pool_id,
            RoutingPoolMember.id == member_id,
        )
    )
    if member is None:
        raise NotFoundError("Routing pool member not found")
    member.is_active = False
    await db.commit()
    await db.refresh(member)
    return member


@router.post(
    "/routing/simulate",
    response_model=RoutingSimulationResponse,
    dependencies=[Depends(require_permissions("crm.routing.simulate"))],
)
async def simulate(
    payload: RoutingSimulationRequest,
    user: User = Depends(require_permissions("crm.routing.simulate")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    context = await simulation_context(db, tenant_id, payload)
    result = await simulate_routing(db, tenant_id, context, pool_id=payload.pool_id)
    return RoutingSimulationResponse(**result)


@router.post(
    "/leads/{lead_id}/assign",
    response_model=LeadAssignmentResult,
    dependencies=[Depends(require_permissions("crm.lead.assign"))],
)
async def assign_lead_endpoint(
    lead_id: UUID,
    payload: LeadAssignmentRequest,
    user: User = Depends(require_permissions("crm.lead.assign")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    lead = await get_lead_for_tenant(db, tenant_id, lead_id)
    action, owner_id, _pool = await assign_lead(
        db,
        tenant_id,
        lead,
        actor_id=user.id,
        owner_id=payload.owner_id,
        pool_id=payload.pool_id,
        reason=payload.reason,
    )
    return LeadAssignmentResult(
        lead_id=lead.id,
        owner_id=owner_id,
        routing_pool_id=lead.routing_pool_id,
        assignment_sla_due_at=lead.assignment_sla_due_at,
        first_response_due_at=lead.first_response_due_at,
        action=action,
    )


@router.get(
    "/leads/{lead_id}/assignment-history",
    response_model=list[LeadAssignmentHistoryRead],
    dependencies=[Depends(require_permissions("crm.lead.read"))],
)
async def assignment_history(
    lead_id: UUID,
    user: User = Depends(require_permissions("crm.lead.read")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    await get_lead_for_tenant(db, tenant_id, lead_id)
    rows = await db.scalars(
        select(LeadAssignmentHistory)
        .where(
            LeadAssignmentHistory.tenant_id == tenant_id,
            LeadAssignmentHistory.lead_id == lead_id,
        )
        .order_by(LeadAssignmentHistory.created_at.asc())
    )
    return list(rows.all())


@router.post(
    "/leads/{lead_id}/first-response",
    response_model=FirstResponseResult,
    dependencies=[Depends(require_permissions("crm.lead.respond"))],
)
async def first_response(
    lead_id: UUID,
    user: User = Depends(require_permissions("crm.lead.respond")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    lead = await get_lead_for_tenant(db, tenant_id, lead_id)
    lead = await mark_first_response(db, tenant_id, lead, actor_id=user.id)
    return FirstResponseResult(
        lead_id=lead.id,
        first_responded_at=lead.first_responded_at,
        first_response_due_at=lead.first_response_due_at,
    )


@router.get(
    "/leads/unassigned",
    response_model=list[UnassignedLeadRead],
    dependencies=[Depends(require_permissions("crm.lead.read"))],
)
async def unassigned_queue(
    user: User = Depends(require_permissions("crm.lead.read")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    rows = await db.scalars(
        select(Lead)
        .where(
            Lead.tenant_id == tenant_id,
            Lead.is_active.is_(True),
            Lead.owner_id.is_(None),
            ~Lead.status.in_(CLOSED_LEAD_STATUSES),
        )
        .order_by(Lead.assignment_sla_due_at.asc().nulls_last(), Lead.created_at.asc())
    )
    return list(rows.all())


@router.post(
    "/leads/sla/process",
    response_model=SLAProcessResponse,
    dependencies=[Depends(require_permissions("crm.lead.escalate"))],
)
async def process_sla(
    user: User = Depends(require_permissions("crm.lead.escalate")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    first_count, unassigned_count = await process_sla_escalations(
        db, tenant_id, actor_id=user.id
    )
    return SLAProcessResponse(
        first_response_escalated=first_count,
        unassigned_escalated=unassigned_count,
    )


@router.get(
    "/routing/workload",
    response_model=RoutingWorkloadResponse,
    dependencies=[Depends(require_permissions("crm.lead.read"))],
)
async def routing_workload(
    user: User = Depends(require_permissions("crm.lead.read")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    members = list(
        (
            await db.scalars(
                select(RoutingPoolMember).where(
                    RoutingPoolMember.tenant_id == tenant_id,
                    RoutingPoolMember.is_active.is_(True),
                    RoutingPoolMember.pool_id.in_(
                        select(RoutingPool.id).where(
                            RoutingPool.tenant_id == tenant_id,
                            RoutingPool.is_active.is_(True),
                        )
                    ),
                )
            )
        ).all()
    )
    user_ids = list({member.user_id for member in members})
    counts: dict[UUID, int] = {}
    if user_ids:
        count_rows = (
            await db.execute(
                select(Lead.owner_id, func.count(Lead.id))
                .where(
                    Lead.tenant_id == tenant_id,
                    Lead.is_active.is_(True),
                    Lead.owner_id.in_(user_ids),
                    ~Lead.status.in_(CLOSED_LEAD_STATUSES),
                )
                .group_by(Lead.owner_id)
            )
        ).all()
        counts = {owner_id: int(count) for owner_id, count in count_rows if owner_id is not None}
    grouped: dict[UUID, list[RoutingPoolMember]] = {}
    for member in members:
        grouped.setdefault(member.user_id, []).append(member)
    workload_rows: list[WorkloadMemberRead] = []
    for user_id, user_members in grouped.items():
        workload_rows.append(
            WorkloadMemberRead(
                user_id=user_id,
                pool_ids=[member.pool_id for member in user_members],
                open_leads=counts.get(user_id, 0),
                capacity=max(member.capacity for member in user_members),
                is_available=any(member.is_available for member in user_members),
                last_assigned_at=max(
                    (member.last_assigned_at for member in user_members if member.last_assigned_at),
                    default=None,
                ),
            )
        )
    workload_rows.sort(key=lambda row: (-row.open_leads, str(row.user_id)))
    now = _now()
    unassigned_count = await db.scalar(
        select(func.count(Lead.id)).where(
            Lead.tenant_id == tenant_id,
            Lead.is_active.is_(True),
            Lead.owner_id.is_(None),
            ~Lead.status.in_(CLOSED_LEAD_STATUSES),
        )
    )
    unassigned_overdue = await db.scalar(
        select(func.count(Lead.id)).where(
            Lead.tenant_id == tenant_id,
            Lead.is_active.is_(True),
            Lead.owner_id.is_(None),
            ~Lead.status.in_(CLOSED_LEAD_STATUSES),
            Lead.assignment_sla_due_at.is_not(None),
            Lead.assignment_sla_due_at <= now,
        )
    )
    first_response_overdue = await db.scalar(
        select(func.count(Lead.id)).where(
            Lead.tenant_id == tenant_id,
            Lead.is_active.is_(True),
            ~Lead.status.in_(CLOSED_LEAD_STATUSES),
            Lead.first_response_due_at.is_not(None),
            Lead.first_response_due_at <= now,
            Lead.first_responded_at.is_(None),
        )
    )
    return RoutingWorkloadResponse(
        members=workload_rows,
        unassigned_count=int(unassigned_count or 0),
        unassigned_overdue_count=int(unassigned_overdue or 0),
        first_response_overdue_count=int(first_response_overdue or 0),
    )
