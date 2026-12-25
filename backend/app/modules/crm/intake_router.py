import secrets

from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.crud import coerce_identifier
from app.core.deps import require_permissions
from app.core.exceptions import ConflictError, NotFoundError
from app.core.schemas import Page
from app.db.session import get_db
from app.modules.crm.contact_intake import import_contacts, preview_contacts
from app.modules.crm.duplicates import find_matching_contact
from app.modules.crm.intake import (
    commit_import,
    intake_lead,
    preview_import,
    public_intake,
)
from app.modules.crm.models import (
    IntakeForm,
    Lead,
    LeadImportBatch,
    LeadIntakeEvent,
    LeadTouchpoint,
)
from app.modules.crm.schemas import (
    ContactImportPreviewResponse,
    ContactImportRequest,
    ContactImportResponse,
    IntakeFormCreate,
    IntakeFormRead,
    IntakeFormUpdate,
    LeadCreate,
    LeadImportCommitRequest,
    LeadImportCommitResponse,
    LeadImportPreviewRequest,
    LeadImportPreviewResponse,
    LeadIntakeEventRead,
    LeadIntakeRequest,
    LeadIntakeResult,
    LeadRead,
    LeadTouchpointRead,
)
from app.modules.crm.service import require_tenant
from app.modules.identity.models import User

router = APIRouter()


