"""Marketing segment evaluation, templates, campaign execution and attribution."""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Optional
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.config import settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.modules.crm.models import Contact, Engagement, Lead, LeadTouchpoint
from app.modules.crm.service import capture_consent, current_consent, enqueue_outbox
from app.modules.identity.models import User
from app.modules.integrations.models import WhatsAppAccount
from app.modules.integrations.service import record_webhook_event, send_message
from app.modules.integrations.whatsapp_service import (
    build_template_components,
    compile_template_version,
    ensure_whatsapp_enabled,
    resolve_account as resolve_whatsapp_account,
    submit_template_to_meta,
    template_parameters_snapshot,
)
from app.modules.marketing.models import (
    Campaign,
    CampaignRecipient,
    CampaignSend,
    MarketingSuppression,
    MarketingTemplate,
    MarketingTemplateVersion,
    Segment,
)
from app.modules.sales.models import Customer

logger = logging.getLogger("hertex.marketing")


class ProviderDeliveryError(RuntimeError):
    def __init__(
        self,
        detail: str,
        *,
        retryable: bool = True,
        error_code: str | None = None,
        retry_after_seconds: int | None = None,
    ):
        super().__init__(detail)
        self.retryable = retryable
        self.error_code = error_code
        self.retry_after_seconds = retry_after_seconds

