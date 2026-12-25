"""Canonical CRM lead intake, identity resolution and import workflow."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Optional
from uuid import UUID, uuid4

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.correlation import get_correlation_id
from app.core.exceptions import ForbiddenError, RateLimitError, ValidationError
from app.modules.crm.duplicates import find_matching_contact
from app.modules.crm.models import (
    IntakeForm,
    Lead,
    LeadImportBatch,
    LeadIntakeEvent,
    LeadTouchpoint,
)
from app.modules.crm.schemas import LeadIntakeRequest
from app.modules.crm.scoring import rescore_lead
from app.modules.crm.service import (
    assign_territory,
    capture_consent,
    current_consent,
    dedupe_key,
    enqueue_outbox,
    enroll_journeys,
    lead_context,
    phone_key,
)

logger = logging.getLogger("hertex.crm.intake")
SUPPORTED_VERSIONS = {"1.0"}
CONSENT_STATUSES = {"opted_in", "opted_out", "revoked", "unknown"}
SOURCE_DEFAULT_CHANNEL = {
    "meta_lead_ads": "meta",
    "meta": "meta",
    "whatsapp": "whatsapp",
    "website": "website",
    "manual": "manual",
    "referral": "referral",
    "google_ads": "google_ads",
    "import": "import",
}
_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_email(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = value.strip().lower()
    return cleaned or None


def normalize_phone(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    digits = phone_key(value)
    return digits or None


def _clean(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _decimal(value: Any) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError("estimated_value must be a decimal number") from exc


def _time(value: Optional[datetime]) -> datetime:
    if value is None:
        return _now()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def check_public_rate_limit(key: str, limit: int, window_seconds: int = 60) -> None:
    now = time.monotonic()
    cutoff = now - window_seconds
    with _RATE_LOCK:
        bucket = _RATE_BUCKETS[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= max(1, limit):
            raise RateLimitError("Too many submissions. Please try again later.")
        bucket.append(now)


def _provider(provider: Optional[str]) -> str:
    cleaned = (provider or "manual").strip().lower()
    if not cleaned:
        raise ValidationError("Intake provider is required")
    return cleaned


def _normalize_payload(payload: LeadIntakeRequest) -> dict[str, Any]:
    if payload.version not in SUPPORTED_VERSIONS:
        raise ValidationError(
            f"Unsupported intake request version '{payload.version}'",
            extra={"supported_versions": sorted(SUPPORTED_VERSIONS)},
        )
    provider = _provider(payload.provider)
    source = _clean(payload.source) or provider
    channel = _clean(payload.channel) or SOURCE_DEFAULT_CHANNEL.get(provider, provider)
    email = normalize_email(payload.email)
    phone = normalize_phone(payload.phone)
    name = _clean(payload.name)
    if not name:
        if email:
            name = email.split("@", 1)[0]
        elif phone:
            name = f"Lead {phone}"
        else:
            raise ValidationError("Lead intake requires a name, email or phone")
    external_ref = _clean(payload.external_lead_id)
    if not external_ref and provider == "whatsapp" and phone:
        external_ref = f"whatsapp:{phone}"
    consent_status = _clean(payload.consent_status)
    if consent_status is not None:
        consent_status = consent_status.lower()
        if consent_status not in CONSENT_STATUSES:
            raise ValidationError("Unsupported consent_status")
    elif payload.whatsapp_opt_in:
        consent_status = "opted_in"
    estimated = _decimal(payload.estimated_value)
    return {
        "version": payload.version,
        "provider": provider,
        "source": source,
        "channel": channel,
        "name": name,
        "email": email,
        "phone": phone,
        "company_name": _clean(payload.company_name),
        "estimated_value": str(estimated),
        "owner_id": str(payload.owner_id) if payload.owner_id else None,
        "external_ref": external_ref,
        "external_event_id": _clean(payload.external_event_id),
        "external_lead_id": _clean(payload.external_lead_id),
        "whatsapp_opt_in": bool(payload.whatsapp_opt_in or consent_status == "opted_in"),
        "consent_status": consent_status,
        "consent_purpose": (payload.consent_purpose or "marketing").strip().lower(),
        "consent_source": _clean(payload.consent_source) or source,
        "consent_proof_ref": _clean(payload.consent_proof_ref),
        "policy_version": payload.policy_version,
        "utm_source": _clean(payload.utm_source) or (source if provider in {"meta", "google_ads"} else None),
        "utm_medium": _clean(payload.utm_medium),
        "utm_campaign": _clean(payload.utm_campaign),
        "utm_term": _clean(payload.utm_term),
        "utm_content": _clean(payload.utm_content),
        "campaign_ref": _clean(payload.campaign_ref),
        "adset_ref": _clean(payload.adset_ref),
        "ad_ref": _clean(payload.ad_ref),
        "creative_ref": _clean(payload.creative_ref),
        "click_id": _clean(payload.click_id),
        "landing_page": _clean(payload.landing_page),
        "notes": _clean(payload.notes),
        "attributes": payload.attributes or {},
        "occurred_at": _time(payload.occurred_at).isoformat(),
        "dedupe_key": dedupe_key(email, phone),
        "name_source": "provided" if _clean(payload.name) else "derived",
    }


def _fingerprint(normalized: dict[str, Any]) -> str:
    basis = {
        key: normalized.get(key)
        for key in (
            "provider",
            "source",
            "email",
            "phone",
            "external_ref",
            "external_event_id",
            "utm_source",
            "utm_campaign",
        )
    }
    return hashlib.sha256(json.dumps(basis, sort_keys=True, default=str).encode()).hexdigest()[:24]


def _idempotency_key(
    normalized: dict[str, Any], explicit: Optional[str], occurred_at: datetime
) -> str:
    if normalized.get("external_event_id"):
        return str(normalized["external_event_id"])
    if explicit:
        return explicit
    attributes = normalized.get("attributes") or {}
    if attributes.get("idempotency_key"):
        return str(attributes["idempotency_key"])
    return f"{normalized['provider']}:{_fingerprint(normalized)}:{occurred_at.isoformat()}"


async def _find_duplicate_lead(
    db: AsyncSession, tenant_id: UUID, normalized: dict[str, Any]
) -> tuple[Optional[Lead], Optional[str]]:
    clauses = []
    if normalized.get("email"):
        clauses.append(Lead.email == normalized["email"])
    if normalized.get("phone"):
        clauses.append(Lead.phone == normalized["phone"])
    if normalized.get("external_ref"):
        clauses.append(Lead.external_ref == normalized["external_ref"])
    if not clauses:
        return None, None
    candidates = list(
        (
            await db.scalars(
                select(Lead).where(
                    Lead.tenant_id == tenant_id,
                    Lead.is_active.is_(True),
                    or_(*clauses),
                )
            )
        ).all()
    )
    if not candidates and normalized.get("phone"):
        target = normalized["phone"]
        rows = (
            await db.scalars(
                select(Lead).where(
                    Lead.tenant_id == tenant_id,
                    Lead.phone.is_not(None),
                    Lead.is_active.is_(True),
                )
            )
        ).all()
        candidates = [row for row in rows if phone_key(row.phone) == target]
    if not candidates:
        return None, None
    email = normalized.get("email")
    phone = normalized.get("phone")
    external_ref = normalized.get("external_ref")

    def score(lead: Lead) -> tuple[int, int, str]:
        points = 0
        reasons: list[str] = []
        email_match = bool(email and normalize_email(lead.email) == email)
        phone_match = bool(phone and normalize_phone(lead.phone) == phone)
        if external_ref and lead.external_ref == external_ref:
            points += 8
            reasons.append("external_ref")
        if email_match and phone_match:
            points += 6
            reasons.append("email+phone")
        elif email_match:
            points += 3
            reasons.append("email")
        elif phone_match:
            points += 2
            reasons.append("phone")
        return points, -int(lead.created_at.timestamp()), "+".join(reasons)

    ranked = sorted(candidates, key=score, reverse=True)
    best = ranked[0]
    points, _, reason = score(best)
    if points <= 0:
        return None, None
    return best, reason


def _serializable(normalized: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(normalized, default=str))


async def intake_lead(
    db: AsyncSession,
    tenant_id: UUID,
    payload: LeadIntakeRequest,
    *,
    actor_id: Optional[UUID] = None,
    idempotency_key: Optional[str] = None,
    correlation_id: Optional[str] = None,
    commit: bool = True,
    extra_attributes: Optional[dict[str, Any]] = None,
) -> tuple[Lead, bool, bool, Optional[str], LeadIntakeEvent, Optional[LeadTouchpoint]]:
    normalized = _normalize_payload(payload)
    if extra_attributes:
        normalized["attributes"] = {**(normalized.get("attributes") or {}), **extra_attributes}
    occurred_at = datetime.fromisoformat(normalized["occurred_at"])
    key = _idempotency_key(normalized, _clean(idempotency_key), occurred_at)
    corr = correlation_id or get_correlation_id()

    existing_event = await db.scalar(
        select(LeadIntakeEvent).where(
            LeadIntakeEvent.tenant_id == tenant_id,
            LeadIntakeEvent.provider == normalized["provider"],
            LeadIntakeEvent.idempotency_key == key,
        )
    )
    if existing_event is not None and existing_event.lead_id is not None:
        lead = await db.scalar(
            select(Lead).where(Lead.id == existing_event.lead_id, Lead.tenant_id == tenant_id)
        )
        if lead is not None:
            touchpoint = await db.scalar(
                select(LeadTouchpoint).where(
                    LeadTouchpoint.tenant_id == tenant_id,
                    LeadTouchpoint.touchpoint_key == key,
                )
            )
            logger.info(
                "crm.intake.duplicate_event provider=%s key=%s lead_id=%s tenant_id=%s",
                normalized["provider"],
                key,
                lead.id,
                tenant_id,
                extra={"correlation_id": corr, "tenant_id": str(tenant_id)},
            )
            return lead, False, True, existing_event.matched_by or "idempotency_key", existing_event, touchpoint

    duplicate_lead, matched_by = await _find_duplicate_lead(db, tenant_id, normalized)
    created = duplicate_lead is None
    lead: Lead
    if duplicate_lead is None:
        lead = Lead(
            tenant_id=tenant_id,
            created_by_id=actor_id,
            name=normalized["name"],
            company_name=normalized.get("company_name"),
            email=normalized.get("email"),
            phone=normalized.get("phone"),
            source=normalized["source"],
            status="new",
            estimated_value=Decimal(normalized["estimated_value"]),
            owner_id=payload.owner_id,
            whatsapp_opt_in=False,
            external_ref=normalized.get("external_ref"),
            dedupe_key=normalized.get("dedupe_key"),
            utm_source=normalized.get("utm_source"),
            utm_medium=normalized.get("utm_medium"),
            utm_campaign=normalized.get("utm_campaign"),
            notes=normalized.get("notes"),
        )
        db.add(lead)
        await db.flush()
        await assign_territory(db, tenant_id, lead, lead_context(lead))
        from app.modules.crm.assignment import assign_lead

        await assign_lead(
            db,
            tenant_id,
            lead,
            actor_id=actor_id,
            respect_existing=True,
            commit=False,
        )
        await rescore_lead(db, lead, source_event_id=f"lead:{lead.id}:intake:created", commit=False)
        await enroll_journeys(db, tenant_id, "lead.created", lead=lead)
    else:
        lead = duplicate_lead
        matched_by = matched_by
        if normalized.get("name_source") == "provided" and normalized["name"]:
            lead.name = normalized["name"]
        if normalized.get("company_name") and not lead.company_name:
            lead.company_name = normalized["company_name"]
        if normalized.get("email") and not lead.email:
            lead.email = normalized["email"]
        if normalized.get("phone") and not lead.phone:
            lead.phone = normalized["phone"]
        if normalized.get("external_ref") and not lead.external_ref:
            lead.external_ref = normalized["external_ref"]
        if normalized.get("owner_id") and not lead.owner_id:
            lead.owner_id = payload.owner_id
        if normalized.get("notes"):
            lead.notes = normalized["notes"]
        for field in (
            "utm_source",
            "utm_medium",
            "utm_campaign",
        ):
            if normalized.get(field) and not getattr(lead, field):
                setattr(lead, field, normalized[field])
        lead.dedupe_key = normalized.get("dedupe_key") or lead.dedupe_key
        await db.flush()
        await rescore_lead(
            db,
            lead,
            source_event_id=f"lead:{lead.id}:intake:{key}",
            commit=False,
        )

    consent_status = normalized.get("consent_status")
    if consent_status is not None or normalized["provider"] in {"whatsapp", "meta", "website", "google_ads"}:
        purpose = normalized["consent_purpose"] or "marketing"
        existing_consent = await current_consent(
            db, tenant_id, "lead", lead.id, "whatsapp", purpose=purpose
        )
        if consent_status is not None:
            await capture_consent(
                db,
                tenant_id,
                subject_type="lead",
                subject_id=lead.id,
                channel="whatsapp",
                purpose=purpose,
                status=consent_status,
                source=normalized["consent_source"] or normalized["source"],
                policy_version=normalized["policy_version"],
                proof_ref=normalized.get("consent_proof_ref")
                or f"intake:{normalized['provider']}:{key}",
                captured_at=occurred_at,
                actor_id=actor_id,
            )
        elif existing_consent is None:
            await capture_consent(
                db,
                tenant_id,
                subject_type="lead",
                subject_id=lead.id,
                channel="whatsapp",
                purpose=purpose,
                status="unknown",
                source=f"{normalized['provider']}.intake",
                policy_version=normalized["policy_version"],
                actor_id=actor_id,
            )

    touchpoint: Optional[LeadTouchpoint] = None
    existing_touchpoint = await db.scalar(
        select(LeadTouchpoint).where(
            LeadTouchpoint.tenant_id == tenant_id,
            LeadTouchpoint.touchpoint_key == key,
        )
    )
    if existing_touchpoint is None:
        prior_touch = await db.scalar(
            select(LeadTouchpoint.id).where(
                LeadTouchpoint.tenant_id == tenant_id,
                LeadTouchpoint.lead_id == lead.id,
            )
        )
        touchpoint = LeadTouchpoint(
            tenant_id=tenant_id,
            created_by_id=actor_id,
            lead_id=lead.id,
            channel=normalized["channel"],
            source=normalized["source"],
            medium=normalized.get("utm_medium"),
            campaign=normalized.get("utm_campaign"),
            term=normalized.get("utm_term"),
            content=normalized.get("utm_content"),
            campaign_ref=normalized.get("campaign_ref"),
            adset_ref=normalized.get("adset_ref"),
            ad_ref=normalized.get("ad_ref"),
            creative_ref=normalized.get("creative_ref"),
            click_id=normalized.get("click_id"),
            landing_page=normalized.get("landing_page"),
            external_ref=normalized.get("external_ref"),
            touchpoint_key=key,
            first_touch=prior_touch is None,
            occurred_at=occurred_at,
            payload=_serializable(
                {
                    "provider": normalized["provider"],
                    "source": normalized["source"],
                    "attributes": normalized.get("attributes") or {},
                }
            ),
        )
        db.add(touchpoint)
        await db.flush()

    event = existing_event
    if event is None:
        event = LeadIntakeEvent(
            tenant_id=tenant_id,
            created_by_id=actor_id,
            request_version=normalized["version"],
            provider=normalized["provider"],
            source=normalized["source"],
            channel=normalized["channel"],
            external_event_id=normalized.get("external_event_id"),
            idempotency_key=key,
            status="processed",
            lead_id=lead.id,
            matched_by=matched_by or ("new" if created else "duplicate"),
            payload=json.loads(json.dumps(payload.model_dump(mode="json"), default=str)),
            normalized=_serializable(normalized),
            correlation_id=corr,
            occurred_at=occurred_at,
        )
        try:
            async with db.begin_nested():
                db.add(event)
                await db.flush()
        except IntegrityError:
            event = await db.scalar(
                select(LeadIntakeEvent).where(
                    LeadIntakeEvent.tenant_id == tenant_id,
                    LeadIntakeEvent.provider == normalized["provider"],
                    LeadIntakeEvent.idempotency_key == key,
                )
            )
            if event is None:
                raise
    else:
        event.status = "processed"
        event.lead_id = lead.id
        event.matched_by = matched_by or event.matched_by
        event.normalized = _serializable(normalized)
        event.correlation_id = corr
        await db.flush()

    if created:
        await enqueue_outbox(
            db,
            tenant_id,
            "lead.created",
            entity_type="Lead",
            entity_id=lead.id,
            payload={
                "lead_id": str(lead.id),
                "source": lead.source,
                "provider": normalized["provider"],
                "utm_source": lead.utm_source,
                "utm_campaign": lead.utm_campaign,
                "intake_event_id": str(event.id),
                "touchpoint_id": str(touchpoint.id) if touchpoint else None,
            },
            correlation_id=corr,
        )
    elif touchpoint is not None:
        await enqueue_outbox(
            db,
            tenant_id,
            "lead.touchpoint_recorded",
            entity_type="Lead",
            entity_id=lead.id,
            payload={
                "lead_id": str(lead.id),
                "source": normalized["source"],
                "provider": normalized["provider"],
                "touchpoint_id": str(touchpoint.id),
            },
            correlation_id=corr,
        )

    if commit:
        await db.commit()
        await db.refresh(lead)
    else:
        await db.flush()

    logger.info(
        "crm.intake.processed provider=%s source=%s lead_id=%s created=%s duplicate=%s matched_by=%s tenant_id=%s",
        normalized["provider"],
        normalized["source"],
        lead.id,
        created,
        not created,
        matched_by,
        tenant_id,
        extra={"correlation_id": corr, "tenant_id": str(tenant_id)},
    )
    return lead, created, not created, matched_by, event, touchpoint


async def public_intake(
    db: AsyncSession,
    form: IntakeForm,
    payload: LeadIntakeRequest,
    *,
    origin: Optional[str],
    client_key: str,
    idempotency_key: Optional[str] = None,
) -> tuple[Lead, bool, bool, Optional[str], LeadIntakeEvent, Optional[LeadTouchpoint]]:
    if not form.is_active:
        raise ForbiddenError("Intake form is disabled")
    if payload.honeypot:
        raise ValidationError("Submission rejected")
    settings = form.settings or {}
    allowed_origins = settings.get("allowed_origins") or []
    if allowed_origins and (not origin or origin not in allowed_origins):
        raise ForbiddenError("Origin is not allowed for this form")
    limit = int(settings.get("rate_limit_per_minute") or 60)
    check_public_rate_limit(f"form:{form.id}:{client_key}", limit)
    if form.default_owner_id and payload.owner_id is None:
        payload.owner_id = form.default_owner_id
    if form.default_territory_id:
        payload.attributes = {
            **(payload.attributes or {}),
            "_default_territory_id": str(form.default_territory_id),
        }
    return await intake_lead(
        db,
        form.tenant_id,
        payload,
        idempotency_key=idempotency_key,
        extra_attributes={"form_id": str(form.id), "form_token": form.token},
    )


def _row_to_payload(row: dict[str, Any], form_source: Optional[str] = None) -> dict[str, Any]:
    aliases = {
        "full_name": row.get("full_name"),
        "email_address": row.get("email_address"),
        "phone_number": row.get("phone_number"),
        "mobile": row.get("mobile"),
    }
    data: dict[str, Any] = {
        "version": str(row.get("version") or "1.0"),
        "provider": "import",
        "source": _clean(row.get("source")) or form_source or "import",
        "name": row.get("name") or aliases["full_name"],
        "email": row.get("email") or aliases["email_address"],
        "phone": row.get("phone") or aliases["phone_number"] or aliases["mobile"],
        "company_name": row.get("company_name") or row.get("company"),
        "estimated_value": row.get("estimated_value") or row.get("value") or "0",
        "external_lead_id": row.get("external_lead_id") or row.get("external_ref"),
        "utm_source": row.get("utm_source"),
        "utm_medium": row.get("utm_medium"),
        "utm_campaign": row.get("utm_campaign"),
        "campaign_ref": row.get("campaign_ref") or row.get("campaign_id"),
        "click_id": row.get("click_id") or row.get("gclid") or row.get("fbclid"),
        "landing_page": row.get("landing_page"),
        "notes": row.get("notes"),
        "whatsapp_opt_in": str(row.get("whatsapp_opt_in") or "").lower() in {"1", "true", "yes"},
        "consent_status": row.get("consent_status"),
        "consent_source": row.get("consent_source") or "import",
        "consent_proof_ref": row.get("consent_proof_ref"),
        "occurred_at": row.get("occurred_at") or row.get("created_at"),
    }
    return {key: value for key, value in data.items() if value is not None}


async def preview_import(
    db: AsyncSession,
    tenant_id: UUID,
    *,
    filename: Optional[str],
    rows: list[dict[str, Any]],
    idempotency_key: Optional[str],
    actor_id: Optional[UUID] = None,
) -> tuple[LeadImportBatch, list[dict[str, Any]]]:
    key = idempotency_key or f"import:{uuid4().hex}"
    existing = await db.scalar(
        select(LeadImportBatch).where(
            LeadImportBatch.tenant_id == tenant_id,
            LeadImportBatch.idempotency_key == key,
        )
    )
    if existing is not None:
        return existing, existing.preview or []
    preview_rows: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    valid_count = duplicate_count = invalid_count = 0
    for index, row in enumerate(rows, start=1):
        errors: list[str] = []
        normalized: dict[str, Any] = {}
        duplicate_lead_id: Optional[str] = None
        duplicate_contact_id: Optional[str] = None
        duplicate_entity: Optional[str] = None
        duplicate_reason: Optional[str] = None
        payload_data: Optional[dict[str, Any]] = None
        if not isinstance(row, dict):
            errors.append("Row must be an object")
        else:
            payload_data = _row_to_payload(row)
            try:
                payload = LeadIntakeRequest(**payload_data)
                normalized = _normalize_payload(payload)
            except (PydanticValidationError, ValidationError) as exc:
                errors.append(str(exc))
        status = "valid"
        if errors:
            status = "invalid"
            invalid_count += 1
        else:
            duplicate_key = normalized.get("dedupe_key") or normalized.get("external_ref")
            if duplicate_key and duplicate_key in seen:
                status = "duplicate"
                duplicate_reason = f"duplicate_of_row:{seen[duplicate_key]}"
                duplicate_count += 1
            else:
                duplicate_lead, duplicate_reason = await _find_duplicate_lead(
                    db, tenant_id, normalized
                )
                if duplicate_lead is not None:
                    status = "duplicate"
                    duplicate_lead_id = str(duplicate_lead.id)
                    duplicate_entity = "lead"
                    duplicate_count += 1
                else:
                    duplicate_contact, contact_reason = await find_matching_contact(
                        db,
                        tenant_id,
                        email=normalized.get("email"),
                        phone=normalized.get("phone"),
                    )
                    if duplicate_contact is not None:
                        status = "duplicate"
                        duplicate_contact_id = str(duplicate_contact.id)
                        duplicate_entity = "contact"
                        duplicate_reason = contact_reason
                        duplicate_count += 1
                    else:
                        valid_count += 1
            if duplicate_key and duplicate_key not in seen:
                seen[duplicate_key] = index
        preview_rows.append(
            {
                "row_number": index,
                "status": status,
                "normalized": normalized,
                "errors": errors,
                "duplicate_lead_id": duplicate_lead_id,
                "duplicate_contact_id": duplicate_contact_id,
                "duplicate_entity": duplicate_entity,
                "duplicate_reason": duplicate_reason,
                "payload": payload_data,
            }
        )
    batch = LeadImportBatch(
        tenant_id=tenant_id,
        created_by_id=actor_id,
        filename=filename,
        status="previewed",
        idempotency_key=key,
        row_count=len(rows),
        valid_count=valid_count,
        duplicate_count=duplicate_count,
        invalid_count=invalid_count,
        preview=preview_rows,
        errors=[
            {"row_number": row["row_number"], "errors": row["errors"]}
            for row in preview_rows
            if row["errors"]
        ],
    )
    db.add(batch)
    await db.commit()
    await db.refresh(batch)
    return batch, preview_rows


async def commit_import(
    db: AsyncSession,
    tenant_id: UUID,
    batch_id: UUID,
    *,
    actor_id: Optional[UUID] = None,
) -> LeadImportBatch:
    batch = await db.scalar(
        select(LeadImportBatch).where(
            LeadImportBatch.id == batch_id, LeadImportBatch.tenant_id == tenant_id
        )
    )
    if batch is None:
        from app.core.exceptions import NotFoundError

        raise NotFoundError("Import batch not found")
    if batch.status == "committed":
        return batch
    committed = 0
    for row in batch.preview or []:
        if row.get("status") not in {"valid", "duplicate"}:
            continue
        if row.get("duplicate_entity") == "contact" or row.get("duplicate_contact_id"):
            continue
        payload_data = row.get("payload") or {}
        try:
            payload = LeadIntakeRequest(**payload_data)
        except PydanticValidationError:
            continue
        await intake_lead(
            db,
            tenant_id,
            payload,
            actor_id=actor_id,
            idempotency_key=f"import:{batch.id}:{row.get('row_number')}",
            commit=False,
            extra_attributes={"import_batch_id": str(batch.id), "import_row": row.get("row_number")},
        )
        committed += 1
    batch.status = "committed"
    batch.committed_count = committed
    batch.committed_at = _now()
    await db.commit()
    await db.refresh(batch)
    return batch
