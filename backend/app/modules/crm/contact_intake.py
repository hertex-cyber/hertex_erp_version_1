"""Bulk contact import workflow for CRM contacts."""

from __future__ import annotations

from typing import Any, Optional
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.modules.crm.intake import normalize_email
from app.modules.crm.models import Company, Contact, Lead
from app.modules.crm.service import capture_consent, dedupe_key, phone_key
from app.modules.identity.models import User


def _clean(value: Any) -> Optional[str]:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "y",
        "opted_in",
        "opt_in",
        "consented",
    }


def _parse_uuid(value: Any, field: str, errors: list[str]) -> Optional[UUID]:
    cleaned = _clean(value)
    if not cleaned:
        return None
    try:
        return UUID(cleaned)
    except (ValueError, TypeError, AttributeError):
        errors.append(f"{field} must be a valid UUID")
        return None


def _normalize_contact_row(row: Any) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    if not isinstance(row, dict):
        return {}, ["Row must be an object"]

    first_name = _clean(row.get("first_name"))
    last_name = _clean(row.get("last_name"))
    full_name = _clean(row.get("full_name") or row.get("name"))
    if not first_name and full_name:
        parts = full_name.split(None, 1)
        first_name = parts[0]
        if not last_name and len(parts) > 1:
            last_name = parts[1]
    if not first_name:
        errors.append("first_name is required")
    elif len(first_name) > 120:
        errors.append("first_name must be at most 120 characters")
    if last_name and len(last_name) > 120:
        errors.append("last_name must be at most 120 characters")

    email = normalize_email(_clean(row.get("email") or row.get("email_address")))
    if email and len(email) > 255:
        errors.append("email must be at most 255 characters")

    phone = _clean(row.get("phone") or row.get("phone_number") or row.get("mobile"))
    if phone and len(phone) > 30:
        errors.append("phone must be at most 30 characters")

    title = _clean(row.get("title") or row.get("job_title"))
    if title and len(title) > 120:
        errors.append("title must be at most 120 characters")

    company_id = _parse_uuid(row.get("company_id"), "company_id", errors)
    owner_id = _parse_uuid(row.get("owner_id"), "owner_id", errors)
    company_name = _clean(row.get("company_name") or row.get("company"))

    normalized = {
        "first_name": first_name or "",
        "last_name": last_name or "",
        "email": email,
        "phone": phone,
        "title": title,
        "company_name": company_name,
        "company_id": str(company_id) if company_id else None,
        "owner_id": str(owner_id) if owner_id else None,
        "whatsapp_opt_in": _as_bool(row.get("whatsapp_opt_in") or row.get("whatsapp")),
        "consent_source": _clean(row.get("consent_source")) or "crm.contact.import",
        "notes": _clean(row.get("notes")),
    }
    return normalized, errors


async def _apply_reference_context(
    db: AsyncSession, tenant_id: UUID, items: list[dict[str, Any]]
) -> None:
    company_ids: set[UUID] = set()
    company_names: set[str] = set()
    owner_ids: set[UUID] = set()
    for item in items:
        if item["errors"]:
            continue
        normalized = item["normalized"]
        if normalized.get("company_id"):
            company_ids.add(UUID(normalized["company_id"]))
        if normalized.get("company_name"):
            company_names.add(normalized["company_name"].lower())
        if normalized.get("owner_id"):
            owner_ids.add(UUID(normalized["owner_id"]))

    companies_by_id: dict[UUID, str] = {}
    companies_by_name: dict[str, str] = {}
    if company_ids or company_names:
        clauses = []
        if company_ids:
            clauses.append(Company.id.in_(company_ids))
        if company_names:
            clauses.append(func.lower(Company.name).in_(company_names))
        rows = (
            await db.execute(
                select(Company.id, Company.name).where(
                    Company.tenant_id == tenant_id,
                    Company.is_active.is_(True),
                    or_(*clauses),
                )
            )
        ).all()
        for company_id, name in rows:
            companies_by_id[company_id] = name
            companies_by_name[name.strip().lower()] = str(company_id)

    valid_owner_ids: set[UUID] = set()
    if owner_ids:
        rows = (
            await db.execute(
                select(User.id).where(
                    User.tenant_id == tenant_id,
                    User.id.in_(owner_ids),
                )
            )
        ).all()
        valid_owner_ids = {row[0] for row in rows}

    for item in items:
        if item["errors"]:
            continue
        normalized = item["normalized"]
        errors = item["errors"]
        if normalized.get("company_id"):
            if UUID(normalized["company_id"]) not in companies_by_id:
                errors.append("company_id not found")
        elif normalized.get("company_name"):
            matched = companies_by_name.get(normalized["company_name"].lower())
            if matched:
                normalized["company_id"] = matched
        if normalized.get("owner_id"):
            if UUID(normalized["owner_id"]) not in valid_owner_ids:
                errors.append("owner_id not found")


