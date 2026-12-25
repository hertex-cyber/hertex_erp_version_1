from datetime import datetime
from typing import Optional
from uuid import UUID

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.modules.ai_calling.call_service import (
    _agent_or_404,
    _create_call_record,
    _resolve_connection,
    _version_or_404,
    ensure_utc,
    transition_call,
    utcnow,
)
from app.modules.ai_calling.campaign_schemas import (
    CampaignCreate,
    CampaignRead,
    CampaignRecipientRead,
    CampaignRecipientsAdd,
    CampaignRecipientsAddRead,
    CampaignScheduleRequest,
    CampaignUpdate,
)
from app.modules.ai_calling.contact_service import (
    _create_or_update_contact,
    get_active_suppression,
)
from app.modules.ai_calling.models import (
    CallingAgent,
    CallingAgentVersion,
    CallingCall,
    CallingCallJob,
    CallingCampaign,
    CallingCampaignRecipient,
    CallingContact,
    CallingProviderConnection,
    CallingWorkflow,
    CallingWorkflowVersion,
)
from app.modules.ai_calling.provider_service import voice_runtime_ready
from app.modules.ai_calling.service import record_calling_audit
from app.modules.identity.models import User


def _tenant_id(user: User) -> UUID:
    if user.tenant_id is None:
        raise ForbiddenError("AI Calling requires a workspace")
    return user.tenant_id


async def _campaign_or_404(
    db: AsyncSession, tenant_id: UUID, campaign_id: UUID
) -> CallingCampaign:
    row = await db.scalar(
        select(CallingCampaign).where(
            CallingCampaign.id == campaign_id,
            CallingCampaign.tenant_id == tenant_id,
            CallingCampaign.is_active.is_(True),
        )
    )
    if row is None:
        raise NotFoundError("AI calling campaign not found")
    return row


async def list_campaigns(
    db: AsyncSession, user: User, *, status: Optional[str] = None, limit: int = 200
) -> list[CampaignRead]:
    tenant_id = _tenant_id(user)
    stmt = select(CallingCampaign).where(
        CallingCampaign.tenant_id == tenant_id,
        CallingCampaign.is_active.is_(True),
    )
    if status:
        stmt = stmt.where(CallingCampaign.status == status)
    rows = list(
        (
            await db.scalars(
                stmt.order_by(CallingCampaign.updated_at.desc()).limit(limit)
            )
        ).all()
    )
    return [CampaignRead.model_validate(row) for row in rows]


async def get_campaign(db: AsyncSession, user: User, campaign_id: UUID) -> CampaignRead:
    tenant_id = _tenant_id(user)
    return CampaignRead.model_validate(await _campaign_or_404(db, tenant_id, campaign_id))


async def create_campaign(
    db: AsyncSession, user: User, payload: CampaignCreate, request: Optional[Request] = None
) -> CampaignRead:
    tenant_id = _tenant_id(user)
    await _agent_or_404(db, tenant_id, payload.agent_id)
    workflow_version = payload.workflow_version_number
    if payload.workflow_id:
        workflow = await db.scalar(
            select(CallingWorkflow).where(
                CallingWorkflow.id == payload.workflow_id,
                CallingWorkflow.tenant_id == tenant_id,
                CallingWorkflow.is_active.is_(True),
            )
        )
        if workflow is None:
            raise NotFoundError("AI calling workflow not found")
        if workflow_version is not None:
            version = await db.scalar(
                select(CallingWorkflowVersion).where(
                    CallingWorkflowVersion.tenant_id == tenant_id,
                    CallingWorkflowVersion.workflow_id == workflow.id,
                    CallingWorkflowVersion.version_number == workflow_version,
                )
            )
            if version is None:
                raise ValidationError("Workflow version not found")
        else:
            workflow_version = workflow.published_version_number
    elif workflow_version is not None:
        raise ValidationError("workflow_id is required with workflow_version_number")
    campaign = CallingCampaign(
        tenant_id=tenant_id,
        created_by_id=user.id,
        name=payload.name,
        description=payload.description,
        status="draft",
        agent_id=payload.agent_id,
        workflow_id=payload.workflow_id,
        workflow_version_number=workflow_version,
        provider=payload.provider,
        from_number=payload.from_number,
        settings=payload.settings,
    )
    db.add(campaign)
    await db.flush()
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="campaign.created",
        entity_type="campaign",
        entity_id=campaign.id,
        payload={"name": campaign.name, "agent_id": str(campaign.agent_id)},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(campaign)
    return CampaignRead.model_validate(campaign)


