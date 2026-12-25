import logging
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID, uuid4

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.config import settings
from app.core.correlation import get_correlation_id
from app.core.crud import tenant_scoped
from app.core.crypto import SecretDecryptionError, decrypt
from app.core.events import publish
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.modules.crm.duplicates import find_matching_company, find_matching_contact
from app.modules.crm.models import (
    Activity,
    Call,
    CallAssessment,
    CallTranscript,
    Commission,
    CommissionRule,
    Company,
    ConsentRecord,
    Contact,
    Deal,
    DealHandoff,
    EmailEvent,
    Engagement,
    InboxAssignment,
    Journey,
    JourneyEnrollment,
    Lead,
    LeadSource,
    OutboxEvent,
    Quota,
    ScoreFact,
    SocialAccount,
    SocialMessage,
    SocialPost,
    Stage,
    Territory,
)
from app.modules.crm.schemas import (
    ActivityActionRequest,
    CommissionApproveRequest,
    DealHandoffRequest,
    DealReopenRequest,
    DealStageRequest,
    EmailSendRequest,
    EngagementCreate,
    LeadConvertRequest,
    SocialPostCreate,
)
from app.modules.crm.scoring import rescore_lead
from app.modules.identity.models import User
from app.modules.integrations.models import ChannelMessage

CONSENT_POLICY = "2026-11"
RUBRIC_VERSION = "rubric-v1"
logger = logging.getLogger("hertex.crm")


def phone_key(value: Optional[str]) -> str:
    return re.sub(r"\D", "", value or "")


def dedupe_key(email: Optional[str], phone: Optional[str]) -> Optional[str]:
    if email:
        return f"email:{email.strip().lower()}"
    digits = phone_key(phone)
    return f"phone:{digits}" if digits else None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def require_tenant(user: User) -> UUID:
    tenant_id = user.tenant_id
    if tenant_id is None:
        raise ForbiddenError("Tenant context required")
    return tenant_id


async def get_scoped(db: AsyncSession, model, item_id: UUID, user: User):
    obj = await db.scalar(tenant_scoped(select(model), model, user).where(model.id == item_id))
    if obj is None:
        raise NotFoundError(f"{model.__name__} not found")
    return obj


async def seed_default_pipeline(db: AsyncSession, tenant_id: UUID) -> None:
    defaults = [
        ("qualification", "Qualification", 10, 20, False, False),
        ("proposal", "Proposal", 20, 40, False, False),
        ("negotiation", "Negotiation", 30, 65, False, False),
        ("won", "Won", 40, 100, True, False),
        ("lost", "Lost", 50, 0, False, True),
    ]
    for code, name, sequence, probability, is_won, is_lost in defaults:
        existing = await db.scalar(
            select(Stage).where(Stage.tenant_id == tenant_id, Stage.code == code)
        )
        if existing is None:
            db.add(
                Stage(
                    tenant_id=tenant_id,
                    code=code,
                    name=name,
                    sequence=sequence,
                    probability_default=probability,
                    is_won=is_won,
                    is_lost=is_lost,
                )
            )
    sources = [
        ("manual", "Manual", "manual"),
        ("website", "Website", "website"),
        ("referral", "Referral", "referral"),
        ("whatsapp", "WhatsApp", "whatsapp"),
        ("instagram", "Instagram", "instagram"),
        ("facebook", "Facebook", "facebook"),
        ("meta_lead_ads", "Meta lead ads", "meta"),
        ("event", "Event", "event"),
    ]
    for code, name, channel in sources:
        existing = await db.scalar(
            select(LeadSource).where(LeadSource.tenant_id == tenant_id, LeadSource.code == code)
        )
        if existing is None:
            db.add(
                LeadSource(
                    tenant_id=tenant_id,
                    code=code,
                    name=name,
                    channel=channel,
                )
            )
    await db.flush()


async def capture_consent(
    db: AsyncSession,
    tenant_id: UUID,
    *,
    subject_type: str,
    subject_id: UUID,
    channel: str,
    status: str,
    source: str,
    purpose: str = "marketing",
    policy_version: str = CONSENT_POLICY,
    proof_ref: Optional[str] = None,
    captured_at: Optional[datetime] = None,
    actor_id: Optional[UUID] = None,
) -> ConsentRecord:
    if subject_type not in {"lead", "contact"}:
        raise ValidationError("Consent subject must be a lead or contact")
    purpose = (purpose or "").strip().lower()
    if not purpose:
        raise ValidationError("Consent purpose is required")
    model = Lead if subject_type == "lead" else Contact
    subject = await db.scalar(
        select(model).where(model.id == subject_id, model.tenant_id == tenant_id)
    )
    if subject is None:
        raise NotFoundError(f"{subject_type.title()} not found")

    record = ConsentRecord(
        tenant_id=tenant_id,
        created_by_id=actor_id,
        subject_type=subject_type,
        subject_id=subject_id,
        channel=channel,
        purpose=purpose,
        status=status,
        source=source,
        policy_version=policy_version,
        proof_ref=proof_ref,
        captured_at=captured_at or _now(),
    )
    db.add(record)
    if purpose == "marketing":
        if channel == "whatsapp":
            subject.whatsapp_opt_in = status == "opted_in"
        subject.consent_captured_at = record.captured_at
        subject.consent_source = source
    await db.flush()
    return record


async def current_consent(
    db: AsyncSession,
    tenant_id: UUID,
    subject_type: str,
    subject_id: UUID,
    channel: str,
    *,
    purpose: Optional[str] = "marketing",
) -> Optional[ConsentRecord]:
    stmt = select(ConsentRecord).where(
        ConsentRecord.tenant_id == tenant_id,
        ConsentRecord.subject_type == subject_type,
        ConsentRecord.subject_id == subject_id,
        ConsentRecord.channel == channel,
    )
    if purpose is not None:
        stmt = stmt.where(ConsentRecord.purpose == purpose)
    return await db.scalar(
        stmt.order_by(ConsentRecord.captured_at.desc(), ConsentRecord.created_at.desc()).limit(1)
    )


async def find_or_create_lead(
    db: AsyncSession,
    tenant_id: UUID,
    *,
    name: str,
    email: Optional[str] = None,
    phone: Optional[str] = None,
    source: str = "manual",
    external_ref: Optional[str] = None,
    whatsapp_opt_in: bool = False,
    utm_source: Optional[str] = None,
    utm_medium: Optional[str] = None,
    utm_campaign: Optional[str] = None,
    actor_id: Optional[UUID] = None,
) -> tuple[Lead, bool]:
    lead: Optional[Lead] = None
    if external_ref:
        lead = await db.scalar(
            select(Lead).where(Lead.tenant_id == tenant_id, Lead.external_ref == external_ref)
        )
    if lead is None and email:
        lead = await db.scalar(
            select(Lead).where(
                Lead.tenant_id == tenant_id,
                func.lower(Lead.email) == email.strip().lower(),
            )
        )
    if lead is None and phone:
        candidates = await db.scalars(
            select(Lead).where(Lead.tenant_id == tenant_id, Lead.phone.is_not(None))
        )
        target = phone_key(phone)
        lead = next((item for item in candidates if phone_key(item.phone) == target), None)

    created = lead is None
    if lead is None:
        lead = Lead(
            tenant_id=tenant_id,
            created_by_id=actor_id,
            name=name,
            email=email,
            phone=phone,
            source=source,
            status="new",
            whatsapp_opt_in=whatsapp_opt_in,
            external_ref=external_ref,
            dedupe_key=dedupe_key(email, phone),
            utm_source=utm_source,
            utm_medium=utm_medium,
            utm_campaign=utm_campaign,
        )
        db.add(lead)
        await db.flush()
        await assign_territory(db, tenant_id, lead, lead_context(lead))
        await rescore_lead(db, lead, source_event_id=f"lead:{lead.id}:created", commit=False)
        await enroll_journeys(db, tenant_id, "lead.created", lead=lead)
    else:
        if whatsapp_opt_in and not lead.whatsapp_opt_in:
            lead.whatsapp_opt_in = True
        if external_ref and not lead.external_ref:
            lead.external_ref = external_ref
        for field, value in (
            ("utm_source", utm_source),
            ("utm_medium", utm_medium),
            ("utm_campaign", utm_campaign),
        ):
            if value and not getattr(lead, field):
                setattr(lead, field, value)
        await db.flush()
    return lead, created


async def record_engagement(
    db: AsyncSession,
    tenant_id: UUID,
    *,
    channel: str,
    direction: str,
    occurred_at: Optional[datetime],
    lead_id: Optional[UUID],
    summary: Optional[str],
    payload: dict[str, Any],
    external_ref: Optional[str] = None,
    contact_id: Optional[UUID] = None,
    deal_id: Optional[UUID] = None,
    actor_id: Optional[UUID] = None,
    commit: bool = True,
) -> Optional[Engagement]:
    if external_ref:
        existing = await db.scalar(
            select(Engagement).where(
                Engagement.tenant_id == tenant_id,
                Engagement.channel == channel,
                Engagement.external_ref == external_ref,
            )
        )
        if existing is not None:
            return None

    event_id = external_ref or f"engagement:{uuid4().hex}"
    engagement = Engagement(
        tenant_id=tenant_id,
        created_by_id=actor_id,
        channel=channel,
        direction=direction,
        occurred_at=occurred_at or _now(),
        lead_id=lead_id,
        contact_id=contact_id,
        deal_id=deal_id,
        external_ref=external_ref,
        summary=summary,
        payload=payload,
        source_event_id=event_id,
    )
    db.add(engagement)
    if lead_id:
        lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.tenant_id == tenant_id))
        if lead is not None:
            lead.engagement_count = (lead.engagement_count or 0) + 1
            lead.last_activity_at = engagement.occurred_at
            if direction == "inbound" and lead.status == "new":
                lead.status = "contacted"
            await rescore_lead(
                db, lead, source_event_id=f"{event_id}:score", commit=False
            )
    await db.flush()
    if commit:
        await db.commit()
        await db.refresh(engagement)
        await publish(
            "engagement.received",
            {
                "tenant_id": str(tenant_id),
                "engagement_id": str(engagement.id),
                "lead_id": str(lead_id) if lead_id else None,
                "channel": channel,
            },
        )
    return engagement


async def ingest_channel_message(
    db: AsyncSession,
    tenant_id: UUID,
    *,
    message_id: str,
    phone: str,
    contact_name: str | None,
    body: str,
    occurred_at: Optional[datetime],
    payload: dict[str, Any],
    actor_id: UUID | None = None,
) -> tuple[Lead, Engagement]:
    from app.modules.crm.intake import intake_lead
    from app.modules.crm.schemas import LeadIntakeRequest

    request = LeadIntakeRequest(
        version="1.0",
        provider="whatsapp",
        source="whatsapp",
        channel="whatsapp",
        external_event_id=message_id,
        name=contact_name or f"WhatsApp {phone}",
        phone=phone,
        occurred_at=occurred_at,
        attributes={"message_id": message_id, "body_preview": body[:200]},
    )
    lead, _created, _duplicate, _matched_by, _event, _touchpoint = await intake_lead(
        db,
        tenant_id,
        request,
        actor_id=actor_id,
        commit=False,
    )
    engagement = await record_engagement(
        db,
        tenant_id,
        channel="whatsapp",
        direction="inbound",
        occurred_at=occurred_at,
        lead_id=lead.id,
        summary=body[:200] or "WhatsApp message received",
        payload=payload,
        external_ref=f"whatsapp:{message_id}",
        actor_id=actor_id,
        commit=False,
    )
    if engagement is None:
        raise ConflictError("WhatsApp message has already been ingested")
    await assign_inbox_conversation(
        db,
        tenant_id=tenant_id,
        actor_id=actor_id,
        conversation_key=phone,
        channel="whatsapp",
        assignee_id=None,
        status="open",
        sla_minutes=60,
        external_ref=message_id,
        lead_id=lead.id,
    )
    await db.commit()
    await db.refresh(lead)
    await db.refresh(engagement)
    logger.info(
        "crm.ingest.whatsapp lead_id=%s message_id=%s tenant_id=%s",
        lead.id,
        message_id,
        tenant_id,
        extra={"correlation_id": get_correlation_id(), "tenant_id": str(tenant_id)},
    )
    return lead, engagement


async def ingest_meta_lead(
    db: AsyncSession,
    tenant_id: UUID,
    *,
    external_ref: str,
    name: str,
    email: str | None,
    phone: str | None,
    utm_source: str | None,
    utm_medium: str | None,
    utm_campaign: str | None,
    payload: dict[str, Any],
    actor_id: UUID | None = None,
) -> tuple[Lead, bool]:
    from app.modules.crm.intake import intake_lead
    from app.modules.crm.schemas import LeadIntakeRequest

    request = LeadIntakeRequest(
        version="1.0",
        provider="meta",
        source="meta_lead_ads",
        channel="meta",
        external_event_id=external_ref,
        external_lead_id=external_ref,
        name=name,
        email=email,
        phone=phone,
        utm_source=utm_source or "meta_lead_ads",
        utm_medium=utm_medium,
        utm_campaign=utm_campaign,
        attributes={
            "form_id": payload.get("form_id"),
            "ad_id": payload.get("ad_id"),
            "campaign_id": payload.get("campaign_id"),
        },
    )
    lead, created, _duplicate, _matched_by, _event, _touchpoint = await intake_lead(
        db,
        tenant_id,
        request,
        actor_id=actor_id,
        commit=False,
    )
    await record_engagement(
        db,
        tenant_id,
        channel="meta_lead_ads",
        direction="inbound",
        occurred_at=_now(),
        lead_id=lead.id,
        summary=f"Meta lead {external_ref}",
        payload=payload,
        external_ref=f"meta_lead:{external_ref}",
        actor_id=actor_id,
        commit=False,
    )
    await db.commit()
    await db.refresh(lead)
    logger.info(
        "crm.ingest.meta_lead lead_id=%s created=%s external_ref=%s tenant_id=%s",
        lead.id,
        created,
        external_ref,
        tenant_id,
        extra={"correlation_id": get_correlation_id(), "tenant_id": str(tenant_id)},
    )
    return lead, created