SUPPORTED_CHANNELS = {"email", "whatsapp", "sms"}
PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
LANGUAGE_RE = re.compile(r"^[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})?$")
ALLOWED_TEMPLATE_VARIABLES = {
    "name",
    "first_name",
    "last_name",
    "email",
    "phone",
    "company_name",
    "campaign_name",
    "unsubscribe_url",
    "code",
    "title",
}
SEGMENT_OPERATORS = {
    "eq",
    "ne",
    "in",
    "not_in",
    "gt",
    "gte",
    "lt",
    "lte",
    "contains",
    "not_contains",
    "starts_with",
    "ends_with",
    "is_null",
    "is_not_null",
    "between",
}
SEGMENT_TOP_LEVEL_KEYS = {"entity", "match", "conditions", "include_inactive", "channel", "purpose"}
SEGMENT_FIELDS: dict[str, dict[str, str]] = {
    "lead": {
        "name": "str",
        "company_name": "str",
        "email": "str",
        "phone": "str",
        "source": "str",
        "status": "str",
        "score": "int",
        "estimated_value": "decimal",
        "owner_id": "uuid",
        "territory_id": "uuid",
        "whatsapp_opt_in": "bool",
        "created_at": "datetime",
        "last_activity_at": "datetime",
        "utm_source": "str",
        "utm_medium": "str",
        "utm_campaign": "str",
        "external_ref": "str",
        "next_follow_up": "date",
    },
    "contact": {
        "first_name": "str",
        "last_name": "str",
        "email": "str",
        "phone": "str",
        "title": "str",
        "whatsapp_opt_in": "bool",
        "company_id": "uuid",
        "owner_id": "uuid",
        "linked_customer_id": "uuid",
        "created_at": "datetime",
        "dedupe_key": "str",
        "wa_id": "str",
    },
    "customer": {
        "code": "str",
        "name": "str",
        "email": "str",
        "phone": "str",
        "payment_terms": "str",
        "credit_limit": "decimal",
        "created_at": "datetime",
    },
}
DAY_NAMES = {
    "mon": 0,
    "monday": 0,
    "tue": 1,
    "tuesday": 1,
    "wed": 2,
    "wednesday": 2,
    "thu": 3,
    "thursday": 3,
    "fri": 4,
    "friday": 4,
    "sat": 5,
    "saturday": 5,
    "sun": 6,
    "sunday": 6,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def normalize_address(channel: str, address: Optional[str]) -> str:
    value = (address or "").strip()
    if not value:
        return ""
    if channel == "email":
        return value.lower()
    if channel in {"whatsapp", "sms"}:
        return re.sub(r"\D", "", value)
    return value.lower()


def _segment_model(entity: str) -> type[Any]:
    return {"lead": Lead, "contact": Contact, "customer": Customer}[entity]


def _date_or_datetime(value: Any, expected: str, field: str, errors: list[str]) -> Any:
    if expected == "date":
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        try:
            return date.fromisoformat(str(value)[:10])
        except (TypeError, ValueError):
            errors.append(f"{field} must be an ISO date")
            return None
    if isinstance(value, datetime):
        return _as_utc(value)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        errors.append(f"{field} must be an ISO datetime")
        return None
    return _as_utc(parsed)


def _coerce_segment_value(
    kind: str, value: Any, field: str, errors: list[str]
) -> Any:
    if kind == "str":
        if isinstance(value, (dict, list)):
            errors.append(f"{field} must be a string")
            return None
        text_value = str(value)
        if len(text_value) > 500:
            errors.append(f"{field} is too long")
            return None
        return text_value
    if kind == "int":
        if isinstance(value, bool):
            errors.append(f"{field} must be an integer")
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            errors.append(f"{field} must be an integer")
            return None
    if kind == "decimal":
        if isinstance(value, bool):
            errors.append(f"{field} must be a number")
            return None
        try:
            return Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            errors.append(f"{field} must be a number")
            return None
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
            return value.strip().lower() == "true"
        errors.append(f"{field} must be a boolean")
        return None
    if kind == "uuid":
        try:
            return UUID(str(value))
        except (ValueError, TypeError, AttributeError):
            errors.append(f"{field} must be a UUID")
            return None
    if kind in {"date", "datetime"}:
        parsed = _date_or_datetime(value, kind, field, errors)
        return parsed
    errors.append(f"{field} has an unsupported type")
    return None


def validate_segment_filters(filters: Any) -> dict[str, Any]:
    errors: list[str] = []
    if filters is None:
        filters = {}
    if not isinstance(filters, dict):
        raise ValidationError("Segment filters must be an object", extra=["filters must be an object"])
    entity = str(filters.get("entity") or "lead").strip().lower()
    if entity not in SEGMENT_FIELDS:
        errors.append(f"entity must be one of {', '.join(sorted(SEGMENT_FIELDS))}")
    match = str(filters.get("match") or "all").strip().lower()
    if match not in {"all", "any"}:
        errors.append("match must be 'all' or 'any'")
    raw_conditions = filters.get("conditions")
    if raw_conditions is None:
        raw_conditions = [
            {"field": key, "operator": "eq", "value": value}
            for key, value in filters.items()
            if key not in SEGMENT_TOP_LEVEL_KEYS
        ]
    elif isinstance(raw_conditions, dict):
        raw_conditions = [
            {"field": key, "operator": "eq", "value": value}
            for key, value in raw_conditions.items()
        ]
    if not isinstance(raw_conditions, list):
        errors.append("conditions must be a list")
        raw_conditions = []
    if len(raw_conditions) > 50:
        errors.append("conditions cannot contain more than 50 entries")
    conditions: list[dict[str, Any]] = []
    fields = SEGMENT_FIELDS.get(entity)
    for index, raw in enumerate(raw_conditions[:50]):
        if not isinstance(raw, dict):
            errors.append(f"conditions[{index}] must be an object")
            continue
        unknown = set(raw) - {"field", "operator", "value"}
        if unknown:
            errors.append(f"conditions[{index}] has unsupported keys: {', '.join(sorted(unknown))}")
            continue
        field = str(raw.get("field") or "")
        operator = str(raw.get("operator") or "eq").strip().lower()
        if fields is None or field not in fields:
            errors.append(f"conditions[{index}].field '{field}' is not allowed")
            continue
        if operator not in SEGMENT_OPERATORS:
            errors.append(f"conditions[{index}].operator '{operator}' is not allowed")
            continue
        kind = fields[field]
        value = raw.get("value")
        if operator in {"is_null", "is_not_null"}:
            conditions.append({"field": field, "operator": operator, "value": None})
            continue
        if operator in {"in", "not_in"}:
            if not isinstance(value, list) or not value or len(value) > 100:
                errors.append(f"conditions[{index}].value must be a non-empty list")
                continue
            coerced_list = []
            for item in value:
                coerced = _coerce_segment_value(kind, item, f"conditions[{index}].value", errors)
                if coerced is not None:
                    coerced_list.append(coerced)
            conditions.append({"field": field, "operator": operator, "value": coerced_list})
            continue
        if operator == "between":
            if not isinstance(value, (list, tuple)) or len(value) != 2:
                errors.append(f"conditions[{index}].value must contain two bounds")
                continue
            low = _coerce_segment_value(kind, value[0], f"conditions[{index}].value", errors)
            high = _coerce_segment_value(kind, value[1], f"conditions[{index}].value", errors)
            conditions.append({"field": field, "operator": operator, "value": [low, high]})
            continue
        if operator in {"contains", "not_contains", "starts_with", "ends_with"} and kind != "str":
            errors.append(f"operator '{operator}' is only allowed on string fields")
            continue
        coerced = _coerce_segment_value(kind, value, f"conditions[{index}].value", errors)
        conditions.append({"field": field, "operator": operator, "value": coerced})
    channel = filters.get("channel")
    if channel is not None:
        channel = str(channel).strip().lower()
        if channel not in SUPPORTED_CHANNELS:
            errors.append(f"channel must be one of {', '.join(sorted(SUPPORTED_CHANNELS))}")
    purpose = filters.get("purpose")
    if purpose is not None:
        purpose = str(purpose).strip().lower()
    if errors:
        raise ValidationError("Invalid segment filters", extra=errors)
    return {
        "entity": entity,
        "match": match,
        "conditions": conditions,
        "include_inactive": bool(filters.get("include_inactive", False)),
        "channel": channel,
        "purpose": purpose or "marketing",
    }


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _condition_clause(model: type[Any], condition: dict[str, Any]) -> Any:
    column = getattr(model, condition["field"])
    operator = condition["operator"]
    value = condition["value"]
    if operator == "eq":
        return column == value
    if operator == "ne":
        return column != value
    if operator == "in":
        return column.in_(value)
    if operator == "not_in":
        return column.not_in(value)
    if operator == "gt":
        return column > value
    if operator == "gte":
        return column >= value
    if operator == "lt":
        return column < value
    if operator == "lte":
        return column <= value
    if operator == "contains":
        return column.ilike(f"%{_escape_like(str(value))}%", escape="\\")
    if operator == "not_contains":
        return ~column.ilike(f"%{_escape_like(str(value))}%", escape="\\")
    if operator == "starts_with":
        return column.ilike(f"{_escape_like(str(value))}%", escape="\\")
    if operator == "ends_with":
        return column.ilike(f"%{_escape_like(str(value))}", escape="\\")
    if operator == "is_null":
        return column.is_(None)
    if operator == "is_not_null":
        return column.is_not(None)
    if operator == "between":
        return column.between(value[0], value[1])
    raise ValidationError(f"Unsupported segment operator: {operator}")


async def _segment_rows(
    db: AsyncSession, tenant_id: UUID, normalized: dict[str, Any]
) -> list[Any]:
    model = _segment_model(normalized["entity"])
    stmt = select(model).where(model.tenant_id == tenant_id)
    if not normalized.get("include_inactive"):
        stmt = stmt.where(model.is_active.is_(True))
    clauses = [
        _condition_clause(model, condition) for condition in normalized["conditions"]
    ]
    if clauses:
        stmt = stmt.where(or_(*clauses) if normalized["match"] == "any" else and_(*clauses))
    stmt = stmt.order_by(model.created_at.asc())
    return list((await db.scalars(stmt)).all())


def _subject_details(recipient_type: str, row: Any) -> dict[str, Any]:
    if recipient_type == "contact":
        first_name = getattr(row, "first_name", "") or ""
        last_name = getattr(row, "last_name", "") or ""
        name = f"{first_name} {last_name}".strip()
        email = getattr(row, "email", None)
        phone = getattr(row, "phone", None)
        company_name = None
        code = None
        title = getattr(row, "title", None)
    elif recipient_type == "customer":
        name = getattr(row, "name", "") or ""
        first_name, _, last_name = name.partition(" ")
        email = getattr(row, "email", None)
        phone = getattr(row, "phone", None)
        company_name = name
        code = getattr(row, "code", None)
        title = None
    else:
        name = getattr(row, "name", "") or ""
        first_name, _, last_name = name.partition(" ")
        email = getattr(row, "email", None)
        phone = getattr(row, "phone", None)
        company_name = getattr(row, "company_name", None)
        code = getattr(row, "external_ref", None)
        title = None
    return {
        "name": name,
        "first_name": first_name or name,
        "last_name": last_name,
        "email": email,
        "phone": phone,
        "company_name": company_name,
        "code": code,
        "title": title,
    }


def _address_for_channel(details: dict[str, Any], channel: str) -> Optional[str]:
    value = details.get("email") if channel == "email" else details.get("phone")
    normalized = normalize_address(channel, value)
    return normalized or None


def _parse_time_bound(value: Any, label: str, errors: list[str]) -> Optional[time]:
    if value is None:
        return None
    try:
        return datetime.strptime(str(value), "%H:%M").time()
    except ValueError:
        errors.append(f"{label} must be HH:MM")
        return None


def validate_window_config(name: str, config: Any) -> None:
    if not config:
        return
    if not isinstance(config, dict):
        raise ValidationError(f"Invalid {name}", extra=[f"{name} must be an object"])
    errors: list[str] = []
    start = _parse_time_bound(config.get("start"), f"{name}.start", errors)
    end = _parse_time_bound(config.get("end"), f"{name}.end", errors)
    if start is None or end is None:
        errors.append(f"{name} requires start and end")
    elif start == end:
        errors.append(f"{name}.start and {name}.end must differ")
    tz_name = config.get("timezone")
    if tz_name:
        try:
            ZoneInfo(str(tz_name))
        except (ZoneInfoNotFoundError, ValueError):
            errors.append(f"{name}.timezone is invalid")
    if name == "channel_window" and "days" in config:
        days = config.get("days")
        if not isinstance(days, list) or not days:
            errors.append(f"{name}.days must be a non-empty list")
        else:
            for day in days:
                if isinstance(day, bool):
                    errors.append(f"{name}.days entries must be weekday numbers or names")
                elif isinstance(day, int):
                    if day < 0 or day > 6:
                        errors.append(f"{name}.days entries must be between 0 and 6")
                elif not isinstance(day, str) or day.strip().lower() not in DAY_NAMES:
                    errors.append(f"{name}.days entries must be weekday numbers or names")
    if errors:
        raise ValidationError(f"Invalid {name}", extra=errors)


def _window_timezone(config: dict[str, Any]) -> timezone | ZoneInfo:
    tz_name = str(config.get("timezone") or "UTC")
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def _quiet_until(config: dict[str, Any], now: datetime) -> Optional[datetime]:
    if not config:
        return None
    try:
        start = datetime.strptime(str(config.get("start")), "%H:%M").time()
        end = datetime.strptime(str(config.get("end")), "%H:%M").time()
    except (TypeError, ValueError):
        return None
    if start == end:
        return None
    tz = _window_timezone(config)
    local_now = _as_utc(now).astimezone(tz)
    start_minutes = start.hour * 60 + start.minute
    end_minutes = end.hour * 60 + end.minute
    current_minutes = local_now.hour * 60 + local_now.minute
    if start_minutes < end_minutes:
        quiet = start_minutes <= current_minutes < end_minutes
        resume_local = local_now.replace(
            hour=end.hour, minute=end.minute, second=0, microsecond=0
        )
    else:
        quiet = current_minutes >= start_minutes or current_minutes < end_minutes
        resume_local = local_now.replace(
            hour=end.hour, minute=end.minute, second=0, microsecond=0
        )
        if current_minutes >= start_minutes:
            resume_local += timedelta(days=1)
    if not quiet:
        return None
    return _as_utc(resume_local)


def _allowed_days(config: dict[str, Any]) -> set[int]:
    raw = config.get("days")
    if raw is None:
        return set(range(7))
    allowed: set[int] = set()
    for item in raw:
        if isinstance(item, int) and not isinstance(item, bool):
            allowed.add(item)
        elif isinstance(item, str) and item.strip().lower() in DAY_NAMES:
            allowed.add(DAY_NAMES[item.strip().lower()])
    return allowed or set(range(7))


def _channel_window_until(config: dict[str, Any], now: datetime) -> Optional[datetime]:
    if not config:
        return None
    try:
        start = datetime.strptime(str(config.get("start")), "%H:%M").time()
        end = datetime.strptime(str(config.get("end")), "%H:%M").time()
    except (TypeError, ValueError):
        return None
    if start == end:
        return None
    tz = _window_timezone(config)
    allowed = _allowed_days(config)
    local_now = _as_utc(now).astimezone(tz)
    for offset in range(0, 8):
        candidate_date = local_now.date() + timedelta(days=offset)
        if candidate_date.weekday() not in allowed:
            continue
        start_local = datetime.combine(candidate_date, start, tzinfo=tz)
        end_local = datetime.combine(candidate_date, end, tzinfo=tz)
        if end_local <= start_local:
            end_local += timedelta(days=1)
        if start_local <= local_now < end_local:
            return None
        if start_local > local_now:
            return _as_utc(start_local)
    return _as_utc(local_now + timedelta(days=1))


async def _load_subject(
    db: AsyncSession, tenant_id: UUID, recipient_type: str, recipient_id: UUID
) -> Any:
    if recipient_type not in {"lead", "contact", "customer"}:
        return None
    model = _segment_model(recipient_type)
    return await db.scalar(
        select(model).where(
            model.id == recipient_id,
            model.tenant_id == tenant_id,
            model.is_active.is_(True),
        )
    )


async def evaluate_recipient(
    db: AsyncSession,
    tenant_id: UUID,
    recipient_type: str,
    recipient_id: UUID,
    channel: str,
    *,
    now: Optional[datetime] = None,
    quiet_hours: Optional[dict[str, Any]] = None,
    channel_window: Optional[dict[str, Any]] = None,
    purpose: str = "marketing",
) -> dict[str, Any]:
    now = _as_utc(now or _now())
    subject = await _load_subject(db, tenant_id, recipient_type, recipient_id)
    checks: list[dict[str, Any]] = []
    if subject is None:
        checks.append({"check": "recipient", "passed": False, "detail": "recipient not found"})
        return {
            "recipient_type": recipient_type,
            "recipient_id": recipient_id,
            "name": "",
            "email": None,
            "phone": None,
            "address": None,
            "eligible": False,
            "reason": "no_recipient",
            "checks": checks,
            "consent_status": None,
        }
    details = _subject_details(recipient_type, subject)
    address = _address_for_channel(details, channel)
    if not address:
        checks.append(
            {
                "check": "address",
                "passed": False,
                "detail": f"missing {channel} address",
            }
        )
        return {
            "recipient_type": recipient_type,
            "recipient_id": recipient_id,
            "name": details["name"],
            "email": details["email"],
            "phone": details["phone"],
            "address": None,
            "eligible": False,
            "reason": "no_address",
            "checks": checks,
            "consent_status": None,
        }
    checks.append({"check": "address", "passed": True, "detail": address})
    suppression = await db.scalar(
        select(MarketingSuppression).where(
            MarketingSuppression.tenant_id == tenant_id,
            MarketingSuppression.channel == channel,
            MarketingSuppression.address == address,
            MarketingSuppression.is_active.is_(True),
        )
    )
    if suppression is not None:
        checks.append(
            {
                "check": "suppression",
                "passed": False,
                "detail": f"suppressed: {suppression.reason}",
            }
        )
        return {
            "recipient_type": recipient_type,
            "recipient_id": recipient_id,
            "name": details["name"],
            "email": details["email"],
            "phone": details["phone"],
            "address": address,
            "eligible": False,
            "reason": "suppressed",
            "checks": checks,
            "consent_status": None,
        }
    checks.append({"check": "suppression", "passed": True, "detail": "not suppressed"})
    consent_status: Optional[str] = None
    if recipient_type in {"lead", "contact"}:
        record = await current_consent(
            db, tenant_id, recipient_type, recipient_id, channel, purpose=purpose
        )
        consent_status = record.status if record is not None else None
    if purpose == "marketing":
        if consent_status in {"opted_out", "revoked"}:
            checks.append(
                {
                    "check": "consent",
                    "passed": False,
                    "detail": f"consent status is {consent_status}",
                }
            )
            return {
                "recipient_type": recipient_type,
                "recipient_id": recipient_id,
                "name": details["name"],
                "email": details["email"],
                "phone": details["phone"],
                "address": address,
                "eligible": False,
                "reason": "opted_out",
                "checks": checks,
                "consent_status": consent_status,
            }
        if consent_status != "opted_in":
            checks.append(
                {
                    "check": "consent",
                    "passed": False,
                    "detail": "marketing consent is required",
                }
            )
            return {
                "recipient_type": recipient_type,
                "recipient_id": recipient_id,
                "name": details["name"],
                "email": details["email"],
                "phone": details["phone"],
                "address": address,
                "eligible": False,
                "reason": "consent_required",
                "checks": checks,
                "consent_status": consent_status,
            }
        checks.append({"check": "consent", "passed": True, "detail": "marketing opted in"})
    else:
        checks.append({"check": "consent", "passed": True, "detail": "not required"})
    quiet_until = _quiet_until(quiet_hours or {}, now)
    if quiet_until is not None:
        checks.append(
            {
                "check": "quiet_hours",
                "passed": False,
                "detail": f"deferred until {quiet_until.isoformat()}",
                "next_allowed_at": quiet_until.isoformat(),
            }
        )
        return {
            "recipient_type": recipient_type,
            "recipient_id": recipient_id,
            "name": details["name"],
            "email": details["email"],
            "phone": details["phone"],
            "address": address,
            "eligible": False,
            "reason": "quiet_hours",
            "checks": checks,
            "consent_status": consent_status,
            "next_allowed_at": quiet_until,
        }
    checks.append({"check": "quiet_hours", "passed": True, "detail": "outside quiet hours"})
    window_until = _channel_window_until(channel_window or {}, now)
    if window_until is not None:
        checks.append(
            {
                "check": "channel_window",
                "passed": False,
                "detail": f"deferred until {window_until.isoformat()}",
                "next_allowed_at": window_until.isoformat(),
            }
        )
        return {
            "recipient_type": recipient_type,
            "recipient_id": recipient_id,
            "name": details["name"],
            "email": details["email"],
            "phone": details["phone"],
            "address": address,
            "eligible": False,
            "reason": "channel_window",
            "checks": checks,
            "consent_status": consent_status,
            "next_allowed_at": window_until,
        }
    checks.append({"check": "channel_window", "passed": True, "detail": "inside channel window"})
    return {
        "recipient_type": recipient_type,
        "recipient_id": recipient_id,
        "name": details["name"],
        "email": details["email"],
        "phone": details["phone"],
        "address": address,
        "eligible": True,
        "reason": "eligible",
        "checks": checks,
        "consent_status": consent_status,
        "details": details,
    }


async def preview_segment(
    db: AsyncSession,
    tenant_id: UUID,
    segment: Segment,
    *,
    channel: Optional[str] = None,
    now: Optional[datetime] = None,
    limit: int = 50,
    quiet_hours: Optional[dict[str, Any]] = None,
    channel_window: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    normalized = validate_segment_filters(segment.filters or {})
    resolved_channel = (channel or normalized.get("channel") or "email").strip().lower()
    if resolved_channel not in SUPPORTED_CHANNELS:
        raise ValidationError(
            "Invalid channel",
            extra=[f"channel must be one of {', '.join(sorted(SUPPORTED_CHANNELS))}"],
        )
    rows = await _segment_rows(db, tenant_id, normalized)
    items: list[dict[str, Any]] = []
    excluded: dict[str, int] = {}
    eligible_count = 0
    for row in rows:
        evaluation = await evaluate_recipient(
            db,
            tenant_id,
            normalized["entity"],
            row.id,
            resolved_channel,
            now=now,
            quiet_hours=quiet_hours,
            channel_window=channel_window,
            purpose=normalized["purpose"],
        )
        if evaluation["eligible"]:
            eligible_count += 1
        else:
            reason = evaluation["reason"]
            excluded[reason] = excluded.get(reason, 0) + 1
        if len(items) < max(1, min(limit, 200)):
            items.append(
                {
                    "recipient_type": evaluation["recipient_type"],
                    "recipient_id": evaluation["recipient_id"],
                    "name": evaluation["name"],
                    "email": evaluation["email"],
                    "phone": evaluation["phone"],
                    "address": evaluation["address"],
                    "eligible": evaluation["eligible"],
                    "reason": evaluation["reason"],
                    "checks": evaluation["checks"],
                }
            )
    return {
        "segment_id": segment.id,
        "segment_version": segment.version or 1,
        "entity": normalized["entity"],
        "channel": resolved_channel,
        "total": len(rows),
        "eligible": eligible_count,
        "excluded": excluded,
        "items": items,
    }


async def preview_campaign(
    db: AsyncSession, user: User, campaign_id: UUID, *, now: Optional[datetime] = None
) -> dict[str, Any]:
    campaign = await get_campaign_scoped(db, user, campaign_id)
    if campaign.segment_id is None:
        raise ValidationError("Campaign requires a segment before preview")
    segment = await get_segment_scoped(db, user, campaign.segment_id)
    version, errors = await resolve_campaign_template_version(db, campaign, require_approved=False)
    preview = await preview_segment(
        db,
        campaign.tenant_id,
        segment,
        channel=campaign.channel,
        now=now,
        quiet_hours=campaign.quiet_hours or {},
        channel_window=campaign.channel_window or {},
    )
    campaign.segment_version = segment.version or 1
    campaign.segment_snapshot = {
        "segment_id": str(segment.id),
        "version": segment.version or 1,
        "filters": segment.filters or {},
    }
    if version is not None:
        campaign.template_id = version.template_id
        campaign.template_version_id = version.id
        campaign.template_snapshot = {
            "template_id": str(version.template_id),
            "template_version_id": str(version.id),
            "version": version.version,
            "language": version.language,
            "subject": version.subject,
            "body": version.body,
            "provider_template_name": version.provider_template_name,
        }
    return {
        "campaign_id": campaign.id,
        "channel": campaign.channel,
        "segment_version": preview["segment_version"],
        "template_version_id": version.id if version is not None else None,
        "template_valid": not errors,
        "template_errors": errors,
        "total": preview["total"],
        "eligible": preview["eligible"],
        "excluded": preview["excluded"],
        "items": preview["items"],
    }


def _extract_template_variables(subject: Optional[str], body: str) -> list[str]:
    errors: list[str] = []
    variables: set[str] = set()
    for label, text in (("subject", subject or ""), ("body", body or "")):
        if "{{" in text or "}}" in text:
            leftover = PLACEHOLDER_RE.sub("", text)
            if "{{" in leftover or "}}" in leftover:
                errors.append(f"{label} contains malformed placeholders")
        for match in PLACEHOLDER_RE.finditer(text):
            variable = match.group(1)
            if variable not in ALLOWED_TEMPLATE_VARIABLES:
                errors.append(f"{label} uses unsupported variable '{variable}'")
            else:
                variables.add(variable)
    if errors:
        raise ValidationError("Invalid template content", extra=errors)
    return sorted(variables)


def _validate_template_content(
    channel: str, language: str, subject: Optional[str], body: str
) -> list[str]:
    errors: list[str] = []
    channel = (channel or "").strip().lower()
    if channel not in SUPPORTED_CHANNELS:
        errors.append(f"channel must be one of {', '.join(sorted(SUPPORTED_CHANNELS))}")
    if not language or not LANGUAGE_RE.fullmatch(language):
        errors.append("language must be a valid language code")
    body_text = (body or "").strip()
    if not body_text:
        errors.append("body is required")
    if len(body_text) > 50000:
        errors.append("body is too long")
    if channel == "email" and not (subject or "").strip():
        errors.append("email templates require a subject")
    if len(subject or "") > 300:
        errors.append("subject is too long")
    return errors


def render_template_text(text: Optional[str], variables: dict[str, Any]) -> str:
    def replace(match: re.Match[str]) -> str:
        value = variables.get(match.group(1), "")
        return "" if value is None else str(value)

    return PLACEHOLDER_RE.sub(replace, text or "")


def render_preview(text: Optional[str], variables: dict[str, Any]) -> str:
    return render_template_text(text, variables)


async def get_template_scoped(
    db: AsyncSession, user: User, template_id: UUID
) -> MarketingTemplate:
    stmt = select(MarketingTemplate).where(MarketingTemplate.id == template_id)
    if not user.is_superuser and user.tenant_id:
        stmt = stmt.where(MarketingTemplate.tenant_id == user.tenant_id)
    template = await db.scalar(stmt)
    if template is None:
        raise NotFoundError("Template not found")
    return template


async def get_template_version_scoped(
    db: AsyncSession, user: User, template_id: UUID, version_id: UUID
) -> MarketingTemplateVersion:
    template = await get_template_scoped(db, user, template_id)
    version = await db.scalar(
        select(MarketingTemplateVersion).where(
            MarketingTemplateVersion.id == version_id,
            MarketingTemplateVersion.template_id == template.id,
            MarketingTemplateVersion.tenant_id == template.tenant_id,
        )
    )
    if version is None:
        raise NotFoundError("Template version not found")
    return version


async def create_template(
    db: AsyncSession, user: User, payload: Any
) -> tuple[MarketingTemplate, MarketingTemplateVersion]:
    if user.tenant_id is None:
        raise ForbiddenError("Tenant context required")
    channel = payload.channel.strip().lower()
    language = payload.language.strip()
    errors = _validate_template_content(channel, language, payload.subject, payload.body)
    if errors:
        raise ValidationError("Invalid template content", extra=errors)
    variables = _extract_template_variables(payload.subject, payload.body)
    template = MarketingTemplate(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        name=payload.name.strip(),
        channel=channel,
        language=language,
        description=payload.description,
        status="draft",
        current_version=1,
    )
    db.add(template)
    await db.flush()
    version = MarketingTemplateVersion(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        template_id=template.id,
        version=1,
        language=language,
        subject=payload.subject,
        body=payload.body,
        variables=variables,
        status="draft",
        provider_status="pending",
        provider_template_name=payload.provider_template_name,
        provider_category=(getattr(payload, "provider_category", None) or "marketing").lower(),
        provider_components=getattr(payload, "provider_components", None) or [],
        parameter_mapping=getattr(payload, "parameter_mapping", None) or {},
    )
    if channel == "whatsapp":
        version.provider_components, version.parameter_mapping = compile_template_version(
            template, version
        )
    db.add(version)
    await db.flush()
    return template, version


async def create_template_version(
    db: AsyncSession, user: User, template_id: UUID, payload: Any
) -> MarketingTemplateVersion:
    template = await get_template_scoped(db, user, template_id)
    language = (payload.language or template.language or "en").strip()
    subject = payload.subject if payload.subject is not None else None
    errors = _validate_template_content(template.channel, language, subject, payload.body)
    if errors:
        raise ValidationError("Invalid template content", extra=errors)
    variables = _extract_template_variables(subject, payload.body)
    version_number = (template.current_version or 1) + 1
    version = MarketingTemplateVersion(
        tenant_id=template.tenant_id,
        created_by_id=user.id,
        template_id=template.id,
        version=version_number,
        language=language,
        subject=subject,
        body=payload.body,
        variables=variables,
        status="draft",
        provider_status="pending",
        provider_template_name=payload.provider_template_name,
        provider_category=(getattr(payload, "provider_category", None) or "marketing"),
        provider_components=getattr(payload, "provider_components", None) or [],
        parameter_mapping=getattr(payload, "parameter_mapping", None) or {},
    )
    if template.channel == "whatsapp":
        version.provider_components, version.parameter_mapping = compile_template_version(
            template, version
        )
    template.current_version = version_number
    template.status = "draft"
    db.add(version)
    await db.flush()
    return version


async def submit_template_version(
    db: AsyncSession, user: User, template_id: UUID, version_id: UUID
) -> MarketingTemplateVersion:
    version = await get_template_version_scoped(db, user, template_id, version_id)
    if version.status not in {"draft", "rejected"}:
        raise ConflictError("Only draft or rejected template versions can be submitted")
    template = await db.get(MarketingTemplate, version.template_id)
    if template is None:
        raise NotFoundError("Template not found")
    version.status = "pending_approval"
    version.provider_status = "pending"
    version.submitted_at = _now()
    version.rejected_at = None
    template.status = "pending_approval"
    if template.channel == "whatsapp":
        try:
            result = await submit_template_to_meta(db, template, version)
        except RuntimeError as exc:
            raise ValidationError(f"Meta rejected the template submission: {exc}") from exc
        version.provider_status = result.get("status", "pending")
        if version.provider_status == "approved":
            template.status = "approved"
        elif version.provider_status == "rejected":
            version.status = "rejected"
            template.status = "rejected"
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="submit",
        module="marketing",
        entity="MarketingTemplateVersion",
        entity_id=version.id,
        changes={
            "template_id": str(template.id),
            "channel": template.channel,
            "provider_status": version.provider_status,
        },
    )
    return version


async def approve_template_version(
    db: AsyncSession, user: User, template_id: UUID, version_id: UUID, payload: Any
) -> MarketingTemplateVersion:
    version = await get_template_version_scoped(db, user, template_id, version_id)
    if version.status == "rejected":
        raise ConflictError("Rejected template versions cannot be approved")
    provider_status = (payload.provider_status or "approved").strip().lower()
    if provider_status not in {"approved", "not_required"}:
        raise ValidationError("provider_status must be approved or not_required")
    template = await get_template_scoped(db, user, template_id)
    if (
        template.channel == "whatsapp"
        and settings.WHATSAPP_TEMPLATE_APPROVAL_REQUIRED
        and version.provider_status != "approved"
    ):
        raise ValidationError(
            "WhatsApp template must be approved by Meta before local approval"
        )
    if template.channel == "whatsapp" and provider_status != "approved":
        raise ValidationError("WhatsApp templates require provider_status approved")
    version.status = "approved"
    version.provider_status = provider_status
    version.approval_note = payload.note
    version.approved_by_id = user.id
    version.approved_at = _now()
    if payload.provider_template_name:
        version.provider_template_name = payload.provider_template_name
    template.approved_version = max(template.approved_version or 0, version.version)
    template.status = "approved"
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="approve",
        module="marketing",
        entity="MarketingTemplateVersion",
        entity_id=version.id,
        changes={"template_id": str(template.id), "provider_status": provider_status},
    )
    return version


