from decimal import Decimal
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.crud import build_crud_router
from app.core.exceptions import ConflictError
from app.modules.crm.assignment_router import router as assignment_router
from app.modules.crm.attribution_router import router as attribution_router
from app.modules.crm.customer_lifecycle_router import router as customer_lifecycle_router
from app.modules.crm.duplicates import find_matching_contact, find_matching_lead
from app.modules.crm.forecasting_router import router as forecasting_router
from app.modules.crm.incentives import _rule_create_guard, _rule_update_guard
from app.modules.crm.incentives_router import router as incentives_router
from app.modules.crm.intake_router import router as intake_router
from app.modules.crm.journey_router import router as journey_router
from app.modules.crm.journeys import (
    after_journey_create,
    after_journey_update,
    validate_journey_payload,
)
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
    EmailEvent,
    Engagement,
    InboxAssignment,
    Journey,
    JourneyEnrollment,
    Lead,
    LeadSource,
    Quota,
    ScoreFact,
    SocialAccount,
    SocialMessage,
    SocialPost,
    Stage,
    Territory,
)
from app.modules.crm.qualification_router import router as qualification_router
from app.modules.crm.schemas import (
    ActivityCreate,
    ActivityRead,
    ActivityUpdate,
    CallAssessmentRead,
    CallCreate,
    CallRead,
    CallUpdate,
    CommissionRead,
    CommissionRuleCreate,
    CommissionRuleRead,
    CommissionRuleUpdate,
    CompanyCreate,
    CompanyRead,
    CompanyUpdate,
    ConsentRead,
    ContactCreate,
    ContactRead,
    ContactUpdate,
    DealCreate,
    DealRead,
    DealUpdate,
    EmailEventRead,
    EngagementRead,
    InboxAssignmentRead,
    JourneyCreate,
    JourneyEnrollmentRead,
    JourneyRead,
    JourneyUpdate,
    LeadCreate,
    LeadRead,
    LeadSourceCreate,
    LeadSourceRead,
    LeadSourceUpdate,
    LeadUpdate,
    QuotaCreate,
    QuotaRead,
    QuotaUpdate,
    ScoreFactRead,
    SocialAccountCreate,
    SocialAccountRead,
    SocialAccountUpdate,
    SocialMessageRead,
    SocialPostRead,
    StageCreate,
    StageRead,
    StageUpdate,
    TerritoryCreate,
    TerritoryRead,
    TerritoryUpdate,
    TranscriptCreate,
    TranscriptRead,
)
from app.modules.crm.scoring import rescore_lead
from app.modules.crm.service import (
    assign_territory,
    capture_consent,
    dedupe_key,
    enqueue_outbox,
    enroll_journeys,
    lead_context,
    require_tenant,
    validate_deal_mutation,
)
from app.modules.crm.workflow_router import router as workflow_router
from app.modules.identity.models import User

router = APIRouter(prefix="/crm")
router.include_router(workflow_router)
router.include_router(intake_router)
router.include_router(assignment_router)
router.include_router(journey_router)
router.include_router(customer_lifecycle_router)
router.include_router(forecasting_router)
router.include_router(incentives_router)
router.include_router(qualification_router)
router.include_router(attribution_router)


def _include(*args, **kwargs):
    child, _ = build_crud_router(module="crm", **kwargs)
    router.include_router(child)