async def update_campaign(
    db: AsyncSession,
    user: User,
    campaign_id: UUID,
    payload: CampaignUpdate,
    request: Optional[Request] = None,
) -> CampaignRead:
    tenant_id = _tenant_id(user)
    campaign = await _campaign_or_404(db, tenant_id, campaign_id)
    if campaign.status != "draft":
        raise ConflictError("Only draft campaigns can be edited")
    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        setattr(campaign, field, value)
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="campaign.updated",
        entity_type="campaign",
        entity_id=campaign.id,
        payload={"changed_fields": sorted(data.keys())},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(campaign)
    return CampaignRead.model_validate(campaign)


async def _recipient_context(contact: CallingContact) -> dict:
    return {
        "contact_id": str(contact.id),
        "full_name": contact.full_name,
        "email": contact.email,
        "company": contact.company,
        "timezone": contact.timezone,
        "language": contact.language,
        "consent_status": contact.consent_status,
        "attributes": contact.attributes or {},
    }


async def _add_recipient_row(
    db: AsyncSession,
    campaign: CallingCampaign,
    contact: CallingContact,
    *,
    existing_phones: set[str],
) -> tuple[Optional[CallingCampaignRecipient], str]:
    if contact.phone in existing_phones:
        return None, "existing"
    suppression = await get_active_suppression(db, campaign.tenant_id, contact.phone)
    if suppression is not None:
        status = "suppressed"
        error_code = "phone_suppressed"
        error_message = f"Phone is suppressed: {suppression.reason}"
        result = "suppressed"
    elif contact.consent_status != "consented":
        status = "skipped"
        error_code = "consent_missing"
        error_message = "Automated voice-call consent is not recorded"
        result = "consent"
    else:
        status = "pending"
        error_code = None
        error_message = None
        result = "created"
    row = CallingCampaignRecipient(
        tenant_id=campaign.tenant_id,
        created_by_id=campaign.created_by_id,
        campaign_id=campaign.id,
        contact_id=contact.id,
        phone=contact.phone,
        full_name=contact.full_name,
        status=status,
        attempt_count=0,
        context=await _recipient_context(contact),
        error_code=error_code,
        error_message=error_message,
    )
    db.add(row)
    await db.flush()
    existing_phones.add(contact.phone)
    return row, result


