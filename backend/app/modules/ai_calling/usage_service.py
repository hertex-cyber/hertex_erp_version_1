from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ValidationError
from app.modules.ai_calling.models import CallingAgent, CallingCall, CallingCallAssessment
from app.modules.ai_calling.service import record_calling_audit
from app.modules.ai_calling.usage_schemas import (
    CallingComplianceSettingsRead,
    CallingComplianceSettingsUpdate,
    CallingUsageAgentRead,
    CallingUsageDayRead,
    CallingUsageRead,
)
from app.modules.identity.models import User
from app.modules.settings.service import settings_service

CONFIDENCE_THRESHOLD_KEY = "ai_calling.assessment.confidence_threshold"
RETENTION_DAYS_KEY = "ai_calling.retention.transcript_days"
ACTIVE_STATUSES = {"queued", "scheduled", "dispatching", "ringing", "in_progress"}
FAILED_STATUSES = {"failed", "busy", "no_answer", "expired", "opted_out"}


def _tenant_id(user: User) -> UUID:
    if user.tenant_id is None:
        raise ValidationError("AI Calling requires a workspace")
    return user.tenant_id


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


async def get_calling_usage(
    db: AsyncSession,
    user: User,
    *,
    days: int = 30,
) -> CallingUsageRead:
    tenant_id = _tenant_id(user)
    period = max(1, min(int(days), 365))
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=period)
    calls = list(
        (
            await db.scalars(
                select(CallingCall)
                .where(
                    CallingCall.tenant_id == tenant_id,
                    CallingCall.is_active.is_(True),
                )
                .order_by(CallingCall.created_at.desc())
                .limit(10000)
            )
        ).all()
    )
    calls = [row for row in calls if (_as_utc(row.created_at) or now) >= cutoff]
    assessments = list(
        (
            await db.scalars(
                select(CallingCallAssessment)
                .where(CallingCallAssessment.tenant_id == tenant_id)
                .order_by(CallingCallAssessment.created_at.desc())
                .limit(10000)
            )
        ).all()
    )
    assessments = [
        row for row in assessments if (_as_utc(row.created_at) or now) >= cutoff
    ]

    agent_ids = {row.agent_id for row in calls}
    names: dict[UUID, str] = {}
    if agent_ids:
        rows = await db.execute(
            select(CallingAgent.id, CallingAgent.name).where(
                CallingAgent.tenant_id == tenant_id,
                CallingAgent.id.in_(agent_ids),
            )
        )
        names = {row_id: name for row_id, name in rows.all()}

    by_agent: dict[UUID, dict[str, int]] = defaultdict(
        lambda: {"calls": 0, "completed": 0, "duration": 0}
    )
    by_day: dict[str, dict[str, int]] = defaultdict(
        lambda: {"calls": 0, "completed": 0, "duration": 0}
    )
    completed = 0
    connected = 0
    failed = 0
    active = 0
    total_duration = 0
    for call in calls:
        duration = int(call.duration_seconds or 0)
        total_duration += duration
        is_completed = call.status == "completed"
        if is_completed:
            completed += 1
        if call.answered_at is not None or duration > 0:
            connected += 1
        if call.status in FAILED_STATUSES:
            failed += 1
        if call.status in ACTIVE_STATUSES:
            active += 1
        agent_bucket = by_agent[call.agent_id]
        agent_bucket["calls"] += 1
        agent_bucket["duration"] += duration
        if is_completed:
            agent_bucket["completed"] += 1
        created = _as_utc(call.created_at) or now
        day_bucket = by_day[created.date().isoformat()]
        day_bucket["calls"] += 1
        day_bucket["duration"] += duration
        if is_completed:
            day_bucket["completed"] += 1

    pending_review = sum(
        1
        for item in assessments
        if item.requires_human_review and not item.review_decision
    )
    reviewed = sum(1 for item in assessments if item.review_decision)
    return CallingUsageRead(
        tenant_id=tenant_id,
        period_days=period,
        generated_at=now,
        total_calls=len(calls),
        completed_calls=completed,
        connected_calls=connected,
        failed_calls=failed,
        active_calls=active,
        total_duration_seconds=total_duration,
        connected_minutes=round(total_duration / 60, 2),
        average_duration_seconds=round(total_duration / len(calls), 1) if calls else 0.0,
        assessment_count=len(assessments),
        assessments_pending_review=pending_review,
        assessments_reviewed=reviewed,
        by_agent=[
            CallingUsageAgentRead(
                agent_id=agent_id,
                agent_name=names.get(agent_id, "Deleted or unknown agent"),
                calls=bucket["calls"],
                completed_calls=bucket["completed"],
                duration_seconds=bucket["duration"],
            )
            for agent_id, bucket in sorted(
                by_agent.items(), key=lambda item: item[1]["calls"], reverse=True
            )
        ],
        by_day=[
            CallingUsageDayRead(
                date=day,
                calls=bucket["calls"],
                completed_calls=bucket["completed"],
                duration_seconds=bucket["duration"],
            )
            for day, bucket in sorted(by_day.items())
        ],
    )


async def get_compliance_settings(
    db: AsyncSession, user: User
) -> CallingComplianceSettingsRead:
    tenant_id = _tenant_id(user)
    threshold = float(
        await settings_service.get(
            db, tenant_id=tenant_id, key=CONFIDENCE_THRESHOLD_KEY, default=0.75
        )
        or 0.75
    )
    retention_days = int(
        await settings_service.get(
            db, tenant_id=tenant_id, key=RETENTION_DAYS_KEY, default=365
        )
        or 365
    )
    return CallingComplianceSettingsRead(
        confidence_threshold=threshold,
        transcript_retention_days=retention_days,
    )


async def update_compliance_settings(
    db: AsyncSession,
    user: User,
    payload: CallingComplianceSettingsUpdate,
    request: Optional[Request] = None,
) -> CallingComplianceSettingsRead:
    tenant_id = _tenant_id(user)
    current = await get_compliance_settings(db, user)
    threshold = (
        payload.confidence_threshold
        if payload.confidence_threshold is not None
        else current.confidence_threshold
    )
    retention = (
        payload.transcript_retention_days
        if payload.transcript_retention_days is not None
        else current.transcript_retention_days
    )
    await settings_service.set(
        db,
        user,
        key=CONFIDENCE_THRESHOLD_KEY,
        value=threshold,
        reason="AI Calling assessment threshold updated",
        source="ai_calling",
    )
    await settings_service.set(
        db,
        user,
        key=RETENTION_DAYS_KEY,
        value=retention,
        reason="AI Calling transcript retention updated",
        source="ai_calling",
    )
    await record_calling_audit(
        db,
        tenant_id=tenant_id,
        action="settings.compliance.updated",
        entity_type="setting",
        entity_id=str(tenant_id),
        payload={
            "confidence_threshold": threshold,
            "transcript_retention_days": retention,
        },
        user=user,
        request=request,
    )
    await db.commit()
    return CallingComplianceSettingsRead(
        confidence_threshold=threshold,
        transcript_retention_days=retention,
    )
