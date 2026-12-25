"""Cross-entity identity matching helpers for CRM leads, contacts and companies."""

from __future__ import annotations

import re
from typing import Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.crm.models import Company, Contact, Lead


def normalize_email(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = str(value).strip().lower()
    return cleaned or None


def phone_digits(value: Optional[str]) -> str:
    return re.sub(r"\D", "", value or "")


def _score_match(
    *, email_match: bool, phone_match: bool
) -> tuple[int, Optional[str]]:
    if email_match and phone_match:
        return 2, "email+phone"
    if email_match:
        return 1, "email"
    if phone_match:
        return 1, "phone"
    return 0, None


async def find_matching_contact(
    db: AsyncSession,
    tenant_id: UUID,
    *,
    email: Optional[str] = None,
    phone: Optional[str] = None,
    exclude_id: Optional[UUID] = None,
) -> tuple[Optional[Contact], Optional[str]]:
    target_email = normalize_email(email)
    target_phone = phone_digits(phone)
    if not target_email and not target_phone:
        return None, None
    stmt = select(Contact).where(
        Contact.tenant_id == tenant_id,
        Contact.is_active.is_(True),
    )
    if exclude_id is not None:
        stmt = stmt.where(Contact.id != exclude_id)
    if target_email:
        stmt = stmt.where(
            (func.lower(Contact.email) == target_email)
            | (Contact.dedupe_key == f"email:{target_email}")
        )
    else:
        stmt = stmt.where(Contact.phone.is_not(None))
    candidates = list((await db.scalars(stmt)).all())
    if target_phone and not candidates:
        rows = (
            await db.scalars(
                select(Contact).where(
                    Contact.tenant_id == tenant_id,
                    Contact.is_active.is_(True),
                    Contact.phone.is_not(None),
                )
            )
        ).all()
        candidates = [row for row in rows if phone_digits(row.phone) == target_phone]
    best: Optional[Contact] = None
    best_score = 0
    best_reason: Optional[str] = None
    for candidate in candidates:
        if exclude_id is not None and candidate.id == exclude_id:
            continue
        email_match = bool(
            target_email and normalize_email(candidate.email) == target_email
        )
        phone_match = bool(
            target_phone and phone_digits(candidate.phone) == target_phone
        )
        score, reason = _score_match(
            email_match=email_match, phone_match=phone_match
        )
        if score > best_score:
            best = candidate
            best_score = score
            best_reason = reason
        elif score == best_score and score > 0 and best is not None:
            if candidate.created_at < best.created_at:
                best = candidate
                best_reason = reason
    if best_score <= 0:
        return None, None
    return best, best_reason


async def find_matching_lead(
    db: AsyncSession,
    tenant_id: UUID,
    *,
    email: Optional[str] = None,
    phone: Optional[str] = None,
    exclude_id: Optional[UUID] = None,
) -> tuple[Optional[Lead], Optional[str]]:
    target_email = normalize_email(email)
    target_phone = phone_digits(phone)
    if not target_email and not target_phone:
        return None, None
    stmt = select(Lead).where(
        Lead.tenant_id == tenant_id,
        Lead.is_active.is_(True),
    )
    if exclude_id is not None:
        stmt = stmt.where(Lead.id != exclude_id)
    if target_email:
        stmt = stmt.where(
            (func.lower(Lead.email) == target_email)
            | (Lead.dedupe_key == f"email:{target_email}")
        )
    else:
        stmt = stmt.where(Lead.phone.is_not(None))
    candidates = list((await db.scalars(stmt)).all())
    if target_phone and not candidates:
        rows = (
            await db.scalars(
                select(Lead).where(
                    Lead.tenant_id == tenant_id,
                    Lead.is_active.is_(True),
                    Lead.phone.is_not(None),
                )
            )
        ).all()
        candidates = [row for row in rows if phone_digits(row.phone) == target_phone]
    best: Optional[Lead] = None
    best_score = 0
    best_reason: Optional[str] = None
    for candidate in candidates:
        if exclude_id is not None and candidate.id == exclude_id:
            continue
        email_match = bool(
            target_email and normalize_email(candidate.email) == target_email
        )
        phone_match = bool(
            target_phone and phone_digits(candidate.phone) == target_phone
        )
        score, reason = _score_match(
            email_match=email_match, phone_match=phone_match
        )
        if score > best_score:
            best = candidate
            best_score = score
            best_reason = reason
        elif score == best_score and score > 0 and best is not None:
            if candidate.created_at < best.created_at:
                best = candidate
                best_reason = reason
    if best_score <= 0:
        return None, None
    return best, best_reason


async def find_matching_company(
    db: AsyncSession, tenant_id: UUID, name: Optional[str]
) -> Optional[Company]:
    cleaned = (name or "").strip()
    if not cleaned:
        return None
    return await db.scalar(
        select(Company)
        .where(
            Company.tenant_id == tenant_id,
            Company.is_active.is_(True),
            func.lower(Company.name) == cleaned.lower(),
        )
        .order_by(Company.created_at.asc())
        .limit(1)
    )
