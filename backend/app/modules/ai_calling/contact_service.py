from typing import Optional
from uuid import UUID

from fastapi import Request
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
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
from app.modules.ai_calling.models import CallingContact, CallingSuppression
from app.modules.ai_calling.service import record_calling_audit
from app.modules.identity.models import User


def _tenant_id(user: User) -> UUID:
    if user.tenant_id is None:
        raise ForbiddenError("AI Calling requires a workspace")
    return user.tenant_id


async def _contact_or_404(db: AsyncSession, tenant_id: UUID, contact_id: UUID) -> CallingContact:
    row = await db.scalar(
        select(CallingContact).where(
            CallingContact.id == contact_id,
            CallingContact.tenant_id == tenant_id,
            CallingContact.is_active.is_(True),
        )
    )
    if row is None:
        raise NotFoundError("Calling contact not found")
    return row


def _apply_contact(row: CallingContact, payload: ContactCreate | ContactUpdate) -> None:
    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        if field != "consent_at" or "consent_at" in data:
            setattr(row, field, value)


async def list_contacts(
    db: AsyncSession,
    user: User,
    *,
    q: Optional[str] = None,
    consent_status: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 200,
) -> list[ContactRead]:
    tenant_id = _tenant_id(user)
    stmt = select(CallingContact).where(
        CallingContact.tenant_id == tenant_id,
        CallingContact.is_active.is_(True),
    )
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(
            or_(
                CallingContact.full_name.ilike(pattern),
                CallingContact.phone.ilike(pattern),
                CallingContact.company.ilike(pattern),
            )
        )
    if consent_status:
        stmt = stmt.where(CallingContact.consent_status == consent_status)
    if status:
        stmt = stmt.where(CallingContact.status == status)
    rows = list(
        (
            await db.scalars(
                stmt.order_by(CallingContact.updated_at.desc()).limit(limit)
            )
        ).all()
    )
    return [ContactRead.model_validate(row) for row in rows]


async def get_contact(db: AsyncSession, user: User, contact_id: UUID) -> ContactRead:
    tenant_id = _tenant_id(user)
    return ContactRead.model_validate(await _contact_or_404(db, tenant_id, contact_id))


async def _create_or_update_contact(
    db: AsyncSession, tenant_id: UUID, user: User, payload: ContactCreate
) -> tuple[CallingContact, bool]:
    existing = await db.scalar(
        select(CallingContact).where(
            CallingContact.tenant_id == tenant_id,
            CallingContact.phone == payload.phone,
            CallingContact.is_active.is_(True),
        )
    )
    if existing is not None:
        _apply_contact(existing, payload)
        await db.flush()
        return existing, False
    row = CallingContact(
        tenant_id=tenant_id,
        created_by_id=user.id,
        status="active",
        **payload.model_dump(),
    )
    db.add(row)
    await db.flush()
    return row, True


async def create_contact(
    db: AsyncSession, user: User, payload: ContactCreate, request: Optional[Request] = None
) -> ContactRead:
    tenant_id = _tenant_id(user)
    row, created = await _create_or_update_contact(db, tenant_id, user, payload)
    if not created:
        raise ConflictError("A contact with this phone already exists", code="contact_duplicate")
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="contact.created",
        entity_type="contact",
        entity_id=row.id,
        payload={"phone_last4": row.phone[-4:], "consent_status": row.consent_status},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(row)
    return ContactRead.model_validate(row)


async def update_contact(
    db: AsyncSession,
    user: User,
    contact_id: UUID,
    payload: ContactUpdate,
    request: Optional[Request] = None,
) -> ContactRead:
    tenant_id = _tenant_id(user)
    row = await _contact_or_404(db, tenant_id, contact_id)
    if payload.phone is not None and payload.phone != row.phone:
        duplicate = await db.scalar(
            select(CallingContact).where(
                CallingContact.tenant_id == tenant_id,
                CallingContact.phone == payload.phone,
                CallingContact.id != row.id,
                CallingContact.is_active.is_(True),
            )
        )
        if duplicate is not None:
            raise ConflictError("A contact with this phone already exists", code="contact_duplicate")
    _apply_contact(row, payload)
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="contact.updated",
        entity_type="contact",
        entity_id=row.id,
        payload={"changed_fields": sorted(payload.model_dump(exclude_unset=True).keys())},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(row)
    return ContactRead.model_validate(row)


async def delete_contact(
    db: AsyncSession, user: User, contact_id: UUID, request: Optional[Request] = None
) -> None:
    tenant_id = _tenant_id(user)
    row = await _contact_or_404(db, tenant_id, contact_id)
    row.is_active = False
    row.status = "archived"
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="contact.deleted",
        entity_type="contact",
        entity_id=row.id,
        payload={"phone_last4": row.phone[-4:]},
        user=user,
        request=request,
    )
    await db.commit()


