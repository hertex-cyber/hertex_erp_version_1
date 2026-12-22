"""CRM-owned policy engine for applying AI call assessment evidence."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.modules.crm.assignment import assign_lead
from app.modules.crm.automation_models import (
    CrmCallActionAudit,
    CrmCallAutomationPolicy,
    CrmCallFollowUp,
    CrmCallScoreEvidence,
)
from app.modules.crm.models import Activity, Lead
from app.modules.crm.scoring import rescore_lead
from app.modules.crm.service import enqueue_outbox
from app.modules.identity.models import User

ALLOWED_OUTCOMES = {
    "qualified",
    "interested",
    "callback_requested",
    "not_interested",
    "no_answer",
    "wrong_number",
    "opted_out",
    "needs_human",
    "unknown",
}
PROTECTED_LEAD_STATUSES = {"won", "lost", "converted", "closed"}
PROTECTED_TARGET_STATUSES = PROTECTED_LEAD_STATUSES
FOLLOW_UP_OUTCOMES = {
    "callback_requested",
    "no_answer",
    "wrong_number",
    "needs_human",
    "qualified",
    "interested",
    "not_interested",
}
ALLOWED_FOLLOW_UP_STATUSES = {"open", "in_progress", "completed", "cancelled", "escalated"}
ALLOWED_FOLLOW_UP_PRIORITIES = {"low", "normal", "high", "urgent"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_datetime(value: Any) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return _as_utc(value)
    try:
        return _as_utc(datetime.fromisoformat(str(value).replace("Z", "+00:00")))
    except (TypeError, ValueError):
        return None


def _norm_outcome(value: str) -> str:
    outcome = (value or "").strip().lower()
    if outcome not in ALLOWED_OUTCOMES:
        raise ValidationError(
            "Unsupported outcome",
            extra={"allowed": sorted(ALLOWED_OUTCOMES)},
        )
    return outcome


def _validate_target_status(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if len(cleaned) > 40:
        raise ValidationError("target_lead_status is too long")
    if cleaned in PROTECTED_TARGET_STATUSES:
        raise ValidationError(
            "Automation cannot mark a lead won, lost, converted or closed"
        )
    return cleaned


def _tenant_policy_query(tenant_id: UUID):
    return select(CrmCallAutomationPolicy).where(
        CrmCallAutomationPolicy.tenant_id == tenant_id,
        CrmCallAutomationPolicy.is_active.is_(True),
    )


async def list_policies(
    db: AsyncSession, *, tenant_id: UUID
) -> list[CrmCallAutomationPolicy]:
    return list(
        (
            await db.scalars(
                _tenant_policy_query(tenant_id).order_by(
                    CrmCallAutomationPolicy.priority.desc(),
                    CrmCallAutomationPolicy.created_at.asc(),
                )
            )
        ).all()
    )


async def create_policy(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: Optional[UUID],
    name: str,
    outcome: str,
    enabled: bool = True,
    min_confidence: float = 0.0,
    min_qualification_score: int = 0,
    target_lead_status: Optional[str] = None,
    add_score_evidence: bool = True,
    description: Optional[str] = None,
    priority: int = 0,
    auto_assign: bool = True,
    respect_existing_owner: bool = True,
    create_follow_up: bool = True,
    follow_up_sla_minutes: int = 240,
    callback_sla_minutes: int = 60,
    escalation_minutes: int = 120,
) -> CrmCallAutomationPolicy:
    outcome = _norm_outcome(outcome)
    target = _validate_target_status(target_lead_status)
    existing = await db.scalar(
        _tenant_policy_query(tenant_id).where(CrmCallAutomationPolicy.outcome == outcome)
    )
    if existing is not None:
        raise ConflictError(
            f"A policy already exists for outcome '{outcome}'", code="policy_duplicate"
        )
    row = CrmCallAutomationPolicy(
        tenant_id=tenant_id,
        created_by_id=actor_id,
        name=name.strip(),
        outcome=outcome,
        enabled=enabled,
        min_confidence=Decimal(str(min_confidence)),
        min_qualification_score=min_qualification_score,
        target_lead_status=target,
        add_score_evidence=add_score_evidence,
        description=description,
        priority=priority,
        auto_assign=auto_assign,
        respect_existing_owner=respect_existing_owner,
        create_follow_up=create_follow_up,
        follow_up_sla_minutes=int(follow_up_sla_minutes),
        callback_sla_minutes=int(callback_sla_minutes),
        escalation_minutes=int(escalation_minutes),
    )
    db.add(row)
    await db.flush()
    await db.commit()
    await db.refresh(row)
    return row


async def get_policy(
    db: AsyncSession, *, tenant_id: UUID, policy_id: UUID
) -> CrmCallAutomationPolicy:
    row = await db.scalar(
        _tenant_policy_query(tenant_id).where(CrmCallAutomationPolicy.id == policy_id)
    )
    if row is None:
        raise NotFoundError("Call automation policy not found")
    return row


async def update_policy(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    policy_id: UUID,
    data: dict[str, Any],
) -> CrmCallAutomationPolicy:
    row = await get_policy(db, tenant_id=tenant_id, policy_id=policy_id)
    if "outcome" in data and data["outcome"] is not None:
        outcome = _norm_outcome(str(data["outcome"]))
        if outcome != row.outcome:
            duplicate = await db.scalar(
                _tenant_policy_query(tenant_id).where(
                    CrmCallAutomationPolicy.outcome == outcome,
                    CrmCallAutomationPolicy.id != row.id,
                )
            )
            if duplicate is not None:
                raise ConflictError(
                    f"A policy already exists for outcome '{outcome}'",
                    code="policy_duplicate",
                )
        row.outcome = outcome
    if "name" in data and data["name"] is not None:
        row.name = str(data["name"]).strip()
    if "enabled" in data and data["enabled"] is not None:
        row.enabled = bool(data["enabled"])
    if "min_confidence" in data and data["min_confidence"] is not None:
        row.min_confidence = Decimal(str(data["min_confidence"]))
    if "min_qualification_score" in data and data["min_qualification_score"] is not None:
        row.min_qualification_score = int(data["min_qualification_score"])
    if "target_lead_status" in data:
        row.target_lead_status = _validate_target_status(data["target_lead_status"])
    if "add_score_evidence" in data and data["add_score_evidence"] is not None:
        row.add_score_evidence = bool(data["add_score_evidence"])
    if "description" in data:
        row.description = data["description"]
    if "priority" in data and data["priority"] is not None:
        row.priority = int(data["priority"])
    for flag in (
        "auto_assign",
        "respect_existing_owner",
        "create_follow_up",
    ):
        if flag in data and data[flag] is not None:
            setattr(row, flag, bool(data[flag]))
    for minutes_field in (
        "follow_up_sla_minutes",
        "callback_sla_minutes",
        "escalation_minutes",
    ):
        if minutes_field in data and data[minutes_field] is not None:
            setattr(row, minutes_field, int(data[minutes_field]))
    await db.flush()
    await db.commit()
    await db.refresh(row)
    return row


async def delete_policy(
    db: AsyncSession, *, tenant_id: UUID, policy_id: UUID
) -> None:
    row = await get_policy(db, tenant_id=tenant_id, policy_id=policy_id)
    row.is_active = False
    await db.flush()
    await db.commit()


def _follow_up_spec(
    *,
    outcome: str,
    lead: Lead,
    policy: CrmCallAutomationPolicy,
    payload: dict[str, Any],
    now: datetime,
) -> Optional[dict[str, Any]]:
    if outcome not in FOLLOW_UP_OUTCOMES:
        return None
    call_name = lead.name or "lead"
    recommended = str(payload.get("recommended_next_action") or "").strip().lower()
    callback_at = _parse_datetime(
        payload.get("callback_at")
        or payload.get("callback_time")
        or (payload.get("context") or {}).get("callback_at")
    )
    if outcome == "callback_requested":
        due_at = (
            max(callback_at, now)
            if callback_at is not None
            else now + timedelta(minutes=policy.callback_sla_minutes)
        )
        return {
            "task_type": "callback",
            "subject": f"Call back {call_name}",
            "priority": "high",
            "due_at": due_at,
            "callback_at": callback_at,
            "notes": "Customer requested a callback during the AI call.",
        }
    if outcome == "no_answer":
        return {
            "task_type": "call_retry",
            "subject": f"Retry call for {call_name}",
            "priority": "normal",
            "due_at": now + timedelta(minutes=policy.follow_up_sla_minutes),
            "callback_at": None,
            "notes": "Lead did not answer the AI call; retry after cooldown.",
        }
    if outcome == "wrong_number":
        return {
            "task_type": "data_correction",
            "subject": f"Correct contact details for {call_name}",
            "priority": "high",
            "due_at": now + timedelta(minutes=policy.follow_up_sla_minutes),
            "callback_at": None,
            "notes": "AI call reached a wrong number; verify the lead phone number.",
        }
    if outcome == "needs_human":
        return {
            "task_type": "human_follow_up",
            "subject": f"Human follow-up for {call_name}",
            "priority": "urgent",
            "due_at": now + timedelta(minutes=policy.follow_up_sla_minutes),
            "callback_at": None,
            "notes": "AI call requires a human salesperson follow-up.",
        }
    if outcome in {"qualified", "interested"}:
        task_type = "prepare_quote" if "quot" in recommended else "sales_follow_up"
        subject = (
            f"Prepare quotation for {call_name}"
            if task_type == "prepare_quote"
            else f"Sales follow-up for {call_name}"
        )
        return {
            "task_type": task_type,
            "subject": subject,
            "priority": "high" if outcome == "qualified" else "normal",
            "due_at": now + timedelta(minutes=policy.follow_up_sla_minutes),
            "callback_at": None,
            "notes": "AI call identified a sales opportunity requiring follow-up.",
        }
    return {
        "task_type": "nurture",
        "subject": f"Nurture {call_name}",
        "priority": "low",
        "due_at": now + timedelta(minutes=policy.follow_up_sla_minutes),
        "callback_at": None,
        "notes": "Lead was not interested now; keep for future nurture.",
    }


async def _create_follow_up(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    lead: Lead,
    call_id: UUID,
    assessment_id: UUID,
    policy: CrmCallAutomationPolicy,
    payload: dict[str, Any],
    now: datetime,
    actor_id: Optional[UUID] = None,
) -> tuple[CrmCallFollowUp, bool]:
    idempotency_key = f"calling:assessment:{assessment_id}:follow_up"
    existing = await db.scalar(
        select(CrmCallFollowUp).where(
            CrmCallFollowUp.tenant_id == tenant_id,
            CrmCallFollowUp.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return existing, False
    spec = _follow_up_spec(
        outcome=str(payload.get("outcome") or "unknown").strip().lower(),
        lead=lead,
        policy=policy,
        payload=payload,
        now=now,
    )
    if spec is None:
        raise ValidationError("Outcome does not require a follow-up")
    activity = Activity(
        tenant_id=tenant_id,
        created_by_id=actor_id,
        activity_type="task",
        subject=spec["subject"],
        notes=spec["notes"],
        related_entity="lead",
        related_id=lead.id,
        due_at=spec["due_at"],
        status="planned",
        owner_id=lead.owner_id,
    )
    db.add(activity)
    await db.flush()
    row = CrmCallFollowUp(
        tenant_id=tenant_id,
        created_by_id=actor_id,
        lead_id=lead.id,
        call_id=call_id,
        assessment_id=assessment_id,
        policy_id=policy.id,
        activity_id=activity.id,
        assigned_to_id=lead.owner_id,
        task_type=spec["task_type"],
        subject=spec["subject"],
        notes=spec["notes"],
        priority=spec["priority"],
        status="open",
        due_at=spec["due_at"],
        callback_at=spec["callback_at"],
        idempotency_key=idempotency_key,
        details={
            "outcome": payload.get("outcome") or "unknown",
            "recommended_next_action": payload.get("recommended_next_action"),
            "assessment_id": str(assessment_id),
            "call_id": str(call_id),
            "policy_id": str(policy.id),
        },
    )
    db.add(row)
    await db.flush()
    return row, True


async def _record_follow_up_audit(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    lead: Lead,
    call_id: UUID,
    assessment_id: UUID,
    policy: CrmCallAutomationPolicy,
    event_key: str,
    outcome: str,
    row: CrmCallFollowUp,
    created: bool,
) -> None:
    if await _action_exists(
        db,
        tenant_id=tenant_id,
        assessment_id=assessment_id,
        action_type="follow_up",
    ):
        return
    db.add(
        CrmCallActionAudit(
            tenant_id=tenant_id,
            created_by_id=None,
            lead_id=lead.id,
            call_id=call_id,
            assessment_id=assessment_id,
            policy_id=policy.id,
            event_key=event_key,
            outcome=outcome,
            action_type="follow_up",
            status="created" if created else "deduplicated",
            details={
                "follow_up_id": str(row.id),
                "task_type": row.task_type,
                "priority": row.priority,
                "due_at": row.due_at.isoformat() if row.due_at else None,
                "assigned_to_id": str(row.assigned_to_id) if row.assigned_to_id else None,
                "deduplicated": not created,
            },
        )
    )
    await db.flush()


async def _record_assignment_audit(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    lead: Lead,
    call_id: UUID,
    assessment_id: UUID,
    policy: CrmCallAutomationPolicy,
    event_key: str,
    outcome: str,
    action: Optional[str],
    owner_id: Optional[UUID],
    strategy: Optional[str],
    pool_id: Optional[UUID],
    reason: str,
) -> None:
    if await _action_exists(
        db,
        tenant_id=tenant_id,
        assessment_id=assessment_id,
        action_type="lead_assignment",
    ):
        return
    db.add(
        CrmCallActionAudit(
            tenant_id=tenant_id,
            created_by_id=None,
            lead_id=lead.id,
            call_id=call_id,
            assessment_id=assessment_id,
            policy_id=policy.id,
            event_key=event_key,
            outcome=outcome,
            action_type="lead_assignment",
            status="applied" if owner_id is not None else "unassigned",
            reason=reason,
            details={
                "assignment_action": action,
                "owner_id": str(owner_id) if owner_id else None,
                "strategy": strategy,
                "pool_id": str(pool_id) if pool_id else None,
            },
        )
    )
    await db.flush()


async def _action_exists(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    assessment_id: UUID,
    action_type: str,
) -> Optional[CrmCallActionAudit]:
    return await db.scalar(
        select(CrmCallActionAudit).where(
            CrmCallActionAudit.tenant_id == tenant_id,
            CrmCallActionAudit.assessment_id == assessment_id,
            CrmCallActionAudit.action_type == action_type,
        )
    )


async def apply_assessment_event(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    event_key: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    assessment_id = UUID(str(payload["assessment_id"]))
    call_id = UUID(str(payload["call_id"]))
    outcome = str(payload.get("outcome") or "unknown").strip().lower()
    qualification_score = int(payload.get("qualification_score") or 0)
    confidence = float(payload.get("confidence") or 0.0)
    threshold = float(payload.get("confidence_threshold") or 0.75)
    human_reviewed = bool(payload.get("human_reviewed"))
    requires_review = bool(payload.get("requires_human_review")) and not human_reviewed
    if confidence < threshold and not human_reviewed:
        requires_review = True

    existing = await _action_exists(
        db,
        tenant_id=tenant_id,
        assessment_id=assessment_id,
        action_type="assessment_policy",
    )
    if existing is not None:
        return {
            "deduplicated": True,
            "assessment_id": str(assessment_id),
            "status": existing.status,
            "lead_id": str(existing.lead_id) if existing.lead_id else None,
        }

    raw_lead_id = payload.get("crm_lead_id")
    lead: Optional[Lead] = None
    lead_id: Optional[UUID] = None
    if raw_lead_id:
        try:
            lead_id = UUID(str(raw_lead_id))
        except (ValueError, TypeError):
            lead_id = None
    if lead_id is not None:
        lead = await db.scalar(
            select(Lead).where(Lead.id == lead_id, Lead.tenant_id == tenant_id)
        )

    if lead is None:
        audit = CrmCallActionAudit(
            tenant_id=tenant_id,
            created_by_id=None,
            lead_id=None,
            call_id=call_id,
            assessment_id=assessment_id,
            event_key=event_key,
            outcome=outcome,
            action_type="assessment_policy",
            status="skipped",
            reason="crm_lead_not_found",
            details={"event_key": event_key},
        )
        db.add(audit)
        await db.flush()
        return {
            "assessment_id": str(assessment_id),
            "status": "skipped",
            "reason": "crm_lead_not_found",
            "deduplicated": False,
        }

    evidence = await db.scalar(
        select(CrmCallScoreEvidence).where(
            CrmCallScoreEvidence.tenant_id == tenant_id,
            CrmCallScoreEvidence.assessment_id == assessment_id,
        )
    )
    if evidence is None:
        evidence = CrmCallScoreEvidence(
            tenant_id=tenant_id,
            created_by_id=None,
            lead_id=lead.id,
            call_id=call_id,
            assessment_id=assessment_id,
            outcome=outcome,
            qualification_score=qualification_score,
            confidence=Decimal(str(confidence)),
            signals=list(payload.get("signals") or []),
            requirements=list(payload.get("requirements") or []),
            objections=list(payload.get("objections") or []),
            summary=payload.get("summary"),
            recommended_next_action=payload.get("recommended_next_action"),
            added_to_score=False,
        )
        db.add(evidence)
        await db.flush()

    if requires_review:
        audit = CrmCallActionAudit(
            tenant_id=tenant_id,
            created_by_id=None,
            lead_id=lead.id,
            call_id=call_id,
            assessment_id=assessment_id,
            event_key=event_key,
            outcome=outcome,
            action_type="assessment_policy",
            status="needs_review",
            reason="assessment_confidence_below_threshold",
            score_before=lead.score,
            score_after=lead.score,
            lead_status_before=lead.status,
            lead_status_after=lead.status,
            details={
                "confidence": confidence,
                "confidence_threshold": threshold,
                "event_key": event_key,
            },
        )
        db.add(audit)
        await db.flush()
        return {
            "assessment_id": str(assessment_id),
            "lead_id": str(lead.id),
            "status": "needs_review",
            "deduplicated": False,
        }

    policy = await db.scalar(
        _tenant_policy_query(tenant_id)
        .where(
            CrmCallAutomationPolicy.outcome == outcome,
            CrmCallAutomationPolicy.enabled.is_(True),
        )
        .order_by(CrmCallAutomationPolicy.priority.desc())
        .limit(1)
    )
    if policy is None:
        audit = CrmCallActionAudit(
            tenant_id=tenant_id,
            created_by_id=None,
            lead_id=lead.id,
            call_id=call_id,
            assessment_id=assessment_id,
            event_key=event_key,
            outcome=outcome,
            action_type="assessment_policy",
            status="skipped",
            reason="policy_not_configured",
            score_before=lead.score,
            score_after=lead.score,
            lead_status_before=lead.status,
            lead_status_after=lead.status,
            details={"event_key": event_key, "outcome": outcome},
        )
        db.add(audit)
        await db.flush()
        return {
            "assessment_id": str(assessment_id),
            "lead_id": str(lead.id),
            "status": "skipped",
            "reason": "policy_not_configured",
            "deduplicated": False,
        }

    if not human_reviewed and confidence < float(policy.min_confidence):
        audit = CrmCallActionAudit(
            tenant_id=tenant_id,
            created_by_id=None,
            lead_id=lead.id,
            call_id=call_id,
            assessment_id=assessment_id,
            policy_id=policy.id,
            event_key=event_key,
            outcome=outcome,
            action_type="assessment_policy",
            status="skipped",
            reason="policy_confidence_threshold",
            score_before=lead.score,
            score_after=lead.score,
            lead_status_before=lead.status,
            lead_status_after=lead.status,
            details={
                "policy_id": str(policy.id),
                "confidence": confidence,
                "min_confidence": float(policy.min_confidence),
                "event_key": event_key,
            },
        )
        db.add(audit)
        await db.flush()
        return {
            "assessment_id": str(assessment_id),
            "lead_id": str(lead.id),
            "status": "skipped",
            "reason": "policy_confidence_threshold",
            "deduplicated": False,
        }

    if qualification_score < int(policy.min_qualification_score):
        audit = CrmCallActionAudit(
            tenant_id=tenant_id,
            created_by_id=None,
            lead_id=lead.id,
            call_id=call_id,
            assessment_id=assessment_id,
            policy_id=policy.id,
            event_key=event_key,
            outcome=outcome,
            action_type="assessment_policy",
            status="skipped",
            reason="policy_qualification_score_threshold",
            score_before=lead.score,
            score_after=lead.score,
            lead_status_before=lead.status,
            lead_status_after=lead.status,
            details={
                "policy_id": str(policy.id),
                "qualification_score": qualification_score,
                "min_qualification_score": policy.min_qualification_score,
                "event_key": event_key,
            },
        )
        db.add(audit)
        await db.flush()
        return {
            "assessment_id": str(assessment_id),
            "lead_id": str(lead.id),
            "status": "skipped",
            "reason": "policy_qualification_score_threshold",
            "deduplicated": False,
        }

    assignment_summary: Optional[dict[str, Any]] = None
    follow_up_summary: Optional[dict[str, Any]] = None
    now = _utcnow()
    if policy.auto_assign:
        assignment_reason = f"ai_calling:{outcome}"
        action, owner_id, pool = await assign_lead(
            db,
            tenant_id,
            lead,
            actor_id=None,
            reason=assignment_reason,
            respect_existing=bool(policy.respect_existing_owner),
            commit=False,
        )
        assignment_summary = {
            "action": action,
            "owner_id": str(owner_id) if owner_id else None,
            "strategy": pool.strategy if pool is not None and owner_id is not None else None,
            "pool_id": str(pool.id) if pool is not None else None,
        }
        if policy.respect_existing_owner and lead.owner_id is not None and owner_id == lead.owner_id:
            assignment_summary["strategy"] = assignment_summary["strategy"] or "existing_owner"
        await _record_assignment_audit(
            db,
            tenant_id=tenant_id,
            lead=lead,
            call_id=call_id,
            assessment_id=assessment_id,
            policy=policy,
            event_key=event_key,
            outcome=outcome,
            action=action,
            owner_id=owner_id,
            strategy=assignment_summary.get("strategy"),
            pool_id=pool.id if pool is not None else None,
            reason=assignment_reason,
        )
    if policy.create_follow_up and outcome in FOLLOW_UP_OUTCOMES:
        follow_up, created = await _create_follow_up(
            db,
            tenant_id=tenant_id,
            lead=lead,
            call_id=call_id,
            assessment_id=assessment_id,
            policy=policy,
            payload=payload,
            now=now,
        )
        await _record_follow_up_audit(
            db,
            tenant_id=tenant_id,
            lead=lead,
            call_id=call_id,
            assessment_id=assessment_id,
            policy=policy,
            event_key=event_key,
            outcome=outcome,
            row=follow_up,
            created=created,
        )
        follow_up_summary = {
            "id": str(follow_up.id),
            "task_type": follow_up.task_type,
            "due_at": follow_up.due_at.isoformat() if follow_up.due_at else None,
            "assigned_to_id": str(follow_up.assigned_to_id)
            if follow_up.assigned_to_id
            else None,
        }

    score_before = int(lead.score or 0)
    lead_status_before = lead.status
    if policy.add_score_evidence:
        evidence.added_to_score = True
        await rescore_lead(
            db,
            lead,
            source_event_id=f"calling:assessment:{assessment_id}",
            commit=False,
        )
        await db.flush()
    score_after = int(lead.score or 0)

    status_changed = False
    transition_reason = None
    if policy.target_lead_status and lead.status != policy.target_lead_status:
        if lead.status in PROTECTED_LEAD_STATUSES:
            transition_reason = "lead_status_protected"
        else:
            lead.status = policy.target_lead_status
            status_changed = True
    lead_status_after = lead.status
    await db.flush()

    audit = CrmCallActionAudit(
        tenant_id=tenant_id,
        created_by_id=None,
        lead_id=lead.id,
        call_id=call_id,
        assessment_id=assessment_id,
        policy_id=policy.id,
        event_key=event_key,
        outcome=outcome,
        action_type="assessment_policy",
        status="applied",
        reason=transition_reason,
        score_before=score_before,
        score_after=score_after,
        lead_status_before=lead_status_before,
        lead_status_after=lead_status_after,
        details={
            "policy_id": str(policy.id),
            "policy_name": policy.name,
            "outcome": outcome,
            "qualification_score": qualification_score,
            "confidence": confidence,
            "human_reviewed": human_reviewed,
            "score_evidence_id": str(evidence.id),
            "score_evidence_added": bool(policy.add_score_evidence),
            "score_changed": score_after != score_before,
            "status_changed": status_changed,
            "assignment": assignment_summary,
            "follow_up": follow_up_summary,
            "event_key": event_key,
        },
    )
    db.add(audit)
    await db.flush()
    return {
        "assessment_id": str(assessment_id),
        "lead_id": str(lead.id),
        "status": "applied",
        "score_before": score_before,
        "score_after": score_after,
        "lead_status_before": lead_status_before,
        "lead_status_after": lead_status_after,
        "policy_id": str(policy.id),
        "assignment": assignment_summary,
        "follow_up": follow_up_summary,
        "deduplicated": False,
    }


async def list_action_audits(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    lead_id: Optional[UUID] = None,
    call_id: Optional[UUID] = None,
    limit: int = 200,
) -> list[CrmCallActionAudit]:
    stmt = select(CrmCallActionAudit).where(CrmCallActionAudit.tenant_id == tenant_id)
    if lead_id is not None:
        stmt = stmt.where(CrmCallActionAudit.lead_id == lead_id)
    if call_id is not None:
        stmt = stmt.where(CrmCallActionAudit.call_id == call_id)
    return list(
        (
            await db.scalars(
                stmt.order_by(CrmCallActionAudit.created_at.desc()).limit(limit)
            )
        ).all()
    )


async def action_stats(db: AsyncSession, *, tenant_id: UUID) -> dict[str, int]:
    rows = list(
        (
            await db.scalars(
                select(CrmCallActionAudit).where(CrmCallActionAudit.tenant_id == tenant_id)
            )
        ).all()
    )
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
    return counts


async def list_follow_ups(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    lead_id: Optional[UUID] = None,
    call_id: Optional[UUID] = None,
    status: Optional[str] = None,
    assigned_to_id: Optional[UUID] = None,
    limit: int = 200,
) -> list[CrmCallFollowUp]:
    stmt = select(CrmCallFollowUp).where(
        CrmCallFollowUp.tenant_id == tenant_id,
        CrmCallFollowUp.is_active.is_(True),
    )
    if lead_id is not None:
        stmt = stmt.where(CrmCallFollowUp.lead_id == lead_id)
    if call_id is not None:
        stmt = stmt.where(CrmCallFollowUp.call_id == call_id)
    if status is not None:
        stmt = stmt.where(CrmCallFollowUp.status == status)
    if assigned_to_id is not None:
        stmt = stmt.where(CrmCallFollowUp.assigned_to_id == assigned_to_id)
    return list(
        (
            await db.scalars(
                stmt.order_by(CrmCallFollowUp.due_at.asc()).limit(limit)
            )
        ).all()
    )


async def get_follow_up(
    db: AsyncSession, *, tenant_id: UUID, follow_up_id: UUID
) -> CrmCallFollowUp:
    row = await db.scalar(
        select(CrmCallFollowUp).where(
            CrmCallFollowUp.tenant_id == tenant_id,
            CrmCallFollowUp.id == follow_up_id,
            CrmCallFollowUp.is_active.is_(True),
        )
    )
    if row is None:
        raise NotFoundError("Call follow-up not found")
    return row


async def update_follow_up(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    follow_up_id: UUID,
    status: Optional[str] = None,
    priority: Optional[str] = None,
    assigned_to_id: Optional[UUID] = None,
    update_assignment: bool = False,
    actor_id: Optional[UUID] = None,
) -> CrmCallFollowUp:
    row = await get_follow_up(db, tenant_id=tenant_id, follow_up_id=follow_up_id)
    now = _utcnow()
    if priority is not None:
        cleaned_priority = priority.strip().lower()
        if cleaned_priority not in ALLOWED_FOLLOW_UP_PRIORITIES:
            raise ValidationError(
                "Unsupported follow-up priority",
                extra={"allowed": sorted(ALLOWED_FOLLOW_UP_PRIORITIES)},
            )
        row.priority = cleaned_priority
    if update_assignment:
        if assigned_to_id is not None:
            owner = await db.scalar(
                select(User).where(
                    User.id == assigned_to_id,
                    User.tenant_id == tenant_id,
                    User.is_active.is_(True),
                )
            )
            if owner is None:
                raise ValidationError(
                    "Follow-up owner must be an active user in this tenant"
                )
        row.assigned_to_id = assigned_to_id
    if status is not None:
        cleaned_status = status.strip().lower()
        if cleaned_status not in ALLOWED_FOLLOW_UP_STATUSES:
            raise ValidationError(
                "Unsupported follow-up status",
                extra={"allowed": sorted(ALLOWED_FOLLOW_UP_STATUSES)},
            )
        row.status = cleaned_status
        if cleaned_status == "completed":
            row.completed_at = now
        elif cleaned_status == "escalated":
            row.escalated_at = row.escalated_at or now
            row.completed_at = None
        else:
            row.completed_at = None
            row.escalated_at = None
        if row.activity_id is not None:
            activity = await db.scalar(
                select(Activity).where(
                    Activity.tenant_id == tenant_id,
                    Activity.id == row.activity_id,
                )
            )
            if activity is not None:
                if cleaned_status == "completed":
                    activity.completed = True
                    activity.status = "completed"
                    activity.completed_at = now
                elif cleaned_status == "cancelled":
                    activity.status = "cancelled"
                    activity.cancelled_at = now
                else:
                    activity.completed = False
                    activity.status = "planned"
                    activity.completed_at = None
                    activity.cancelled_at = None
    if update_assignment and row.activity_id is not None:
        activity = await db.scalar(
            select(Activity).where(
                Activity.tenant_id == tenant_id,
                Activity.id == row.activity_id,
            )
        )
        if activity is not None:
            activity.owner_id = row.assigned_to_id
    row.updated_at = now
    if actor_id is not None:
        row.details = {**(row.details or {}), "last_updated_by": str(actor_id)}
    await db.commit()
    await db.refresh(row)
    return row


async def process_follow_up_escalations(
    db: AsyncSession,
    tenant_id: UUID,
    *,
    now: Optional[datetime] = None,
    limit: int = 100,
) -> int:
    now = now or _utcnow()
    statement = (
        select(CrmCallFollowUp)
        .where(
            CrmCallFollowUp.tenant_id == tenant_id,
            CrmCallFollowUp.is_active.is_(True),
            CrmCallFollowUp.status.in_(("open", "in_progress")),
            CrmCallFollowUp.escalated_at.is_(None),
            CrmCallFollowUp.due_at <= now,
        )
        .order_by(CrmCallFollowUp.due_at.asc())
        .limit(limit)
    )
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        statement = statement.with_for_update(skip_locked=True)
    rows = list((await db.scalars(statement)).all())
    escalated = 0
    for row in rows:
        policy = (
            await db.get(CrmCallAutomationPolicy, row.policy_id)
            if row.policy_id is not None
            else None
        )
        overdue_minutes = int((now - _as_utc(row.due_at)).total_seconds() // 60)
        threshold = int(policy.escalation_minutes) if policy is not None else 120
        if overdue_minutes < max(0, threshold):
            continue
        row.status = "escalated"
        row.escalated_at = now
        row.updated_at = now
        lead = await db.scalar(
            select(Lead).where(Lead.tenant_id == tenant_id, Lead.id == row.lead_id)
        )
        if lead is not None:
            db.add(
                Activity(
                    tenant_id=tenant_id,
                    created_by_id=None,
                    activity_type="task",
                    subject=f"Call follow-up SLA escalation: {lead.name}",
                    notes=f"Follow-up '{row.subject}' breached SLA and requires manager attention.",
                    related_entity="lead",
                    related_id=lead.id,
                    due_at=now,
                    status="planned",
                    owner_id=lead.owner_id,
                )
            )
            await enqueue_outbox(
                db,
                tenant_id,
                "lead.call_followup_sla_breached",
                entity_type="Lead",
                entity_id=lead.id,
                payload={
                    "lead_id": str(lead.id),
                    "follow_up_id": str(row.id),
                    "call_id": str(row.call_id) if row.call_id else None,
                    "assessment_id": str(row.assessment_id),
                    "task_type": row.task_type,
                    "due_at": row.due_at.isoformat(),
                    "escalated_at": now.isoformat(),
                },
            )
        escalated += 1
    if rows:
        await db.commit()
    return escalated


async def process_due_follow_up_escalations(
    db: AsyncSession, *, limit_per_tenant: int = 100
) -> int:
    now = _utcnow()
    tenant_ids = list(
        (
            await db.scalars(
                select(CrmCallFollowUp.tenant_id)
                .where(
                    CrmCallFollowUp.is_active.is_(True),
                    CrmCallFollowUp.status.in_(("open", "in_progress")),
                    CrmCallFollowUp.escalated_at.is_(None),
                    CrmCallFollowUp.due_at <= now,
                )
                .distinct()
            )
        ).all()
    )
    escalated = 0
    for tenant_id in tenant_ids:
        escalated += await process_follow_up_escalations(
            db,
            tenant_id,
            now=now,
            limit=limit_per_tenant,
        )
    return escalated