async def _after_lead_create(
    db: AsyncSession, user: User, obj: Lead, data: dict[str, Any], request: Request
) -> None:
    tenant_id = require_tenant(user)
    obj.dedupe_key = dedupe_key(obj.email, obj.phone)
    await assign_territory(db, tenant_id, obj, lead_context(obj))
    if obj.whatsapp_opt_in:
        await capture_consent(
            db,
            tenant_id,
            subject_type="lead",
            subject_id=obj.id,
            channel="whatsapp",
            status="opted_in",
            source="crm.lead.create",
            actor_id=user.id,
        )
    await rescore_lead(db, obj, user=user, source_event_id=f"lead:{obj.id}:created", commit=False)
    await enroll_journeys(db, tenant_id, "lead.created", lead=obj)
    await enqueue_outbox(
        db,
        tenant_id,
        "lead.created",
        entity_type="Lead",
        entity_id=obj.id,
        payload={
            "lead_id": str(obj.id),
            "source": obj.source,
            "utm_source": obj.utm_source,
            "utm_campaign": obj.utm_campaign,
        },
    )
    await db.commit()
    await db.refresh(obj)


async def _after_lead_update(
    db: AsyncSession, user: User, obj: Lead, data: dict[str, Any], request: Request
) -> None:
    interesting = {
        "name", "company_name", "email", "phone", "source", "status",
        "estimated_value", "whatsapp_opt_in",
    }
    tenant_id = require_tenant(user)
    if "email" in data or "phone" in data:
        obj.dedupe_key = dedupe_key(obj.email, obj.phone)
    if interesting.intersection(data):
        await rescore_lead(db, obj, user=user, source_event_id=f"lead:{obj.id}:updated:{uuid4().hex}", commit=False)
    if obj.territory_id is None:
        await assign_territory(db, tenant_id, obj, lead_context(obj))
    if data.get("status") == "qualified":
        await enroll_journeys(db, tenant_id, "lead.qualified", lead=obj)
    if data.get("whatsapp_opt_in") is not None:
        await capture_consent(
            db,
            tenant_id,
            subject_type="lead",
            subject_id=obj.id,
            channel="whatsapp",
            status="opted_in" if obj.whatsapp_opt_in else "opted_out",
            source="crm.lead.update",
            actor_id=user.id,
        )
    await db.commit()


async def _contact_create_guard(
    db: AsyncSession, user: User, data: dict[str, Any]
) -> None:
    tenant_id = require_tenant(user)
    email = data.get("email")
    phone = data.get("phone")
    if not email and not phone:
        return
    contact, matched_by = await find_matching_contact(
        db, tenant_id, email=email, phone=phone
    )
    if contact is not None:
        label = f"{contact.first_name} {contact.last_name or ''}".strip()
        raise ConflictError(
            f"Duplicate contact: matches existing contact {label} ({contact.id}) by {matched_by}"
        )
    lead, matched_by = await find_matching_lead(db, tenant_id, email=email, phone=phone)
    if lead is not None:
        raise ConflictError(
            f"Duplicate contact: matches existing lead {lead.name} ({lead.id}) by {matched_by}"
        )


async def _after_contact_create(
    db: AsyncSession, user: User, obj: Contact, data: dict[str, Any], request: Request
) -> None:
    obj.dedupe_key = dedupe_key(obj.email, obj.phone)
    if obj.whatsapp_opt_in:
        await capture_consent(
            db,
            require_tenant(user),
            subject_type="contact",
            subject_id=obj.id,
            channel="whatsapp",
            status="opted_in",
            source="crm.contact.create",
            actor_id=user.id,
        )
    await db.commit()
    await db.refresh(obj)


async def _after_contact_update(
    db: AsyncSession, user: User, obj: Contact, data: dict[str, Any], request: Request
) -> None:
    if "email" in data or "phone" in data:
        obj.dedupe_key = dedupe_key(obj.email, obj.phone)
    if data.get("whatsapp_opt_in") is not None:
        await capture_consent(
            db,
            require_tenant(user),
            subject_type="contact",
            subject_id=obj.id,
            channel="whatsapp",
            status="opted_in" if obj.whatsapp_opt_in else "opted_out",
            source="crm.contact.update",
            actor_id=user.id,
        )
    await db.commit()
    await db.refresh(obj)