@router.post("/leads", response_model=LeadRead, status_code=201, tags=["CRM · Leads"])
async def create_lead_intake(
    payload: LeadCreate,
    request: Request,
    user: User = Depends(require_permissions("crm.lead.create")),
    db: AsyncSession = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    tenant_id = require_tenant(user)
    if payload.email or payload.phone:
        matched_contact, matched_by = await find_matching_contact(
            db, tenant_id, email=payload.email, phone=payload.phone
        )
        if matched_contact is not None:
            label = f"{matched_contact.first_name} {matched_contact.last_name or ''}".strip()
            raise ConflictError(
                f"Duplicate lead: matches existing contact {label} ({matched_contact.id}) by {matched_by}"
            )
    intake_payload = LeadIntakeRequest(
        version="1.0",
        provider="manual",
        source=payload.source or "manual",
        channel="manual",
        name=payload.name,
        company_name=payload.company_name,
        email=payload.email,
        phone=payload.phone,
        estimated_value=payload.estimated_value,
        owner_id=payload.owner_id,
        whatsapp_opt_in=payload.whatsapp_opt_in,
        consent_source="crm.lead.create" if payload.whatsapp_opt_in else None,
        external_lead_id=payload.external_ref,
        utm_source=payload.utm_source,
        utm_medium=payload.utm_medium,
        utm_campaign=payload.utm_campaign,
        notes=payload.notes,
    )
    lead, _created, duplicate, _matched_by, event, _touchpoint = await intake_lead(
        db,
        tenant_id,
        intake_payload,
        actor_id=user.id,
        idempotency_key=idempotency_key,
    )
    if payload.status and payload.status != "new":
        lead.status = payload.status
    if payload.next_follow_up is not None:
        lead.next_follow_up = payload.next_follow_up
    if payload.status != "new" or payload.next_follow_up is not None:
        await db.commit()
        await db.refresh(lead)
    await record_audit(
        db,
        user=user,
        action="create",
        module="crm",
        entity="Lead",
        entity_id=lead.id,
        changes={
            "source": lead.source,
            "provider": "manual",
            "intake_event_id": str(event.id),
            "duplicate": duplicate,
        },
        request=request,
    )
    await db.commit()
    return lead


@router.post(
    "/intake/leads", response_model=LeadIntakeResult, status_code=201, tags=["CRM · Intake"]
)
async def canonical_intake(
    payload: LeadIntakeRequest,
    request: Request,
    user: User = Depends(require_permissions("crm.lead.create")),
    db: AsyncSession = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    tenant_id = require_tenant(user)
    lead, created, duplicate, matched_by, event, touchpoint = await intake_lead(
        db,
        tenant_id,
        payload,
        actor_id=user.id,
        idempotency_key=idempotency_key,
    )
    await record_audit(
        db,
        user=user,
        action="intake",
        module="crm",
        entity="Lead",
        entity_id=lead.id,
        changes={
            "provider": payload.provider,
            "source": payload.source or payload.provider,
            "created": created,
            "duplicate": duplicate,
            "matched_by": matched_by,
        },
        request=request,
    )
    await db.commit()
    return {
        "lead": lead,
        "created": created,
        "duplicate": duplicate,
        "matched_by": matched_by,
        "intake_event_id": event.id,
        "touchpoint_id": touchpoint.id if touchpoint else None,
    }


@router.post(
    "/intake/public/{token}",
    response_model=LeadIntakeResult,
    status_code=201,
    tags=["CRM · Intake"],
)
async def public_form_intake(
    token: str,
    payload: LeadIntakeRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    form = await db.scalar(
        select(IntakeForm).where(IntakeForm.token == token, IntakeForm.is_active.is_(True))
    )
    if form is None or form.tenant_id is None:
        raise NotFoundError("Intake form not found")
    client_key = request.client.host if request.client else "unknown"
    origin = request.headers.get("origin")
    lead, created, duplicate, matched_by, event, touchpoint = await public_intake(
        db,
        form,
        payload,
        origin=origin,
        client_key=client_key,
        idempotency_key=idempotency_key,
    )
    return {
        "lead": lead,
        "created": created,
        "duplicate": duplicate,
        "matched_by": matched_by,
        "intake_event_id": event.id,
        "touchpoint_id": touchpoint.id if touchpoint else None,
    }


@router.get(
    "/intake/forms", response_model=Page[IntakeFormRead], tags=["CRM · Intake"]
)
async def list_intake_forms(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    user: User = Depends(require_permissions("crm.intakeform.read")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    count_stmt = select(func.count()).select_from(IntakeForm).where(
        IntakeForm.tenant_id == tenant_id
    )
    total = int((await db.scalar(count_stmt)) or 0)
    items = list(
        (
            await db.scalars(
                select(IntakeForm)
                .where(IntakeForm.tenant_id == tenant_id)
                .order_by(IntakeForm.created_at.desc())
                .offset((page - 1) * size)
                .limit(size)
            )
        ).all()
    )
    return {
        "items": items,
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, (total + size - 1) // size),
    }


@router.post(
    "/intake/forms", response_model=IntakeFormRead, status_code=201, tags=["CRM · Intake"]
)
async def create_intake_form(
    payload: IntakeFormCreate,
    request: Request,
    user: User = Depends(require_permissions("crm.intakeform.create")),
    db: AsyncSession = Depends(get_db),
):
    data = payload.model_dump()
    if not data.get("token"):
        data["token"] = secrets.token_urlsafe(24)
    form = IntakeForm(
        tenant_id=require_tenant(user),
        created_by_id=user.id,
        **data,
    )
    db.add(form)
    await db.commit()
    await db.refresh(form)
    await record_audit(
        db,
        user=user,
        action="create",
        module="crm",
        entity="IntakeForm",
        entity_id=form.id,
        changes={"name": form.name, "source": form.source},
        request=request,
    )
    await db.commit()
    return form


@router.patch(
    "/intake/forms/{form_id}", response_model=IntakeFormRead, tags=["CRM · Intake"]
)
async def update_intake_form(
    form_id: str,
    payload: IntakeFormUpdate,
    user: User = Depends(require_permissions("crm.intakeform.update")),
    db: AsyncSession = Depends(get_db),
):
    identifier = coerce_identifier(form_id, "IntakeForm")
    form = await db.scalar(
        select(IntakeForm).where(
            IntakeForm.id == identifier,
            IntakeForm.tenant_id == require_tenant(user),
        )
    )
    if form is None:
        raise NotFoundError("Intake form not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(form, field, value)
    await db.commit()
    await db.refresh(form)
    return form


@router.get(
    "/intake/events", response_model=Page[LeadIntakeEventRead], tags=["CRM · Intake"]
)
async def list_intake_events(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    provider: str | None = None,
    status: str | None = None,
    user: User = Depends(require_permissions("crm.intakeevent.read")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    stmt = select(LeadIntakeEvent).where(LeadIntakeEvent.tenant_id == tenant_id)
    count_stmt = select(func.count()).select_from(LeadIntakeEvent).where(
        LeadIntakeEvent.tenant_id == tenant_id
    )
    if provider:
        stmt = stmt.where(LeadIntakeEvent.provider == provider)
        count_stmt = count_stmt.where(LeadIntakeEvent.provider == provider)
    if status:
        stmt = stmt.where(LeadIntakeEvent.status == status)
        count_stmt = count_stmt.where(LeadIntakeEvent.status == status)
    total = int((await db.scalar(count_stmt)) or 0)
    items = list(
        (
            await db.scalars(
                stmt.order_by(LeadIntakeEvent.created_at.desc())
                .offset((page - 1) * size)
                .limit(size)
            )
        ).all()
    )
    return {
        "items": items,
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, (total + size - 1) // size),
    }


@router.get(
    "/leads/{lead_id}/touchpoints",
    response_model=Page[LeadTouchpointRead],
    tags=["CRM · Intake"],
)
async def list_lead_touchpoints(
    lead_id: str,
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    user: User = Depends(require_permissions("crm.lead.read")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    identifier = coerce_identifier(lead_id, "Lead")
    lead = await db.scalar(
        select(Lead).where(Lead.id == identifier, Lead.tenant_id == tenant_id)
    )
    if lead is None:
        raise NotFoundError("Lead not found")
    count_stmt = select(func.count()).select_from(LeadTouchpoint).where(
        LeadTouchpoint.tenant_id == tenant_id, LeadTouchpoint.lead_id == identifier
    )
    total = int((await db.scalar(count_stmt)) or 0)
    items = list(
        (
            await db.scalars(
                select(LeadTouchpoint)
                .where(
                    LeadTouchpoint.tenant_id == tenant_id,
                    LeadTouchpoint.lead_id == identifier,
                )
                .order_by(LeadTouchpoint.occurred_at.asc())
                .offset((page - 1) * size)
                .limit(size)
            )
        ).all()
    )
    return {
        "items": items,
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, (total + size - 1) // size),
    }


@router.post(
    "/intake/import/preview",
    response_model=LeadImportPreviewResponse,
    status_code=201,
    tags=["CRM · Intake"],
)
async def preview_lead_import(
    payload: LeadImportPreviewRequest,
    user: User = Depends(require_permissions("crm.import.create")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    batch, preview_rows = await preview_import(
        db,
        tenant_id,
        filename=payload.filename,
        rows=payload.rows,
        idempotency_key=payload.idempotency_key,
        actor_id=user.id,
    )
    return {
        "batch_id": batch.id,
        "status": batch.status,
        "row_count": batch.row_count,
        "valid_count": batch.valid_count,
        "duplicate_count": batch.duplicate_count,
        "invalid_count": batch.invalid_count,
        "rows": [
            {
                "row_number": row["row_number"],
                "status": row["status"],
                "normalized": row.get("normalized") or {},
                "errors": row.get("errors") or [],
                "duplicate_lead_id": row.get("duplicate_lead_id"),
                "duplicate_contact_id": row.get("duplicate_contact_id"),
                "duplicate_entity": row.get("duplicate_entity"),
                "duplicate_reason": row.get("duplicate_reason"),
            }
            for row in preview_rows
        ],
    }


@router.post(
    "/intake/import/commit",
    response_model=LeadImportCommitResponse,
    tags=["CRM · Intake"],
)
async def commit_lead_import(
    payload: LeadImportCommitRequest,
    user: User = Depends(require_permissions("crm.import.create")),
    db: AsyncSession = Depends(get_db),
):
    batch = await commit_import(
        db,
        require_tenant(user),
        payload.batch_id,
        actor_id=user.id,
    )
    return {
        "batch_id": batch.id,
        "status": batch.status,
        "committed_count": batch.committed_count,
    }


@router.post(
    "/intake/contacts/preview",
    response_model=ContactImportPreviewResponse,
    status_code=201,
    tags=["CRM · Intake"],
)
async def preview_contact_import(
    payload: ContactImportRequest,
    user: User = Depends(require_permissions("crm.import.create")),
    db: AsyncSession = Depends(get_db),
):
    return await preview_contacts(db, require_tenant(user), payload.rows)


@router.post(
    "/intake/contacts/import",
    response_model=ContactImportResponse,
    tags=["CRM · Intake"],
)
async def commit_contact_import(
    payload: ContactImportRequest,
    request: Request,
    user: User = Depends(require_permissions("crm.import.create")),
    db: AsyncSession = Depends(get_db),
):
    return await import_contacts(
        db,
        require_tenant(user),
        user,
        rows=payload.rows,
        filename=payload.filename,
        request=request,
    )


@router.get(
    "/intake/import/batches", response_model=Page[dict], tags=["CRM · Intake"]
)
async def list_import_batches(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    user: User = Depends(require_permissions("crm.import.create")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = require_tenant(user)
    count_stmt = select(func.count()).select_from(LeadImportBatch).where(
        LeadImportBatch.tenant_id == tenant_id
    )
    total = int((await db.scalar(count_stmt)) or 0)
    rows = list(
        (
            await db.scalars(
                select(LeadImportBatch)
                .where(LeadImportBatch.tenant_id == tenant_id)
                .order_by(LeadImportBatch.created_at.desc())
                .offset((page - 1) * size)
                .limit(size)
            )
        ).all()
    )
    return {
        "items": [
            {
                "id": str(row.id),
                "filename": row.filename,
                "status": row.status,
                "row_count": row.row_count,
                "valid_count": row.valid_count,
                "duplicate_count": row.duplicate_count,
                "invalid_count": row.invalid_count,
                "committed_count": row.committed_count,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ],
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, (total + size - 1) // size),
    }
