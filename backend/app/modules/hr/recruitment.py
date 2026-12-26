from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.modules.hr.models import (
    Application,
    Candidate,
    Employee,
    Interview,
    Offer,
    PipelineStage,
    RecruitmentActivity,
    Requisition,
)
from app.modules.hr.outbox import enqueue_event
from app.modules.hr.state_machines import can_transition, next_state
from app.modules.hr.statutory import money
from app.modules.identity.models import User
from app.modules.settings.numbering import document_number

NOTIFICATION_CHANNELS = ("email", "whatsapp", "phone", "sms")


async def _require_candidate_consent(candidate: Candidate, *, whatsapp: bool = False) -> None:
    if candidate.consent_status != "granted" or candidate.consent_at is None:
        raise ConflictError(
            "Candidate consent is required before processing recruitment data",
            code="hr.candidate.consent_required",
        )
    if whatsapp and not candidate.whatsapp_opt_in:
        raise ConflictError("Candidate has not opted in to WhatsApp")


async def create_candidate(db: AsyncSession, user: User, payload: Any) -> Candidate:
    data = payload.model_dump(exclude_unset=True)
    consent_status = data.get("consent_status", "not_captured")
    if consent_status == "not_captured" and data.get("whatsapp_opt_in") is True:
        data["consent_status"] = "granted"
        consent_status = "granted"
    if consent_status == "granted":
        if data.get("consent_at") is None:
            data["consent_at"] = datetime.now(timezone.utc)
        if not data.get("consent_text"):
            data["consent_text"] = "Candidate consented to recruitment processing"
        if not data.get("dpdp_notice_version"):
            data["dpdp_notice_version"] = "1.0"
    candidate = Candidate(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        owner_id=user.id,
        **data,
    )
    db.add(candidate)
    await db.flush()
    return candidate


async def create_application(db: AsyncSession, user: User, payload: Any) -> Application:
    candidate = await db.scalar(
        select(Candidate).where(
            Candidate.id == payload.candidate_id,
            Candidate.tenant_id == user.tenant_id,
        )
    )
    if candidate is None:
        raise ValidationError("Candidate not found in this tenant")
    await _require_candidate_consent(candidate)
    requisition = await db.scalar(
        select(Requisition).where(
            Requisition.id == payload.requisition_id,
            Requisition.tenant_id == user.tenant_id,
        )
    )
    if requisition is None:
        raise ValidationError("Requisition not found in this tenant")
    if requisition.status not in ("published", "approved"):
        raise ConflictError("Applications require a published requisition")
    status = payload.status or "sourced"
    stage = None
    if payload.stage_id is not None:
        stage = await db.scalar(
            select(PipelineStage).where(
                PipelineStage.id == payload.stage_id,
                PipelineStage.tenant_id == user.tenant_id,
            )
        )
        if stage is None or (stage.requisition_id and stage.requisition_id != requisition.id):
            raise ValidationError("Pipeline stage not found for requisition")
    elif status != "sourced":
        stage = await db.scalar(
            select(PipelineStage).where(
                PipelineStage.tenant_id == user.tenant_id,
                PipelineStage.code == status,
                PipelineStage.requisition_id.is_(None) | (PipelineStage.requisition_id == requisition.id),
            )
        )
    now = datetime.now(timezone.utc)
    sla_due_at = now + timedelta(hours=(stage.sla_hours if stage and stage.sla_hours else 48))
    application = Application(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        candidate_id=candidate.id,
        requisition_id=requisition.id,
        stage_id=stage.id if stage else None,
        source=payload.source or candidate.source,
        applied_at=now,
        sla_due_at=sla_due_at,
        status=status,
    )
    db.add(application)
    if candidate.status == "sourced":
        candidate.status = "applied"
        candidate.version += 1
    await db.flush()
    await enqueue_event(
        db,
        user,
        "recruitment.application.created",
        "Application",
        application.id,
        {
            "application_id": str(application.id),
            "candidate_id": str(candidate.id),
            "requisition_id": str(requisition.id),
            "status": application.status,
        },
        idempotency_key=f"application.created:{application.id}",
    )
    return application


def _interviewer_ids(value: Any) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, dict):
        result: set[str] = set()
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                result |= _interviewer_ids(item)
            else:
                result.add(str(item))
        return result
    if isinstance(value, (list, tuple, set)):
        result = set()
        for item in value:
            if isinstance(item, (dict, list)):
                result |= _interviewer_ids(item)
            else:
                result.add(str(item))
        return result
    return {str(value)}