async def reject_template_version(
    db: AsyncSession, user: User, template_id: UUID, version_id: UUID, payload: Any
) -> MarketingTemplateVersion:
    version = await get_template_version_scoped(db, user, template_id, version_id)
    version.status = "rejected"
    version.provider_status = "rejected"
    version.approval_note = payload.reason
    version.rejected_at = _now()
    template = await get_template_scoped(db, user, template_id)
    template.status = "rejected"
    await db.flush()
    return version


def _template_version_errors(
    template: MarketingTemplate, version: MarketingTemplateVersion
) -> list[str]:
    errors: list[str] = []
    if version.status != "approved":
        errors.append("template version must be approved before launch")
    if template.channel == "whatsapp":
        if version.provider_status != "approved":
            errors.append("Meta template approval is required before launch")
        if not version.provider_template_name:
            errors.append("Meta template name is required before launch")
        components = version.provider_components or []
        body_component = next(
            (comp for comp in components if isinstance(comp, dict) and comp.get("type") == "body"),
            None,
        )
        body_text = str((body_component or {}).get("text") or "")
        placeholders = [int(match.group(1)) for match in re.finditer(r"\{\{\s*(\d+)\s*\}\}", body_text)]
        mapping_body = list((version.parameter_mapping or {}).get("body") or [])
        if placeholders:
            if not mapping_body:
                errors.append("template parameter mapping is required before launch")
            elif len(mapping_body) != len(placeholders):
                errors.append(
                    f"template parameter mapping must contain {len(placeholders)} body variables"
                )
            invalid = [name for name in mapping_body if name not in ALLOWED_TEMPLATE_VARIABLES]
            if invalid:
                errors.append(
                    "template parameter mapping uses unsupported variables: " + ", ".join(invalid)
                )
    elif version.provider_status not in {"approved", "not_required"}:
        errors.append("template provider approval is pending")
    return errors