async def add_recipients(
    db: AsyncSession,
    user: User,
    campaign_id: UUID,
    payload: CampaignRecipientsAdd,
    request: Optional[Request] = None,
) -> CampaignRecipientsAddRead:
    tenant_id = _tenant_id(user)
    campaign = await _campaign_or_404(db, tenant_id, campaign_id)
    if campaign.status != "draft":
        raise ConflictError("Recipients can only be added to draft campaigns")
    if not payload.contact_ids and not payload.recipients:
        raise ValidationError("Provide contact_ids or recipients")
    existing_rows = list(
        (
            await db.scalars(
                select(CallingCampaignRecipient).where(
                    CallingCampaignRecipient.tenant_id == tenant_id,
                    CallingCampaignRecipient.campaign_id == campaign.id,
                    CallingCampaignRecipient.is_active.is_(True),
                )
            )
        ).all()
    )
    existing_phones = {row.phone for row in existing_rows}
    contacts: list[CallingContact] = []
    for contact_id in payload.contact_ids:
        contact = await db.scalar(
            select(CallingContact).where(
                CallingContact.id == contact_id,
                CallingContact.tenant_id == tenant_id,
                CallingContact.is_active.is_(True),
            )
        )
        if contact is None:
            raise NotFoundError(f"Calling contact {contact_id} not found")
        contacts.append(contact)
    for item in payload.recipients:
        contact, _ = await _create_or_update_contact(db, tenant_id, user, item)
        contacts.append(contact)
    created_rows: list[CallingCampaignRecipient] = []
    existing_count = 0
    suppressed_count = 0
    consent_count = 0
    for contact in contacts:
        if contact.phone in existing_phones:
            existing_count += 1
            continue
        row, result = await _add_recipient_row(
            db, campaign, contact, existing_phones=existing_phones
        )
        if row is None:
            existing_count += 1
            continue
        created_rows.append(row)
        if result == "suppressed":
            suppressed_count += 1
        elif result == "consent":
            consent_count += 1
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="campaign.recipients.added",
        entity_type="campaign",
        entity_id=campaign.id,
        payload={
            "received": len(contacts),
            "created": len(created_rows),
            "skipped_existing": existing_count,
            "skipped_suppressed": suppressed_count,
            "skipped_consent": consent_count,
        },
        user=user,
        request=request,
    )
    await db.commit()
    for row in created_rows:
        await db.refresh(row)
    return CampaignRecipientsAddRead(
        received=len(contacts),
        created=len(created_rows),
        skipped_existing=existing_count,
        skipped_suppressed=suppressed_count,
        skipped_consent=consent_count,
        recipients=[CampaignRecipientRead.model_validate(row) for row in created_rows],
    )


async def list_recipients(
    db: AsyncSession,
    user: User,
    campaign_id: UUID,
    *,
    status: Optional[str] = None,
    limit: int = 500,
) -> list[CampaignRecipientRead]:
    tenant_id = _tenant_id(user)
    campaign = await _campaign_or_404(db, tenant_id, campaign_id)
    stmt = select(CallingCampaignRecipient).where(
        CallingCampaignRecipient.tenant_id == tenant_id,
        CallingCampaignRecipient.campaign_id == campaign.id,
        CallingCampaignRecipient.is_active.is_(True),
    )
    if status:
        stmt = stmt.where(CallingCampaignRecipient.status == status)
    rows = list(
        (
            await db.scalars(
                stmt.order_by(CallingCampaignRecipient.created_at.asc()).limit(limit)
            )
        ).all()
    )
    return [CampaignRecipientRead.model_validate(row) for row in rows]


async def _validate_campaign_execution(
    db: AsyncSession, campaign: CallingCampaign
) -> tuple[
    CallingAgent,
    CallingAgentVersion,
    CallingProviderConnection,
]:
    tenant_id = campaign.tenant_id
    agent = await _agent_or_404(db, tenant_id, campaign.agent_id)
    version_number = agent.published_version_number
    if version_number is None:
        raise ValidationError("Campaign agent must be published before scheduling")
    version = await _version_or_404(db, tenant_id, agent.id, version_number)
    if version.status != "published":
        raise ValidationError("Campaign agent must use a published version")
    if campaign.workflow_id:
        workflow = await db.scalar(
            select(CallingWorkflow).where(
                CallingWorkflow.id == campaign.workflow_id,
                CallingWorkflow.tenant_id == tenant_id,
                CallingWorkflow.is_active.is_(True),
            )
        )
        if workflow is None:
            raise ValidationError("Campaign workflow is unavailable")
        workflow_version_number = (
            campaign.workflow_version_number or workflow.published_version_number
        )
        if workflow_version_number is None:
            raise ValidationError("Campaign workflow must be published before scheduling")
        workflow_version = await db.scalar(
            select(CallingWorkflowVersion).where(
                CallingWorkflowVersion.tenant_id == tenant_id,
                CallingWorkflowVersion.workflow_id == workflow.id,
                CallingWorkflowVersion.version_number == workflow_version_number,
            )
        )
        if workflow_version is None or workflow_version.status != "published":
            raise ValidationError("Campaign workflow must use a published version")
        campaign.workflow_version_number = workflow_version_number
    connection = await _resolve_connection(db, tenant_id, campaign.provider)
    if connection.provider != "sandbox" and not await voice_runtime_ready(db, tenant_id):
        raise ConflictError(
            "Live calling is held until the deployment enables it and the voice runtime is approved",
            code="live_calling_disabled",
        )
    return agent, version, connection