async def enqueue_outbox(
    db: AsyncSession,
    tenant_id: UUID,
    event_type: str,
    *,
    entity_type: str,
    entity_id: Optional[UUID],
    payload: dict[str, Any],
    correlation_id: Optional[str] = None,
) -> OutboxEvent:
    event = OutboxEvent(
        tenant_id=tenant_id,
        event_type=event_type,
        entity_type=entity_type,
        entity_id=entity_id,
        payload=payload,
        correlation_id=correlation_id or get_correlation_id(),
    )
    db.add(event)
    await db.flush()
    if event_type == "lead.created" and entity_id is not None:
        try:
            from app.modules.ai_calling.event_service import mirror_crm_lead_event

            await mirror_crm_lead_event(
                db,
                tenant_id=tenant_id,
                lead_id=entity_id,
                payload=payload,
                correlation_id=correlation_id or event.correlation_id,
            )
        except Exception:
            logger.exception(
                "crm.lead_created_ai_calling_mirror_failed",
                extra={"tenant_id": str(tenant_id), "lead_id": str(entity_id)},
            )
    return event


async def dispatch_outbox(db: AsyncSession, user: User) -> int:
    events = list(
        (
            await db.scalars(
                tenant_scoped(select(OutboxEvent), OutboxEvent, user).where(
                    OutboxEvent.status == "pending"
                )
            )
        ).all()
    )
    for event in events:
        event.attempts += 1
        await publish(
            event.event_type,
            {
                "tenant_id": str(event.tenant_id) if event.tenant_id else None,
                "entity_type": event.entity_type,
                "entity_id": str(event.entity_id) if event.entity_id else None,
                **event.payload,
            },
            correlation_id=event.correlation_id,
        )
        event.status = "dispatched"
        event.dispatched_at = _now()
    await db.commit()
    return len(events)


async def convert_lead(
    db: AsyncSession, user: User, lead_id: UUID, request: LeadConvertRequest
) -> dict[str, Any]:
    lead = await get_scoped(db, Lead, lead_id, user)
    if lead.converted_deal_id:
        raise ConflictError("Lead has already been converted")
    if lead.status in {"won", "lost", "converted"}:
        raise ConflictError("A closed lead cannot be converted")

    stage = None
    if request.stage_id:
        stage = await get_scoped(db, Stage, request.stage_id, user)
    elif request.stage:
        stage = await db.scalar(
            select(Stage).where(Stage.tenant_id == require_tenant(user), Stage.code == request.stage)
        )

    tenant_id = require_tenant(user)
    company_id = None
    if lead.company_name:
        company = await find_matching_company(db, tenant_id, lead.company_name)
        if company is None:
            company = Company(
                tenant_id=tenant_id,
                created_by_id=user.id,
                name=lead.company_name,
                source=lead.source,
                email=lead.email,
                phone=lead.phone,
                owner_id=lead.owner_id,
            )
            db.add(company)
            await db.flush()
        else:
            if lead.email and not company.email:
                company.email = lead.email
            if lead.phone and not company.phone:
                company.phone = lead.phone
            if lead.owner_id and not company.owner_id:
                company.owner_id = lead.owner_id
        company_id = company.id

    contact_id = None
    if request.create_contact and (lead.name or lead.email or lead.phone):
        contact, _matched_by = await find_matching_contact(
            db, tenant_id, email=lead.email, phone=lead.phone
        )
        if contact is not None:
            contact_id = contact.id
            if contact.company_id is None and company_id is not None:
                contact.company_id = company_id
            if lead.whatsapp_opt_in and not contact.whatsapp_opt_in:
                await capture_consent(
                    db,
                    tenant_id,
                    subject_type="contact",
                    subject_id=contact_id,
                    channel="whatsapp",
                    status="opted_in",
                    source="lead.conversion",
                    actor_id=user.id,
                )
            await db.flush()
        else:
            first, _, last = (lead.name or "").partition(" ")
            contact = Contact(
                tenant_id=tenant_id,
                created_by_id=user.id,
                company_id=company_id,
                first_name=first or "Lead",
                last_name=last,
                email=lead.email,
                phone=lead.phone,
                whatsapp_opt_in=lead.whatsapp_opt_in,
                owner_id=lead.owner_id,
                dedupe_key=dedupe_key(lead.email, lead.phone),
            )
            db.add(contact)
            await db.flush()
            contact_id = contact.id
            if lead.whatsapp_opt_in:
                await capture_consent(
                    db,
                    tenant_id,
                    subject_type="contact",
                    subject_id=contact_id,
                    channel="whatsapp",
                    status="opted_in",
                    source="lead.conversion",
                    actor_id=user.id,
                )

    from app.modules.sales.service import find_or_create_customer

    customer_name = (lead.company_name or lead.name or "CRM customer").strip()
    customer, _ = await find_or_create_customer(
        db,
        tenant_id=tenant_id,
        actor_id=user.id,
        name=customer_name,
        email=lead.email,
        phone=lead.phone,
        notes=f"Created from CRM lead {lead.id}",
    )
    customer_id = customer.id
    if company_id is not None:
        company = await db.get(Company, company_id)
        if company is not None and company.linked_customer_id is None:
            company.linked_customer_id = customer.id
    if contact_id is not None:
        contact = await db.get(Contact, contact_id)
        if contact is not None and contact.linked_customer_id is None:
            contact.linked_customer_id = customer.id

    deal = Deal(
        tenant_id=tenant_id,
        created_by_id=user.id,
        name=request.deal_name or f"{lead.name} opportunity",
        company_id=company_id,
        contact_id=contact_id,
        lead_id=lead.id,
        stage=stage.code if stage else (request.stage or "qualification"),
        stage_id=stage.id if stage else None,
        amount=request.amount if request.amount is not None else lead.estimated_value or Decimal("0"),
        probability=stage.probability_default if stage else 20,
        weighted_amount=(request.amount if request.amount is not None else lead.estimated_value or Decimal("0"))
        * Decimal((stage.probability_default if stage else 20) / 100),
        expected_close_date=request.expected_close_date,
        owner_id=lead.owner_id or user.id,
        territory_id=lead.territory_id,
        linked_customer_id=customer.id,
    )
    db.add(deal)
    await db.flush()
    if deal.territory_id is None:
        await assign_territory(
            db,
            require_tenant(user),
            deal,
            {**lead_context(lead), "amount": str(deal.amount or 0)},
        )
    weighted = Decimal(deal.amount or 0) * Decimal(deal.probability or 0) / Decimal(100)
    deal.weighted_amount = weighted.quantize(Decimal("0.01"))

    lead.status = "converted"
    lead.converted_deal_id = deal.id
    await rescore_lead(db, lead, user=user, source_event_id=f"lead:{lead.id}:converted", commit=False)
    await enqueue_outbox(
        db,
        require_tenant(user),
        "lead.converted",
        entity_type="Lead",
        entity_id=lead.id,
        payload={
            "lead_id": str(lead.id),
            "deal_id": str(deal.id),
            "company_id": str(company_id) if company_id else None,
            "contact_id": str(contact_id) if contact_id else None,
            "customer_id": str(customer_id),
        },
    )
    await record_audit(
        db,
        user=user,
        action="convert",
        module="crm",
        entity="Lead",
        entity_id=lead.id,
        changes={"deal_id": str(deal.id), "status": "converted"},
    )
    await db.commit()
    await publish(
        "lead.converted",
        {
            "tenant_id": str(require_tenant(user)),
            "lead_id": str(lead.id),
            "deal_id": str(deal.id),
            "company_id": str(company_id) if company_id else None,
            "contact_id": str(contact_id) if contact_id else None,
            "customer_id": str(customer_id),
        },
    )
    return {
        "lead_id": lead.id,
        "deal_id": deal.id,
        "company_id": company_id,
        "contact_id": contact_id,
        "customer_id": customer_id,
        "events": ["lead.converted"],
    }


def validate_deal_probability(probability: int, *, is_won: bool = False, is_lost: bool = False) -> None:
    if probability < 0 or probability > 100:
        raise ValidationError("Deal probability must be between 0 and 100")
    if is_won and probability != 100:
        raise ValidationError("Won deals must have probability 100")
    if is_lost and probability != 0:
        raise ValidationError("Lost deals must have probability 0")


def validate_deal_close_dates(deal: Deal, *, previous_close_date: Optional[date] = None) -> None:
    if deal.expected_close_date and deal.next_step_due and deal.next_step_due > deal.expected_close_date:
        raise ValidationError("Next step due date cannot be after the expected close date")
    if (deal.won_at or deal.lost_at) and deal.expected_close_date and previous_close_date != deal.expected_close_date:
        raise ValidationError("Expected close date cannot change after a deal is closed")


async def validate_deal_mutation(
    db: AsyncSession,
    user: User,
    deal: Deal,
    data: dict[str, Any],
    *,
    previous_close_date: Optional[date] = None,
    creating: bool = False,
) -> None:
    if "probability" in data and data["probability"] is not None:
        validate_deal_probability(int(data["probability"]))
    if deal.won_at is not None:
        if int(deal.probability or 0) != 100:
            raise ValidationError("Won deals must have probability 100")
        if "stage" in data or "stage_id" in data:
            raise ValidationError("Cannot change the stage of a closed deal; reopen it first")
        if "expected_close_date" in data:
            raise ValidationError("Expected close date cannot change after a deal is closed")
    if deal.lost_at is not None:
        if int(deal.probability or 0) != 0:
            raise ValidationError("Lost deals must have probability 0")
        if "stage" in data or "stage_id" in data:
            raise ValidationError("Cannot change the stage of a closed deal; reopen it first")
        if "expected_close_date" in data:
            raise ValidationError("Expected close date cannot change after a deal is closed")
    if deal.won_at is None and deal.lost_at is None:
        if data.get("stage") in {"won", "lost"}:
            raise ValidationError("Use the win or lose action to close a deal")
        target_stage: Optional[Stage] = None
        if data.get("stage_id") is not None:
            target_stage = await db.scalar(
                select(Stage).where(
                    Stage.id == data["stage_id"],
                    Stage.tenant_id == require_tenant(user),
                )
            )
        elif data.get("stage") is not None:
            target_stage = await db.scalar(
                select(Stage).where(
                    Stage.code == data["stage"],
                    Stage.tenant_id == require_tenant(user),
                )
            )
        if target_stage is not None:
            if target_stage.is_won or target_stage.is_lost:
                raise ValidationError("Use the win or lose action to close a deal")
            if not creating:
                current_stage = await db.scalar(
                    select(Stage).where(
                        Stage.code == deal.stage,
                        Stage.tenant_id == require_tenant(user),
                    )
                )
                if (
                    current_stage is not None
                    and target_stage.code != current_stage.code
                    and target_stage.sequence <= current_stage.sequence
                ):
                    raise ValidationError("Deals can only move forward to a later stage")
            if data.get("probability") is None:
                deal.probability = target_stage.probability_default
            elif not creating and int(data["probability"]) != target_stage.probability_default:
                raise ValidationError("Stage probability must match the target stage default")
            deal.stage = target_stage.code
            deal.stage_id = target_stage.id
    validate_deal_close_dates(deal, previous_close_date=previous_close_date)


