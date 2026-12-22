from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crud import tenant_scoped
from app.core.deps import require_permissions
from app.core.exceptions import NotFoundError, ValidationError
from app.core.schemas import Page
from app.db.session import get_db
from app.modules.crm.models import (
    Call,
    CallAssessment,
    CallTranscript,
    ConsentRecord,
    Contact,
    Deal,
    Lead,
    OutboxEvent,
    Stage,
)
from app.modules.crm.schemas import (
    ActivityActionRequest,
    ActivityRead,
    ActivityWorkQueue,
    AssessmentApproveRequest,
    AttributionReport,
    CallAssessmentRead,
    CommissionApproveRequest,
    CommissionRead,
    CommissionReport,
    ConsentCaptureRequest,
    ConsentRead,
    ConsentStateRead,
    ContactMergeRequest,
    ContactRead,
    DealHandoffRead,
    DealHandoffRequest,
    DealRead,
    DealReopenRequest,
    DealStageRequest,
    EmailSendRequest,
    EmailSendResponse,
    EngagementCreate,
    EngagementRead,
    FunnelReport,
    InboxAssignmentRead,
    InboxAssignRequest,
    InboxReplyRequest,
    InboxSyncRequest,
    LeadConvertRequest,
    LeadConvertResult,
    LeadMergeRequest,
    LeadRead,
    OutboxEventRead,
    PipelineReport,
    QuotaAttainmentReport,
    ScoreExplanation,
    ScoreFactRead,
    SocialPostCreate,
    SocialPostRead,
    StageRead,
    StageReorderRequest,
    TranscriptCreate,
    TranscriptRead,
)
from app.modules.crm.scoring import rescore_lead
from app.modules.crm.service import (
    activity_work_queue,
    approve_assessment,
    approve_social_post,
    assess_call,
    assign_inbox_conversation,
    attribution_report,
    cancel_activity,
    capture_consent,
    commission_report,
    complete_activity,
    convert_lead,
    create_engagement,
    create_social_post,
    current_consent,
    dispatch_outbox,
    funnel_report,
    get_deal_handoff,
    get_scoped,
    handoff_deal,
    lead_score_explanation,
    like_facebook_post,
    list_inbox_threads,
    list_social_account_posts,
    merge_contacts,
    merge_leads,
    pipeline_report,
    process_deal_handoff,
    process_journeys,
    publish_social_post,
    quota_attainment_report,
    record_email_event,
    remind_activity,
    reopen_deal,
    require_tenant,
    send_meta_inbox_reply,
    send_tracked_email,
    sync_meta_inbox,
    transition_deal,
    update_commission_status,
)
from app.modules.identity.models import User
from app.modules.integrations.service import send_message

router = APIRouter()


@router.get("/inbox/threads", tags=["CRM · Inbox"])
async def inbox_threads(
    user: User = Depends(require_permissions("crm.inbox.read")),
    db: AsyncSession = Depends(get_db),
):
    return await list_inbox_threads(db, tenant_id=require_tenant(user))


@router.post("/inbox/sync", tags=["CRM · Inbox"])
async def sync_inbox(
    payload: InboxSyncRequest,
    user: User = Depends(require_permissions("crm.inbox.read")),
    db: AsyncSession = Depends(get_db),
):
    result = await sync_meta_inbox(
        db,
        tenant_id=require_tenant(user),
        actor_id=user.id,
        cursors=payload.cursors,
    )
    await db.commit()
    return result


@router.post("/leads/{item_id}/rescore", response_model=ScoreFactRead, tags=["CRM · Scoring"])
async def rescore(
    item_id: str,
    user: User = Depends(require_permissions("crm.lead.rescore")),
    db: AsyncSession = Depends(get_db),
):
    lead = await get_scoped(db, Lead, UUID(item_id), user)
    fact = await rescore_lead(db, lead, user=user)
    return fact


@router.get("/leads/{item_id}/score-explanation", response_model=ScoreExplanation, tags=["CRM · Scoring"])
async def score_explanation(
    item_id: str,
    user: User = Depends(require_permissions("crm.score.read")),
    db: AsyncSession = Depends(get_db),
):
    return await lead_score_explanation(db, user, UUID(item_id))