async def _existing_contact_index(db: AsyncSession, tenant_id: UUID) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(Contact.id, Contact.email, Contact.phone, Contact.dedupe_key).where(
                Contact.tenant_id == tenant_id,
                Contact.is_active.is_(True),
            )
        )
    ).all()
    emails: dict[str, UUID] = {}
    phones: dict[str, UUID] = {}
    keys: dict[str, UUID] = {}
    for contact_id, email, phone, key in rows:
        if email:
            emails.setdefault(email.strip().lower(), contact_id)
        if phone:
            digits = phone_key(phone)
            if digits:
                phones.setdefault(digits, contact_id)
        if key:
            keys.setdefault(key, contact_id)
    return {"emails": emails, "phones": phones, "keys": keys}


def _match_existing_contact(
    index: dict[str, Any], normalized: dict[str, Any]
) -> tuple[Optional[UUID], Optional[str]]:
    email = normalized.get("email")
    if email and email.strip().lower() in index["emails"]:
        return index["emails"][email.strip().lower()], "email"
    phone = normalized.get("phone")
    if phone:
        digits = phone_key(phone)
        if digits and digits in index["phones"]:
            return index["phones"][digits], "phone"
    key = dedupe_key(email, phone)
    if key and key in index["keys"]:
        return index["keys"][key], "dedupe_key"
    return None, None


async def _existing_lead_index(db: AsyncSession, tenant_id: UUID) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(Lead.id, Lead.email, Lead.phone).where(
                Lead.tenant_id == tenant_id,
                Lead.is_active.is_(True),
            )
        )
    ).all()
    emails: dict[str, UUID] = {}
    phones: dict[str, UUID] = {}
    for lead_id, email, phone in rows:
        if email:
            emails.setdefault(email.strip().lower(), lead_id)
        if phone:
            digits = phone_key(phone)
            if digits:
                phones.setdefault(digits, lead_id)
    return {"emails": emails, "phones": phones}


def _match_existing_lead(
    index: dict[str, Any], normalized: dict[str, Any]
) -> tuple[Optional[UUID], Optional[str]]:
    email = normalized.get("email")
    if email and email.strip().lower() in index["emails"]:
        return index["emails"][email.strip().lower()], "email"
    phone = normalized.get("phone")
    if phone:
        digits = phone_key(phone)
        if digits and digits in index["phones"]:
            return index["phones"][digits], "phone"
    return None, None