async def resolve_campaign_template_version(
    db: AsyncSession, campaign: Campaign, *, require_approved: bool = True
) -> tuple[Optional[MarketingTemplateVersion], list[str]]:
    version: Optional[MarketingTemplateVersion] = None
    template: Optional[MarketingTemplate] = None
    errors: list[str] = []
    if campaign.template_version_id is not None:
        version = await db.scalar(
            select(MarketingTemplateVersion).where(
                MarketingTemplateVersion.id == campaign.template_version_id,
                MarketingTemplateVersion.tenant_id == campaign.tenant_id,
            )
        )
        if version is None:
            errors.append("template version not found")
        else:
            template = await db.scalar(
                select(MarketingTemplate).where(
                    MarketingTemplate.id == version.template_id,
                    MarketingTemplate.tenant_id == campaign.tenant_id,
                )
            )
    elif campaign.template_id is not None:
        template = await db.scalar(
            select(MarketingTemplate).where(
                MarketingTemplate.id == campaign.template_id,
                MarketingTemplate.tenant_id == campaign.tenant_id,
            )
        )
        if template is not None and template.approved_version:
            version = await db.scalar(
                select(MarketingTemplateVersion).where(
                    MarketingTemplateVersion.template_id == template.id,
                    MarketingTemplateVersion.version == template.approved_version,
                    MarketingTemplateVersion.tenant_id == campaign.tenant_id,
                )
            )
    else:
        errors.append("campaign requires a template")
    if version is None and not errors:
        errors.append("campaign requires an approved template version")
    if version is not None and template is None:
        errors.append("template not found for version")
    if version is not None and template is not None:
        if template.channel != campaign.channel:
            errors.append(
                f"template channel '{template.channel}' does not match campaign channel '{campaign.channel}'"
            )
        errors.extend(_template_version_errors(template, version))
    return version, errors


def validate_campaign_data(data: dict[str, Any]) -> dict[str, Any]:
    if "channel" in data and data["channel"] is not None:
        channel = str(data["channel"]).strip().lower()
        if channel not in SUPPORTED_CHANNELS:
            raise ValidationError(
                "Invalid campaign channel",
                extra=[f"channel must be one of {', '.join(sorted(SUPPORTED_CHANNELS))}"],
            )
        data["channel"] = channel
    for name in ("quiet_hours", "channel_window"):
        if name in data and data[name] is not None:
            validate_window_config(name, data[name])
    return data


async def get_campaign_scoped(db: AsyncSession, user: User, campaign_id: UUID) -> Campaign:
    stmt = select(Campaign).where(Campaign.id == campaign_id)
    if not user.is_superuser and user.tenant_id:
        stmt = stmt.where(Campaign.tenant_id == user.tenant_id)
    campaign = await db.scalar(stmt)
    if campaign is None:
        raise NotFoundError("Campaign not found")
    return campaign


async def get_segment_scoped(db: AsyncSession, user: User, segment_id: UUID) -> Segment:
    stmt = select(Segment).where(Segment.id == segment_id)
    if not user.is_superuser and user.tenant_id:
        stmt = stmt.where(Segment.tenant_id == user.tenant_id)
    segment = await db.scalar(stmt)
    if segment is None:
        raise NotFoundError("Segment not found")
    return segment


async def _ensure_campaign_channel_enabled(db: AsyncSession, campaign: Campaign) -> None:
    if campaign.channel == "whatsapp":
        await ensure_whatsapp_enabled(db, campaign.tenant_id)


async def campaign_approve(db: AsyncSession, user: User, campaign_id: UUID) -> Campaign:
    campaign = await get_campaign_scoped(db, user, campaign_id)
    await _ensure_campaign_channel_enabled(db, campaign)
    if campaign.status not in {"draft", "rejected"}:
        raise ConflictError("Only draft campaigns can be approved")
    if campaign.segment_id is None:
        raise ValidationError("Campaign requires a segment before approval")
    segment = await get_segment_scoped(db, user, campaign.segment_id)
    validate_segment_filters(segment.filters or {})
    if campaign.segment_version is not None and campaign.segment_version != (segment.version or 1):
        raise ConflictError("Segment changed since preview; preview again before approval")
    version, errors = await resolve_campaign_template_version(db, campaign, require_approved=True)
    if version is None or errors:
        raise ValidationError("Invalid campaign template", extra=errors or ["template is invalid"])
    campaign.template_id = version.template_id
    campaign.template_version_id = version.id
    campaign.segment_version = campaign.segment_version or segment.version or 1
    campaign.segment_snapshot = {
        "segment_id": str(segment.id),
        "version": segment.version or 1,
        "filters": segment.filters or {},
    }
    campaign.template_snapshot = {
        "template_id": str(version.template_id),
        "template_version_id": str(version.id),
        "version": version.version,
        "language": version.language,
        "subject": version.subject,
        "body": version.body,
        "provider_template_name": version.provider_template_name,
        "provider_template_id": version.provider_template_id,
        "provider_category": version.provider_category,
        "provider_components": version.provider_components or [],
        "parameter_mapping": version.parameter_mapping or {},
    }
    if campaign.channel == "whatsapp":
        account = await resolve_whatsapp_account(
            db, campaign.tenant_id, campaign.whatsapp_account_id
        )
        if account is None:
            raise ValidationError(
                "Connect a WhatsApp Business account before approving WhatsApp campaigns"
            )
        if not account.connected:
            raise ValidationError("The selected WhatsApp account is not connected")
        campaign.whatsapp_account_id = account.id
        campaign.template_snapshot = {
            **campaign.template_snapshot,
            "whatsapp_account_id": str(account.id),
            "phone_number_id": account.phone_number_id,
            "waba_id": account.waba_id,
        }
    campaign.status = "approved"
    campaign.approved_by_id = user.id
    campaign.approved_at = _now()
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="approve",
        module="marketing",
        entity="Campaign",
        entity_id=campaign.id,
        changes={
            "channel": campaign.channel,
            "whatsapp_account_id": str(campaign.whatsapp_account_id) if campaign.whatsapp_account_id else None,
            "template_version_id": str(campaign.template_version_id) if campaign.template_version_id else None,
        },
    )
    return campaign


def _recipient_variables(
    campaign: Campaign, evaluation: dict[str, Any], unsubscribe_token: str
) -> dict[str, Any]:
    details = evaluation.get("details") or {
        "name": evaluation.get("name") or "",
        "first_name": evaluation.get("name") or "",
        "last_name": "",
        "email": evaluation.get("email"),
        "phone": evaluation.get("phone"),
        "company_name": None,
        "code": None,
        "title": None,
    }
    return {
        **details,
        "campaign_name": campaign.name,
        "unsubscribe_url": f"/api/v1/marketing/unsubscribe/{unsubscribe_token}",
    }


