"""Lead routing pools, assignment ownership, workload and response SLAs."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.correlation import get_correlation_id
from app.core.exceptions import NotFoundError, ValidationError
from app.modules.crm.models import (
    Activity,
    Lead,
    LeadAssignmentHistory,
    RoutingPool,
    RoutingPoolMember,
)
from app.modules.crm.service import _criteria_match, enqueue_outbox
from app.modules.identity.models import User

logger = logging.getLogger("hertex.crm.assignment")
CLOSED_LEAD_STATUSES = {"won", "lost", "converted", "disqualified", "unqualified", "closed"}
DEFAULT_UNASSIGNED_ESCALATION_MINUTES = 30
DEFAULT_FIRST_RESPONSE_MINUTES = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _history_key(*parts: Any) -> str:
    return ":".join(str(part) for part in parts)


async def _history_exists(db: AsyncSession, tenant_id: UUID, event_key: str) -> bool:
    row = await db.scalar(
        select(LeadAssignmentHistory.id).where(
            LeadAssignmentHistory.tenant_id == tenant_id,
            LeadAssignmentHistory.event_key == event_key,
        )
    )
    return row is not None


async def _add_history(
    db: AsyncSession,
    tenant_id: UUID,
    lead: Lead,
    *,
    action: str,
    from_owner_id: Optional[UUID],
    to_owner_id: Optional[UUID],
    assigned_by_id: Optional[UUID],
    strategy: Optional[str] = None,
    reason: Optional[str] = None,
    pool_id: Optional[UUID] = None,
    event_key: Optional[str] = None,
    actor_id: Optional[UUID] = None,
) -> LeadAssignmentHistory:
    history = LeadAssignmentHistory(
        tenant_id=tenant_id,
        created_by_id=actor_id,
        lead_id=lead.id,
        pool_id=pool_id or lead.routing_pool_id,
        from_owner_id=from_owner_id,
        to_owner_id=to_owner_id,
        assigned_by_id=assigned_by_id,
        action=action,
        strategy=strategy,
        reason=reason,
        event_key=event_key,
    )
    db.add(history)
    await db.flush()
    return history


async def _open_lead_counts(
    db: AsyncSession, tenant_id: UUID, user_ids: list[UUID]
) -> dict[UUID, int]:
    if not user_ids:
        return {}
    rows = (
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
    return {owner_id: int(count) for owner_id, count in rows if owner_id is not None}


def _required_skills(pool: RoutingPool) -> list[str]:
    criteria = pool.criteria or {}
    skills = criteria.get("required_skills") or []
    if isinstance(skills, str):
        return [skills]
    return [str(skill) for skill in skills]


def _pool_criteria(pool: RoutingPool) -> dict[str, Any]:
    criteria = dict(pool.criteria or {})
    criteria.pop("required_skills", None)
    return criteria


def _pool_matches(pool: RoutingPool, context: dict[str, Any]) -> bool:
    return _criteria_match(_pool_criteria(pool), context)


async def _matching_pool(
    db: AsyncSession,
    tenant_id: UUID,
    context: dict[str, Any],
    *,
    pool_id: Optional[UUID] = None,
) -> Optional[RoutingPool]:
    if pool_id is not None:
        return await db.scalar(
            select(RoutingPool).where(
                RoutingPool.tenant_id == tenant_id,
                RoutingPool.id == pool_id,
                RoutingPool.is_active.is_(True),
            )
        )
    pools = list(
        (
            await db.scalars(
                select(RoutingPool)
                .where(RoutingPool.tenant_id == tenant_id, RoutingPool.is_active.is_(True))
                .order_by(RoutingPool.priority.desc(), RoutingPool.created_at.asc())
            )
        ).all()
    )
    for pool in pools:
        if _pool_matches(pool, context):
            return pool
    return None


async def _eligible_members(
    db: AsyncSession, tenant_id: UUID, pool: RoutingPool
) -> tuple[list[tuple[RoutingPoolMember, int]], list[UUID]]:
    rows = (
        await db.execute(
            select(RoutingPoolMember, User)
            .join(User, User.id == RoutingPoolMember.user_id)
            .where(
                RoutingPoolMember.tenant_id == tenant_id,
                RoutingPoolMember.pool_id == pool.id,
                RoutingPoolMember.is_active.is_(True),
                RoutingPoolMember.is_available.is_(True),
                User.is_active.is_(True),
                User.tenant_id == tenant_id,
            )
        )
    ).all()
    counts = await _open_lead_counts(db, tenant_id, [member.user_id for member, _ in rows])
    required = {skill.strip().lower() for skill in _required_skills(pool) if skill.strip()}
    eligible: list[tuple[RoutingPoolMember, int]] = []
    for member, _user in rows:
        load = counts.get(member.user_id, 0)
        if load >= member.capacity:
            continue
        member_skills = {str(skill).strip().lower() for skill in (member.skills or [])}
        if required and not required.issubset(member_skills):
            continue
        eligible.append((member, load))
    eligible.sort(key=lambda item: str(item[0].user_id))
    return eligible, [member.user_id for member, _ in eligible]


def _choose_member(
    pool: RoutingPool,
    eligible: list[tuple[RoutingPoolMember, int]],
) -> Optional[RoutingPoolMember]:
    if not eligible:
        return None
    if pool.strategy == "round_robin":
        slots: list[RoutingPoolMember] = []
        for member, _load in eligible:
            slots.extend([member] * max(1, member.weight or 1))
        return slots[pool.cursor % len(slots)]
    if pool.strategy == "least_loaded":
        return min(
            eligible,
            key=lambda item: (
                item[1] / max(1, item[0].weight or 1),
                item[0].last_assigned_at or datetime.min.replace(tzinfo=timezone.utc),
                str(item[0].user_id),
            ),
        )[0]
    return None


def _lead_route_context(lead: Lead) -> dict[str, Any]:
    return {
        "source": lead.source,
        "utm_source": lead.utm_source,
        "utm_medium": lead.utm_medium,
        "utm_campaign": lead.utm_campaign,
        "company_name": lead.company_name,
        "amount": str(lead.estimated_value or 0),
    }


async def _validate_owner(db: AsyncSession, tenant_id: UUID, user_id: UUID) -> User:
    user = await db.scalar(
        select(User).where(
            User.id == user_id,
            User.tenant_id == tenant_id,
            User.is_active.is_(True),
        )
    )
    if user is None:
        raise ValidationError("Assigned owner must be an active user in this tenant")
    return user


async def _ensure_first_response_activity(
    db: AsyncSession,
    tenant_id: UUID,
    lead: Lead,
    owner_id: Optional[UUID],
    due_at: Optional[datetime],
    *,
    actor_id: Optional[UUID] = None,
) -> None:
    existing = await db.scalar(
        select(Activity).where(
            Activity.tenant_id == tenant_id,
            Activity.related_entity == "lead",
            Activity.related_id == lead.id,
            Activity.subject == "First response SLA",
            Activity.is_active.is_(True),
        )
    )
    if existing is not None:
        if existing.status == "planned" and not existing.completed:
            existing.owner_id = owner_id
            existing.due_at = due_at
        return
    db.add(
        Activity(
            tenant_id=tenant_id,
            created_by_id=actor_id,
            activity_type="task",
            subject="First response SLA",
            notes="Respond to the lead before the first-response SLA expires.",
            related_entity="lead",
            related_id=lead.id,
            due_at=due_at,
            status="planned",
            owner_id=owner_id,
        )
    )
    await db.flush()


async def _fallback_user(
    db: AsyncSession, tenant_id: UUID, pool: Optional[RoutingPool]
) -> Optional[User]:
    if pool is None or pool.fallback_user_id is None:
        return None
    return await db.scalar(
        select(User).where(
            User.id == pool.fallback_user_id,
            User.tenant_id == tenant_id,
            User.is_active.is_(True),
        )
    )


async def assign_lead(
    db: AsyncSession,
    tenant_id: UUID,
    lead: Lead,
    *,
    actor_id: Optional[UUID] = None,
    owner_id: Optional[UUID] = None,
    pool_id: Optional[UUID] = None,
    reason: Optional[str] = None,
    respect_existing: bool = False,
    commit: bool = True,
) -> tuple[str, Optional[UUID], Optional[RoutingPool]]:
    """Assign a lead manually or through the matching routing pool."""
    now = _now()
    previous_owner = lead.owner_id
    pool: Optional[RoutingPool] = None
    target_owner: Optional[UUID] = None
    strategy: Optional[str] = None
    action = "unassigned"
    history_reason = reason

    if owner_id is not None:
        await _validate_owner(db, tenant_id, owner_id)
        target_owner = owner_id
        strategy = "manual_override"
        if pool_id is not None:
            pool = await db.scalar(
                select(RoutingPool).where(
                    RoutingPool.tenant_id == tenant_id,
                    RoutingPool.id == pool_id,
                    RoutingPool.is_active.is_(True),
                )
            )
    elif respect_existing and previous_owner is not None:
        target_owner = previous_owner
        strategy = "territory" if lead.territory_id else "existing_owner"
    else:
        pool = await _matching_pool(db, tenant_id, _lead_route_context(lead))
        if pool is not None:
            pool = await db.scalar(
                select(RoutingPool)
                .where(
                    RoutingPool.tenant_id == tenant_id,
                    RoutingPool.id == pool.id,
                    RoutingPool.is_active.is_(True),
                )
                .with_for_update()
            )
            fallback = await _fallback_user(db, tenant_id, pool)
            if pool.strategy == "manual":
                target_owner = fallback.id if fallback is not None else None
                strategy = "manual"
                if target_owner is None:
                    history_reason = history_reason or "manual_assignment_required"
            else:
                eligible, _ids = await _eligible_members(db, tenant_id, pool)
                chosen = _choose_member(pool, eligible)
                if chosen is not None:
                    if pool.strategy == "round_robin":
                        slots = sum(max(1, member.weight or 1) for member, _ in eligible)
                        pool.cursor = (pool.cursor + 1) % max(1, slots)
                    chosen.last_assigned_at = now
                    target_owner = chosen.user_id
                    strategy = pool.strategy
                elif fallback is not None:
                    target_owner = fallback.id
                    strategy = f"{pool.strategy}_fallback"
                else:
                    strategy = pool.strategy
                    history_reason = history_reason or "no_eligible_member"

    if target_owner is not None:
        lead.owner_id = target_owner
        if pool is not None:
            lead.routing_pool_id = pool.id
        action = "reassigned" if previous_owner and previous_owner != target_owner else "assigned"
        lead.assignment_sla_due_at = None
        first_response_minutes = (
            pool.first_response_minutes if pool is not None else DEFAULT_FIRST_RESPONSE_MINUTES
        )
        if lead.first_response_due_at is None and lead.first_responded_at is None:
            lead.first_response_due_at = now + timedelta(minutes=first_response_minutes)
        await _ensure_first_response_activity(
            db,
            tenant_id,
            lead,
            target_owner,
            lead.first_response_due_at,
            actor_id=actor_id,
        )
    else:
        lead.owner_id = None
        if pool is not None:
            lead.routing_pool_id = pool.id
        escalation_minutes = (
            pool.unassigned_escalation_minutes
            if pool is not None
            else DEFAULT_UNASSIGNED_ESCALATION_MINUTES
        )
        lead.assignment_sla_due_at = now + timedelta(minutes=escalation_minutes)
        action = "unassigned"

    await _add_history(
        db,
        tenant_id,
        lead,
        action=action,
        from_owner_id=previous_owner,
        to_owner_id=target_owner,
        assigned_by_id=actor_id or owner_id,
        strategy=strategy,
        reason=history_reason,
        pool_id=pool.id if pool is not None else lead.routing_pool_id,
        actor_id=actor_id,
    )
    await enqueue_outbox(
        db,
        tenant_id,
        "lead.assigned" if target_owner is not None else "lead.unassigned",
        entity_type="Lead",
        entity_id=lead.id,
        payload={
            "lead_id": str(lead.id),
            "owner_id": str(target_owner) if target_owner else None,
            "pool_id": str(lead.routing_pool_id) if lead.routing_pool_id else None,
            "strategy": strategy,
            "action": action,
            "reason": history_reason,
        },
        correlation_id=get_correlation_id(),
    )
    await db.flush()
    logger.info(
        "crm.assignment.applied lead_id=%s owner_id=%s pool_id=%s strategy=%s action=%s tenant_id=%s",
        lead.id,
        target_owner,
        lead.routing_pool_id,
        strategy,
        action,
        tenant_id,
        extra={"correlation_id": get_correlation_id(), "tenant_id": str(tenant_id)},
    )
    if commit:
        await db.commit()
        await db.refresh(lead)
    return action, target_owner, pool


async def simulate_routing(
    db: AsyncSession,
    tenant_id: UUID,
    context: dict[str, Any],
    *,
    pool_id: Optional[UUID] = None,
) -> dict[str, Any]:
    pool = await _matching_pool(db, tenant_id, context, pool_id=pool_id)
    if pool is None:
        return {
            "pool_id": None,
            "pool_name": None,
            "strategy": None,
            "member_id": None,
            "eligible_member_ids": [],
            "reason": "no_matching_pool",
        }
    eligible, eligible_ids = await _eligible_members(db, tenant_id, pool)
    chosen = _choose_member(pool, eligible)
    if chosen is not None:
        return {
            "pool_id": pool.id,
            "pool_name": pool.name,
            "strategy": pool.strategy,
            "member_id": chosen.user_id,
            "eligible_member_ids": eligible_ids,
            "reason": f"matched_{pool.strategy}",
        }
    fallback = await _fallback_user(db, tenant_id, pool)
    if fallback is not None:
        return {
            "pool_id": pool.id,
            "pool_name": pool.name,
            "strategy": pool.strategy,
            "member_id": fallback.id,
            "eligible_member_ids": eligible_ids,
            "reason": "fallback_user",
        }
    return {
        "pool_id": pool.id,
        "pool_name": pool.name,
        "strategy": pool.strategy,
        "member_id": None,
        "eligible_member_ids": eligible_ids,
        "reason": "no_eligible_member",
    }


async def mark_first_response(
    db: AsyncSession,
    tenant_id: UUID,
    lead: Lead,
    *,
    actor_id: Optional[UUID] = None,
    commit: bool = True,
) -> Lead:
    now = _now()
    if lead.first_responded_at is None:
        lead.first_responded_at = now
        activity = await db.scalar(
            select(Activity).where(
                Activity.tenant_id == tenant_id,
                Activity.related_entity == "lead",
                Activity.related_id == lead.id,
                Activity.subject == "First response SLA",
                Activity.is_active.is_(True),
            )
        )
        if activity is not None and not activity.completed:
            activity.completed = True
            activity.status = "completed"
            activity.completed_at = now
            activity.outcome = "responded"
        await _add_history(
            db,
            tenant_id,
            lead,
            action="first_response",
            from_owner_id=lead.owner_id,
            to_owner_id=lead.owner_id,
            assigned_by_id=actor_id,
            strategy="response",
            event_key=_history_key("first_response", lead.id),
            actor_id=actor_id,
        )
        await enqueue_outbox(
            db,
            tenant_id,
            "lead.first_responded",
            entity_type="Lead",
            entity_id=lead.id,
            payload={
                "lead_id": str(lead.id),
                "owner_id": str(lead.owner_id) if lead.owner_id else None,
                "first_responded_at": now.isoformat(),
            },
            correlation_id=get_correlation_id(),
        )
        await db.flush()
    if commit:
        await db.commit()
        await db.refresh(lead)
    return lead


async def process_sla_escalations(
    db: AsyncSession,
    tenant_id: UUID,
    *,
    actor_id: Optional[UUID] = None,
    commit: bool = True,
) -> tuple[int, int]:
    now = _now()
    first_response_escalated = 0
    unassigned_escalated = 0

    overdue = list(
        (
            await db.scalars(
                select(Lead).where(
                    Lead.tenant_id == tenant_id,
                    Lead.is_active.is_(True),
                    ~Lead.status.in_(CLOSED_LEAD_STATUSES),
                    Lead.first_response_due_at.is_not(None),
                    Lead.first_response_due_at <= now,
                    Lead.first_responded_at.is_(None),
                )
            )
        ).all()
    )
    for lead in overdue:
        due = lead.first_response_due_at
        key = _history_key("first_response_sla", lead.id, due.isoformat() if due else "")
        if await _history_exists(db, tenant_id, key):
            continue
        pool = (
            await db.scalar(
                select(RoutingPool).where(
                    RoutingPool.tenant_id == tenant_id, RoutingPool.id == lead.routing_pool_id
                )
            )
            if lead.routing_pool_id
            else None
        )
        fallback = await _fallback_user(db, tenant_id, pool)
        notify_owner = fallback.id if fallback is not None else lead.owner_id
        db.add(
            Activity(
                tenant_id=tenant_id,
                created_by_id=actor_id,
                activity_type="task",
                subject="SLA escalation",
                notes=f"First response SLA breached for lead {lead.name}",
                related_entity="lead",
                related_id=lead.id,
                due_at=now,
                status="planned",
                owner_id=notify_owner,
            )
        )
        await _add_history(
            db,
            tenant_id,
            lead,
            action="first_response_escalated",
            from_owner_id=lead.owner_id,
            to_owner_id=notify_owner,
            assigned_by_id=actor_id,
            strategy="sla",
            reason="first_response_sla_breached",
            event_key=key,
            actor_id=actor_id,
        )
        await enqueue_outbox(
            db,
            tenant_id,
            "lead.first_response_sla_breached",
            entity_type="Lead",
            entity_id=lead.id,
            payload={
                "lead_id": str(lead.id),
                "owner_id": str(lead.owner_id) if lead.owner_id else None,
                "notify_owner_id": str(notify_owner) if notify_owner else None,
                "due_at": due.isoformat() if due else None,
            },
            correlation_id=get_correlation_id(),
        )
        first_response_escalated += 1

    unassigned = list(
        (
            await db.scalars(
                select(Lead).where(
                    Lead.tenant_id == tenant_id,
                    Lead.is_active.is_(True),
                    Lead.owner_id.is_(None),
                    ~Lead.status.in_(CLOSED_LEAD_STATUSES),
                    Lead.assignment_sla_due_at.is_not(None),
                    Lead.assignment_sla_due_at <= now,
                )
            )
        ).all()
    )
    for lead in unassigned:
        due = lead.assignment_sla_due_at
        key = _history_key("unassigned_sla", lead.id, due.isoformat() if due else "")
        if await _history_exists(db, tenant_id, key):
            continue
        pool = (
            await db.scalar(
                select(RoutingPool).where(
                    RoutingPool.tenant_id == tenant_id, RoutingPool.id == lead.routing_pool_id
                )
            )
            if lead.routing_pool_id
            else None
        )
        fallback = await _fallback_user(db, tenant_id, pool)
        if fallback is not None:
            lead.owner_id = fallback.id
            lead.assignment_sla_due_at = None
            minutes = (
                pool.first_response_minutes if pool is not None else DEFAULT_FIRST_RESPONSE_MINUTES
            )
            if lead.first_response_due_at is None and lead.first_responded_at is None:
                lead.first_response_due_at = now + timedelta(minutes=minutes)
            await _ensure_first_response_activity(
                db,
                tenant_id,
                lead,
                fallback.id,
                lead.first_response_due_at,
                actor_id=actor_id,
            )
            action = "unassigned_escalated"
            strategy = "fallback"
            to_owner = fallback.id
        else:
            minutes = (
                pool.unassigned_escalation_minutes
                if pool is not None
                else DEFAULT_UNASSIGNED_ESCALATION_MINUTES
            )
            lead.assignment_sla_due_at = now + timedelta(minutes=minutes)
            action = "unassigned_escalated"
            strategy = "sla"
            to_owner = None
        await _add_history(
            db,
            tenant_id,
            lead,
            action=action,
            from_owner_id=None,
            to_owner_id=to_owner,
            assigned_by_id=actor_id,
            strategy=strategy,
            reason="unassigned_sla_breached",
            event_key=key,
            actor_id=actor_id,
        )
        await enqueue_outbox(
            db,
            tenant_id,
            "lead.unassigned_sla_breached",
            entity_type="Lead",
            entity_id=lead.id,
            payload={
                "lead_id": str(lead.id),
                "pool_id": str(lead.routing_pool_id) if lead.routing_pool_id else None,
                "to_owner_id": str(to_owner) if to_owner else None,
                "due_at": due.isoformat() if due else None,
            },
            correlation_id=get_correlation_id(),
        )
        unassigned_escalated += 1

    if commit:
        await db.commit()
    return first_response_escalated, unassigned_escalated


async def get_lead_for_tenant(
    db: AsyncSession, tenant_id: UUID, lead_id: UUID
) -> Lead:
    lead = await db.scalar(
        select(Lead).where(Lead.id == lead_id, Lead.tenant_id == tenant_id)
    )
    if lead is None:
        raise NotFoundError("Lead not found")
    return lead


async def simulation_context(
    db: AsyncSession, tenant_id: UUID, payload: Any
) -> dict[str, Any]:
    if getattr(payload, "lead_id", None):
        lead = await get_lead_for_tenant(db, tenant_id, payload.lead_id)
        context = _lead_route_context(lead)
        for key in ("source", "utm_source", "utm_medium", "utm_campaign", "company_name"):
            value = getattr(payload, key, None)
            if value is not None:
                context[key] = value
        if payload.estimated_value:
            context["amount"] = str(payload.estimated_value)
        return context
    return {
        "source": payload.source,
        "utm_source": payload.utm_source,
        "utm_medium": payload.utm_medium,
        "utm_campaign": payload.utm_campaign,
        "company_name": payload.company_name,
        "amount": str(payload.estimated_value or 0),
    }
