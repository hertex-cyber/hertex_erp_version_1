from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ValidationError
from app.modules.hr.models import (
    Application,
    Candidate,
    Employee,
    Interview,
    Offer,
    RecruitmentActivity,
    Requisition,
)
from app.modules.hr.outbox import enqueue_event
from app.modules.hr.state_machines import can_transition, next_state
from app.modules.hr.statutory import money
from app.modules.identity.models import User
from app.modules.settings.numbering import document_number

NOTIFICATION_CHANNELS = ("email", "whatsapp", "phone", "sms")


async def _number(
    db: AsyncSession,
    user: User,
    *,
    key: str,
    tenant_id: Any,
    document_type: str,
    document_id: Any,
    idempotency_key: str,
) -> str:
    return await document_number(
        db,
        key=key,
        tenant_id=tenant_id,
        user=user,
        document_type=document_type,
        document_id=document_id,
        idempotency_key=idempotency_key,
    )


async def submit_requisition(
    db: AsyncSession, user: User, requisition: Requisition
) -> Requisition:
    if requisition.status == "approval_pending":
        return requisition
    if not can_transition("Requisition", requisition.status, "submit"):
        raise ConflictError("Only draft requisitions can be submitted")
    requisition.status = next_state("Requisition", requisition.status, "submit")
    requisition.version += 1
    await db.flush()
    await enqueue_event(
        db,
        user,
        "recruitment.requisition.submitted",
        "Requisition",
        requisition.id,
        {"requisition_id": str(requisition.id), "role_title": requisition.role_title},
        idempotency_key=f"requisition.submitted:{requisition.id}",
        correlation_id=requisition.number,
    )
    return requisition


async def decide_requisition(
    db: AsyncSession, user: User, requisition: Requisition, *, approve: bool, reason: str | None = None
) -> Requisition:
    event = "approve" if approve else "reject"
    if not can_transition("Requisition", requisition.status, event):
        raise ConflictError("Only pending requisitions can be decided")
    requisition.status = next_state("Requisition", requisition.status, event)
    if approve:
        requisition.approved_by_id = user.id
        requisition.approved_at = datetime.now(timezone.utc)
    requisition.version += 1
    await db.flush()
    await enqueue_event(
        db,
        user,
        f"recruitment.requisition.{'approved' if approve else 'rejected'}",
        "Requisition",
        requisition.id,
        {"requisition_id": str(requisition.id), "reason": reason},
        idempotency_key=f"requisition.decided:{requisition.id}:{event}",
        correlation_id=requisition.number,
    )
    return requisition


async def publish_requisition(
    db: AsyncSession, user: User, requisition: Requisition
) -> Requisition:
    if requisition.status == "published":
        return requisition
    if not can_transition("Requisition", requisition.status, "publish"):
        raise ConflictError("Only approved requisitions can be published")
    if requisition.number is None and requisition.tenant_id is not None:
        requisition.number = await _number(
            db,
            user,
            key="hr_requisition",
            tenant_id=requisition.tenant_id,
            document_type="Requisition",
            document_id=requisition.id,
            idempotency_key=f"requisition:{requisition.id}",
        )
    requisition.status = next_state("Requisition", requisition.status, "publish")
    requisition.version += 1
    await db.flush()
    return requisition


async def assign_application_stage(
    db: AsyncSession, user: User, application: Application, payload: Any
) -> Application:
    stages = await _stages(db, application.tenant_id, payload.stage_id)
    stage = stages.get(str(payload.stage_id))
    if stage is None:
        raise ValidationError("Pipeline stage not found")
    application.stage_id = payload.stage_id
    if payload.rating is not None:
        application.rating = money(payload.rating)
    if payload.rejection_reason:
        application.rejection_reason = payload.rejection_reason
    application.version += 1
    target_map = {
        "sourced": "sourced",
        "applied": "applied",
        "screening": "screening",
        "interview": "interview",
        "offer": "offer",
        "accepted": "accepted",
    }
    target = target_map.get(stage.code)
    if target and application.status != target and can_transition("Application", application.status, _event_for(target)):
        application.status = next_state(
            "Application", application.status, _event_for(target)
        )
    await db.flush()
    await enqueue_event(
        db,
        user,
        "recruitment.application.stage_changed",
        "Application",
        application.id,
        {
            "application_id": str(application.id),
            "stage": stage.code,
            "status": application.status,
        },
        idempotency_key=f"application.stage:{application.id}:{stage.code}:{application.version}",
    )
    return application


def _event_for(status: str) -> str:
    return {
        "applied": "apply",
        "screening": "screen",
        "interview": "advance",
        "offer": "offer",
        "declined": "decline",
        "expired": "expire",
        "accepted": "accept",
        "rejected": "reject",
    }.get(status, "")


async def _stages(db: AsyncSession, tenant_id: Any, stage_id: Any | None = None) -> dict[str, Any]:
    from app.modules.hr.models import PipelineStage

    stmt = select(PipelineStage).where(PipelineStage.tenant_id == tenant_id)
    if stage_id is not None:
        stmt = stmt.where(PipelineStage.id == stage_id)
    return {str(row.id): row for row in (await db.scalars(stmt)).all()}


async def score_interview(
    db: AsyncSession, user: User, interview: Interview, payload: Any
) -> Interview:
    interview.scorecard_json = payload.scorecard_json
    interview.feedback_json = payload.scorecard_json
    interview.status = "completed"
    await db.flush()
    await enqueue_event(
        db,
        user,
        "recruitment.interview.scorecard_submitted",
        "Interview",
        interview.id,
        {"interview_id": str(interview.id), "application_id": str(interview.application_id)},
        idempotency_key=f"interview.scorecard:{interview.id}",
    )
    return interview