async def _assert_interview_available(
    db: AsyncSession,
    tenant_id: Any,
    *,
    scheduled_at: datetime,
    duration_minutes: int,
    interviewer_ids: Any,
    exclude_id: Any = None,
) -> None:
    if scheduled_at.tzinfo is None:
        scheduled_at = scheduled_at.replace(tzinfo=timezone.utc)
    requested = _interviewer_ids(interviewer_ids)
    if not requested:
        return
    start = scheduled_at - timedelta(hours=12)
    end = scheduled_at + timedelta(hours=12)
    stmt = select(Interview).where(
        Interview.tenant_id == tenant_id,
        Interview.status == "scheduled",
        Interview.scheduled_at >= start,
        Interview.scheduled_at <= end,
    )
    if exclude_id is not None:
        stmt = stmt.where(Interview.id != exclude_id)
    new_end = scheduled_at + timedelta(minutes=duration_minutes)
    for existing in (await db.scalars(stmt)).all():
        existing_start = existing.scheduled_at
        if existing_start.tzinfo is None:
            existing_start = existing_start.replace(tzinfo=timezone.utc)
        existing_end = existing_start + timedelta(minutes=existing.duration_minutes or 30)
        if scheduled_at < existing_end and existing_start < new_end:
            if requested & _interviewer_ids(existing.interviewer_ids):
                raise ConflictError("Interviewer is already booked for this time slot")


async def schedule_interview(
    db: AsyncSession, user: User, payload: Any
) -> Interview:
    application = await db.scalar(
        select(Application).where(
            Application.id == payload.application_id,
            Application.tenant_id == user.tenant_id,
        )
    )
    if application is None:
        raise ValidationError("Application not found in this tenant")
    if application.status in ("accepted", "declined", "expired", "rejected"):
        raise ConflictError("Cannot schedule an interview for a closed application")
    candidate = await db.get(Candidate, application.candidate_id)
    if candidate is None:
        raise ValidationError("Candidate is missing")
    await _require_candidate_consent(candidate)
    await _assert_interview_available(
        db,
        user.tenant_id,
        scheduled_at=payload.scheduled_at,
        duration_minutes=payload.duration_minutes,
        interviewer_ids=payload.interviewer_ids,
    )
    if application.status in ("sourced", "applied", "screening"):
        for target in ("applied", "screening", "interview"):
            if application.status == target:
                continue
            event = _event_for(target)
            if can_transition("Application", application.status, event):
                application.status = next_state("Application", application.status, event)
            else:
                break
    elif application.status != "interview":
        raise ConflictError("Application is not ready for an interview")
    interview = Interview(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        application_id=application.id,
        scheduled_at=payload.scheduled_at,
        duration_minutes=payload.duration_minutes,
        interviewer_ids=payload.interviewer_ids,
        mode=payload.mode,
        location_or_link=payload.location_or_link,
        timezone=getattr(payload, "timezone", None),
        status="scheduled",
    )
    db.add(interview)
    application.version += 1
    await db.flush()
    await enqueue_event(
        db,
        user,
        "recruitment.interview.scheduled",
        "Interview",
        interview.id,
        {
            "interview_id": str(interview.id),
            "application_id": str(application.id),
            "scheduled_at": interview.scheduled_at.isoformat(),
        },
        idempotency_key=f"interview.scheduled:{interview.id}",
    )
    return interview


async def reject_application(
    db: AsyncSession, user: User, application: Application, *, reason: str | None = None
) -> Application:
    if application.status == "rejected":
        return application
    if application.status in ("accepted", "declined", "expired", "rejected"):
        raise ConflictError("Application is already closed")
    if not can_transition("Application", application.status, "reject"):
        for event in ("apply", "screen"):
            if can_transition("Application", application.status, event):
                application.status = next_state("Application", application.status, event)
    if not can_transition("Application", application.status, "reject"):
        raise ConflictError("Application cannot be rejected from its current status")
    application.status = next_state("Application", application.status, "reject")
    application.rejection_reason = reason
    application.version += 1
    await db.flush()
    return application