async def _finalize_deal(
    db: AsyncSession, user: User, obj: Deal
) -> None:
    obj.weighted_amount = (
        (Decimal(obj.amount or 0) * Decimal(obj.probability or 0) / Decimal(100))
        .quantize(Decimal("0.01"))
    )
    if obj.territory_id is None:
        context: dict[str, Any] = {"amount": str(obj.amount or 0)}
        if obj.lead_id:
            lead = await db.get(Lead, obj.lead_id)
            if lead is not None:
                context.update(lead_context(lead))
                obj.territory_id = lead.territory_id
        if obj.territory_id is None:
            await assign_territory(db, require_tenant(user), obj, context)
    await db.commit()
    await db.refresh(obj)


async def _after_deal_create(
    db: AsyncSession, user: User, obj: Deal, data: dict[str, Any], request: Request
) -> None:
    await validate_deal_mutation(db, user, obj, data, creating=True)
    await _finalize_deal(db, user, obj)


async def _after_deal_update(
    db: AsyncSession, user: User, obj: Deal, data: dict[str, Any], request: Request
) -> None:
    await validate_deal_mutation(db, user, obj, data)
    await _finalize_deal(db, user, obj)


_include(
    model=Stage,
    read_schema=StageRead,
    create_schema=StageCreate,
    update_schema=StageUpdate,
    prefix="/stages",
    tags=["CRM · Pipeline"],
    permission_prefix="crm.stage",
    entity="Stage",
    search_fields=("name", "code"),
    filter_fields=("is_won", "is_lost"),
)

_include(
    model=LeadSource,
    read_schema=LeadSourceRead,
    create_schema=LeadSourceCreate,
    update_schema=LeadSourceUpdate,
    prefix="/lead-sources",
    tags=["CRM · Lead sources"],
    permission_prefix="crm.leadsource",
    entity="LeadSource",
    search_fields=("name", "code", "channel"),
    filter_fields=("channel",),
)

_include(
    model=Company,
    read_schema=CompanyRead,
    create_schema=CompanyCreate,
    update_schema=CompanyUpdate,
    prefix="/companies",
    tags=["CRM · Companies"],
    permission_prefix="crm.company",
    entity="Company",
    search_fields=("name", "email", "gstin", "city"),
    filter_fields=("industry", "state", "country"),
)

_include(
    model=Contact,
    read_schema=ContactRead,
    create_schema=ContactCreate,
    update_schema=ContactUpdate,
    prefix="/contacts",
    tags=["CRM · Contacts"],
    permission_prefix="crm.contact",
    entity="Contact",
    search_fields=("first_name", "last_name", "email", "phone"),
    filter_fields=("company_id", "owner_id"),
    load_options=(selectinload(Contact.company),),
    create_guard=_contact_create_guard,
    after_create=_after_contact_create,
    after_update=_after_contact_update,
)

_include(
    model=Lead,
    read_schema=LeadRead,
    create_schema=LeadCreate,
    update_schema=LeadUpdate,
    prefix="/leads",
    tags=["CRM · Leads"],
    permission_prefix="crm.lead",
    entity="Lead",
    search_fields=("name", "company_name", "email", "phone"),
    filter_fields=("source", "status", "owner_id"),
    after_create=_after_lead_create,
    after_update=_after_lead_update,
)

_include(
    model=Deal,
    read_schema=DealRead,
    create_schema=DealCreate,
    update_schema=DealUpdate,
    prefix="/deals",
    tags=["CRM · Deals"],
    permission_prefix="crm.deal",
    entity="Deal",
    search_fields=("name",),
    filter_fields=("stage", "owner_id", "company_id"),
    after_create=_after_deal_create,
    after_update=_after_deal_update,
)

_include(
    model=Activity,
    read_schema=ActivityRead,
    create_schema=ActivityCreate,
    update_schema=ActivityUpdate,
    prefix="/activities",
    tags=["CRM · Activities"],
    permission_prefix="crm.activity",
    entity="Activity",
    search_fields=("subject", "notes"),
    filter_fields=("related_entity", "owner_id"),
)