async def campaign_launch(
    db: AsyncSession, user: User, campaign_id: UUID, *, now: Optional[datetime] = None
) -> dict[str, Any]:
    now = _as_utc(now or _now())
    campaign = await get_campaign_scoped(db, user, campaign_id)
    await _ensure_campaign_channel_enabled(db, campaign)
    if campaign.status != "approved":
        raise ConflictError("Campaign must be approved before launch")
    if campaign.segment_id is None:
        raise ValidationError("Campaign requires a segment before launch")
    if campaign.template_version_id is None:
        raise ValidationError("Campaign requires an approved template version before launch")
    segment = await get_segment_scoped(db, user, campaign.segment_id)
    if campaign.segment_version is not None and campaign.segment_version != (segment.version or 1):
        raise ConflictError("Segment changed since preview; preview again before launch")
    version, errors = await resolve_campaign_template_version(db, campaign, require_approved=True)
    if version is None or errors:
        raise ValidationError("Invalid campaign template", extra=errors or ["template is invalid"])
    if (
        campaign.template_snapshot
        and version.version != campaign.template_snapshot.get("version")
    ):
        raise ConflictError("Campaign template version changed; approve again before launch")
    snapshot = campaign.segment_snapshot or {}
    if snapshot.get("filters") and snapshot.get("segment_id") == str(segment.id):
        filters = snapshot["filters"]
    else:
        filters = segment.filters or {}
    normalized = validate_segment_filters(filters)
    rows = await _segment_rows(db, campaign.tenant_id, normalized)
    existing = {
        row.idempotency_key
        for row in (
            await db.scalars(
                select(CampaignRecipient).where(
                    CampaignRecipient.tenant_id == campaign.tenant_id,
                    CampaignRecipient.campaign_id == campaign.id,
                )
            )
        ).all()
    }
    account = None
    if campaign.channel == "whatsapp":
        account = await resolve_whatsapp_account(
            db, campaign.tenant_id, campaign.whatsapp_account_id
        )
        if account is None:
            raise ValidationError("WhatsApp account is required for WhatsApp campaigns")
    if (
        campaign.template_snapshot
        and version.version != campaign.template_snapshot.get("version")
    ):
        raise ConflictError("Campaign template version changed; approve again before launch")
    send = CampaignSend(
        tenant_id=campaign.tenant_id,
        created_by_id=user.id,
        campaign_id=campaign.id,
        segment_id=segment.id,
        template_version_id=version.id,
        whatsapp_account_id=account.id if account else None,
        provider_phone_number_id=account.phone_number_id if account else None,
        template_language=version.language,
        channel=campaign.channel,
        status="running",
        scheduled_at=now,
        started_at=now,
    )
    db.add(send)
    await db.flush()
    counts = {"queued": 0, "skipped": 0, "suppressed": 0, "opted_out": 0, "deferred": 0}
    total = 0
    for row in rows:
        evaluation = await evaluate_recipient(
            db,
            campaign.tenant_id,
            normalized["entity"],
            row.id,
            campaign.channel,
            now=now,
            quiet_hours=campaign.quiet_hours or {},
            channel_window=campaign.channel_window or {},
            purpose=normalized["purpose"],
        )
        idempotency_key = f"{normalized['entity']}:{row.id}"[:255]
        if idempotency_key in existing:
            continue
        existing.add(idempotency_key)
        token = secrets.token_urlsafe(32)
        variables = _recipient_variables(campaign, evaluation, token)
        address = evaluation.get("address") or ""
        reason = evaluation["reason"]
        if evaluation["eligible"]:
            status = "queued"
            next_attempt_at = None
            counts["queued"] += 1
        elif reason in {"quiet_hours", "channel_window"}:
            status = "deferred"
            next_attempt_at = evaluation.get("next_allowed_at")
            counts["deferred"] += 1
        elif reason in {"suppressed", "opted_out"}:
            status = reason
            next_attempt_at = None
            counts[reason] += 1
        else:
            status = "skipped"
            next_attempt_at = None
            counts["skipped"] += 1
        recipient = CampaignRecipient(
            tenant_id=campaign.tenant_id,
            created_by_id=user.id,
            campaign_id=campaign.id,
            campaign_send_id=send.id,
            segment_id=segment.id,
            template_version_id=version.id,
            recipient_type=normalized["entity"],
            recipient_id=row.id,
            address=address[:255],
            channel=campaign.channel,
            idempotency_key=idempotency_key,
            unsubscribe_token=token,
            status=status,
            reason=None if evaluation["eligible"] else reason,
            consent_status=evaluation.get("consent_status"),
            attempts=0,
            max_attempts=campaign.max_attempts or 3,
            next_attempt_at=next_attempt_at,
            rendered_subject=render_template_text(version.subject, variables),
            rendered_body=render_template_text(version.body, variables),
            variables=variables,
            consent_snapshot={
                "status": evaluation.get("consent_status"),
                "captured_check": now.isoformat(),
            },
            queued_at=now if status in {"queued", "deferred"} else None,
        )
        db.add(recipient)
        total += 1
    await db.flush()
    send.total_count = total
    send.queued_count = counts["queued"] + counts["deferred"]
    send.skipped_count = counts["skipped"]
    send.suppressed_count = counts["suppressed"]
    send.opted_out_count = counts["opted_out"]
    campaign.status = "running"
    campaign.launched_at = now
    campaign.paused_at = None
    campaign.resumed_at = None
    campaign.completed_at = None
    if send.queued_count == 0:
        campaign.status = "completed"
        campaign.completed_at = now
        send.status = "completed"
        send.completed_at = now
    await enqueue_outbox(
        db,
        campaign.tenant_id,
        "marketing.campaign.launched",
        entity_type="Campaign",
        entity_id=campaign.id,
        payload={
            "campaign_id": str(campaign.id),
            "campaign_send_id": str(send.id),
            "total": total,
            "queued": counts["queued"] + counts["deferred"],
        },
    )
    await db.flush()
    result = {
        "campaign_id": campaign.id,
        "campaign_send_id": send.id,
        "total": total,
        "queued": counts["queued"] + counts["deferred"],
        "skipped": counts["skipped"],
        "suppressed": counts["suppressed"],
        "opted_out": counts["opted_out"],
    }
    await record_audit(
        db,
        user=user,
        action="launch",
        module="marketing",
        entity="Campaign",
        entity_id=campaign.id,
        changes={
            **{k: (str(v) if isinstance(v, UUID) else v) for k, v in result.items()},
            "whatsapp_account_id": str(account.id) if account else None,
        },
    )
    return result


async def campaign_pause(db: AsyncSession, user: User, campaign_id: UUID) -> Campaign:
    campaign = await get_campaign_scoped(db, user, campaign_id)
    if campaign.status != "running":
        raise ConflictError("Only running campaigns can be paused")
    now = _now()
    campaign.status = "paused"
    campaign.paused_at = now
    await record_audit(
        db,
        user=user,
        action="pause",
        module="marketing",
        entity="Campaign",
        entity_id=campaign.id,
    )
    send = await _latest_send(db, campaign.id)
    if send is not None and send.status == "running":
        send.status = "paused"
    await enqueue_outbox(
        db,
        campaign.tenant_id,
        "marketing.campaign.paused",
        entity_type="Campaign",
        entity_id=campaign.id,
        payload={"campaign_id": str(campaign.id)},
    )
    await db.flush()
    return campaign


async def campaign_resume(db: AsyncSession, user: User, campaign_id: UUID) -> Campaign:
    campaign = await get_campaign_scoped(db, user, campaign_id)
    if campaign.status != "paused":
        raise ConflictError("Only paused campaigns can be resumed")
    now = _now()
    campaign.status = "running"
    campaign.resumed_at = now
    await record_audit(
        db,
        user=user,
        action="resume",
        module="marketing",
        entity="Campaign",
        entity_id=campaign.id,
    )
    send = await _latest_send(db, campaign.id)
    if send is not None and send.status == "paused":
        send.status = "running"
    await enqueue_outbox(
        db,
        campaign.tenant_id,
        "marketing.campaign.resumed",
        entity_type="Campaign",
        entity_id=campaign.id,
        payload={"campaign_id": str(campaign.id)},
    )
    await db.flush()
    return campaign


async def _latest_send(db: AsyncSession, campaign_id: UUID) -> Optional[CampaignSend]:
    return await db.scalar(
        select(CampaignSend)
        .where(CampaignSend.campaign_id == campaign_id)
        .order_by(CampaignSend.created_at.desc())
        .limit(1)
    )


async def refresh_send_counts(
    db: AsyncSession, campaign: Campaign, *, send: Optional[CampaignSend] = None
) -> None:
    send = send or await _latest_send(db, campaign.id)
    if send is None:
        return
    recipients = list(
        (
            await db.scalars(
                select(CampaignRecipient).where(
                    CampaignRecipient.campaign_id == campaign.id,
                    CampaignRecipient.campaign_send_id == send.id,
                )
            )
        ).all()
    )
    by_status: dict[str, int] = {}
    for recipient in recipients:
        by_status[recipient.status] = by_status.get(recipient.status, 0) + 1
    sent_statuses = {"sent", "delivered", "read", "converted"}
    send.total_count = len(recipients)
    send.queued_count = by_status.get("queued", 0) + by_status.get("deferred", 0) + by_status.get("sending", 0)
    send.sent_count = sum(by_status.get(status, 0) for status in sent_statuses)
    send.delivered_count = sum(
        by_status.get(status, 0) for status in {"delivered", "read", "converted"}
    )
    send.read_count = by_status.get("read", 0) + by_status.get("converted", 0)
    send.failed_count = by_status.get("failed", 0)
    send.skipped_count = by_status.get("skipped", 0)
    send.suppressed_count = by_status.get("suppressed", 0)
    send.opted_out_count = by_status.get("opted_out", 0)
    send.dead_letter_count = by_status.get("dead_letter", 0)
    send.converted_count = by_status.get("converted", 0)


def _backoff_seconds(campaign: Campaign, attempts: int) -> int:
    base = max(0, int(campaign.retry_backoff_seconds or 0))
    return base * (2 ** max(0, attempts - 1))


async def _remaining_work(db: AsyncSession, campaign_id: UUID) -> int:
    return int(
        (
            await db.scalar(
                select(func.count(CampaignRecipient.id)).where(
                    CampaignRecipient.campaign_id == campaign_id,
                    CampaignRecipient.status.in_(("queued", "deferred", "failed")),
                )
            )
        )
        or 0
    )