async def evaluate_contact_rows(
    db: AsyncSession, tenant_id: UUID, rows: list[Any]
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    items: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        normalized, errors = _normalize_contact_row(row)
        items.append(
            {
                "row_number": index,
                "normalized": normalized,
                "errors": errors,
            }
        )
    await _apply_reference_context(db, tenant_id, items)
    existing = await _existing_contact_index(db, tenant_id)
    existing_leads = await _existing_lead_index(db, tenant_id)
    seen: dict[str, int] = {}
    results: list[dict[str, Any]] = []
    valid_count = duplicate_count = invalid_count = 0
    for item in items:
        row_number = item["row_number"]
        normalized = item["normalized"]
        errors = item["errors"]
        duplicate_contact_id: Optional[UUID] = None
        duplicate_lead_id: Optional[UUID] = None
        duplicate_entity: Optional[str] = None
        duplicate_reason: Optional[str] = None
        status = "valid"
        if errors:
            status = "invalid"
            invalid_count += 1
        else:
            tokens: list[str] = []
            email = normalized.get("email")
            if email:
                tokens.append(f"email:{email.strip().lower()}")
            digits = phone_key(normalized.get("phone"))
            if digits:
                tokens.append(f"phone:{digits}")
            duplicate_row = next(
                (seen[token] for token in tokens if token in seen), None
            )
            for token in tokens:
                seen.setdefault(token, row_number)
            if duplicate_row is not None:
                status = "duplicate"
                duplicate_reason = f"duplicate_of_row:{duplicate_row}"
                duplicate_count += 1
            else:
                duplicate_contact_id, matched_by = _match_existing_contact(
                    existing, normalized
                )
                if duplicate_contact_id is not None:
                    status = "duplicate"
                    duplicate_reason = matched_by
                    duplicate_entity = "contact"
                    duplicate_count += 1
                else:
                    duplicate_lead_id, matched_by = _match_existing_lead(
                        existing_leads, normalized
                    )
                    if duplicate_lead_id is not None:
                        status = "duplicate"
                        duplicate_reason = matched_by
                        duplicate_entity = "lead"
                        duplicate_count += 1
                    else:
                        valid_count += 1
        results.append(
            {
                "row_number": row_number,
                "status": status,
                "normalized": normalized or {},
                "errors": errors,
                "duplicate_contact_id": duplicate_contact_id,
                "duplicate_lead_id": duplicate_lead_id,
                "duplicate_entity": duplicate_entity,
                "duplicate_reason": duplicate_reason,
            }
        )
    counts = {
        "row_count": len(rows),
        "valid_count": valid_count,
        "duplicate_count": duplicate_count,
        "invalid_count": invalid_count,
    }
    return results, counts


async def preview_contacts(
    db: AsyncSession, tenant_id: UUID, rows: list[Any]
) -> dict[str, Any]:
    results, counts = await evaluate_contact_rows(db, tenant_id, rows)
    return {**counts, "rows": results}


async def import_contacts(
    db: AsyncSession,
    tenant_id: UUID,
    user: User,
    *,
    rows: list[Any],
    filename: Optional[str],
    request: Any = None,
) -> dict[str, Any]:
    results, counts = await evaluate_contact_rows(db, tenant_id, rows)
    created_count = 0
    for item in results:
        if item["status"] != "valid":
            continue
        normalized = item["normalized"]
        contact = Contact(
            tenant_id=tenant_id,
            created_by_id=user.id,
            company_id=(
                UUID(normalized["company_id"]) if normalized.get("company_id") else None
            ),
            owner_id=(
                UUID(normalized["owner_id"]) if normalized.get("owner_id") else None
            ),
            first_name=normalized["first_name"],
            last_name=normalized.get("last_name") or "",
            email=normalized.get("email"),
            phone=normalized.get("phone"),
            title=normalized.get("title"),
            whatsapp_opt_in=bool(normalized.get("whatsapp_opt_in")),
            notes=normalized.get("notes"),
            dedupe_key=dedupe_key(normalized.get("email"), normalized.get("phone")),
        )
        db.add(contact)
        await db.flush()
        if contact.whatsapp_opt_in:
            await capture_consent(
                db,
                tenant_id,
                subject_type="contact",
                subject_id=contact.id,
                channel="whatsapp",
                status="opted_in",
                source=normalized.get("consent_source") or "crm.contact.import",
                actor_id=user.id,
            )
        created_count += 1
    await record_audit(
        db,
        user=user,
        action="import",
        module="crm",
        entity="Contact",
        changes={
            "filename": filename,
            "row_count": counts["row_count"],
            "created_count": created_count,
            "duplicate_count": counts["duplicate_count"],
            "invalid_count": counts["invalid_count"],
        },
        request=request,
    )
    await db.commit()
    return {
        "row_count": counts["row_count"],
        "created_count": created_count,
        "duplicate_count": counts["duplicate_count"],
        "invalid_count": counts["invalid_count"],
        "rows": results,
    }
