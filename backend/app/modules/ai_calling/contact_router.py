from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ai_calling import contact_service as service
from app.modules.ai_calling.campaign_schemas import (
    ContactCreate,
    ContactImportRead,
    ContactImportRequest,
    ContactRead,
    ContactUpdate,
    SuppressionCheckRead,
    SuppressionCreate,
    SuppressionRead,
)
from app.modules.ai_calling.permissions import require_ai_calling_permission
from app.modules.identity.models import User

router = APIRouter(tags=["AI Calling · Contacts & Suppression"])


@router.get("/contacts", response_model=list[ContactRead])
async def list_contacts_endpoint(
    q: str | None = Query(None),
    consent_status: str | None = Query(None),
    status: str | None = Query(None),
    limit: int = Query(200, ge=1, le=500),
    user: User = Depends(require_ai_calling_permission("ai_calling.contact.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_contacts(
        db, user, q=q, consent_status=consent_status, status=status, limit=limit
    )


@router.post("/contacts", response_model=ContactRead, status_code=201)
async def create_contact_endpoint(
    payload: ContactCreate,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.contact.create")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_contact(db, user, payload, request=request)


@router.post("/contacts/import", response_model=ContactImportRead, status_code=201)
async def import_contacts_endpoint(
    payload: ContactImportRequest,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.contact.create")),
    db: AsyncSession = Depends(get_db),
):
    return await service.import_contacts(db, user, payload, request=request)


@router.get("/contacts/{contact_id}", response_model=ContactRead)
async def get_contact_endpoint(
    contact_id: UUID,
    user: User = Depends(require_ai_calling_permission("ai_calling.contact.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_contact(db, user, contact_id)


@router.patch("/contacts/{contact_id}", response_model=ContactRead)
async def update_contact_endpoint(
    contact_id: UUID,
    payload: ContactUpdate,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.contact.update")),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_contact(db, user, contact_id, payload, request=request)


@router.delete("/contacts/{contact_id}", status_code=204)
async def delete_contact_endpoint(
    contact_id: UUID,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.contact.delete")),
    db: AsyncSession = Depends(get_db),
):
    await service.delete_contact(db, user, contact_id, request=request)
    return None


@router.get("/suppressions", response_model=list[SuppressionRead])
async def list_suppressions_endpoint(
    phone: str | None = Query(None),
    status: str | None = Query(None),
    limit: int = Query(200, ge=1, le=500),
    user: User = Depends(require_ai_calling_permission("ai_calling.suppression.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_suppressions(db, user, phone=phone, status=status, limit=limit)


@router.post("/suppressions", response_model=SuppressionRead, status_code=201)
async def create_suppression_endpoint(
    payload: SuppressionCreate,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.suppression.create")),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_suppression(db, user, payload, request=request)


@router.get("/suppressions/check", response_model=SuppressionCheckRead)
async def check_suppression_endpoint(
    phone: str = Query(...),
    user: User = Depends(require_ai_calling_permission("ai_calling.suppression.read")),
    db: AsyncSession = Depends(get_db),
):
    return await service.check_suppression(db, user, phone)


@router.delete("/suppressions/{suppression_id}", status_code=204)
async def delete_suppression_endpoint(
    suppression_id: UUID,
    request: Request,
    user: User = Depends(require_ai_calling_permission("ai_calling.suppression.delete")),
    db: AsyncSession = Depends(get_db),
):
    await service.delete_suppression(db, user, suppression_id, request=request)
    return None