async def transition_deal(
    db: AsyncSession,
    user: User,
    deal_id: UUID,
    action: str,
    request: DealStageRequest,
) -> Deal:
    deal = await get_scoped(db, Deal, deal_id, user)
    if deal.won_at:
        if action == "win":
            return deal
        raise ConflictError("Deal is already closed")
    if deal.lost_at:
        if action == "lose":
            return deal
        raise ConflictError("Deal is already closed")

    stage = None
    if request.stage_id:
        stage = await get_scoped(db, Stage, request.stage_id, user)
    elif request.stage:
        stage = await db.scalar(
            select(Stage).where(Stage.tenant_id == require_tenant(user), Stage.code == request.stage)
        )

    previous_close_date = deal.expected_close_date
    if request.expected_close_date is not None and (deal.won_at or deal.lost_at):
        raise ValidationError("Expected close date cannot change after a deal is closed")
    if request.expected_close_date is not None:
        deal.expected_close_date = request.expected_close_date
    if request.probability is not None:
        validate_deal_probability(request.probability)

    if action == "win":
        if request.probability is not None and request.probability != 100:
            raise ValidationError("Won deals must have probability 100")
        if (deal.amount or Decimal("0")) <= 0:
            raise ValidationError("A deal needs an amount greater than zero before it can be won")
        if await _count_deal_activities(db, require_tenant(user), deal) < 1:
            raise ValidationError("Log at least one activity before closing a deal as won")
        stage = stage or await db.scalar(
            select(Stage).where(Stage.tenant_id == require_tenant(user), Stage.is_won.is_(True))
        )
        if stage and not stage.is_won:
            raise ValidationError("Target stage is not a won stage")
        deal.stage = stage.code if stage else "won"
        deal.stage_id = stage.id if stage else None
        deal.probability = 100
        deal.won_at = _now()
        deal.won_event_id = f"deal.won:{deal.id}"
        event_type = "deal.won"
    elif action == "lose":
        if request.probability is not None and request.probability != 0:
            raise ValidationError("Lost deals must have probability 0")
        if not (request.reason or "").strip():
            raise ValidationError("A lost reason is required")
        stage = stage or await db.scalar(
            select(Stage).where(Stage.tenant_id == require_tenant(user), Stage.is_lost.is_(True))
        )
        if stage and not stage.is_lost:
            raise ValidationError("Target stage is not a lost stage")
        deal.stage = stage.code if stage else "lost"
        deal.stage_id = stage.id if stage else None
        deal.probability = 0
        deal.lost_at = _now()
        deal.lost_reason = request.reason
        event_type = "deal.lost"
    else:
        if stage is None:
            raise ValidationError("A target stage is required")
        if stage.is_won or stage.is_lost:
            raise ValidationError("Use the win/lose action to close a deal")
        current = await db.scalar(
            select(Stage).where(
                Stage.tenant_id == require_tenant(user), Stage.code == deal.stage
            )
        )
        if current and stage.sequence <= current.sequence:
            raise ValidationError("Deals can only move forward to a later stage")
        if request.probability is not None and request.probability != stage.probability_default:
            raise ValidationError("Stage probability must match the target stage default")
        deal.stage = stage.code
        deal.stage_id = stage.id
        deal.probability = stage.probability_default
        event_type = "deal.advanced"

    if request.next_step:
        deal.next_step = request.next_step
    if request.next_step_due:
        deal.next_step_due = request.next_step_due
    validate_deal_close_dates(deal, previous_close_date=previous_close_date)
    deal.weighted_amount = (Decimal(deal.amount or 0) * Decimal(deal.probability or 0) / Decimal(100)).quantize(Decimal("0.01"))

    if deal.lead_id:
        lead = await db.scalar(
            select(Lead).where(
                Lead.id == deal.lead_id, Lead.tenant_id == require_tenant(user)
            )
        )
        if lead is not None and event_type == "deal.won":
            lead.status = "won"
            lead.lost_reason = None
            await rescore_lead(db, lead, user=user, source_event_id=f"{deal.won_event_id}:score", commit=False)
        elif lead is not None and event_type == "deal.lost":
            lead.status = "lost"
            lead.lost_reason = request.reason
            await rescore_lead(db, lead, user=user, source_event_id=f"deal.lost:{deal.id}:score", commit=False)

    tenant_id = require_tenant(user)
    if event_type == "deal.won":
        await calculate_commissions_for_deal(db, tenant_id, deal)
        if deal.lead_id:
            lead = await db.scalar(
                select(Lead).where(Lead.id == deal.lead_id, Lead.tenant_id == tenant_id)
            )
            if lead is not None:
                await enroll_journeys(
                    db, tenant_id, "deal.won", lead=lead, deal=deal
                )
    elif event_type == "deal.lost":
        await reverse_commissions_for_deal(db, tenant_id, deal.id, request.reason or "Deal lost")

    await enqueue_outbox(
        db,
        tenant_id,
        event_type,
        entity_type="Deal",
        entity_id=deal.id,
        payload={
            "deal_id": str(deal.id),
            "stage": deal.stage,
            "amount": str(deal.amount),
            "lead_id": str(deal.lead_id) if deal.lead_id else None,
        },
    )
    await record_audit(
        db,
        user=user,
        action="transition",
        module="crm",
        entity="Deal",
        entity_id=deal.id,
        changes={"action": action, "stage": deal.stage, "reason": request.reason},
    )
    await db.commit()
    await publish(
        event_type,
        {
            "tenant_id": str(require_tenant(user)),
            "deal_id": str(deal.id),
            "lead_id": str(deal.lead_id) if deal.lead_id else None,
            "stage": deal.stage,
        },
    )
    return deal


async def merge_leads(db: AsyncSession, user: User, primary_id: UUID, duplicate_id: UUID) -> Lead:
    primary = await get_scoped(db, Lead, primary_id, user)
    duplicate = await get_scoped(db, Lead, duplicate_id, user)
    if primary.id == duplicate.id:
        raise ValidationError("Cannot merge a lead into itself")

    tenant_id = require_tenant(user)
    for model in (
        Deal,
        Engagement,
        InboxAssignment,
        JourneyEnrollment,
        EmailEvent,
        Call,
    ):
        rows = await db.scalars(
            select(model).where(model.tenant_id == tenant_id, model.lead_id == duplicate.id)
        )
        for row in rows:
            row.lead_id = primary.id
    lead_activities = await db.scalars(
        select(Activity).where(
            Activity.tenant_id == tenant_id,
            Activity.related_entity == "lead",
            Activity.related_id == duplicate.id,
        )
    )
    for activity in lead_activities:
        activity.related_id = primary.id
    consent_rows = await db.scalars(
        select(ConsentRecord).where(
            ConsentRecord.tenant_id == tenant_id,
            ConsentRecord.subject_type == "lead",
            ConsentRecord.subject_id == duplicate.id,
        )
    )
    for row in consent_rows:
        row.subject_id = primary.id

    primary.engagement_count = (primary.engagement_count or 0) + (duplicate.engagement_count or 0)
    primary.last_activity_at = max(
        [value for value in (primary.last_activity_at, duplicate.last_activity_at) if value],
        default=None,
    )
    if not primary.phone and duplicate.phone:
        primary.phone = duplicate.phone
    if not primary.email and duplicate.email:
        primary.email = duplicate.email
    duplicate.is_active = False
    duplicate.notes = f"{duplicate.notes or ''}\nMerged into {primary.id}".strip()
    await rescore_lead(db, primary, user=user, source_event_id=f"lead:{primary.id}:merge", commit=False)
    await enqueue_outbox(
        db,
        require_tenant(user),
        "lead.merged",
        entity_type="Lead",
        entity_id=primary.id,
        payload={"primary_id": str(primary.id), "duplicate_id": str(duplicate.id)},
    )
    await record_audit(
        db,
        user=user,
        action="merge",
        module="crm",
        entity="Lead",
        entity_id=primary.id,
        changes={"duplicate_id": str(duplicate.id)},
    )
    await db.commit()
    return primary


async def create_engagement(db: AsyncSession, user: User, request: EngagementCreate) -> Engagement:
    engagement = await record_engagement(
        db,
        require_tenant(user),
        channel=request.channel,
        direction=request.direction,
        occurred_at=request.occurred_at,
        lead_id=request.lead_id,
        contact_id=request.contact_id,
        deal_id=request.deal_id,
        external_ref=request.external_ref,
        summary=request.summary,
        payload=request.payload,
        actor_id=user.id,
        commit=False,
    )
    if engagement is None:
        raise ConflictError("Engagement already exists")
    await db.commit()
    await db.refresh(engagement)
    await publish(
        "engagement.received",
        {
            "tenant_id": str(require_tenant(user)),
            "engagement_id": str(engagement.id),
            "lead_id": str(engagement.lead_id) if engagement.lead_id else None,
            "contact_id": str(engagement.contact_id) if engagement.contact_id else None,
            "deal_id": str(engagement.deal_id) if engagement.deal_id else None,
            "channel": engagement.channel,
        },
    )
    return engagement


async def pipeline_report(db: AsyncSession, user: User) -> dict[str, Any]:
    deals = list((await db.scalars(tenant_scoped(select(Deal), Deal, user))).all())
    stages = list((await db.scalars(tenant_scoped(select(Stage), Stage, user))).all())
    total = len(deals)
    weighted = sum((deal.weighted_amount or Decimal("0") for deal in deals), Decimal("0"))
    stage_rows = []
    for stage in sorted(stages, key=lambda item: item.sequence):
        items = [deal for deal in deals if deal.stage == stage.code]
        stage_rows.append(
            {
                "code": stage.code,
                "name": stage.name,
                "sequence": stage.sequence,
                "count": len(items),
                "amount": str(sum((deal.amount or Decimal("0") for deal in items), Decimal("0"))),
                "weighted_amount": str(
                    sum((deal.weighted_amount or Decimal("0") for deal in items), Decimal("0"))
                ),
            }
        )
    owner_totals: dict[str, dict[str, Any]] = {}
    for deal in deals:
        key = str(deal.owner_id) if deal.owner_id else "unassigned"
        row = owner_totals.setdefault(key, {"owner_id": key, "count": 0, "amount": Decimal("0")})
        row["count"] += 1
        row["amount"] += deal.amount or Decimal("0")
    return {
        "total": total,
        "weighted_amount": weighted,
        "stages": stage_rows,
        "owners": [
            {"owner_id": row["owner_id"], "count": row["count"], "amount": str(row["amount"])}
            for row in owner_totals.values()
        ],
    }


async def assess_call(db: AsyncSession, user: User, call_id: UUID) -> CallAssessment:
    call = await get_scoped(db, Call, call_id, user)
    transcripts = list(
        (
            await db.scalars(
                select(CallTranscript)
                .where(CallTranscript.call_id == call.id)
                .order_by(CallTranscript.sequence)
            )
        ).all()
    )
    text = " ".join(item.text.lower() for item in transcripts)
    signals = {
        "budget": any(word in text for word in ("budget", "price", "cost")),
        "timeline": any(word in text for word in ("deadline", "timeline", "urgent", "this month")),
        "decision_maker": any(word in text for word in ("decision", "approve", "owner")),
        "objection": any(word in text for word in ("concern", "expensive", "objection")),
        "next_step": any(word in text for word in ("follow up", "demo", "proposal", "meeting")),
    }
    score = 35
    for key in ("budget", "timeline", "decision_maker", "next_step"):
        if signals[key]:
            score += 15
    if signals["objection"]:
        score -= 10
    score = max(0, min(100, score))
    next_action = "Book a follow-up demo" if signals["next_step"] else "Confirm next step with the prospect"
    assessment = CallAssessment(
        tenant_id=require_tenant(user),
        created_by_id=user.id,
        call_id=call.id,
        rubric_version=RUBRIC_VERSION,
        score=score,
        signals=signals,
        summary=f"Call covered {sum(1 for value in signals.values() if value)} of 5 qualification signals.",
        next_best_action=next_action,
        status="draft",
    )
    db.add(assessment)
    call.status = "assessed"
    if call.lead_id:
        await record_engagement(
            db,
            require_tenant(user),
            channel="call",
            direction=call.direction,
            occurred_at=call.started_at or _now(),
            lead_id=call.lead_id,
            summary=f"AI call assessment {score}/100",
            payload={"call_id": str(call.id), "signals": signals},
            external_ref=f"call:{call.id}",
            actor_id=user.id,
            commit=False,
        )
    await record_audit(
        db,
        user=user,
        action="assess",
        module="crm",
        entity="Call",
        entity_id=call.id,
        changes={"score": score, "rubric_version": RUBRIC_VERSION},
    )
    await db.commit()
    await publish(
        "call.assessed",
        {
            "tenant_id": str(require_tenant(user)),
            "call_id": str(call.id),
            "assessment_id": str(assessment.id),
            "score": score,
        },
    )
    return assessment


async def approve_assessment(
    db: AsyncSession, user: User, assessment_id: UUID, status: str
) -> CallAssessment:
    assessment = await get_scoped(db, CallAssessment, assessment_id, user)
    if assessment.status in {"approved", "rejected"}:
        raise ConflictError("Assessment has already been reviewed")
    assessment.status = status
    assessment.reviewer_id = user.id
    assessment.reviewed_at = _now()
    await record_audit(
        db,
        user=user,
        action="approve" if status == "approved" else "reject",
        module="crm",
        entity="CallAssessment",
        entity_id=assessment.id,
        changes={"status": status},
    )
    await db.commit()
    await publish(
        "call.assessment.reviewed",
        {
            "tenant_id": str(require_tenant(user)),
            "assessment_id": str(assessment.id),
            "call_id": str(assessment.call_id),
            "status": status,
        },
    )
    return assessment


async def create_social_post(db: AsyncSession, user: User, request: SocialPostCreate) -> SocialPost:
    account = await get_scoped(db, SocialAccount, request.account_id, user)
    if not account.is_active:
        raise ValidationError("Social account is inactive")
    post = SocialPost(
        tenant_id=require_tenant(user),
        created_by_id=user.id,
        account_id=account.id,
        body=request.body,
        media_refs=request.media_refs,
        status="draft",
        scheduled_at=request.scheduled_at,
        campaign_id=request.campaign_id,
    )
    db.add(post)
    await record_audit(
        db,
        user=user,
        action="create",
        module="crm",
        entity="SocialPost",
        entity_id=post.id,
        changes={"channel": account.channel, "status": "draft"},
    )
    await db.commit()
    await db.refresh(post)
    return post