async def _enqueue_pending_recipients(
    db: AsyncSession,
    campaign: CallingCampaign,
    *,
    agent: CallingAgent,
    version: CallingAgentVersion,
    connection: CallingProviderConnection,
    scheduled_at: Optional[datetime],
    user: User,
    request: Optional[Request] = None,
) -> int:
    recipients = list(
        (
            await db.scalars(
                select(CallingCampaignRecipient).where(
                    CallingCampaignRecipient.tenant_id == campaign.tenant_id,
                    CallingCampaignRecipient.campaign_id == campaign.id,
                    CallingCampaignRecipient.status == "pending",
                    CallingCampaignRecipient.is_active.is_(True),
                )
            )
        ).all()
    )
    enqueued = 0
    now = utcnow()
    for recipient in recipients:
        if await get_active_suppression(db, campaign.tenant_id, recipient.phone):
            recipient.status = "suppressed"
            recipient.error_code = "phone_suppressed"
            recipient.error_message = "Phone is suppressed"
            continue
        if recipient.contact_id:
            contact = await db.get(CallingContact, recipient.contact_id)
            if (
                contact is None
                or not contact.is_active
                or contact.status != "active"
                or contact.consent_status != "consented"
                or contact.consent_at is None
                or not (contact.consent_source or "").strip()
            ):
                recipient.status = "skipped"
                recipient.error_code = "consent_missing"
                recipient.error_message = (
                    "Automated voice-call consent source and timestamp are required"
                )
                continue
        attempt = recipient.attempt_count + 1
        context = {
            **(recipient.context or {}),
            "campaign_id": str(campaign.id),
            "recipient_id": str(recipient.id),
            "workflow_id": str(campaign.workflow_id) if campaign.workflow_id else None,
            "workflow_version_number": campaign.workflow_version_number,
        }
        call = await _create_call_record(
            db,
            tenant_id=campaign.tenant_id,
            actor_id=user.id,
            user=user,
            agent=agent,
            version_number=version.version_number,
            connection=connection,
            to_number=recipient.phone,
            from_number=campaign.from_number,
            context=context,
            idempotency_key=f"campaign:{campaign.id}:{recipient.id}:{attempt}",
            scheduled_at=scheduled_at,
            attempt_number=attempt,
            request=request,
        )
        recipient.attempt_count = attempt
        recipient.call_id = call.id
        recipient.status = "queued"
        recipient.last_attempt_at = now
        recipient.error_code = None
        recipient.error_message = None
        enqueued += 1
    return enqueued


async def schedule_campaign(
    db: AsyncSession,
    user: User,
    campaign_id: UUID,
    payload: CampaignScheduleRequest,
    request: Optional[Request] = None,
) -> CampaignRead:
    tenant_id = _tenant_id(user)
    campaign = await _campaign_or_404(db, tenant_id, campaign_id)
    if campaign.status in {"scheduled", "running"}:
        return CampaignRead.model_validate(campaign)
    if campaign.status != "draft":
        raise ConflictError(
            f"Campaign in status '{campaign.status}' cannot be scheduled",
            code="campaign_not_schedulable",
        )
    agent, version, connection = await _validate_campaign_execution(db, campaign)
    now = utcnow()
    start = ensure_utc(payload.scheduled_start_at) or now
    campaign.scheduled_start_at = start
    campaign.status = "running" if start <= now else "scheduled"
    if campaign.status == "running" and campaign.started_at is None:
        campaign.started_at = now
    enqueued = await _enqueue_pending_recipients(
        db,
        campaign,
        agent=agent,
        version=version,
        connection=connection,
        scheduled_at=start if start > now else None,
        user=user,
        request=request,
    )
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="campaign.scheduled",
        entity_type="campaign",
        entity_id=campaign.id,
        payload={
            "scheduled_start_at": start.isoformat(),
            "status": campaign.status,
            "enqueued": enqueued,
        },
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(campaign)
    return CampaignRead.model_validate(campaign)


