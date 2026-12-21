"""CRM journey versioning, execution history, replay and task reminder endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_permissions
from app.db.session import get_db
from app.modules.crm.journeys import (
    enroll_manual,
    get_journey_scoped,
    list_executions,
    list_journey_versions,
    pause_journey,
    process_task_reminders,
    publish_journey,
    replay_execution,
    validate_journey_steps,
)
from app.modules.crm.schemas import (
    JourneyEnrollmentRead,
    JourneyEnrollRequest,
    JourneyRead,
    JourneyStepExecutionRead,
    JourneyValidationResponse,
    JourneyVersionRead,
    TaskReminderProcessResponse,
)
from app.modules.crm.service import require_tenant
from app.modules.identity.models import User

router = APIRouter(tags=["CRM · Journeys"])


@router.post(
    "/journeys/{journey_id}/publish",
    response_model=JourneyRead,
    dependencies=[Depends(require_permissions("crm.journey.publish"))],
)
async def publish_journey_endpoint(
    journey_id: UUID,
    user: User = Depends(require_permissions("crm.journey.publish")),
    db: AsyncSession = Depends(get_db),
):
    return await publish_journey(db, user, journey_id)


@router.post(
    "/journeys/{journey_id}/pause",
    response_model=JourneyRead,
    dependencies=[Depends(require_permissions("crm.journey.update"))],
)
async def pause_journey_endpoint(
    journey_id: UUID,
    user: User = Depends(require_permissions("crm.journey.update")),
    db: AsyncSession = Depends(get_db),
):
    return await pause_journey(db, user, journey_id)


@router.post(
    "/journeys/{journey_id}/validate",
    response_model=JourneyValidationResponse,
    dependencies=[Depends(require_permissions("crm.journey.update"))],
)
async def validate_journey_endpoint(
    journey_id: UUID,
    user: User = Depends(require_permissions("crm.journey.update")),
    db: AsyncSession = Depends(get_db),
):
    journey = await get_journey_scoped(db, require_tenant(user), journey_id)
    errors = validate_journey_steps(journey.steps or [])
    return JourneyValidationResponse(valid=not errors, errors=errors)


@router.get(
    "/journeys/{journey_id}/versions",
    response_model=list[JourneyVersionRead],
    dependencies=[Depends(require_permissions("crm.journey.read"))],
)
async def list_journey_versions_endpoint(
    journey_id: UUID,
    user: User = Depends(require_permissions("crm.journey.read")),
    db: AsyncSession = Depends(get_db),
):
    return await list_journey_versions(db, user, journey_id)


@router.post(
    "/journeys/{journey_id}/enroll",
    response_model=JourneyEnrollmentRead,
    status_code=201,
    dependencies=[Depends(require_permissions("crm.journey.run"))],
)
async def enroll_journey_endpoint(
    journey_id: UUID,
    payload: JourneyEnrollRequest,
    user: User = Depends(require_permissions("crm.journey.run")),
    db: AsyncSession = Depends(get_db),
):
    return await enroll_manual(
        db,
        user,
        journey_id,
        lead_id=payload.lead_id,
        contact_id=payload.contact_id,
        deal_id=payload.deal_id,
        customer_id=payload.customer_id,
    )


@router.get(
    "/journeys/executions",
    response_model=list[JourneyStepExecutionRead],
    dependencies=[Depends(require_permissions("crm.journey.read"))],
)
async def list_executions_endpoint(
    journey_id: UUID | None = Query(None),
    enrollment_id: UUID | None = Query(None),
    status: str | None = Query(None),
    user: User = Depends(require_permissions("crm.journey.read")),
    db: AsyncSession = Depends(get_db),
):
    return await list_executions(
        db,
        user,
        journey_id=journey_id,
        enrollment_id=enrollment_id,
        status=status,
    )


@router.post(
    "/journeys/executions/{execution_id}/replay",
    response_model=JourneyStepExecutionRead,
    dependencies=[Depends(require_permissions("crm.journey.replay"))],
)
async def replay_execution_endpoint(
    execution_id: UUID,
    user: User = Depends(require_permissions("crm.journey.replay")),
    db: AsyncSession = Depends(get_db),
):
    return await replay_execution(db, user, execution_id)


@router.post(
    "/journeys/tasks/process",
    response_model=TaskReminderProcessResponse,
    dependencies=[Depends(require_permissions("crm.journey.run"))],
)
async def process_task_reminders_endpoint(
    user: User = Depends(require_permissions("crm.journey.run")),
    db: AsyncSession = Depends(get_db),
):
    counts = await process_task_reminders(db, require_tenant(user))
    return TaskReminderProcessResponse(**counts)