async def approve_social_post(db: AsyncSession, user: User, post_id: UUID) -> SocialPost:
    post = await get_scoped(db, SocialPost, post_id, user)
    if post.status not in {"draft", "pending_approval"}:
        raise ConflictError("Only draft posts can be approved")
    post.status = "approved"
    post.approved_by_id = user.id
    await record_audit(
        db,
        user=user,
        action="approve",
        module="crm",
        entity="SocialPost",
        entity_id=post.id,
        changes={"status": "approved"},
    )
    await db.commit()
    return post


def _social_access_token(account: SocialAccount, *, operation: str = "using it") -> str:
    if not account.is_active:
        raise ValidationError("This social account is inactive")
    if not account.access_token_ciphertext or not account.access_token_nonce or not account.access_token_key_version:
        raise ValidationError(f"Connect this social account before {operation}")
    expires_at = account.token_expires_at
    if expires_at and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at and expires_at <= _now():
        raise ValidationError(
            f"The social connection expired; reconnect the account before {operation}"
        )
    try:
        return decrypt(
            account.access_token_ciphertext,
            account.access_token_nonce,
            account.access_token_key_version,
        )
    except SecretDecryptionError as exc:
        raise ValidationError("The social token is unreadable; reconnect the account") from exc


async def list_social_account_posts(
    db: AsyncSession,
    user: User,
    account_id: UUID,
    *,
    limit: int,
    after: str | None,
) -> dict[str, Any]:
    account = await get_scoped(db, SocialAccount, account_id, user)
    if account.channel not in {"facebook", "instagram"}:
        raise ValidationError(f"Reading posts is not supported for the {account.channel} channel")
    token = _social_access_token(account)
    if account.channel == "facebook":
        path = f"/{account.external_account_id}/feed"
        fields = "id,message,story,full_picture,permalink_url,created_time,likes.summary(true),comments.summary(true)"
        params = {"fields": fields, "limit": str(limit), "is_published": "true"}
    else:
        path = f"/{account.external_account_id}/media"
        fields = "id,caption,media_type,media_url,thumbnail_url,permalink,timestamp,like_count,comments_count"
        params = {"fields": fields, "limit": str(limit)}
    if after:
        params["after"] = after

    response = await _meta_request(path, token, method="GET", params=params)
    rows = response.get("data")
    if not isinstance(rows, list):
        raise ValidationError("Meta returned an invalid posts response")

    items: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            continue
        if account.channel == "facebook":
            likes = row.get("likes") or {}
            comments = row.get("comments") or {}
            likes_summary = likes.get("summary") if isinstance(likes, dict) else {}
            comments_summary = comments.get("summary") if isinstance(comments, dict) else {}
            items.append(
                {
                    "id": row["id"],
                    "text": row.get("message") or row.get("story") or "",
                    "media_url": row.get("full_picture"),
                    "permalink": row.get("permalink_url"),
                    "created_at": row.get("created_time"),
                    "media_type": "image" if row.get("full_picture") else None,
                    "like_count": likes_summary.get("total_count")
                    if isinstance(likes_summary, dict)
                    else None,
                    "comment_count": comments_summary.get("total_count")
                    if isinstance(comments_summary, dict)
                    else None,
                }
            )
        else:
            media_type = row.get("media_type")
            media_url = row.get("thumbnail_url") if media_type == "VIDEO" else (
                row.get("media_url") or row.get("thumbnail_url")
            )
            items.append(
                {
                    "id": row["id"],
                    "text": row.get("caption") or "",
                    "media_url": media_url,
                    "permalink": row.get("permalink"),
                    "created_at": row.get("timestamp"),
                    "media_type": media_type,
                    "like_count": row.get("like_count"),
                    "comment_count": row.get("comments_count"),
                }
            )

    paging = response.get("paging") or {}
    cursors = paging.get("cursors") if isinstance(paging, dict) else {}
    next_cursor = cursors.get("after") if isinstance(cursors, dict) else None
    return {
        "items": items,
        "next_cursor": next_cursor if isinstance(next_cursor, str) else None,
    }


async def like_facebook_post(
    db: AsyncSession,
    user: User,
    account_id: UUID,
    external_post_id: str,
) -> dict[str, bool]:
    account = await get_scoped(db, SocialAccount, account_id, user)
    if account.channel != "facebook":
        raise ValidationError("Meta does not support liking Instagram posts through this API")
    if not re.fullmatch(r"\d+_\d+", external_post_id):
        raise ValidationError("Invalid Facebook post identifier")
    token = _social_access_token(account)
    result = await _meta_request(
        f"/{external_post_id}/likes",
        token,
        method="POST",
    )
    if result.get("success") is not True:
        raise ValidationError("Meta did not confirm the Page like")
    await record_audit(
        db,
        user=user,
        action="like",
        module="crm",
        entity="SocialAccount",
        entity_id=account.id,
        changes={"external_post_id": external_post_id},
    )
    await db.commit()
    return {"success": True}


async def publish_social_post(db: AsyncSession, user: User, post_id: UUID) -> SocialPost:
    post = await get_scoped(db, SocialPost, post_id, user)
    if post.status not in {"approved", "scheduled"}:
        raise ConflictError("Social post must be approved before publishing")
    if post.external_post_id:
        raise ConflictError("Social post has already been published")
    account = await get_scoped(db, SocialAccount, post.account_id, user)
    access_token = _social_access_token(account, operation="publishing")

    if account.channel == "facebook":
        if not post.media_refs:
            result = await _meta_publish(
                f"/{account.external_account_id}/feed",
                access_token,
                {"message": post.body},
            )
        elif len(post.media_refs) == 1 and post.media_refs[0].startswith("https://"):
            result = await _meta_publish(
                f"/{account.external_account_id}/photos",
                access_token,
                {"url": post.media_refs[0], "caption": post.body},
            )
        else:
            raise ValidationError("Facebook publishing supports text or one publicly accessible HTTPS image")
    elif account.channel == "instagram":
        if len(post.media_refs) != 1 or not post.media_refs[0].startswith("https://"):
            raise ValidationError("Instagram publishing needs one publicly accessible HTTPS image URL")
        container = await _meta_publish(
            f"/{account.external_account_id}/media",
            access_token,
            {"image_url": post.media_refs[0], "caption": post.body},
        )
        creation_id = container.get("id")
        if not isinstance(creation_id, str) or not creation_id:
            raise ValidationError("Meta did not create an Instagram media container")
        result = await _meta_publish(
            f"/{account.external_account_id}/media_publish",
            access_token,
            {"creation_id": creation_id},
        )
    else:
        raise ValidationError(f"Publishing is not supported for the {account.channel} channel")
    external_post_id = result.get("id")
    if not isinstance(external_post_id, str) or not external_post_id:
        raise ValidationError("Meta did not return a published post identifier")
    post.external_post_id = external_post_id
    post.status = "published"
    post.published_at = _now()
    await enqueue_outbox(
        db,
        require_tenant(user),
        "social.post.published",
        entity_type="SocialPost",
        entity_id=post.id,
        payload={"post_id": str(post.id), "external_post_id": post.external_post_id},
    )
    await record_audit(
        db,
        user=user,
        action="publish",
        module="crm",
        entity="SocialPost",
        entity_id=post.id,
        changes={"external_post_id": post.external_post_id},
    )
    await db.commit()
    await publish(
        "social.post.published",
        {
            "tenant_id": str(require_tenant(user)),
            "post_id": str(post.id),
            "external_post_id": post.external_post_id,
        },
    )
    return post


async def _meta_publish(path: str, token: str, payload: dict[str, str]) -> dict[str, Any]:
    url = f"https://graph.facebook.com/{settings.META_GRAPH_API_VERSION}/{path.lstrip('/')}"
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {token}"},
                data=payload,
            )
    except httpx.HTTPError as exc:
        raise ValidationError("Meta publishing is unavailable; try again later") from exc
    if not response.is_success:
        raise ValidationError(
            "Meta rejected the post. Check the connected account's publishing permissions and content."
        )
    try:
        result = response.json()
    except ValueError as exc:
        raise ValidationError("Meta returned an invalid publishing response") from exc
    if not isinstance(result, dict) or result.get("error"):
        raise ValidationError("Meta returned an error while publishing")
    return result