async def import_contacts(
    db: AsyncSession,
    user: User,
    payload: ContactImportRequest,
    request: Optional[Request] = None,
) -> ContactImportRead:
    tenant_id = _tenant_id(user)
    ids: list[UUID] = []
    created = 0
    updated = 0
    skipped = 0
    for contact in payload.contacts:
        row, was_created = await _create_or_update_contact(db, tenant_id, user, contact)
        ids.append(row.id)
        if was_created:
            created += 1
        elif contact.model_dump(exclude_unset=True):
            updated += 1
        else:
            skipped += 1
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="contact.imported",
        entity_type="contact_import",
        payload={
            "received": len(payload.contacts),
            "created": created,
            "updated": updated,
            "skipped": skipped,
        },
        user=user,
        request=request,
    )
    await db.commit()
    return ContactImportRead(
        received=len(payload.contacts),
        created=created,
        updated=updated,
        skipped=skipped,
        contact_ids=ids,
    )


async def get_active_suppression(
    db: AsyncSession, tenant_id: UUID, phone: str
) -> Optional[CallingSuppression]:
    return await db.scalar(
        select(CallingSuppression).where(
            CallingSuppression.tenant_id == tenant_id,
            CallingSuppression.phone == phone,
            CallingSuppression.status == "active",
            CallingSuppression.is_active.is_(True),
        )
    )


async def is_suppressed(db: AsyncSession, tenant_id: UUID, phone: str) -> bool:
    return (await get_active_suppression(db, tenant_id, phone)) is not None


async def upsert_suppression(
    db: AsyncSession,
    tenant_id: UUID,
    phone: str,
    *,
    reason: str,
    source: Optional[str] = None,
    notes: Optional[str] = None,
    call_id: Optional[UUID] = None,
    user: Optional[User] = None,
) -> CallingSuppression:
    row = await get_active_suppression(db, tenant_id, phone)
    if row is None:
        row = CallingSuppression(
            tenant_id=tenant_id,
            created_by_id=user.id if user else None,
            phone=phone,
            reason=reason,
            source=source,
            notes=notes,
            call_id=call_id,
            status="active",
        )
        db.add(row)
    else:
        row.reason = reason
        if source:
            row.source = source
        if notes:
            row.notes = notes
        if call_id:
            row.call_id = call_id
    await db.flush()
    return row


async def list_suppressions(
    db: AsyncSession,
    user: User,
    *,
    phone: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 200,
) -> list[SuppressionRead]:
    tenant_id = _tenant_id(user)
    stmt = select(CallingSuppression).where(
        CallingSuppression.tenant_id == tenant_id,
        CallingSuppression.is_active.is_(True),
    )
    if phone:
        stmt = stmt.where(CallingSuppression.phone == phone)
    if status:
        stmt = stmt.where(CallingSuppression.status == status)
    rows = list(
        (
            await db.scalars(
                stmt.order_by(CallingSuppression.created_at.desc()).limit(limit)
            )
        ).all()
    )
    return [SuppressionRead.model_validate(row) for row in rows]


async def create_suppression(
    db: AsyncSession,
    user: User,
    payload: SuppressionCreate,
    request: Optional[Request] = None,
) -> SuppressionRead:
    tenant_id = _tenant_id(user)
    row = await upsert_suppression(
        db,
        tenant_id,
        payload.phone,
        reason=payload.reason,
        source=payload.source or "manual",
        notes=payload.notes,
        call_id=payload.call_id,
        user=user,
    )
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="suppression.created",
        entity_type="suppression",
        entity_id=row.id,
        payload={"phone_last4": row.phone[-4:], "reason": row.reason},
        user=user,
        request=request,
    )
    await db.commit()
    await db.refresh(row)
    return SuppressionRead.model_validate(row)


async def delete_suppression(
    db: AsyncSession, user: User, suppression_id: UUID, request: Optional[Request] = None
) -> None:
    tenant_id = _tenant_id(user)
    row = await db.scalar(
        select(CallingSuppression).where(
            CallingSuppression.id == suppression_id,
            CallingSuppression.tenant_id == tenant_id,
            CallingSuppression.is_active.is_(True),
        )
    )
    if row is None:
        raise NotFoundError("Suppression not found")
    row.status = "inactive"
    row.is_active = False
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="suppression.removed",
        entity_type="suppression",
        entity_id=row.id,
        payload={"phone_last4": row.phone[-4:], "reason": row.reason},
        user=user,
        request=request,
    )
    await db.commit()


async def check_suppression(
    db: AsyncSession, user: User, phone: str
) -> SuppressionCheckRead:
    tenant_id = _tenant_id(user)
    row = await get_active_suppression(db, tenant_id, phone)
    return SuppressionCheckRead(
        phone=phone,
        suppressed=row is not None,
        suppression_id=row.id if row else None,
        reason=row.reason if row else None,
    )