_include(
    model=ScoreFact,
    read_schema=ScoreFactRead,
    create_schema=ScoreFactRead,
    update_schema=ScoreFactRead,
    prefix="/score-facts",
    tags=["CRM · Scoring"],
    permission_prefix="crm.score",
    entity="ScoreFact",
    search_fields=(),
    filter_fields=("lead_id", "model_version"),
    create_enabled=False,
    update_enabled=False,
    delete_enabled=False,
)

_include(
    model=Engagement,
    read_schema=EngagementRead,
    create_schema=EngagementRead,
    update_schema=EngagementRead,
    prefix="/engagements",
    tags=["CRM · Engagements"],
    permission_prefix="crm.engagement",
    entity="Engagement",
    search_fields=("summary", "external_ref"),
    filter_fields=("channel", "lead_id", "contact_id", "deal_id"),
    create_enabled=False,
    update_enabled=False,
    delete_enabled=False,
)

_include(
    model=ConsentRecord,
    read_schema=ConsentRead,
    create_schema=ConsentRead,
    update_schema=ConsentRead,
    prefix="/consent-records",
    tags=["CRM · Consent"],
    permission_prefix="crm.consent",
    entity="ConsentRecord",
    search_fields=("source",),
    filter_fields=("subject_type", "subject_id", "channel", "status"),
    create_enabled=False,
    update_enabled=False,
    delete_enabled=False,
)

_include(
    model=Call,
    read_schema=CallRead,
    create_schema=CallCreate,
    update_schema=CallUpdate,
    prefix="/calls",
    tags=["CRM · Calls"],
    permission_prefix="crm.call",
    entity="Call",
    search_fields=("external_call_id", "notes"),
    filter_fields=("lead_id", "contact_id", "deal_id", "status", "direction"),
)

_include(
    model=CallTranscript,
    read_schema=TranscriptRead,
    create_schema=TranscriptCreate,
    update_schema=TranscriptCreate,
    prefix="/call-transcripts",
    tags=["CRM · Calls"],
    permission_prefix="crm.call",
    entity="CallTranscript",
    search_fields=("text", "speaker"),
    filter_fields=("call_id",),
    update_enabled=False,
)

_include(
    model=CallAssessment,
    read_schema=CallAssessmentRead,
    create_schema=CallAssessmentRead,
    update_schema=CallAssessmentRead,
    prefix="/call-assessments",
    tags=["CRM · Calls"],
    permission_prefix="crm.call",
    entity="CallAssessment",
    search_fields=("summary",),
    filter_fields=("call_id", "status"),
    create_enabled=False,
    update_enabled=False,
    delete_enabled=False,
)

_include(
    model=SocialAccount,
    read_schema=SocialAccountRead,
    create_schema=SocialAccountCreate,
    update_schema=SocialAccountUpdate,
    prefix="/social/accounts",
    tags=["CRM · Social"],
    permission_prefix="crm.socialaccount",
    entity="SocialAccount",
    search_fields=("display_name", "external_account_id"),
    filter_fields=("channel",),
)

_include(
    model=SocialMessage,
    read_schema=SocialMessageRead,
    create_schema=SocialMessageRead,
    update_schema=SocialMessageRead,
    prefix="/social/messages",
    tags=["CRM · Social"],
    permission_prefix="crm.socialmessage",
    entity="SocialMessage",
    search_fields=("body", "author_external_id"),
    filter_fields=("account_id", "direction", "contact_id"),
    create_enabled=False,
    update_enabled=False,
    delete_enabled=False,
)

_include(
    model=SocialPost,
    read_schema=SocialPostRead,
    create_schema=SocialPostRead,
    update_schema=SocialPostRead,
    prefix="/social/posts",
    tags=["CRM · Social"],
    permission_prefix="crm.socialpost",
    entity="SocialPost",
    search_fields=("body",),
    filter_fields=("account_id", "status", "campaign_id"),
    create_enabled=False,
    update_enabled=False,
    delete_enabled=False,
)