async def _meta_request(
    path: str,
    token: str,
    *,
    method: str,
    params: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    url = f"https://graph.facebook.com/{settings.META_GRAPH_API_VERSION}/{path.lstrip('/')}"
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.request(
                method,
                url,
                headers={"Authorization": f"Bearer {token}"},
                params=params,
                json=json_body,
            )
    except httpx.HTTPError as exc:
        raise ValidationError("Meta is unavailable; try again later") from exc
    if not response.is_success:
        try:
            error_response = response.json()
        except ValueError:
            error_response = {}
        provider_error = error_response.get("error") if isinstance(error_response, dict) else None
        if isinstance(provider_error, dict):
            message = provider_error.get("message")
            code = provider_error.get("code")
            if isinstance(message, str) and message.strip():
                detail = re.sub(r"\s+", " ", message).strip()[:300]
                code_label = f" (code {code})" if isinstance(code, (int, str)) else ""
                raise ValidationError(f"Meta rejected the request{code_label}: {detail}")
        raise ValidationError("Meta rejected the request. Check the connected account's permissions.")
    try:
        result = response.json()
    except ValueError as exc:
        raise ValidationError("Meta returned an invalid response") from exc
    if not isinstance(result, dict) or result.get("error"):
        raise ValidationError("Meta returned an error while processing the request")
    return result


async def send_meta_inbox_reply(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    account_id: UUID,
    channel: str,
    conversation_key: str,
    recipient_id: str,
    body: str,
) -> dict[str, str]:
    account = await db.scalar(
        select(SocialAccount).where(
            SocialAccount.id == account_id,
            SocialAccount.tenant_id == tenant_id,
            SocialAccount.channel.in_(("facebook", "instagram")),
            SocialAccount.is_active.is_(True),
        )
    )
    if account is None:
        raise NotFoundError("Connected Meta account not found")
    if account.channel != channel:
        raise ValidationError("The selected account does not match this channel")

    expected_key = (
        f"{account.channel}:{account.external_account_id}:{recipient_id}"
    )
    if conversation_key != expected_key:
        raise ForbiddenError("The recipient does not belong to this conversation")

    assignment = await db.scalar(
        select(InboxAssignment).where(
            InboxAssignment.tenant_id == tenant_id,
            InboxAssignment.conversation_key == conversation_key,
        )
    )
    if assignment is None:
        raise NotFoundError("Inbox conversation not found; sync the inbox and try again")

    latest_inbound = await db.scalar(
        select(SocialMessage)
        .where(
            SocialMessage.tenant_id == tenant_id,
            SocialMessage.account_id == account.id,
            SocialMessage.direction == "inbound",
            SocialMessage.author_external_id == recipient_id,
        )
        .order_by(SocialMessage.posted_at.desc())
        .limit(1)
    )
    if latest_inbound is None:
        raise ForbiddenError("The customer must message this account before you can reply")
    latest_inbound_at = latest_inbound.posted_at
    if latest_inbound_at.tzinfo is None:
        latest_inbound_at = latest_inbound_at.replace(tzinfo=timezone.utc)
    if latest_inbound_at < _now() - timedelta(hours=24):
        raise ForbiddenError(
            "Meta only allows replies within 24 hours of the customer's latest message"
        )

    token = _social_access_token(account, operation="replying to inbox messages")
    metadata = account.provider_metadata if isinstance(account.provider_metadata, dict) else {}
    page_id = (
        account.external_account_id
        if account.channel == "facebook"
        else str(metadata.get("facebook_page_id") or "")
    )
    if not page_id:
        raise ValidationError("The Instagram account is missing its linked Facebook Page")

    response = await _meta_request(
        f"/{page_id}/messages",
        token,
        method="POST",
        json_body={
            "recipient": {"id": recipient_id},
            "messaging_type": "RESPONSE",
            "message": {"text": body.strip()},
        },
    )
    external_message_id = response.get("message_id")
    if not isinstance(external_message_id, (str, int)) or not str(external_message_id):
        raise ValidationError("Meta did not confirm that the reply was sent")
    external_message_id = str(external_message_id)

    existing = await db.scalar(
        select(SocialMessage.id).where(
            SocialMessage.tenant_id == tenant_id,
            SocialMessage.account_id == account.id,
            SocialMessage.external_message_id == external_message_id,
        )
    )
    if existing is None:
        db.add(
            SocialMessage(
                tenant_id=tenant_id,
                created_by_id=actor_id,
                account_id=account.id,
                external_message_id=external_message_id,
                direction="outbound",
                author_external_id=account.external_account_id,
                body=body.strip(),
                posted_at=_now(),
                payload={
                    "conversation_id": latest_inbound.payload.get("conversation_id")
                    if isinstance(latest_inbound.payload, dict)
                    else None,
                    "participant_id": recipient_id,
                    "participant_name": (
                        latest_inbound.payload.get("participant_name")
                        if isinstance(latest_inbound.payload, dict)
                        else None
                    ),
                    "source": "inbox_reply",
                },
            )
        )
    assignment.external_ref = external_message_id
    await db.commit()
    return {"message_id": external_message_id, "status": "sent"}


async def assign_inbox_conversation(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: Optional[UUID],
    conversation_key: str,
    channel: str,
    assignee_id: Optional[UUID],
    status: str,
    sla_minutes: int,
    external_ref: Optional[str] = None,
    lead_id: Optional[UUID] = None,
    contact_id: Optional[UUID] = None,
) -> InboxAssignment:
    assignment = await db.scalar(
        select(InboxAssignment).where(
            InboxAssignment.tenant_id == tenant_id,
            InboxAssignment.conversation_key == conversation_key,
        )
    )
    if assignment is None:
        assignment = InboxAssignment(
            tenant_id=tenant_id,
            created_by_id=actor_id,
            conversation_key=conversation_key,
            channel=channel,
            external_ref=external_ref,
            lead_id=lead_id,
            contact_id=contact_id,
        )
        db.add(assignment)
    assignment.assignee_id = assignee_id
    assignment.status = status
    assignment.sla_due_at = _now() + timedelta(minutes=sla_minutes)
    if status == "closed":
        assignment.closed_at = _now()
    await db.commit()
    await db.refresh(assignment)
    logger.info(
        "crm.inbox.assigned conversation_key=%s channel=%s assignee_id=%s tenant_id=%s",
        conversation_key,
        channel,
        assignee_id,
        tenant_id,
        extra={"correlation_id": get_correlation_id(), "tenant_id": str(tenant_id)},
    )
    return assignment


def _parse_meta_inbox_datetime(value: Any) -> datetime:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
        except ValueError:
            pass
    return _now()


async def sync_meta_inbox(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    cursors: dict[str, str],
) -> dict[str, Any]:
    accounts = list(
        (
            await db.scalars(
                select(SocialAccount)
                .where(
                    SocialAccount.tenant_id == tenant_id,
                    SocialAccount.channel.in_(("facebook", "instagram")),
                    SocialAccount.is_active.is_(True),
                )
                .order_by(SocialAccount.created_at.asc())
            )
        ).all()
    )
    results: list[dict[str, Any]] = []
    next_cursors: dict[str, str] = {}
    for account in accounts:
        account_id = str(account.id)
        result: dict[str, Any] = {
            "account_id": account_id,
            "channel": account.channel,
            "account_name": account.display_name or account.channel.title(),
            "conversations": 0,
            "messages_added": 0,
        }
        cursor = cursors.get(account_id)
        if cursor:
            next_cursors[account_id] = cursor
        if not account.access_token_ciphertext:
            result["error"] = "Reconnect this account before syncing conversations."
            results.append(result)
            continue
        try:
            token = decrypt(
                account.access_token_ciphertext,
                account.access_token_nonce or b"",
                account.access_token_key_version or 0,
            )
        except SecretDecryptionError:
            result["error"] = "This account token cannot be decrypted; reconnect the account."
            results.append(result)
            continue
        if account.token_expires_at and account.token_expires_at <= _now():
            result["error"] = "This account token has expired; reconnect the account."
            results.append(result)
            continue

        page_id = (
            account.external_account_id
            if account.channel == "facebook"
            else str((account.provider_metadata or {}).get("facebook_page_id") or "")
        )
        if not page_id:
            result["error"] = "The Instagram account is missing its linked Facebook Page."
            results.append(result)
            continue

        params = {
            "platform": "MESSENGER" if account.channel == "facebook" else "INSTAGRAM",
            "fields": (
                "id,updated_time,participants,messages.limit(20)"
                "{id,from,to,message,created_time}"
            ),
            "limit": "50",
        }
        if cursor:
            params["after"] = cursor
        try:
            response = await _meta_request(
                f"/{page_id}/conversations",
                token,
                method="GET",
                params=params,
            )
        except ValidationError as exc:
            result["error"] = exc.detail
            results.append(result)
            continue

        conversations = response.get("data")
        if not isinstance(conversations, list):
            conversations = []
        result["conversations"] = len(conversations)
        own_ids = {account.external_account_id, page_id}
        for conversation in conversations:
            if not isinstance(conversation, dict):
                continue
            conversation_id = conversation.get("id")
            if not isinstance(conversation_id, str) or not conversation_id:
                continue
            messages_edge = conversation.get("messages")
            thread_messages = (
                messages_edge.get("data", [])
                if isinstance(messages_edge, dict)
                else []
            )
            if not isinstance(thread_messages, list):
                thread_messages = []
            participants_edge = conversation.get("participants")
            participants = (
                participants_edge.get("data", [])
                if isinstance(participants_edge, dict)
                else []
            )
            participant_id = None
            participant_name = None
            for participant in participants:
                if not isinstance(participant, dict):
                    continue
                candidate_id = participant.get("id")
                if candidate_id and str(candidate_id) not in own_ids:
                    participant_id = str(candidate_id)
                    participant_name = participant.get("name") or participant.get("username")
                    break
            if not participant_id:
                for message in thread_messages:
                    if not isinstance(message, dict):
                        continue
                    sender = message.get("from")
                    sender_id = sender.get("id") if isinstance(sender, dict) else None
                    if sender_id and str(sender_id) not in own_ids:
                        participant_id = str(sender_id)
                        participant_name = sender.get("name") or sender.get("username")
                        break
            participant_id = participant_id or conversation_id
            conversation_key = (
                f"{account.channel}:{account.external_account_id}:{participant_id}"
            )
            latest_message_id = None
            latest_message_at = None
            message_ids = [
                str(message["id"])
                for message in thread_messages
                if isinstance(message, dict) and message.get("id")
            ]
            existing_ids = set()
            if message_ids:
                existing_ids = set(
                    (
                        await db.scalars(
                            select(SocialMessage.external_message_id).where(
                                SocialMessage.tenant_id == tenant_id,
                                SocialMessage.account_id == account.id,
                                SocialMessage.external_message_id.in_(message_ids),
                            )
                        )
                    ).all()
                )
            for message in thread_messages:
                if not isinstance(message, dict) or not message.get("id"):
                    continue
                external_message_id = str(message["id"])
                sender = message.get("from")
                sender_id = sender.get("id") if isinstance(sender, dict) else None
                direction = "outbound" if sender_id and str(sender_id) in own_ids else "inbound"
                posted_at = _parse_meta_inbox_datetime(message.get("created_time"))
                if latest_message_at is None or posted_at >= latest_message_at:
                    latest_message_id = external_message_id
                    latest_message_at = posted_at
                if external_message_id in existing_ids:
                    continue
                body = message.get("message")
                attachments = message.get("attachments")
                if not body and attachments:
                    body = "Attachment or non-text message"
                db.add(
                    SocialMessage(
                        tenant_id=tenant_id,
                        created_by_id=actor_id,
                        account_id=account.id,
                        external_message_id=external_message_id,
                        direction=direction,
                        author_external_id=str(sender_id) if sender_id else None,
                        body=str(body or ""),
                        posted_at=posted_at,
                        payload={
                            "conversation_id": conversation_id,
                            "participant_id": participant_id,
                            "participant_name": participant_name,
                            "source": "meta_sync",
                        },
                    )
                )
                existing_ids.add(external_message_id)
                result["messages_added"] += 1
            assignment = await db.scalar(
                select(InboxAssignment).where(
                    InboxAssignment.tenant_id == tenant_id,
                    InboxAssignment.conversation_key == conversation_key,
                )
            )
            if assignment is None:
                db.add(
                    InboxAssignment(
                        tenant_id=tenant_id,
                        created_by_id=actor_id,
                        conversation_key=conversation_key,
                        channel=account.channel,
                        external_ref=latest_message_id,
                    )
                )
            elif latest_message_id:
                assignment.external_ref = latest_message_id

        paging = response.get("paging") or {}
        page_cursors = paging.get("cursors") if isinstance(paging, dict) else {}
        after = page_cursors.get("after") if isinstance(page_cursors, dict) else None
        if isinstance(after, str) and after and after != cursor:
            next_cursors[account_id] = after
        else:
            next_cursors.pop(account_id, None)
        account.last_sync_at = _now()
        results.append(result)

    return {
        "accounts": results,
        "next_cursors": next_cursors,
        "has_more": bool(next_cursors),
    }


async def list_inbox_threads(db: AsyncSession, *, tenant_id: UUID) -> dict[str, Any]:
    social_rows = (
        await db.execute(
            select(SocialMessage, SocialAccount)
            .join(SocialAccount, SocialAccount.id == SocialMessage.account_id)
            .where(
                SocialMessage.tenant_id == tenant_id,
                SocialAccount.is_active.is_(True),
            )
            .order_by(SocialMessage.posted_at.desc())
            .limit(5000)
        )
    ).all()
    whatsapp_accounts = list(
        (
            await db.scalars(
                select(SocialAccount)
                .where(
                    SocialAccount.tenant_id == tenant_id,
                    SocialAccount.channel == "whatsapp",
                    SocialAccount.is_active.is_(True),
                )
                .order_by(SocialAccount.created_at.asc())
            )
        ).all()
    )
    whatsapp_by_id = {item.external_account_id: item for item in whatsapp_accounts}
    default_whatsapp = whatsapp_accounts[0] if whatsapp_accounts else None
    whatsapp_rows = list(
        (
            await db.scalars(
                select(ChannelMessage)
                .where(
                    ChannelMessage.tenant_id == tenant_id,
                    ChannelMessage.channel == "whatsapp",
                )
                .order_by(ChannelMessage.sent_at.desc(), ChannelMessage.created_at.desc())
                .limit(5000)
            )
        ).all()
    )
    assignments = list(
        (
            await db.scalars(
                select(InboxAssignment).where(InboxAssignment.tenant_id == tenant_id)
            )
        ).all()
    )
    assignments_by_key = {item.conversation_key: item for item in assignments}
    conversations: dict[str, dict[str, Any]] = {}

    def add_message(
        *,
        key: str,
        channel: str,
        account_id: UUID | None,
        account_name: str,
        participant_id: str,
        participant_name: str | None,
        message_id: str,
        direction: str,
        body: str,
        posted_at: datetime,
        delivery_status: str | None = None,
    ) -> None:
        thread = conversations.setdefault(
            key,
            {
                "conversation_key": key,
                "channel": channel,
                "account_id": account_id,
                "account_name": account_name,
                "participant_id": participant_id,
                "participant_name": participant_name,
                "messages": [],
            },
        )
        if participant_name and not thread["participant_name"]:
            thread["participant_name"] = participant_name
        thread["messages"].append(
            {
                "id": message_id,
                "direction": direction,
                "body": body or "Attachment or non-text message",
                "posted_at": posted_at,
                "delivery_status": delivery_status,
            }
        )

    for message, account in social_rows:
        payload = message.payload if isinstance(message.payload, dict) else {}
        participant_id = str(
            payload.get("participant_id") or message.author_external_id or
            payload.get("conversation_id") or "unknown"
        )
        key = f"{account.channel}:{account.external_account_id}:{participant_id}"
        add_message(
            key=key,
            channel=account.channel,
            account_id=account.id,
            account_name=account.display_name or account.channel.title(),
            participant_id=participant_id,
            participant_name=payload.get("participant_name"),
            message_id=message.external_message_id,
            direction=message.direction,
            body=message.body or "",
            posted_at=message.posted_at,
        )

    for message in whatsapp_rows:
        payload = message.payload if isinstance(message.payload, dict) else {}
        phone_number_id = str(payload.get("phone_number_id") or "")
        account = whatsapp_by_id.get(phone_number_id) or default_whatsapp
        account_ref = account.external_account_id if account else phone_number_id or "unknown"
        phone = message.contact_phone or "unknown"
        key = f"whatsapp:{account_ref}:{phone}"
        text = payload.get("body")
        if not text:
            text = (payload.get("text") or {}).get("body") if isinstance(payload.get("text"), dict) else ""
        add_message(
            key=key,
            channel="whatsapp",
            account_id=account.id if account else None,
            account_name=account.display_name if account else "WhatsApp",
            participant_id=phone,
            participant_name=message.contact_name,
            message_id=message.external_id or str(message.id),
            direction=message.direction,
            body=str(text or ""),
            posted_at=message.sent_at or message.created_at,
            delivery_status=message.status if message.direction == "outbound" else None,
        )

    items = []
    for key, thread in conversations.items():
        messages = sorted(thread["messages"], key=lambda item: item["posted_at"])
        assignment = assignments_by_key.get(key)
        thread["message_count"] = len(messages)
        thread["latest_message"] = messages[-1]["body"] if messages else ""
        thread["latest_message_at"] = messages[-1]["posted_at"] if messages else None
        thread["messages"] = messages[-50:]
        thread["status"] = assignment.status if assignment else "open"
        thread["assignee_id"] = assignment.assignee_id if assignment else None
        items.append(thread)
    items.sort(key=lambda item: item["latest_message_at"] or _now(), reverse=True)
    return {"items": items, "total": len(items)}


async def lead_score_explanation(db: AsyncSession, user: User, lead_id: UUID) -> dict[str, Any]:
    lead = await get_scoped(db, Lead, lead_id, user)
    facts = list(
        (
            await db.scalars(
                tenant_scoped(select(ScoreFact), ScoreFact, user)
                .where(ScoreFact.lead_id == lead.id)
                .order_by(ScoreFact.computed_at.desc())
                .limit(10)
            )
        ).all()
    )
    top_features = (lead.score_features or {}).get("top_features", [])
    return {
        "lead_id": lead.id,
        "score": lead.score,
        "grade": lead.score_grade,
        "trend": lead.score_trend,
        "model_version": lead.score_model_version,
        "top_features": top_features,
        "facts": facts,
    }


def _criteria_match(criteria: dict[str, Any], context: dict[str, Any]) -> bool:
    if not criteria:
        return True
    for key, expected in criteria.items():
        actual = context.get(key)
        if key == "min_value":
            try:
                if Decimal(str(context.get("amount") or 0)) < Decimal(str(expected)):
                    return False
            except Exception:
                continue
        elif key == "max_value":
            try:
                if Decimal(str(context.get("amount") or 0)) > Decimal(str(expected)):
                    return False
            except Exception:
                continue
        elif expected in (None, ""):
            continue
        elif actual is None or str(actual).strip().lower() != str(expected).strip().lower():
            return False
    return True


def lead_context(lead: Lead) -> dict[str, Any]:
    return {
        "source": lead.source,
        "utm_source": lead.utm_source,
        "utm_medium": lead.utm_medium,
        "utm_campaign": lead.utm_campaign,
        "company_name": lead.company_name,
        "amount": str(lead.estimated_value or 0),
    }


async def assign_territory(
    db: AsyncSession,
    tenant_id: UUID,
    subject: Any,
    context: dict[str, Any],
) -> Optional[Territory]:
    if getattr(subject, "territory_id", None):
        return None
    territories = list(
        (
            await db.scalars(
                select(Territory)
                .where(Territory.tenant_id == tenant_id, Territory.is_active.is_(True))
                .order_by(Territory.priority.desc(), Territory.created_at.asc())
            )
        ).all()
    )
    for territory in territories:
        if _criteria_match(territory.criteria or {}, context):
            subject.territory_id = territory.id
            if territory.owner_id and not getattr(subject, "owner_id", None):
                subject.owner_id = territory.owner_id
            return territory
    return None


async def _count_deal_activities(db: AsyncSession, tenant_id: UUID, deal: Deal) -> int:
    from sqlalchemy import func as sa_func

    linked_ids = {deal.id}
    if deal.lead_id:
        linked_ids.add(deal.lead_id)
    if deal.contact_id:
        linked_ids.add(deal.contact_id)
    stmt = select(sa_func.count(Activity.id)).where(
        Activity.tenant_id == tenant_id,
        Activity.is_active.is_(True),
        Activity.status != "cancelled",
        Activity.related_id.in_(linked_ids),
    )
    return int((await db.scalar(stmt)) or 0)


async def reopen_deal(
    db: AsyncSession, user: User, deal_id: UUID, request: DealReopenRequest
) -> Deal:
    deal = await get_scoped(db, Deal, deal_id, user)
    if not deal.won_at and not deal.lost_at:
        raise ConflictError("Deal is already open")
    target = None
    if request.stage_id:
        target = await get_scoped(db, Stage, request.stage_id, user)
    elif request.stage:
        target = await db.scalar(
            select(Stage).where(
                Stage.tenant_id == require_tenant(user), Stage.code == request.stage
            )
        )
    if target is None:
        target = await db.scalar(
            select(Stage).where(
                Stage.tenant_id == require_tenant(user),
                Stage.code == "negotiation",
                Stage.is_active.is_(True),
            )
        )
    if target is not None and (target.is_won or target.is_lost):
        raise ValidationError("A reopened deal must return to an open stage")
    deal.stage = target.code if target else "negotiation"
    deal.stage_id = target.id if target else None
    deal.probability = target.probability_default if target else 50
    deal.won_at = None
    deal.lost_at = None
    deal.lost_reason = None
    deal.won_event_id = None
    deal.weighted_amount = (
        Decimal(deal.amount or 0) * Decimal(deal.probability or 0) / Decimal(100)
    ).quantize(Decimal("0.01"))
    if deal.lead_id:
        lead = await db.scalar(select(Lead).where(Lead.id == deal.lead_id))
        if lead is not None:
            lead.status = "negotiation"
            lead.lost_reason = None
            await rescore_lead(db, lead, user=user, source_event_id=f"deal.reopened:{deal.id}", commit=False)
    await reverse_commissions_for_deal(
        db, require_tenant(user), deal.id, request.reason or "Deal reopened"
    )
    await enqueue_outbox(
        db,
        require_tenant(user),
        "deal.reopened",
        entity_type="Deal",
        entity_id=deal.id,
        payload={"deal_id": str(deal.id), "stage": deal.stage},
    )
    await record_audit(
        db,
        user=user,
        action="reopen",
        module="crm",
        entity="Deal",
        entity_id=deal.id,
        changes={"stage": deal.stage, "reason": request.reason},
    )
    await db.commit()
    await db.refresh(deal)
    return deal


async def _apply_deal_handoff(
    db: AsyncSession,
    deal: Deal,
    tenant_id: UUID,
    *,
    actor_id: Optional[UUID],
    idempotency_key: str,
    create_order: bool = False,
    lines: Optional[list[dict[str, Any]]] = None,
    notes: Optional[str] = None,
) -> DealHandoff:
    from app.modules.sales.service import (
        create_draft_order_from_handoff,
        find_or_create_customer,
    )

    existing = await db.scalar(
        select(DealHandoff).where(
            DealHandoff.tenant_id == tenant_id, DealHandoff.deal_id == deal.id
        )
    )
    if existing is not None and existing.status == "completed":
        if not create_order or existing.sales_order_id:
            return existing
    if existing is None:
        existing = DealHandoff(
            tenant_id=tenant_id,
            created_by_id=actor_id,
            deal_id=deal.id,
            idempotency_key=idempotency_key,
        )
        db.add(existing)
    elif existing.idempotency_key != idempotency_key and idempotency_key:
        existing.idempotency_key = idempotency_key
    existing.attempts = (existing.attempts or 0) + 1

    company = (
        await db.scalar(
            select(Company).where(Company.id == deal.company_id, Company.tenant_id == tenant_id)
        )
        if deal.company_id
        else None
    )
    contact = (
        await db.scalar(
            select(Contact).where(Contact.id == deal.contact_id, Contact.tenant_id == tenant_id)
        )
        if deal.contact_id
        else None
    )
    if not deal.won_at:
        raise ValidationError("Only won deals can be handed off to Sales")
    customer_name = (
        (company.name if company and company.name else None)
        or deal.name
        or (contact.first_name if contact else "CRM customer")
    )
    email = (company.email if company else None) or (contact.email if contact else None)
    phone = (contact.phone if contact else None) or (company.phone if company else None)
    gstin = company.gstin if company else None
    mapping = {
        "deal_id": str(deal.id),
        "customer_name": customer_name,
        "email": email,
        "phone": phone,
        "gstin": gstin,
        "amount": str(deal.amount),
        "company_id": str(company.id) if company else None,
        "contact_id": str(contact.id) if contact else None,
    }
    try:
        customer, created = await find_or_create_customer(
            db,
            tenant_id=tenant_id,
            actor_id=actor_id,
            name=customer_name,
            email=email,
            phone=phone,
            gstin=gstin,
            billing_address=company.address if company else None,
            notes=f"Created from CRM deal {deal.id}",
        )
        mapping["customer_created"] = created
        deal.linked_customer_id = customer.id
        if company is not None:
            company.linked_customer_id = customer.id
        if contact is not None:
            contact.linked_customer_id = customer.id

        sales_order = None
        if create_order:
            sales_order = await create_draft_order_from_handoff(
                db,
                tenant_id=tenant_id,
                actor_id=actor_id,
                customer_id=customer.id,
                lines=lines or [],
                notes=notes,
                deal_name=deal.name,
            )
            mapping["sales_order_id"] = str(sales_order.id)
        if sales_order is not None:
            existing.sales_order_id = sales_order.id
        existing.customer_id = customer.id
        existing.mapping = mapping
        existing.status = "completed"
        existing.error = None
        existing.completed_at = _now()
        deal.handoff_status = "completed"
        deal.handoff_at = existing.completed_at
        deal.handoff_error = None
    except Exception as exc:
        existing.status = "failed"
        existing.error = str(exc)[:500]
        deal.handoff_status = "failed"
        deal.handoff_error = str(exc)[:500]
        await db.flush()
        logger.warning(
            "crm.deal.handoff_failed deal_id=%s tenant_id=%s error=%s",
            deal.id,
            tenant_id,
            exc,
            extra={"correlation_id": get_correlation_id(), "tenant_id": str(tenant_id)},
        )
        raise
    await db.flush()
    return existing


async def handoff_deal(
    db: AsyncSession, user: User, deal_id: UUID, request: DealHandoffRequest
) -> DealHandoff:
    deal = await get_scoped(db, Deal, deal_id, user)
    if not deal.won_at:
        raise ValidationError("Only won deals can be handed off to Sales")
    tenant_id = require_tenant(user)
    idempotency_key = request.idempotency_key or f"deal:{deal.id}"
    if request.idempotency_key:
        cached = await db.scalar(
            select(DealHandoff).where(
                DealHandoff.tenant_id == tenant_id,
                DealHandoff.idempotency_key == request.idempotency_key,
            )
        )
        if cached is not None and cached.status == "completed":
            return cached
    already = await db.scalar(
        select(DealHandoff).where(
            DealHandoff.tenant_id == tenant_id, DealHandoff.deal_id == deal.id
        )
    )
    if (
        already is not None
        and already.status == "completed"
        and (not request.create_order or already.sales_order_id)
    ):
        return already
    handoff = await _apply_deal_handoff(
        db,
        deal,
        tenant_id,
        actor_id=user.id,
        idempotency_key=idempotency_key,
        create_order=request.create_order,
        lines=[line for line in request.lines if isinstance(line, dict)],
        notes=request.notes,
    )
    await enqueue_outbox(
        db,
        tenant_id,
        "deal.handed_off",
        entity_type="DealHandoff",
        entity_id=handoff.id,
        payload={
            "deal_id": str(deal.id),
            "customer_id": str(handoff.customer_id) if handoff.customer_id else None,
            "sales_order_id": str(handoff.sales_order_id) if handoff.sales_order_id else None,
        },
    )
    await record_audit(
        db,
        user=user,
        action="handoff",
        module="crm",
        entity="Deal",
        entity_id=deal.id,
        changes={
            "customer_id": str(handoff.customer_id) if handoff.customer_id else None,
            "sales_order_id": str(handoff.sales_order_id) if handoff.sales_order_id else None,
        },
    )
    await db.commit()
    await db.refresh(handoff)
    logger.info(
        "crm.deal.handoff_completed deal_id=%s customer_id=%s sales_order_id=%s tenant_id=%s",
        deal.id,
        handoff.customer_id,
        handoff.sales_order_id,
        tenant_id,
        extra={"correlation_id": get_correlation_id(), "tenant_id": str(tenant_id)},
    )
    return handoff


async def process_deal_handoff(
    db: AsyncSession, tenant_id: UUID, deal_id: UUID, *, actor_id: Optional[UUID] = None
) -> Optional[DealHandoff]:
    deal = await db.scalar(
        select(Deal).where(Deal.id == deal_id, Deal.tenant_id == tenant_id)
    )
    if deal is None or not deal.won_at:
        return None
    if deal.handoff_status == "completed" and deal.linked_customer_id:
        return await db.scalar(
            select(DealHandoff).where(
                DealHandoff.tenant_id == tenant_id, DealHandoff.deal_id == deal.id
            )
        )
    return await _apply_deal_handoff(
        db,
        deal,
        tenant_id,
        actor_id=actor_id,
        idempotency_key=f"deal:{deal.id}",
    )


async def get_deal_handoff(db: AsyncSession, user: User, deal_id: UUID) -> DealHandoff:
    deal = await get_scoped(db, Deal, deal_id, user)
    handoff = await db.scalar(
        select(DealHandoff).where(
            DealHandoff.tenant_id == require_tenant(user), DealHandoff.deal_id == deal.id
        )
    )
    if handoff is None:
        raise NotFoundError("Deal handoff not found")
    return handoff


async def calculate_commissions_for_deal(
    db: AsyncSession, tenant_id: UUID, deal: Deal
) -> list[Commission]:
    if not deal.owner_id or (deal.amount or Decimal("0")) <= 0:
        return []
    from app.modules.crm.incentives import calculate_plan_commissions

    plan_commissions = await calculate_plan_commissions(db, tenant_id, deal)
    if plan_commissions is not None:
        return plan_commissions
    today = _now().date()
    rules = list(
        (
            await db.scalars(
                select(CommissionRule).where(
                    CommissionRule.tenant_id == tenant_id,
                    CommissionRule.is_active.is_(True),
                )
            )
        ).all()
    )
    specific = [
        rule
        for rule in rules
        if rule.owner_id == deal.owner_id
        and (rule.territory_id is None or rule.territory_id == deal.territory_id)
    ]
    territory_rules = [
        rule
        for rule in rules
        if rule.owner_id is None
        and rule.territory_id is not None
        and rule.territory_id == deal.territory_id
    ]
    global_rules = [
        rule for rule in rules if rule.owner_id is None and rule.territory_id is None
    ]
    candidates = specific or territory_rules or global_rules
    created: list[Commission] = []
    for rule in candidates:
        if rule.effective_from and today < rule.effective_from:
            continue
        if rule.effective_to and today > rule.effective_to:
            continue
        if (deal.amount or Decimal("0")) < (rule.min_amount or Decimal("0")):
            continue
        key = f"deal:{deal.id}:rule:{rule.id}:owner:{deal.owner_id}"
        existing = await db.scalar(
            select(Commission).where(
                Commission.tenant_id == tenant_id, Commission.idempotency_key == key
            )
        )
        if existing is not None:
            continue
        commission_amount = (
            Decimal(deal.amount or 0) * Decimal(rule.rate_pct or 0) / Decimal(100)
            + Decimal(rule.flat_amount or 0)
        ).quantize(Decimal("0.01"))
        commission = Commission(
            tenant_id=tenant_id,
            deal_id=deal.id,
            owner_id=deal.owner_id,
            rule_id=rule.id,
            territory_id=deal.territory_id,
            basis_amount=deal.amount,
            rate_pct=rule.rate_pct,
            commission_amount=commission_amount,
            status="pending",
            idempotency_key=key,
        )
        db.add(commission)
        created.append(commission)
    await db.flush()
    return created


async def reverse_commissions_for_deal(
    db: AsyncSession, tenant_id: UUID, deal_id: UUID, reason: str
) -> int:
    rows = list(
        (
            await db.scalars(
                select(Commission).where(
                    Commission.tenant_id == tenant_id,
                    Commission.deal_id == deal_id,
                    Commission.status != "reversed",
                )
            )
        ).all()
    )
    now = _now()
    for row in rows:
        row.status = "reversed"
        row.reversed_at = now
        row.reversal_reason = reason
    await db.flush()
    return len(rows)


async def update_commission_status(
    db: AsyncSession, user: User, commission_id: UUID, request: CommissionApproveRequest
) -> Commission:
    from app.modules.crm.incentives import update_commission_status_new

    return await update_commission_status_new(db, user, commission_id, request)


async def complete_activity(
    db: AsyncSession, user: User, activity_id: UUID, request: ActivityActionRequest
) -> Activity:
    activity = await get_scoped(db, Activity, activity_id, user)
    if activity.status == "cancelled":
        raise ConflictError("A cancelled activity cannot be completed")
    if activity.completed:
        return activity
    outcome = (request.outcome or activity.outcome or "").strip()
    if not outcome:
        raise ValidationError("An outcome is required to complete an activity")
    now = _now()
    activity.outcome = outcome
    if request.notes:
        activity.notes = (
            f"{activity.notes}\n{request.notes}".strip() if activity.notes else request.notes
        )
    activity.completed = True
    activity.status = "completed"
    activity.completed_at = now
    tenant_id = require_tenant(user)
    lead_id = activity.related_id if activity.related_entity == "lead" else None
    contact_id = activity.related_id if activity.related_entity == "contact" else None
    deal_id = activity.related_id if activity.related_entity == "deal" else None
    if deal_id and not lead_id:
        deal = await db.scalar(select(Deal).where(Deal.id == deal_id))
        if deal is not None:
            lead_id = deal.lead_id
            contact_id = contact_id or deal.contact_id
    channel = activity.activity_type if activity.activity_type in {"call", "email", "meeting", "whatsapp"} else "task"
    await record_engagement(
        db,
        tenant_id,
        channel=channel,
        direction="outbound",
        occurred_at=now,
        lead_id=lead_id,
        contact_id=contact_id,
        deal_id=deal_id,
        summary=f"{activity.subject}: {outcome}"[:250],
        payload={"activity_id": str(activity.id), "outcome": outcome},
        external_ref=f"activity:{activity.id}:completed",
        actor_id=user.id,
        commit=False,
    )
    if request.next_follow_up and lead_id:
        lead = await db.scalar(select(Lead).where(Lead.id == lead_id))
        if lead is not None:
            lead.next_follow_up = request.next_follow_up
    await record_audit(
        db,
        user=user,
        action="complete",
        module="crm",
        entity="Activity",
        entity_id=activity.id,
        changes={"outcome": outcome},
    )
    await db.commit()
    await db.refresh(activity)
    await publish(
        "activity.completed",
        {
            "tenant_id": str(tenant_id),
            "activity_id": str(activity.id),
            "outcome": outcome,
        },
    )
    return activity


async def cancel_activity(
    db: AsyncSession, user: User, activity_id: UUID, request: ActivityActionRequest
) -> Activity:
    activity = await get_scoped(db, Activity, activity_id, user)
    if activity.completed:
        raise ConflictError("A completed activity cannot be cancelled")
    if activity.status == "cancelled":
        return activity
    activity.status = "cancelled"
    activity.cancelled_at = _now()
    if request.notes:
        activity.notes = (
            f"{activity.notes}\n{request.notes}".strip() if activity.notes else request.notes
        )
    await record_audit(
        db,
        user=user,
        action="cancel",
        module="crm",
        entity="Activity",
        entity_id=activity.id,
        changes={"notes": request.notes},
    )
    await db.commit()
    await db.refresh(activity)
    return activity


async def remind_activity(db: AsyncSession, user: User, activity_id: UUID) -> Activity:
    activity = await get_scoped(db, Activity, activity_id, user)
    if activity.completed or activity.status == "cancelled":
        raise ConflictError("Only planned activities can be reminded")
    activity.reminder_sent_at = _now()
    await enqueue_outbox(
        db,
        require_tenant(user),
        "activity.reminder",
        entity_type="Activity",
        entity_id=activity.id,
        payload={
            "activity_id": str(activity.id),
            "subject": activity.subject,
            "due_at": str(activity.due_at) if activity.due_at else None,
        },
    )
    await record_audit(
        db,
        user=user,
        action="remind",
        module="crm",
        entity="Activity",
        entity_id=activity.id,
        changes={"reminder_sent_at": str(activity.reminder_sent_at)},
    )
    await db.commit()
    await db.refresh(activity)
    await publish(
        "activity.reminder",
        {
            "tenant_id": str(require_tenant(user)),
            "activity_id": str(activity.id),
            "subject": activity.subject,
        },
    )
    return activity


async def activity_work_queue(db: AsyncSession, user: User) -> dict[str, Any]:
    now = _now()
    stmt = tenant_scoped(select(Activity), Activity, user).where(
        Activity.is_active.is_(True),
        Activity.completed.is_(False),
        Activity.status == "planned",
        Activity.due_at.is_not(None),
    )
    rows = list((await db.scalars(stmt.order_by(Activity.due_at.asc()))).all())
    overdue = [row for row in rows if row.due_at is not None and _as_utc(row.due_at) < now]
    due_today = [
        row
        for row in rows
        if row.due_at is not None
        and _as_utc(row.due_at) >= now
        and _as_utc(row.due_at).date() == now.date()
    ]
    return {
        "overdue": overdue,
        "due_today": due_today,
        "overdue_count": len(overdue),
        "due_today_count": len(due_today),
        "items": overdue + due_today,
    }


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


async def merge_contacts(
    db: AsyncSession, user: User, primary_id: UUID, duplicate_id: UUID
) -> Contact:
    primary = await get_scoped(db, Contact, primary_id, user)
    duplicate = await get_scoped(db, Contact, duplicate_id, user)
    if primary.id == duplicate.id:
        raise ValidationError("Cannot merge a contact into itself")
    for model, field in (
        (Deal, "contact_id"),
        (Engagement, "contact_id"),
        (Call, "contact_id"),
        (InboxAssignment, "contact_id"),
        (EmailEvent, "contact_id"),
        (SocialMessage, "contact_id"),
        (JourneyEnrollment, "contact_id"),
    ):
        rows = await db.scalars(
            select(model).where(
                model.tenant_id == require_tenant(user), getattr(model, field) == duplicate.id
            )
        )
        for row in rows:
            setattr(row, field, primary.id)
    consent_rows = await db.scalars(
        select(ConsentRecord).where(
            ConsentRecord.tenant_id == require_tenant(user),
            ConsentRecord.subject_type == "contact",
            ConsentRecord.subject_id == duplicate.id,
        )
    )
    for row in consent_rows:
        row.subject_id = primary.id
    for field in ("email", "phone", "title", "company_id", "wa_id"):
        if not getattr(primary, field) and getattr(duplicate, field):
            setattr(primary, field, getattr(duplicate, field))
    primary.dedupe_key = dedupe_key(primary.email, primary.phone)
    duplicate.is_active = False
    duplicate.notes = f"{duplicate.notes or ''}\nMerged into {primary.id}".strip()
    await record_audit(
        db,
        user=user,
        action="merge",
        module="crm",
        entity="Contact",
        entity_id=primary.id,
        changes={"duplicate_id": str(duplicate.id)},
    )
    await db.commit()
    await db.refresh(primary)
    return primary


async def attribution_report(db: AsyncSession, user: User) -> dict[str, Any]:
    leads = list((await db.scalars(tenant_scoped(select(Lead), Lead, user))).all())
    deals = list((await db.scalars(tenant_scoped(select(Deal), Deal, user))).all())
    deals_by_lead: dict[UUID, list[Deal]] = {}
    for deal in deals:
        if deal.lead_id:
            deals_by_lead.setdefault(deal.lead_id, []).append(deal)
    by_source: dict[str, dict[str, Any]] = {}
    by_campaign: dict[str, dict[str, Any]] = {}
    for lead in leads:
        converted = bool(lead.converted_deal_id) or lead.status in {"converted", "won"}
        linked = deals_by_lead.get(lead.id, [])
        won = [deal for deal in linked if deal.won_at is not None]
        won_amount = sum((deal.amount or Decimal("0") for deal in won), Decimal("0"))
        key = lead.source or "unknown"
        row = by_source.setdefault(
            key,
            {"source": key, "leads": 0, "converted": 0, "won_deals": 0, "won_amount": Decimal("0")},
        )
        row["leads"] += 1
        row["converted"] += 1 if converted else 0
        row["won_deals"] += len(won)
        row["won_amount"] += won_amount
        campaign = lead.utm_campaign or "(not set)"
        crow = by_campaign.setdefault(
            campaign,
            {
                "campaign": campaign,
                "source": key,
                "leads": 0,
                "converted": 0,
                "won_deals": 0,
                "won_amount": Decimal("0"),
            },
        )
        crow["leads"] += 1
        crow["converted"] += 1 if converted else 0
        crow["won_deals"] += len(won)
        crow["won_amount"] += won_amount
    for row in by_source.values():
        row["conversion_rate"] = round(row["converted"] / row["leads"] * 100, 2) if row["leads"] else 0.0
    for row in by_campaign.values():
        row["conversion_rate"] = round(row["converted"] / row["leads"] * 100, 2) if row["leads"] else 0.0
    total_won = sum((row["won_amount"] for row in by_source.values()), Decimal("0"))
    return {
        "by_source": sorted(by_source.values(), key=lambda row: (-row["leads"], row["source"])),
        "by_campaign": sorted(by_campaign.values(), key=lambda row: (-row["leads"], row["campaign"])),
        "total_leads": len(leads),
        "total_won_amount": total_won,
    }


async def funnel_report(db: AsyncSession, user: User) -> dict[str, Any]:
    leads = list((await db.scalars(tenant_scoped(select(Lead), Lead, user))).all())
    deals = list((await db.scalars(tenant_scoped(select(Deal), Deal, user))).all())
    activities = list((await db.scalars(tenant_scoped(select(Activity), Activity, user))).all())
    leads_total = len(leads)
    contacted = sum(1 for lead in leads if lead.status not in {"new"})
    qualified = sum(1 for lead in leads if lead.status in {"qualified", "proposal", "negotiation", "won", "converted"})
    converted = sum(1 for lead in leads if lead.converted_deal_id or lead.status in {"converted", "won"})
    leads_lost = sum(1 for lead in leads if lead.status == "lost")
    deals_total = len(deals)
    deals_won = sum(1 for deal in deals if deal.won_at is not None)
    deals_lost = sum(1 for deal in deals if deal.lost_at is not None)
    deals_open = deals_total - deals_won - deals_lost
    cycles: list[float] = []
    lead_map = {lead.id: lead for lead in leads}
    for deal in deals:
        if deal.won_at is None:
            continue
        start = None
        if deal.lead_id and deal.lead_id in lead_map:
            start = lead_map[deal.lead_id].created_at
        start = start or deal.created_at
        if start is not None:
            delta = _as_utc(deal.won_at) - _as_utc(start)
            cycles.append(max(0.0, delta.total_seconds() / 86400))
    reasons: dict[str, int] = {}
    for deal in deals:
        if deal.lost_at is not None:
            reason = (deal.lost_reason or "unspecified").strip() or "unspecified"
            reasons[reason] = reasons.get(reason, 0) + 1
    for lead in leads:
        if lead.status == "lost" and not (lead.converted_deal_id):
            reason = (lead.lost_reason or "unspecified").strip() or "unspecified"
            reasons[reason] = reasons.get(reason, 0) + 1
    volume: dict[str, int] = {}
    for activity in activities:
        volume[activity.activity_type] = volume.get(activity.activity_type, 0) + 1
    return {
        "leads_total": leads_total,
        "leads_contacted": contacted,
        "leads_qualified": qualified,
        "leads_converted": converted,
        "leads_lost": leads_lost,
        "deals_total": deals_total,
        "deals_open": deals_open,
        "deals_won": deals_won,
        "deals_lost": deals_lost,
        "lead_to_deal_rate": round(converted / leads_total * 100, 2) if leads_total else 0.0,
        "deal_win_rate": round(deals_won / (deals_won + deals_lost) * 100, 2)
        if (deals_won + deals_lost)
        else 0.0,
        "avg_sales_cycle_days": round(sum(cycles) / len(cycles), 2) if cycles else 0.0,
        "win_loss_reasons": [
            {"reason": reason, "count": count}
            for reason, count in sorted(reasons.items(), key=lambda item: (-item[1], item[0]))
        ],
        "activity_volume": [
            {"activity_type": key, "count": count}
            for key, count in sorted(volume.items(), key=lambda item: (-item[1], item[0]))
        ],
    }


async def quota_attainment_report(db: AsyncSession, user: User) -> dict[str, Any]:
    quotas = list(
        (
            await db.scalars(
                tenant_scoped(select(Quota), Quota, user).where(Quota.is_active.is_(True))
            )
        ).all()
    )
    deals = list(
        (await db.scalars(tenant_scoped(select(Deal), Deal, user).where(Deal.won_at.is_not(None)))).all()
    )
    rows: list[dict[str, Any]] = []
    for quota in quotas:
        matched = []
        for deal in deals:
            won_date = _as_utc(deal.won_at).date() if deal.won_at else None
            if won_date is None or won_date < quota.period_start or won_date > quota.period_end:
                continue
            if quota.owner_id and deal.owner_id != quota.owner_id:
                continue
            if quota.territory_id and deal.territory_id != quota.territory_id:
                continue
            matched.append(deal)
        achieved_amount = sum((deal.amount or Decimal("0") for deal in matched), Decimal("0"))
        achieved_count = len(matched)
        target_amount = Decimal(quota.target_amount or 0)
        attainment = (
            float((achieved_amount / target_amount * Decimal(100)).quantize(Decimal("0.01")))
            if target_amount > 0
            else 0.0
        )
        rows.append(
            {
                "quota_id": quota.id,
                "name": quota.name,
                "owner_id": quota.owner_id,
                "territory_id": quota.territory_id,
                "period_start": quota.period_start,
                "period_end": quota.period_end,
                "target_amount": quota.target_amount,
                "target_count": quota.target_count,
                "achieved_amount": achieved_amount,
                "achieved_count": achieved_count,
                "attainment_pct": attainment,
            }
        )
    return {"quotas": rows}


async def commission_report(db: AsyncSession, user: User) -> dict[str, Any]:
    rows = list((await db.scalars(tenant_scoped(select(Commission), Commission, user))).all())
    totals = {"pending": Decimal("0"), "approved": Decimal("0"), "paid": Decimal("0"), "reversed": Decimal("0")}
    by_owner: dict[str, dict[str, Any]] = {}
    for row in rows:
        status = row.status if row.status in totals else "pending"
        totals[status] += row.commission_amount or Decimal("0")
        key = str(row.owner_id) if row.owner_id else "unassigned"
        entry = by_owner.setdefault(
            key,
            {"owner_id": key, "count": 0, "total": Decimal("0"), "pending": Decimal("0"), "paid": Decimal("0")},
        )
        entry["count"] += 1
        entry["total"] += row.commission_amount or Decimal("0")
        if status in {"pending", "approved"}:
            entry["pending"] += row.commission_amount or Decimal("0")
        if status == "paid":
            entry["paid"] += row.commission_amount or Decimal("0")
    return {
        "total_pending": totals["pending"],
        "total_approved": totals["approved"],
        "total_paid": totals["paid"],
        "total_reversed": totals["reversed"],
        "by_owner": list(by_owner.values()),
    }


async def send_tracked_email(
    db: AsyncSession, user: User, request: EmailSendRequest
) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    lead = None
    contact = None
    if request.lead_id:
        lead = await get_scoped(db, Lead, request.lead_id, user)
    if request.contact_id:
        contact = await get_scoped(db, Contact, request.contact_id, user)
    if request.deal_id:
        await get_scoped(db, Deal, request.deal_id, user)
    recipient = request.to or (lead.email if lead else None) or (contact.email if contact else None)
    if not recipient:
        raise ValidationError("An email recipient is required")
    tracking_id = uuid4().hex
    engagement = await record_engagement(
        db,
        tenant_id,
        channel="email",
        direction="outbound",
        occurred_at=_now(),
        lead_id=lead.id if lead else None,
        contact_id=contact.id if contact else None,
        deal_id=request.deal_id,
        summary=f"Email: {request.subject}"[:250],
        payload={
            "tracking_id": tracking_id,
            "to": recipient,
            "subject": request.subject,
            "body": request.body,
            "link_url": request.link_url,
        },
        external_ref=f"email:{tracking_id}",
        actor_id=user.id,
        commit=False,
    )
    if engagement is None:
        raise ConflictError("Email engagement already exists")
    db.add(
        EmailEvent(
            tenant_id=tenant_id,
            created_by_id=user.id,
            tracking_id=tracking_id,
            event_type="sent",
            lead_id=lead.id if lead else None,
            contact_id=contact.id if contact else None,
            deal_id=request.deal_id,
            url=request.link_url,
            occurred_at=_now(),
        )
    )
    await record_audit(
        db,
        user=user,
        action="email.send",
        module="crm",
        entity="EmailEvent",
        entity_id=engagement.id,
        changes={"tracking_id": tracking_id, "to": recipient, "subject": request.subject},
    )
    await db.commit()
    base = "/api/v1/crm/email"
    return {
        "tracking_id": tracking_id,
        "pixel_url": f"{base}/track/open/{tracking_id}",
        "click_url": f"{base}/track/click/{tracking_id}" if request.link_url else None,
        "unsubscribe_url": f"{base}/unsubscribe/{tracking_id}",
        "engagement_id": engagement.id,
    }


async def record_email_event(
    db: AsyncSession,
    tracking_id: str,
    event_type: str,
    *,
    user_agent: Optional[str] = None,
    ip_address: Optional[str] = None,
) -> Optional[EmailEvent]:
    sent = await db.scalar(
        select(EmailEvent)
        .where(EmailEvent.tracking_id == tracking_id, EmailEvent.event_type == "sent")
        .order_by(EmailEvent.created_at.asc())
        .limit(1)
    )
    if sent is None:
        return None
    event = EmailEvent(
        tenant_id=sent.tenant_id,
        tracking_id=tracking_id,
        event_type=event_type,
        lead_id=sent.lead_id,
        contact_id=sent.contact_id,
        deal_id=sent.deal_id,
        url=sent.url if event_type == "clicked" else None,
        user_agent=(user_agent or "")[:255] or None,
        ip_address=(ip_address or "")[:60] or None,
        occurred_at=_now(),
    )
    db.add(event)
    await db.flush()
    if event_type == "unsubscribed":
        subject_type = "lead" if sent.lead_id else "contact"
        subject_id = sent.lead_id or sent.contact_id
        if subject_id:
            await capture_consent(
                db,
                sent.tenant_id,
                subject_type=subject_type,
                subject_id=subject_id,
                channel="email",
                status="revoked",
                source="email.unsubscribe",
            )
    elif event_type == "clicked" and sent.lead_id:
        await record_engagement(
            db,
            sent.tenant_id,
            channel="email",
            direction="inbound",
            occurred_at=_now(),
            lead_id=sent.lead_id,
            contact_id=sent.contact_id,
            deal_id=sent.deal_id,
            summary="Email link clicked",
            payload={"tracking_id": tracking_id, "event_id": str(event.id)},
            external_ref=f"email_event:{event.id}",
            commit=False,
        )
    await db.commit()
    await db.refresh(event)
    return event


def _journey_conditions_match(conditions: dict[str, Any], context: dict[str, Any]) -> bool:
    for key, expected in (conditions or {}).items():
        if key == "min_value":
            try:
                if Decimal(str(context.get("amount") or 0)) < Decimal(str(expected)):
                    return False
            except Exception:
                continue
        elif key == "max_value":
            try:
                if Decimal(str(context.get("amount") or 0)) > Decimal(str(expected)):
                    return False
            except Exception:
                continue
        else:
            actual = context.get(key)
            if actual is None or str(actual).strip().lower() != str(expected).strip().lower():
                return False
    return True


async def enroll_journeys(
    db: AsyncSession,
    tenant_id: UUID,
    trigger_event: str,
    *,
    lead: Optional[Lead] = None,
    contact: Optional[Contact] = None,
    deal: Optional[Deal] = None,
    customer: Any = None,
) -> list[JourneyEnrollment]:
    journeys = list(
        (
            await db.scalars(
                select(Journey).where(
                    Journey.tenant_id == tenant_id,
                    Journey.trigger_event == trigger_event,
                    Journey.status == "active",
                    Journey.is_active.is_(True),
                )
            )
        ).all()
    )
    if not journeys:
        return []
    context: dict[str, Any] = {}
    if lead is not None:
        context.update(lead_context(lead))
        context["status"] = lead.status
    if deal is not None:
        context["amount"] = str(deal.amount or 0)
        context["stage"] = deal.stage
    if contact is not None:
        context["title"] = contact.title
    if customer is not None:
        context["customer_id"] = str(customer.id)
        context["customer_name"] = customer.name
    enrollments: list[JourneyEnrollment] = []
    for journey in journeys:
        if not _journey_conditions_match(journey.conditions or {}, context):
            continue
        if lead is not None:
            existing = await db.scalar(
                select(JourneyEnrollment)
                .where(
                    JourneyEnrollment.tenant_id == tenant_id,
                    JourneyEnrollment.journey_id == journey.id,
                    JourneyEnrollment.lead_id == lead.id,
                )
                .order_by(JourneyEnrollment.created_at.desc())
                .limit(1)
            )
            if existing is not None:
                if not journey.reentry:
                    continue
                if existing.status in {"active", "waiting"}:
                    continue
        elif customer is not None:
            existing = await db.scalar(
                select(JourneyEnrollment)
                .where(
                    JourneyEnrollment.tenant_id == tenant_id,
                    JourneyEnrollment.journey_id == journey.id,
                    JourneyEnrollment.customer_id == customer.id,
                )
                .order_by(JourneyEnrollment.created_at.desc())
                .limit(1)
            )
            if existing is not None:
                if not journey.reentry:
                    continue
                if existing.status in {"active", "waiting"}:
                    continue
        else:
            existing = None
        now = _now()
        enrollment = JourneyEnrollment(
            tenant_id=tenant_id,
            journey_id=journey.id,
            lead_id=lead.id if lead else None,
            contact_id=contact.id if contact else None,
            deal_id=deal.id if deal else None,
            customer_id=customer.id if customer else None,
            status="active",
            current_step=0,
            journey_version=journey.published_version or journey.version or 1,
            enrolled_at=now,
            next_run_at=now,
        )
        db.add(enrollment)
        await db.flush()
        enrollments.append(enrollment)
    await db.flush()
    return enrollments


async def _execute_journey_steps(
    db: AsyncSession,
    journey: Journey,
    enrollment: JourneyEnrollment,
    *,
    lead: Optional[Lead],
    contact: Optional[Contact],
    deal: Optional[Deal],
) -> None:
    steps = journey.steps or []
    now = _now()
    for index, raw in enumerate(steps):
        if index < enrollment.current_step:
            continue
        if not isinstance(raw, dict):
            continue
        action = str(raw.get("action") or "create_activity")
        if action not in {"create_activity", "send_email"}:
            continue
        activity_type = str(raw.get("activity_type") or ("email" if action == "send_email" else "task"))
        if deal is not None:
            related_entity = "deal"
            related_id = deal.id
        elif contact is not None:
            related_entity = "contact"
            related_id = contact.id
        elif lead is not None:
            related_entity = "lead"
            related_id = lead.id
        else:
            related_entity = None
            related_id = None
        due_in_days = raw.get("due_in_days")
        due_at = None
        if due_in_days is not None:
            try:
                due_at = now + timedelta(days=int(due_in_days))
            except (TypeError, ValueError):
                due_at = None
        subject = str(raw.get("subject") or raw.get("name") or journey.name)[:255]
        owner_id = (
            (lead.owner_id if lead else None)
            or (deal.owner_id if deal else None)
            or (contact.owner_id if contact else None)
        )
        db.add(
            Activity(
                tenant_id=enrollment.tenant_id,
                subject=subject,
                activity_type=activity_type,
                notes=str(raw.get("notes") or f"Journey: {journey.name}"),
                related_entity=related_entity,
                related_id=related_id,
                due_at=due_at,
                status="planned",
                owner_id=owner_id,
            )
        )
        enrollment.current_step = index + 1
    enrollment.status = "completed"
    enrollment.completed_at = now
    enrollment.next_run_at = None
    await db.flush()


async def process_journeys(db: AsyncSession, user: User) -> int:
    from app.modules.crm.journeys import process_journeys as run_journeys

    return await run_journeys(db, user)