@router.get("/leads/duplicates", response_model=Page[LeadRead], tags=["CRM · Leads"])
async def duplicate_leads(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    user: User = Depends(require_permissions("crm.lead.read")),
    db: AsyncSession = Depends(get_db),
):
    stmt = tenant_scoped(select(Lead), Lead, user).where(
        Lead.dedupe_key.is_not(None),
        Lead.is_active.is_(True),
    )
    keys = select(Lead.dedupe_key).where(
        Lead.tenant_id == require_tenant(user),
        Lead.dedupe_key.is_not(None),
    ).group_by(Lead.dedupe_key).having(func.count(Lead.id) > 1)
    stmt = stmt.where(Lead.dedupe_key.in_(keys))
    total = int((await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0)
    rows = list((await db.scalars(stmt.order_by(Lead.created_at.desc()).offset((page - 1) * size).limit(size))).all())
    return {"items": rows, "total": total, "page": page, "size": size, "pages": max(1, (total + size - 1) // size)}


@router.post("/leads/{item_id}/merge", response_model=LeadRead, tags=["CRM · Leads"])
async def merge(
    item_id: str,
    payload: LeadMergeRequest,
    user: User = Depends(require_permissions("crm.lead.merge")),
    db: AsyncSession = Depends(get_db),
):
    return await merge_leads(db, user, UUID(item_id), payload.duplicate_id)


@router.post("/leads/{item_id}/convert", response_model=LeadConvertResult, tags=["CRM · Leads"])
async def convert(
    item_id: str,
    payload: LeadConvertRequest,
    user: User = Depends(require_permissions("crm.lead.convert")),
    db: AsyncSession = Depends(get_db),
):
    return await convert_lead(db, user, UUID(item_id), payload)


@router.post("/stages/reorder", response_model=list[StageRead], tags=["CRM · Pipeline"])
async def reorder_stages(
    payload: StageReorderRequest,
    user: User = Depends(require_permissions("crm.pipeline.configure")),
    db: AsyncSession = Depends(get_db),
):
    stages = []
    for sequence, stage_id in enumerate(payload.stage_ids):
        stage = await get_scoped(db, Stage, stage_id, user)
        stage.sequence = sequence
        stages.append(stage)
    await db.commit()
    for stage in stages:
        await db.refresh(stage)
    return stages


@router.post("/deals/{item_id}/advance", response_model=DealRead, tags=["CRM · Deals"])
async def advance(
    item_id: str,
    payload: DealStageRequest,
    user: User = Depends(require_permissions("crm.deal.advance")),
    db: AsyncSession = Depends(get_db),
):
    return await transition_deal(db, user, UUID(item_id), "advance", payload)


@router.post("/deals/{item_id}/win", response_model=DealRead, tags=["CRM · Deals"])
async def win(
    item_id: str,
    payload: DealStageRequest,
    user: User = Depends(require_permissions("crm.deal.win")),
    db: AsyncSession = Depends(get_db),
):
    return await transition_deal(db, user, UUID(item_id), "win", payload)


@router.post("/deals/{item_id}/lose", response_model=DealRead, tags=["CRM · Deals"])
async def lose(
    item_id: str,
    payload: DealStageRequest,
    user: User = Depends(require_permissions("crm.deal.lose")),
    db: AsyncSession = Depends(get_db),
):
    return await transition_deal(db, user, UUID(item_id), "lose", payload)


@router.post("/consent", response_model=ConsentRead, status_code=201, tags=["CRM · Consent"])
async def capture(
    payload: ConsentCaptureRequest,
    user: User = Depends(require_permissions("crm.consent.capture")),
    db: AsyncSession = Depends(get_db),
):
    record = await capture_consent(
        db,
        require_tenant(user),
        subject_type=payload.subject_type,
        subject_id=payload.subject_id,
        channel=payload.channel,
        purpose=payload.purpose,
        status=payload.status,
        source=payload.source,
        policy_version=payload.policy_version,
        proof_ref=payload.proof_ref,
        captured_at=payload.captured_at,
        actor_id=user.id,
    )
    await db.commit()
    await db.refresh(record)
    return record


@router.get("/consent/{subject_type}/{subject_id}", response_model=ConsentStateRead, tags=["CRM · Consent"])
async def consent_state(
    subject_type: str,
    subject_id: UUID,
    channel: str = Query("whatsapp"),
    purpose: str = Query("marketing"),
    user: User = Depends(require_permissions("crm.consent.read")),
    db: AsyncSession = Depends(get_db),
):
    record = await current_consent(
        db, require_tenant(user), subject_type, subject_id, channel, purpose=purpose
    )
    return {
        "status": record.status if record else "unknown",
        "channel": channel,
        "purpose": purpose,
        "record": record,
    }


@router.post("/consent/{item_id}/revoke", response_model=ConsentRead, tags=["CRM · Consent"])
async def revoke(
    item_id: str,
    user: User = Depends(require_permissions("crm.consent.revoke")),
    db: AsyncSession = Depends(get_db),
):
    original = await get_scoped(db, ConsentRecord, UUID(item_id), user)
    record = await capture_consent(
        db,
        require_tenant(user),
        subject_type=original.subject_type,
        subject_id=original.subject_id,
        channel=original.channel,
        purpose=original.purpose,
        status="revoked",
        source="consent.revoke",
        policy_version=original.policy_version,
        actor_id=user.id,
    )
    original.revoked_at = record.captured_at
    await db.commit()
    await db.refresh(record)
    return record


@router.post("/engagements", response_model=EngagementRead, status_code=201, tags=["CRM · Engagements"])
async def create_engagement_endpoint(
    payload: EngagementCreate,
    user: User = Depends(require_permissions("crm.engagement.create")),
    db: AsyncSession = Depends(get_db),
):
    return await create_engagement(db, user, payload)


@router.get("/reports/pipeline", response_model=PipelineReport, tags=["CRM · Reports"])
async def pipeline(
    user: User = Depends(require_permissions("crm.report.read")),
    db: AsyncSession = Depends(get_db),
):
    return await pipeline_report(db, user)


@router.post("/calls/{item_id}/transcript", response_model=TranscriptRead, status_code=201, tags=["CRM · Calls"])
async def add_transcript(
    item_id: str,
    payload: TranscriptCreate,
    user: User = Depends(require_permissions("crm.call.update")),
    db: AsyncSession = Depends(get_db),
):
    call = await get_scoped(db, Call, UUID(item_id), user)
    segment = CallTranscript(
        tenant_id=require_tenant(user),
        created_by_id=user.id,
        call_id=call.id,
        sequence=payload.sequence,
        speaker=payload.speaker,
        text=payload.text,
        started_at=payload.started_at,
        confidence=payload.confidence,
    )
    db.add(segment)
    await db.commit()
    await db.refresh(segment)
    return segment


@router.post("/calls/{item_id}/assess", response_model=CallAssessmentRead, status_code=201, tags=["CRM · Calls"])
async def assess(
    item_id: str,
    user: User = Depends(require_permissions("crm.call.assess")),
    db: AsyncSession = Depends(get_db),
):
    return await assess_call(db, user, UUID(item_id))


@router.get("/calls/{item_id}/assessment", response_model=CallAssessmentRead, tags=["CRM · Calls"])
async def latest_assessment(
    item_id: str,
    user: User = Depends(require_permissions("crm.call.read")),
    db: AsyncSession = Depends(get_db),
):
    call = await get_scoped(db, Call, UUID(item_id), user)
    assessment = await db.scalar(
        tenant_scoped(select(CallAssessment), CallAssessment, user)
        .where(CallAssessment.call_id == call.id)
        .order_by(CallAssessment.created_at.desc())
        .limit(1)
    )
    if assessment is None:
        raise NotFoundError("Call assessment not found")
    return assessment


@router.post(
    "/calls/{item_id}/assessment/{assessment_id}/approve",
    response_model=CallAssessmentRead,
    tags=["CRM · Calls"],
)
async def approve(
    item_id: str,
    assessment_id: str,
    payload: AssessmentApproveRequest,
    user: User = Depends(require_permissions("crm.call.approve")),
    db: AsyncSession = Depends(get_db),
):
    await get_scoped(db, Call, UUID(item_id), user)
    return await approve_assessment(db, user, UUID(assessment_id), payload.status)


@router.post("/inbox/conversations/assign", response_model=InboxAssignmentRead, tags=["CRM · Inbox"])
async def assign(
    payload: InboxAssignRequest,
    conversation_key: str = Query(...),
    channel: str = Query("whatsapp"),
    user: User = Depends(require_permissions("crm.inbox.assign")),
    db: AsyncSession = Depends(get_db),
):
    return await assign_inbox_conversation(
        db,
        tenant_id=require_tenant(user),
        actor_id=user.id,
        conversation_key=conversation_key,
        channel=channel,
        assignee_id=payload.assignee_id,
        status=payload.status,
        sla_minutes=payload.sla_minutes,
    )


@router.post("/inbox/conversations/reply", tags=["CRM · Inbox"])
async def reply(
    payload: InboxReplyRequest,
    user: User = Depends(require_permissions("crm.inbox.reply")),
    db: AsyncSession = Depends(get_db),
):
    if not payload.body.strip():
        raise ValidationError("Reply cannot be blank")
    tenant_id = require_tenant(user)
    if payload.channel in {"facebook", "instagram"}:
        if payload.account_id is None or payload.conversation_key is None:
            raise ValidationError("Select a connected account and inbox conversation")
        return await send_meta_inbox_reply(
            db,
            tenant_id=tenant_id,
            actor_id=user.id,
            account_id=payload.account_id,
            channel=payload.channel,
            conversation_key=payload.conversation_key,
            recipient_id=payload.to,
            body=payload.body,
        )
    if payload.channel != "whatsapp":
        raise ValidationError("Replies are supported for Facebook, Instagram, and WhatsApp")
    message = await send_message(
        db,
        tenant_id=tenant_id,
        channel=payload.channel,
        to=payload.to,
        body=payload.body,
        template=payload.template,
        module="crm",
        payload={"source": "inbox"},
    )
    delivery = message.payload.get("delivery", {}) if isinstance(message.payload, dict) else {}
    return {
        "message_id": str(message.id),
        "status": message.status,
        "detail": delivery.get("detail") if isinstance(delivery, dict) else None,
    }


@router.post("/social/posts", response_model=SocialPostRead, status_code=201, tags=["CRM · Social"])
async def create_post(
    payload: SocialPostCreate,
    user: User = Depends(require_permissions("crm.socialpost.create")),
    db: AsyncSession = Depends(get_db),
):
    return await create_social_post(db, user, payload)


@router.post("/social/posts/{item_id}/approve", response_model=SocialPostRead, tags=["CRM · Social"])
async def approve_post(
    item_id: str,
    user: User = Depends(require_permissions("crm.socialpost.approve")),
    db: AsyncSession = Depends(get_db),
):
    return await approve_social_post(db, user, UUID(item_id))


@router.post("/social/posts/{item_id}/publish", response_model=SocialPostRead, tags=["CRM · Social"])
async def publish_post(
    item_id: str,
    user: User = Depends(require_permissions("crm.socialpost.publish")),
    db: AsyncSession = Depends(get_db),
):
    return await publish_social_post(db, user, UUID(item_id))


@router.get(
    "/social/accounts/{account_id}/posts",
    tags=["CRM · Social"],
)
async def list_account_posts(
    account_id: UUID,
    limit: int = Query(25, ge=1, le=50),
    after: str | None = Query(None, max_length=512),
    user: User = Depends(require_permissions("crm.socialaccount.read")),
    db: AsyncSession = Depends(get_db),
):
    return await list_social_account_posts(
        db,
        user,
        account_id,
        limit=limit,
        after=after,
    )


@router.post(
    "/social/accounts/{account_id}/posts/{external_post_id}/like",
    tags=["CRM · Social"],
)
async def like_account_post(
    account_id: UUID,
    external_post_id: str,
    user: User = Depends(require_permissions("crm.socialpost.publish")),
    db: AsyncSession = Depends(get_db),
):
    return await like_facebook_post(db, user, account_id, external_post_id)


@router.post("/outbox/dispatch", tags=["CRM · Outbox"])
async def dispatch(
    user: User = Depends(require_permissions("crm.outbox.dispatch")),
    db: AsyncSession = Depends(get_db),
):
    return {"dispatched": await dispatch_outbox(db, user)}


@router.get("/outbox", response_model=Page[OutboxEventRead], tags=["CRM · Outbox"])
async def list_outbox(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    user: User = Depends(require_permissions("crm.outbox.read")),
    db: AsyncSession = Depends(get_db),
):
    stmt = tenant_scoped(select(OutboxEvent), OutboxEvent, user)
    total = int((await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0)
    rows = list((await db.scalars(stmt.order_by(OutboxEvent.created_at.desc()).offset((page - 1) * size).limit(size))).all())
    return {"items": rows, "total": total, "page": page, "size": size, "pages": max(1, (total + size - 1) // size)}


@router.post("/deals/{item_id}/reopen", response_model=DealRead, tags=["CRM · Deals"])
async def reopen(
    item_id: str,
    payload: DealReopenRequest,
    user: User = Depends(require_permissions("crm.deal.reopen")),
    db: AsyncSession = Depends(get_db),
):
    return await reopen_deal(db, user, UUID(item_id), payload)


@router.post("/deals/{item_id}/handoff", response_model=DealHandoffRead, tags=["CRM · Deals"])
async def handoff(
    item_id: str,
    payload: DealHandoffRequest,
    user: User = Depends(require_permissions("crm.deal.handoff")),
    db: AsyncSession = Depends(get_db),
):
    return await handoff_deal(db, user, UUID(item_id), payload)


@router.post(
    "/deals/{item_id}/handoff/retry", response_model=DealHandoffRead, tags=["CRM · Deals"]
)
async def retry_handoff(
    item_id: str,
    user: User = Depends(require_permissions("crm.deal.handoff")),
    db: AsyncSession = Depends(get_db),
):
    deal = await get_scoped(db, Deal, UUID(item_id), user)
    await process_deal_handoff(db, require_tenant(user), deal.id, actor_id=user.id)
    await db.commit()
    return await get_deal_handoff(db, user, deal.id)


@router.get("/deals/{item_id}/handoff", response_model=DealHandoffRead, tags=["CRM · Deals"])
async def handoff_state(
    item_id: str,
    user: User = Depends(require_permissions("crm.deal.read")),
    db: AsyncSession = Depends(get_db),
):
    return await get_deal_handoff(db, user, UUID(item_id))


@router.get("/activities/work-queue", response_model=ActivityWorkQueue, tags=["CRM · Activities"])
async def work_queue(
    user: User = Depends(require_permissions("crm.activity.read")),
    db: AsyncSession = Depends(get_db),
):
    return await activity_work_queue(db, user)


@router.post("/activities/{item_id}/complete", response_model=ActivityRead, tags=["CRM · Activities"])
async def complete_activity_endpoint(
    item_id: str,
    payload: ActivityActionRequest,
    user: User = Depends(require_permissions("crm.activity.complete")),
    db: AsyncSession = Depends(get_db),
):
    return await complete_activity(db, user, UUID(item_id), payload)


@router.post("/activities/{item_id}/cancel", response_model=ActivityRead, tags=["CRM · Activities"])
async def cancel_activity_endpoint(
    item_id: str,
    payload: ActivityActionRequest,
    user: User = Depends(require_permissions("crm.activity.cancel")),
    db: AsyncSession = Depends(get_db),
):
    return await cancel_activity(db, user, UUID(item_id), payload)


@router.post("/activities/{item_id}/remind", response_model=ActivityRead, tags=["CRM · Activities"])
async def remind_activity_endpoint(
    item_id: str,
    user: User = Depends(require_permissions("crm.activity.remind")),
    db: AsyncSession = Depends(get_db),
):
    return await remind_activity(db, user, UUID(item_id))


@router.get("/contacts/duplicates", response_model=Page[ContactRead], tags=["CRM · Contacts"])
async def duplicate_contacts(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    user: User = Depends(require_permissions("crm.contact.read")),
    db: AsyncSession = Depends(get_db),
):
    stmt = tenant_scoped(select(Contact), Contact, user).where(
        Contact.dedupe_key.is_not(None),
        Contact.is_active.is_(True),
    )
    keys = (
        select(Contact.dedupe_key)
        .where(
            Contact.tenant_id == require_tenant(user),
            Contact.dedupe_key.is_not(None),
        )
        .group_by(Contact.dedupe_key)
        .having(func.count(Contact.id) > 1)
    )
    stmt = stmt.where(Contact.dedupe_key.in_(keys))
    total = int((await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0)
    rows = list(
        (
            await db.scalars(
                stmt.order_by(Contact.created_at.desc()).offset((page - 1) * size).limit(size)
            )
        ).all()
    )
    return {
        "items": rows,
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, (total + size - 1) // size),
    }


@router.post("/contacts/{item_id}/merge", response_model=ContactRead, tags=["CRM · Contacts"])
async def merge_contact_endpoint(
    item_id: str,
    payload: ContactMergeRequest,
    user: User = Depends(require_permissions("crm.contact.merge")),
    db: AsyncSession = Depends(get_db),
):
    return await merge_contacts(db, user, UUID(item_id), payload.duplicate_id)


@router.post(
    "/commissions/{item_id}/status", response_model=CommissionRead, tags=["CRM · Commissions"]
)
async def commission_status(
    item_id: str,
    payload: CommissionApproveRequest,
    user: User = Depends(require_permissions("crm.commission.approve")),
    db: AsyncSession = Depends(get_db),
):
    return await update_commission_status(db, user, UUID(item_id), payload)


@router.get("/reports/funnel", response_model=FunnelReport, tags=["CRM · Reports"])
async def funnel(
    user: User = Depends(require_permissions("crm.report.read")),
    db: AsyncSession = Depends(get_db),
):
    return await funnel_report(db, user)


@router.get("/reports/attribution", response_model=AttributionReport, tags=["CRM · Reports"])
async def attribution(
    user: User = Depends(require_permissions("crm.report.read")),
    db: AsyncSession = Depends(get_db),
):
    return await attribution_report(db, user)


@router.get("/reports/quotas", response_model=QuotaAttainmentReport, tags=["CRM · Reports"])
async def quotas_report(
    user: User = Depends(require_permissions("crm.report.read")),
    db: AsyncSession = Depends(get_db),
):
    return await quota_attainment_report(db, user)


@router.get("/reports/commissions", response_model=CommissionReport, tags=["CRM · Reports"])
async def commissions_report(
    user: User = Depends(require_permissions("crm.report.read")),
    db: AsyncSession = Depends(get_db),
):
    return await commission_report(db, user)


@router.post(
    "/engagements/email", response_model=EmailSendResponse, status_code=201, tags=["CRM · Email"]
)
async def send_email_endpoint(
    payload: EmailSendRequest,
    user: User = Depends(require_permissions("crm.email.send")),
    db: AsyncSession = Depends(get_db),
):
    return await send_tracked_email(db, user, payload)


_PIXEL = bytes.fromhex(
    "47494638396101000100800000ffffff00000021f90401000000002c00000000010001000002024401003b"
)


@router.get("/email/track/open/{tracking_id}", tags=["CRM · Email"])
async def track_open(tracking_id: str, db: AsyncSession = Depends(get_db)):
    await record_email_event(db, tracking_id, "opened")
    return Response(content=_PIXEL, media_type="image/gif")


@router.get("/email/track/click/{tracking_id}", tags=["CRM · Email"])
async def track_click(tracking_id: str, db: AsyncSession = Depends(get_db)):
    event = await record_email_event(db, tracking_id, "clicked")
    target = event.url if event is not None and event.url else "/"
    return RedirectResponse(target, status_code=302)


@router.get("/email/unsubscribe/{tracking_id}", tags=["CRM · Email"])
async def track_unsubscribe(tracking_id: str, db: AsyncSession = Depends(get_db)):
    event = await record_email_event(db, tracking_id, "unsubscribed")
    if event is None:
        return JSONResponse({"status": "not_found"}, status_code=404)
    return JSONResponse({"status": "unsubscribed"})


@router.post("/journeys/process", tags=["CRM · Journeys"])
async def process_journeys_endpoint(
    user: User = Depends(require_permissions("crm.journey.run")),
    db: AsyncSession = Depends(get_db),
):
    return {"processed": await process_journeys(db, user)}