async def create_offer(db: AsyncSession, user: User, application: Application, payload: Any) -> Offer:
    if application.status not in ("interview", "offer"):
        raise ConflictError("Offers require an interview-stage application")
    offer = Offer(
        tenant_id=application.tenant_id,
        created_by_id=user.id,
        application_id=application.id,
        salary_json=payload.salary_json,
        effective_date=payload.effective_date,
        status="draft",
    )
    db.add(offer)
    await db.flush()
    if application.tenant_id is not None:
        offer.number = await _number(
            db,
            user,
            key="hr_offer",
            tenant_id=application.tenant_id,
            document_type="Offer",
            document_id=offer.id,
            idempotency_key=f"offer:{offer.id}",
        )
    if application.status == "interview":
        application.status = next_state("Application", application.status, "offer")
    await db.flush()
    return offer


async def decide_offer(
    db: AsyncSession, user: User, offer: Offer, *, approve: bool, reason: str | None = None
) -> Offer:
    event = "approve" if approve else "decline"
    if not can_transition("Offer", offer.status, event):
        raise ConflictError("Only pending offers can be approved")
    offer.status = next_state("Offer", offer.status, event)
    if approve:
        offer.approved_by_id = user.id
    offer.version += 1
    await db.flush()
    await enqueue_event(
        db,
        user,
        f"recruitment.offer.{'approved' if approve else 'declined'}",
        "Offer",
        offer.id,
        {"offer_id": str(offer.id), "reason": reason},
        idempotency_key=f"offer.decision:{offer.id}:{event}",
        correlation_id=offer.number,
    )
    return offer


async def send_offer(db: AsyncSession, user: User, offer: Offer) -> Offer:
    if not can_transition("Offer", offer.status, "send"):
        raise ConflictError("Only approved offers can be sent")
    offer.status = next_state("Offer", offer.status, "send")
    offer.sent_at = datetime.now(timezone.utc)
    offer.version += 1
    await db.flush()
    return offer


async def accept_offer(
    db: AsyncSession, user: User, offer: Offer, *, employee_code: str | None, date_of_joining: date | None
) -> tuple[Offer, Employee]:
    if offer.status == "accepted" and offer.employee_id is not None:
        employee = await db.get(Employee, offer.employee_id)
        if employee is None:
            raise ValidationError("Offer employee link is missing")
        return offer, employee
    if not can_transition("Offer", offer.status, "accept"):
        raise ConflictError("Only sent offers can be accepted")
    application = await db.get(Application, offer.application_id)
    if application is None:
        raise ValidationError("Offer application is missing")
    candidate = await db.get(Candidate, application.candidate_id)
    if candidate is None:
        raise ValidationError("Offer candidate is missing")
    if offer.tenant_id is None:
        raise ConflictError("Offer must belong to a tenant")
    code = employee_code or f"EMP-{str(offer.id)[:8].upper()}"
    exists = await db.scalar(
        select(Employee).where(
            Employee.tenant_id == offer.tenant_id,
            Employee.employee_code == code,
        )
    )
    if exists is not None:
        raise ConflictError("Employee code already exists")
    salary = money((offer.salary_json or {}).get("gross_monthly", 0))
    employee = Employee(
        tenant_id=offer.tenant_id,
        created_by_id=user.id,
        employee_code=code,
        first_name=candidate.first_name,
        last_name=candidate.last_name or "",
        email=candidate.email,
        phone=candidate.phone,
        salary=salary,
        date_of_joining=date_of_joining,
        status="draft",
        employment_type="full_time",
    )
    db.add(employee)
    await db.flush()
    offer.status = next_state("Offer", offer.status, "accept")
    offer.accepted_at = datetime.now(timezone.utc)
    offer.employee_id = employee.id
    offer.version += 1
    application.status = next_state("Application", "offer", "accept")
    application.version += 1
    candidate.status = "accepted"
    candidate.version += 1
    await db.flush()
    await enqueue_event(
        db,
        user,
        "employee.onboarded",
        "Employee",
        employee.id,
        {
            "tenant_id": str(employee.tenant_id) if employee.tenant_id else None,
            "employee_id": str(employee.id),
            "offer_id": str(offer.id),
            "user_id": str(user.id),
            "status": employee.status,
        },
        correlation_id=offer.number,
        immediate=True,
    )
    await enqueue_event(
        db,
        user,
        "recruitment.offer.accepted",
        "Offer",
        offer.id,
        {"offer_id": str(offer.id), "employee_id": str(employee.id)},
        idempotency_key=f"offer.accepted:{offer.id}",
        correlation_id=offer.number,
    )
    return offer, employee


async def record_notification(
    db: AsyncSession, user: User, payload: Any
) -> RecruitmentActivity:
    channel = payload.channel.lower()
    if channel not in NOTIFICATION_CHANNELS:
        raise ValidationError(f"Unsupported notification channel: {payload.channel}")
    if channel == "whatsapp":
        candidate = await db.get(Candidate, payload.candidate_id) if payload.candidate_id else None
        if candidate is not None and not candidate.whatsapp_opt_in:
            raise ConflictError("Candidate has not opted in to WhatsApp")
    activity = RecruitmentActivity(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        candidate_id=payload.candidate_id,
        application_id=payload.application_id,
        channel=channel,
        direction="outbound",
        template_code=payload.template,
        message_id=None,
        sent_at=datetime.now(timezone.utc),
        status="sent",
        owner_id=user.id,
    )
    db.add(activity)
    await db.flush()
    await enqueue_event(
        db,
        user,
        "recruitment.notification.requested",
        "RecruitmentActivity",
        activity.id,
        {
            "channel": channel,
            "to": payload.to,
            "purpose": payload.purpose,
            "template": payload.template,
        },
        idempotency_key=f"notification:{activity.id}",
    )
    return activity