async def decline_offer(
    db: AsyncSession, user: User, offer: Offer, *, reason: str | None = None
) -> Offer:
    if offer.status == "declined":
        return offer
    if not can_transition("Offer", offer.status, "decline"):
        raise ConflictError("Only sent offers can be declined")
    offer.status = next_state("Offer", offer.status, "decline")
    offer.declined_at = datetime.now(timezone.utc)
    if reason:
        offer.rejection_reason = reason
    offer.version += 1
    application = await db.get(Application, offer.application_id)
    if application is not None and application.status == "offer":
        application.status = next_state("Application", application.status, "decline")
        application.version += 1
    await db.flush()
    await enqueue_event(
        db,
        user,
        "recruitment.offer.declined",
        "Offer",
        offer.id,
        {"offer_id": str(offer.id), "reason": reason},
        idempotency_key=f"offer.declined:{offer.id}",
        correlation_id=offer.number,
    )
    return offer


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
    candidate = await db.get(Candidate, application.candidate_id)
    if candidate is None:
        raise ValidationError("Candidate is missing")
    await _require_candidate_consent(candidate)
    gross = money((payload.salary_json or {}).get("gross_monthly", 0))
    if gross <= 0:
        raise ValidationError("Offer gross monthly salary must be positive")
    requisition = await db.get(Requisition, application.requisition_id)
    if requisition is not None:
        if requisition.budget_min is not None and gross < money(requisition.budget_min):
            raise ValidationError("Offer salary is below the requisition budget minimum")
        if requisition.budget_max is not None and gross > money(requisition.budget_max):
            raise ValidationError("Offer salary exceeds the requisition budget maximum")
    expires_at = getattr(payload, "expires_at", None)
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise ValidationError("Offer expiry must be in the future")
    offer = Offer(
        tenant_id=application.tenant_id,
        created_by_id=user.id,
        application_id=application.id,
        salary_json=payload.salary_json,
        effective_date=payload.effective_date,
        expires_at=expires_at,
        esignature_reference=getattr(payload, "esignature_reference", None),
        document_id=getattr(payload, "document_id", None),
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
    if approve:
        event = "approve"
    elif offer.status == "pending_approval":
        event = "reject"
    else:
        event = "decline"
    if not can_transition("Offer", offer.status, event):
        raise ConflictError("Only pending offers can be approved or rejected")
    offer.status = next_state("Offer", offer.status, event)
    if approve:
        offer.approved_by_id = user.id
    if event in ("reject", "decline"):
        offer.declined_at = datetime.now(timezone.utc)
        if reason:
            offer.rejection_reason = reason
    offer.version += 1
    await db.flush()
    event_status = {"approve": "approved", "reject": "rejected", "decline": "declined"}[event]
    await enqueue_event(
        db,
        user,
        f"recruitment.offer.{event_status}",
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
    if offer.esign_status == "requested":
        raise ConflictError("Offer e-signature is still pending")
    if offer.esign_status == "declined":
        raise ConflictError("Offer e-signature was declined")
    if offer.expires_at is not None:
        expires_at = offer.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise ConflictError("Expired offers cannot be sent")
    offer.status = next_state("Offer", offer.status, "send")
    offer.sent_at = datetime.now(timezone.utc)
    offer.version += 1
    await db.flush()
    return offer


async def request_esign(
    db: AsyncSession, user: User, offer: Offer, payload: Any
) -> Offer:
    if offer.status not in ("approved", "sent"):
        raise ConflictError("Only approved or sent offers can request e-signature")
    if offer.esign_status == "requested":
        raise ConflictError("Offer e-signature was already requested")
    if offer.esign_status == "signed":
        raise ConflictError("Offer is already signed")
    if offer.esign_status == "declined":
        raise ConflictError("Declined offer e-signature cannot be re-requested")
    application = await db.get(Application, offer.application_id)
    if application is None:
        raise ValidationError("Offer application is missing")
    candidate = await db.get(Candidate, application.candidate_id)
    if candidate is None:
        raise ValidationError("Offer candidate is missing")
    await _require_candidate_consent(candidate)
    sign_url = (payload.sign_url or "").strip() or None
    now = datetime.now(timezone.utc)
    reference = offer.esignature_reference or f"ESIGN-{offer.number or str(offer.id)[:8]}-{uuid4().hex[:12].upper()}"
    offer.esignature_reference = reference
    offer.esign_provider = payload.provider.strip()
    offer.esign_status = "requested"
    offer.esign_sign_url = sign_url
    offer.esign_requested_at = now
    offer.esign_completed_at = None
    offer.esign_declined_reason = None
    offer.version += 1
    await db.flush()
    await enqueue_event(
        db,
        user,
        "recruitment.offer.esign_requested",
        "Offer",
        offer.id,
        {
            "offer_id": str(offer.id),
            "offer_number": offer.number,
            "reference": reference,
            "provider": offer.esign_provider,
            "sign_url": sign_url,
        },
        idempotency_key=f"offer.esign.request:{reference}",
        correlation_id=offer.number,
    )
    if payload.notify_candidate and candidate.email:
        signing_link = sign_url or reference
        await record_notification(
            db,
            user,
            SimpleNamespace(
                channel="email",
                to=candidate.email,
                body=f"Please review and sign your offer {offer.number or ''} using {signing_link}.",
                template="offer_esign_request",
                purpose="offer_esign",
                candidate_id=candidate.id,
                application_id=application.id,
            ),
        )
    return offer


async def handle_esign_callback(
    db: AsyncSession, payload: Any, *, user: User | None = None
) -> Offer:
    reference = payload.reference.strip()
    stmt = select(Offer).where(Offer.esignature_reference == reference)
    if user is not None and user.tenant_id and not user.is_superuser:
        stmt = stmt.where(Offer.tenant_id == user.tenant_id)
    offer = await db.scalar(stmt)
    if offer is None:
        raise NotFoundError("Unknown e-signature reference")
    if offer.esign_status == "signed" and payload.event == "signed":
        return offer
    if offer.esign_status in ("signed", "declined"):
        raise ConflictError(f"Offer e-signature is already {offer.esign_status}")
    if offer.esign_status != "requested":
        raise ConflictError("Offer e-signature was not requested")
    actor = user or await db.get(User, offer.created_by_id)
    if actor is None:
        raise ValidationError("Offer actor is missing for e-signature callback")
    now = datetime.now(timezone.utc)
    offer.esign_status = "signed" if payload.event == "signed" else "declined"
    offer.esign_completed_at = now if payload.event == "signed" else None
    offer.esign_declined_reason = (
        (payload.reason or "Declined by signer") if payload.event == "declined" else None
    )
    offer.version += 1
    await db.flush()
    event_name = (
        "recruitment.offer.esign_completed"
        if payload.event == "signed"
        else "recruitment.offer.esign_declined"
    )
    await enqueue_event(
        db,
        actor,
        event_name,
        "Offer",
        offer.id,
        {
            "offer_id": str(offer.id),
            "offer_number": offer.number,
            "reference": reference,
            "provider": offer.esign_provider,
            "signer_name": payload.signer_name,
            "reason": offer.esign_declined_reason,
        },
        idempotency_key=f"offer.esign.callback:{reference}:{payload.event}",
        correlation_id=offer.number,
    )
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
    if offer.esign_status == "requested":
        raise ConflictError("Offer e-signature is still pending")
    if offer.esign_status == "declined":
        raise ConflictError("Offer e-signature was declined")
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
    if not payload.to or not payload.to.strip():
        raise ValidationError("Notification recipient is required")
    candidate = None
    if payload.candidate_id:
        candidate = await db.scalar(
            select(Candidate).where(
                Candidate.id == payload.candidate_id,
                Candidate.tenant_id == user.tenant_id,
            )
        )
        if candidate is None:
            raise ValidationError("Candidate not found in this tenant")
        await _require_candidate_consent(candidate, whatsapp=channel == "whatsapp")
    if payload.application_id:
        application = await db.scalar(
            select(Application).where(
                Application.id == payload.application_id,
                Application.tenant_id == user.tenant_id,
            )
        )
        if application is None:
            raise ValidationError("Application not found in this tenant")
        if candidate is not None and application.candidate_id != candidate.id:
            raise ValidationError("Application does not belong to the candidate")
    activity = RecruitmentActivity(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        candidate_id=payload.candidate_id,
        application_id=payload.application_id,
        channel=channel,
        direction="outbound",
        template_code=payload.template,
        message_id=None,
        sent_at=None,
        status="queued",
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
            "tenant_id": str(user.tenant_id) if user.tenant_id else None,
            "channel": channel,
            "to": payload.to,
            "body": payload.body,
            "purpose": payload.purpose,
            "template": payload.template,
            "activity_id": str(activity.id),
        },
        idempotency_key=f"notification:{activity.id}",
    )
    return activity
