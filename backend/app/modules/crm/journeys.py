"""Versioned CRM journeys, durable step execution, retries and task reminders."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.modules.crm.models import (
    Activity,
    Contact,
    Deal,
    Journey,
    JourneyEnrollment,
    JourneyStepExecution,
    JourneyVersion,
    Lead,
)
from app.modules.crm.service import (
    _journey_conditions_match,
    current_consent,
    enqueue_outbox,
    lead_context,
    require_tenant,
)
from app.modules.identity.models import User
from app.modules.integrations import service as integration_service

logger = logging.getLogger("hertex.crm.journeys")

ALLOWED_ACTIONS = {
    "create_activity",
    "send_email",
    "send_whatsapp",
    "send_message",
    "wait",
    "branch",
    "exit",
    "goal",
}
SEND_ACTIONS = {"send_email", "send_whatsapp", "send_message"}
WHATSAPP_MESSAGE_TYPES = {"text", "buttons", "carousel", "catalogue"}
AWAITING_REPLY_STATUS = "awaiting_reply"
TERMINAL_STATUSES = {"completed", "exited", "dead_letter"}
ACTIVE_STATUSES = {"active", "waiting"}
STALE_LOCK_SECONDS = 300
DEFAULT_RETRY_BACKOFF_SECONDS = 60.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _validate_whatsapp_message(index: int, message: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(message, dict):
        return [f"step {index}: message must be an object"]
    message_type = str(message.get("type") or "text").lower()
    if message_type not in WHATSAPP_MESSAGE_TYPES:
        errors.append(f"step {index}: unsupported WhatsApp message type '{message_type}'")
        return errors
    if message_type == "buttons":
        buttons = message.get("buttons")
        if not isinstance(buttons, list) or not 1 <= len(buttons) <= 3:
            errors.append(f"step {index}: buttons requires between 1 and 3 buttons")
        else:
            for button_index, button in enumerate(buttons):
                if not isinstance(button, dict) or not str(button.get("title") or "").strip():
                    errors.append(f"step {index}: button {button_index} requires a title")
    elif message_type == "carousel":
        cards = message.get("cards")
        if not isinstance(cards, list) or not 1 <= len(cards) <= 10:
            errors.append(f"step {index}: carousel requires between 1 and 10 cards")
        else:
            for card_index, card in enumerate(cards):
                if not isinstance(card, dict) or not str(card.get("body") or "").strip():
                    errors.append(f"step {index}: carousel card {card_index} requires a body")
    elif message_type == "catalogue":
        products = message.get("products")
        sections = message.get("sections")
        if not str(message.get("catalog_id") or "").strip() and not products and not sections:
            errors.append(f"step {index}: catalogue requires catalog_id, products or sections")
        if products is not None and not isinstance(products, list):
            errors.append(f"step {index}: catalogue products must be a list")
        if sections is not None and not isinstance(sections, list):
            errors.append(f"step {index}: catalogue sections must be a list")
    return errors


def validate_journey_steps(steps: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(steps, list):
        return ["steps must be a list"]
    keys: set[str] = set()
    for index, raw in enumerate(steps):
        if not isinstance(raw, dict):
            errors.append(f"step {index}: must be an object")
            continue
        action = str(raw.get("action") or "create_activity")
        if action not in ALLOWED_ACTIONS:
            errors.append(f"step {index}: unsupported action '{action}'")
            continue
        if raw.get("key"):
            key = str(raw["key"])
            if key in keys:
                errors.append(f"step {index}: duplicate key '{key}'")
            keys.add(key)
        if action == "create_activity":
            if not str(raw.get("subject") or raw.get("name") or "").strip():
                errors.append(f"step {index}: create_activity requires a subject")
        elif action in SEND_ACTIONS:
            if action == "send_message" and not str(raw.get("channel") or "").strip():
                errors.append(f"step {index}: send_message requires a channel")
            message = raw.get("message")
            if not str(raw.get("body") or raw.get("template") or "").strip() and not message:
                errors.append(f"step {index}: {action} requires body or template")
            channel = str(raw.get("channel") or ("email" if action == "send_email" else "whatsapp"))
            if channel.lower() not in {"email", "whatsapp", "sms"}:
                errors.append(f"step {index}: unsupported channel '{channel}'")
            if channel.lower() == "whatsapp" and message:
                errors.extend(_validate_whatsapp_message(index, message))
            if raw.get("wait_for_reply"):
                routes = raw.get("reply_routes") or raw.get("on_reply")
                if not isinstance(routes, dict) or not routes:
                    errors.append(f"step {index}: wait_for_reply requires reply_routes")
                elif any(not isinstance(target, (int, str)) for target in routes.values()):
                    errors.append(f"step {index}: reply_routes targets must be step keys or indexes")
        elif action == "wait":
            if _delay_seconds(raw) <= 0:
                errors.append(f"step {index}: wait requires a positive delay")
        elif action == "branch":
            condition = raw.get("conditions", raw.get("condition"))
            if not isinstance(condition, dict) or not condition:
                errors.append(f"step {index}: branch requires conditions")
            for target_key in ("on_true", "on_false"):
                target = raw.get(target_key)
                if target is not None and not isinstance(target, (int, str)):
                    errors.append(f"step {index}: {target_key} must be a step key or index")
    for index, raw in enumerate(steps):
        if not isinstance(raw, dict):
            continue
        targets: list[tuple[str, Any]] = []
        if str(raw.get("action") or "") == "branch":
            targets.extend((key, raw.get(key)) for key in ("on_true", "on_false"))
        if raw.get("wait_for_reply"):
            routes = raw.get("reply_routes") or raw.get("on_reply") or {}
            if isinstance(routes, dict):
                targets.extend((f"reply_routes.{key}", value) for key, value in routes.items())
            fallback = raw.get("on_no_match")
            if fallback is not None:
                targets.append(("on_no_match", fallback))
        for target_key, target in targets:
            if isinstance(target, str) and not target.isdigit() and target not in keys:
                errors.append(f"step {index}: {target_key} references unknown step '{target}'")
    return errors


def validate_journey_payload(data: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    if "steps" in data:
        errors.extend(validate_journey_steps(data["steps"]))
    for field in ("quiet_hours",):
        if field in data and data[field]:
            config = data[field]
            if not isinstance(config, dict):
                errors.append(f"{field} must be an object")
            else:
                for bound in ("start", "end"):
                    value = config.get(bound)
                    if value is not None:
                        try:
                            datetime.strptime(str(value), "%H:%M")
                        except ValueError:
                            errors.append(f"{field}.{bound} must be HH:MM")
    if "channel_rules" in data and data["channel_rules"]:
        rules = data["channel_rules"]
        if not isinstance(rules, dict):
            errors.append("channel_rules must be an object")
        else:
            allowed = rules.get("allowed_channels")
            if allowed is not None and not isinstance(allowed, list):
                errors.append("channel_rules.allowed_channels must be a list")
    if errors:
        raise ValidationError("Invalid journey configuration", extra=errors)
    return data


def _delay_seconds(raw: dict[str, Any]) -> float:
    if raw.get("duration_seconds") is not None:
        try:
            return float(raw["duration_seconds"])
        except (TypeError, ValueError):
            return 0.0
    total = 0.0
    for key, multiplier in (
        ("seconds", 1),
        ("minutes", 60),
        ("hours", 3600),
        ("days", 86400),
    ):
        if raw.get(key) is not None:
            try:
                total += float(raw[key]) * multiplier
            except (TypeError, ValueError):
                return 0.0
    return total


def _resolve_step_index(
    steps: list[Any], target: Any, default: int
) -> int:
    if target is None:
        return min(default, len(steps))
    if isinstance(target, int):
        return max(0, min(target, len(steps)))
    text = str(target)
    if text.isdigit():
        return max(0, min(int(text), len(steps)))
    for index, raw in enumerate(steps):
        if isinstance(raw, dict) and str(raw.get("key") or "") == text:
            return index
    return min(default, len(steps))


async def publish_journey_version(
    db: AsyncSession, journey: Journey, *, actor_id: Optional[UUID] = None
) -> JourneyVersion:
    version_number = journey.version or 1
    existing = await db.scalar(
        select(JourneyVersion).where(
            JourneyVersion.tenant_id == journey.tenant_id,
            JourneyVersion.journey_id == journey.id,
            JourneyVersion.version == version_number,
        )
    )
    now = _now()
    if existing is not None:
        journey.published_version = version_number
        journey.published_at = existing.published_at
        return existing
    snapshot = JourneyVersion(
        tenant_id=journey.tenant_id,
        created_by_id=actor_id or journey.created_by_id,
        journey_id=journey.id,
        version=version_number,
        name=journey.name,
        description=journey.description,
        trigger_event=journey.trigger_event,
        conditions=journey.conditions or {},
        steps=journey.steps or [],
        goal=journey.goal or {},
        exit_conditions=journey.exit_conditions or {},
        quiet_hours=journey.quiet_hours or {},
        channel_rules=journey.channel_rules or {},
        published_by_id=actor_id,
        published_at=now,
    )
    db.add(snapshot)
    journey.published_version = version_number
    journey.published_at = now
    await db.flush()
    return snapshot


async def after_journey_create(
    db: AsyncSession, user: User, obj: Journey, data: dict[str, Any], request: Any
) -> None:
    obj.version = 1
    if obj.status == "active":
        await publish_journey_version(db, obj, actor_id=user.id)
    await db.commit()
    await db.refresh(obj)


async def after_journey_update(
    db: AsyncSession, user: User, obj: Journey, data: dict[str, Any], request: Any
) -> None:
    substantive = {
        "name",
        "description",
        "trigger_event",
        "conditions",
        "steps",
        "goal",
        "exit_conditions",
        "quiet_hours",
        "channel_rules",
        "reentry",
    }
    if substantive.intersection(data):
        obj.version = (obj.version or 1) + 1
    if obj.status == "active" and (obj.published_version != obj.version or data.get("status") == "active"):
        await publish_journey_version(db, obj, actor_id=user.id)
    await db.commit()
    await db.refresh(obj)


async def journey_definition(
    db: AsyncSession, journey: Journey, enrollment: JourneyEnrollment
) -> dict[str, Any]:
    version = await db.scalar(
        select(JourneyVersion).where(
            JourneyVersion.tenant_id == journey.tenant_id,
            JourneyVersion.journey_id == journey.id,
            JourneyVersion.version == (enrollment.journey_version or 1),
        )
    )
    if version is not None:
        return {
            "version": version.version,
            "name": version.name,
            "steps": version.steps or [],
            "goal": version.goal or {},
            "exit_conditions": version.exit_conditions or {},
            "quiet_hours": version.quiet_hours or {},
            "channel_rules": version.channel_rules or {},
        }
    latest = await db.scalar(
        select(JourneyVersion)
        .where(
            JourneyVersion.tenant_id == journey.tenant_id,
            JourneyVersion.journey_id == journey.id,
        )
        .order_by(JourneyVersion.version.desc())
        .limit(1)
    )
    if latest is not None:
        return {
            "version": latest.version,
            "name": latest.name,
            "steps": latest.steps or [],
            "goal": latest.goal or {},
            "exit_conditions": latest.exit_conditions or {},
            "quiet_hours": latest.quiet_hours or {},
            "channel_rules": latest.channel_rules or {},
        }
    return {
        "version": journey.version or 1,
        "name": journey.name,
        "steps": journey.steps or [],
        "goal": journey.goal or {},
        "exit_conditions": journey.exit_conditions or {},
        "quiet_hours": journey.quiet_hours or {},
        "channel_rules": journey.channel_rules or {},
    }


def _enrollment_context(
    lead: Optional[Lead],
    contact: Optional[Contact],
    deal: Optional[Deal],
    customer: Any = None,
) -> dict[str, Any]:
    context: dict[str, Any] = {}
    if customer is not None:
        context["customer_id"] = str(customer.id)
        context["customer_name"] = customer.name
        context["status"] = "customer"
    if lead is not None:
        context.update(lead_context(lead))
        context["status"] = lead.status
        context["whatsapp_opt_in"] = lead.whatsapp_opt_in
    if deal is not None:
        context["amount"] = str(deal.amount or 0)
        context["stage"] = deal.stage
        context["status"] = deal.stage
    if contact is not None:
        context["title"] = contact.title
    return context


def _exit_condition_met(exit_conditions: dict[str, Any], context: dict[str, Any]) -> bool:
    if not exit_conditions:
        return False
    statuses = exit_conditions.get("lead_statuses") or exit_conditions.get("status_in")
    if statuses and context.get("status") in statuses:
        return True
    nested = exit_conditions.get("conditions")
    if isinstance(nested, dict) and nested and _journey_conditions_match(nested, context):
        return True
    plain = {
        key: value
        for key, value in exit_conditions.items()
        if key not in {"lead_statuses", "status_in", "conditions"}
    }
    if plain and _journey_conditions_match(plain, context):
        return True
    return False


def _quiet_hours_until(config: dict[str, Any], now: datetime) -> Optional[datetime]:
    if not config:
        return None
    start_text = config.get("start")
    end_text = config.get("end")
    if not start_text or not end_text:
        return None
    try:
        start_time = datetime.strptime(str(start_text), "%H:%M").time()
        end_time = datetime.strptime(str(end_text), "%H:%M").time()
    except ValueError:
        return None
    if start_time == end_time:
        return None
    tz_name = str(config.get("timezone") or "UTC")
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        tz = timezone.utc
    local_now = now.astimezone(tz)
    start_minutes = start_time.hour * 60 + start_time.minute
    end_minutes = end_time.hour * 60 + end_time.minute
    current_minutes = local_now.hour * 60 + local_now.minute
    if start_minutes < end_minutes:
        quiet = start_minutes <= current_minutes < end_minutes
        resume_local = local_now.replace(
            hour=end_time.hour, minute=end_time.minute, second=0, microsecond=0
        )
    else:
        quiet = current_minutes >= start_minutes or current_minutes < end_minutes
        resume_local = local_now.replace(
            hour=end_time.hour, minute=end_time.minute, second=0, microsecond=0
        )
        if current_minutes >= start_minutes:
            resume_local = resume_local + timedelta(days=1)
    if not quiet:
        return None
    return resume_local.astimezone(timezone.utc)


def _retry_backoff_seconds(raw: dict[str, Any], rules: dict[str, Any], attempts: int) -> float:
    base = raw.get("retry_backoff_seconds")
    if base is None:
        base = rules.get("retry_backoff_seconds", DEFAULT_RETRY_BACKOFF_SECONDS)
    try:
        value = float(base)
    except (TypeError, ValueError):
        value = DEFAULT_RETRY_BACKOFF_SECONDS
    return max(0.0, value * (2 ** max(0, attempts - 1)))


async def _action_ledger(
    db: AsyncSession,
    enrollment: JourneyEnrollment,
    *,
    step_index: int,
    raw: dict[str, Any],
) -> Optional[JourneyStepExecution]:
    action = str(raw.get("action") or "create_activity")
    action_key = str(raw.get("key") or action)[:120]
    return await db.scalar(
        select(JourneyStepExecution).where(
            JourneyStepExecution.tenant_id == enrollment.tenant_id,
            JourneyStepExecution.enrollment_id == enrollment.id,
            JourneyStepExecution.step_index == step_index,
            JourneyStepExecution.action_key == action_key,
        )
    )


def _new_ledger(
    enrollment: JourneyEnrollment, step_index: int, raw: dict[str, Any]
) -> JourneyStepExecution:
    action = str(raw.get("action") or "create_activity")
    action_key = str(raw.get("key") or action)[:120]
    return JourneyStepExecution(
        tenant_id=enrollment.tenant_id,
        journey_id=enrollment.journey_id,
        enrollment_id=enrollment.id,
        step_index=step_index,
        action_key=action_key,
        action=action,
        status="pending",
        attempt_count=0,
        max_attempts=int(raw.get("max_attempts") or 3),
        idempotency_key=f"journey:{enrollment.id}:{step_index}:{action_key}"[:255],
        payload={},
        result={},
    )


async def _complete_ledger(
    execution: JourneyStepExecution, result: dict[str, Any], now: datetime
) -> None:
    execution.status = "completed"
    execution.result = result
    execution.completed_at = now
    execution.locked_at = None
    execution.lock_owner = None


async def _skip_ledger(
    execution: JourneyStepExecution, reason: str, now: datetime
) -> None:
    execution.status = "skipped"
    execution.result = {"skipped_reason": reason}
    execution.completed_at = now
    execution.locked_at = None
    execution.lock_owner = None


async def _external_gate(
    db: AsyncSession,
    enrollment: JourneyEnrollment,
    lead: Optional[Lead],
    contact: Optional[Contact],
    *,
    channel: str,
    raw: dict[str, Any],
    rules: dict[str, Any],
    now: datetime,
    customer: Any = None,
) -> tuple[str, Optional[str]]:
    allowed_channels = rules.get("allowed_channels")
    if allowed_channels is not None:
        allowed = {str(item).strip().lower() for item in allowed_channels}
        if channel.lower() not in allowed:
            return "skip", "channel_not_allowed"
    max_per_enrollment = rules.get("max_sends_per_enrollment")
    if max_per_enrollment is not None:
        sent = await db.scalar(
            select(func.count(JourneyStepExecution.id)).where(
                JourneyStepExecution.tenant_id == enrollment.tenant_id,
                JourneyStepExecution.enrollment_id == enrollment.id,
                JourneyStepExecution.action.in_(SEND_ACTIONS),
                JourneyStepExecution.status == "completed",
            )
        )
        if int(sent or 0) >= int(max_per_enrollment):
            return "skip", "enrollment_send_limit"
    max_per_day = rules.get("max_sends_per_day")
    if max_per_day is not None:
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        sent_today = await db.scalar(
            select(func.count(JourneyStepExecution.id)).where(
                JourneyStepExecution.tenant_id == enrollment.tenant_id,
                JourneyStepExecution.enrollment_id == enrollment.id,
                JourneyStepExecution.action.in_(SEND_ACTIONS),
                JourneyStepExecution.status == "completed",
                JourneyStepExecution.completed_at >= day_start,
            )
        )
        if int(sent_today or 0) >= int(max_per_day):
            return "skip", "daily_send_limit"
    if lead is None and contact is None and customer is None:
        return "skip", "no_recipient"
    subject_type = "lead" if lead is not None else ("contact" if contact is not None else None)
    subject_id = lead.id if lead is not None else (contact.id if contact is not None else None)
    recipient = raw.get("to")
    if not recipient:
        if channel == "email":
            recipient = (lead.email if lead else None) or (contact.email if contact else None)
            if not recipient and customer is not None:
                recipient = customer.email
        elif channel == "whatsapp":
            recipient = (lead.phone if lead else None) or (contact.phone if contact else None)
            if not recipient and customer is not None:
                recipient = customer.phone
    if not recipient:
        return "skip", "no_recipient"
    purpose = str(raw.get("purpose") or "marketing").strip().lower()
    if subject_type is None or subject_id is None:
        return "allow", None
    consent = await current_consent(
        db,
        enrollment.tenant_id,
        subject_type,
        subject_id,
        channel,
        purpose=purpose,
    )
    status = consent.status if consent is not None else None
    if status in {"opted_out", "revoked"}:
        return "exit", "consent_revoked"
    if purpose == "marketing" and status != "opted_in":
        return "skip", "consent_required"
    return "allow", None


async def _perform_external_send(
    db: AsyncSession,
    enrollment: JourneyEnrollment,
    lead: Optional[Lead],
    contact: Optional[Contact],
    deal: Optional[Deal],
    *,
    channel: str,
    raw: dict[str, Any],
    customer: Any = None,
) -> dict[str, Any]:
    recipient = raw.get("to")
    if not recipient:
        if channel == "email":
            recipient = (lead.email if lead else None) or (contact.email if contact else None)
            if not recipient and customer is not None:
                recipient = customer.email
        elif channel == "whatsapp":
            recipient = (lead.phone if lead else None) or (contact.phone if contact else None)
            if not recipient and customer is not None:
                recipient = customer.phone
    if not recipient:
        raise ValidationError("Journey step is missing a recipient")
    body = str(raw.get("body") or raw.get("subject") or raw.get("template") or "")
    related_id = None
    if lead is not None:
        related_id = lead.id
    elif contact is not None:
        related_id = contact.id
    elif deal is not None:
        related_id = deal.id
    elif customer is not None:
        related_id = customer.id
    message = await integration_service.send_message(
        db,
        tenant_id=enrollment.tenant_id,
        channel=channel,
        to=str(recipient),
        body=body,
        template=raw.get("template"),
        module="crm",
        related_id=related_id,
        message=raw.get("message") if channel == "whatsapp" else None,
        payload={
            "source": "journey",
            "journey_id": str(enrollment.journey_id),
            "enrollment_id": str(enrollment.id),
            "subject": raw.get("subject"),
        },
    )
    return {
        "message_id": str(message.id),
        "channel": channel,
        "status": message.status,
    }


async def _advance_after_step(
    db: AsyncSession, enrollment: JourneyEnrollment, next_index: int
) -> None:
    enrollment.current_step = next_index
    await db.flush()


async def _run_enrollment(
    db: AsyncSession,
    enrollment: JourneyEnrollment,
    definition: dict[str, Any],
    *,
    lead: Optional[Lead],
    contact: Optional[Contact],
    deal: Optional[Deal],
    customer: Any = None,
    actor_id: UUID,
    now: datetime,
) -> None:
    steps: list[Any] = definition.get("steps") or []
    rules = definition.get("channel_rules") or {}
    context = _enrollment_context(lead, contact, deal, customer)
    if _exit_condition_met(definition.get("exit_conditions") or {}, context):
        enrollment.status = "exited"
        enrollment.exit_reason = "exit_condition_met"
        enrollment.completed_at = now
        enrollment.next_run_at = None
        await db.flush()
        return
    index = enrollment.current_step or 0
    while index < len(steps):
        raw = steps[index]
        if not isinstance(raw, dict):
            execution = await _action_ledger(
                db, enrollment, step_index=index, raw={"action": "invalid"}
            ) or _new_ledger(enrollment, index, {"action": "invalid"})
            db.add(execution)
            await _skip_ledger(execution, "invalid_step", now)
            await db.flush()
            index += 1
            enrollment.current_step = index
            continue
        action = str(raw.get("action") or "create_activity")
        execution = await _action_ledger(db, enrollment, step_index=index, raw=raw)
        if execution is not None:
            if execution.status in {"completed", "skipped"}:
                index += 1
                enrollment.current_step = index
                continue
            if execution.status == "dead_letter":
                enrollment.status = "dead_letter"
                enrollment.exit_reason = "step_dead_letter"
                enrollment.next_run_at = None
                enrollment.error = execution.last_error
                await db.flush()
                return
            if execution.status == "running":
                deadline = _as_utc(execution.locked_at or now) + timedelta(
                    seconds=STALE_LOCK_SECONDS
                )
                enrollment.status = "waiting"
                enrollment.next_run_at = deadline
                await db.flush()
                return
            if execution.status == "failed" and execution.next_attempt_at is not None:
                if _as_utc(execution.next_attempt_at) > now:
                    enrollment.status = "waiting"
                    enrollment.next_run_at = execution.next_attempt_at
                    await db.flush()
                    return

        if action in {"wait", "branch", "exit", "goal", "create_activity"}:
            if execution is None:
                execution = _new_ledger(enrollment, index, raw)
                db.add(execution)
                await db.flush()
            execution.attempt_count = (execution.attempt_count or 0) + 1
            if action == "wait":
                delay = max(0.0, _delay_seconds(raw))
                resume_at = now + timedelta(seconds=delay)
                await _complete_ledger(execution, {"resume_at": resume_at.isoformat()}, now)
                enrollment.current_step = index + 1
                enrollment.status = "waiting"
                enrollment.next_run_at = resume_at
                await db.flush()
                await db.commit()
                return
            if action == "branch":
                condition = raw.get("conditions", raw.get("condition")) or {}
                matched = _journey_conditions_match(condition, context)
                target = raw.get("on_true" if matched else "on_false")
                next_index = _resolve_step_index(steps, target, index + 1)
                await _complete_ledger(
                    execution,
                    {"matched": matched, "next_step": next_index},
                    now,
                )
                enrollment.current_step = next_index
                await db.flush()
                await db.commit()
                index = next_index
                continue
            if action == "exit":
                reason = str(raw.get("reason") or raw.get("exit_reason") or "exit_step")
                await _complete_ledger(execution, {"exit_reason": reason}, now)
                enrollment.status = "exited"
                enrollment.exit_reason = reason
                enrollment.current_step = index + 1
                enrollment.completed_at = now
                enrollment.next_run_at = None
                await db.flush()
                await db.commit()
                return
            if action == "goal":
                goal_name = str((definition.get("goal") or {}).get("name") or raw.get("name") or "goal")
                await _complete_ledger(
                    execution, {"goal": goal_name, "goal_met": True}, now
                )
                enrollment.status = "completed"
                enrollment.exit_reason = "goal_met"
                enrollment.current_step = index + 1
                enrollment.completed_at = now
                enrollment.next_run_at = None
                await db.flush()
                await db.commit()
                return
            activity_type = str(
                raw.get("activity_type")
                or ("email" if action == "send_email" else "task")
            )
            if deal is not None:
                related_entity, related_id = "deal", deal.id
            elif contact is not None:
                related_entity, related_id = "contact", contact.id
            elif lead is not None:
                related_entity, related_id = "lead", lead.id
            elif customer is not None:
                related_entity, related_id = "customer", customer.id
            else:
                related_entity, related_id = None, None
            due_at = None
            if raw.get("due_in_days") is not None:
                try:
                    due_at = now + timedelta(days=int(raw["due_in_days"]))
                except (TypeError, ValueError):
                    due_at = None
            subject = str(raw.get("subject") or raw.get("name") or definition["name"])[:255]
            owner_id = (
                (lead.owner_id if lead else None)
                or (deal.owner_id if deal else None)
                or (contact.owner_id if contact else None)
            )
            activity = Activity(
                tenant_id=enrollment.tenant_id,
                created_by_id=actor_id,
                subject=subject,
                activity_type=activity_type,
                notes=str(raw.get("notes") or f"Journey: {definition['name']}"),
                related_entity=related_entity,
                related_id=related_id,
                due_at=due_at,
                status="planned",
                owner_id=owner_id,
            )
            db.add(activity)
            await db.flush()
            await _complete_ledger(execution, {"activity_id": str(activity.id)}, now)
            enrollment.current_step = index + 1
            await db.flush()
            await db.commit()
            index += 1
            continue

        if action in SEND_ACTIONS:
            channel = str(raw.get("channel") or ("email" if action == "send_email" else "whatsapp"))
            channel = channel.lower()
            quiet_until = _quiet_hours_until(definition.get("quiet_hours") or {}, now)
            if quiet_until is not None:
                if execution is None:
                    execution = _new_ledger(enrollment, index, raw)
                    execution.next_attempt_at = quiet_until
                    db.add(execution)
                else:
                    execution.next_attempt_at = quiet_until
                enrollment.status = "waiting"
                enrollment.next_run_at = quiet_until
                await db.flush()
                await db.commit()
                return
            gate, reason = await _external_gate(
                db,
                enrollment,
                lead,
                contact,
                channel=channel,
                raw=raw,
                rules=rules,
                now=now,
                customer=customer,
            )
            if gate != "allow":
                if execution is None:
                    execution = _new_ledger(enrollment, index, raw)
                    db.add(execution)
                await _skip_ledger(execution, reason or "gated", now)
                if gate == "exit":
                    enrollment.status = "exited"
                    enrollment.exit_reason = reason or "consent_revoked"
                    enrollment.current_step = index + 1
                    enrollment.completed_at = now
                    enrollment.next_run_at = None
                else:
                    enrollment.current_step = index + 1
                    index += 1
                await db.flush()
                await db.commit()
                if gate == "exit":
                    return
                continue
            if execution is None:
                execution = _new_ledger(enrollment, index, raw)
                db.add(execution)
            execution.attempt_count = (execution.attempt_count or 0) + 1
            execution.status = "running"
            execution.locked_at = now
            execution.lock_owner = str(actor_id)
            execution.started_at = execution.started_at or now
            execution.next_attempt_at = None
            execution.payload = {"step": raw, "channel": channel}
            await db.flush()
            await db.commit()
            try:
                async with db.begin_nested():
                    result = await _perform_external_send(
                        db,
                        enrollment,
                        lead,
                        contact,
                        deal,
                        channel=channel,
                        raw=raw,
                        customer=customer,
                    )
            except ForbiddenError as exc:
                status_code = getattr(exc, "code", "")
                await _skip_ledger(execution, status_code or "forbidden", now)
                execution.last_error = exc.detail
                if str(status_code).upper() == "CONSENT_REQUIRED":
                    enrollment.status = "exited"
                    enrollment.exit_reason = "consent_revoked"
                    enrollment.completed_at = now
                    enrollment.next_run_at = None
                else:
                    enrollment.current_step = index + 1
                    index += 1
                await db.flush()
                await db.commit()
                if enrollment.status == "exited":
                    return
                continue
            except Exception as exc:  # provider/network failure
                execution.last_error = f"{type(exc).__name__}: {exc}"[:1000]
                execution.locked_at = None
                if execution.attempt_count >= execution.max_attempts:
                    execution.status = "dead_letter"
                    execution.dead_lettered_at = now
                    enrollment.status = "dead_letter"
                    enrollment.exit_reason = "step_dead_letter"
                    enrollment.next_run_at = None
                    enrollment.error = execution.last_error
                else:
                    backoff = _retry_backoff_seconds(raw, rules, execution.attempt_count)
                    retry_at = now + timedelta(seconds=backoff)
                    execution.status = "failed"
                    execution.next_attempt_at = retry_at
                    enrollment.status = "waiting"
                    enrollment.next_run_at = retry_at
                    enrollment.error = execution.last_error
                await db.flush()
                await db.commit()
                return
            if raw.get("wait_for_reply") and channel == "whatsapp":
                execution.status = AWAITING_REPLY_STATUS
                execution.result = {**result, "awaiting_reply": True}
                execution.completed_at = None
                execution.locked_at = None
                execution.lock_owner = None
                enrollment.status = AWAITING_REPLY_STATUS
                enrollment.current_step = index + 1
                enrollment.next_run_at = None
                enrollment.error = None
                await db.flush()
                await db.commit()
                return
            await _complete_ledger(execution, result, now)
            execution.last_error = None
            enrollment.current_step = index + 1
            enrollment.error = None
            await db.flush()
            await db.commit()
            index += 1
            continue

        if execution is None:
            execution = _new_ledger(enrollment, index, raw)
            db.add(execution)
        await _skip_ledger(execution, "unsupported_action", now)
        enrollment.current_step = index + 1
        index += 1
        await db.flush()
        await db.commit()

    if enrollment.status not in TERMINAL_STATUSES:
        enrollment.status = "completed"
        enrollment.completed_at = now
        enrollment.next_run_at = None
    await db.flush()


async def _recover_stale_executions(
    db: AsyncSession, tenant_id: UUID, now: datetime
) -> int:
    cutoff = now - timedelta(seconds=STALE_LOCK_SECONDS)
    running = list(
        (
            await db.scalars(
                select(JourneyStepExecution).where(
                    JourneyStepExecution.tenant_id == tenant_id,
                    JourneyStepExecution.status == "running",
                    JourneyStepExecution.locked_at.is_not(None),
                    JourneyStepExecution.locked_at <= cutoff,
                )
            )
        ).all()
    )
    recovered = 0
    for execution in running:
        enrollment = await db.scalar(
            select(JourneyEnrollment).where(
                JourneyEnrollment.id == execution.enrollment_id,
                JourneyEnrollment.tenant_id == tenant_id,
            )
        )
        execution.locked_at = None
        execution.lock_owner = None
        execution.last_error = "worker_lease_expired"
        if execution.attempt_count >= execution.max_attempts:
            execution.status = "dead_letter"
            execution.dead_lettered_at = now
            if enrollment is not None:
                enrollment.status = "dead_letter"
                enrollment.exit_reason = "step_dead_letter"
                enrollment.next_run_at = None
                enrollment.error = execution.last_error
        else:
            execution.status = "failed"
            execution.next_attempt_at = now
            if enrollment is not None:
                enrollment.status = "active"
                enrollment.next_run_at = now
        recovered += 1
    if recovered:
        await db.flush()
    return recovered


def _phone_digits(value: Any) -> str:
    return "".join(char for char in str(value or "") if char.isdigit())


async def _enrollment_phone(
    db: AsyncSession, tenant_id: UUID, enrollment: JourneyEnrollment
) -> Optional[str]:
    if enrollment.lead_id:
        lead = await db.scalar(
            select(Lead).where(Lead.id == enrollment.lead_id, Lead.tenant_id == tenant_id)
        )
        if lead is not None:
            return lead.phone
    if enrollment.contact_id:
        contact = await db.scalar(
            select(Contact).where(
                Contact.id == enrollment.contact_id, Contact.tenant_id == tenant_id
            )
        )
        if contact is not None:
            return contact.phone
    if enrollment.customer_id:
        from app.modules.sales.models import Customer

        customer = await db.scalar(
            select(Customer).where(
                Customer.id == enrollment.customer_id, Customer.tenant_id == tenant_id
            )
        )
        if customer is not None:
            return customer.phone
    return None


async def handle_whatsapp_reply(
    db: AsyncSession,
    tenant_id: UUID,
    phone: str | None,
    reply_value: str | None,
    external_message_id: str | None = None,
) -> int:
    """Resume WhatsApp journeys waiting on a button/list reply.

    Returns the number of enrollments advanced. Duplicate webhook deliveries are
    safe because each waiting execution is completed exactly once.
    """
    target = _phone_digits(phone)
    value = str(reply_value or "").strip()
    if not target or not value:
        return 0
    enrollments = list(
        (
            await db.scalars(
                select(JourneyEnrollment).where(
                    JourneyEnrollment.tenant_id == tenant_id,
                    JourneyEnrollment.status == AWAITING_REPLY_STATUS,
                )
            )
        ).all()
    )
    now = _now()
    handled = 0
    for enrollment in enrollments:
        recipient = await _enrollment_phone(db, tenant_id, enrollment)
        if _phone_digits(recipient) != target:
            continue
        execution = await db.scalar(
            select(JourneyStepExecution)
            .where(
                JourneyStepExecution.tenant_id == tenant_id,
                JourneyStepExecution.enrollment_id == enrollment.id,
                JourneyStepExecution.status == AWAITING_REPLY_STATUS,
            )
            .order_by(JourneyStepExecution.step_index.desc())
            .limit(1)
        )
        if execution is None:
            continue
        journey = await db.scalar(
            select(Journey).where(
                Journey.id == enrollment.journey_id, Journey.tenant_id == tenant_id
            )
        )
        if journey is None:
            continue
        definition = await journey_definition(db, journey, enrollment)
        steps = definition.get("steps") or []
        step = (execution.payload or {}).get("step") or {}
        routes = step.get("reply_routes") or step.get("on_reply") or {}
        next_target: Any = None
        if isinstance(routes, dict):
            next_target = routes.get(value)
            if next_target is None:
                next_target = next(
                    (route for key, route in routes.items() if str(key).lower() == value.lower()),
                    None,
                )
        if next_target is None:
            next_target = step.get("on_no_match", execution.step_index + 1)
        next_index = _resolve_step_index(steps, next_target, execution.step_index + 1)
        await _complete_ledger(
            execution,
            {
                **(execution.result or {}),
                "reply": value,
                "reply_message_id": external_message_id,
                "next_step": next_index,
            },
            now,
        )
        enrollment.current_step = next_index
        enrollment.status = "active"
        enrollment.next_run_at = now
        enrollment.completed_at = None
        enrollment.exit_reason = None
        enrollment.error = None
        handled += 1
    if handled:
        await db.flush()
    return handled


async def process_journeys(db: AsyncSession, user: User) -> int:
    tenant_id = require_tenant(user)
    now = _now()
    await _recover_stale_executions(db, tenant_id, now)
    await db.flush()
    enrollments = list(
        (
            await db.scalars(
                select(JourneyEnrollment)
                .where(
                    JourneyEnrollment.tenant_id == tenant_id,
                    JourneyEnrollment.is_active.is_(True),
                    JourneyEnrollment.status.in_(ACTIVE_STATUSES),
                    (JourneyEnrollment.next_run_at.is_(None))
                    | (JourneyEnrollment.next_run_at <= now),
                )
                .order_by(JourneyEnrollment.created_at.asc())
            )
        ).all()
    )
    processed = 0
    for enrollment in enrollments:
        journey = await db.scalar(
            select(Journey).where(
                Journey.id == enrollment.journey_id,
                Journey.tenant_id == enrollment.tenant_id,
            )
        )
        if journey is None or not journey.is_active or journey.status != "active":
            continue
        definition = await journey_definition(db, journey, enrollment)
        lead = (
            await db.scalar(
                select(Lead).where(
                    Lead.id == enrollment.lead_id,
                    Lead.tenant_id == enrollment.tenant_id,
                )
            )
            if enrollment.lead_id
            else None
        )
        contact = (
            await db.scalar(
                select(Contact).where(
                    Contact.id == enrollment.contact_id,
                    Contact.tenant_id == enrollment.tenant_id,
                )
            )
            if enrollment.contact_id
            else None
        )
        deal = (
            await db.scalar(
                select(Deal).where(
                    Deal.id == enrollment.deal_id,
                    Deal.tenant_id == enrollment.tenant_id,
                )
            )
            if enrollment.deal_id
            else None
        )
        customer = None
        if enrollment.customer_id:
            from app.modules.sales.models import Customer

            customer = await db.scalar(
                select(Customer).where(
                    Customer.id == enrollment.customer_id,
                    Customer.tenant_id == enrollment.tenant_id,
                )
            )
        if enrollment.status == "waiting":
            enrollment.status = "active"
            enrollment.next_run_at = None
            await db.flush()
        await _run_enrollment(
            db,
            enrollment,
            definition,
            lead=lead,
            contact=contact,
            deal=deal,
            customer=customer,
            actor_id=user.id,
            now=now,
        )
        processed += 1
    await db.commit()
    return processed


async def process_task_reminders(
    db: AsyncSession,
    tenant_id: Optional[UUID] = None,
    *,
    reminder_window_minutes: int = 60,
    commit: bool = True,
) -> dict[str, int]:
    now = _now()
    window_end = now + timedelta(minutes=reminder_window_minutes)
    query = select(Activity).where(
        Activity.is_active.is_(True),
        Activity.status == "planned",
        Activity.completed.is_(False),
        Activity.due_at.is_not(None),
    )
    if tenant_id is not None:
        query = query.where(Activity.tenant_id == tenant_id)
    activities = list((await db.scalars(query)).all())
    reminders = 0
    escalated = 0
    for activity in activities:
        due = _as_utc(activity.due_at)
        if due <= now:
            if activity.escalated_at is None:
                activity.escalated_at = now
                await enqueue_outbox(
                    db,
                    activity.tenant_id,
                    "activity.overdue.escalated",
                    entity_type="Activity",
                    entity_id=activity.id,
                    payload={
                        "activity_id": str(activity.id),
                        "subject": activity.subject,
                        "owner_id": str(activity.owner_id) if activity.owner_id else None,
                        "related_entity": activity.related_entity,
                        "related_id": str(activity.related_id) if activity.related_id else None,
                        "due_at": due.isoformat(),
                    },
                )
                escalated += 1
        elif due <= window_end and activity.reminder_sent_at is None:
            activity.reminder_sent_at = now
            await enqueue_outbox(
                db,
                activity.tenant_id,
                "activity.reminder",
                entity_type="Activity",
                entity_id=activity.id,
                payload={
                    "activity_id": str(activity.id),
                    "subject": activity.subject,
                    "owner_id": str(activity.owner_id) if activity.owner_id else None,
                    "due_at": due.isoformat(),
                },
            )
            reminders += 1
    if commit:
        await db.commit()
    return {"reminders_sent": reminders, "escalated": escalated}


async def get_journey_scoped(
    db: AsyncSession, tenant_id: UUID, journey_id: UUID
) -> Journey:
    journey = await db.scalar(
        select(Journey).where(
            Journey.tenant_id == tenant_id,
            Journey.id == journey_id,
        )
    )
    if journey is None:
        raise NotFoundError("Journey not found")
    return journey


async def publish_journey(
    db: AsyncSession, user: User, journey_id: UUID
) -> Journey:
    tenant_id = require_tenant(user)
    journey = await get_journey_scoped(db, tenant_id, journey_id)
    errors = validate_journey_steps(journey.steps or [])
    if errors:
        raise ValidationError("Journey has invalid steps", extra=errors)
    if not journey.published_version or journey.published_version != journey.version:
        await publish_journey_version(db, journey, actor_id=user.id)
    journey.status = "active"
    journey.is_active = True
    await db.commit()
    await db.refresh(journey)
    return journey


async def pause_journey(
    db: AsyncSession, user: User, journey_id: UUID
) -> Journey:
    tenant_id = require_tenant(user)
    journey = await get_journey_scoped(db, tenant_id, journey_id)
    journey.status = "paused"
    await db.commit()
    await db.refresh(journey)
    return journey


async def enroll_manual(
    db: AsyncSession,
    user: User,
    journey_id: UUID,
    *,
    lead_id: Optional[UUID] = None,
    contact_id: Optional[UUID] = None,
    deal_id: Optional[UUID] = None,
    customer_id: Optional[UUID] = None,
) -> JourneyEnrollment:
    tenant_id = require_tenant(user)
    journey = await get_journey_scoped(db, tenant_id, journey_id)
    if journey.status != "active" or not journey.is_active:
        raise ConflictError("Journey must be active before enrollment")
    if not lead_id and not contact_id and not deal_id and not customer_id:
        raise ValidationError(
            "At least one of lead_id, contact_id, deal_id or customer_id is required"
        )
    if lead_id:
        row = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.tenant_id == tenant_id))
        if row is None:
            raise NotFoundError("Lead not found")
    if contact_id:
        row = await db.scalar(
            select(Contact).where(Contact.id == contact_id, Contact.tenant_id == tenant_id)
        )
        if row is None:
            raise NotFoundError("Contact not found")
    if deal_id:
        row = await db.scalar(select(Deal).where(Deal.id == deal_id, Deal.tenant_id == tenant_id))
        if row is None:
            raise NotFoundError("Deal not found")
    if customer_id:
        from app.modules.sales.models import Customer

        row = await db.scalar(
            select(Customer).where(Customer.id == customer_id, Customer.tenant_id == tenant_id)
        )
        if row is None:
            raise NotFoundError("Customer not found")
    existing_query = select(JourneyEnrollment).where(
        JourneyEnrollment.tenant_id == tenant_id,
        JourneyEnrollment.journey_id == journey.id,
    )
    if lead_id:
        existing_query = existing_query.where(JourneyEnrollment.lead_id == lead_id)
    elif contact_id:
        existing_query = existing_query.where(JourneyEnrollment.contact_id == contact_id)
    elif deal_id:
        existing_query = existing_query.where(JourneyEnrollment.deal_id == deal_id)
    else:
        existing_query = existing_query.where(JourneyEnrollment.customer_id == customer_id)
    existing = await db.scalar(
        existing_query.order_by(JourneyEnrollment.created_at.desc()).limit(1)
    )
    if existing is not None:
        if not journey.reentry or existing.status in ACTIVE_STATUSES:
            return existing
    now = _now()
    enrollment = JourneyEnrollment(
        tenant_id=tenant_id,
        created_by_id=user.id,
        journey_id=journey.id,
        lead_id=lead_id,
        contact_id=contact_id,
        deal_id=deal_id,
        customer_id=customer_id,
        status="active",
        current_step=0,
        journey_version=journey.published_version or journey.version or 1,
        enrolled_at=now,
        next_run_at=now,
    )
    db.add(enrollment)
    await db.commit()
    await db.refresh(enrollment)
    return enrollment


async def list_journey_versions(
    db: AsyncSession, user: User, journey_id: UUID
) -> list[JourneyVersion]:
    tenant_id = require_tenant(user)
    await get_journey_scoped(db, tenant_id, journey_id)
    rows = await db.scalars(
        select(JourneyVersion)
        .where(
            JourneyVersion.tenant_id == tenant_id,
            JourneyVersion.journey_id == journey_id,
        )
        .order_by(JourneyVersion.version.desc())
    )
    return list(rows.all())


async def list_executions(
    db: AsyncSession,
    user: User,
    *,
    journey_id: Optional[UUID] = None,
    enrollment_id: Optional[UUID] = None,
    status: Optional[str] = None,
) -> list[JourneyStepExecution]:
    tenant_id = require_tenant(user)
    query = select(JourneyStepExecution).where(JourneyStepExecution.tenant_id == tenant_id)
    if journey_id:
        query = query.where(JourneyStepExecution.journey_id == journey_id)
    if enrollment_id:
        query = query.where(JourneyStepExecution.enrollment_id == enrollment_id)
    if status:
        query = query.where(JourneyStepExecution.status == status)
    rows = await db.scalars(query.order_by(JourneyStepExecution.created_at.desc()))
    return list(rows.all())


async def replay_execution(
    db: AsyncSession, user: User, execution_id: UUID
) -> JourneyStepExecution:
    tenant_id = require_tenant(user)
    execution = await db.scalar(
        select(JourneyStepExecution).where(
            JourneyStepExecution.tenant_id == tenant_id,
            JourneyStepExecution.id == execution_id,
        )
    )
    if execution is None:
        raise NotFoundError("Journey step execution not found")
    if execution.status not in {"failed", "dead_letter"}:
        raise ConflictError("Only failed or dead-lettered journey steps can be replayed")
    now = _now()
    execution.status = "pending"
    execution.attempt_count = 0
    execution.next_attempt_at = now
    execution.locked_at = None
    execution.lock_owner = None
    execution.last_error = None
    execution.dead_lettered_at = None
    execution.completed_at = None
    execution.started_at = None
    execution.result = {}
    execution.replay_count = (execution.replay_count or 0) + 1
    enrollment = await db.scalar(
        select(JourneyEnrollment).where(
            JourneyEnrollment.tenant_id == tenant_id,
            JourneyEnrollment.id == execution.enrollment_id,
        )
    )
    if enrollment is not None:
        enrollment.status = "active"
        enrollment.next_run_at = now
        enrollment.completed_at = None
        enrollment.exit_reason = None
        enrollment.error = None
    await db.commit()
    await db.refresh(execution)
    return execution