_include(
    model=InboxAssignment,
    read_schema=InboxAssignmentRead,
    create_schema=InboxAssignmentRead,
    update_schema=InboxAssignmentRead,
    prefix="/inbox/conversations",
    tags=["CRM · Inbox"],
    permission_prefix="crm.inbox",
    entity="InboxAssignment",
    search_fields=("conversation_key", "external_ref"),
    filter_fields=("channel", "status", "assignee_id", "lead_id"),
    create_enabled=False,
    update_enabled=False,
    delete_enabled=False,
)


_include(
    model=Territory,
    read_schema=TerritoryRead,
    create_schema=TerritoryCreate,
    update_schema=TerritoryUpdate,
    prefix="/territories",
    tags=["CRM · Territories"],
    permission_prefix="crm.territory",
    entity="Territory",
    search_fields=("name", "code", "description"),
    filter_fields=("owner_id", "parent_id"),
)

_include(
    model=Quota,
    read_schema=QuotaRead,
    create_schema=QuotaCreate,
    update_schema=QuotaUpdate,
    prefix="/quotas",
    tags=["CRM · Quotas"],
    permission_prefix="crm.quota",
    entity="Quota",
    search_fields=("name",),
    filter_fields=("territory_id", "owner_id"),
)

_include(
    model=CommissionRule,
    read_schema=CommissionRuleRead,
    create_schema=CommissionRuleCreate,
    update_schema=CommissionRuleUpdate,
    prefix="/commission-rules",
    tags=["CRM · Commissions"],
    permission_prefix="crm.commissionrule",
    entity="CommissionRule",
    search_fields=("name",),
    filter_fields=("territory_id", "owner_id"),
    create_guard=_rule_create_guard,
    update_guard=_rule_update_guard,
)

_include(
    model=Commission,
    read_schema=CommissionRead,
    create_schema=CommissionRead,
    update_schema=CommissionRead,
    prefix="/commissions",
    tags=["CRM · Commissions"],
    permission_prefix="crm.commission",
    entity="Commission",
    search_fields=("idempotency_key",),
    filter_fields=("deal_id", "owner_id", "territory_id", "status", "rule_id"),
    create_enabled=False,
    update_enabled=False,
    delete_enabled=False,
)

_include(
    model=EmailEvent,
    read_schema=EmailEventRead,
    create_schema=EmailEventRead,
    update_schema=EmailEventRead,
    prefix="/email-events",
    tags=["CRM · Email"],
    permission_prefix="crm.email",
    entity="EmailEvent",
    search_fields=("tracking_id",),
    filter_fields=("tracking_id", "event_type", "lead_id", "contact_id", "deal_id"),
    create_enabled=False,
    update_enabled=False,
    delete_enabled=False,
)

_include(
    model=Journey,
    read_schema=JourneyRead,
    create_schema=JourneyCreate,
    update_schema=JourneyUpdate,
    prefix="/journeys",
    tags=["CRM · Journeys"],
    permission_prefix="crm.journey",
    entity="Journey",
    search_fields=("name", "description", "trigger_event"),
    filter_fields=("trigger_event", "status"),
    before_write=validate_journey_payload,
    after_create=after_journey_create,
    after_update=after_journey_update,
)

_include(
    model=JourneyEnrollment,
    read_schema=JourneyEnrollmentRead,
    create_schema=JourneyEnrollmentRead,
    update_schema=JourneyEnrollmentRead,
    prefix="/journey-enrollments",
    tags=["CRM · Journeys"],
    permission_prefix="crm.journeyenrollment",
    entity="JourneyEnrollment",
    search_fields=(),
    filter_fields=("journey_id", "lead_id", "contact_id", "deal_id", "status"),
    create_enabled=False,
    update_enabled=False,
    delete_enabled=False,
)