async def pause_campaign(
    db: AsyncSession,
    user: User,
    campaign_id: UUID,
    request: Optional[Request] = None,
) -> CampaignRead:
    tenant_id = _tenant_id(user)
    campaign = await _campaign_or_404(db, tenant_id, campaign_id)
    if campaign.status == "paused":
        return CampaignRead.model_validate(campaign)
    if campaign.status not in {"scheduled", "running"}:
        raise ConflictError(
            f"Campaign in status '{campaign.status}' cannot be paused",
            code="campaign_not_pausable",
        )
    campaign.status = "paused"
    campaign.paused_at = utcnow()
    recipients = list(
        (
            await db.scalars(
                select(CallingCampaignRecipient).where(
                    CallingCampaignRecipient.tenant_id == tenant_id,
                    CallingCampaignRecipient.campaign_id == campaign.id,
                    CallingCampaignRecipient.status == "queued",
                    CallingCampaignRecipient.is_active.is_(True),
                )
            )
        ).all()
    )
    reset = 0
    for recipient in recipients:
        if recipient.call_id is None:
            continue
        call = await db.get(CallingCall, recipient.call_id)
        if call is None or call.status not in {"queued", "scheduled"}:
            continue
        job = await db.scalar(
            select(CallingCallJob).where(
                CallingCallJob.tenant_id == tenant_id,
                CallingCallJob.call_id == call.id,
                CallingCallJob.is_active.is_(True),
            )
        )
        if job is not None and job.status in {"queued", "scheduled", "leased"}:
            job.status = "cancelled"
            job.lease_owner = None
            job.lease_expires_at = None
        if call.status in {"queued", "scheduled"}:
            await transition_call(
                db,
                call,
                "cancelled",
                reason="campaign_paused",
                user=user,
                payload={"campaign_id": str(campaign.id)},
            )
        recipient.status = "pending"
        recipient.call_id = None
        recipient.error_code = "campaign_paused"
        recipient.error_message = "Paused campaign call was cancelled"
        reset += 1
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="campaign.paused",
        entity_type="campaign",
        entity_id=campaign.id,
        payload={"reset_for_resume": reset},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(campaign)
    return CampaignRead.model_validate(campaign)


async def resume_campaign(
    db: AsyncSession,
    user: User,
    campaign_id: UUID,
    request: Optional[Request] = None,
) -> CampaignRead:
    tenant_id = _tenant_id(user)
    campaign = await _campaign_or_404(db, tenant_id, campaign_id)
    if campaign.status in {"scheduled", "running"}:
        return CampaignRead.model_validate(campaign)
    if campaign.status != "paused":
        raise ConflictError(
            f"Campaign in status '{campaign.status}' cannot be resumed",
            code="campaign_not_resumable",
        )
    agent, version, connection = await _validate_campaign_execution(db, campaign)
    now = utcnow()
    start = ensure_utc(campaign.scheduled_start_at) or now
    campaign.status = "running" if start <= now else "scheduled"
    campaign.paused_at = None
    if campaign.status == "running" and campaign.started_at is None:
        campaign.started_at = now
    enqueued = await _enqueue_pending_recipients(
        db,
        campaign,
        agent=agent,
        version=version,
        connection=connection,
        scheduled_at=start if start > now else None,
        user=user,
        request=request,
    )
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="campaign.resumed",
        entity_type="campaign",
        entity_id=campaign.id,
        payload={"status": campaign.status, "enqueued": enqueued},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(campaign)
    return CampaignRead.model_validate(campaign)