async def execute_campaign(
    db: AsyncSession,
    campaign: Campaign,
    *,
    now: Optional[datetime] = None,
    limit: Optional[int] = None,
) -> dict[str, Any]:
    now = _as_utc(now or _now())
    result = {
        "campaign_id": campaign.id,
        "processed": 0,
        "sent": 0,
        "failed": 0,
        "dead_lettered": 0,
        "skipped": 0,
        "deferred": 0,
        "throttled": False,
        "pending": 0,
    }
    await db.refresh(campaign, with_for_update=True)
    if campaign.status != "running":
        result["pending"] = await _remaining_work(db, campaign.id)
        return result
    if campaign.channel == "whatsapp":
        try:
            await ensure_whatsapp_enabled(db, campaign.tenant_id)
        except ForbiddenError:
            campaign.status = "paused"
            campaign.paused_at = now
            campaign.last_error = "WhatsApp automation disabled for this workspace"
            await db.flush()
            result["pending"] = await _remaining_work(db, campaign.id)
            return result
    version = await db.scalar(
        select(MarketingTemplateVersion).where(
            MarketingTemplateVersion.id == campaign.template_version_id,
            MarketingTemplateVersion.tenant_id == campaign.tenant_id,
        )
    )
    if version is None or not campaign.template_version_id:
        campaign.status = "failed"
        campaign.last_error = "Approved template version is missing"
        await db.flush()
        return result
    rate_limit = max(1, int(campaign.rate_limit_per_minute or 60))
    window_start = now - timedelta(minutes=1)
    rate_query = select(func.count(CampaignRecipient.id)).where(
        CampaignRecipient.status.in_(("sent", "delivered", "read", "converted")),
        CampaignRecipient.sent_at.is_not(None),
        CampaignRecipient.sent_at >= window_start,
    )
    if campaign.channel == "whatsapp" and campaign.whatsapp_account_id:
        rate_query = rate_query.join(
            Campaign, Campaign.id == CampaignRecipient.campaign_id
        ).where(
            Campaign.tenant_id == campaign.tenant_id,
            Campaign.whatsapp_account_id == campaign.whatsapp_account_id,
        )
    else:
        rate_query = rate_query.where(CampaignRecipient.campaign_id == campaign.id)
    recent_sent = int((await db.scalar(rate_query)) or 0)
    if recent_sent >= rate_limit:
        result["throttled"] = True
        result["pending"] = await _remaining_work(db, campaign.id)
        return result
    batch_size = max(1, int(campaign.batch_size or 100))
    if limit is not None:
        batch_size = min(batch_size, max(1, limit))
    stale_cutoff = now - timedelta(minutes=15)
    stale = list(
        (
            await db.scalars(
                select(CampaignRecipient).where(
                    CampaignRecipient.campaign_id == campaign.id,
                    CampaignRecipient.status == "sending",
                    CampaignRecipient.locked_at.is_not(None),
                    CampaignRecipient.locked_at < stale_cutoff,
                )
            )
        ).all()
    )
    for stalled in stale:
        stalled.status = "failed"
        stalled.reason = "stale_lock"
        stalled.locked_at = None
        stalled.lock_owner = None
        stalled.next_attempt_at = now
    if stale:
        await db.flush()
    due = list(
        (
            await db.scalars(
                select(CampaignRecipient)
                .where(
                    CampaignRecipient.campaign_id == campaign.id,
                    CampaignRecipient.status.in_(("queued", "deferred", "failed")),
                    or_(
                        CampaignRecipient.next_attempt_at.is_(None),
                        CampaignRecipient.next_attempt_at <= now,
                    ),
                )
                .order_by(CampaignRecipient.created_at.asc())
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
        ).all()
    )
    sent_this_run = 0
    for recipient in due:
        if campaign.status != "running":
            break
        if sent_this_run >= max(0, rate_limit - recent_sent):
            result["throttled"] = True
            break
        evaluation = await evaluate_recipient(
            db,
            campaign.tenant_id,
            recipient.recipient_type,
            recipient.recipient_id,
            recipient.channel,
            now=now,
            quiet_hours=campaign.quiet_hours or {},
            channel_window=campaign.channel_window or {},
        )
        if not evaluation["eligible"]:
            reason = evaluation["reason"]
            if reason in {"quiet_hours", "channel_window"}:
                recipient.status = "deferred"
                recipient.reason = reason
                recipient.next_attempt_at = evaluation.get("next_allowed_at")
                result["deferred"] += 1
            else:
                recipient.status = (
                    reason if reason in {"suppressed", "opted_out"} else "skipped"
                )
                recipient.reason = reason
                recipient.next_attempt_at = None
                result["skipped"] += 1
                recipient.last_error = None
            result["processed"] += 1
            continue
        variables = {
            **(recipient.variables or {}),
        }
        template_components = None
        template_parameters = None
        if recipient.channel == "whatsapp":
            mapping = version.parameter_mapping or {}
            required_names = list(mapping.get("body") or [])
            missing = [name for name in required_names if name not in variables]
            if missing:
                recipient.status = "skipped"
                recipient.reason = "missing_template_parameters"
                recipient.next_attempt_at = None
                recipient.last_error = (
                    "Template requires missing variables: " + ", ".join(missing)
                )[:2000]
                result["skipped"] += 1
                result["processed"] += 1
                await db.flush()
                continue
            template_components = build_template_components(version, variables)
            template_parameters = template_parameters_snapshot(version, variables)
        recipient.attempts = (recipient.attempts or 0) + 1
        recipient.status = "sending"
        recipient.locked_at = now
        recipient.lock_owner = "marketing-executor"
        recipient.reason = None
        recipient.template_parameters = template_parameters or []
        await db.flush()
        body = recipient.rendered_body or render_template_text(version.body, variables)
        subject = recipient.rendered_subject or render_template_text(version.subject, variables)
        try:
            async with db.begin_nested():
                message = await send_message(
                    db,
                    tenant_id=campaign.tenant_id,
                    channel=recipient.channel,
                    to=recipient.address,
                    body=body,
                    template=version.provider_template_name,
                    module="marketing",
                    related_id=campaign.id,
                    account_id=campaign.whatsapp_account_id if recipient.channel == "whatsapp" else None,
                    language=version.language,
                    components=template_components,
                    template_parameters=template_parameters,
                    payload={
                        "subject": subject,
                        "marketing_campaign_id": str(campaign.id),
                        "marketing_recipient_id": str(recipient.id),
                        "marketing_recipient_type": recipient.recipient_type,
                        "marketing_recipient_reference": str(recipient.recipient_id),
                        "unsubscribe_token": recipient.unsubscribe_token,
                    },
                )
                if message.status == "failed":
                    delivery = ((message.payload or {}).get("delivery") or {})
                    detail = delivery.get("detail")
                    raise ProviderDeliveryError(
                        detail or "Provider rejected the message",
                        retryable=bool(delivery.get("retryable", True)),
                        error_code=delivery.get("error_code"),
                        retry_after_seconds=delivery.get("retry_after_seconds"),
                    )
        except ForbiddenError as exc:
            if exc.code == "CONSENT_REQUIRED":
                recipient.status = "skipped"
                recipient.reason = "consent_required"
                recipient.next_attempt_at = None
                recipient.failed_at = None
                result["skipped"] += 1
                result["processed"] += 1
                continue
            raise
        except Exception as exc:
            error_text = str(exc)[:2000]
            recipient.last_error = error_text
            recipient.provider_status = "failed"
            recipient.provider_error_code = getattr(exc, "error_code", None)
            recipient.provider_error_detail = error_text
            recipient.locked_at = None
            recipient.lock_owner = None
            retryable = getattr(exc, "retryable", True)
            if not retryable or (recipient.attempts or 0) >= (recipient.max_attempts or 3):
                recipient.status = "dead_letter"
                recipient.reason = "provider_error"
                recipient.dead_lettered_at = now
                recipient.next_attempt_at = None
                result["dead_lettered"] += 1
            else:
                recipient.status = "failed"
                recipient.reason = "provider_error"
                recipient.failed_at = now
                backoff = _backoff_seconds(campaign, recipient.attempts or 1)
                retry_after = getattr(exc, "retry_after_seconds", None)
                if retry_after:
                    backoff = max(backoff, int(retry_after))
                recipient.next_attempt_at = now + timedelta(seconds=backoff)
                result["failed"] += 1
            result["processed"] += 1
            sent_this_run += 1
            await db.flush()
            continue
        recipient.status = "sent"
        recipient.provider_status = "sent"
        recipient.provider_error_code = None
        recipient.provider_error_title = None
        recipient.provider_error_detail = None
        recipient.channel_message_id = message.id
        recipient.provider_message_id = message.external_id or f"local:{message.id}"
        recipient.sent_at = now
        recipient.failed_at = None
        recipient.next_attempt_at = None
        recipient.locked_at = None
        recipient.lock_owner = None
        recipient.last_error = None
        recipient.reason = None
        result["sent"] += 1
        result["processed"] += 1
        sent_this_run += 1
        await db.flush()
    await refresh_send_counts(db, campaign)
    remaining = await _remaining_work(db, campaign.id)
    if campaign.status == "running" and remaining == 0:
        campaign.status = "completed"
        campaign.completed_at = now
        send = await _latest_send(db, campaign.id)
        if send is not None:
            send.status = "completed"
            send.completed_at = now
    result["pending"] = remaining
    await db.flush()
    return result


async def process_campaign(
    db: AsyncSession,
    user: User,
    campaign_id: UUID,
    *,
    now: Optional[datetime] = None,
    limit: Optional[int] = None,
) -> dict[str, Any]:
    campaign = await get_campaign_scoped(db, user, campaign_id)
    return await execute_campaign(db, campaign, now=now, limit=limit)


async def launch_due_campaigns(
    db: AsyncSession, *, now: Optional[datetime] = None
) -> dict[str, Any]:
    now = _as_utc(now or _now())
    due = list(
        (
            await db.scalars(
                select(Campaign).where(
                    Campaign.status == "approved",
                    Campaign.is_active.is_(True),
                    Campaign.scheduled_at.is_not(None),
                    Campaign.scheduled_at <= now,
                )
            )
        ).all()
    )
    result = {"due": len(due), "launched": 0, "failed": 0}
    for campaign in due:
        actor = None
        if campaign.created_by_id:
            actor = await db.get(User, campaign.created_by_id)
        if actor is None or (actor.tenant_id is not None and actor.tenant_id != campaign.tenant_id):
            actor = await db.scalar(
                select(User)
                .where(User.tenant_id == campaign.tenant_id, User.is_active.is_(True))
                .order_by(User.created_at.asc())
                .limit(1)
            )
        if actor is None:
            result["failed"] += 1
            logger.warning("marketing.schedule.no_actor campaign_id=%s", campaign.id)
            continue
        try:
            await campaign_launch(db, actor, campaign.id, now=now)
            await db.commit()
            result["launched"] += 1
        except (ValidationError, ConflictError) as exc:
            await db.rollback()
            failed_campaign = await db.get(Campaign, campaign.id)
            if failed_campaign is not None:
                failed_campaign.status = "failed"
                failed_campaign.last_error = str(exc)[:2000]
                await db.commit()
            result["failed"] += 1
            logger.warning(
                "marketing.schedule.launch_failed campaign_id=%s error=%s",
                campaign.id,
                exc,
            )
        except Exception:
            await db.rollback()
            result["failed"] += 1
            logger.exception("marketing.schedule.launch_error campaign_id=%s", campaign.id)
    return result


async def process_due_campaigns(db: AsyncSession, *, now: Optional[datetime] = None) -> dict[str, Any]:
    now = _as_utc(now or _now())
    campaigns = list(
        (
            await db.scalars(
                select(Campaign).where(
                    Campaign.status == "running",
                    Campaign.is_active.is_(True),
                )
            )
        ).all()
    )
    totals = {
        "campaigns": 0,
        "processed": 0,
        "sent": 0,
        "failed": 0,
        "dead_lettered": 0,
        "skipped": 0,
        "deferred": 0,
    }
    for campaign in campaigns:
        result = await execute_campaign(db, campaign, now=now)
        totals["campaigns"] += 1
        for key in ("processed", "sent", "failed", "dead_lettered", "skipped", "deferred"):
            totals[key] += result.get(key, 0)
        await db.commit()
    return totals


async def campaign_report(
    db: AsyncSession, user: User, campaign_id: UUID
) -> dict[str, Any]:
    campaign = await get_campaign_scoped(db, user, campaign_id)
    recipients = list(
        (
            await db.scalars(
                select(CampaignRecipient).where(
                    CampaignRecipient.campaign_id == campaign.id
                )
            )
        ).all()
    )
    by_status: dict[str, int] = {}
    conversion_value = Decimal("0")
    for recipient in recipients:
        by_status[recipient.status] = by_status.get(recipient.status, 0) + 1
        if recipient.converted_at is not None and recipient.conversion_value is not None:
            conversion_value += recipient.conversion_value
    sends = list(
        (
            await db.scalars(
                select(CampaignSend)
                .where(CampaignSend.campaign_id == campaign.id)
                .order_by(CampaignSend.created_at.asc())
            )
        ).all()
    )
    sent = sum(
        by_status.get(status, 0) for status in ("sent", "delivered", "read", "converted")
    )
    delivered = sum(by_status.get(status, 0) for status in ("delivered", "read", "converted"))
    read = by_status.get("read", 0) + by_status.get("converted", 0)
    converted = by_status.get("converted", 0)
    report = {
        "campaign_id": campaign.id,
        "status": campaign.status,
        "total": len(recipients),
        "queued": by_status.get("queued", 0) + by_status.get("sending", 0),
        "sent": sent,
        "delivered": delivered,
        "read": read,
        "failed": by_status.get("failed", 0),
        "dead_letter": by_status.get("dead_letter", 0),
        "skipped": by_status.get("skipped", 0),
        "suppressed": by_status.get("suppressed", 0),
        "opted_out": by_status.get("opted_out", 0),
        "deferred": by_status.get("deferred", 0),
        "converted": converted,
        "conversion_value": conversion_value,
        "delivery_rate": round(delivered / sent, 4) if sent else 0.0,
        "read_rate": round(read / sent, 4) if sent else 0.0,
        "conversion_rate": round(converted / sent, 4) if sent else 0.0,
        "by_status": by_status,
        "sends": sends,
    }
    return report


async def suppress_address(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    channel: str,
    address: str,
    reason: str = "manual",
    source: Optional[str] = None,
    notes: Optional[str] = None,
) -> MarketingSuppression:
    normalized = normalize_address(channel, address)
    if not normalized:
        raise ValidationError("Suppression address is required")
    suppression = await db.scalar(
        select(MarketingSuppression).where(
            MarketingSuppression.tenant_id == tenant_id,
            MarketingSuppression.channel == channel,
            MarketingSuppression.address == normalized,
        )
    )
    if suppression is None:
        suppression = MarketingSuppression(
            tenant_id=tenant_id,
            channel=channel,
            address=normalized,
            reason=reason,
            source=source,
            notes=notes,
            is_active=True,
        )
        db.add(suppression)
    else:
        suppression.is_active = True
        suppression.reason = reason
        suppression.source = source
        if notes:
            suppression.notes = notes
    await db.flush()
    return suppression


async def _apply_suppression_to_crm(
    db: AsyncSession, suppression: MarketingSuppression
) -> None:
    if not suppression.tenant_id:
        return
    for model, subject_type, field in ((Lead, "lead", "email"), (Contact, "contact", "email")):
        rows = list(
            (
                await db.scalars(
                    select(model).where(
                        model.tenant_id == suppression.tenant_id,
                        model.is_active.is_(True),
                    )
                )
            ).all()
        )
        for row in rows:
            value = getattr(row, "phone" if suppression.channel in {"whatsapp", "sms"} else field, None)
            if normalize_address(suppression.channel, value) != suppression.address:
                continue
            await capture_consent(
                db,
                suppression.tenant_id,
                subject_type=subject_type,
                subject_id=row.id,
                channel=suppression.channel,
                status="opted_out",
                source=f"marketing.suppression:{suppression.reason}",
                purpose="marketing",
            )


def normalize_suppression_data(data: dict[str, Any]) -> dict[str, Any]:
    if data.get("channel") is None and data.get("address") is None:
        return data
    channel = str(data.get("channel") or "").strip().lower()
    if channel not in SUPPORTED_CHANNELS:
        raise ValidationError(
            "Invalid suppression channel",
            extra=[f"channel must be one of {', '.join(sorted(SUPPORTED_CHANNELS))}"],
        )
    address = normalize_address(channel, data.get("address"))
    if not address:
        raise ValidationError("Suppression address is required")
    data["channel"] = channel
    data["address"] = address
    return data


async def after_suppression_create(
    db: AsyncSession, user: User, suppression: MarketingSuppression, data: dict[str, Any], request: Any
) -> None:
    if suppression.is_active:
        await _apply_suppression_to_crm(db, suppression)
    await db.commit()


async def unsubscribe_by_token(db: AsyncSession, token: str) -> dict[str, Any]:
    recipient = await db.scalar(
        select(CampaignRecipient).where(CampaignRecipient.unsubscribe_token == token)
    )
    if recipient is None:
        raise NotFoundError("Unsubscribe token not found")
    existing = await db.scalar(
        select(MarketingSuppression.id).where(
            MarketingSuppression.tenant_id == recipient.tenant_id,
            MarketingSuppression.channel == recipient.channel,
            MarketingSuppression.address == normalize_address(recipient.channel, recipient.address),
            MarketingSuppression.is_active.is_(True),
        )
    )
    was_active = existing is not None
    await suppress_address(
        db,
        tenant_id=recipient.tenant_id,
        channel=recipient.channel,
        address=recipient.address,
        reason="unsubscribe",
        source=f"marketing.campaign:{recipient.campaign_id}",
    )
    if recipient.recipient_type in {"lead", "contact"}:
        await capture_consent(
            db,
            recipient.tenant_id,
            subject_type=recipient.recipient_type,
            subject_id=recipient.recipient_id,
            channel=recipient.channel,
            status="opted_out",
            source="marketing.unsubscribe",
            purpose="marketing",
            proof_ref=recipient.unsubscribe_token,
        )
    if recipient.status not in {"dead_letter"}:
        recipient.status = "opted_out"
    recipient.reason = "unsubscribed"
    recipient.next_attempt_at = None
    campaign = await db.get(Campaign, recipient.campaign_id)
    if campaign is not None:
        await refresh_send_counts(db, campaign, send=await db.get(CampaignSend, recipient.campaign_send_id) if recipient.campaign_send_id else None)
        await enqueue_outbox(
            db,
            recipient.tenant_id,
            "marketing.recipient.unsubscribed",
            entity_type="CampaignRecipient",
            entity_id=recipient.id,
            payload={
                "campaign_id": str(recipient.campaign_id),
                "recipient_id": str(recipient.id),
                "channel": recipient.channel,
                "address": recipient.address,
            },
        )
    await db.flush()
    return {
        "status": "unsubscribed",
        "channel": recipient.channel,
        "address": recipient.address,
        "suppression_created": not was_active,
    }


def verify_marketing_signature(raw: bytes, header: Optional[str]) -> bool:
    secret = settings.MARKETING_WEBHOOK_SECRET
    if not secret:
        if settings.ENVIRONMENT == "production":
            raise ForbiddenError("MARKETING_WEBHOOK_SECRET is not configured")
        return True
    expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return bool(header and hmac.compare_digest(header, expected))


async def _record_attribution_event(
    db: AsyncSession,
    recipient: CampaignRecipient,
    campaign: Campaign,
    event_name: str,
    occurred_at: datetime,
    *,
    source_event_id: str,
    payload: Optional[dict[str, Any]] = None,
    value: Optional[Decimal] = None,
    currency: Optional[str] = None,
    reference: Optional[str] = None,
) -> bool:
    lead_id: Optional[UUID] = None
    contact_id: Optional[UUID] = None
    if recipient.recipient_type == "lead":
        lead_id = recipient.recipient_id
    elif recipient.recipient_type == "contact":
        contact_id = recipient.recipient_id
        contact = await db.get(Contact, contact_id)
        if contact is None:
            contact_id = None
    elif recipient.recipient_type == "customer":
        contact = await db.scalar(
            select(Contact).where(
                Contact.tenant_id == recipient.tenant_id,
                Contact.linked_customer_id == recipient.recipient_id,
                Contact.is_active.is_(True),
            )
        )
        if contact is not None:
            contact_id = contact.id
    event_key = source_event_id[:160]
    existing = await db.scalar(
        select(Engagement.id).where(
            Engagement.tenant_id == recipient.tenant_id,
            Engagement.source_event_id == event_key,
        )
    )
    is_new = existing is None
    if is_new:
        engagement = Engagement(
            tenant_id=recipient.tenant_id,
            channel=recipient.channel,
            direction="outbound",
            occurred_at=occurred_at,
            lead_id=lead_id,
            contact_id=contact_id,
            external_ref=f"campaign:{campaign.id}",
            summary=f"Marketing {event_name} for campaign {campaign.name}",
            source_event_id=event_key,
            payload={
                "campaign_id": str(campaign.id),
                "recipient_id": str(recipient.id),
                "event": event_name,
                "reference": reference,
                "value": str(value) if value is not None else None,
                "currency": currency,
                **(payload or {}),
            },
        )
        db.add(engagement)
        if lead_id is not None:
            lead = await db.get(Lead, lead_id)
            if lead is not None:
                lead.engagement_count = int(lead.engagement_count or 0) + 1
                lead.last_activity_at = occurred_at
    if lead_id is not None:
        touchpoint_key = f"marketing:{campaign.id}:{recipient.id}:{event_name}"[:160]
        touchpoint = await db.scalar(
            select(LeadTouchpoint.id).where(
                LeadTouchpoint.tenant_id == recipient.tenant_id,
                LeadTouchpoint.touchpoint_key == touchpoint_key,
            )
        )
        if touchpoint is None:
            prior = int(
                (
                    await db.scalar(
                        select(func.count(LeadTouchpoint.id)).where(
                            LeadTouchpoint.lead_id == lead_id
                        )
                    )
                )
                or 0
            )
            db.add(
                LeadTouchpoint(
                    tenant_id=recipient.tenant_id,
                    lead_id=lead_id,
                    contact_id=contact_id,
                    channel=recipient.channel,
                    source="marketing",
                    campaign=str(campaign.id)[:160],
                    campaign_ref=str(campaign.id)[:160],
                    external_ref=recipient.provider_message_id,
                    touchpoint_key=touchpoint_key,
                    first_touch=prior == 0,
                    occurred_at=occurred_at,
                    payload={
                        "event": event_name,
                        "recipient_id": str(recipient.id),
                        "campaign_id": str(campaign.id),
                        **(payload or {}),
                    },
                )
            )
    if is_new:
        await enqueue_outbox(
            db,
            recipient.tenant_id,
            "marketing.conversion" if event_name == "converted" else f"marketing.recipient.{event_name}",
            entity_type="CampaignRecipient",
            entity_id=recipient.id,
            payload={
                "campaign_id": str(campaign.id),
                "recipient_id": str(recipient.id),
                "recipient_type": recipient.recipient_type,
                "lead_id": str(lead_id) if lead_id else None,
                "contact_id": str(contact_id) if contact_id else None,
                "event": event_name,
                "value": str(value) if value is not None else None,
                "currency": currency,
                "reference": reference,
            },
        )
    return is_new


async def record_conversion(
    db: AsyncSession,
    recipient: CampaignRecipient,
    campaign: Campaign,
    *,
    event_id: Optional[str] = None,
    reference: Optional[str] = None,
    value: Decimal = Decimal("0"),
    currency: str = "INR",
    occurred_at: Optional[datetime] = None,
    payload: Optional[dict[str, Any]] = None,
) -> bool:
    occurred_at = _as_utc(occurred_at or _now())
    source_key = f"marketing:conversion:{recipient.id}:{event_id or reference or 'default'}"
    if recipient.converted_at is None:
        recipient.converted_at = occurred_at
    if reference:
        recipient.conversion_reference = reference[:160]
    if value is not None:
        recipient.conversion_value = value
    if currency:
        recipient.conversion_currency = currency[:3]
    if recipient.status not in {"opted_out", "suppressed"}:
        recipient.status = "converted"
    is_new = await _record_attribution_event(
        db,
        recipient,
        campaign,
        "converted",
        occurred_at,
        source_event_id=source_key,
        payload=payload,
        value=value,
        currency=currency,
        reference=reference,
    )
    await refresh_send_counts(db, campaign)
    await db.flush()
    return is_new


async def create_conversion(
    db: AsyncSession, user: User, payload: Any
) -> dict[str, Any]:
    tenant_id = user.tenant_id
    if tenant_id is None:
        raise ForbiddenError("Tenant context required")
    recipient: Optional[CampaignRecipient] = None
    if payload.recipient_token:
        recipient = await db.scalar(
            select(CampaignRecipient).where(
                CampaignRecipient.unsubscribe_token == payload.recipient_token,
                CampaignRecipient.tenant_id == tenant_id,
            )
        )
    elif payload.recipient_id:
        recipient = await db.scalar(
            select(CampaignRecipient).where(
                CampaignRecipient.id == payload.recipient_id,
                CampaignRecipient.tenant_id == tenant_id,
            )
        )
    if recipient is None:
        raise NotFoundError("Campaign recipient not found")
    if payload.campaign_id is not None and recipient.campaign_id != payload.campaign_id:
        raise ValidationError("Recipient does not belong to campaign")
    campaign = await get_campaign_scoped(db, user, recipient.campaign_id)
    already = recipient.converted_at is not None
    is_new = await record_conversion(
        db,
        recipient,
        campaign,
        event_id=payload.event_id,
        reference=payload.reference,
        value=payload.value,
        currency=payload.currency,
        payload={"notes": payload.notes},
    )
    return {
        "recipient_id": recipient.id,
        "campaign_id": campaign.id,
        "converted": True,
        "duplicate": already or not is_new,
        "conversion_reference": recipient.conversion_reference,
        "conversion_value": recipient.conversion_value,
    }


def _normalize_event_name(raw: str) -> str:
    name = raw.strip().lower()
    aliases = {
        "delivery": "delivered",
        "bounce": "bounced",
        "complaint": "complained",
        "unsubscribe": "unsubscribed",
        "click": "clicked",
        "conversion": "converted",
        "sent": "sent",
    }
    return aliases.get(name, name)


async def process_marketing_webhook(
    db: AsyncSession, provider: str, payload: Any
) -> dict[str, Any]:
    now = _now()
    processed = 0
    duplicates = 0
    ignored = 0
    affected_campaigns: set[UUID] = set()
    for event in payload.events:
        event_name = _normalize_event_name(str(event.event or event.status or ""))
        if event_name not in {
            "sent",
            "delivered",
            "read",
            "failed",
            "bounced",
            "complained",
            "unsubscribed",
            "clicked",
            "converted",
        }:
            ignored += 1
            continue
        recipient: Optional[CampaignRecipient] = None
        if event.recipient_id is not None:
            recipient = await db.scalar(
                select(CampaignRecipient).where(CampaignRecipient.id == event.recipient_id)
            )
        elif event.external_id:
            recipient = await db.scalar(
                select(CampaignRecipient)
                .where(CampaignRecipient.provider_message_id == event.external_id)
                .order_by(CampaignRecipient.created_at.desc())
                .limit(1)
            )
        if recipient is None:
            ignored += 1
            continue
        occurred_at = _as_utc(event.occurred_at or now)
        external_event = event.event_id or (
            f"{provider}:{event.external_id or recipient.provider_message_id or recipient.id}:{event_name}"
        )
        webhook_event = await record_webhook_event(
            db,
            tenant_id=recipient.tenant_id,
            provider=provider,
            event_type="marketing.delivery",
            external_event_id=external_event[:160],
            payload=event.model_dump(mode="json"),
            signature_valid=True,
        )
        if webhook_event is None:
            duplicates += 1
            continue
        campaign = await db.get(Campaign, recipient.campaign_id)
        if campaign is None:
            ignored += 1
            continue
        affected_campaigns.add(campaign.id)
        recipient.provider_status = (
            event_name if event_name in {"sent", "delivered", "read", "failed"} else recipient.provider_status
        )
        if event_name == "sent":
            if recipient.sent_at is None:
                recipient.sent_at = occurred_at
            if recipient.status in {"queued", "sending"}:
                recipient.status = "sent"
        elif event_name == "delivered":
            if recipient.delivered_at is None:
                recipient.delivered_at = occurred_at
            if recipient.status not in {"read", "converted", "opted_out", "suppressed"}:
                recipient.status = "delivered"
            await _record_attribution_event(
                db,
                recipient,
                campaign,
                "delivered",
                occurred_at,
                source_event_id=f"marketing:{recipient.id}:delivered",
                payload=event.payload,
            )
        elif event_name == "read":
            if recipient.read_at is None:
                recipient.read_at = occurred_at
            if recipient.status not in {"converted", "opted_out", "suppressed"}:
                recipient.status = "read"
            await _record_attribution_event(
                db,
                recipient,
                campaign,
                "read",
                occurred_at,
                source_event_id=f"marketing:{recipient.id}:read",
                payload=event.payload,
            )
        elif event_name == "clicked":
            await _record_attribution_event(
                db,
                recipient,
                campaign,
                "clicked",
                occurred_at,
                source_event_id=f"marketing:{recipient.id}:clicked:{event.event_id or event.reference or 'default'}",
                payload=event.payload,
            )
        elif event_name in {"failed", "bounced"}:
            detail = str(event.payload.get("error") or event.payload.get("reason") or event_name)
            recipient.last_error = detail[:2000]
            recipient.failed_at = occurred_at
            if (recipient.attempts or 0) >= (recipient.max_attempts or 3):
                recipient.status = "dead_letter"
                recipient.dead_lettered_at = occurred_at
                recipient.next_attempt_at = None
            else:
                recipient.status = "failed"
                recipient.next_attempt_at = occurred_at + timedelta(
                    seconds=_backoff_seconds(campaign, recipient.attempts or 1)
                )
            await _record_attribution_event(
                db,
                recipient,
                campaign,
                "failed",
                occurred_at,
                source_event_id=f"marketing:{recipient.id}:failed:{event.event_id or event.reference or 'default'}",
                payload={"error": detail, **event.payload},
            )
        elif event_name in {"complained", "unsubscribed"}:
            await suppress_address(
                db,
                tenant_id=recipient.tenant_id,
                channel=recipient.channel,
                address=recipient.address,
                reason="complaint" if event_name == "complained" else "unsubscribe",
                source=f"marketing.webhook:{provider}",
            )
            if recipient.recipient_type in {"lead", "contact"}:
                await capture_consent(
                    db,
                    recipient.tenant_id,
                    subject_type=recipient.recipient_type,
                    subject_id=recipient.recipient_id,
                    channel=recipient.channel,
                    status="opted_out",
                    source=f"marketing.webhook.{event_name}",
                    purpose="marketing",
                )
            recipient.status = "opted_out"
            recipient.reason = event_name
            recipient.next_attempt_at = None
            await _record_attribution_event(
                db,
                recipient,
                campaign,
                event_name,
                occurred_at,
                source_event_id=f"marketing:{recipient.id}:{event_name}",
                payload=event.payload,
            )
        elif event_name == "converted":
            await record_conversion(
                db,
                recipient,
                campaign,
                event_id=event.event_id or event.reference or external_event,
                reference=event.reference,
                value=event.value or Decimal("0"),
                currency=event.currency or "INR",
                occurred_at=occurred_at,
                payload=event.payload,
            )
        webhook_event.status = "processed"
        webhook_event.processed_at = now
        webhook_event.attempts = 1
        processed += 1
    for campaign_id in affected_campaigns:
        campaign = await db.get(Campaign, campaign_id)
        if campaign is not None:
            await refresh_send_counts(db, campaign)
    await db.flush()
    return {
        "provider": provider,
        "received": len(payload.events),
        "processed": processed,
        "duplicates": duplicates,
        "ignored": ignored,
    }


async def replay_recipient(
    db: AsyncSession, user: User, recipient_id: UUID
) -> CampaignRecipient:
    stmt = select(CampaignRecipient).where(CampaignRecipient.id == recipient_id)
    if not user.is_superuser and user.tenant_id:
        stmt = stmt.where(CampaignRecipient.tenant_id == user.tenant_id)
    recipient = await db.scalar(stmt)
    if recipient is None:
        raise NotFoundError("Campaign recipient not found")
    if recipient.status not in {"dead_letter", "failed"}:
        raise ConflictError("Only failed or dead-letter recipients can be replayed")
    recipient.status = "queued"
    recipient.next_attempt_at = None
    recipient.dead_lettered_at = None
    recipient.failed_at = None
    recipient.locked_at = None
    recipient.lock_owner = None
    recipient.last_error = None
    recipient.reason = None
    recipient.provider_status = None
    recipient.provider_error_code = None
    recipient.provider_error_title = None
    recipient.provider_error_detail = None
    recipient.channel_message_id = None
    recipient.provider_message_id = None
    recipient.replay_count = (recipient.replay_count or 0) + 1
    campaign = await db.get(Campaign, recipient.campaign_id)
    if campaign is not None:
        await _ensure_campaign_channel_enabled(db, campaign)
        await refresh_send_counts(db, campaign)
        if campaign.status == "completed":
            campaign.status = "running"
            campaign.completed_at = None
            send = await _latest_send(db, campaign.id)
            if send is not None:
                send.status = "running"
                send.completed_at = None
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="replay",
        module="marketing",
        entity="CampaignRecipient",
        entity_id=recipient.id,
        changes={"campaign_id": str(recipient.campaign_id), "replay_count": recipient.replay_count},
    )
    return recipient


async def campaign_test_send(
    db: AsyncSession, user: User, campaign_id: UUID, *, recipient_type: str, recipient_id: UUID, variables: dict[str, Any]
) -> dict[str, Any]:
    campaign = await get_campaign_scoped(db, user, campaign_id)
    await _ensure_campaign_channel_enabled(db, campaign)
    version, errors = await resolve_campaign_template_version(db, campaign, require_approved=True)
    if version is None or errors:
        raise ValidationError("Invalid campaign template", extra=errors or ["template is invalid"])
    evaluation = await evaluate_recipient(
        db,
        campaign.tenant_id,
        recipient_type,
        recipient_id,
        campaign.channel,
        purpose="transactional" if campaign.channel == "whatsapp" else "marketing",
    )
    details = evaluation.get("details") or {}
    address = evaluation.get("address")
    if not address:
        raise ValidationError("Recipient has no address for this channel")
    merged = {**details, "campaign_name": campaign.name, **variables}
    components = None
    params = None
    if campaign.channel == "whatsapp":
        mapping = version.parameter_mapping or {}
        missing = [name for name in mapping.get("body", []) if name not in merged]
        if missing:
            raise ValidationError(
                "Missing template variables", extra=[f"missing variable {name}" for name in missing]
            )
        components = build_template_components(version, merged)
        params = template_parameters_snapshot(version, merged)
    message = await send_message(
        db,
        tenant_id=campaign.tenant_id,
        channel=campaign.channel,
        to=address,
        body=render_template_text(version.body, merged),
        template=version.provider_template_name,
        module="marketing",
        related_id=campaign.id,
        account_id=campaign.whatsapp_account_id if campaign.channel == "whatsapp" else None,
        language=version.language,
        components=components,
        template_parameters=params,
        payload={
            "subject": render_template_text(version.subject, merged),
            "marketing_campaign_id": str(campaign.id),
            "test_send": True,
        },
    )
    delivery = (message.payload or {}).get("delivery") or {}
    return {
        "message_id": message.id,
        "status": message.status,
        "detail": delivery.get("detail", message.status),
    }
